"""AGRI: agriculture fundamentals per crop — world and U.S. balance sheets, Brazil crop estimates, markets and calendar.

Routes (all public data):
  GET /api/agri                        the crops and which sections each one has
  GET /api/agri/calendar?crop=         usual planting and harvest months (agri_calendar.py)
  GET /api/agri/<CROP>/balance?region= WASDE (sources/usda_wasde.py), USDA PSD for coffee/sugar/meats, CONAB balance
  GET /api/agri/<CROP>/brazil          CONAB survey by state vs the previous survey, IBGE LSPA
  GET /api/agri/<CROP>/market          CONAB prices, futures front month, World Bank Pink Sheet, Comex Stat export pace

Method:
- Stocks-to-use: world = ending stocks / domestic use (world exports are consumption elsewhere); a country = ending /
  total use, or / (domestic use + exports) where the table has no total.
- Revision = the value in the latest WASDE file minus the value in the previous one, same region, year and attribute.
- Export pace: complete months only (the running month is partial), year to date against the same months a year before.
- The Brazil price of a month is the simple average of the states that have a price that month (computed, not an
  official national price); CEPEA/ESALQ indicators are not downloaded (CC BY-NC licence, no open data file)."""

from datetime import date
from statistics import mean

from . import agri_calendar, config
from .net import SourceError, post_json
from .sources import conab_surveys as conab, sidra_lspa, usda_wasde as wasde

# key -> what each section reads. psd_file "grains"/"oilseeds" come from sources/usda_psd.py
CROPS: dict[str, dict] = {
    "SOJA": {"pt": "Soja", "en": "Soybeans", "wasde": True, "conab_balance": "SOJA", "survey": "SOJA", "price": ["SOJA"],
             "lspa": True, "comex": "SOJA", "futures": [("ZS=F", "US¢/bu")], "pink": ["Soybeans"]},
    "FARELO": {"pt": "Farelo de soja", "en": "Soybean meal", "wasde": True, "comex": "FARELO",
               "futures": [("ZM=F", "US$/st")], "pink": ["Soybean meal"]},
    "OLEO": {"pt": "Óleo de soja", "en": "Soybean oil", "wasde": True, "comex": "OLEO",
             "futures": [("ZL=F", "US¢/lb")], "pink": ["Soybean oil"]},
    "MILHO": {"pt": "Milho", "en": "Corn", "wasde": True, "conab_balance": "MILHO", "survey": "MILHO", "price": ["MILHO"],
              "lspa": True, "comex": "MILHO", "futures": [("ZC=F", "US¢/bu")], "pink": ["Maize"]},
    "TRIGO": {"pt": "Trigo", "en": "Wheat", "wasde": True, "conab_balance": "TRIGO", "survey": "TRIGO", "price": ["TRIGO"],
              "lspa": True, "comex": "TRIGO", "futures": [("ZW=F", "US¢/bu"), ("KE=F", "US¢/bu")],
              "pink": ["Wheat, US HRW", "Wheat, US SRW"]},
    "ARROZ": {"pt": "Arroz", "en": "Rice", "wasde": True, "conab_balance": "ARROZ", "survey": "ARROZ", "price": ["ARROZ"],
              "lspa": True, "comex": "ARROZ", "futures": [("ZR=F", "US$/cwt")], "pink": ["Rice, Thai 5%"]},
    "ALGODAO": {"pt": "Algodão", "en": "Cotton", "wasde": True, "conab_balance": "ALGODAO", "survey": "ALGODAO",
                "price": ["ALGODAO"], "lspa": True, "comex": "ALGODAO", "futures": [("CT=F", "US¢/lb")], "pink": ["Cotton, A Index"]},
    "CAFE": {"pt": "Café", "en": "Coffee", "psd": "CAFE", "survey": "coffee", "price": ["CAFE", "CONILON", "CAFE_ATACADO", "CONILON_ATACADO"], "lspa": True,
             "comex": "CAFE", "futures": [("KC=F", "US¢/lb")], "pink": ["Coffee, Arabica", "Coffee, Robusta"]},
    "ACUCAR": {"pt": "Açúcar e cana", "en": "Sugar and cane", "wasde": True, "psd": "ACUCAR", "survey": "cane",
               "price": ["ACUCAR"], "lspa": True, "comex": "ACUCAR", "futures": [("SB=F", "US¢/lb")], "pink": ["Sugar, world"]},
    "ETANOL": {"pt": "Etanol (cana e milho)", "en": "Ethanol (cane and corn)", "survey": "cane", "price": ["ETANOL"],
               "comex": "ETANOL", "pump": True},
    "BOI": {"pt": "Boi", "en": "Cattle and beef", "wasde": True, "psd": "BOI", "price": ["BOI"], "comex": "BOVINA",
            "futures": [("LE=F", "US¢/lb"), ("GF=F", "US¢/lb")], "pink": ["Beef"]},
    "SUINO": {"pt": "Suíno", "en": "Hogs and pork", "wasde": True, "psd": "SUINO", "price": ["SUINO"], "comex": "SUINO",
              "futures": [("HE=F", "US¢/lb")]},
    "FRANGO": {"pt": "Frango", "en": "Poultry", "wasde": True, "psd": "FRANGO", "price": ["FRANGO"], "comex": "FRANGO",
               "pink": ["Chicken"]},
}
# export headings sources/comexstat.py has no preset for
COMEX_EXTRA = {"ALGODAO": ("5201",), "TRIGO": ("1001",), "SUINO": ("0203",), "ETANOL": ("2207",), "OLEO": ("1507",), "ARROZ": ("1006",)}
REGIONS_FIRST = ("World", "United States", "Brazil", "Argentina", "China")
WASDE_RELEASES = 6


