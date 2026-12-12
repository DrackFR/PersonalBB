"""NRGP: physical energy prices, refining margins and geographic spreads.

Sources (all keyless):
- EIA daily spot prices (crude, refined products, propane) and Henry Hub spot: dnav spreadsheets.
- Yahoo Finance front-month futures for TTF, JKM and NYMEX natural gas, and EUR/USD (the only free LNG/European gas
  quotes found; they are futures, not physical spot, and are labelled so).
- World Bank Pink Sheet: monthly coal, LNG and gas benchmarks (no free daily physical coal or LNG price exists).
- ANP weekly pump prices for Brazil.

Cracks are computed from spot prices, US$ per barrel of crude (product US$/gal × 42):
  3-2-1 = (2·gasoline + 1·distillate − 3·crude) / 3; 2-1-1 = (gasoline + distillate − 2·crude) / 2.
They are gross indicative margins (no yields, fuel or freight). ROUTES_GET: /api/nrgp/spot, /history, /cracks,
/spreads, /global, /brazil."""

from datetime import date

from . import energymath as m
from .sources import energyfeeds as feeds

SPOT_PET = "PET_PRI_SPT_S1_D"
SPOT_NG = "NG_PRI_FUT_S1_D"
FIRST = "2019"
GAL = 42
MMBTU_PER_MWH = 3.412141633

# (id, EIA series key, table, group, unit, name pt, name en)
SPOT = (
    ("WTI", "RWTC", SPOT_PET, "crude", "US$/bbl", "Petróleo WTI (Cushing)", "WTI crude (Cushing)"),
    ("BRENT", "RBRTE", SPOT_PET, "crude", "US$/bbl", "Petróleo Brent (FOB Europa)", "Brent crude (FOB Europe)"),
    ("GAS_NY", "EER_EPMRU_PF4_Y35NY_DPG", SPOT_PET, "gasoline", "US$/gal", "Gasolina NY Harbor", "NY Harbor gasoline"),
    ("GAS_GC", "EER_EPMRU_PF4_RGC_DPG", SPOT_PET, "gasoline", "US$/gal", "Gasolina Costa do Golfo", "Gulf Coast gasoline"),
    ("RBOB_LA", "EER_EPMRR_PF4_Y05LA_DPG", SPOT_PET, "gasoline", "US$/gal", "RBOB Los Angeles", "Los Angeles RBOB"),
    ("HO_NY", "EER_EPD2F_PF4_Y35NY_DPG", SPOT_PET, "distillate", "US$/gal", "Óleo de aquecimento NY", "NY Harbor heating oil"),
    ("ULSD_NY", "EER_EPD2DXL0_PF4_Y35NY_DPG", SPOT_PET, "distillate", "US$/gal", "Diesel ULSD NY", "NY Harbor ULSD"),
    ("ULSD_GC", "EER_EPD2DXL0_PF4_RGC_DPG", SPOT_PET, "distillate", "US$/gal", "Diesel ULSD Golfo", "Gulf Coast ULSD"),
    ("CARB_LA", "EER_EPD2DC_PF4_Y05LA_DPG", SPOT_PET, "distillate", "US$/gal", "Diesel CARB Los Angeles", "Los Angeles CARB diesel"),
    ("JET_GC", "EER_EPJK_PF4_RGC_DPG", SPOT_PET, "jet", "US$/gal", "Querosene de aviação Golfo", "Gulf Coast jet fuel"),
    ("PROPANE", "EER_EPLLPA_PF4_Y44MB_DPG", SPOT_PET, "ngl", "US$/gal", "Propano Mont Belvieu", "Mont Belvieu propane"),
    ("HENRYHUB", "RNGWHHD", SPOT_NG, "gas", "US$/MMBtu", "Gás Henry Hub", "Henry Hub gas"),
)

