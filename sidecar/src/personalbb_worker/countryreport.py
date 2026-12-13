"""EIU: a country report in the shape of an Economist Intelligence Unit country summary, built from free official and
open data (docs/eiu.md). No analyst text and no composite score is made up: every sentence is a template filled with
numbers shown on the same page.

GET /api/eiu/<country>     ISO-2, ISO-3 or name (BR, BRA, Brasil); EMU for the euro area

  forecasts     the ECFC grid (ecfc.py): IMF, OECD, European Commission, ECB, Fed, SPF, BCB Focus per year with the
                median, plus the World Bank's Global Economic Prospects for real GDP
  outlook       IMF World Economic Outlook, the year before to four years ahead
  risk          indicators by the five risk areas an EIU country report rates (sovereign, currency, banking,
                political, economic structure): agency ratings (Wikipedia's list), Damodaran's country risk premium,
                BIS policy rate, CPI and currency, World Bank reserves, banking, debt and governance (WGI) measures and
                the V-Dem electoral democracy index (through Our World in Data)
  narrative     pt/en sentences computed from the above

Private assessments (Coface, Allianz Trade, OECD's export-credit classification) are not read: their terms forbid
extraction or the site refuses automated requests (checked 2026-12-12)."""

import csv
import io
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from . import config, countrypanel, countryref, ecfc, eqrp, macrofetch
from .kvcache import cached
from .net import SourceError, cached_file, get_json, now_iso
from .sources import energyfeeds as feeds

WB_API = "https://api.worldbank.org/v2"
WB_PAGE = "https://data.worldbank.org/"
GEP_PAGE = "https://www.worldbank.org/en/publication/global-economic-prospects"
GEP_INDICATOR = "NYGDPMKTPKDZ"  # real GDP growth, constant 2010-19 prices (source 27, Global Economic Prospects)
VDEM_PAGE = "https://ourworldindata.org/grapher/electoral-democracy-index"
VDEM_CSV = VDEM_PAGE + ".csv?csvType=full"  # V-Dem through Our World in Data (CC BY 4.0), every country and year
WEO_PAGE = "https://www.imf.org/external/datamapper/datasets/WEO"
RATINGS_PAGE = "https://en.wikipedia.org/wiki/List_of_countries_by_credit_rating"
YEARS_BACK, YEARS_AHEAD = 1, 4
FORECAST_ROWS = ("gdp", "cpi", "unemp", "ca", "budget", "debt", "policy", "fx")
# World Bank indicators by risk area: (indicator, pt, en, unit)
BANKING = (("FB.AST.NPER.ZS", "Créditos inadimplentes", "Non-performing loans", "% da carteira / of loans"),
           ("FB.BNK.CAPA.ZS", "Capital dos bancos sobre ativos", "Bank capital to assets", "%"),
           ("FS.AST.PRVT.GD.ZS", "Crédito ao setor privado", "Credit to the private sector", "% PIB / GDP"))
EXTERNAL = (("FI.RES.TOTL.MO", "Reservas em meses de importação", "Reserves in months of imports", "meses / months"),
            ("FI.RES.TOTL.DT.ZS", "Reservas sobre a dívida externa", "Reserves over external debt", "%"),
            ("DT.DOD.DSTC.IR.ZS", "Dívida externa de curto prazo sobre reservas", "Short-term external debt over reserves", "%"))
STRUCTURE = (("DT.DOD.DECT.GN.ZS", "Dívida externa total", "External debt stock", "% RNB / GNI"),
             ("BX.KLT.DINV.WD.GD.ZS", "Investimento direto líquido (entrada)", "Foreign direct investment inflows", "% PIB / GDP"),
             ("NE.TRD.GNFS.ZS", "Comércio (exportações + importações)", "Trade (exports + imports)", "% PIB / GDP"),
             ("NY.GDP.TOTL.RT.ZS", "Rendas de recursos naturais", "Natural resource rents", "% PIB / GDP"))
AREAS = (("sovereign", "Risco soberano", "Sovereign risk"), ("currency", "Risco cambial", "Currency risk"),
         ("banking", "Risco bancário", "Banking sector risk"), ("political", "Risco político", "Political risk"),
         ("structure", "Estrutura econômica", "Economic structure"))


