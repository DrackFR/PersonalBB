"""NRGP: physical energy prices, refining margins and geographic spreads.

Sources (all keyless):
- EIA daily spot prices (crude, refined products, propane) and Henry Hub spot: dnav spreadsheets.
- Yahoo Finance front-month futures for TTF, JKM and NYMEX natural gas, and EUR/USD (the only free LNG/European gas
  quotes found; they are futures, not physical spot, and are labelled so).
- World Bank Pink Sheet: monthly coal, LNG and gas benchmarks (no free daily physical coal or LNG price exists).
- ANP weekly pump prices for Brazil.

Cracks are computed from spot prices, US$ per barrel of crude (product US$/gal × 42):
  3-2-1 = (2·gasoline + 1·distillate − 3·crude) / 3; 2-1-1 = (gasoline + distillate − 2·crude) / 2.
They are gross indicative margins (no yields, fuel or freight).

Also: crude grades (/grades: EIA daily spot, Louisiana Light from the EIA Daily Prices page, Western Canadian Select
monthly from Alberta, Dubai monthly from the Pink Sheet), regional gas and power next-day prices (/hubs: EIA Daily
Prices, history accumulates from the first reading; Britain's physical System Average Price from National Gas; TTF and
JKM futures), every fuel in US$ per million Btu (/btu: approximate heat contents
of the EIA Monthly Energy Review, appendix A; coal by the heat rating of each benchmark), coal (/coal: EIA weekly basins,
ICE API2 daily settlements, Pink Sheet monthly) and relative value (/relval: ratios and spreads with their z-score
against one and five years, next to CFTC managed money positioning).

ROUTES_GET: /api/nrgp/spot, /history, /cracks, /spreads, /global, /brazil, /grades, /hubs, /btu, /coal, /relval."""

from datetime import date, timedelta

from . import energymath as m
from .sources import cftc, energymkts as mkts, energyfeeds as feeds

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


# ------------------------------------------------------------------ crude grades

# typical assay values (API gravity, sulphur %), for orientation only: each cargo differs
ASSAY = {"WTI": (39.6, 0.24), "BRENT": (38.3, 0.37), "LLS": (35.6, 0.37), "WCS": (20.5, 3.5), "DUBAI": (31.0, 2.0)}


def _monthly_mean(obs: dict) -> dict:
    by: dict = {}
    for d, v in m.pairs(obs):
        by.setdefault(d[:7], []).append(v)
    return {k: sum(x) / len(x) for k, x in by.items()}


def _grade(gid, pt, en, freq, obs: dict, brent: dict, source: str) -> dict:
    """One grade row; `diff` is the grade minus Brent on the grade's own last date (or month)."""
    rows = m.pairs(obs)
    last_day, last = rows[-1]
    base = brent.get(last_day)
    prev = rows[-2][1] if len(rows) > 1 else None
    api, sulphur = ASSAY.get(gid, (None, None))
    return {"id": gid, "name_pt": pt, "name_en": en, "freq": freq, "date": last_day, "last": last, "brent": base,
            "diff": last - base if base is not None else None, "chg": last - prev if prev is not None else None,
            "api_gravity": api, "sulphur": sulphur, "source": source, "points": m.thin(m.points(obs, f"{date.today().year - 3}"))}


def h_grades(q):
    errors: list = []
    spot, ingested, stale = _spot(errors)
    brent_d = dict(m.pairs(spot.get("BRENT") or {}))
    brent_m = _monthly_mean(spot.get("BRENT") or {})
    rows = []
    for sid, pt, en in (("BRENT", "Brent (FOB Europa)", "Brent (FOB Europe)"), ("WTI", "WTI (Cushing)", "WTI (Cushing)")):
        if spot.get(sid):
            rows.append(_grade(sid, pt, en, "D", spot[sid], brent_d, "EIA"))
    today = feeds.attempt(errors, mkts.eia_today)
    if today:
        data = today[0]
        cell = {x["area"]: x["price"] for x in data["spot"] if x["group"] == "crude"}
        if data.get("close") and cell.get("Louisiana Light") is not None:
            # the daily page prints its own Brent of the same close, so the differential compares like with like
            base = {data["close"]: cell.get("Brent")} if cell.get("Brent") is not None else {}
            rows.append(_grade("LLS", "Louisiana Light Sweet", "Louisiana Light Sweet", "D", {data["close"]: cell["Louisiana Light"]}, base,
                               "EIA Daily Prices"))
    alberta = feeds.attempt(errors, mkts.alberta_oil)
    if alberta:
        rows.append(_grade("WCS", "Western Canadian Select (Hardisty)", "Western Canadian Select (Hardisty)", "M", alberta[0]["WCS"], brent_m,
                           mkts.ALBERTA))
    pink = feeds.attempt(errors, feeds.pink_monthly)
    if pink and pink[0].get("Crude oil, Dubai"):
        rows.append(_grade("DUBAI", "Dubai (Fateh)", "Dubai (Fateh)", "M", pink[0]["Crude oil, Dubai"]["obs"], brent_m, "World Bank Pink Sheet"))
    return {"rows": rows, "errors": errors, "computed": True,
            **feeds.prov("EIA · Alberta Economic Dashboard · World Bank", feeds.xls_page("pet", SPOT_PET), ingested, stale)}