# (id, name pt, name en, legs, formula)
CRACKS = (
    ("321_GC", "3-2-1 Golfo (vs WTI)", "3-2-1 Gulf Coast (vs WTI)", ("GAS_GC", "ULSD_GC", "WTI"), "321"),
    ("211_GC", "2-1-1 Golfo (vs WTI)", "2-1-1 Gulf Coast (vs WTI)", ("GAS_GC", "ULSD_GC", "WTI"), "211"),
    ("321_NY", "3-2-1 NY Harbor (vs Brent)", "3-2-1 NY Harbor (vs Brent)", ("GAS_NY", "ULSD_NY", "BRENT"), "321"),
    ("211_NY", "2-1-1 NY Harbor (vs Brent)", "2-1-1 NY Harbor (vs Brent)", ("GAS_NY", "ULSD_NY", "BRENT"), "211"),
    ("321_LA", "3-2-1 Los Angeles (vs Brent)", "3-2-1 Los Angeles (vs Brent)", ("RBOB_LA", "CARB_LA", "BRENT"), "321"),
    ("GAS_GC", "Gasolina Golfo − WTI", "Gulf gasoline − WTI", ("GAS_GC", "WTI"), "one"),
    ("ULSD_GC", "Diesel Golfo − WTI", "Gulf ULSD − WTI", ("ULSD_GC", "WTI"), "one"),
    ("JET_GC", "Querosene Golfo − WTI", "Gulf jet − WTI", ("JET_GC", "WTI"), "one"),
    ("HO_NY", "Aquecimento NY − Brent", "NY heating oil − Brent", ("HO_NY", "BRENT"), "one"),
)
FORMULA = {"321": lambda g, d, c: (2 * g * GAL + d * GAL - 3 * c) / 3,
           "211": lambda g, d, c: (g * GAL + d * GAL - 2 * c) / 2,
           "one": lambda p, c: p * GAL - c}

PINK = (("coal_au", "Coal, Australian", "Carvão Austrália (Newcastle)", "Coal Australia (Newcastle)"),
        ("coal_za", "Coal, South African", "Carvão África do Sul", "Coal South Africa"),
        ("oil_avg", "Crude oil, average", "Petróleo (média Brent/Dubai/WTI)", "Crude oil (Brent/Dubai/WTI average)"),
        ("gas_us", "Natural gas, US", "Gás EUA (Henry Hub)", "US gas (Henry Hub)"),
        ("gas_eu", "Natural gas, Europe", "Gás Europa (TTF)", "European gas (TTF)"),
        ("lng_jp", "Liquefied natural gas, Japan", "GNL Japão (importação)", "LNG Japan (import)"))

PUMPS = (("GASOLINA", "Gasolina comum", "Regular gasoline", "R$/L"), ("GASOLINA ADITIVADA", "Gasolina aditivada", "Premium gasoline", "R$/L"),
         ("ETANOL", "Etanol hidratado", "Hydrous ethanol", "R$/L"), ("DIESEL", "Diesel S500", "Diesel S500", "R$/L"),
         ("DIESEL S10", "Diesel S10", "Diesel S10", "R$/L"), ("GNV", "GNV", "CNG", "R$/m³"))


def _spot(errors: list) -> tuple[dict, str | None, bool]:
    """{id: obs} of every spot series, with the oldest ingest time and whether any copy is stale."""
    out, when, stale = {}, [], False
    for table, db in ((SPOT_PET, "pet"), (SPOT_NG, "ng")):
        got = feeds.attempt(errors, feeds.eia_xls, db, table, FIRST)
        if got is None:
            continue
        data, ingested, old = got
        when.append(ingested)
        stale = stale or old
        for sid, key, t, *_ in SPOT:
            if t == table and key in data:
                out[sid] = data[key]["obs"]
    if not out:
        raise feeds.SourceError(feeds.EIA, "; ".join(errors) or "sem preços / no prices")
    return out, min(when), stale


def _prov(ingested, stale) -> dict:
    return feeds.prov(feeds.EIA, feeds.xls_page("pet", SPOT_PET), ingested, stale)


def h_spot(q):
    errors: list = []
    data, ingested, stale = _spot(errors)
    rows = []
    for sid, key, table, group, unit, pt, en in SPOT:
        if sid not in data:
            continue
        rows.append({"id": sid, "group": group, "unit": unit, "name_pt": pt, "name_en": en, "series": key,
                     **m.changes(data[sid]), "spark": [v for _, v in m.pairs(data[sid])[-120:]]})
    return {"rows": rows, "errors": errors, **_prov(ingested, stale)}


def _since(q, default_years: int = 3) -> str:
    raw = (q.get("from") or "").strip()
    if raw:
        try:
            return date.fromisoformat(raw).isoformat()
        except ValueError:
            raise ValueError("from: use AAAA-MM-DD / use YYYY-MM-DD") from None
    return f"{date.today().year - default_years}-01-01"