def resolve(word: str) -> dict:
    """{iso2, iso3, pt, en, names, panel} of a country; `panel` is countryref's record when the app tracks it."""
    iso2 = countryref.resolve(word)
    if iso2:
        c = countryref.COUNTRIES[iso2]
        return {"iso2": iso2, "iso3": c["iso3"], "pt": c["pt"], "en": c["en"], "names": list(c["names"]), "panel": c}
    c = ecfc.resolve(word)
    if c["iso3"] == "WLD":
        raise ValueError("EIU: escolha um país (ex.: BR, US, CHN, EMU) / choose a country (e.g. BR, US, CHN, EMU)")
    iso2 = "XM" if c["iso3"] == "EMU" else c["iso2"]
    if iso2 in countryref.COUNTRIES:
        return resolve(iso2)
    pt, en = c["name"]
    return {"iso2": iso2, "iso3": c["iso3"], "pt": pt, "en": en, "names": [en, pt], "panel": None}


# ------------------------------------------------------------------ forecasts

def parse_gep(payload) -> dict[str, float]:
    """{year: growth} of a World Bank API answer for the Global Economic Prospects series."""
    if not isinstance(payload, list) or len(payload) < 2 or not isinstance(payload[1], list):
        raise SourceError("World Bank", "resposta GEP em formato inesperado / unexpected GEP answer")
    return {str(r["date"]): round(float(r["value"]), 2) for r in payload[1] if r.get("value") is not None}


def gep(iso3: str) -> tuple[dict, str, bool]:
    if config.MODE == "fixtures":
        y = date.today().year
        return {str(a): round(2 + 0.1 * (a - y), 2) for a in range(y - 2, y + 3)}, now_iso(), False
    url = f"{WB_API}/country/{iso3}/indicator/{GEP_INDICATOR}?source=27&format=json&per_page=60"
    return cached(f"eiu:gep:{iso3}", 7 * 86400, lambda: parse_gep(get_json(url, "World Bank", timeout=40)))


def forecast_grid(grid: dict | None, growth: dict, year: int) -> dict:
    """The ECFC annual grid cut to the year before and the next three, one row per indicator, each cell with the
    contributors' values and their median; the World Bank's GDP forecast joins the GDP cells (and the median)."""
    years = [str(y) for y in range(year - 1, year + 3)]
    keys = [c["key"] for c in (grid or {}).get("columns") or []]
    rows, seen = [], set()
    for section in (grid or {}).get("sections") or []:
        for row in section["rows"]:
            if row["id"] not in FORECAST_ROWS:
                continue
            cells = []
            for y in years:
                cell = row["cells"][keys.index(y)] if y in keys else {}
                values = dict(cell.get("contributors") or {})
                if row["id"] == "gdp" and y >= str(year) and growth.get(y) is not None:
                    values["wb"] = growth[y]
                actual = cell.get("kind") == "actual"
                value = cell.get("value") if actual or not values else median(list(values.values()))
                cells.append({"year": y, "kind": cell.get("kind") or "forecast", "value": value, "values": values})
            if any(c["value"] is not None for c in cells):
                seen.update(k for c in cells for k in c["values"])
                rows.append({"id": row["id"], "label": row["label"], "unit": row["unit"], "digits": row["digits"], "cells": cells})
    names = {k: v["name"] for k, v in ((grid or {}).get("sources") or {}).items()}
    names.update({k: ecfc.CONTRIBUTORS[k][0] for k in seen if k in ecfc.CONTRIBUTORS and k not in names})
    names["wb"] = "World Bank GEP"
    return {"years": years, "rows": rows, "contributors": {k: names.get(k, k) for k in sorted(seen)}}


def median(values: list[float]) -> float | None:
    if not values:
        return None
    s = sorted(values)
    m = len(s) // 2
    return round(s[m] if len(s) % 2 else (s[m - 1] + s[m]) / 2, 4)


