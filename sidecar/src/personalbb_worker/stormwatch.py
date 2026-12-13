"""STORM and GCAS: storms and natural events near energy assets, and where the assets are.

Sources (keyless): NOAA National Hurricane Center (active Atlantic and East Pacific cyclones and their forecast
positions), NASA EONET (open natural events worldwide: severe storms, wildfires, volcanoes, floods), the WRI Global
Power Plant Database, EPA GHGRP facilities (US) and the assets Climate TRACE links to a company.

The STORM asset list is a short static selection of large oil, gas and power sites with approximate coordinates (basins
and clusters are one point); GCAS also places power plants, US emitting facilities and one company's assets.
Distances are great-circle distances computed here, to the latest reported position of an event and, for cyclones, to
each forecast point (not to the forecast cone): this says what is near, not what was damaged.
ROUTES_GET: /api/storm, /api/gcas, /api/gcas/<ticker>."""

import math

from . import co2, emissions, secmaster
from .sources import energyfeeds as feeds
from .sources import geoassets, ghgrp

# (name pt, name en, kind, lat, lon) — approximate
ASSETS = (
    ("Produção offshore do Golfo do México (EUA)", "US Gulf of Mexico offshore production", "oil", 27.8, -90.5),
    ("Refinarias de Houston / Texas City", "Houston / Texas City refineries", "refinery", 29.6, -95.0),
    ("Refinarias de Port Arthur / Beaumont", "Port Arthur / Beaumont refineries", "refinery", 29.9, -93.9),
    ("Refinarias e GNL de Lake Charles / Cameron", "Lake Charles / Cameron refining and LNG", "lng", 29.8, -93.3),
    ("Sabine Pass GNL", "Sabine Pass LNG", "lng", 29.75, -93.87),
    ("Refinarias do corredor do Mississippi", "Mississippi River refining corridor", "refinery", 30.0, -90.4),
    ("Plaquemines GNL", "Plaquemines LNG", "lng", 29.6, -89.9),
    ("LOOP (porto offshore da Louisiana)", "LOOP (Louisiana Offshore Oil Port)", "oil", 28.9, -90.0),
    ("Henry Hub", "Henry Hub", "gas", 29.95, -92.0),
    ("Corpus Christi (refino e GNL)", "Corpus Christi (refining and LNG)", "lng", 27.83, -97.3),
    ("Freeport GNL", "Freeport LNG", "lng", 28.94, -95.31),
    ("Cove Point GNL", "Cove Point LNG", "lng", 38.39, -76.4),
    ("Cushing (estoques de WTI)", "Cushing (WTI storage)", "oil", 35.98, -96.77),
    ("Bacia do Permiano", "Permian Basin", "oil", 31.8, -102.5),
    ("Pré-sal da Bacia de Santos", "Santos Basin pre-salt", "oil", -25.3, -43.0),
    ("Bacia de Campos", "Campos Basin", "oil", -22.4, -40.0),
    ("Itaipu", "Itaipu", "power", -25.41, -54.59),
    ("Belo Monte", "Belo Monte", "power", -3.12, -51.77),
    ("Angra 1 e 2", "Angra 1 and 2", "power", -23.01, -44.46),
    ("REPLAN (Paulínia)", "REPLAN (Paulínia)", "refinery", -22.73, -47.13),
    ("Ras Tanura", "Ras Tanura", "oil", 26.65, 50.16),
    ("Abqaiq", "Abqaiq", "oil", 25.93, 49.68),
    ("Ras Laffan (GNL do Catar)", "Ras Laffan (Qatar LNG)", "lng", 25.9, 51.55),
    ("Estreito de Ormuz", "Strait of Hormuz", "chokepoint", 26.57, 56.25),
    ("Fujairah", "Fujairah", "oil", 25.17, 56.36),
    ("Canal de Suez", "Suez Canal", "chokepoint", 30.5, 32.35),
    ("Estreito de Malaca / Singapura", "Strait of Malacca / Singapore", "chokepoint", 1.26, 103.75),
    ("Refinaria de Jamnagar", "Jamnagar refinery", "refinery", 22.35, 69.85),
    ("Porto de Roterdã", "Port of Rotterdam", "refinery", 51.95, 4.14),
    ("Mar do Norte (produção)", "North Sea production", "oil", 58.0, 2.0),
    ("Plataforma NW da Austrália (GNL)", "Australia North West Shelf (LNG)", "lng", -20.6, 116.8),
)

