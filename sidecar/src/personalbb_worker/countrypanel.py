"""COUN and EMRV: one country's macro and risk sheet, and the cross-country comparison (docs/countrypanel.md).

GET /api/coun            the countries covered (countryref.py)
GET /api/coun/<code>     one country: IMF WEO actuals and forecasts, policy rate, CPI, real rate, currency, main equity
                         index, sovereign ratings, Damodaran's country risk premium, World Bank reserves and FDI
GET /api/emrv?set=em|dm|all   one row per country with the same measures

Sources: IMF World Economic Outlook (datamapper), BIS (policy rate, CPI, dollar exchange rates), World Bank (reserves
in months of imports, FDI, Worldwide Governance Indicators), Yahoo (index closes, price return in local currency), Wikipedia's ratings list, Damodaran.
Real rate and returns are computed here. Years from the current one on are WEO forecasts. Currency change is the
appreciation against the dollar since the previous year end (positive = stronger). Euro-area members show the ECB's
rate and the euro. A measure a source does not give stays blank. No composite risk score is made up.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import config, countryref, eqrp, fixtures, macrofetch
from .kvcache import cached
from .net import SourceError, get_json
from .sources import imfweo, sovereign_ratings, worldbank, yahoo

# WEO indicator, pt, en, unit
MACRO = (
    ("NGDP_RPCH", "PIB real (var.)", "Real GDP growth", "%"),
    ("PCPIPCH", "Inflação média", "Average inflation", "%"),
    ("LUR", "Desemprego", "Unemployment", "%"),
    ("BCA_NGDPD", "Conta corrente", "Current account", "% PIB"),
    ("GGXCNL_NGDP", "Resultado fiscal", "Fiscal balance", "% PIB"),
    ("GGXWDG_NGDP", "Dívida bruta do governo", "Government gross debt", "% PIB"),
    ("NGDPD", "PIB", "GDP", "US$ bi"),
    ("NGDPDPC", "PIB per capita", "GDP per capita", "US$"),
)
WEO_CODE = {"XM": "EURO"}  # the datamapper's euro-area aggregate
RESERVES = "FI.RES.TOTL.MO"
# World Bank Worldwide Governance Indicators (source 3): estimates from about -2.5 to +2.5, higher is better
WGI = (
    ("GOV_WGI_PV.EST", "Estabilidade política", "Political stability"),
    ("GOV_WGI_GE.EST", "Efetividade do governo", "Government effectiveness"),
    ("GOV_WGI_RQ.EST", "Qualidade regulatória", "Regulatory quality"),
    ("GOV_WGI_RL.EST", "Estado de direito", "Rule of law"),
    ("GOV_WGI_CC.EST", "Controle da corrupção", "Control of corruption"),
    ("GOV_WGI_VA.EST", "Voz e prestação de contas", "Voice and accountability"),
)
WGI_URL = ("https://api.worldbank.org/v2/country/{countries}/indicator/{indicators}?source=3&format=json"
           "&per_page=2000&mrnev=2")
WGI_PAGE = "https://www.worldbank.org/en/publication/worldwide-governance-indicators"
FDI = "BX.KLT.DINV.WD.GD.ZS"
YEARS_BACK, YEARS_AHEAD = 4, 3
SETS = ("em", "dm", "all")


def _err(source: str, e: Exception) -> dict:
    return {"source": source, "ingested_at": None, "stale": True, "error": str(e)}


def _ok(source: str, ingested, stale) -> dict:
    return {"source": source, "ingested_at": ingested, "stale": stale, "error": None}


def _fixture_meta() -> dict:
    return _ok(fixtures.SOURCE, None, False)


def _seed(text: str) -> int:
    return sum((i + 3) * ord(c) for i, c in enumerate(text))


# ------------------------------------------------------------------ sources (each returns (data, meta))

def weo(ind: str) -> tuple[dict, dict]:
    if config.MODE == "fixtures":
        y = macrofetch._today().year
        base = {"NGDP_RPCH": 2.0, "PCPIPCH": 3.0, "LUR": 6.0, "BCA_NGDPD": -1.0, "GGXCNL_NGDP": -4.0,
                "GGXWDG_NGDP": 60.0, "NGDPD": 900.0, "NGDPDPC": 15000.0}[ind]
        return {(WEO_CODE.get(k) or c["iso3"]): {str(a): round(base * (1 + (_seed(k + str(a)) % 7 - 3) / 20), 2)
                                                  for a in range(y - 5, y + 6)}
                for k, c in countryref.COUNTRIES.items()}, _fixture_meta()
    try:
        data, ingested, stale = imfweo.indicator(ind)
    except (SourceError, ValueError, KeyError) as e:
        return {}, _err("IMF WEO", e)
    return data, _ok("IMF WEO", ingested, stale)


def world_bank(indicator: str, iso3: str) -> tuple[dict | None, dict]:
    """({"value", "year"} latest, meta)."""
    if config.MODE == "fixtures":
        return {"value": round(2 + _seed(indicator + iso3) % 90 / 10, 1), "year": macrofetch._today().year - 2}, _fixture_meta()
    try:
        s = worldbank.series(f"{indicator}.{iso3}", 8)
    except (SourceError, LookupError, ValueError, KeyError) as e:
        return None, _err("World Bank", e)
    obs = [o for o in s["obs"] if o["value"] is not None]
    last = {"value": round(obs[-1]["value"], 2), "year": int(obs[-1]["date"][:4])} if obs else None
    return last, _ok("World Bank", s["ingested_at"], s["stale"])


def parse_wgi(payload) -> dict[str, dict[str, list]]:
    """{iso3: {indicator: [[year, value]] newest first}} of a WGI answer."""
    if not isinstance(payload, list) or len(payload) < 2 or not isinstance(payload[1], list):
        raise SourceError("World Bank", "resposta WGI em formato inesperado / unexpected WGI answer")
    out: dict[str, dict[str, list]] = {}
    for r in payload[1]:
        ind, iso3, value = (r.get("indicator") or {}).get("id"), r.get("countryiso3code"), r.get("value")
        if ind and iso3 and value is not None:
            out.setdefault(iso3, {}).setdefault(ind, []).append([int(str(r["date"])[:4]), round(float(value), 2)])
    for inds in out.values():
        for series in inds.values():
            series.sort(reverse=True)
    return out


def governance(iso3: str) -> tuple[list[dict], dict]:
    """(one row per governance indicator for the country, meta): latest value, year, change on the year before."""
    if config.MODE == "fixtures":
        year = macrofetch._today().year - 1
        return [{"id": i, "pt": pt, "en": en, "value": round((_seed(i + iso3) % 40 - 20) / 10, 2), "year": year,
                 "chg": 0.05} for i, pt, en in WGI], _fixture_meta()

    def fetch():
        isos = sorted({c["iso3"] for c in countryref.COUNTRIES.values() if c["iso3"] != "EMU"})
        url = WGI_URL.format(countries=";".join(isos), indicators=";".join(i for i, _, _ in WGI))
        return parse_wgi(get_json(url, "World Bank", timeout=60))

    try:
        data, ingested, stale = cached("coun:wgi", 7 * 86400, fetch)
    except (SourceError, ValueError, KeyError) as e:
        return [], _err("World Bank", e)
    rows = []
    for ind, pt, en in WGI:
        series = (data.get(iso3) or {}).get(ind) or []
        if series:
            rows.append({"id": ind, "pt": pt, "en": en, "value": series[0][1], "year": series[0][0],
                         "chg": round(series[0][1] - series[1][1], 2) if len(series) > 1 else None})
    return rows, _ok("World Bank (WGI)", ingested, stale)


def returns(bars: list, today: date) -> dict | None:
    """Last close and price return year to date and over 12 months, from daily bars (date, o, h, l, c, v, adj)."""
    closes = [(b[0], b[4]) for b in bars if b[4] is not None]
    if not closes:
        return None
    day, last = closes[-1]

    def base(limit: str):
        before = [c for d, c in closes if d <= limit]
        return before[-1] if before else None

    year_end = base(f"{int(day[:4]) - 1}-12-31")
    year_ago = base((date.fromisoformat(day) - timedelta(days=365)).isoformat())
    return {"last": round(last, 2), "date": day,
            "ytd_pct": None if not year_end else round((last / year_end - 1) * 100, 2),
            "y1_pct": None if not year_ago else round((last / year_ago - 1) * 100, 2)}


def equity(symbol: str | None) -> tuple[dict | None, dict]:
    today = macrofetch._today()
    if not symbol:
        return None, _ok("Yahoo", None, False)
    if config.MODE == "fixtures":
        level = 1000 + _seed(symbol) % 900
        bars = [((today - timedelta(days=400 - i)).isoformat(), 0, 0, 0, level * (1 + i * (_seed(symbol) % 5 - 2) / 4000), 0, 0)
                for i in range(398)]
        return {"symbol": symbol, **returns(bars, today)}, _fixture_meta()
    try:
        h = yahoo.history(symbol, today - timedelta(days=400))
    except (SourceError, LookupError, ValueError, KeyError) as e:
        return None, _err("Yahoo", e)
    r = returns(h["bars"], today)
    return (None if r is None else {"symbol": symbol, **r}), _ok("Yahoo", h["ingested_at"], h["stale"])


def ratings() -> tuple[dict, dict]:
    """({agency: {country name: row}}, meta)."""
    if config.MODE == "fixtures":
        table = {name: {"rating": "BBB", "outlook": "Stable", "date": "2030-01-15"}
                 for c in countryref.COUNTRIES.values() for name in c["names"]}
        return {"SP": table, "FITCH": table, "MOODYS": {k: {**v, "rating": "Baa2"} for k, v in table.items()}}, _fixture_meta()
    try:
        data, ingested, stale = cached("coun:ratings", 24 * 3600, sovereign_ratings.wikipedia)
    except (SourceError, ValueError, KeyError) as e:
        return {}, _err("Wikipedia", e)
    return data, _ok("Wikipedia (lista de ratings)", ingested, stale)


def rating_of(table: dict, country: dict) -> dict:
    out = {}
    for agency in ("SP", "FITCH", "MOODYS"):
        rows = table.get(agency) or {}
        row = next((rows[n] for n in country["names"] if n in rows), None)
        out[agency] = None if row is None else {"rating": row.get("rating"), "outlook": row.get("outlook"), "date": row.get("date")}
    return out


def _bis(areas: list[str]) -> tuple[dict, dict]:
    data, sources = {}, {}
    for key, fn in (("rates", macrofetch.policy_rates), ("cpi", macrofetch.cpi), ("fx", macrofetch.fx)):
        try:
            data[key], meta = fn(areas)
            sources[key] = {**meta, "error": None}
        except (SourceError, ValueError, KeyError) as e:
            data[key], sources[key] = {}, _err("BIS", e)
    return data, sources


def _areas() -> list[str]:
    """Every BIS area any panel needs, so that all of them share one cached request."""
    return sorted({countryref.policy_area(k) for k in countryref.COUNTRIES})


def market_row(country: dict, bis_data: dict) -> dict:
    """Policy rate, CPI, real rate and currency of a country from the BIS blocks."""
    area = countryref.policy_area(country["iso2"])
    r = bis_data["rates"].get(area)
    month, cpi = macrofetch.latest(bis_data["cpi"].get(country["iso2"]) or bis_data["cpi"].get(area))
    rate = r["last"][1] if r else None
    f = bis_data["fx"].get(area)
    return {"rate": rate, "rate_date": r["last"][0] if r else None, "last_move": macrofetch.last_move(r),
            "cpi": None if cpi is None else round(cpi, 2), "cpi_month": month, "real_rate": macrofetch.real_rate(rate, cpi),
            "fx": None if not f else {"per_usd": f["last"][1], "date": f["last"][0], "ytd_pct": macrofetch.fx_ytd(f)}}


# ------------------------------------------------------------------ routes

def _brief(c: dict) -> dict:
    return {"code": c["iso2"], "iso3": c["iso3"], "name_pt": c["pt"], "name_en": c["en"], "ccy": c["ccy"], "em": c["em"]}


def h_list(q):
    return {"countries": [_brief(c) for c in countryref.COUNTRIES.values()]}


def macro_table(country: dict, year: int, tables: dict[str, dict]) -> dict:
    code = WEO_CODE.get(country["iso2"], country["iso3"])
    years = list(range(year - YEARS_BACK, year + YEARS_AHEAD + 1))
    rows = []
    for ind, pt, en, unit in MACRO:
        series = tables.get(ind, {}).get(code) or {}
        rows.append({"id": ind, "pt": pt, "en": en, "unit": unit,
                     "values": [None if series.get(str(y)) is None else round(series[str(y)], 2) for y in years]})
    return {"years": years, "forecast_from": year, "rows": rows}


def h_country(q, word):
    iso2 = countryref.resolve(word)
    if not iso2:
        raise ValueError(f"país desconhecido: {word} (use o código ISO, ex.: BR, US, CHN) / unknown country: {word}")
    c = countryref.COUNTRIES[iso2]
    today = macrofetch._today()
    sources: dict = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        weo_jobs = {ind: pool.submit(weo, ind) for ind, *_ in MACRO}
        eq_job = pool.submit(equity, c["index"])
        rat_job = pool.submit(ratings)
        res_job = pool.submit(world_bank, RESERVES, c["iso3"])
        fdi_job = pool.submit(world_bank, FDI, c["iso3"])
        gov_job = pool.submit(governance, c["iso3"])
        bis_job = pool.submit(_bis, _areas())
    tables = {ind: job.result()[0] for ind, job in weo_jobs.items()}
    sources["weo"] = next((m for _, m in (j.result() for j in weo_jobs.values()) if m.get("error")),
                          next(iter(weo_jobs.values())).result()[1])
    bis_data, bis_sources = bis_job.result()
    sources.update(bis_sources)
    index, sources["index"] = eq_job.result()
    table, sources["ratings"] = rat_job.result()
    reserves, sources["reserves"] = res_job.result()
    fdi, sources["fdi"] = fdi_job.result()
    gov, sources["governance"] = gov_job.result()
    premium, sources["premium"] = eqrp.countries_table()
    p = eqrp.by_iso2(premium).get(iso2)
    return {**_brief(c), "as_of": today.isoformat(), "target": c["target"], "macro": macro_table(c, today.year, tables),
            **market_row(c, bis_data), "index": index, "ratings": rating_of(table, c),
            "premium": None if not p else {k: p[k] for k in ("erp", "crp", "default_spread", "rating")},
            "reserves_months": reserves, "fdi_pct_gdp": fdi, "governance": gov, "governance_page": WGI_PAGE,
            "sources": sources, "fixture": config.MODE == "fixtures"}


def h_compare(q):
    which = q.get("set") or "em"
    which = (which[0] if isinstance(which, list) else which).lower()
    if which not in SETS:
        raise ValueError(f"set: {', '.join(SETS)} / set: {', '.join(SETS)}")
    today = macrofetch._today()
    countries = [c for c in countryref.COUNTRIES.values() if which == "all" or c["em"] == (which == "em")]
    with ThreadPoolExecutor(max_workers=6) as pool:
        weo_jobs = {ind: pool.submit(weo, ind) for ind in ("NGDP_RPCH", "PCPIPCH", "BCA_NGDPD", "GGXCNL_NGDP", "GGXWDG_NGDP")}
        bis_job = pool.submit(_bis, _areas())
        rat_job = pool.submit(ratings)
        eq_jobs = {c["iso2"]: pool.submit(equity, c["index"]) for c in countries}
        res_jobs = {c["iso2"]: pool.submit(world_bank, RESERVES, c["iso3"]) for c in countries}
    bis_data, sources = bis_job.result()
    table, sources["ratings"] = rat_job.result()
    premium, sources["premium"] = eqrp.countries_table()
    premiums = eqrp.by_iso2(premium)
    y0, y1 = str(today.year), str(today.year + 1)
    rows = []
    for c in countries:
        code = WEO_CODE.get(c["iso2"], c["iso3"])
        value = {ind: (job.result()[0].get(code) or {}) for ind, job in weo_jobs.items()}
        pick = lambda ind, y: None if value[ind].get(y) is None else round(value[ind][y], 2)
        market = market_row(c, bis_data)
        index, _ = eq_jobs[c["iso2"]].result()
        reserves, _ = res_jobs[c["iso2"]].result()
        rating = rating_of(table, c)
        rows.append({**_brief(c), "growth": pick("NGDP_RPCH", y0), "growth_next": pick("NGDP_RPCH", y1),
                     "inflation": pick("PCPIPCH", y0), "current_account": pick("BCA_NGDPD", y0),
                     "fiscal_balance": pick("GGXCNL_NGDP", y0), "debt": pick("GGXWDG_NGDP", y0),
                     "cpi": market["cpi"], "cpi_month": market["cpi_month"], "rate": market["rate"],
                     "real_rate": market["real_rate"], "fx_ytd": (market["fx"] or {}).get("ytd_pct"),
                     "equity_ytd": (index or {}).get("ytd_pct"), "equity_symbol": c["index"],
                     "reserves_months": (reserves or {}).get("value"), "reserves_year": (reserves or {}).get("year"),
                     "sp": (rating["SP"] or {}).get("rating"), "crp": (premiums.get(c["iso2"]) or {}).get("crp")})
    sources["weo"] = next((job.result()[1] for job in weo_jobs.values() if job.result()[1].get("error")),
                          weo_jobs["NGDP_RPCH"].result()[1])
    failed_eq = [c["iso2"] for c in countries if eq_jobs[c["iso2"]].result()[1].get("error")]
    failed_wb = [c["iso2"] for c in countries if res_jobs[c["iso2"]].result()[1].get("error")]
    sources["index"] = next((j.result()[1] for j in eq_jobs.values() if not j.result()[1].get("error")), _ok("Yahoo", None, True))
    sources["reserves"] = next((j.result()[1] for j in res_jobs.values() if not j.result()[1].get("error")),
                               _ok("World Bank", None, True))
    return {"set": which, "as_of": today.isoformat(), "year": today.year, "rows": rows, "sources": sources,
            "failed": {"index": failed_eq, "reserves": failed_wb}, "fixture": config.MODE == "fixtures"}


ROUTES_GET = [(r"^/api/coun$", h_list), (r"^/api/coun/([^/]{2,40})$", h_country), (r"^/api/emrv$", h_compare)]