def crop(key: str) -> dict:
    c = CROPS.get((key or "").upper())
    if not c:
        raise ValueError(f"cultura: {' '.join(CROPS)} / crop: {' '.join(CROPS)}")
    return c


def catalogue(q: dict) -> dict:
    return {"crops": [{"key": k, "pt": c["pt"], "en": c["en"],
                       "balance": bool(c.get("wasde") or c.get("psd") or c.get("conab_balance")),
                       "brazil": bool(c.get("survey") or c.get("lspa")), "market": True,
                       "calendar": bool(agri_calendar.windows(k))} for k, c in CROPS.items()],
            "fixture": config.MODE == "fixtures"}


def calendar(q: dict) -> dict:
    key = (q.get("crop") or "").upper() or None
    if key:
        crop(key)
    return {"windows": agri_calendar.windows(key), "month": date.today().month,
            "sources": [{"name": agri_calendar.CONAB, "url": agri_calendar.CONAB_URL},
                        {"name": agri_calendar.NASS, "url": agri_calendar.NASS_URL}]}


# ------------------------------------------------------------------ balance sheets

def stocks_to_use(row: dict, world: bool) -> float | None:
    """Ending stocks over use, a fraction; None when either side is missing."""
    ending = row.get("ending")
    if ending is None:
        return None
    if world:
        use = row.get("domestic")
    else:
        use = row.get("use")
        if use is None:
            parts = [row.get("domestic"), row.get("exports")]
            use = None if any(p is None for p in parts) else sum(parts)
    return ending / use if use else None


def revisions(current: dict, previous: dict | None) -> dict:
    """{attr: current - previous} for the attributes both releases carry (rounded to the files' 2 decimals)."""
    if not previous:
        return {}
    return {a: round(v - previous[a], 3) for a, v in current.items() if a in previous}