def h_history(q):
    meta = {s[0]: s for s in SPOT}
    ids = [i.strip().upper() for i in (q.get("ids") or "BRENT,WTI").split(",") if i.strip()]
    unknown = [i for i in ids if i not in meta]
    if unknown:
        raise ValueError(f"ids: {', '.join(unknown)} — use {', '.join(meta)}")
    since = _since(q)
    errors: list = []
    data, ingested, stale = _spot(errors)
    series = [{"id": i, "name_pt": meta[i][5], "name_en": meta[i][6], "unit": meta[i][4], "points": m.thin(m.points(data[i], since))}
              for i in ids if i in data]
    return {"series": series, "from": since, "errors": errors, **_prov(ingested, stale)}


def cracks(data: dict) -> list[dict]:
    """Daily crack series from {spot id: obs}; a day needs every leg."""
    out = []
    for cid, pt, en, legs, kind in CRACKS:
        if not all(leg in data for leg in legs):
            continue
        out.append({"id": cid, "kind": kind, "name_pt": pt, "name_en": en, "unit": "US$/bbl", "legs": list(legs),
                    "obs": m.combine([data[leg] for leg in legs], FORMULA[kind])})
    return out


def _series_out(x: dict, since: str) -> dict:
    """A computed daily series as route output: changes, average of the window and thinned points."""
    obs = x.pop("obs")
    window = [v for k, v in m.pairs(obs) if k >= since]
    return {**x, **m.changes(obs), "avg": sum(window) / len(window) if window else None,
            "points": m.thin(m.points(obs, since))}


def h_cracks(q):
    since = _since(q)
    errors: list = []
    data, ingested, stale = _spot(errors)
    return {"rows": [_series_out(x, since) for x in cracks(data)], "from": since, "computed": True,
            "errors": errors, **_prov(ingested, stale)}


def spreads(spot: dict, fut: dict) -> list[dict]:
    """Geographic and inter-market spreads; `fut` = {symbol: {day: close}} (TTF=F, JKM=F, NG=F, EURUSD=X)."""
    out = []

    def add(sid, pt, en, unit, legs, fn, basis):
        if all(x for x in legs):
            out.append({"id": sid, "name_pt": pt, "name_en": en, "unit": unit, "basis": basis, "obs": m.combine(legs, fn)})

    diff = lambda a, b: a - b  # noqa: E731
    add("BRENT_WTI", "Brent − WTI", "Brent − WTI", "US$/bbl", [spot.get("BRENT"), spot.get("WTI")], diff, "spot")
    add("GAS_NY_GC", "Gasolina NY − Golfo", "Gasoline NY − Gulf", "US$/gal", [spot.get("GAS_NY"), spot.get("GAS_GC")], diff, "spot")
    add("ULSD_NY_GC", "Diesel NY − Golfo", "ULSD NY − Gulf", "US$/gal", [spot.get("ULSD_NY"), spot.get("ULSD_GC")], diff, "spot")
    add("LA_GC", "Gasolina LA (RBOB) − Golfo", "LA RBOB − Gulf gasoline", "US$/gal", [spot.get("RBOB_LA"), spot.get("GAS_GC")], diff, "spot")
    ttf, fx, jkm, hh = fut.get("TTF=F"), fut.get("EURUSD=X"), fut.get("JKM=F"), fut.get("NG=F")
    ttf_usd = m.combine([ttf, fx], lambda t, f: t * f / MMBTU_PER_MWH) if ttf and fx else None
    add("TTF_HH", "TTF (Europa) − Henry Hub", "TTF (Europe) − Henry Hub", "US$/MMBtu", [ttf_usd, hh], diff, "futures")
    add("JKM_HH", "JKM (Ásia) − Henry Hub", "JKM (Asia) − Henry Hub", "US$/MMBtu", [jkm, hh], diff, "futures")
    add("JKM_TTF", "JKM (Ásia) − TTF (Europa)", "JKM (Asia) − TTF (Europe)", "US$/MMBtu", [jkm, ttf_usd], diff, "futures")
    return out