# kilometres within which an event of that kind is listed as near an asset (others: 150)
RADIUS = {"severeStorms": 600, "hurricane": 600, "wildfires": 100, "volcanoes": 200, "floods": 150, "earthquakes": 200}
IGNORED = ("seaLakeIce",)


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * math.asin(min(1.0, math.sqrt(a)))


def near(lat: float, lon: float, kind: str, assets=ASSETS) -> list[dict]:
    limit = RADIUS.get(kind, 150)
    out = []
    for pt, en, akind, alat, alon in assets:
        km = distance_km(lat, lon, alat, alon)
        if km <= limit:
            out.append({"name_pt": pt, "name_en": en, "kind": akind, "km": round(km)})
    return sorted(out, key=lambda x: x["km"])


def exposure(events: list[dict], assets=ASSETS) -> list[dict]:
    """One row per asset with the events near it, the most exposed first."""
    rows = []
    for pt, en, kind, lat, lon in assets:
        found = []
        for e in events:
            km = distance_km(e["lat"], e["lon"], lat, lon)
            if km <= RADIUS.get(e["kind"], 150):
                found.append({"title": e["title"], "kind": e["kind"], "km": round(km)})
        rows.append({"name_pt": pt, "name_en": en, "kind": kind, "lat": lat, "lon": lon,
                     "events": sorted(found, key=lambda x: x["km"])})
    return sorted(rows, key=lambda r: (not r["events"], r["events"][0]["km"] if r["events"] else 0, r["name_en"]))


# kilometres from a forecast position of a cyclone within which a site is listed as in its way
FORECAST_KM = 300


def threats(forecast: list[dict], lat: float, lon: float) -> list[dict]:
    """One row per cyclone whose forecast positions pass within FORECAST_KM of the site: the closest one and its hour."""
    out = []
    for s in forecast:
        if not s["points"]:
            continue
        km, point = min(((distance_km(p["lat"], p["lon"], lat, lon), p) for p in s["points"]), key=lambda x: x[0])
        if km <= FORECAST_KM:
            out.append({"storm": s["storm"], "km": round(km), "tau": point["tau"]})
    return sorted(out, key=lambda x: x["km"])


def locate(sites: list[dict], hazards: list[dict], forecast: list[dict]) -> list[dict]:
    """Every site with coordinates plus the events around it now and the cyclones forecast to pass near it."""
    out = []
    for site in sites:
        if site.get("lat") is None or site.get("lon") is None:
            continue
        found = []
        for e in hazards:
            # the cheap latitude test first: there are thousands of wildfires
            if abs(e["lat"] - site["lat"]) <= 6:
                km = distance_km(e["lat"], e["lon"], site["lat"], site["lon"])
                if km <= RADIUS.get(e["kind"], 150):
                    found.append({"title": e["title"], "kind": e["kind"], "km": round(km)})
        out.append({**site, "events": sorted(found, key=lambda x: x["km"])[:5], "forecast": threats(forecast, site["lat"], site["lon"])})
    return out


