"""STORM: storms and natural events near major energy assets.

Sources (keyless): NOAA National Hurricane Center (active Atlantic and Pacific cyclones) and NASA EONET (open natural
events worldwide: severe storms, wildfires, volcanoes, floods).

The asset list is a short static selection of large oil, gas and power sites with approximate coordinates (basins and
clusters are one point). Distances are great-circle distances to the latest reported position, computed here: this
says what is near, not what was damaged, and uses no forecast track. ROUTES_GET: /api/storm."""

import math

from .sources import energyfeeds as feeds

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
    return {"storms": storms, "nhc_ok": nhc_ok, "events": [e for e in events if e["near"] or e["kind"] == "severeStorms"][:100],
            "counts": counts, "assets": exposure(hazards), "errors": errors,
            **feeds.prov("NOAA NHC · NASA EONET", feeds.NHC_PAGE, min(when, default=None), stale)}


ROUTES_GET = [(r"^/api/storm$", h_storm)]