# ------------------------------------------------------------------ gas hubs

def _futures_usd(errors: list) -> dict:
    """{"TTF"|"JKM"|"HH_FUT": {day: US$/MMBtu}} from the front-month futures (TTF converted at the day's FX)."""
    got = feeds.attempt(errors, feeds.yahoo_bars, ("TTF=F", "JKM=F", "NG=F", "EURUSD=X"))
    if not got:
        return {}
    bars = got[0]
    out = {}
    if bars.get("TTF=F") and bars.get("EURUSD=X"):
        out["TTF"] = dict(m.pairs(m.combine([bars["TTF=F"], bars["EURUSD=X"]], lambda t, f: t * f / MMBTU_PER_MWH)))
    for sym, key in (("JKM=F", "JKM"), ("NG=F", "HH_FUT")):
        if bars.get(sym):
            out[key] = dict(m.pairs(bars[sym]))
    return out


def sap_usd(sap: dict, gbpusd: dict) -> dict:
    """British System Average Price (p/kWh) in US$/MMBtu, each day at its own (or the previous) exchange rate."""
    out, rates = {}, sorted(gbpusd)
    i, rate = 0, None
    for day in sorted(sap):
        while i < len(rates) and rates[i] <= day:
            rate = gbpusd[rates[i]]
            i += 1
        if rate and sap[day] is not None:
            out[day] = sap[day] / 100 * mkts.KWH_PER_MMBTU * rate
    return out


def h_hubs(q):
    errors: list = []
    got = feeds.attempt(errors, mkts.eia_today)
    rows, ingested, stale, close = [], None, False, None
    if got:
        data, ingested, stale = got
        close = data.get("close")
        for r in data["regions"]:
            hist = data["history"].get(r["id"]) or {}
            points = [[d, v[0]] for d, v in sorted(hist.items()) if v and v[0] is not None]
            henry = next((x["gas"] for x in data["regions"] if x["id"] == "HENRY"), None)
            basis = r["gas"] - henry if r["gas"] is not None and henry is not None else None
            rows.append({**r, "basis": basis, "points": points[-260:]})
    fut = _futures_usd(errors)
    world = []
    names = {"TTF": ("TTF (Europa), futuro", "TTF (Europe), future"), "JKM": ("JKM (Ásia), futuro", "JKM (Asia), future"),
             "HH_FUT": ("Henry Hub, futuro NYMEX", "Henry Hub, NYMEX future")}
    for key, series in fut.items():
        obs = dict(series)
        world.append({"id": key, "name_pt": names[key][0], "name_en": names[key][1], **m.changes(obs),
                      "points": m.thin(m.points(obs, f"{date.today().year - 2}-01-01"))})
    spot, _, _ = feeds.attempt(errors, _spot, errors) or ({}, None, False)
    if spot.get("HENRYHUB"):
        world.insert(0, {"id": "HH_SPOT", "name_pt": "Henry Hub à vista (EIA)", "name_en": "Henry Hub spot (EIA)", **m.changes(spot["HENRYHUB"]),
                         "points": m.thin(m.points(spot["HENRYHUB"], f"{date.today().year - 2}-01-01"))})
    sap = feeds.attempt(errors, mkts.nbp_sap)
    if sap:
        rate = feeds.attempt(errors, feeds.yahoo_bars, ("GBPUSD=X",))
        fx = dict(m.pairs(rate[0].get("GBPUSD=X"))) if rate else {}
        obs = sap_usd(sap[0], fx)
        if obs:
            world.insert(1 if world and world[0]["id"] == "HH_SPOT" else 0,
                         {"id": "NBP_SPOT", "name_pt": "Reino Unido à vista (SAP, físico)", "name_en": "Britain spot (SAP, physical)",
                          **m.changes(obs), "points": m.thin(m.points(obs, f"{date.today().year - 2}-01-01"))})
    if not rows and not world:
        raise feeds.SourceError(feeds.EIA, "; ".join(errors) or "sem dados / no data")
    return {"regions": rows, "world": world, "close": close, "errors": errors,
            **feeds.prov("EIA Daily Prices · National Gas · Yahoo Finance", mkts.TIE_URL, ingested, stale)}