def _wasde_region(releases: list[dict], key: str, scope: str, region: str) -> dict | None:
    name = f"{key}|{scope}|{region}"
    latest = releases[0]["t"].get(name)
    if not latest:
        return None
    previous = releases[1]["t"].get(name) if len(releases) > 1 else None
    world = region == "World"
    years = []
    for my in sorted(latest["v"]):
        row = latest["v"][my]
        prev = previous["v"].get(my) if previous else None
        stu = stocks_to_use(row, world)
        prev_stu = stocks_to_use(prev, world) if prev else None
        years.append({"my": my, "flag": latest["flags"].get(my, ""), **row, "stu": stu,
                      "rev": revisions(row, prev), "rev_stu": stu - prev_stu if stu is not None and prev_stu is not None else None})
    history = {}
    for my in sorted(latest["v"]):
        path = [{"ym": r["ym"], **r["t"][name]["v"][my]} for r in reversed(releases) if name in r["t"] and my in r["t"][name]["v"]]
        history[my] = path
    return {"region": region, "scope": scope, "units": latest["units"], "years": years, "history": history}


def _wasde_block(key: str, region: str, releases: list[dict]) -> dict | None:
    names = [n.split("|", 2) for n in releases[0]["t"] if n.split("|", 2)[0] == key]
    if not names:
        return None
    regions = sorted({r for _, scope, r in names if scope == "world"},
                     key=lambda r: (REGIONS_FIRST.index(r) if r in REGIONS_FIRST else len(REGIONS_FIRST), r))
    has_world, has_us = bool(regions), any(scope == "us" for _, scope, _ in names)
    asked = region.upper().replace(" ", "_")
    region = next((r for r in regions if r.upper().replace(" ", "_") == asked),
                  "World" if "World" in regions else (regions[0] if regions else "United States"))
    summary = []
    for r in regions:
        block = _wasde_region(releases[:2], key, "world", r)
        if block and block["years"]:
            last = block["years"][-1]
            summary.append({"region": r, **{k: last.get(k) for k in ("my", "flag", "production", "domestic", "exports", "ending", "stu", "rev", "rev_stu")}})
    return {"releases": [{"ym": r["ym"], "report": r["report"], "release_date": r["release_date"], "stale": r["stale"]} for r in releases],
            "regions": regions, "region": region,
            "world": _wasde_region(releases, key, "world", region) if has_world else None,
            "us": _wasde_region(releases, key, "us", "United States") if has_us else None,
            "summary": summary, "source": wasde.SOURCE, "url": wasde.PAGE, "ingested_at": releases[0]["ingested_at"]}


def psd_block(key: str, data: dict, years: int = 5) -> dict | None:
    """World (sum of the countries the file lists) and the main producers, last `years` marketing years."""
    code = wasde.PSD_CODES[key][1]
    by_attr: dict[str, dict[str, dict]] = {}
    for name, series in data["rows"].items():
        c, cc, attr = name.split("|")
        if c == code:
            by_attr.setdefault(attr, {})[cc] = series
    if "production" not in by_attr:
        return None
    all_years = sorted({y for s in by_attr["production"].values() for y in s})[-years:]

    def rows(pick) -> list[dict]:
        out = []
        for y in all_years:
            row = {"my": y}
            for attr, countries in by_attr.items():
                values = [s[y] for cc, s in countries.items() if y in s and pick(cc)]
                if values:
                    row[attr] = round(sum(values), 1)
            out.append(row)
        return out

    world = rows(lambda cc: True)
    for row in world:
        row["stu"] = stocks_to_use(row, True)
    top = sorted(by_attr["production"], key=lambda cc: -by_attr["production"][cc].get(all_years[-1], 0))[:6]
    for must in ("BR", "US"):
        if must in by_attr["production"] and must not in top:
            top.append(must)
    countries = []
    for cc in top:
        mine = rows(lambda x, cc=cc: x == cc)
        for row in mine:
            row["stu"] = stocks_to_use(row, False)
        countries.append({"code": cc, "name": data["names"].get(cc, cc), "years": mine})
    return {"unit": wasde.PSD_CODES[key][2], "years": all_years, "world": world, "countries": countries, "asof": data.get("asof"),
            "source": wasde.PSD_SOURCE, "url": wasde.PSD_PAGE, "note": "mundo = soma dos países do arquivo / world = sum of the file's countries"}