def outlook(country: dict, year: int, errors: list) -> dict:
    """IMF WEO, the year before to four years ahead; values from the current year on are projections."""
    years = list(range(year - YEARS_BACK, year + YEARS_AHEAD + 1))
    code = countrypanel.WEO_CODE.get(country["iso2"], country["iso3"])
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {ind: pool.submit(countrypanel.weo, ind) for ind, *_ in countrypanel.MACRO}
    rows = []
    for ind, pt, en, unit in countrypanel.MACRO:
        data, meta = jobs[ind].result()
        if meta.get("error") and meta["error"] not in errors:
            errors.append(f"IMF: {meta['error']}")
        series = data.get(code) or {}
        values = [None if series.get(str(y)) is None else round(series[str(y)], 2) for y in years]
        if any(v is not None for v in values):
            rows.append({"id": ind, "pt": pt, "en": en, "unit": unit, "values": values})
    return {"years": years, "forecast_from": year, "rows": rows, "source": "IMF World Economic Outlook", "url": WEO_PAGE}


# ------------------------------------------------------------------ risk indicators

def item(pt: str, en: str, value, unit: str = "", when=None, source: str = "", url: str | None = None,
         computed: bool = False, note: str | None = None) -> dict | None:
    """One indicator row; None when there is no value (nothing is shown as zero)."""
    if value is None or value == "":
        return None
    return {"pt": pt, "en": en, "value": value, "unit": unit, "date": None if when is None else str(when), "source": source,
            "url": url, "computed": computed, "note": note}


def bank_items(rows: tuple, iso3: str, errors: list) -> list:
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [(r, pool.submit(countrypanel.world_bank, r[0], iso3)) for r in rows]
    out = []
    for (indicator, pt, en, unit), job in jobs:
        value, meta = job.result()
        if meta.get("error"):
            errors.append(f"World Bank {indicator}: {meta['error']}")
        out.append(item(pt, en, value and value["value"], unit, value and value["year"], "World Bank", WB_PAGE))
    return out


def governance(iso3: str) -> list[dict]:
    """The six Worldwide Governance Indicators of one country (countrypanel's parser, for any ISO-3)."""
    if config.MODE == "fixtures":
        return countrypanel.governance(iso3)[0]
    url = countrypanel.WGI_URL.format(countries=iso3, indicators=";".join(i for i, _, _ in countrypanel.WGI))
    data, _, _ = cached(f"eiu:wgi:{iso3}", 7 * 86400, lambda: countrypanel.parse_wgi(get_json(url, "World Bank", timeout=60)))
    out = []
    for ind, pt, en in countrypanel.WGI:
        series = (data.get(iso3) or {}).get(ind) or []
        if series:
            out.append({"id": ind, "pt": pt, "en": en, "value": series[0][1], "year": series[0][0]})
    return out


def parse_democracy(data: bytes, iso3: str) -> tuple[float, int] | None:
    """(index 0-1, year) of the newest year of one country in the grapher CSV (Entity, Code, Year, index, region)."""
    reader = csv.reader(io.StringIO(data.decode("utf-8-sig", "replace")))
    if (next(reader, None) or [])[:3] != ["Entity", "Code", "Year"]:
        raise SourceError("OWID", "formato do CSV mudou / CSV format changed")
    best = None
    for row in reader:
        if len(row) > 3 and row[1] == iso3 and row[3]:
            year = int(row[2])
            if best is None or year > best[1]:
                best = (round(float(row[3]), 3), year)
    return best


def democracy(iso3: str) -> tuple[float, int] | None:
    """(V-Dem electoral democracy index 0-1, year), the newest year."""
    if config.MODE == "fixtures":
        return 0.7, date.today().year - 1
    path, _ = cached_file(VDEM_CSV, "OWID", "vdem-electoral-democracy.csv", 30 * 86400)
    return parse_democracy(path.read_bytes(), iso3)