# ------------------------------------------------------------------ energy content (US$/MMBtu)

# million Btu per unit (higher heating value; EIA Monthly Energy Review appendix A, approximate)
HEAT = {"bbl_crude": 5.691, "gal_gasoline": 0.1204, "gal_distillate": 0.13738, "gal_jet": 0.135, "gal_propane": 0.09145,
        "gal_ethanol": 0.08464, "l_per_gal": 3.785411784, "t_coal_6000": 23.81}
COAL_HEAT = {"CAPP": 25.0, "NAPP": 26.0, "ILB": 23.6, "PRB": 17.6}  # million Btu per short ton of each basin's assessment
# Brazil: gasoline C carries about 30 % of anhydrous ethanol
BR_GASOLINE_HEAT = 0.70 * 0.1204 + 0.30 * 0.08464


def h_btu(q):
    errors: list = []
    spot, ingested, stale = _spot(errors)
    rows = []

    def add(fid, group, pt, en, price, unit, heat, day, source, freq="D"):
        if price is None or not heat:
            return
        rows.append({"id": fid, "group": group, "name_pt": pt, "name_en": en, "price": price, "unit": unit, "heat": heat,
                     "usd_mmbtu": price / heat, "date": day, "freq": freq, "source": source})

    def latest(obs):
        rows_ = m.pairs(obs or {})
        return (rows_[-1][1], rows_[-1][0]) if rows_ else (None, None)

    for sid, heat, group in (("BRENT", HEAT["bbl_crude"], "oil"), ("WTI", HEAT["bbl_crude"], "oil"), ("GAS_GC", HEAT["gal_gasoline"], "product"),
                             ("ULSD_GC", HEAT["gal_distillate"], "product"), ("HO_NY", HEAT["gal_distillate"], "product"),
                             ("JET_GC", HEAT["gal_jet"], "product"), ("PROPANE", HEAT["gal_propane"], "ngl"), ("HENRYHUB", 1.0, "gas")):
        meta = next(x for x in SPOT if x[0] == sid)
        price, day = latest(spot.get(sid))
        add(sid, group, meta[5], meta[6], price, meta[4], heat, day, "EIA")
    fut = _futures_usd(errors)
    for key, pt, en in (("TTF", "Gás TTF (futuro)", "TTF gas (future)"), ("JKM", "GNL JKM (futuro)", "JKM LNG (future)")):
        price, day = latest(fut.get(key))
        add(key, "gas", pt, en, price, "US$/MMBtu", 1.0, day, "Yahoo Finance")
    coal = feeds.attempt(errors, mkts.coal_weekly)
    if coal:
        weeks = coal[0]["short_ton"]
        if weeks:
            day = max(weeks)
            for cid, pt, en in mkts.COAL_BASINS.values():
                add(cid, "coal", f"Carvão {pt}", f"Coal {en}", weeks[day].get(cid), "US$/short t", COAL_HEAT[cid], day, "EIA")
    api2 = feeds.attempt(errors, mkts.ice_series, "API2")
    if api2:
        add("API2", "coal", "Carvão API2 Roterdã (futuro)", "API2 Rotterdam coal (future)", api2[0]["last"], "US$/t", HEAT["t_coal_6000"],
            api2[0]["date"], "ICE")
    pink = feeds.attempt(errors, feeds.pink_monthly)
    if pink and pink[0].get("Coal, Australian"):
        price, day = latest(pink[0]["Coal, Australian"]["obs"])
        add("NEWC", "coal", "Carvão Austrália (Newcastle)", "Coal Australia (Newcastle)", price, "US$/t", HEAT["t_coal_6000"], day,
            "World Bank", "M")
    today = feeds.attempt(errors, mkts.eia_today)
    if today:
        data = today[0]
        for r in data["regions"]:
            if r["id"] in ("NYC", "HOUSTON", "SOCAL", "MIDATL"):
                add(f"POWER_{r['id']}", "power", f"Eletricidade {r['region']} (ponta)", f"Power {r['region']} (peak)", r["power"], "US$/MWh",
                    MMBTU_PER_MWH, data.get("close"), "EIA")
    pumps = feeds.attempt(errors, feeds.anp_pumps)
    if pumps:
        fx = feeds.attempt(errors, feeds.yahoo_bars, ("BRL=X",))
        rate, _ = latest(fx[0].get("BRL=X") if fx else None)
        cells = pumps["cells"]
        for product, fid, pt, en, heat_gal in (("GASOLINA", "BR_GASOLINE", "Gasolina na bomba (Brasil)", "Pump gasoline (Brazil)", BR_GASOLINE_HEAT),
                                               ("ETANOL", "BR_ETHANOL", "Etanol na bomba (Brasil)", "Pump ethanol (Brazil)", HEAT["gal_ethanol"]),
                                               ("DIESEL S10", "BR_DIESEL", "Diesel S10 na bomba (Brasil)", "Pump diesel S10 (Brazil)",
                                                HEAT["gal_distillate"])):
            by_week = {w: v["BR"][0] / v["BR"][1] for w, v in (cells.get(product) or {}).items() if v.get("BR") and v["BR"][1]}
            if by_week and rate:
                week = max(by_week)
                add(fid, "brazil", pt, en, by_week[week], "R$/L", heat_gal / HEAT["l_per_gal"] * rate, week, "ANP", "W")
    rows.sort(key=lambda r: r["usd_mmbtu"])
    return {"rows": rows, "errors": errors, "computed": True,
            **feeds.prov("EIA · ICE · Yahoo Finance · World Bank · ANP", feeds.xls_page("pet", SPOT_PET), ingested, stale)}