def conab_balance_rows(rows: list[dict], keep: int = 6) -> list[dict]:
    return [{**r, "stu": stocks_to_use(r, False)} for r in rows[-keep:]]


def balance(q: dict, key: str) -> dict:
    c = crop(key)
    out: dict = {"crop": key, "pt": c["pt"], "en": c["en"], "wasde": None, "psd": None, "conab": None, "errors": [],
                 "fixture": config.MODE == "fixtures"}
    if c.get("wasde"):
        try:
            out["wasde"] = _wasde_block(key, q.get("region") or "", wasde.releases(WASDE_RELEASES))
        except SourceError as e:
            out["errors"].append(f"WASDE: {e}")
    if c.get("psd"):
        try:
            data, ingested, stale = wasde.psd(wasde.PSD_CODES[c["psd"]][0])
            out["psd"] = psd_block(c["psd"], data)
            if out["psd"]:
                out["psd"].update(ingested_at=ingested, stale=stale)
        except SourceError as e:
            out["errors"].append(f"PSD: {e}")
    if c.get("conab_balance"):
        try:
            data, ingested, stale = conab.balance()
            rows = data.get(c["conab_balance"])
            if rows:
                out["conab"] = {"rows": conab_balance_rows(rows), "unit": "mil t / 1000 t", "source": conab.SOURCE,
                                "url": conab.PAGE, "ingested_at": ingested, "stale": stale}
        except SourceError as e:
            out["errors"].append(f"CONAB: {e}")
    return out


# ------------------------------------------------------------------ Brazil crop estimates

def _delta(now: float | None, before: float | None) -> tuple[float | None, float | None]:
    """(difference, fraction) of now against before."""
    if now is None or before is None:
        return None, None
    return now - before, (now / before - 1) if before else None


def survey_block(years: dict, per_ha_scale: float = 1.0) -> dict:
    """{year: {survey: {UF: [area, production]}}} -> latest year and survey by state against the previous survey and
    the year before, plus the path of the national total. Yield = production / area x per_ha_scale."""
    ordered = sorted(years)
    year = ordered[-1]
    surveys = sorted(years[year], key=int)
    last = surveys[-1]
    prev = surveys[-2] if len(surveys) > 1 else None
    before = ordered[-2] if len(ordered) > 1 else None
    base = (years[before].get(last) or years[before][max(years[before], key=int)]) if before else {}
    now_t, prev_t = years[year][last], years[year][prev] if prev else {}

    def total(table: dict) -> tuple[float | None, float | None]:
        if not table:
            return None, None
        return sum(v[0] for v in table.values()), sum(v[1] for v in table.values())

    def row(uf: str, now, prv, old) -> dict:
        area, prod = now
        d_prev, p_prev = _delta(prod, prv[1] if prv else None)
        d_year, p_year = _delta(prod, old[1] if old else None)
        return {"uf": uf, "area": area, "production": prod, "yield": prod / area * per_ha_scale if area else None,
                "vs_survey": d_prev, "vs_survey_pct": p_prev, "vs_year": d_year, "vs_year_pct": p_year,
                "area_vs_survey": _delta(area, prv[0] if prv else None)[0]}

    states = [row(uf, v, prev_t.get(uf), base.get(uf)) for uf, v in now_t.items() if v[0] or v[1]]
    states.sort(key=lambda r: -r["production"])
    br_prev, br_old = total(prev_t), total(base)
    brazil = row("BR", total(now_t), br_prev if prev else None, br_old if before else None)
    paths = {y: [{"survey": int(s), "area": total(years[y][s])[0], "production": total(years[y][s])[1]}
                 for s in sorted(years[y], key=int)] for y in ordered[-2:]}
    return {"year": year, "survey": int(last), "previous_survey": int(prev) if prev else None, "previous_year": before,
            "brazil": brazil, "states": states, "paths": paths}