def hazards_now(errors: list) -> tuple[list, list, list, bool]:
    """(hazard points, cyclone forecasts, timestamps, stale) from NHC and EONET."""
    hazards, forecast, when, stale = [], [], [], False
    got = feeds.attempt(errors, feeds.nhc)
    if got:
        hazards += [{"title": f"{s['class'] or ''} {s['name']}".strip(), "kind": "hurricane", "lat": s["lat"], "lon": s["lon"]} for s in got[0]]
        when.append(got[1])
        stale = got[2]
    got = feeds.attempt(errors, feeds.eonet)
    if got:
        hazards += [e for e in got[0] if e["kind"] not in IGNORED]
        when.append(got[1])
        stale = stale or got[2]
    got = feeds.attempt(errors, geoassets.nhc_forecast)
    if got:
        forecast = got[0]
        when.append(got[1])
        stale = stale or got[2]
    return hazards, forecast, [w for w in when if w], stale


def summarise(rows: list[dict], weight: str) -> dict:
    """Totals of all sites and of the exposed ones (an event around or a forecast cyclone nearby)."""
    exposed = [r for r in rows if r["events"] or r["forecast"]]

    def total(group):
        return sum(r.get(weight) or 0 for r in group)
    by: dict[str, list] = {}
    for r in rows:
        x = by.setdefault(r.get("type") or "—", [0, 0, 0.0, 0.0])
        hit = bool(r["events"] or r["forecast"])
        x[0] += 1
        x[1] += hit
        x[2] += r.get(weight) or 0
        x[3] += (r.get(weight) or 0) if hit else 0
    return {"sites": len(rows), "exposed": len(exposed), "total": total(rows), "exposed_total": total(exposed),
            "by_type": [{"type": k, "sites": v[0], "exposed": v[1], "total": v[2], "exposed_total": v[3]}
                        for k, v in sorted(by.items(), key=lambda kv: -kv[1][2])]}


def _order(r: dict, weight: str) -> tuple:
    near = min([e["km"] for e in r["events"]] + [f["km"] for f in r["forecast"]], default=None)
    return (near is None, -(r.get(weight) or 0))


def h_gcas(q):
    layer = str(q.get("layer") or "power").lower()
    if layer not in ("power", "industry"):
        raise ValueError("layer: power | industry")
    country = str(q.get("country") or ("USA" if layer == "industry" else "BRA")).upper()
    fuel = str(q.get("fuel") or "").strip()
    errors: list = []
    hazards, forecast, when, stale = hazards_now(errors)
    if layer == "power":
        rows, at, old = geoassets.power_plants()
        countries = sorted({r["country"] for r in rows})
        sites = [{**r, "type": r["fuel"]} for r in rows if (country == "ALL" or r["country"] == country) and (not fuel or r["fuel"] == fuel)]
        weight, unit, source, url = "mw", "MW", "WRI Global Power Plant Database (2021, ≥ 300 MW) · NHC · EONET", geoassets.WRI_PAGE
    else:
        data, at, old = ghgrp.facilities()
        countries = ["USA"]
        sites = [{"name": f["name"], "country": "USA", "type": f["sector"], "co2e_t": f["co2e_t"], "lat": f["lat"], "lon": f["lon"],
                  "owner": "; ".join(n for n, _ in f["parents"]) or None, "state": f["state"]}
                 for f in data["facilities"] if not fuel or f["sector"] == fuel]
        weight, unit, source, url = "co2e_t", "t CO2e", f"EPA GHGRP {data['year']} · NHC · EONET", ghgrp.PAGE
    types = sorted({s["type"] for s in sites if s.get("type")})
    placed = locate(sites, hazards, forecast)
    placed.sort(key=lambda r: _order(r, weight))
    return {"layer": layer, "country": country if layer == "power" else "USA", "fuel": fuel or None, "countries": countries,
            "types": types, "weight": weight, "unit": unit, "summary": summarise(placed, weight), "rows": placed[:300],
            "forecast": forecast, "errors": errors, "computed": True,
            **feeds.prov(source, url, min(when + ([at] if at else []), default=None), stale or old)}