def sovereign_items(country: dict, errors: list) -> tuple[list, dict]:
    table, meta = countrypanel.ratings()
    if meta.get("error"):
        errors.append(f"Ratings: {meta['error']}")
    ratings = countrypanel.rating_of(table, country["panel"] or {"names": country["names"]})
    out = []
    for agency, label in (("SP", "S&P"), ("FITCH", "Fitch"), ("MOODYS", "Moody's")):
        r = ratings.get(agency)
        out.append(item(f"Rating {label}", f"{label} rating", r and r["rating"], r and (r.get("outlook") or "") or "",
                        r and r.get("date"), "Wikipedia", RATINGS_PAGE))
    premium, pmeta = eqrp.countries_table()
    if pmeta.get("error"):
        errors.append(f"Damodaran: {pmeta['error']}")
    p = eqrp.by_iso2(premium).get(country["iso2"])
    if p:
        out.append(item("Prêmio de risco país", "Country risk premium", p.get("crp"), "%", None, "Damodaran",
                        "https://pages.stern.nyu.edu/~adamodar/", note="estimativa / estimate"))
    return out, ratings


def market_items(country: dict, errors: list) -> tuple[list, dict]:
    if not country["panel"]:
        return [], {}
    data, sources = countrypanel._bis(countrypanel._areas())
    errors.extend(f"BIS {k}: {m['error']}" for k, m in sources.items() if m.get("error"))
    m = countrypanel.market_row(country["panel"], data)
    target = country["panel"]["target"]
    goal = f"meta / target {target['mid']:g}%" if target and target.get("mid") is not None else None
    fx = m.get("fx") or {}
    return [item("Juro básico", "Policy rate", m.get("rate"), "%", m.get("rate_date"), "BIS", "https://data.bis.org/topics/CBPOL"),
            item("Inflação (12 meses)", "Inflation (12 months)", m.get("cpi"), "%", m.get("cpi_month"), "BIS",
                 "https://data.bis.org/topics/CPI", note=goal),
            item("Juro real", "Real rate", m.get("real_rate"), "%", m.get("rate_date"), "BIS", computed=True),
            item("Moeda contra o dólar no ano", "Currency vs the dollar, year to date", fx.get("ytd_pct"), "%", fx.get("date"), "BIS",
                 "https://data.bis.org/topics/XRU", computed=True, note="positivo = moeda mais forte / positive = stronger")], m


def political_items(country: dict, errors: list) -> tuple[list, dict]:
    out, facts = [], {}
    if country["iso3"] == "EMU":  # neither series has a euro-area aggregate
        return out, facts
    try:
        for g in governance(country["iso3"]):
            out.append(item(g["pt"], g["en"], g["value"], "-2,5 a +2,5", g["year"], "World Bank WGI", countrypanel.WGI_PAGE))
            if g["id"] == "GOV_WGI_PV.EST":
                facts["stability"] = (g["value"], g["year"])
    except (SourceError, ValueError, KeyError) as e:
        errors.append(f"WGI: {e}")
    try:
        d = democracy(country["iso3"])
    except (SourceError, ValueError, KeyError) as e:
        d = None
        errors.append(f"V-Dem: {e}")
    if d:
        facts["democracy"] = d
        out.append(item("Índice de democracia eleitoral (V-Dem)", "Electoral democracy index (V-Dem)", d[0], "0 a 1", d[1],
                        "V-Dem / Our World in Data", VDEM_PAGE))
    return out, facts


# ------------------------------------------------------------------ narrative

def _fmt(v: float, digits: int = 1, comma: bool = True) -> str:
    s = f"{v:.{digits}f}"
    return s.replace(".", ",") if comma else s


def _pair(pt: str, en: str) -> list[str]:
    return [pt, en]