def cane_block(years: dict) -> dict:
    """Cane survey by state (area mil ha, cane mil t, sugar mil t, ethanol 1000 L) and the national change."""
    ordered = sorted(years)
    year = ordered[-1]
    surveys = sorted(years[year], key=int)
    last, prev = surveys[-1], surveys[-2] if len(surveys) > 1 else None
    before = ordered[-2] if len(ordered) > 1 else None

    def total(table: dict | None) -> dict | None:
        if not table:
            return None
        return {k: sum(v[k] for v in table.values()) for k in next(iter(table.values()))}

    now = total(years[year][last])
    prv = total(years[year][prev]) if prev else None
    old = total(years[before].get(last) or years[before][max(years[before], key=int)]) if before else None
    states = [{"uf": uf, **v} for uf, v in years[year][last].items()]
    states.sort(key=lambda r: -r["cane"])
    return {"year": year, "survey": int(last), "previous_survey": int(prev) if prev else None, "previous_year": before,
            "brazil": now, "vs_survey": {k: now[k] - prv[k] for k in now} if prv else None,
            "vs_year": {k: now[k] - old[k] for k in now} if old else None, "states": states}


def brazil(q: dict, key: str) -> dict:
    c = crop(key)
    if not (c.get("survey") or c.get("lspa")):
        raise LookupError(f"sem estimativa de safra para {key} / no crop estimate for {key}")
    out: dict = {"crop": key, "pt": c["pt"], "en": c["en"], "conab": None, "cane": None, "lspa": None, "errors": [],
                 "fixture": config.MODE == "fixtures"}
    survey = c.get("survey")
    if survey:
        try:
            if survey == "cane":
                data, ingested, stale = conab.cane()
                out["cane"] = {**cane_block(data), "source": conab.SOURCE, "url": conab.PAGE, "ingested_at": ingested, "stale": stale}
            else:
                coffee = survey == "coffee"
                data, ingested, stale = conab.coffee() if coffee else conab.grains()
                years = data.get("CAFE" if coffee else survey)
                if years:
                    # coffee: hectares and 1000 bags -> bags/ha; grains: 1000 ha and 1000 t -> t/ha
                    out["conab"] = {**survey_block(years, 1000.0 if coffee else 1.0),
                                    "units": {"area": "ha" if coffee else "mil ha", "production": "mil sacas 60 kg" if coffee else "mil t",
                                              "yield": "sacas/ha" if coffee else "t/ha"},
                                    "source": conab.SOURCE, "url": conab.PAGE, "ingested_at": ingested, "stale": stale}
                    if coffee:
                        out["species"] = {sp: survey_block(data[sp], 1000.0)["brazil"] for sp in ("ARABICA", "CONILON") if sp in data}
        except SourceError as e:
            out["errors"].append(f"CONAB: {e}")
    if c.get("lspa"):
        try:
            months, ingested, stale = sidra_lspa.load(key)
            out["lspa"] = {"months": [{"month": m, **v} for m, v in months.items()], "covers": sidra_lspa.PRODUCTS[key][1],
                           "source": sidra_lspa.SOURCE, "url": sidra_lspa.PAGE, "ingested_at": ingested, "stale": stale}
        except SourceError as e:
            out["errors"].append(f"IBGE: {e}")
    return out


# ------------------------------------------------------------------ markets