def h_spreads(q):
    since = _since(q, 2)
    errors: list = []
    spot, ingested, stale = {}, None, False
    got = feeds.attempt(errors, _spot, errors)
    if got:
        spot, ingested, stale = got
    fut = feeds.attempt(errors, feeds.yahoo_bars, ("TTF=F", "JKM=F", "NG=F", "EURUSD=X"))
    rows = [_series_out(x, since) for x in spreads(spot, fut[0] if fut else {})]
    if not rows:
        raise feeds.SourceError(feeds.EIA, "; ".join(errors) or "sem dados / no data")
    if fut:
        ingested, stale = min(x for x in (ingested, fut[1]) if x), stale or fut[2]
    return {"rows": rows, "from": since, "computed": True, "errors": errors,
            **feeds.prov("EIA (spot) · Yahoo Finance (futuros/futures TTF, JKM, NG)", feeds.xls_page("pet", SPOT_PET), ingested, stale)}


def h_global(q):
    data, ingested, stale = feeds.pink_monthly()
    since = f"{date.today().year - 8}-01"
    rows = []
    for rid, name, pt, en in PINK:
        s = data.get(name)
        if not s:
            continue
        rowsm = m.pairs(s["obs"])
        last, prev = rowsm[-1], rowsm[-2] if len(rowsm) > 1 else None
        year_ago = dict(rowsm).get(f"{int(last[0][:4]) - 1}{last[0][4:]}")
        rows.append({"id": rid, "name_pt": pt, "name_en": en, "unit": s["unit"], "date": last[0], "last": last[1],
                     "m_pct": (last[1] / prev[1] - 1) * 100 if prev and prev[1] else None,
                     "y_pct": (last[1] / year_ago - 1) * 100 if year_ago else None,
                     "points": m.points(s["obs"], since, 2)})
    return {"rows": rows, **feeds.prov("World Bank Pink Sheet", "https://www.worldbank.org/en/research/commodity-markets", ingested, stale)}


def parity(cells: dict, week: str) -> list[dict]:
    """Ethanol / gasoline pump price ratio by state in one week (ethanol usually pays below about 70 %)."""
    out = []
    eth, gas = cells.get("ETANOL", {}).get(week, {}), cells.get("GASOLINA", {}).get(week, {})
    for uf in sorted(set(eth) & set(gas)):
        e, g = eth[uf], gas[uf]
        if e[1] and g[1] and g[0] > 0:
            pe, pg = e[0] / e[1], g[0] / g[1]
            out.append({"uf": uf, "ethanol": pe, "gasoline": pg, "ratio": pe / pg * 100})
    return out


def h_brazil(q):
    got = feeds.anp_pumps()
    cells, meta = got["cells"], got["meta"]
    rows, weeks_seen = [], set()
    for product, pt, en, unit in PUMPS:
        by_week = cells.get(product) or {}
        br = {w: v["BR"][0] / v["BR"][1] for w, v in by_week.items() if v.get("BR") and v["BR"][1]}
        if not br:
            continue
        weeks = sorted(br)
        week = weeks[-1]
        weeks_seen.add(week)
        ufs = sorted(((v[0] / v[1], uf) for uf, v in by_week[week].items() if uf != "BR" and v[1]))
        ch = m.changes(br)
        rows.append({"id": product, "name_pt": pt, "name_en": en, "unit": unit, "date": week, "last": br[week],
                     "w_pct": ch["w_pct"], "m_pct": ch["m_pct"], "ytd_pct": ch["ytd_pct"],
                     "low": ufs[0][0] if ufs else None, "low_uf": ufs[0][1] if ufs else None,
                     "high": ufs[-1][0] if ufs else None, "high_uf": ufs[-1][1] if ufs else None,
                     "spark": [br[w] for w in weeks[-52:]]})
    week = max(weeks_seen) if weeks_seen else None
    # the running semester's file only appears when the semester closes: its 404 is expected, not a problem to show
    return {"rows": rows, "week": week, "parity": parity(cells, week) if week else [], "errors": [] if rows else got.get("errors") or [],
            **feeds.prov(meta["source"], meta.get("url"), meta.get("fetched_at"), meta.get("stale", False))}


ROUTES_GET = [
    (r"^/api/nrgp/spot$", h_spot),
    (r"^/api/nrgp/history$", h_history),
    (r"^/api/nrgp/cracks$", h_cracks),
    (r"^/api/nrgp/spreads$", h_spreads),
    (r"^/api/nrgp/global$", h_global),
    (r"^/api/nrgp/brazil$", h_brazil),
]