def narrative(country: dict, year: int, look: dict, grid: dict, ratings: dict, facts: dict) -> list[list[str]]:
    """Sentences in [pt, en], each built only from numbers present in the report."""
    out: list[list[str]] = []
    rows = {r["id"]: r for r in look["rows"]}

    def weo(ind, y):
        r = rows.get(ind)
        return None if not r or y not in look["years"] else r["values"][look["years"].index(y)]

    cells = {r["id"]: {c["year"]: c for c in r["cells"]} for r in grid["rows"]}
    gdp = cells.get("gdp", {})
    now, nxt = gdp.get(str(year), {}).get("value"), gdp.get(str(year + 1), {}).get("value")
    if now is not None and nxt is not None:
        n = len(gdp[str(year)]["values"])
        diff = round(nxt, 1) - round(now, 1)
        move = ("acelera", "accelerates") if diff > 0.05 else ("desacelera", "slows") if diff < -0.05 else ("fica estável", "holds steady")
        same = abs(diff) <= 0.05
        path_pt = f"em {_fmt(nxt)}% em {year + 1} como em {year}" if same else f"de {_fmt(now)}% em {year} para {_fmt(nxt)}% em {year + 1}"
        path_en = (f"at {_fmt(nxt, comma=False)}% in {year + 1} as in {year}" if same else
                   f"from {_fmt(now, comma=False)}% in {year} to {_fmt(nxt, comma=False)}% in {year + 1}")
        out.append(_pair(f"Atividade: o PIB real {move[0]} {path_pt} (mediana de {n} previsores).",
                         f"Activity: real GDP {move[1]} {path_en} (median of {n} forecasters)."))
    path = [weo("NGDP_RPCH", y) for y in range(year, year + YEARS_AHEAD + 1)]
    path = [v for v in path if v is not None]
    if len(path) > 2:
        avg = sum(path) / len(path)
        out.append(_pair(f"Médio prazo: o FMI projeta crescimento médio de {_fmt(avg)}% ao ano entre {year} e {year + len(path) - 1}.",
                         f"Medium term: the IMF projects average growth of {_fmt(avg, comma=False)}% a year from {year} to {year + len(path) - 1}."))
    cpi = cells.get("cpi", {}).get(str(year), {}).get("value")
    if cpi is not None:
        target = (country["panel"] or {}).get("target")
        goal = (target or {}).get("mid")
        rel_pt = rel_en = ""
        if goal is not None:
            side = ("acima", "above") if cpi > goal + 0.05 else ("abaixo", "below") if cpi < goal - 0.05 else ("em linha com", "in line with")
            rel_pt = f", {side[0]} da meta de {_fmt(goal)}%" if side[0] != "em linha com" else f", em linha com a meta de {_fmt(goal)}%"
            rel_en = f", {side[1]} the {_fmt(goal, comma=False)}% target"
        out.append(_pair(f"Preços: inflação esperada de {_fmt(cpi)}% em {year}{rel_pt}.",
                         f"Prices: inflation expected at {_fmt(cpi, comma=False)}% in {year}{rel_en}."))
    d0, d1 = weo("GGXWDG_NGDP", year), weo("GGXWDG_NGDP", year + YEARS_AHEAD)
    bal = weo("GGXCNL_NGDP", year)
    if d0 is not None and d1 is not None:
        move = ("sobe", "rises") if d1 > d0 + 0.5 else ("cai", "falls") if d1 < d0 - 0.5 else ("fica estável", "holds steady")
        extra_pt = "" if bal is None else f"; resultado fiscal de {_fmt(bal)}% do PIB em {year}"
        extra_en = "" if bal is None else f"; fiscal balance of {_fmt(bal, comma=False)}% of GDP in {year}"
        out.append(_pair(f"Fiscal: a dívida bruta {move[0]} de {_fmt(d0)}% para {_fmt(d1)}% do PIB até {year + YEARS_AHEAD} (FMI){extra_pt}.",
                         f"Fiscal: gross debt {move[1]} from {_fmt(d0, comma=False)}% to {_fmt(d1, comma=False)}% of GDP by {year + YEARS_AHEAD} (IMF){extra_en}."))
    ca = weo("BCA_NGDPD", year)
    if ca is not None:
        kind = ("superávit", "surplus") if ca >= 0 else ("déficit", "deficit")
        out.append(_pair(f"Setor externo: {kind[0]} em conta corrente de {_fmt(abs(ca))}% do PIB em {year}.",
                         f"External: a current account {kind[1]} of {_fmt(abs(ca), comma=False)}% of GDP in {year}."))
    given = [f"{label} {r['rating']}" for agency, label in (("SP", "S&P"), ("FITCH", "Fitch"), ("MOODYS", "Moody's"))
             if (r := ratings.get(agency)) and r.get("rating")]
    if given:
        out.append(_pair(f"Crédito soberano: {', '.join(given)}.", f"Sovereign credit: {', '.join(given)}."))
    pol_pt, pol_en = [], []
    if "stability" in facts:
        v, y = facts["stability"]
        side = ("acima", "above") if v >= 0 else ("abaixo", "below")
        pol_pt.append(f"estabilidade política de {_fmt(v, 2)} ({side[0]} da média mundial, WGI {y})")
        pol_en.append(f"political stability of {_fmt(v, 2, False)} ({side[1]} the world average, WGI {y})")
    if "democracy" in facts:
        v, y = facts["democracy"]
        pol_pt.append(f"democracia eleitoral {_fmt(v, 2)} de 1 (V-Dem {y})")
        pol_en.append(f"electoral democracy {_fmt(v, 2, False)} of 1 (V-Dem {y})")
    if pol_pt:
        out.append(_pair("Política: " + " e ".join(pol_pt) + ".", "Politics: " + " and ".join(pol_en) + "."))
    return out