def price_series(by_uf: dict[str, dict[str, float]], kg: float) -> dict:
    """{UF: {month: R$/kg}} -> latest price per state and the average of the states of each month, per market unit."""
    months = sorted({m for s in by_uf.values() for m in s})
    average = [{"month": m, "price": mean(s[m] * kg for s in by_uf.values() if m in s), "states": sum(m in s for s in by_uf.values())}
               for m in months]
    states = []
    for uf, s in by_uf.items():
        mine = sorted(s)
        last, prev = mine[-1], mine[-2] if len(mine) > 1 else None
        states.append({"uf": uf, "month": last, "price": s[last] * kg, "mom": s[last] / s[prev] - 1 if prev and s[prev] else None})
    states.sort(key=lambda r: r["uf"])
    last = average[-1] if average else None
    prev = average[-2] if len(average) > 1 else None
    return {"average": average, "states": states, "last": last,
            "mom": last["price"] / prev["price"] - 1 if last and prev and prev["price"] else None}


def export_pace(months: dict[str, list[float]], today: date) -> dict | None:
    """Complete months only: last month, year to date and 12 months against the same window one year before."""
    current = f"{today.year:04d}-{today.month:02d}"
    done = sorted(m for m in months if m < current)
    if not done:
        return None
    last = done[-1]
    year, month = int(last[:4]), int(last[5:7])

    def window(end_year: int, end_month: int, n: int) -> list[float] | None:
        keys = []
        y, m = end_year, end_month
        for _ in range(n):
            keys.append(f"{y:04d}-{m:02d}")
            y, m = (y - 1, 12) if m == 1 else (y, m - 1)
        if any(k not in months for k in keys):
            return None
        return [sum(months[k][0] for k in keys), sum(months[k][1] for k in keys)]

    def compare(n: int) -> dict:
        now, before = window(year, month, n), window(year - 1, month, n)
        return {"usd": now[0] if now else None, "kg": now[1] if now else None,
                "kg_pct": now[1] / before[1] - 1 if now and before and before[1] else None,
                "usd_pct": now[0] / before[0] - 1 if now and before and before[0] else None}

    return {"last_month": last, "month": compare(1), "ytd": compare(month), "r12": compare(12),
            "series": [{"month": m, "usd": months[m][0], "kg": months[m][1]} for m in done[-36:]]}


def exports(product: str, years: int = 4) -> dict:
    """Brazil's monthly exports of a crop: the presets of sources/comexstat.py, or an SH4 query of the same API."""
    from .kvcache import cached
    from .sources import comexstat
    if product in comexstat.PRODUCTS:
        got = comexstat.monthly(product, "export", years)
        return {"months": got["months"], "heading": "+".join(comexstat.PRODUCTS[product][3]), "fixture": got["fixture"], "meta": got["meta"]}
    codes = COMEX_EXTRA[product]
    today = date.today()
    start, end = f"{today.year - years:04d}-01", f"{today.year:04d}-{today.month:02d}"
    if config.MODE == "fixtures":
        return {"months": comexstat.synthetic(product, "export", today.year - years), "heading": "+".join(codes), "fixture": True,
                "meta": {"source": "FIXTURE (sintético)", "url": None, "fetched_at": None, "stale": False}}
    body = {"flow": "export", "monthDetail": True, "period": {"from": start, "to": end},
            "filters": [{"filter": "heading", "values": list(codes)}], "details": [], "metrics": ["metricFOB", "metricKG"]}
    data, ingested, stale = cached(f"agri:comex:{product}:{start}", comexstat.TTL,
                                   lambda: comexstat.parse(post_json(comexstat.URL, body, comexstat.SOURCE, idempotent=True)))
    return {"months": data, "heading": "+".join(codes), "fixture": False,
            "meta": {"source": comexstat.SOURCE, "url": comexstat.PAGE, "fetched_at": ingested, "stale": stale}}


def futures(symbols: list[tuple[str, str]], today: date) -> list[dict]:
    if config.MODE == "fixtures":
        return [{"symbol": s, "unit": u, "last": 100.0 + i, "pct": 0.01, "contract": None, "date": today.isoformat(),
                 "source": "FIXTURE (sintético)"} for i, (s, u) in enumerate(symbols)]
    from . import commodities
    quotes = commodities.yahoo_quotes([s for s, _ in symbols], today)
    return [{"symbol": s, "unit": u, **{k: quotes[s].get(k) for k in ("last", "pct", "contract", "date", "source")}}
            for s, u in symbols if s in quotes]