# ------------------------------------------------------------------ coal

def h_coal(q):
    errors: list = []
    basins, weekly_at, stale = [], None, False
    got = feeds.attempt(errors, mkts.coal_weekly)
    if got:
        data, weekly_at, stale = got
        weeks = data["short_ton"]
        for cid, pt, en in mkts.COAL_BASINS.values():
            obs = {d: v[cid] for d, v in weeks.items() if v.get(cid) is not None}
            if not obs:
                continue
            rows = m.pairs(obs)
            per_mmbtu = data["mmbtu"].get(rows[-1][0], {}).get(cid)
            basins.append({"id": cid, "name_pt": pt, "name_en": en, "unit": "US$/short t", "date": rows[-1][0], "last": rows[-1][1],
                           "prev": rows[-2][1] if len(rows) > 1 else None, "usd_mmbtu": per_mmbtu, "points": rows[-260:]})
    api2 = feeds.attempt(errors, mkts.ice_series, "API2")
    future = None
    if api2:
        d = api2[0]
        future = {"contract": d["contract"], "unit": "US$/t", **m.changes(d["history"]), "points": m.thin(m.points(d["history"], "2000"))}
    monthly = []
    pink = feeds.attempt(errors, feeds.pink_monthly)
    if pink:
        for rid, name, pt, en in PINK[:2]:
            s = pink[0].get(name)
            if s:
                rows = m.pairs(s["obs"])
                monthly.append({"id": rid, "name_pt": pt, "name_en": en, "unit": s["unit"], "date": rows[-1][0], "last": rows[-1][1],
                                "points": m.points(s["obs"], f"{date.today().year - 10}-01", 2)})
    if not (basins or future or monthly):
        raise feeds.SourceError(feeds.EIA, "; ".join(errors) or "sem dados / no data")
    return {"basins": basins, "api2": future, "monthly": monthly, "errors": errors,
            **feeds.prov("EIA · ICE · World Bank Pink Sheet", mkts.COAL_PAGE, weekly_at, stale)}


# ------------------------------------------------------------------ relative value

# (id, name pt, name en, unit, legs, function): legs are spot ids or Yahoo symbols
RELVAL = (
    ("BRENT_WTI", "Brent − WTI", "Brent − WTI", "US$/bbl", ("BRENT", "WTI"), lambda b, w: b - w),
    ("OIL_GAS", "Petróleo ÷ gás (WTI/Henry Hub)", "Oil ÷ gas (WTI/Henry Hub)", "x", ("WTI", "HENRYHUB"), lambda o, g: o / g if g else None),
    ("CRACK_321", "Crack 3-2-1 Golfo", "3-2-1 Gulf crack", "US$/bbl", ("GAS_GC", "ULSD_GC", "WTI"), FORMULA["321"]),
    ("DIESEL_GAS", "Diesel − gasolina (Golfo)", "Diesel − gasoline (Gulf)", "US$/gal", ("ULSD_GC", "GAS_GC"), lambda d, g: d - g),
    ("PROPANE_WTI", "Propano em % do WTI", "Propane as % of WTI", "%", ("PROPANE", "WTI"), lambda p, w: p * GAL / w * 100 if w else None),
    ("GOLD_OIL", "Ouro ÷ WTI (barris por onça)", "Gold ÷ WTI (barrels per ounce)", "x", ("GC=F", "CL=F"), lambda g, o: g / o if o else None),
    ("COPPER_GOLD", "Cobre ÷ ouro (×1000)", "Copper ÷ gold (×1000)", "x", ("HG=F", "GC=F"), lambda c, g: c / g * 1000 if g else None),
)
COT = (("067651", "WTI (NYMEX)"), ("06765T", "Brent (NYMEX)"), ("023651", "Gás natural (Henry Hub)"), ("111659", "Gasolina RBOB"),
       ("022651", "ULSD / heating oil"), ("088691", "Ouro / Gold"), ("085692", "Cobre / Copper"))