# ------------------------------------------------------------------ route

def h_eiu(q, word):
    country = resolve(word)
    today = macrofetch._today()
    year = today.year
    errors: list = []
    ecfc_key = "EMU" if country["iso3"] == "EMU" else country["iso3"]
    with ThreadPoolExecutor(max_workers=6) as pool:
        grid_job = pool.submit(ecfc.h_ecfc, {"country": ecfc_key})
        gep_job = pool.submit(gep, country["iso3"])
        look_job = pool.submit(outlook, country, year, errors)
        sov_job = pool.submit(sovereign_items, country, errors)
        mkt_job = pool.submit(market_items, country, errors)
        pol_job = pool.submit(political_items, country, errors)
        bank_job = pool.submit(bank_items, BANKING, country["iso3"], errors)
        ext_job = pool.submit(bank_items, EXTERNAL, country["iso3"], errors)
        str_job = pool.submit(bank_items, STRUCTURE, country["iso3"], errors)
    grid = None
    try:
        grid = grid_job.result()
    except (SourceError, LookupError, ValueError) as e:
        errors.append(f"ECFC: {e}")
    growth, gep_at, gep_stale = {}, None, False
    if country["iso3"] != "EMU":
        try:
            growth, gep_at, gep_stale = gep_job.result()
        except (SourceError, ValueError, KeyError) as e:
            errors.append(f"World Bank GEP: {e}")
    forecasts = forecast_grid(grid, growth, year)
    look = look_job.result()
    sovereign, ratings = sov_job.result()
    market, _ = mkt_job.result()
    political, facts = pol_job.result()
    by_area = {"sovereign": sovereign, "currency": market + ext_job.result(), "banking": bank_job.result(),
               "political": political, "structure": str_job.result()}
    risk = [{"id": key, "pt": pt, "en": en, "items": [x for x in by_area[key] if x]} for key, pt, en in AREAS]
    if not (look["rows"] or forecasts["rows"] or any(a["items"] for a in risk)):
        raise SourceError("EIU", "; ".join(errors) or "nenhuma fonte respondeu / no source answered")
    out = {"country": {"iso2": country["iso2"], "iso3": country["iso3"], "name_pt": country["pt"], "name_en": country["en"]},
           "as_of": today.isoformat(), "forecasts": forecasts, "outlook": look, "risk": risk,
           "narrative": narrative(country, year, look, forecasts, ratings, facts), "computed": True,
           "links": [{"name": "IMF WEO", "url": WEO_PAGE}, {"name": "World Bank GEP", "url": GEP_PAGE},
                     {"name": "V-Dem / OWID", "url": VDEM_PAGE}], "errors": errors}
    stamps = [x for x in ((grid or {}).get("ingested_at"), gep_at) if x]
    out.update(feeds.prov("IMF · OECD · European Commission · World Bank · BIS · V-Dem", WEO_PAGE, min(stamps, default=now_iso()),
                          gep_stale or bool((grid or {}).get("stale"))))
    return out


ROUTES_GET = [(r"^/api/eiu/([^/]{2,40})$", h_eiu)]