def pink(names: list[str], months: int = 36) -> list[dict]:
    if config.MODE == "fixtures":
        keys = [f"{date.today().year - 1}-{m:02d}" for m in range(1, 13)]
        return [{"name": n, "unit": "FIXTURE", "obs": [[k, 100.0 + i] for i, k in enumerate(keys)], "source": "FIXTURE (sintético)",
                 "stale": False} for n in names]
    from .sources import wbpink
    data, ingested, stale = wbpink.monthly()
    out = []
    for n in names:
        series = data.get(n)
        if series:
            obs = sorted(series["obs"].items())[-months:]
            out.append({"name": n, "unit": series["unit"], "obs": obs, "source": wbpink.SOURCE, "ingested_at": ingested, "stale": stale})
    return out


def parity(cells: dict) -> list[dict]:
    """Ethanol / gasoline pump price per state in the latest ANP week that has both; <= 0.70 favours ethanol."""
    ethanol, gasoline = cells.get("ETANOL") or {}, cells.get("GASOLINA") or {}
    weeks = sorted(set(ethanol) & set(gasoline))
    if not weeks:
        return []
    week = weeks[-1]
    out = []
    for uf, (total, n) in ethanol[week].items():
        other = gasoline[week].get(uf)
        if n and other and other[1]:
            e, g = total / n, other[0] / other[1]
            out.append({"uf": uf, "week": week, "ethanol": e, "gasoline": g, "ratio": e / g})
    return sorted(out, key=lambda r: (r["uf"] != "BR", r["ratio"]))


def market(q: dict, key: str) -> dict:
    c = crop(key)
    today = date.today()
    out: dict = {"crop": key, "pt": c["pt"], "en": c["en"], "prices": [], "futures": [], "pink": [], "exports": None,
                 "parity": None, "errors": [], "fixture": config.MODE == "fixtures"}
    if c.get("price"):
        try:
            data, ingested, stale = conab.prices()
            for name in c["price"]:
                if name in data:
                    _, level, unit, kg = conab.PRICES[name]
                    out["prices"].append({"product": name, "unit": unit, "level": "atacado / wholesale" if level == "ATAC" else "produtor / producer",
                                          **price_series(data[name], kg), "source": conab.SOURCE, "url": conab.PAGE,
                                          "ingested_at": ingested, "stale": stale})
        except SourceError as e:
            out["errors"].append(f"CONAB: {e}")
    for field, label, load in (("futures", "Yahoo", lambda: futures(c.get("futures") or [], today)),
                               ("pink", "Banco Mundial", lambda: pink(c.get("pink") or []) if c.get("pink") else [])):
        try:
            out[field] = load()
        except SourceError as e:
            out["errors"].append(f"{label}: {e}")
    if c.get("comex"):
        try:
            got = exports(c["comex"])
            pace = export_pace(got["months"], today)
            if pace:
                out["exports"] = {**pace, "heading": got["heading"], "fixture": got["fixture"], **got["meta"]}
        except SourceError as e:
            out["errors"].append(f"Comex Stat: {e}")
    if c.get("pump"):
        try:
            from .sources import anp
            got = anp.weekly(1)
            out["parity"] = {"states": parity(got["cells"]), "fixture": got["fixture"], **got["meta"]}
        except SourceError as e:
            out["errors"].append(f"ANP: {e}")
    return out


ROUTES_GET = [
    (r"^/api/agri$", catalogue),
    (r"^/api/agri/calendar$", calendar),
    (r"^/api/agri/([A-Z]+)/balance$", balance),
    (r"^/api/agri/([A-Z]+)/brazil$", brazil),
    (r"^/api/agri/([A-Z]+)/market$", market),
]
ROUTES_POST: list = []