def zscore(values: list[float], last: float) -> float | None:
    if len(values) < 30:
        return None
    mean = sum(values) / len(values)
    var = sum((v - mean) ** 2 for v in values) / (len(values) - 1)
    return (last - mean) / var ** 0.5 if var > 0 else None


def percentile(values: list[float], last: float) -> float | None:
    return 100 * sum(1 for v in values if v <= last) / len(values) if values else None


def relval_rows(data: dict) -> list[dict]:
    """Every RELVAL whose legs are in `data`, with z-scores and percentile against one and five years."""
    out = []
    today = date.today()
    for rid, pt, en, unit, legs, fn in RELVAL:
        if not all(data.get(x) for x in legs):
            continue
        series = m.pairs(m.combine([data[x] for x in legs], fn))
        if not series:
            continue
        last_day, last = series[-1]
        y1 = [v for d, v in series if d >= (today - timedelta(days=365)).isoformat()]
        y5 = [v for d, v in series if d >= (today - timedelta(days=5 * 365)).isoformat()]
        out.append({"id": rid, "name_pt": pt, "name_en": en, "unit": unit, "date": last_day, "last": last,
                    "avg_1y": sum(y1) / len(y1) if y1 else None, "z_1y": zscore(y1, last), "z_5y": zscore(y5, last),
                    "pctile_5y": percentile(y5, last), "points": m.thin(m.points(dict(series), f"{today.year - 5}-01-01"))})
    return out


def positioning(code: str, years: int = 3) -> dict:
    """Managed money net position of one contract (% of open interest) with its percentile in the window."""
    s = cftc.series(f"{code}.NET_MM_PCT", years)
    obs = [(o["date"], o["value"]) for o in s["obs"] if o["value"] is not None]
    if not obs:
        raise feeds.SourceError("CFTC", f"{code}: sem posições / no positions")
    values = [v for _, v in obs]
    day, last = obs[-1]
    return {"date": day, "net_pct": last, "pctile": percentile(values, last), "change_4w": last - values[-5] if len(values) > 4 else None,
            "points": [list(x) for x in obs[-160:]]}


def h_relval(q):
    errors: list = []
    spot, ingested, stale = _spot(errors)
    data = dict(spot)
    fut = feeds.attempt(errors, feeds.yahoo_bars, ("GC=F", "CL=F", "HG=F"), "5y")
    if fut:
        data.update(fut[0])
    cot = []
    for code, name in COT:
        if feeds.fixture_mode():
            obs = m.pairs(feeds._walk(f"cot:{code}", date.today() - timedelta(days=1100), 7, 12, 0.08))
            values = [v for _, v in obs]
            cot.append({"code": code, "name": name, "date": obs[-1][0], "net_pct": values[-1], "pctile": percentile(values, values[-1]),
                        "change_4w": values[-1] - values[-5], "points": [list(x) for x in obs]})
            continue
        try:
            cot.append({"code": code, "name": name, **positioning(code)})
        except (feeds.SourceError, LookupError) as e:
            errors.append(str(e))
    return {"rows": relval_rows(data), "cot": cot, "errors": errors, "computed": True,
            **feeds.prov("EIA · Yahoo Finance · CFTC", cftc.URL, ingested, stale)}


ROUTES_GET = [
    (r"^/api/nrgp/spot$", h_spot),
    (r"^/api/nrgp/history$", h_history),
    (r"^/api/nrgp/cracks$", h_cracks),
    (r"^/api/nrgp/spreads$", h_spreads),
    (r"^/api/nrgp/global$", h_global),
    (r"^/api/nrgp/brazil$", h_brazil),
    (r"^/api/nrgp/grades$", h_grades),
    (r"^/api/nrgp/hubs$", h_hubs),
    (r"^/api/nrgp/btu$", h_btu),
    (r"^/api/nrgp/coal$", h_coal),
    (r"^/api/nrgp/relval$", h_relval),
]