def company_sites(ticker: str, errors: list) -> tuple[list, str | None]:
    """Sites of one company: Climate TRACE assets (reviewed owner links) and US GHGRP facilities under its name."""
    sites = []
    bare, key = emissions.security_id(ticker)
    got = feeds.attempt(errors, co2.company, key)
    name = got.get("name") if got else None
    if got:
        errors.extend(got.get("errors") or [])
        sites += [{"name": a["name"], "country": a.get("country"), "type": a.get("sector"), "co2e_t": a.get("co2e_t"), "lat": a.get("lat"),
                   "lon": a.get("lon"), "from": "Climate TRACE"} for a in got.get("assets") or []]
    if not name:
        try:
            name = secmaster.ids_for(key).get("name")
        except Exception as e:  # noqa: BLE001 — registry unavailable: the panel says so
            errors.append(f"IDS: {e}")
    if name and key != bare:  # B3 companies have no US facilities under their Brazilian name
        data = feeds.attempt(errors, ghgrp.facilities)
        if data:
            view = emissions.company_view(data[0], name)
            sites += [{"name": f["name"], "country": "USA", "type": f["sector"], "co2e_t": f["co2e_t"], "lat": f["lat"], "lon": f["lon"],
                       "from": "EPA GHGRP"} for f in view["facilities"]]
    return sites, name


def h_gcas_ticker(q, ticker):
    errors: list = []
    hazards, forecast, when, stale = hazards_now(errors)
    sites, name = company_sites(ticker, errors)
    placed = locate(sites, hazards, forecast)
    placed.sort(key=lambda r: _order(r, "co2e_t"))
    return {"ticker": ticker.upper(), "name": name, "weight": "co2e_t", "unit": "t CO2e", "summary": summarise(placed, "co2e_t"),
            "rows": placed, "forecast": forecast, "errors": errors, "computed": True,
            **feeds.prov("Climate TRACE (CC BY 4.0) · EPA GHGRP · NHC · EONET", "https://climatetrace.org/", min(when, default=None), stale)}


def h_storm(q):
    errors: list = []
    storms, events, when, stale = [], [], [], False
    got = feeds.attempt(errors, feeds.nhc)
    if got:
        storms = [{**s, "near": near(s["lat"], s["lon"], "hurricane")} for s in got[0]]
        when.append(got[1])
        stale = got[2]
    nhc_ok = got is not None
    got = feeds.attempt(errors, feeds.eonet)
    if got:
        events = [{**e, "near": near(e["lat"], e["lon"], e["kind"])} for e in got[0] if e["kind"] not in IGNORED]
        when.append(got[1])
        stale = stale or got[2]
    elif not nhc_ok:
        raise feeds.SourceError("NHC · EONET", "; ".join(errors) or "sem dados / no data")
    hazards = [{"title": f"{s['class'] or ''} {s['name']}".strip(), "kind": "hurricane", "lat": s["lat"], "lon": s["lon"]} for s in storms]
    hazards += events
    # only the events that touch an asset, plus the storms: a list of thousands of wildfires says nothing
    events.sort(key=lambda e: (not e["near"], e["date"] or ""), reverse=False)
    counts: dict[str, int] = {}
    for e in events:
        counts[e["kind"]] = counts.get(e["kind"], 0) + 1
    forecast = []
    got = feeds.attempt(errors, geoassets.nhc_forecast)
    if got:
        forecast = got[0]
    assets = [{**a, "forecast": threats(forecast, a["lat"], a["lon"])} for a in exposure(hazards)]
    return {"storms": storms, "nhc_ok": nhc_ok, "events": [e for e in events if e["near"] or e["kind"] == "severeStorms"][:100],
            "counts": counts, "assets": assets, "forecast": forecast, "errors": errors,
            **feeds.prov("NOAA NHC · NASA EONET", feeds.NHC_PAGE, min(when, default=None), stale)}


ROUTES_GET = [
    (r"^/api/storm$", h_storm),
    (r"^/api/gcas$", h_gcas),
    (r"^/api/gcas/([A-Za-z0-9.\-]+(?: (?:US|BZ))?)$", h_gcas_ticker),
]
