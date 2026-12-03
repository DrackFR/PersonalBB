"""MAPS: Global Perspectives & Geospatial Mapping backend (pure Python stdlib).

Multi-layer geospatial datasets, pure-Python spatial analysis, company footprint &
supply-chain mapping, historical series, geo-tagged news, and user-saved map views.

Layers:
  pipelines       32 major global natural gas & oil pipelines with diameter classes
  trade_flows     22 maritime commodity corridors with realistic oceanic waypoints
  chokepoints     12 strategic maritime chokepoints (enriched with cached PortWatch)
  facilities      76 global fabs, gigafactories, refineries, LNG terminals, mines, ports, HQs
  climate_risk    20 physical climate hazard polygons (optionally enriched via weather.py)
  geopolitics     12 regional geopolitical & supply-chain risk hotspots
  live_vessels    graceful wrapper around vessels.py AIS cache (only when include_live=1)
  live_aircraft   graceful wrapper around aircraft.py ADS-B snapshot (only when include_live=1)

Saved map views persist in the existing kv store under ``maps_saved:list``.
"""

import hashlib
import json
import math
import re
import threading
import unicodedata
import uuid
from datetime import date, timedelta

from . import config, dsetgeo, store
from .net import now_iso

EARTH_RADIUS_KM = 6371.0088
SAVED_KV_KEY = "maps_saved:list"
MAX_SAVED_MAPS = 100
_SAVED_LOCK = threading.Lock()

DIAMETER_CLASSES = ("36_plus", "24_to_36", "under_24", "planned", "not_operational")
HAZARD_TYPES = ("cyclone", "wildfire", "drought", "flood", "heatwave", "arctic")
CORE_LAYERS = ("pipelines", "trade_flows", "chokepoints", "facilities", "climate_risk", "geopolitics")
ALL_LAYERS = (*CORE_LAYERS, "live_vessels", "live_aircraft")


# ------------------------------------------------------------------ helpers

def _norm_text(s: str | None) -> str:
    if not s:
        return ""
    ascii_s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode("ascii")
    return " ".join(ascii_s.lower().split())


def _flag(val) -> bool:
    return str(val or "").strip().lower() in ("1", "true", "yes", "sim", "on")


def _norm_ticker(ticker: str | None) -> str:
    s = (ticker or "").strip().upper()
    for suf in (".US", ".SA", ".BZ", ".YF", ".CRYPTO", "-USD.CRYPTO"):
        if s.endswith(suf):
            s = s[: -len(suf)]
            break
    return s


# Country ISO-2 / common names -> representative hub/capital [lat, lon]
COUNTRY_COORDS: dict[str, tuple[float, float]] = {
    "US": (38.90, -77.04), "CA": (45.42, -75.70), "MX": (19.43, -99.13),
    "BR": (-23.55, -46.63), "AR": (-34.60, -58.38), "CL": (-33.45, -70.67),
    "CO": (4.71, -74.07), "PE": (-12.05, -77.04), "BO": (-17.78, -63.18),
    "UY": (-34.90, -56.16), "PY": (-25.26, -57.58), "PA": (8.98, -79.52),
    "GY": (6.80, -58.16), "VE": (10.48, -66.90), "EC": (-0.18, -78.47),
    "GB": (51.51, -0.13), "IE": (53.35, -6.26), "FR": (48.86, 2.35),
    "DE": (50.11, 8.68), "NL": (52.37, 4.90), "BE": (50.85, 4.35),
    "CH": (47.38, 8.54), "IT": (45.46, 9.19), "ES": (40.42, -3.70),
    "PT": (38.72, -9.14), "NO": (59.91, 10.75), "SE": (59.33, 18.07),
    "DK": (55.68, 12.57), "FI": (60.17, 24.94), "PL": (52.23, 21.01),
    "CZ": (50.08, 14.44), "AT": (48.21, 16.37), "HU": (47.50, 19.04),
    "RO": (44.43, 26.10), "BG": (42.70, 23.32), "GR": (37.98, 23.73),
    "TR": (41.01, 28.98), "UA": (50.45, 30.52), "RU": (55.76, 37.62),
    "BY": (53.90, 27.57), "AZ": (40.41, 49.87), "GE": (41.72, 44.83),
    "KZ": (51.17, 71.47), "TM": (37.96, 58.33), "SA": (24.71, 46.68),
    "AE": (25.20, 55.27), "QA": (25.29, 51.53), "OM": (23.59, 58.41),
    "KW": (29.38, 47.98), "IL": (32.09, 34.78), "IQ": (33.31, 44.37),
    "IR": (35.69, 51.39), "EG": (30.04, 31.24), "DZ": (36.75, 3.06),
    "MA": (33.57, -7.59), "LY": (32.89, 13.19), "NG": (6.52, 3.38),
    "AO": (-8.84, 13.23), "ZA": (-26.20, 28.05), "CD": (-4.32, 15.31),
    "CN": (31.23, 121.47), "TW": (25.03, 121.57), "KR": (37.57, 126.98),
    "JP": (35.68, 139.65), "HK": (22.32, 114.17), "SG": (1.35, 103.82),
    "MY": (3.14, 101.69), "ID": (-6.21, 106.85), "VN": (10.82, 106.63),
    "TH": (13.76, 100.50), "PH": (14.60, 120.98), "IN": (19.08, 72.88),
    "PK": (24.86, 67.00), "MN": (47.89, 106.91), "AU": (-33.87, 151.21),
    "NZ": (-36.85, 174.76), "CY": (35.19, 33.38), "AL": (41.33, 19.82),
    "RS": (44.79, 20.45), "EE": (59.44, 24.75), "LT": (54.69, 25.28),
}


def _country_latlon(country: str | None, iso2: str | None = None) -> tuple[float, float] | None:
    if iso2 and iso2.upper() in COUNTRY_COORDS:
        return COUNTRY_COORDS[iso2.upper()]
    if country:
        code = dsetgeo.find(country)
        if code and code in COUNTRY_COORDS:
            return COUNTRY_COORDS[code]
        up = country.strip().upper()
        if up in COUNTRY_COORDS:
            return COUNTRY_COORDS[up]
    return None


def _arc_coords(p1: tuple[float, float], p2: tuple[float, float], steps: int = 8) -> list[list[float]]:
    """Build a gently curved great-circle-like arc between two lat/lon points."""
    lat1, lon1 = p1
    lat2, lon2 = p2
    dist = haversine_km(lat1, lon1, lat2, lon2)
    if dist < 50.0:
        return [[round(lat1, 4), round(lon1, 4)], [round(lat2, 4), round(lon2, 4)]]
    # Compute slight perpendicular bow for visual readability on flat projections
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    # Avoid wrapping straight across the whole map on huge longitudes
    bow = min(12.0, max(1.5, math.hypot(dlat, dlon) * 0.14))
    norm = math.hypot(dlat, dlon) or 1.0
    # Bow poleward slightly
    nx, ny = -dlon / norm, dlat / norm
    if nx < 0 and (lat1 + lat2) >= 0:
        nx, ny = -nx, -ny
    pts: list[list[float]] = []
    for i in range(steps + 1):
        t = i / steps
        arch = math.sin(math.pi * t) * bow
        la = max(-85.0, min(85.0, lat1 + dlat * t + nx * arch * 0.45))
        lo = max(-180.0, min(180.0, lon1 + dlon * t + ny * arch * 0.15))
        pts.append([round(la, 4), round(lo, 4)])
    return pts


# ------------------------------------------------------------------ geospatial math (pure Python)

def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometers between two WGS84 lat/lon coordinates."""
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    a = max(0.0, min(1.0, a))
    return 2.0 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def point_in_polygon(lat: float, lon: float, polygon: list[list[float]]) -> bool:
    """Ray-casting point-in-polygon test. ``polygon`` is ``[[lat, lon], ...]``."""
    if not polygon or len(polygon) < 3:
        return False
    pts = [(float(p[0]), float(p[1])) for p in polygon]
    if pts[0] == pts[-1]:
        pts = pts[:-1]
    n = len(pts)
    if n < 3:
        return False
    inside = False
    x, y = float(lon), float(lat)
    j = n - 1
    for i in range(n):
        yi, xi = pts[i]
        yj, xj = pts[j]
        # Exact vertex hit
        if abs(x - xi) < 1e-12 and abs(y - yi) < 1e-12:
            return True
        # Point on horizontal/general edge check
        if ((yi > y) != (yj > y)):
            x_intersect = xi + (y - yi) * (xj - xi) / (yj - yi)
            if abs(x - x_intersect) < 1e-12:
                return True
            if x < x_intersect:
                inside = not inside
        j = i
    return inside


def polygon_area_km2(polygon: list[list[float]]) -> float:
    """Spherical surface area in km² of a geographic polygon ``[[lat, lon], ...]``."""
    if not polygon or len(polygon) < 3:
        return 0.0
    pts = [(float(p[0]), float(p[1])) for p in polygon]
    if pts[0] == pts[-1]:
        pts = pts[:-1]
    n = len(pts)
    if n < 3:
        return 0.0
    total = 0.0
    for i in range(n):
        lat_i = math.radians(pts[i][0])
        lon_prev = math.radians(pts[(i - 1) % n][1])
        lon_next = math.radians(pts[(i + 1) % n][1])
        total += (lon_next - lon_prev) * math.sin(lat_i)
    return round(abs(total) * (EARTH_RADIUS_KM ** 2) / 2.0, 2)


def _normalize_geometry(geom: dict) -> dict:
    """Validate and normalize a spatial query geometry (polygon, circle, bbox, or GeoJSON Polygon)."""
    if not isinstance(geom, dict):
        raise ValueError("geometry must be a JSON object")
    raw_type = str(geom.get("type") or "").strip()
    gtype = raw_type.lower()
    shape = str(geom.get("shape") or "").strip().lower()

    # Support GeoJSON Polygon emitted by maps-core.ts zoneToGeoJson (coordinates=[[[lon, lat], ...]])
    if raw_type == "Polygon" or (gtype == "polygon" and isinstance(geom.get("coordinates"), list)
                                 and geom["coordinates"] and isinstance(geom["coordinates"][0], list)
                                 and geom["coordinates"][0] and isinstance(geom["coordinates"][0][0], (list, tuple))):
        if shape == "circle" and isinstance(geom.get("center"), (list, tuple)) and len(geom["center"]) >= 2:
            # GeoJSON center is [lon, lat]
            clon, clat = float(geom["center"][0]), float(geom["center"][1])
            radius_km = float(geom.get("radius_km") or geom.get("radiusKm") or 0)
            if not (-90.0 <= clat <= 90.0 and -180.0 <= clon <= 180.0) or radius_km <= 0:
                raise ValueError("circle requires valid center and radius_km > 0")
            return {"type": "circle", "center": [clat, clon], "radius_km": radius_km}
        if shape == "bbox" and isinstance(geom.get("bbox"), (list, tuple)) and len(geom["bbox"]) == 4:
            # GeoJSON bbox is [west, south, east, north]
            w, s, e, n = (float(x) for x in geom["bbox"])
            if not (-90.0 <= s < n <= 90.0 and -180.0 <= w < e <= 180.0):
                raise ValueError("invalid bbox bounds (south < north, west < east)")
            return {"type": "bbox", "bbox": [s, w, n, e]}
        outer = geom["coordinates"][0] if isinstance(geom.get("coordinates"), list) and geom["coordinates"] else []
        if len(outer) < 3:
            raise ValueError("polygon geometry requires at least 3 points")
        coords = []
        for p in outer:
            lo, la = float(p[0]), float(p[1])
            if not (-90.0 <= la <= 90.0 and -180.0 <= lo <= 180.0):
                raise ValueError("polygon point out of lat/lon range")
            coords.append([la, lo])
        return {"type": "polygon", "coords": coords}

    if gtype == "polygon":
        raw = geom.get("coords") or geom.get("coordinates") or geom.get("points")
        if not isinstance(raw, list) or len(raw) < 3:
            raise ValueError("polygon geometry requires at least 3 [lat, lon] points")
        coords = []
        for p in raw:
            if not isinstance(p, (list, tuple)) or len(p) < 2:
                raise ValueError("polygon points must be [lat, lon]")
            la, lo = float(p[0]), float(p[1])
            if not (-90.0 <= la <= 90.0 and -180.0 <= lo <= 180.0):
                raise ValueError("polygon point out of lat/lon range")
            coords.append([la, lo])
        return {"type": "polygon", "coords": coords}
    if gtype == "circle":
        center = geom.get("center")
        if isinstance(center, (list, tuple)) and len(center) >= 2:
            clat, clon = float(center[0]), float(center[1])
        elif geom.get("lat") is not None and geom.get("lon") is not None:
            clat, clon = float(geom["lat"]), float(geom["lon"])
        else:
            raise ValueError("circle geometry requires center=[lat, lon]")
        radius_km = float(geom.get("radius_km") or geom.get("radiusKm") or 0)
        if not (-90.0 <= clat <= 90.0 and -180.0 <= clon <= 180.0) or radius_km <= 0:
            raise ValueError("circle requires valid center and radius_km > 0")
        return {"type": "circle", "center": [clat, clon], "radius_km": radius_km}
    if gtype == "bbox":
        bb = geom.get("bbox")
        if isinstance(bb, (list, tuple)) and len(bb) == 4:
            s, w, n, e = (float(x) for x in bb)
        elif all(k in geom for k in ("south", "west", "north", "east")):
            s, w, n, e = float(geom["south"]), float(geom["west"]), float(geom["north"]), float(geom["east"])
        else:
            raise ValueError("bbox geometry requires bbox=[south, west, north, east]")
        if not (-90.0 <= s < n <= 90.0 and -180.0 <= w < e <= 180.0):
            raise ValueError("invalid bbox bounds (south < north, west < east)")
        return {"type": "bbox", "bbox": [s, w, n, e]}
    raise ValueError("geometry.type must be one of: polygon, circle, bbox")


def _geometry_area_km2(geom: dict) -> float:
    g = _normalize_geometry(geom)
    if g["type"] == "polygon":
        return polygon_area_km2(g["coords"])
    if g["type"] == "circle":
        r = min(g["radius_km"], math.pi * EARTH_RADIUS_KM)
        # Spherical cap area: 2 * pi * R^2 * (1 - cos(r / R))
        return round(2.0 * math.pi * (EARTH_RADIUS_KM ** 2) * (1.0 - math.cos(r / EARTH_RADIUS_KM)), 2)
    s, w, n, e = g["bbox"]
    return polygon_area_km2([[s, w], [s, e], [n, e], [n, w]])


def _geometry_bbox(geom: dict) -> tuple[float, float, float, float]:
    g = _normalize_geometry(geom)
    if g["type"] == "bbox":
        s, w, n, e = g["bbox"]
        return s, w, n, e
    if g["type"] == "polygon":
        lats = [p[0] for p in g["coords"]]
        lons = [p[1] for p in g["coords"]]
        return min(lats), min(lons), max(lats), max(lons)
    clat, clon = g["center"]
    dlat = g["radius_km"] / 111.0
    dlon = g["radius_km"] / max(10.0, 111.0 * math.cos(math.radians(clat)))
    return max(-90.0, clat - dlat), max(-180.0, clon - dlon), min(90.0, clat + dlat), min(180.0, clon + dlon)


def _point_in_geom(lat: float, lon: float, geom: dict) -> bool:
    gtype = geom["type"]
    if gtype == "bbox":
        s, w, n, e = geom["bbox"]
        return s <= lat <= n and w <= lon <= e
    if gtype == "circle":
        clat, clon = geom["center"]
        return haversine_km(lat, lon, clat, clon) <= geom["radius_km"]
    return point_in_polygon(lat, lon, geom["coords"])


def _orient(ax: float, ay: float, bx: float, by: float, cx: float, cy: float) -> float:
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)


def _on_segment(ax: float, ay: float, bx: float, by: float, cx: float, cy: float) -> bool:
    return min(ax, cx) - 1e-12 <= bx <= max(ax, cx) + 1e-12 and min(ay, cy) - 1e-12 <= by <= max(ay, cy) + 1e-12


def _segments_intersect(p1: tuple[float, float], p2: tuple[float, float],
                        q1: tuple[float, float], q2: tuple[float, float]) -> bool:
    a_lat, a_lon = p1
    b_lat, b_lon = p2
    c_lat, c_lon = q1
    d_lat, d_lon = q2
    # Fast bbox reject
    if (max(a_lat, b_lat) < min(c_lat, d_lat) or max(c_lat, d_lat) < min(a_lat, b_lat)
            or max(a_lon, b_lon) < min(c_lon, d_lon) or max(c_lon, d_lon) < min(a_lon, b_lon)):
        return False
    o1 = _orient(a_lon, a_lat, b_lon, b_lat, c_lon, c_lat)
    o2 = _orient(a_lon, a_lat, b_lon, b_lat, d_lon, d_lat)
    o3 = _orient(c_lon, c_lat, d_lon, d_lat, a_lon, a_lat)
    o4 = _orient(c_lon, c_lat, d_lon, d_lat, b_lon, b_lat)
    if (o1 > 0) != (o2 > 0) and (o3 > 0) != (o4 > 0):
        return True
    if abs(o1) < 1e-12 and _on_segment(a_lon, a_lat, c_lon, c_lat, b_lon, b_lat):
        return True
    if abs(o2) < 1e-12 and _on_segment(a_lon, a_lat, d_lon, d_lat, b_lon, b_lat):
        return True
    if abs(o3) < 1e-12 and _on_segment(c_lon, c_lat, a_lon, a_lat, d_lon, d_lat):
        return True
    if abs(o4) < 1e-12 and _on_segment(c_lon, c_lat, b_lon, b_lat, d_lon, d_lat):
        return True
    return False


def _point_to_segment_km(lat: float, lon: float, p1: tuple[float, float], p2: tuple[float, float]) -> float:
    """Minimum distance in km from (lat, lon) to segment p1-p2."""
    lat1, lon1 = p1
    lat2, lon2 = p2
    cos_m = max(0.05, math.cos(math.radians(lat)))
    x1, y1 = (lon1 - lon) * cos_m, lat1 - lat
    x2, y2 = (lon2 - lon) * cos_m, lat2 - lat
    dx, dy = x2 - x1, y2 - y1
    denom = dx * dx + dy * dy
    if denom <= 1e-15:
        return haversine_km(lat, lon, lat1, lon1)
    t = max(0.0, min(1.0, -(x1 * dx + y1 * dy) / denom))
    proj_lat = lat1 + t * (lat2 - lat1)
    proj_lon = lon1 + t * (lon2 - lon1)
    return haversine_km(lat, lon, proj_lat, proj_lon)


def _poly_edges(coords: list[list[float]]) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    pts = [(float(p[0]), float(p[1])) for p in coords]
    if len(pts) >= 2 and pts[0] == pts[-1]:
        pts = pts[:-1]
    n = len(pts)
    return [(pts[i], pts[(i + 1) % n]) for i in range(n)]


def segment_hits_geometry(coords: list[list[float]], geom: dict) -> bool:
    """Return True if polyline ``coords`` has a vertex inside ``geom`` or crosses its boundary."""
    if not coords:
        return False
    g = _normalize_geometry(geom)
    # 1. Any vertex inside geometry
    for p in coords:
        if _point_in_geom(float(p[0]), float(p[1]), g):
            return True
    if len(coords) < 2:
        return False
    # 2. Fast bbox overlap rejection
    gs, gw, gn, ge = _geometry_bbox(g)
    clats = [float(p[0]) for p in coords]
    clons = [float(p[1]) for p in coords]
    if max(clats) < gs or min(clats) > gn or max(clons) < gw or min(clons) > ge:
        return False
    # 3. Segment vs geometry boundary
    if g["type"] == "circle":
        clat, clon = g["center"]
        r = g["radius_km"]
        for i in range(len(coords) - 1):
            p1 = (float(coords[i][0]), float(coords[i][1]))
            p2 = (float(coords[i + 1][0]), float(coords[i + 1][1]))
            if _point_to_segment_km(clat, clon, p1, p2) <= r:
                return True
        return False
    ring = g["coords"] if g["type"] == "polygon" else [
        [g["bbox"][0], g["bbox"][1]], [g["bbox"][0], g["bbox"][3]],
        [g["bbox"][2], g["bbox"][3]], [g["bbox"][2], g["bbox"][1]],
    ]
    edges = _poly_edges(ring)
    for i in range(len(coords) - 1):
        p1 = (float(coords[i][0]), float(coords[i][1]))
        p2 = (float(coords[i + 1][0]), float(coords[i + 1][1]))
        for q1, q2 in edges:
            if _segments_intersect(p1, p2, q1, q2):
                return True
    return False


def _polygon_hits_geometry(poly_coords: list[list[float]], geom: dict, center: tuple[float, float] | None = None) -> bool:
    """Return True if polygon ``poly_coords`` overlaps ``geom`` (either inside the other, or edges cross)."""
    g = _normalize_geometry(geom)
    if center and _point_in_geom(center[0], center[1], g):
        return True
    closed = list(poly_coords)
    if len(closed) >= 2 and closed[0] != closed[-1]:
        closed.append(closed[0])
    if segment_hits_geometry(closed, g):
        return True
    # Check if geom's reference points lie inside poly_coords (geom completely contained in poly_coords)
    if g["type"] == "circle":
        return point_in_polygon(g["center"][0], g["center"][1], poly_coords)
    if g["type"] == "bbox":
        s, w, n, e = g["bbox"]
        for la, lo in ((s, w), (s, e), (n, e), (n, w), ((s + n) / 2.0, (w + e) / 2.0)):
            if point_in_polygon(la, lo, poly_coords):
                return True
        return False
    for p in g["coords"]:
        if point_in_polygon(float(p[0]), float(p[1]), poly_coords):
            return True
    return False


# ------------------------------------------------------------------ Layer 1: Pipelines (32 global trunklines)

PIPELINES: list[dict] = [
    # ---- Europe (19) ----
    {
        "id": "europipe_ii", "name": "Europipe II", "region": "EUR", "commodity": "natural_gas",
        "diameter_class": "36_plus", "status": "operational", "capacity": 71.0, "unit": "MCM/d",
        "operator": "Gassco", "countries": ["NO", "DE"], "ticker": "TTF=F", "gasflow_edge_id": "EGTNONWE",
        "coords": [[59.28, 5.51], [58.30, 5.10], [56.90, 5.45], [55.30, 6.25], [53.67, 7.48]],
    },
    {
        "id": "langeled", "name": "Langeled Pipeline", "region": "EUR", "commodity": "natural_gas",
        "diameter_class": "36_plus", "status": "operational", "capacity": 72.0, "unit": "MCM/d",
        "operator": "Gassco", "countries": ["NO", "GB"], "ticker": "TTF=F", "gasflow_edge_id": "EGTNONWE",
        "coords": [[62.85, 6.93], [60.90, 3.80], [58.37, 1.91], [56.00, 1.15], [53.65, 0.12]],
    },
    {
        "id": "franpipe", "name": "Franpipe", "region": "EUR", "commodity": "natural_gas",
        "diameter_class": "36_plus", "status": "operational", "capacity": 55.0, "unit": "MCM/d",
        "operator": "Gassco", "countries": ["NO", "FR"], "ticker": "TTF=F", "gasflow_edge_id": "EGTNONWE",
        "coords": [[58.19, 2.47], [56.20, 3.10], [54.10, 3.45], [52.30, 2.80], [51.04, 2.38]],
    },
    {
        "id": "tenp", "name": "TENP (Trans Europa Naturgas)", "region": "EUR", "commodity": "natural_gas",
        "diameter_class": "36_plus", "status": "operational", "capacity": 48.0, "unit": "MCM/d",
        "operator": "Open Grid Europe / Fluxys TENP", "countries": ["NL", "DE", "CH", "IT"],
        "ticker": "TTF=F", "gasflow_edge_id": "HUBTTFTHE",
        "coords": [[50.81, 6.02], [50.25, 6.75], [49.45, 7.60], [48.55, 7.95], [47.56, 7.91], [46.46, 8.39]],
    },
    {
        "id": "megal", "name": "MEGAL (Mittel-Europäische Gasleitung)", "region": "EUR", "commodity": "natural_gas",
        "diameter_class": "36_plus", "status": "operational", "capacity": 60.0, "unit": "MCM/d",
        "operator": "Open Grid Europe / GRTgaz", "countries": ["CZ", "DE", "FR"],
        "ticker": "TTF=F", "gasflow_edge_id": "HUBPEGTHE",
        "coords": [[49.64, 12.50], [49.45, 11.10], [49.75, 9.60], [49.75, 8.48], [49.18, 7.26]],
    },
    {
        "id": "yamal_europe", "name": "Yamal-Europe Pipeline", "region": "EUR", "commodity": "natural_gas",
        "diameter_class": "not_operational", "status": "suspended_westbound", "capacity": 90.0, "unit": "MCM/d",
        "operator": "EuRoPol Gaz / GASCADE", "countries": ["RU", "BY", "PL", "DE"],
        "ticker": "TTF=F", "gasflow_edge_id": "EGTNWCEE",
        "coords": [[57.04, 34.96], [54.60, 31.10], [53.22, 26.68], [53.05, 23.85], [52.65, 19.60], [52.46, 14.55]],
    },
    {
        "id": "turkstream", "name": "TurkStream", "region": "EUR", "commodity": "natural_gas",
        "diameter_class": "36_plus", "status": "operational", "capacity": 86.0, "unit": "MCM/d",
        "operator": "South Stream Transport / Bulgartransgaz", "countries": ["RU", "TR", "BG", "RS", "HU"],
        "ticker": "TTF=F", "gasflow_edge_id": "EGTRUSEE",
        "coords": [[44.82, 37.33], [43.50, 34.20], [42.10, 30.80], [41.64, 28.09], [41.97, 27.15], [43.35, 24.60], [44.80, 20.60], [46.25, 20.15]],
    },
    {
        "id": "tap", "name": "Trans Adriatic Pipeline (TAP)", "region": "EUR", "commodity": "natural_gas",
        "diameter_class": "36_plus", "status": "operational", "capacity": 28.0, "unit": "MCM/d",
        "operator": "TAP AG", "countries": ["GR", "AL", "IT"],
        "ticker": "TTF=F", "gasflow_edge_id": "EGTSEITA",
        "coords": [[40.96, 26.32], [41.12, 25.40], [40.68, 22.95], [40.62, 20.78], [40.72, 19.55], [40.28, 18.42]],
    },
    {
        "id": "tanap", "name": "Trans-Anatolian Pipeline (TANAP)", "region": "MEA", "commodity": "natural_gas",
        "diameter_class": "36_plus", "status": "operational", "capacity": 44.0, "unit": "MCM/d",
        "operator": "SOCAR / BOTAS / BP", "countries": ["AZ", "GE", "TR", "GR"],
        "ticker": "TTF=F", "gasflow_edge_id": "EGTAZSEE",
        "coords": [[41.58, 42.73], [40.25, 41.20], [39.75, 37.02], [39.78, 32.85], [39.77, 30.52], [40.55, 27.45], [40.96, 26.32]],
    },
    {
        "id": "baltic_pipe", "name": "Baltic Pipe", "region": "EUR", "commodity": "natural_gas",
        "diameter_class": "24_to_36", "status": "operational", "capacity": 27.4, "unit": "MCM/d",
        "operator": "Energinet / GAZ-SYSTEM", "countries": ["NO", "DK", "PL"],
        "ticker": "TTF=F", "gasflow_edge_id": "HUBETFPL",
        "coords": [[56.10, 5.75], [55.70, 8.20], [55.45, 9.65], [55.25, 12.15], [54.65, 13.70], [54.09, 15.06]],
    },
    {
        "id": "medgaz", "name": "Medgaz Pipeline", "region": "EUR", "commodity": "natural_gas",
        "diameter_class": "24_to_36", "status": "operational", "capacity": 29.0, "unit": "MCM/d",
        "operator": "Sonatrach / Naturgy", "countries": ["DZ", "ES"],
        "ticker": "TTF=F", "gasflow_edge_id": "EGTNAIBE",
        "coords": [[32.92, 3.27], [34.50, 0.50], [35.30, -1.39], [36.10, -1.90], [36.84, -2.46]],
    },
    {
        "id": "maghreb_europe", "name": "Maghreb-Europe Pipeline (GME)", "region": "EUR", "commodity": "natural_gas",
        "diameter_class": "24_to_36", "status": "reverse_flow", "capacity": 32.0, "unit": "MCM/d",
        "operator": "Enagás / ONHYM", "countries": ["DZ", "MA", "ES"],
        "ticker": "TTF=F", "gasflow_edge_id": "EGTNAIBE",
        "coords": [[33.90, -2.05], [34.15, -4.00], [35.20, -5.50], [35.80, -5.68], [36.01, -5.60], [37.88, -4.78]],
    },
    {
        "id": "greenstream", "name": "Greenstream Pipeline", "region": "EUR", "commodity": "natural_gas",
        "diameter_class": "24_to_36", "status": "operational", "capacity": 30.0, "unit": "MCM/d",
        "operator": "Eni / NOC Libya", "countries": ["LY", "IT"],
        "ticker": "TTF=F", "gasflow_edge_id": "EGTNAITA",
        "coords": [[32.85, 12.23], [34.20, 12.80], [35.75, 13.55], [37.07, 14.25]],
    },
    {
        "id": "nord_stream", "name": "Nord Stream 1 & 2", "region": "EUR", "commodity": "natural_gas",
        "diameter_class": "not_operational", "status": "not_operational", "capacity": 150.0, "unit": "MCM/d",
        "operator": "Nord Stream AG", "countries": ["RU", "DE"],
        "ticker": "TTF=F", "gasflow_edge_id": "EGTRUNWE",
        "coords": [[60.53, 28.08], [59.85, 24.50], [58.75, 20.50], [56.90, 18.60], [55.35, 15.50], [54.14, 13.66]],
    },
    {
        "id": "eastmed", "name": "EastMed Gas Pipeline", "region": "EUR", "commodity": "natural_gas",
        "diameter_class": "planned", "status": "planned", "capacity": 27.4, "unit": "MCM/d",
        "operator": "IGI Poseidon", "countries": ["IL", "CY", "GR", "IT"],
        "ticker": "TTF=F",
        "coords": [[33.00, 34.05], [34.68, 33.05], [35.15, 26.20], [36.60, 23.00], [38.30, 21.10], [40.15, 18.49]],
    },
    {
        "id": "midcat", "name": "MidCat / H2Med Pyrenees Corridor", "region": "EUR", "commodity": "natural_gas",
        "diameter_class": "planned", "status": "planned", "capacity": 20.0, "unit": "MCM/d",
        "operator": "Enagás / GRTgaz / Teréga", "countries": ["ES", "FR"],
        "ticker": "TTF=F",
        "coords": [[41.35, 2.15], [41.98, 2.82], [42.70, 3.05], [43.30, 5.37]],
    },
    {
        "id": "interconnector_uk_be", "name": "Interconnector (Bacton-Zeebrugge)", "region": "EUR", "commodity": "natural_gas",
        "diameter_class": "24_to_36", "status": "operational", "capacity": 70.0, "unit": "MCM/d",
        "operator": "Fluxys Interconnector", "countries": ["GB", "BE"],
        "ticker": "TTF=F", "gasflow_edge_id": "HUBNBPZTP",
        "coords": [[52.85, 1.46], [52.10, 2.35], [51.33, 3.20]],
    },
    {
        "id": "balticconnector", "name": "Balticconnector", "region": "EUR", "commodity": "natural_gas",
        "diameter_class": "under_24", "status": "operational", "capacity": 7.2, "unit": "MCM/d",
        "operator": "Gasgrid Finland / Elering", "countries": ["FI", "EE"],
        "ticker": "TTF=F",
        "coords": [[60.03, 24.00], [59.68, 24.05], [59.35, 24.06]],
    },
    {
        "id": "vip_pirineos", "name": "VIP Pirineos (Larrau Interconnector)", "region": "EUR", "commodity": "natural_gas",
        "diameter_class": "under_24", "status": "operational", "capacity": 16.5, "unit": "MCM/d",
        "operator": "Enagás / Teréga", "countries": ["ES", "FR"],
        "ticker": "TTF=F", "gasflow_edge_id": "EGTNWIBE",
        "coords": [[41.65, -0.88], [42.55, -0.95], [43.02, -0.96], [43.41, -0.62]],
    },
    # ---- Americas (8) ----
    {
        "id": "gasbol", "name": "GASBOL (Bolivia-Brazil Pipeline)", "region": "LATAM", "commodity": "natural_gas",
        "diameter_class": "24_to_36", "status": "operational", "capacity": 30.0, "unit": "MCM/d",
        "operator": "TBG / GTB", "countries": ["BO", "BR"], "ticker": "PETR4",
        "coords": [[-17.85, -62.95], [-19.01, -57.65], [-20.46, -54.62], [-22.76, -47.15], [-25.43, -49.27], [-29.92, -51.18]],
    },
    {
        "id": "rota_3", "name": "Rota 3 Pre-Salt Gas Pipeline", "region": "LATAM", "commodity": "natural_gas",
        "diameter_class": "under_24", "status": "operational", "capacity": 18.0, "unit": "MCM/d",
        "operator": "Petrobras", "countries": ["BR"], "ticker": "PETR4",
        "coords": [[-24.65, -42.45], [-23.80, -42.65], [-22.92, -42.82], [-22.74, -42.86]],
    },
    {
        "id": "vaca_muerta_nk", "name": "Gasoducto Perito Moreno (Vaca Muerta NK)", "region": "LATAM", "commodity": "natural_gas",
        "diameter_class": "36_plus", "status": "operational", "capacity": 21.0, "unit": "MCM/d",
        "operator": "ENARSA / TGS", "countries": ["AR"], "ticker": "YPF",
        "coords": [[-38.45, -68.62], [-37.75, -66.10], [-36.75, -62.96], [-32.95, -60.95]],
    },
    {
        "id": "transcanada_mainline", "name": "TC Energy Canadian Mainline", "region": "NAM", "commodity": "natural_gas",
        "diameter_class": "36_plus", "status": "operational", "capacity": 165.0, "unit": "MCM/d",
        "operator": "TC Energy", "countries": ["CA", "US"], "ticker": "TRP",
        "coords": [[50.96, -110.00], [50.45, -104.61], [49.90, -97.14], [48.38, -89.25], [46.31, -79.46], [43.65, -79.38], [45.50, -73.57]],
    },
    {
        "id": "permian_highway", "name": "Permian Highway Pipeline (PHP)", "region": "NAM", "commodity": "natural_gas",
        "diameter_class": "36_plus", "status": "operational", "capacity": 75.0, "unit": "MCM/d",
        "operator": "Kinder Morgan", "countries": ["US"], "ticker": "KMI",
        "coords": [[31.27, -103.05], [30.65, -100.80], [30.28, -98.87], [29.79, -95.82]],
    },
    {
        "id": "colonial", "name": "Colonial Pipeline", "region": "NAM", "commodity": "refined_products",
        "diameter_class": "36_plus", "status": "operational", "capacity": 2.5, "unit": "Mb/d",
        "operator": "Colonial Pipeline Co.", "countries": ["US"], "ticker": "XOM",
        "coords": [[29.76, -95.25], [30.45, -91.15], [33.75, -84.39], [36.07, -79.79], [38.90, -77.04], [40.62, -74.24]],
    },
    {
        "id": "keystone", "name": "Keystone Pipeline System", "region": "NAM", "commodity": "crude_oil",
        "diameter_class": "36_plus", "status": "operational", "capacity": 0.62, "unit": "Mb/d",
        "operator": "South Bow / TC Energy", "countries": ["CA", "US"], "ticker": "CL=F",
        "coords": [[52.67, -111.31], [49.85, -101.20], [45.50, -97.90], [40.04, -97.02], [35.98, -96.77], [29.88, -93.94]],
    },
    {
        "id": "enbridge_line_5", "name": "Enbridge Line 5", "region": "NAM", "commodity": "crude_oil",
        "diameter_class": "24_to_36", "status": "operational", "capacity": 0.54, "unit": "Mb/d",
        "operator": "Enbridge", "countries": ["US", "CA"], "ticker": "ENB",
        "coords": [[46.72, -92.10], [46.20, -87.40], [45.81, -84.73], [44.30, -84.20], [42.97, -82.41]],
    },
    # ---- Eurasia & Middle East (5) ----
    {
        "id": "power_of_siberia", "name": "Power of Siberia", "region": "APAC", "commodity": "natural_gas",
        "diameter_class": "36_plus", "status": "operational", "capacity": 104.0, "unit": "MCM/d",
        "operator": "Gazprom / CNPC", "countries": ["RU", "CN"], "ticker": "0857.HK",
        "coords": [[60.65, 111.65], [58.60, 121.50], [53.99, 123.94], [50.25, 127.53], [45.75, 126.64], [41.80, 123.43]],
    },
    {
        "id": "btc", "name": "Baku-Tbilisi-Ceyhan (BTC)", "region": "MEA", "commodity": "crude_oil",
        "diameter_class": "36_plus", "status": "operational", "capacity": 1.2, "unit": "Mb/d",
        "operator": "BP / SOCAR", "countries": ["AZ", "GE", "TR"], "ticker": "BZ=F",
        "coords": [[40.17, 49.46], [41.55, 45.05], [41.30, 42.90], [39.90, 41.27], [38.73, 37.90], [36.88, 35.93]],
    },
    {
        "id": "east_west_saudi", "name": "Saudi East-West Crude Pipeline (Petroline)", "region": "MEA", "commodity": "crude_oil",
        "diameter_class": "36_plus", "status": "operational", "capacity": 5.0, "unit": "Mb/d",
        "operator": "Saudi Aramco", "countries": ["SA"], "ticker": "BZ=F",
        "coords": [[25.93, 49.67], [25.25, 46.80], [24.65, 43.40], [24.09, 38.06]],
    },
    {
        "id": "espo", "name": "Eastern Siberia-Pacific Ocean (ESPO)", "region": "APAC", "commodity": "crude_oil",
        "diameter_class": "36_plus", "status": "operational", "capacity": 1.6, "unit": "Mb/d",
        "operator": "Transneft", "countries": ["RU", "CN"], "ticker": "BZ=F",
        "coords": [[55.94, 98.00], [56.80, 105.80], [56.65, 115.60], [53.99, 123.94], [48.48, 135.07], [42.74, 133.01]],
    },
    {
        "id": "tapi", "name": "TAPI Gas Pipeline", "region": "APAC", "commodity": "natural_gas",
        "diameter_class": "planned", "status": "planned", "capacity": 90.0, "unit": "MCM/d",
        "operator": "TAPI Pipeline Co.", "countries": ["TM", "AF", "PK", "IN"], "ticker": "TTF=F",
        "coords": [[37.40, 62.60], [34.35, 62.20], [31.62, 65.72], [30.18, 67.00], [30.40, 74.03]],
    },
]

_DIAMETER_IN = {"36_plus": 42, "24_to_36": 30, "under_24": 20, "planned": 36, "not_operational": 48}
for _p in PIPELINES:
    _p.setdefault("diameter_in", _DIAMETER_IN[_p["diameter_class"]])


# ------------------------------------------------------------------ Layer 2: Maritime Trade Flows (22 corridors)

TRADE_FLOWS: list[dict] = [
    {
        "id": "crude_persian_asia", "name": "Persian Gulf -> East Asia Crude", "commodity": "Crude Oil",
        "origin": "Ras Tanura / Basrah", "destination": "Ningbo / Yokohama", "volume_label": "14.2 Mb/d",
        "share_pct": 33.5, "ticker": "BZ=F",
        "coords": [[26.64, 50.16], [26.55, 56.30], [23.80, 60.50], [14.50, 68.50], [5.40, 80.50],
                   [5.20, 95.50], [1.26, 103.82], [9.50, 111.00], [19.80, 117.50], [29.87, 121.95]],
    },
    {
        "id": "crude_persian_europe_suez", "name": "Persian Gulf -> NW Europe Crude (Suez)", "commodity": "Crude Oil",
        "origin": "Ras Tanura / Yanbu", "destination": "Rotterdam", "volume_label": "2.4 Mb/d",
        "share_pct": 5.8, "ticker": "BZ=F",
        "coords": [[26.64, 50.16], [26.55, 56.30], [22.50, 60.00], [15.50, 53.50], [12.58, 43.33],
                   [21.00, 38.20], [29.95, 32.56], [31.26, 32.31], [35.50, 18.00], [36.00, -5.50],
                   [42.50, -9.80], [49.40, -4.50], [51.92, 4.10]],
    },
    {
        "id": "crude_persian_europe_cape", "name": "Persian Gulf -> Europe Crude (Cape Reroute)", "commodity": "Crude Oil",
        "origin": "Ras Tanura", "destination": "Rotterdam", "volume_label": "1.9 Mb/d",
        "share_pct": 4.5, "ticker": "BZ=F",
        "coords": [[26.64, 50.16], [26.55, 56.30], [16.00, 57.50], [0.00, 49.00], [-16.00, 42.50],
                   [-34.85, 19.50], [-34.60, 17.50], [-18.00, 7.00], [4.00, -13.00], [26.00, -18.00],
                   [42.50, -10.00], [49.40, -4.50], [51.92, 4.10]],
    },
    {
        "id": "crude_us_gulf_europe", "name": "US Gulf Coast -> Europe WTI Crude", "commodity": "Crude Oil",
        "origin": "Corpus Christi / Houston", "destination": "Rotterdam / Wilhelmshaven", "volume_label": "1.8 Mb/d",
        "share_pct": 4.2, "ticker": "CL=F",
        "coords": [[27.80, -97.05], [25.50, -88.00], [24.20, -80.80], [31.50, -72.00], [40.50, -50.00],
                   [47.50, -24.00], [49.60, -5.00], [51.92, 4.10]],
    },
    {
        "id": "crude_brazil_china", "name": "Brazil Pre-Salt -> China Crude", "commodity": "Crude Oil",
        "origin": "Porto do Açu / São Sebastião", "destination": "Qingdao", "volume_label": "1.1 Mb/d",
        "share_pct": 2.6, "ticker": "PETR4",
        "coords": [[-22.00, -40.90], [-29.00, -25.00], [-35.20, 0.00], [-35.20, 18.80], [-28.00, 44.00],
                   [-12.00, 74.00], [1.26, 103.82], [14.00, 114.00], [25.50, 121.00], [36.07, 120.38]],
    },
    {
        "id": "crude_west_africa_europe", "name": "West Africa -> NW Europe Crude", "commodity": "Crude Oil",
        "origin": "Bonny / Luanda", "destination": "Rotterdam / Trieste", "volume_label": "1.3 Mb/d",
        "share_pct": 3.1, "ticker": "BZ=F",
        "coords": [[4.25, 7.15], [3.00, -5.00], [14.50, -18.50], [28.00, -17.50], [38.00, -10.50],
                   [47.50, -6.50], [51.92, 4.10]],
    },
    {
        "id": "lng_us_gulf_europe", "name": "US Gulf LNG -> NW Europe", "commodity": "LNG",
        "origin": "Sabine Pass / Freeport", "destination": "Gate Rotterdam / Milford Haven", "volume_label": "58 Mt/yr",
        "share_pct": 14.5, "ticker": "LNG",
        "coords": [[29.73, -93.87], [25.20, -86.50], [24.60, -80.20], [33.50, -68.00], [43.00, -42.00],
                   [49.50, -15.00], [51.70, -5.05], [51.92, 4.10]],
    },
    {
        "id": "lng_us_gulf_asia_panama", "name": "US Gulf LNG -> North Asia (Panama)", "commodity": "LNG",
        "origin": "Sabine Pass", "destination": "Tokyo / Incheon", "volume_label": "26 Mt/yr",
        "share_pct": 6.5, "ticker": "LNG",
        "coords": [[29.73, -93.87], [21.50, -85.00], [13.00, -80.50], [9.08, -79.68], [7.20, -84.00],
                   [16.00, -112.00], [24.00, -148.00], [31.00, 172.00], [34.50, 148.00], [35.45, 139.80]],
    },
    {
        "id": "lng_qatar_europe", "name": "Qatar LNG -> Europe", "commodity": "LNG",
        "origin": "Ras Laffan", "destination": "Zeebrugge / Isle of Grain", "volume_label": "21 Mt/yr",
        "share_pct": 5.3, "ticker": "TTF=F",
        "coords": [[25.93, 51.55], [26.55, 56.30], [21.00, 59.50], [12.58, 43.33], [22.00, 37.80],
                   [30.58, 32.35], [35.00, 21.00], [36.00, -5.50], [45.00, -9.50], [51.33, 3.20]],
    },
    {
        "id": "lng_qatar_asia", "name": "Qatar LNG -> Asia-Pacific", "commodity": "LNG",
        "origin": "Ras Laffan", "destination": "Incheon / Shanghai", "volume_label": "56 Mt/yr",
        "share_pct": 14.0, "ticker": "TTF=F",
        "coords": [[25.93, 51.55], [26.55, 56.30], [17.00, 66.00], [5.50, 80.50], [1.26, 103.82],
                   [12.00, 113.00], [24.00, 119.80], [31.20, 122.40], [37.45, 126.60]],
    },
    {
        "id": "lng_australia_japan", "name": "NW Australia LNG -> Japan & Korea", "commodity": "LNG",
        "origin": "Dampier / Barrow Island", "destination": "Tokyo Bay", "volume_label": "78 Mt/yr",
        "share_pct": 19.5, "ticker": "CVX",
        "coords": [[-20.65, 116.70], [-12.00, 123.00], [-4.50, 127.00], [4.00, 128.00], [16.50, 130.00],
                   [27.50, 134.50], [35.45, 139.80]],
    },
    {
        "id": "iron_pilbara_china", "name": "Pilbara -> China Iron Ore", "commodity": "Iron Ore",
        "origin": "Port Hedland / Dampier", "destination": "Qingdao / Caofeidian", "volume_label": "760 Mt/yr",
        "share_pct": 48.0, "ticker": "BHP",
        "coords": [[-20.31, 118.57], [-11.50, 116.00], [-8.50, 115.70], [-2.50, 118.00], [4.50, 119.50],
                   [13.50, 118.50], [23.50, 119.20], [31.50, 123.00], [36.07, 120.38]],
    },
    {
        "id": "iron_brazil_china", "name": "Brazil -> China Iron Ore (Valemax)", "commodity": "Iron Ore",
        "origin": "Ponta da Madeira / Tubarão", "destination": "Ningbo / Qingdao", "volume_label": "265 Mt/yr",
        "share_pct": 17.0, "ticker": "VALE3",
        "coords": [[-2.57, -44.37], [-8.00, -31.00], [-22.00, -18.00], [-35.10, 18.40], [-30.00, 42.00],
                   [-16.00, 72.00], [-6.00, 105.40], [2.00, 106.50], [16.00, 115.50], [29.87, 121.95]],
    },
    {
        "id": "iron_brazil_europe", "name": "Brazil -> Europe Iron Ore", "commodity": "Iron Ore",
        "origin": "Tubarão / Ponta da Madeira", "destination": "Rotterdam", "volume_label": "52 Mt/yr",
        "share_pct": 3.4, "ticker": "VALE3",
        "coords": [[-20.28, -40.24], [-8.00, -32.00], [10.00, -26.00], [27.00, -18.50], [41.00, -10.50],
                   [49.50, -5.00], [51.92, 4.10]],
    },
    {
        "id": "soy_brazil_china", "name": "Brazil -> China Soybeans & Corn", "commodity": "Soybeans & Grains",
        "origin": "Santos / Paranaguá", "destination": "Rizhao / Shanghai", "volume_label": "74 Mt/yr",
        "share_pct": 44.0, "ticker": "ZS=F",
        "coords": [[-23.96, -46.30], [-30.00, -28.00], [-35.10, -2.00], [-35.20, 18.80], [-26.00, 48.00],
                   [-10.00, 78.00], [1.26, 103.82], [14.00, 114.50], [25.50, 121.00], [35.38, 119.55]],
    },
    {
        "id": "soy_us_gulf_china", "name": "US Gulf -> China Soy & Grains", "commodity": "Soybeans & Grains",
        "origin": "New Orleans", "destination": "Shanghai", "volume_label": "31 Mt/yr",
        "share_pct": 18.5, "ticker": "ZS=F",
        "coords": [[29.00, -89.20], [21.50, -85.00], [13.50, -80.50], [9.08, -79.68], [6.50, -85.00],
                   [15.00, -118.00], [23.00, -155.00], [29.00, 165.00], [31.20, 122.40]],
    },
    {
        "id": "grain_black_sea_mena", "name": "Black Sea -> MENA Wheat & Corn", "commodity": "Soybeans & Grains",
        "origin": "Constanța / Odesa", "destination": "Alexandria / Jeddah", "volume_label": "48 Mt/yr",
        "share_pct": 24.0, "ticker": "ZW=F",
        "coords": [[44.17, 28.66], [42.60, 29.10], [41.12, 29.07], [40.20, 26.40], [37.50, 25.00],
                   [34.20, 27.00], [31.20, 29.90]],
    },
    {
        "id": "copper_chile_china", "name": "Chile & Peru -> China Copper Concentrate", "commodity": "Copper",
        "origin": "Antofagasta / Callao", "destination": "Shanghai / Ningbo", "volume_label": "9.8 Mt/yr",
        "share_pct": 42.0, "ticker": "HG=F",
        "coords": [[-23.65, -70.40], [-14.00, -82.00], [-4.00, -105.00], [8.00, -138.00], [19.00, -172.00],
                   [26.00, 152.00], [30.50, 126.00], [31.20, 122.40]],
    },
    {
        "id": "copper_chile_europe", "name": "Chile -> Europe Refined Copper", "commodity": "Copper",
        "origin": "Antofagasta", "destination": "Hamburg / Antwerp", "volume_label": "1.6 Mt/yr",
        "share_pct": 7.0, "ticker": "HG=F",
        "coords": [[-23.65, -70.40], [-9.00, -80.50], [9.08, -79.68], [18.00, -72.00], [31.00, -52.00],
                   [44.50, -24.00], [49.80, -4.00], [53.55, 8.60]],
    },
    {
        "id": "container_east_asia_europe", "name": "Asia -> Europe Mainline Containers", "commodity": "Containers & Tech",
        "origin": "Shanghai / Shenzhen", "destination": "Rotterdam / Hamburg", "volume_label": "25.4M TEU/yr",
        "share_pct": 21.0, "ticker": "AMKBY",
        "coords": [[31.20, 122.40], [24.20, 119.50], [14.00, 114.00], [1.26, 103.82], [6.00, 80.50],
                   [12.58, 43.33], [22.00, 38.00], [30.58, 32.35], [35.50, 18.00], [36.00, -5.50],
                   [44.00, -9.50], [50.00, -3.50], [51.92, 4.10]],
    },
    {
        "id": "container_east_asia_uswc", "name": "Trans-Pacific Eastbound Containers", "commodity": "Containers & Tech",
        "origin": "Shanghai / Busan", "destination": "Los Angeles / Long Beach", "volume_label": "28.8M TEU/yr",
        "share_pct": 24.5, "ticker": "AMZN",
        "coords": [[31.20, 122.40], [35.10, 129.04], [40.00, 146.00], [46.50, 175.00], [47.00, -152.00],
                   [41.00, -130.00], [33.74, -118.26]],
    },
    {
        "id": "semi_taiwan_us", "name": "Taiwan Semiconductors -> US Tech Corridor", "commodity": "Semiconductors",
        "origin": "Kaohsiung / Taipei", "destination": "San Francisco / Los Angeles", "volume_label": "$115B/yr",
        "share_pct": 62.0, "ticker": "TSM",
        "coords": [[22.61, 120.28], [21.00, 123.50], [28.00, 142.00], [36.00, 168.00], [39.50, -162.00],
                   [38.00, -136.00], [37.75, -122.55]],
    },
]


# ------------------------------------------------------------------ Layer 3: Strategic Chokepoints (12)

CHOKEPOINTS: list[dict] = [
    {
        "id": "hormuz", "name": "Strait of Hormuz", "region": "MEA", "lat": 26.56, "lon": 56.25,
        "daily_vessels": 118, "oil_mbd": 20.9, "lng_share_pct": 20.0, "risk_level": "critical",
        "description": "Primary maritime outlet for Persian Gulf crude oil and Qatari LNG (~21% of global petroleum liquids).",
        "affected_commodities": ["Crude Oil", "LNG", "Petrochemicals"], "portwatch_match": "hormuz",
    },
    {
        "id": "malacca", "name": "Strait of Malacca", "region": "APAC", "lat": 1.43, "lon": 102.89,
        "daily_vessels": 245, "oil_mbd": 23.7, "lng_share_pct": 26.0, "risk_level": "high",
        "description": "Main artery linking Indian Ocean energy suppliers to China, Japan, Korea, and Taiwan.",
        "affected_commodities": ["Crude Oil", "LNG", "Containers", "Iron Ore"], "portwatch_match": "malacca",
    },
    {
        "id": "suez", "name": "Suez Canal", "region": "MEA", "lat": 30.58, "lon": 32.35,
        "daily_vessels": 54, "oil_mbd": 8.8, "lng_share_pct": 8.0, "risk_level": "critical",
        "description": "Shortest maritime link between Europe and Asia; transits sharply sensitive to Red Sea security.",
        "affected_commodities": ["Containers", "Crude Oil", "Refined Products", "LNG", "Grains"], "portwatch_match": "suez",
    },
    {
        "id": "panama", "name": "Panama Canal", "region": "LATAM", "lat": 9.08, "lon": -79.68,
        "daily_vessels": 34, "oil_mbd": 2.1, "lng_share_pct": 6.5, "risk_level": "high",
        "description": "Interoceanic lock canal sensitive to Gatun Lake drought levels; critical for US Gulf LNG & grains to Asia.",
        "affected_commodities": ["LNG", "Containers", "Soybeans & Grains", "LPG"], "portwatch_match": "panama",
    },
    {
        "id": "bab_el_mandeb", "name": "Bab el-Mandeb Strait", "region": "MEA", "lat": 12.58, "lon": 43.33,
        "daily_vessels": 49, "oil_mbd": 8.6, "lng_share_pct": 8.0, "risk_level": "critical",
        "description": "Southern gateway to the Red Sea and Suez Canal between Yemen and Djibouti; elevated maritime security risk.",
        "affected_commodities": ["Crude Oil", "Refined Products", "Containers", "LNG"], "portwatch_match": "mandeb",
    },
    {
        "id": "bosphorus", "name": "Bosphorus Strait", "region": "EUR", "lat": 41.12, "lon": 29.07,
        "daily_vessels": 108, "oil_mbd": 3.4, "lng_share_pct": 0.0, "risk_level": "elevated",
        "description": "Single maritime exit from the Black Sea carrying Kazakh CPC crude and Eastern European grain exports.",
        "affected_commodities": ["Crude Oil", "Wheat", "Corn", "Sunflower Oil"], "portwatch_match": "bospor",
    },
    {
        "id": "gibraltar", "name": "Strait of Gibraltar", "region": "EUR", "lat": 35.97, "lon": -5.49,
        "daily_vessels": 295, "oil_mbd": 5.2, "lng_share_pct": 7.5, "risk_level": "moderate",
        "description": "Western entrance to the Mediterranean Sea handling Atlantic-Med container, LNG, and crude flows.",
        "affected_commodities": ["Containers", "Crude Oil", "LNG", "Grains"], "portwatch_match": "gibraltar",
    },
    {
        "id": "danish_straits", "name": "Danish Straits", "region": "EUR", "lat": 55.55, "lon": 11.00,
        "daily_vessels": 145, "oil_mbd": 3.2, "lng_share_pct": 1.2, "risk_level": "elevated",
        "description": "Baltic Sea maritime outlet for Baltic crude, fertilizers, and Nordic industrial trade.",
        "affected_commodities": ["Crude Oil", "Refined Products", "Fertilizers"], "portwatch_match": "danish",
    },
    {
        "id": "english_channel", "name": "English Channel (Dover Strait)", "region": "EUR", "lat": 50.95, "lon": 1.45,
        "daily_vessels": 420, "oil_mbd": 4.8, "lng_share_pct": 9.0, "risk_level": "moderate",
        "description": "World's busiest shipping lane feeding Rotterdam, Antwerp, Hamburg, and UK energy terminals.",
        "affected_commodities": ["Containers", "LNG", "Crude Oil", "Iron Ore"], "portwatch_match": "dover",
    },
    {
        "id": "cape_good_hope", "name": "Cape of Good Hope", "region": "AFR", "lat": -34.36, "lon": 18.47,
        "daily_vessels": 165, "oil_mbd": 8.9, "lng_share_pct": 11.0, "risk_level": "elevated",
        "description": "Primary long-haul alternative to Suez/Red Sea plus core South America-to-Asia iron ore & soy route.",
        "affected_commodities": ["Containers", "Crude Oil", "Iron Ore", "Soybeans & Grains", "LNG"], "portwatch_match": "cape",
    },
    {
        "id": "taiwan_strait", "name": "Taiwan Strait", "region": "APAC", "lat": 24.30, "lon": 119.50,
        "daily_vessels": 210, "oil_mbd": 4.1, "lng_share_pct": 9.5, "risk_level": "critical",
        "description": "Core artery for nearly half of the global container fleet and Taiwan's leading-edge semiconductor exports.",
        "affected_commodities": ["Semiconductors", "Containers", "LNG", "Iron Ore"], "portwatch_match": "taiwan",
    },
    {
        "id": "luzon_strait", "name": "Luzon Strait", "region": "APAC", "lat": 20.30, "lon": 121.50,
        "daily_vessels": 132, "oil_mbd": 3.5, "lng_share_pct": 6.0, "risk_level": "elevated",
        "description": "Deep-water passage connecting the South China Sea to the Pacific and carrying dense subsea fiber cables.",
        "affected_commodities": ["Containers", "Semiconductors", "LNG", "Iron Ore"], "portwatch_match": "luzon",
    },
]


# ------------------------------------------------------------------ Layer 4: Global Facilities (76 assets)

def _fac(fid, name, kind, company, ticker, country, region, sector, capacity, lat, lon, climate_exposure):
    return {
        "id": fid, "name": name, "kind": kind, "company": company, "ticker": ticker,
        "country": country, "region": region, "sector": sector, "capacity": capacity,
        "lat": lat, "lon": lon, "climate_exposure": climate_exposure,
    }


FACILITIES: list[dict] = [
    # ---- Semiconductors & Lithography (17) ----
    _fac("tsm_fab18", "TSMC Fab 18 (3nm/5nm GigaFab)", "fab", "TSMC", "TSM", "TW", "APAC", "Semiconductors", "160k WPM", 23.11, 120.28, "typhoon/drought"),
    _fac("tsm_hsinchu", "TSMC Hsinchu HQ & Fab 12/20 (2nm)", "hq", "TSMC", "TSM", "TW", "APAC", "Semiconductors", "R&D + 2nm", 24.77, 121.01, "typhoon/drought"),
    _fac("tsm_taichung", "TSMC Fab 15 Taichung", "fab", "TSMC", "TSM", "TW", "APAC", "Semiconductors", "120k WPM", 24.21, 120.62, "typhoon/drought"),
    _fac("tsm_arizona", "TSMC Fab 21 Phoenix", "fab", "TSMC", "TSM", "US", "NAM", "Semiconductors", "60k WPM (4nm/2nm)", 33.78, -112.16, "drought/heatwave"),
    _fac("tsm_kumamoto", "TSMC JASM Fab Kumamoto", "fab", "TSMC", "TSM", "JP", "APAC", "Semiconductors", "55k WPM", 32.89, 130.82, "typhoon"),
    _fac("tsm_dresden", "ESMC Dresden Fab (TSMC JV)", "fab", "TSMC", "TSM", "DE", "EUR", "Semiconductors", "40k WPM (planned)", 51.13, 13.78, "low"),
    _fac("asml_veldhoven", "ASML Veldhoven HQ & EUV Assembly", "hq", "ASML Holding", "ASML", "NL", "EUR", "Semiconductors", "60+ EUV/yr", 51.41, 5.41, "flood"),
    _fac("asml_sandiego", "ASML Cymer EUV Light Source Plant", "manufacturing", "ASML Holding", "ASML", "US", "NAM", "Semiconductors", "EUV lasers", 33.01, -117.09, "wildfire/drought"),
    _fac("nvda_hq", "NVIDIA Endeavor & Voyager HQ", "hq", "NVIDIA", "NVDA", "US", "NAM", "Semiconductors", "AI GPU Design HQ", 37.37, -121.96, "wildfire/drought"),
    _fac("nvda_taipei", "NVIDIA Taipei AI Engineering Hub", "hq", "NVIDIA", "NVDA", "TW", "APAC", "Semiconductors", "Systems & CoWoS Ops", 25.08, 121.57, "typhoon"),
    _fac("intc_chandler", "Intel Ocotillo Campus (Fabs 42/52/62)", "fab", "Intel", "INTC", "US", "NAM", "Semiconductors", "Intel 18A/4", 33.24, -111.88, "drought/heatwave"),
    _fac("intc_hillsboro", "Intel Ronler Acres D1X Oregon", "fab", "Intel", "INTC", "US", "NAM", "Semiconductors", "High-NA EUV R&D", 45.54, -122.92, "wildfire"),
    _fac("intc_ireland", "Intel Fab 34 Leixlip", "fab", "Intel", "INTC", "IE", "EUR", "Semiconductors", "Intel 4 EUV", 53.37, -6.51, "low"),
    _fac("intc_kiryat_gat", "Intel Fab 28 Kiryat Gat", "fab", "Intel", "INTC", "IL", "MEA", "Semiconductors", "10nm/7nm", 31.61, 34.78, "heatwave"),
    _fac("samsung_pyeongtaek", "Samsung Pyeongtaek Mega-Fab Campus", "fab", "Samsung Electronics", "005930.KS", "KR", "APAC", "Semiconductors", "DRAM/NAND/Foundry", 37.04, 127.06, "typhoon"),
    _fac("samsung_taylor", "Samsung Taylor Foundry TX", "fab", "Samsung Electronics", "005930.KS", "US", "NAM", "Semiconductors", "4nm/2nm Foundry", 30.55, -97.45, "heatwave/drought"),
    _fac("skhynix_icheon", "SK Hynix Icheon M16 HBM Fab", "fab", "SK Hynix", "000660.KS", "KR", "APAC", "Semiconductors", "HBM3E Leader", 37.25, 127.49, "flood"),
    # ---- EV Gigafactories & Automotive (8) ----
    _fac("tsla_texas", "Tesla Gigafactory Texas (HQ)", "gigafactory", "Tesla", "TSLA", "US", "NAM", "Automotive", "375k+ EV/yr", 30.22, -97.62, "heatwave"),
    _fac("tsla_nevada", "Tesla Gigafactory Nevada", "gigafactory", "Tesla", "TSLA", "US", "NAM", "Automotive", "39 GWh Batteries", 39.54, -119.44, "wildfire/drought"),
    _fac("tsla_fremont", "Tesla Fremont Factory", "gigafactory", "Tesla", "TSLA", "US", "NAM", "Automotive", "650k EV/yr", 37.49, -121.94, "wildfire"),
    _fac("tsla_shanghai", "Tesla Gigafactory Shanghai", "gigafactory", "Tesla", "TSLA", "CN", "APAC", "Automotive", "950k EV/yr", 30.87, 121.77, "typhoon/flood"),
    _fac("tsla_berlin", "Tesla Gigafactory Berlin-Brandenburg", "gigafactory", "Tesla", "TSLA", "DE", "EUR", "Automotive", "375k EV/yr", 52.40, 13.80, "drought"),
    _fac("byd_shenzhen", "BYD Pingshan HQ & EV Complex", "gigafactory", "BYD", "1211.HK", "CN", "APAC", "Automotive", "3M+ NEV Network", 22.68, 114.34, "typhoon/flood"),
    _fac("byd_camacari", "BYD Camaçari EV Complex", "gigafactory", "BYD", "1211.HK", "BR", "LATAM", "Automotive", "150k EV/yr", -12.66, -38.32, "moderate"),
    _fac("tm_aichi", "Toyota City HQ & Takaoka Complex", "manufacturing", "Toyota Motor", "TM", "JP", "APAC", "Automotive", "3.2M Vehicles/yr (JP)", 35.05, 137.16, "typhoon"),
    # ---- Oil, Gas & Refining (16) ----
    _fac("petr_hq", "Petrobras EDISE Headquarters", "hq", "Petrobras", "PETR4", "BR", "LATAM", "Energy", "2.8 Mb/dboe Operator", -22.91, -43.18, "flood"),
    _fac("petr_replan", "Petrobras REPLAN Refinery (Paulínia)", "refinery", "Petrobras", "PETR4", "BR", "LATAM", "Energy", "434 kb/d", -22.73, -47.13, "drought"),
    _fac("petr_reduc", "Petrobras REDUC Refinery (Duque de Caxias)", "refinery", "Petrobras", "PETR4", "BR", "LATAM", "Energy", "239 kb/d", -22.72, -43.28, "flood"),
    _fac("petr_buzios", "Petrobras Búzios Pre-Salt FPSO Hub", "refinery", "Petrobras", "PETR4", "BR", "LATAM", "Energy", "900+ kb/d Offshore", -24.60, -42.45, "moderate"),
    _fac("xom_baytown", "ExxonMobil Baytown Complex", "refinery", "ExxonMobil", "XOM", "US", "NAM", "Energy", "588 kb/d", 29.74, -95.01, "cyclone/flood"),
    _fac("xom_beaumont", "ExxonMobil Beaumont Refinery", "refinery", "ExxonMobil", "XOM", "US", "NAM", "Energy", "630 kb/d", 30.06, -94.08, "cyclone/flood"),
    _fac("xom_singapore", "ExxonMobil Jurong Island Complex", "refinery", "ExxonMobil", "XOM", "SG", "APAC", "Energy", "592 kb/d", 1.27, 103.69, "heatwave"),
    _fac("xom_guyana", "ExxonMobil Stabroek Offshore Block", "refinery", "ExxonMobil", "XOM", "GY", "LATAM", "Energy", "650 kb/d FPSOs", 7.95, -56.95, "moderate"),
    _fac("shel_pernis", "Shell Energy & Chemicals Park Rotterdam (Pernis)", "refinery", "Shell", "SHEL", "NL", "EUR", "Energy", "404 kb/d", 51.88, 4.37, "flood"),
    _fac("shel_hq", "Shell Centre London HQ", "hq", "Shell", "SHEL", "GB", "EUR", "Energy", "Global Trading HQ", 51.50, -0.12, "low"),
    _fac("shel_prelude", "Shell Prelude FLNG Facility", "lng_terminal", "Shell", "SHEL", "AU", "APAC", "Energy", "3.6 Mt/yr LNG", -13.79, 123.32, "cyclone"),
    _fac("cvx_pascagoula", "Chevron Pascagoula Refinery", "refinery", "Chevron", "CVX", "US", "NAM", "Energy", "356 kb/d", 30.34, -88.49, "cyclone"),
    _fac("cvx_gorgon", "Chevron Gorgon LNG (Barrow Island)", "lng_terminal", "Chevron", "CVX", "AU", "APAC", "Energy", "15.6 Mt/yr LNG", -20.80, 115.45, "cyclone"),
    _fac("aramco_abqaiq", "Saudi Aramco Abqaiq Processing Hub", "refinery", "Saudi Aramco", "2222.SR", "SA", "MEA", "Energy", "7.0 Mb/d Stabilization", 25.93, 49.68, "heatwave"),
    _fac("aramco_rastanura", "Saudi Aramco Ras Tanura Terminal", "port", "Saudi Aramco", "2222.SR", "SA", "MEA", "Energy", "6.5 Mb/d Export", 26.64, 50.16, "heatwave"),
    _fac("reliance_jamnagar", "Reliance Jamnagar Refining Complex", "refinery", "Reliance Industries", "RELIANCE.NS", "IN", "APAC", "Energy", "1.4 Mb/d (World #1)", 22.35, 69.87, "cyclone/heatwave"),
    # ---- LNG Terminals (9) ----
    _fac("lng_sabine", "Cheniere Sabine Pass LNG", "lng_terminal", "Cheniere Energy", "LNG", "US", "NAM", "Energy", "30 Mt/yr Export", 29.74, -93.87, "cyclone"),
    _fac("lng_corpus", "Cheniere Corpus Christi LNG", "lng_terminal", "Cheniere Energy", "LNG", "US", "NAM", "Energy", "25 Mt/yr Export", 27.88, -97.27, "cyclone"),
    _fac("lng_freeport", "Freeport LNG Terminal", "lng_terminal", "Freeport LNG", "LNG", "US", "NAM", "Energy", "15 Mt/yr Export", 28.93, -95.32, "cyclone"),
    _fac("lng_raslaffan", "QatarEnergy Ras Laffan LNG Mega-Hub", "lng_terminal", "QatarEnergy", "TTF=F", "QA", "MEA", "Energy", "77 Mt/yr -> 126 Mt/yr", 25.93, 51.54, "heatwave"),
    _fac("lng_gate", "Gate LNG Terminal Rotterdam", "lng_terminal", "Gasunie / Vopak", "TTF=F", "NL", "EUR", "Energy", "16 bcm/yr Regas", 51.96, 4.05, "flood"),
    _fac("lng_grain", "Isle of Grain LNG Terminal", "lng_terminal", "National Grid", "NGG", "GB", "EUR", "Energy", "20 bcm/yr Regas", 51.44, 0.71, "flood"),
    _fac("lng_wilhelmshaven", "Wilhelmshaven FSRU LNG Terminal", "lng_terminal", "Uniper / DET", "TTF=F", "DE", "EUR", "Energy", "7.5 bcm/yr Regas", 53.57, 8.15, "flood"),
    _fac("lng_dunkerque", "Dunkerque LNG Terminal", "lng_terminal", "Fluxys", "TTF=F", "FR", "EUR", "Energy", "13 bcm/yr Regas", 51.03, 2.25, "flood"),
    _fac("lng_guanabara", "Petrobras Guanabara Bay LNG FSRU", "lng_terminal", "Petrobras", "PETR4", "BR", "LATAM", "Energy", "20 MCM/d Regas", -22.82, -43.16, "moderate"),
    # ---- Mining & Metals (11) ----
    _fac("vale_carajas", "Vale Carajás S11D Iron Ore Mine", "mine", "Vale", "VALE3", "BR", "LATAM", "Materials", "90 Mt/yr High-Grade", -6.40, -50.35, "drought/wildfire"),
    _fac("vale_itabira", "Vale Itabira & Minas Gerais Complex", "mine", "Vale", "VALE3", "BR", "LATAM", "Materials", "110 Mt/yr Southeast", -19.62, -43.23, "flood"),
    _fac("vale_pdm", "Vale Ponta da Madeira Terminal (São Luís)", "port", "Vale", "VALE3", "BR", "LATAM", "Materials", "230 Mt/yr Iron Ore", -2.57, -44.37, "moderate"),
    _fac("vale_tubarao", "Vale Porto de Tubarão (Vitória)", "port", "Vale", "VALE3", "BR", "LATAM", "Materials", "105 Mt/yr Iron Ore", -20.28, -40.24, "moderate"),
    _fac("bhp_pilbara", "BHP Pilbara Iron Ore & Port Hedland", "mine", "BHP Group", "BHP", "AU", "APAC", "Materials", "285 Mt/yr Iron Ore", -22.90, 119.20, "cyclone/heatwave"),
    _fac("bhp_escondida", "BHP Escondida Copper Mine", "mine", "BHP Group", "BHP", "CL", "LATAM", "Materials", "1.1 Mt/yr Cu (World #1)", -24.27, -69.07, "drought"),
    _fac("rio_pilbara", "Rio Tinto Pilbara & Dampier Hub", "mine", "Rio Tinto", "RIO", "AU", "APAC", "Materials", "330 Mt/yr Iron Ore", -22.55, 117.75, "cyclone/heatwave"),
    _fac("rio_oyutolgoi", "Rio Tinto Oyu Tolgoi Copper-Gold", "mine", "Rio Tinto", "RIO", "MN", "APAC", "Materials", "500 kt/yr Cu Ramp", 43.01, 106.84, "drought"),
    _fac("fcx_grasberg", "Freeport-McMoRan Grasberg Mine", "mine", "Freeport-McMoRan", "FCX", "ID", "APAC", "Materials", "770 kt/yr Cu + Gold", -4.05, 137.12, "flood"),
    _fac("fcx_cerroverde", "Freeport-McMoRan Cerro Verde", "mine", "Freeport-McMoRan", "FCX", "PE", "LATAM", "Materials", "450 kt/yr Cu", -16.55, -71.60, "drought"),
    _fac("glen_katanga", "Glencore Kamoto Copper & Cobalt", "mine", "Glencore", "GLEN.L", "CD", "AFR", "Materials", "250 kt Cu / 30 kt Co", -10.72, 25.43, "flood"),
    # ---- Global Mega-Ports (8) ----
    _fac("port_shanghai", "Port of Shanghai (Yangshan Deepwater)", "port", "SIPG", "600018.SS", "CN", "APAC", "Logistics", "49M TEU/yr (#1)", 30.63, 122.07, "typhoon/flood"),
    _fac("port_singapore", "Port of Singapore (Tuas / PSA)", "port", "PSA International", "SG", "SG", "APAC", "Logistics", "39M TEU/yr (#2)", 1.26, 103.82, "heatwave"),
    _fac("port_rotterdam", "Port of Rotterdam (Maasvlakte II)", "port", "Port of Rotterdam", "TTF=F", "NL", "EUR", "Logistics", "440 Mt/yr Europe #1", 51.95, 4.02, "flood"),
    _fac("port_antwerp", "Port of Antwerp-Bruges", "port", "Port of Antwerp-Bruges", "EWG", "BE", "EUR", "Logistics", "270 Mt/yr Petrochem", 51.28, 4.34, "flood"),
    _fac("port_santos", "Porto de Santos", "port", "APS Santos", "RAIL3", "BR", "LATAM", "Logistics", "173 Mt/yr LatAm #1", -23.96, -46.30, "flood"),
    _fac("port_paranagua", "Porto de Paranaguá", "port", "Portos do Paraná", "SLCE3", "BR", "LATAM", "Logistics", "65 Mt/yr Grains", -25.50, -48.52, "flood"),
    _fac("port_lalb", "Port of Los Angeles / Long Beach", "port", "San Pedro Bay Complex", "AMZN", "US", "NAM", "Logistics", "18M TEU/yr US #1", 33.74, -118.26, "wildfire"),
    _fac("port_jebel_ali", "Port of Jebel Ali (DP World)", "port", "DP World", "DXB", "AE", "MEA", "Logistics", "14.5M TEU/yr MENA #1", 25.01, 55.06, "heatwave"),
    # ---- Big Tech Corporate Hubs, Assembly & Cloud (7) ----
    _fac("aapl_hq", "Apple Park Cupertino HQ", "hq", "Apple", "AAPL", "US", "NAM", "Technology", "Global Design & Silicon", 37.33, -122.01, "wildfire/drought"),
    _fac("aapl_zhengzhou", "Foxconn Zhengzhou Assembly Hub (Apple)", "manufacturing", "Apple / Foxconn", "AAPL", "CN", "APAC", "Technology", "iPhone Primary Assembly", 34.53, 113.84, "flood"),
    _fac("aapl_chennai", "Foxconn Sriperumbudur Plant (Apple India)", "manufacturing", "Apple / Foxconn", "AAPL", "IN", "APAC", "Technology", "India iPhone Assembly", 12.97, 79.95, "cyclone/heatwave"),
    _fac("msft_hq", "Microsoft Redmond Campus HQ", "hq", "Microsoft", "MSFT", "US", "NAM", "Technology", "Global Cloud & AI HQ", 47.64, -122.13, "wildfire"),
    _fac("msft_dublin", "Microsoft EMEA Cloud Campus Dublin", "datacenter", "Microsoft", "MSFT", "IE", "EUR", "Technology", "Azure Europe North", 53.32, -6.43, "low"),
    _fac("amzn_hq", "Amazon Seattle Day 1 HQ", "hq", "Amazon", "AMZN", "US", "NAM", "Technology", "Global Retail & AWS HQ", 47.62, -122.34, "wildfire"),
    _fac("amzn_us_east", "AWS US-East-1 Northern Virginia Cluster", "datacenter", "Amazon", "AMZN", "US", "NAM", "Technology", "3+ GW Cloud Core", 39.04, -77.49, "heatwave"),
]


# ------------------------------------------------------------------ Layer 5: Climate Risk Zones (20 polygons)

CLIMATE_RISK: list[dict] = [
    {
        "id": "gulf_hurricane_corridor", "title": "US Gulf Coast Hurricane Corridor",
        "title_pt": "Corredor de Furacões — Golfo dos EUA", "region": "NAM",
        "hazard": "cyclone", "severity": 88, "lat": 28.5, "lon": -92.5, "weather_city_id": "MEX",
        "coords": [[25.5, -97.8], [25.5, -87.0], [31.0, -87.0], [31.0, -97.8]],
        "impact_summary": "Concentrates ~48% of US refining capacity and ~70% of US LNG export terminals.",
        "impact_summary_pt": "Concentra ~48% da capacidade de refino dos EUA e ~70% dos terminais de exportação de GNL.",
        "affected_sectors": ["Energy", "Chemicals", "Shipping"],
        "affected_tickers": ["XOM", "CVX", "LNG", "KMI"],
    },
    {
        "id": "western_pacific_typhoon", "title": "Western Pacific Typhoon Alley (Taiwan-Okinawa)",
        "title_pt": "Corredor de Tufões — Taiwan e Pacífico Oeste", "region": "APAC",
        "hazard": "cyclone", "severity": 86, "lat": 24.0, "lon": 122.0, "weather_city_id": "HKG",
        "coords": [[20.5, 118.5], [20.5, 126.0], [27.5, 126.0], [27.5, 118.5]],
        "impact_summary": "Direct typhoon track across leading-edge semiconductor fabs and East Asian container hubs.",
        "impact_summary_pt": "Rota direta de tufões sobre fábricas de semicondutores avançados e portos do Leste Asiático.",
        "affected_sectors": ["Semiconductors", "Logistics", "Electronics"],
        "affected_tickers": ["TSM", "NVDA", "AAPL", "2317.TW"],
    },
    {
        "id": "bay_of_bengal_cyclone", "title": "Bay of Bengal Cyclone Basin",
        "title_pt": "Bacia de Ciclones — Baía de Bengala", "region": "APAC",
        "hazard": "cyclone", "severity": 74, "lat": 15.5, "lon": 85.0, "weather_city_id": "BOM",
        "coords": [[11.0, 79.0], [11.0, 91.0], [22.0, 91.0], [22.0, 79.0]],
        "impact_summary": "Seasonal severe cyclones threatening East India electronics assembly and port infrastructure.",
        "impact_summary_pt": "Ciclones sazonais severos ameaçando montagem eletrônica e portos no leste da Índia.",
        "affected_sectors": ["Technology", "Logistics", "Agriculture"],
        "affected_tickers": ["AAPL", "RELIANCE.NS"],
    },
    {
        "id": "nw_australia_cyclone", "title": "Pilbara & NW Shelf Cyclone Belt",
        "title_pt": "Cinturão de Ciclones — Pilbara e NW Austrália", "region": "APAC",
        "hazard": "cyclone", "severity": 78, "lat": -19.5, "lon": 118.5, "weather_city_id": "SYD",
        "coords": [[-23.5, 113.5], [-23.5, 124.0], [-13.0, 124.0], [-13.0, 113.5]],
        "impact_summary": "Recurring port closures at Port Hedland/Dampier impacting seaborne iron ore and LNG loadings.",
        "impact_summary_pt": "Fechamentos recorrentes em Port Hedland/Dampier afetando embarques de minério de ferro e GNL.",
        "affected_sectors": ["Materials", "Energy", "Shipping"],
        "affected_tickers": ["BHP", "RIO", "CVX", "SHEL"],
    },
    {
        "id": "panama_gatun_drought", "title": "Panama Canal / Gatun Lake El Niño Drought",
        "title_pt": "Seca no Lago Gatún — Canal do Panamá", "region": "LATAM",
        "hazard": "drought", "severity": 84, "lat": 9.1, "lon": -79.7, "weather_city_id": "MEX",
        "coords": [[7.8, -81.2], [7.8, -78.2], [10.4, -78.2], [10.4, -81.2]],
        "impact_summary": "Low watershed levels force Neopanamax draft and daily transit caps, rerouting US LNG and grain.",
        "impact_summary_pt": "Níveis baixos forçam restrições de calado e travessias diárias, desviando GNL e grãos dos EUA.",
        "affected_sectors": ["Shipping", "Energy", "Agriculture"],
        "affected_tickers": ["LNG", "AMZN", "ZS=F"],
    },
    {
        "id": "rhine_low_water", "title": "Rhine River Low-Water Logistics Corridor",
        "title_pt": "Estiagem no Rio Reno — Gargalo Logístico", "region": "EUR",
        "hazard": "drought", "severity": 72, "lat": 50.2, "lon": 7.6, "weather_city_id": "FRA",
        "coords": [[47.6, 5.8], [47.6, 9.4], [52.0, 9.4], [52.0, 5.8]],
        "impact_summary": "Kaub choke levels restrict barge loads for German chemicals, coal, and refined fuels.",
        "impact_summary_pt": "Níveis baixos em Kaub restringem barcaças de químicos, carvão e combustíveis na Alemanha.",
        "affected_sectors": ["Chemicals", "Energy", "Industrials"],
        "affected_tickers": ["SHEL", "ASML"],
    },
    {
        "id": "amazon_parana_drought", "title": "Amazon & Paraná-Paraguay Waterway Drought",
        "title_pt": "Seca Hidroviária — Amazônia e Paraná-Paraguai", "region": "LATAM",
        "hazard": "drought", "severity": 79, "lat": -9.5, "lon": -57.0, "weather_city_id": "BSB",
        "coords": [[-17.5, -66.0], [-17.5, -49.0], [-1.5, -49.0], [-1.5, -66.0]],
        "impact_summary": "Disrupts Northern Arc grain barges, Manaus logistics, and hydro reservoirs across Brazil.",
        "impact_summary_pt": "Afeta barcaças de grãos do Arco Norte, logística de Manaus e reservatórios hidrelétricos.",
        "affected_sectors": ["Agriculture", "Utilities", "Materials"],
        "affected_tickers": ["VALE3", "ELET3", "SLCE3", "SUZB3"],
    },
    {
        "id": "us_southwest_drought", "title": "US Southwest / Colorado River Water Stress",
        "title_pt": "Estresse Hídrico — Sudoeste dos EUA", "region": "NAM",
        "hazard": "drought", "severity": 75, "lat": 34.5, "lon": -113.0, "weather_city_id": "CHI",
        "coords": [[31.5, -118.0], [31.5, -108.5], [38.0, -108.5], [38.0, -118.0]],
        "impact_summary": "Structural basin deficit raising ultrapure water recycling and cooling costs for Arizona fabs.",
        "impact_summary_pt": "Déficit estrutural elevando custos de água ultrapura e resfriamento em fabs do Arizona.",
        "affected_sectors": ["Semiconductors", "Utilities", "Agriculture"],
        "affected_tickers": ["TSM", "INTC", "TSLA"],
    },
    {
        "id": "taiwan_water_stress", "title": "Central & Southern Taiwan Fab Water Stress",
        "title_pt": "Estresse Hídrico — Fabs de Taiwan", "region": "APAC",
        "hazard": "drought", "severity": 76, "lat": 23.6, "lon": 120.7, "weather_city_id": "HKG",
        "coords": [[22.5, 119.9], [22.5, 121.6], [25.2, 121.6], [25.2, 119.9]],
        "impact_summary": "Low spring reservoir inflows pose operational water-trucking risks for Hsinchu/Taichung/Tainan fabs.",
        "impact_summary_pt": "Baixos reservatórios impõem riscos operacionais às fabs em Hsinchu, Taichung e Tainan.",
        "affected_sectors": ["Semiconductors", "Technology"],
        "affected_tickers": ["TSM", "NVDA", "AAPL"],
    },
    {
        "id": "california_wildfire", "title": "California & Pacific Coast Wildfire Belt",
        "title_pt": "Cinturão de Incêndios — Califórnia e Costa Oeste", "region": "NAM",
        "hazard": "wildfire", "severity": 81, "lat": 37.5, "lon": -121.0, "weather_city_id": "NYC",
        "coords": [[33.0, -124.5], [33.0, -117.0], [42.0, -117.0], [42.0, -124.5]],
        "impact_summary": "Grid shutoffs, property insurance stress, and air-quality disruptions across Silicon Valley & SoCal.",
        "impact_summary_pt": "Desligamentos de rede, pressão em seguradoras e impacto operacional na Califórnia.",
        "affected_sectors": ["Insurance", "Utilities", "Technology"],
        "affected_tickers": ["AAPL", "NVDA", "TSLA", "MSFT"],
    },
    {
        "id": "alberta_oil_sands_wildfire", "title": "Northern Alberta Boreal Wildfire Zone",
        "title_pt": "Zona de Incêndios Boreais — Alberta (Oil Sands)", "region": "NAM",
        "hazard": "wildfire", "severity": 77, "lat": 56.5, "lon": -111.5, "weather_city_id": "YTO",
        "coords": [[53.0, -116.5], [53.0, -108.0], [59.0, -108.0], [59.0, -116.5]],
        "impact_summary": "Summer boreal wildfires periodically curtail Western Canadian heavy crude & gas output.",
        "impact_summary_pt": "Incêndios florestais no verão reduzem temporariamente a produção de petróleo pesado canadense.",
        "affected_sectors": ["Energy", "Pipelines"],
        "affected_tickers": ["TRP", "ENB", "CL=F"],
    },
    {
        "id": "mediterranean_wildfire", "title": "Southern Europe & Aegean Wildfire Belt",
        "title_pt": "Cinturão de Incêndios — Mediterrâneo", "region": "EUR",
        "hazard": "wildfire", "severity": 73, "lat": 39.0, "lon": 18.0, "weather_city_id": "PAR",
        "coords": [[36.0, 10.0], [36.0, 27.5], [42.5, 27.5], [42.5, 10.0]],
        "impact_summary": "Extreme summer aridity straining Mediterranean power grids, tourism, and coastal corridors.",
        "impact_summary_pt": "Aridez extrema pressionando redes elétricas, turismo e corredores costeiros do Mediterrâneo.",
        "affected_sectors": ["Utilities", "Insurance", "Travel"],
        "affected_tickers": ["TTF=F"],
    },
    {
        "id": "brazil_cerrado_wildfire", "title": "Brazil Cerrado & Pantanal Fire Belt",
        "title_pt": "Cinturão de Queimadas — Cerrado e Pantanal", "region": "LATAM",
        "hazard": "wildfire", "severity": 74, "lat": -16.5, "lon": -52.0, "weather_city_id": "BSB",
        "coords": [[-22.0, -58.5], [-22.0, -45.5], [-10.0, -45.5], [-10.0, -58.5]],
        "impact_summary": "Dry-season fires impacting sugarcane, soy planting windows, pulp forests, and rail corridors.",
        "impact_summary_pt": "Incêndios na seca afetando cana, janela de plantio de soja, florestas de celulose e ferrovias.",
        "affected_sectors": ["Agriculture", "Pulp & Paper", "Logistics"],
        "affected_tickers": ["SUZB3", "SLCE3", "RAIL3", "JBSS3"],
    },
    {
        "id": "south_brazil_flood", "title": "Southern Brazil Extreme Flood Basin (RS)",
        "title_pt": "Bacia de Enchentes Extremas — Sul do Brasil", "region": "LATAM",
        "hazard": "flood", "severity": 80, "lat": -29.8, "lon": -51.8, "weather_city_id": "SAO",
        "coords": [[-32.5, -55.5], [-32.5, -48.5], [-27.0, -48.5], [-27.0, -55.5]],
        "impact_summary": "High-precipitation blocking events disrupting Rio Grande port, highways, steel, and agribusiness.",
        "impact_summary_pt": "Bloqueios atmosféricos severos impactando Porto de Rio Grande, rodovias, siderurgia e agro.",
        "affected_sectors": ["Industrials", "Agriculture", "Logistics"],
        "affected_tickers": ["GGBR4", "PETR4", "WEGE3"],
    },
    {
        "id": "north_sea_storm_surge", "title": "North Sea & Rhine-Meuse Delta Surge Zone",
        "title_pt": "Zona de Ressaca — Mar do Norte e Delta do Reno", "region": "EUR",
        "hazard": "flood", "severity": 68, "lat": 52.2, "lon": 4.2, "weather_city_id": "LON",
        "coords": [[50.8, 0.5], [50.8, 8.8], [54.2, 8.8], [54.2, 0.5]],
        "impact_summary": "Winter North Sea storm surges exposing Europe's top refining, LNG, and container cluster.",
        "impact_summary_pt": "Tempestades de inverno expondo o maior polo europeu de refino, GNL e contêineres.",
        "affected_sectors": ["Logistics", "Energy", "Semiconductors"],
        "affected_tickers": ["SHEL", "ASML", "TTF=F"],
    },
    {
        "id": "yangtze_pearl_flood", "title": "Yangtze & Pearl River Delta Monsoon Floods",
        "title_pt": "Enchentes de Monção — Deltas do Yangtze e Pérola", "region": "APAC",
        "hazard": "flood", "severity": 76, "lat": 27.0, "lon": 117.5, "weather_city_id": "SHA",
        "coords": [[21.8, 112.5], [21.8, 122.5], [32.5, 122.5], [32.5, 112.5]],
        "impact_summary": "Monsoon extremes disrupting EV gigafactories, electronics assembly, and river-sea ports.",
        "impact_summary_pt": "Extremos de monção impactando gigafábricas de VEs, montagem eletrônica e portos chineses.",
        "affected_sectors": ["Automotive", "Technology", "Logistics"],
        "affected_tickers": ["TSLA", "1211.HK", "AAPL"],
    },
    {
        "id": "persian_gulf_heatwave", "title": "Persian Gulf Extreme Wet-Bulb Heat Zone",
        "title_pt": "Calor Extremo (Bulbo Úmido) — Golfo Pérsico", "region": "MEA",
        "hazard": "heatwave", "severity": 82, "lat": 26.0, "lon": 52.0, "weather_city_id": "DXB",
        "coords": [[23.0, 47.5], [23.0, 56.8], [30.0, 56.8], [30.0, 47.5]],
        "impact_summary": "Peak summer heat surges domestic power-burn for AC, tightening regional gas & crude balances.",
        "impact_summary_pt": "Calor extremo eleva demanda elétrica de verão, apertando balanços regionais de gás e petróleo.",
        "affected_sectors": ["Energy", "Utilities", "Logistics"],
        "affected_tickers": ["2222.SR", "BZ=F", "TTF=F"],
    },
    {
        "id": "india_monsoon_heatwave", "title": "Western & Northern India Extreme Heatwave",
        "title_pt": "Onda de Calor Extrema — Índia", "region": "APAC",
        "hazard": "heatwave", "severity": 79, "lat": 24.5, "lon": 74.5, "weather_city_id": "BOM",
        "coords": [[18.5, 68.5], [18.5, 81.5], [30.0, 81.5], [30.0, 68.5]],
        "impact_summary": "Pre-monsoon heat spikes power demand, coal imports, and outdoor industrial labor constraints.",
        "impact_summary_pt": "Calor pré-monção eleva demanda elétrica, importações de carvão e restrições industriais.",
        "affected_sectors": ["Energy", "Utilities", "Materials"],
        "affected_tickers": ["RELIANCE.NS"],
    },
    {
        "id": "europe_summer_heatwave", "title": "Western Europe Heat Dome & River Cooling Risk",
        "title_pt": "Domo de Calor — Europa Ocidental", "region": "EUR",
        "hazard": "heatwave", "severity": 71, "lat": 47.5, "lon": 4.0, "weather_city_id": "PAR",
        "coords": [[43.0, -2.0], [43.0, 12.0], [51.0, 12.0], [51.0, -2.0]],
        "impact_summary": "Elevated river temperatures force French nuclear output curtailments and spike peak power prices.",
        "impact_summary_pt": "Rios aquecidos reduzem geração nuclear francesa e elevam preços de energia de pico.",
        "affected_sectors": ["Utilities", "Energy", "Industrials"],
        "affected_tickers": ["TTF=F", "ASML"],
    },
    {
        "id": "northern_sea_route_arctic", "title": "Arctic / Northern Sea Route Ice & Permafrost Thaw",
        "title_pt": "Ártico — Degelo da Rota do Norte e Permafrost", "region": "EUR",
        "hazard": "arctic", "severity": 65, "lat": 71.5, "lon": 72.0, "weather_city_id": "LON",
        "coords": [[66.0, 35.0], [66.0, 130.0], [76.5, 130.0], [76.5, 35.0]],
        "impact_summary": "Lengthening summer ice-free window reshapes Eurasia LNG transit while permafrost thaw threatens pipelines.",
        "impact_summary_pt": "Janela sem gelo amplia trânsito ártico de GNL enquanto degelo do permafrost ameaça dutos.",
        "affected_sectors": ["Energy", "Shipping", "Pipelines"],
        "affected_tickers": ["TTF=F", "BZ=F"],
    },
]


# ------------------------------------------------------------------ Layer 6: Geopolitical Hotspots (12)

GEOPOLITICS: list[dict] = [
    {
        "id": "geo_red_sea", "title": "Red Sea & Bab el-Mandeb Maritime Security",
        "title_pt": "Segurança Marítima — Mar Vermelho e Bab el-Mandeb", "region": "MEA",
        "country": "Yemen / Red Sea", "iso2": "YE", "lat": 14.0, "lon": 42.5, "radius_km": 650,
        "severity": 92, "tone": -4.6, "volume_idx": 2.4, "category": "maritime",
        "summary": "Commercial vessel rerouting around Cape of Good Hope extends Asia-Europe voyages by 10-14 days.",
        "summary_pt": "Desvio de navios pelo Cabo da Boa Esperança estende viagens Ásia-Europa em 10 a 14 dias.",
        "affected_tickers": ["BZ=F", "AMKBY", "ZIM", "TTF=F"],
        "affected_commodities": ["Containers", "Crude Oil", "LNG"],
    },
    {
        "id": "geo_taiwan_strait", "title": "Taiwan Strait Tech & Foundry Chokepoint",
        "title_pt": "Estreito de Taiwan — Risco Semicondutores", "region": "APAC",
        "country": "Taiwan", "iso2": "TW", "lat": 24.2, "lon": 120.4, "radius_km": 480,
        "severity": 89, "tone": -3.8, "volume_idx": 2.1, "category": "tech_export",
        "summary": "Over 90% of sub-5nm logic manufacturing concentrated in Taiwan; elevated strategic risk premium.",
        "summary_pt": "Mais de 90% da fabricação lógica sub-5nm concentrada em Taiwan; elevado prêmio de risco estratégico.",
        "affected_tickers": ["TSM", "NVDA", "AAPL", "ASML"],
        "affected_commodities": ["Semiconductors", "Containers"],
    },
    {
        "id": "geo_black_sea", "title": "Eastern Europe & Black Sea Energy-Grain Corridor",
        "title_pt": "Leste Europeu e Mar Negro — Energia e Grãos", "region": "EUR",
        "country": "Ukraine / Black Sea", "iso2": "UA", "lat": 46.8, "lon": 32.5, "radius_km": 750,
        "severity": 90, "tone": -4.9, "volume_idx": 2.6, "category": "conflict",
        "summary": "Ongoing conflict reshaping European piped gas routes, Black Sea grain exports, and diesel flows.",
        "summary_pt": "Conflito contínuo redesenhando rotas de gás europeu, exportações de grãos e derivados.",
        "affected_tickers": ["TTF=F", "ZW=F", "BZ=F"],
        "affected_commodities": ["Natural Gas", "Wheat", "Crude Oil"],
    },
    {
        "id": "geo_hormuz", "title": "Strait of Hormuz & Persian Gulf Escalation Risk",
        "title_pt": "Estreito de Ormuz — Risco de Oferta de Petróleo", "region": "MEA",
        "country": "Iran / Oman", "iso2": "IR", "lat": 26.6, "lon": 56.1, "radius_km": 520,
        "severity": 87, "tone": -4.1, "volume_idx": 2.2, "category": "energy",
        "summary": "Any disruption threatens ~21 Mb/d of crude and 20% of global LNG supply with limited pipeline bypass.",
        "summary_pt": "Qualquer interrupção ameaça ~21 Mb/d de petróleo e 20% do GNL global com desvio limitado por dutos.",
        "affected_tickers": ["BZ=F", "CL=F", "XOM", "SHEL", "2222.SR"],
        "affected_commodities": ["Crude Oil", "LNG"],
    },
    {
        "id": "geo_south_china_sea", "title": "South China Sea Freedom-of-Navigation Flashpoint",
        "title_pt": "Mar do Sul da China — Rotas Comerciais", "region": "APAC",
        "country": "South China Sea", "iso2": "PH", "lat": 12.5, "lon": 114.5, "radius_km": 850,
        "severity": 78, "tone": -2.9, "volume_idx": 1.6, "category": "maritime",
        "summary": "Roughly one-third of global maritime trade transits disputed shoals and energy basins.",
        "summary_pt": "Cerca de um terço do comércio marítimo global cruza áreas disputadas e bacias energéticas.",
        "affected_tickers": ["BHP", "VALE3", "TSM", "BZ=F"],
        "affected_commodities": ["Containers", "Iron Ore", "LNG"],
    },
    {
        "id": "geo_chip_controls", "title": "US-China Semiconductor & Lithography Export Controls",
        "title_pt": "Controles de Exportação EUA-China (Semicondutores)", "region": "NAM",
        "country": "United States / Netherlands", "iso2": "US", "lat": 38.9, "lon": -77.0, "radius_km": 500,
        "severity": 80, "tone": -2.5, "volume_idx": 1.9, "category": "tech_export",
        "summary": "Tightening AI accelerator and EUV/DUV tool restrictions driving supply-chain bifurcation.",
        "summary_pt": "Restrições a aceleradores de IA e litografia EUV/DUV aceleram bifurcação das cadeias globais.",
        "affected_tickers": ["NVDA", "ASML", "INTC", "TSM"],
        "affected_commodities": ["Semiconductors"],
    },
    {
        "id": "geo_eu_cbam", "title": "EU CBAM & Energy Independence Transition",
        "title_pt": "CBAM Europeu e Transição Energética", "region": "EUR",
        "country": "European Union", "iso2": "BE", "lat": 50.85, "lon": 4.35, "radius_km": 600,
        "severity": 64, "tone": -1.1, "volume_idx": 1.2, "category": "trade_policy",
        "summary": "Carbon border adjustments and LNG build-out reprice imported steel, aluminum, and fertilizers.",
        "summary_pt": "Tarifas de carbono na fronteira e expansão de GNL reprecificam aço, alumínio e fertilizantes.",
        "affected_tickers": ["VALE3", "GGBR4", "LNG", "TTF=F"],
        "affected_commodities": ["Natural Gas", "Steel", "Aluminum"],
    },
    {
        "id": "geo_lithium_triangle", "title": "Andean Lithium & Copper Resource Nationalism",
        "title_pt": "Triângulo do Lítio e Cobre — Política Mineral", "region": "LATAM",
        "country": "Chile / Argentina / Bolivia", "iso2": "CL", "lat": -23.5, "lon": -68.0, "radius_km": 650,
        "severity": 67, "tone": -1.4, "volume_idx": 1.1, "category": "trade_policy",
        "summary": "Royalty frameworks, state-led lithium partnerships, and water permitting govern battery-metal capex.",
        "summary_pt": "Royalties, parcerias estatais de lítio e licenças hídricas moldam o capex de metais críticos.",
        "affected_tickers": ["BHP", "FCX", "TSLA", "1211.HK"],
        "affected_commodities": ["Copper", "Lithium"],
    },
    {
        "id": "geo_nearshoring_usmx", "title": "US-Mexico Trade, Tariffs & Nearshoring Corridor",
        "title_pt": "Corredor EUA-México — Tarifas e Nearshoring", "region": "NAM",
        "country": "Mexico / United States", "iso2": "MX", "lat": 25.7, "lon": -100.3, "radius_km": 600,
        "severity": 71, "tone": -1.8, "volume_idx": 1.5, "category": "trade_policy",
        "summary": "USMCA review and tariff policy shifts directly affect auto, EV, and cross-border electronics supply.",
        "summary_pt": "Revisão do USMCA e mudanças tarifárias impactam diretamente cadeias automotivas e eletrônicas.",
        "affected_tickers": ["TSLA", "TM", "AAPL", "KMI"],
        "affected_commodities": ["Automotive", "Natural Gas"],
    },
    {
        "id": "geo_drc_minerals", "title": "Central Africa Critical Minerals Corridor (DRC)",
        "title_pt": "Corredor de Minerais Críticos — África Central", "region": "AFR",
        "country": "DR Congo", "iso2": "CD", "lat": -10.5, "lon": 26.0, "radius_km": 600,
        "severity": 79, "tone": -3.1, "volume_idx": 1.0, "category": "conflict",
        "summary": "Supplies >70% of global cobalt and fast-growing copper volumes; logistics dependent on Lobito/Durban.",
        "summary_pt": "Fornece >70% do cobalto global e cobre em expansão; logística dependente de Lobito e Durban.",
        "affected_tickers": ["GLEN.L", "TSLA", "1211.HK"],
        "affected_commodities": ["Cobalt", "Copper"],
    },
    {
        "id": "geo_panama_corridor", "title": "Panama Canal Governance & Transit Allocation",
        "title_pt": "Canal do Panamá — Governança e Alocação de Trânsito", "region": "LATAM",
        "country": "Panama", "iso2": "PA", "lat": 9.1, "lon": -79.7, "radius_km": 350,
        "severity": 69, "tone": -1.6, "volume_idx": 1.3, "category": "maritime",
        "summary": "Slot auctions and port-concession geopolitics affect East Coast US and Asian trade costs.",
        "summary_pt": "Leilões de slots e geopolítica portuária influenciam fretes entre EUA e Ásia.",
        "affected_tickers": ["LNG", "AMZN", "ZS=F"],
        "affected_commodities": ["LNG", "Containers", "Soybeans & Grains"],
    },
    {
        "id": "geo_arctic_corridor", "title": "Arctic Energy Sanctions & Icebreaker Shipping",
        "title_pt": "Ártico — Sanções Energéticas e Navegação Polar", "region": "EUR",
        "country": "Arctic / Norway / Russia", "iso2": "NO", "lat": 70.0, "lon": 42.0, "radius_km": 850,
        "severity": 72, "tone": -2.2, "volume_idx": 0.9, "category": "sanctions",
        "summary": "Sanctions on Arctic LNG projects and subsea cable surveillance heighten Northern European security.",
        "summary_pt": "Sanções a projetos de GNL ártico e vigilância de cabos submarinos elevam atenção no Norte Europeu.",
        "affected_tickers": ["TTF=F", "SHEL", "BZ=F"],
        "affected_commodities": ["LNG", "Crude Oil"],
    },
]


# ------------------------------------------------------------------ Regions & Catalog

REGIONS: list[dict] = [
    {"id": "GLOBAL", "pt": "Global", "en": "Global", "bbox": [-58.0, -170.0, 74.0, 175.0], "center": [20.0, 10.0], "zoom": 2},
    {"id": "EUR", "pt": "Europa", "en": "Europe", "bbox": [34.0, -12.0, 66.0, 42.0], "center": [50.0, 12.0], "zoom": 4},
    {"id": "NAM", "pt": "América do Norte", "en": "North America", "bbox": [18.0, -130.0, 60.0, -60.0], "center": [39.0, -96.0], "zoom": 4},
    {"id": "LATAM", "pt": "América Latina", "en": "Latin America", "bbox": [-56.0, -85.0, 16.0, -32.0], "center": [-18.0, -58.0], "zoom": 4},
    {"id": "MEA", "pt": "Oriente Médio & Norte da África", "en": "Middle East & North Africa", "bbox": [10.0, -10.0, 42.0, 65.0], "center": [26.0, 42.0], "zoom": 4},
    {"id": "APAC", "pt": "Ásia-Pacífico", "en": "Asia-Pacific", "bbox": [-40.0, 68.0, 52.0, 155.0], "center": [20.0, 114.0], "zoom": 4},
]

_LAYER_META = {
    "pipelines": {
        "id": "pipelines", "pt": "Gasodutos & Oleodutos", "en": "Natural Gas & Oil Pipelines",
        "kind": "polyline", "default_on": True, "count": len(PIPELINES),
        "source": "ENTSOG / EIA / Curated Global Infrastructure",
        "legend": [
            {"key": "36_plus", "pt": "Diâmetro >= 36\" (Troncal)", "en": "Diameter >= 36\" (Trunkline)", "color_token": "pipe_36_plus"},
            {"key": "24_to_36", "pt": "Diâmetro 24\" a 36\"", "en": "Diameter 24\" to 36\"", "color_token": "pipe_24_to_36"},
            {"key": "under_24", "pt": "Diâmetro < 24\"", "en": "Diameter < 24\"", "color_token": "pipe_under_24"},
            {"key": "planned", "pt": "Planejado / Em Construção", "en": "Planned / Under Construction", "color_token": "pipe_planned", "dash": "6,4"},
            {"key": "not_operational", "pt": "Inoperante / Suspenso", "en": "Not Operational / Suspended", "color_token": "pipe_inactive", "dash": "2,4"},
        ],
    },
    "trade_flows": {
        "id": "trade_flows", "pt": "Rotas Marítimas de Commodities", "en": "Maritime Commodity Trade Flows",
        "kind": "polyline", "default_on": True, "count": len(TRADE_FLOWS),
        "source": "UN Comtrade / IMF PortWatch / Curated Maritime Lanes",
        "legend": [
            {"key": "Crude Oil", "pt": "Petróleo Bruto", "en": "Crude Oil", "color_token": "flow_crude"},
            {"key": "LNG", "pt": "GNL", "en": "LNG", "color_token": "flow_lng"},
            {"key": "Iron Ore", "pt": "Minério de Ferro", "en": "Iron Ore", "color_token": "flow_iron"},
            {"key": "Soybeans & Grains", "pt": "Soja & Grãos", "en": "Soybeans & Grains", "color_token": "flow_grains"},
            {"key": "Copper", "pt": "Cobre", "en": "Copper", "color_token": "flow_copper"},
            {"key": "Semiconductors", "pt": "Semicondutores & Contêineres", "en": "Semiconductors & Containers", "color_token": "flow_tech"},
        ],
    },
    "chokepoints": {
        "id": "chokepoints", "pt": "Estreitos & Canais Estratégicos", "en": "Strategic Maritime Chokepoints",
        "kind": "point", "default_on": True, "count": len(CHOKEPOINTS),
        "source": "IMF PortWatch / EIA",
        "legend": [
            {"key": "critical", "pt": "Risco Crítico", "en": "Critical Risk", "color_token": "risk_critical", "shape": "diamond"},
            {"key": "high", "pt": "Risco Alto", "en": "High Risk", "color_token": "risk_high", "shape": "diamond"},
            {"key": "elevated", "pt": "Risco Elevado", "en": "Elevated Risk", "color_token": "risk_elevated", "shape": "diamond"},
            {"key": "moderate", "pt": "Risco Moderado", "en": "Moderate Risk", "color_token": "risk_moderate", "shape": "diamond"},
        ],
    },
    "facilities": {
        "id": "facilities", "pt": "Fábricas, Refinarias, Minas & Portos", "en": "Global Facilities & Corporate Assets",
        "kind": "point", "default_on": True, "count": len(FACILITIES),
        "source": "SEC / CVM / Corporate Disclosures (curated)",
        "legend": [
            {"key": "fab", "pt": "Fábrica de Semicondutores", "en": "Semiconductor Fab", "color_token": "fac_fab", "shape": "square"},
            {"key": "gigafactory", "pt": "Gigafábrica EV", "en": "EV Gigafactory", "color_token": "fac_ev", "shape": "square"},
            {"key": "refinery", "pt": "Refinaria / Offshore", "en": "Refinery / Offshore", "color_token": "fac_refinery", "shape": "triangle"},
            {"key": "lng_terminal", "pt": "Terminal de GNL", "en": "LNG Terminal", "color_token": "fac_lng", "shape": "triangle"},
            {"key": "mine", "pt": "Mineração", "en": "Mining Complex", "color_token": "fac_mine", "shape": "hexagon"},
            {"key": "port", "pt": "Megaporto", "en": "Mega-Port", "color_token": "fac_port", "shape": "circle"},
            {"key": "hq", "pt": "Sede / Hub Corporativo", "en": "Corporate HQ / Hub", "color_token": "fac_hq", "shape": "star"},
        ],
    },
    "climate_risk": {
        "id": "climate_risk", "pt": "Risco Climático Físico", "en": "Physical Climate Hazard Zones",
        "kind": "polygon", "default_on": False, "count": len(CLIMATE_RISK),
        "source": "Open-Meteo / Curated Climate Risk Atlas",
        "legend": [
            {"key": "cyclone", "pt": "Ciclone / Furacão / Tufão", "en": "Cyclone / Hurricane / Typhoon", "color_token": "haz_cyclone"},
            {"key": "wildfire", "pt": "Incêndio Florestal", "en": "Wildfire", "color_token": "haz_wildfire"},
            {"key": "drought", "pt": "Seca / Estresse Hídrico", "en": "Drought / Water Stress", "color_token": "haz_drought"},
            {"key": "flood", "pt": "Enchente / Ressaca", "en": "Flood / Storm Surge", "color_token": "haz_flood"},
            {"key": "heatwave", "pt": "Onda de Calor", "en": "Heatwave", "color_token": "haz_heatwave"},
            {"key": "arctic", "pt": "Degelo Ártico / Permafrost", "en": "Arctic / Permafrost", "color_token": "haz_arctic"},
        ],
    },
    "geopolitics": {
        "id": "geopolitics", "pt": "Geopolítica & Cadeias Globais", "en": "Geopolitical & Supply-Chain Hotspots",
        "kind": "circle", "default_on": False, "count": len(GEOPOLITICS),
        "source": "GDELT DOC 2.0 / Curated Risk Monitor",
        "legend": [
            {"key": "conflict", "pt": "Conflito", "en": "Conflict", "color_token": "geo_conflict"},
            {"key": "maritime", "pt": "Segurança Marítima", "en": "Maritime Security", "color_token": "geo_maritime"},
            {"key": "tech_export", "pt": "Controles Tecnológicos", "en": "Tech Export Controls", "color_token": "geo_tech"},
            {"key": "energy", "pt": "Risco Energético", "en": "Energy Flashpoint", "color_token": "geo_energy"},
            {"key": "trade_policy", "pt": "Tarifas & Comércio", "en": "Trade & Tariffs", "color_token": "geo_trade"},
            {"key": "sanctions", "pt": "Sanções", "en": "Sanctions", "color_token": "geo_sanctions"},
        ],
    },
    "live_vessels": {
        "id": "live_vessels", "pt": "Navios AIS ao Vivo", "en": "Live AIS Vessels",
        "kind": "point", "default_on": False, "count": 0,
        "source": "AISStream (vessels.py)",
        "legend": [
            {"key": "tanker", "pt": "Petroleiro / Gaseiro", "en": "Tanker / LNG Carrier", "color_token": "ais_tanker", "shape": "triangle"},
            {"key": "cargo", "pt": "Cargueiro / Graneleiro", "en": "Cargo / Bulk Carrier", "color_token": "ais_cargo", "shape": "triangle"},
            {"key": "other", "pt": "Outros Navios", "en": "Other Vessels", "color_token": "ais_other", "shape": "circle"},
        ],
    },
    "live_aircraft": {
        "id": "live_aircraft", "pt": "Aeronaves ADS-B ao Vivo", "en": "Live ADS-B Aircraft",
        "kind": "point", "default_on": False, "count": 0,
        "source": "adsb.lol / OpenSky (aircraft.py)",
        "legend": [
            {"key": "airborne", "pt": "Em Voo", "en": "Airborne", "color_token": "adsb_air", "shape": "plane"},
            {"key": "ground", "pt": "Em Solo", "en": "On Ground", "color_token": "adsb_ground", "shape": "circle"},
        ],
    },
}

CATEGORIES: list[dict] = [
    {"id": "energy_infra", "pt": "Infraestrutura de Energia", "en": "Energy Infrastructure",
     "layers": [_LAYER_META["pipelines"]]},
    {"id": "maritime_trade", "pt": "Comércio Marítimo & Estreitos", "en": "Maritime Trade & Chokepoints",
     "layers": [_LAYER_META["trade_flows"], _LAYER_META["chokepoints"]]},
    {"id": "corporate_assets", "pt": "Ativos Corporativos & Indústria", "en": "Corporate Facilities & Supply Chain",
     "layers": [_LAYER_META["facilities"]]},
    {"id": "risk_climate", "pt": "Clima & Risco Geopolítico", "en": "Climate & Geopolitical Risk",
     "layers": [_LAYER_META["climate_risk"], _LAYER_META["geopolitics"]]},
    {"id": "live_telemetry", "pt": "Telemetria ao Vivo (AIS / ADS-B)", "en": "Live Telemetry (AIS / ADS-B)",
     "layers": [_LAYER_META["live_vessels"], _LAYER_META["live_aircraft"]]},
]


# ------------------------------------------------------------------ graceful internal data bridges

def _cached_portwatch_chokepoints() -> list[dict]:
    """Read cached IMF PortWatch chokepoint rows from kv without triggering blocking network calls."""
    if config.MODE == "fixtures":
        return []
    try:
        raw = store.kv_get("krns:choke:v1")
        if not raw:
            return []
        rec = json.loads(raw)
        data = rec.get("data") if isinstance(rec, dict) else None
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _enrich_chokepoints(items: list[dict], notes: list[str]) -> list[dict]:
    pw_rows = _cached_portwatch_chokepoints()
    out = []
    matched = 0
    for c in items:
        row = {k: v for k, v in c.items() if k != "portwatch_match"}
        live_t = None
        needle = c.get("portwatch_match", "")
        if pw_rows and needle:
            hit = next((r for r in pw_rows if needle in _norm_text(r.get("name"))), None)
            if hit:
                tot = (hit.get("summary") or {}).get("total") or {}
                live_t = {
                    "last7": tot.get("last7"), "chg_pct": tot.get("chg_pct"),
                    "trend": tot.get("trend"), "latest": hit.get("latest"),
                    "source": "IMF PortWatch",
                }
                matched += 1
        row["live_transits"] = live_t
        out.append(row)
    if matched:
        notes.append(f"PortWatch cached transits linked for {matched} chokepoint(s).")
    return out


def _enrich_climate(items: list[dict], include_live: bool, notes: list[str]) -> list[dict]:
    """Attach Open-Meteo temperatures from weather.py cache (or live when include_live=1)."""
    weather_map: dict[str, dict] = {}
    if config.MODE != "fixtures":
        cids = sorted({c["weather_city_id"] for c in items if c.get("weather_city_id")})
        try:
            from . import weather
            if include_live:
                got, err = weather.current(cids[: weather.MAX_CITIES])
                weather_map.update(got)
                if err:
                    notes.append(f"Open-Meteo partial: {err}")
            else:
                for cid in cids:
                    raw = store.kv_get(f"weather:v1:{cid}")
                    if raw:
                        rec = json.loads(raw)
                        if isinstance(rec, dict) and isinstance(rec.get("data"), dict):
                            weather_map[cid] = rec["data"]
        except Exception:
            pass
    out = []
    for z in items:
        row = {k: v for k, v in z.items() if k != "weather_city_id"}
        row["polygon"] = z["coords"]
        w = weather_map.get(z.get("weather_city_id") or "")
        if w and w.get("temp") is not None:
            row["current_temp_c"] = w["temp"]
            row["weather_desc"] = w.get("desc_en")
            row["weather_desc_pt"] = w.get("desc_pt")
        out.append(row)
    return out


def _live_vessels_layer(bbox: tuple[float, float, float, float] | None, notes: list[str]) -> list[dict]:
    if config.MODE == "fixtures":
        notes.append("Live AIS vessels disabled in fixtures mode.")
        return []
    try:
        from . import vessels
        q = {"bbox": f"{bbox[0]},{bbox[1]},{bbox[2]},{bbox[3]}"} if bbox else {}
        res = vessels.vessels(q)
        if res.get("key_required"):
            notes.append("AISSTREAM_API_KEY not configured: live vessels unavailable.")
            return []
        if res.get("offline"):
            notes.append("Live AIS vessels offline.")
            return []
        out = []
        for v in (res.get("vessels") or [])[:500]:
            if v.get("lat") is None or v.get("lon") is None:
                continue
            out.append({
                "id": str(v.get("mmsi")), "mmsi": v.get("mmsi"),
                "name": v.get("name") or f"MMSI {v.get('mmsi')}",
                "lat": v["lat"], "lon": v["lon"],
                "speed_kn": v.get("sog_kn"), "heading": v.get("heading") or v.get("cog"),
                "category": v.get("type_group") or "other", "flag": v.get("flag"),
                "destination": v.get("destination"), "observed_at": v.get("observed_at"),
                "source": res.get("source") or "AISStream",
            })
        return out
    except Exception as e:
        notes.append(f"Live AIS vessels unavailable: {e}")
        return []


def _live_aircraft_layer(bbox: tuple[float, float, float, float] | None, notes: list[str]) -> list[dict]:
    if config.MODE == "fixtures":
        notes.append("Live ADS-B aircraft disabled in fixtures mode.")
        return []
    try:
        from . import aircraft
        use_bbox = bbox
        if use_bbox is not None:
            s, w, n, e = use_bbox
            if (n - s) > aircraft.MAX_SPAN or (e - w) > aircraft.MAX_SPAN:
                # Too wide for a single ADS-B query: use default region or inform user
                notes.append(f"Zoom in (<= {int(aircraft.MAX_SPAN)} deg span) for regional live ADS-B; using default hub.")
                use_bbox = aircraft.DEFAULT_BBOX
        q = {"bbox": f"{use_bbox[0]},{use_bbox[1]},{use_bbox[2]},{use_bbox[3]}"} if use_bbox else {}
        res = aircraft.region(q)
        if res.get("offline") or res.get("permission_required"):
            notes.append("Live ADS-B aircraft unavailable or offline.")
            return []
        out = []
        for a in (res.get("aircraft") or [])[:500]:
            if a.get("lat") is None or a.get("lon") is None:
                continue
            out.append({
                "id": str(a.get("icao24") or a.get("callsign") or ""),
                "icao24": a.get("icao24"),
                "name": a.get("callsign") or a.get("icao24") or "Aircraft",
                "lat": a["lat"], "lon": a["lon"],
                "alt_m": a.get("alt_baro_m") if a.get("alt_baro_m") is not None else a.get("alt_geom_m"),
                "speed_ms": a.get("gs_ms"), "heading": a.get("track"),
                "on_ground": bool(a.get("on_ground")),
                "country": a.get("origin_country"),
                "source": res.get("source") or "adsb.lol",
            })
        return out
    except Exception as e:
        notes.append(f"Live ADS-B aircraft unavailable: {e}")
        return []


# ------------------------------------------------------------------ Filtering helpers

def _parse_bbox_param(raw: str | None) -> tuple[float, float, float, float] | None:
    if not raw or not raw.strip():
        return None
    parts = [x.strip() for x in raw.split(",")]
    if len(parts) != 4:
        raise ValueError("bbox must be south,west,north,east")
    try:
        s, w, n, e = (float(x) for x in parts)
    except ValueError:
        raise ValueError("bbox coordinates must be numeric") from None
    if not (-90.0 <= s < n <= 90.0 and -180.0 <= w < e <= 180.0):
        raise ValueError("bbox invalid: require -90 <= south < north <= 90 and -180 <= west < east <= 180")
    return s, w, n, e


def _matches_query(item: dict, needle: str) -> bool:
    if not needle:
        return True
    chunks: list[str] = []
    for k in ("id", "name", "title", "title_pt", "company", "ticker", "commodity", "origin", "destination",
              "country", "region", "sector", "operator", "kind", "hazard", "category", "diameter_class",
              "status", "description", "summary", "summary_pt", "impact_summary", "impact_summary_pt"):
        v = item.get(k)
        if v:
            chunks.append(str(v))
    for k in ("countries", "affected_commodities", "affected_sectors", "affected_tickers"):
        v = item.get(k)
        if isinstance(v, list):
            chunks.extend(str(x) for x in v)
    return needle in _norm_text(" ".join(chunks))


def _item_hits_geom(layer: str, item: dict, geom: dict) -> bool:
    if layer in ("pipelines", "trade_flows"):
        return segment_hits_geometry(item.get("coords") or [], geom)
    if layer == "climate_risk":
        c = (float(item["lat"]), float(item["lon"])) if item.get("lat") is not None else None
        return _polygon_hits_geometry(item.get("coords") or [], geom, center=c)
    if layer == "geopolitics":
        # Treat hotspot circle as overlapping geom if center is in geom OR distance to geom center <= radius
        lat, lon = float(item["lat"]), float(item["lon"])
        if _point_in_geom(lat, lon, geom):
            return True
        r_km = float(item.get("radius_km") or 200.0)
        if geom["type"] == "circle":
            return haversine_km(lat, lon, geom["center"][0], geom["center"][1]) <= (r_km + geom["radius_km"])
        # Approximate hotspot boundary as 8-point octagon for polygon/bbox overlap
        dlat = r_km / 111.0
        dlon = r_km / max(15.0, 111.0 * math.cos(math.radians(lat)))
        ring = [[lat + dlat * math.sin(a), lon + dlon * math.cos(a)] for a in (i * math.pi / 4.0 for i in range(8))]
        return _polygon_hits_geometry(ring, geom, center=(lat, lon))
    # Point layers: chokepoints, facilities, live_vessels, live_aircraft
    if item.get("lat") is None or item.get("lon") is None:
        return False
    return _point_in_geom(float(item["lat"]), float(item["lon"]), geom)


# ------------------------------------------------------------------ Spatial impact scorer

_CHOKE_RISK_WEIGHT = {"critical": 34.0, "high": 24.0, "elevated": 15.0, "moderate": 8.0}


def analyze_spatial(geometry: dict, layers: list[str] | None = None) -> dict:
    """Evaluate a polygon, circle, or bbox against geospatial layers and compute exposure & risk."""
    geom = _normalize_geometry(geometry)
    want = list(CORE_LAYERS) if layers is None else [x for x in layers if x in ALL_LAYERS]

    notes: list[str] = []
    datasets: dict[str, list[dict]] = {
        "pipelines": PIPELINES,
        "trade_flows": TRADE_FLOWS,
        "chokepoints": _enrich_chokepoints(CHOKEPOINTS, notes),
        "facilities": FACILITIES,
        "climate_risk": _enrich_climate(CLIMATE_RISK, include_live=False, notes=notes),
        "geopolitics": GEOPOLITICS,
        "live_vessels": [],
        "live_aircraft": [],
    }
    if "live_vessels" in want:
        datasets["live_vessels"] = _live_vessels_layer(_geometry_bbox(geom), notes)
    if "live_aircraft" in want:
        datasets["live_aircraft"] = _live_aircraft_layer(_geometry_bbox(geom), notes)

    by_layer: dict[str, list[dict]] = {}
    for lname in want:
        hits = [it for it in datasets.get(lname, []) if _item_hits_geom(lname, it, geom)]
        by_layer[lname] = hits

    total_hits = sum(len(v) for v in by_layer.values())
    area_km2 = _geometry_area_km2(geom)

    # Aggregate exposed tickers
    ticker_map: dict[str, dict] = {}

    def _add_tk(tk: str | None, company: str | None = None, hazard: str | None = None):
        if not tk:
            return
        sym = str(tk).strip().upper()
        if not sym:
            return
        rec = ticker_map.setdefault(sym, {"ticker": sym, "company": company or sym, "hits": 0, "hazards": []})
        rec["hits"] += 1
        if company and rec["company"] == sym:
            rec["company"] = company
        if hazard and hazard not in rec["hazards"]:
            rec["hazards"].append(hazard)

    for fac in by_layer.get("facilities", []):
        _add_tk(fac.get("ticker"), fac.get("company"), fac.get("climate_exposure"))
    for p in by_layer.get("pipelines", []):
        _add_tk(p.get("ticker"), p.get("operator"), f"pipeline:{p.get('commodity')}")
    for tf in by_layer.get("trade_flows", []):
        _add_tk(tf.get("ticker"), tf.get("name"), f"trade:{tf.get('commodity')}")
    for cz in by_layer.get("climate_risk", []):
        for tk in cz.get("affected_tickers") or []:
            _add_tk(tk, None, cz.get("hazard"))
    for gz in by_layer.get("geopolitics", []):
        for tk in gz.get("affected_tickers") or []:
            _add_tk(tk, None, f"geo:{gz.get('category')}")

    exposed_tickers = sorted(ticker_map.values(), key=lambda x: (-x["hits"], x["ticker"]))

    # Composite risk score 0..100
    score = 0.0
    climate_hits = by_layer.get("climate_risk", [])
    if climate_hits:
        sevs = [float(z.get("severity") or 0) for z in climate_hits]
        score += min(42.0, max(sevs) * 0.35 + (sum(sevs) / len(sevs)) * 0.12)
    choke_hits = by_layer.get("chokepoints", [])
    if choke_hits:
        c_pts = sum(_CHOKE_RISK_WEIGHT.get(c.get("risk_level", "moderate"), 8.0) for c in choke_hits)
        score += min(32.0, c_pts)
    geo_hits = by_layer.get("geopolitics", [])
    if geo_hits:
        g_max = max(float(g.get("severity") or 0) for g in geo_hits)
        score += min(26.0, g_max * 0.28)
    infra_cnt = len(by_layer.get("facilities", [])) + len(by_layer.get("pipelines", [])) + len(by_layer.get("trade_flows", []))
    if infra_cnt > 0:
        score += min(18.0, 4.0 + infra_cnt * 1.4)
    risk_score = int(round(max(0.0, min(100.0, score))))

    top_hazards = sorted({z["hazard"] for z in climate_hits})
    top_chokes = [c["name"] for c in choke_hits[:3]]
    area_str = f"{area_km2:,.0f} km²"
    if total_hits == 0:
        summary_en = f"Selected region ({area_str}) has no tracked assets, corridors, or active hazard zones."
        summary_pt = f"A área selecionada ({area_str}) não intercepta ativos, corredores ou zonas de risco monitoradas."
    else:
        parts_en = [f"Area {area_str}: {total_hits} geospatial hit(s) across {sum(1 for v in by_layer.values() if v)} layer(s)"]
        parts_pt = [f"Área de {area_str}: {total_hits} ocorrência(s) em {sum(1 for v in by_layer.values() if v)} camada(s)"]
        if exposed_tickers:
            tlist = ", ".join(t["ticker"] for t in exposed_tickers[:5])
            parts_en.append(f"{len(exposed_tickers)} exposed ticker(s) ({tlist})")
            parts_pt.append(f"{len(exposed_tickers)} ativo(s) exposto(s) ({tlist})")
        if top_chokes:
            parts_en.append(f"chokepoints: {', '.join(top_chokes)}")
            parts_pt.append(f"estreitos: {', '.join(top_chokes)}")
        if top_hazards:
            parts_en.append(f"climate hazards: {', '.join(top_hazards)}")
            parts_pt.append(f"riscos climáticos: {', '.join(top_hazards)}")
        parts_en.append(f"composite risk {risk_score}/100.")
        parts_pt.append(f"risco composto {risk_score}/100.")
        summary_en = "; ".join(parts_en)
        summary_pt = "; ".join(parts_pt)

    return {
        "area_km2": area_km2,
        "total_hits": total_hits,
        "by_layer": by_layer,
        "exposed_tickers": exposed_tickers,
        "risk_score": risk_score,
        "summary_pt": summary_pt,
        "summary_en": summary_en,
    }


# ------------------------------------------------------------------ Company footprint & supply chain

_TICKER_ALIASES: dict[str, str] = {
    "TSMC": "TSM", "2330": "TSM", "2330.TW": "TSM",
    "PETR3": "PETR4", "PBR": "PETR4", "PBR.A": "PETR4",
    "VALE": "VALE3",
    "BHP.AX": "BHP", "RIO.L": "RIO",
    "SHEL.L": "SHEL", "RDSA": "SHEL",
    "SAMSUNG": "005930.KS", "BYD": "1211.HK", "BYDDF": "1211.HK",
    "ARAMCO": "2222.SR",
}

_CURATED_SUPPLY_CHAIN: dict[str, list[dict]] = {
    "TSM": [
        {"name": "ASML Holding", "ticker": "ASML", "role": "supplier", "country": "Netherlands", "iso2": "NL", "lat": 51.41, "lon": 5.41, "value_usd": 9.8e9},
        {"name": "NVIDIA Corp", "ticker": "NVDA", "role": "customer", "country": "United States", "iso2": "US", "lat": 37.37, "lon": -121.96, "value_usd": 14.5e9},
        {"name": "Apple Inc", "ticker": "AAPL", "role": "customer", "country": "United States", "iso2": "US", "lat": 37.33, "lon": -122.01, "value_usd": 18.2e9},
        {"name": "Tokyo Electron", "ticker": "8035.T", "role": "supplier", "country": "Japan", "iso2": "JP", "lat": 35.67, "lon": 139.74, "value_usd": 3.4e9},
        {"name": "Shin-Etsu Chemical", "ticker": "4063.T", "role": "supplier", "country": "Japan", "iso2": "JP", "lat": 35.68, "lon": 139.77, "value_usd": 2.1e9},
    ],
    "NVDA": [
        {"name": "TSMC", "ticker": "TSM", "role": "supplier", "country": "Taiwan", "iso2": "TW", "lat": 24.77, "lon": 121.01, "value_usd": 14.5e9},
        {"name": "SK Hynix (HBM)", "ticker": "000660.KS", "role": "supplier", "country": "South Korea", "iso2": "KR", "lat": 37.25, "lon": 127.49, "value_usd": 8.2e9},
        {"name": "Microsoft Corp", "ticker": "MSFT", "role": "customer", "country": "United States", "iso2": "US", "lat": 47.64, "lon": -122.13, "value_usd": 16.0e9},
        {"name": "Amazon (AWS)", "ticker": "AMZN", "role": "customer", "country": "United States", "iso2": "US", "lat": 47.62, "lon": -122.34, "value_usd": 11.5e9},
        {"name": "Foxconn Industrial Internet", "ticker": "2317.TW", "role": "partner", "country": "Taiwan", "iso2": "TW", "lat": 24.97, "lon": 121.44, "value_usd": 6.4e9},
    ],
    "AAPL": [
        {"name": "TSMC", "ticker": "TSM", "role": "supplier", "country": "Taiwan", "iso2": "TW", "lat": 23.11, "lon": 120.28, "value_usd": 18.2e9},
        {"name": "Hon Hai / Foxconn (Zhengzhou)", "ticker": "2317.TW", "role": "supplier", "country": "China", "iso2": "CN", "lat": 34.53, "lon": 113.84, "value_usd": 42.0e9},
        {"name": "Samsung Display", "ticker": "005930.KS", "role": "supplier", "country": "South Korea", "iso2": "KR", "lat": 36.79, "lon": 127.06, "value_usd": 12.0e9},
        {"name": "Foxconn India (Chennai)", "ticker": "2317.TW", "role": "supplier", "country": "India", "iso2": "IN", "lat": 12.97, "lon": 79.95, "value_usd": 9.5e9},
    ],
    "TSLA": [
        {"name": "CATL Battery Supply", "ticker": "300750.SZ", "role": "supplier", "country": "China", "iso2": "CN", "lat": 26.67, "lon": 119.55, "value_usd": 5.8e9},
        {"name": "Panasonic Energy", "ticker": "6752.T", "role": "supplier", "country": "Japan", "iso2": "JP", "lat": 34.74, "lon": 135.58, "value_usd": 4.9e9},
        {"name": "SQM Lithium (Atacama)", "ticker": "SQM", "role": "supplier", "country": "Chile", "iso2": "CL", "lat": -23.50, "lon": -68.25, "value_usd": 1.2e9},
        {"name": "Glencore Cobalt", "ticker": "GLEN.L", "role": "supplier", "country": "DR Congo", "iso2": "CD", "lat": -10.72, "lon": 25.43, "value_usd": 0.9e9},
    ],
    "PETR4": [
        {"name": "Unipec / Sinopec", "ticker": "0386.HK", "role": "customer", "country": "China", "iso2": "CN", "lat": 39.92, "lon": 116.44, "value_usd": 9.2e9},
        {"name": "YPFB Bolivia (GASBOL)", "ticker": "GASBOL", "role": "supplier", "country": "Bolivia", "iso2": "BO", "lat": -17.78, "lon": -63.18, "value_usd": 1.8e9},
        {"name": "SBM Offshore (FPSOs)", "ticker": "SBMO.AS", "role": "supplier", "country": "Netherlands", "iso2": "NL", "lat": 52.37, "lon": 4.90, "value_usd": 3.1e9},
        {"name": "MODEC (FPSOs)", "ticker": "6269.T", "role": "supplier", "country": "Japan", "iso2": "JP", "lat": 35.68, "lon": 139.77, "value_usd": 2.4e9},
    ],
    "VALE3": [
        {"name": "China Baowu Steel", "ticker": "600019.SS", "role": "customer", "country": "China", "iso2": "CN", "lat": 31.40, "lon": 121.48, "value_usd": 8.5e9},
        {"name": "Nippon Steel", "ticker": "5401.T", "role": "customer", "country": "Japan", "iso2": "JP", "lat": 35.68, "lon": 139.76, "value_usd": 3.6e9},
        {"name": "ArcelorMittal Europe", "ticker": "MT", "role": "customer", "country": "Luxembourg", "iso2": "BE", "lat": 50.85, "lon": 4.35, "value_usd": 2.9e9},
        {"name": "POSCO Holdings", "ticker": "PKX", "role": "customer", "country": "South Korea", "iso2": "KR", "lat": 36.02, "lon": 129.37, "value_usd": 2.4e9},
    ],
    "ASML": [
        {"name": "Carl Zeiss SMT (Optics)", "ticker": "ZEISS", "role": "supplier", "country": "Germany", "iso2": "DE", "lat": 48.78, "lon": 10.10, "value_usd": 4.2e9},
        {"name": "TSMC", "ticker": "TSM", "role": "customer", "country": "Taiwan", "iso2": "TW", "lat": 24.77, "lon": 121.01, "value_usd": 9.8e9},
        {"name": "Intel Corp", "ticker": "INTC", "role": "customer", "country": "United States", "iso2": "US", "lat": 45.54, "lon": -122.92, "value_usd": 5.1e9},
        {"name": "Samsung Electronics", "ticker": "005930.KS", "role": "customer", "country": "South Korea", "iso2": "KR", "lat": 37.04, "lon": 127.06, "value_usd": 6.4e9},
    ],
    "INTC": [
        {"name": "ASML Holding", "ticker": "ASML", "role": "supplier", "country": "Netherlands", "iso2": "NL", "lat": 51.41, "lon": 5.41, "value_usd": 5.1e9},
        {"name": "TSMC", "ticker": "TSM", "role": "partner", "country": "Taiwan", "iso2": "TW", "lat": 24.77, "lon": 121.01, "value_usd": 4.0e9},
        {"name": "Dell Technologies", "ticker": "DELL", "role": "customer", "country": "United States", "iso2": "US", "lat": 30.48, "lon": -97.66, "value_usd": 7.5e9},
        {"name": "Lenovo Group", "ticker": "0992.HK", "role": "customer", "country": "China", "iso2": "CN", "lat": 39.90, "lon": 116.40, "value_usd": 6.2e9},
    ],
    "BHP": [
        {"name": "China Baowu Steel", "ticker": "600019.SS", "role": "customer", "country": "China", "iso2": "CN", "lat": 31.40, "lon": 121.48, "value_usd": 11.2e9},
        {"name": "Nippon Steel", "ticker": "5401.T", "role": "customer", "country": "Japan", "iso2": "JP", "lat": 35.68, "lon": 139.76, "value_usd": 4.8e9},
        {"name": "POSCO Holdings", "ticker": "PKX", "role": "customer", "country": "South Korea", "iso2": "KR", "lat": 36.02, "lon": 129.37, "value_usd": 3.5e9},
    ],
    "XOM": [
        {"name": "Saudi Aramco / Global Refiners", "ticker": "2222.SR", "role": "partner", "country": "Saudi Arabia", "iso2": "SA", "lat": 25.93, "lon": 49.68, "value_usd": None},
        {"name": "QatarEnergy (Golden Pass)", "ticker": "TTF=F", "role": "partner", "country": "Qatar", "iso2": "QA", "lat": 25.93, "lon": 51.54, "value_usd": 4.5e9},
        {"name": "SLB (Oilfield Services)", "ticker": "SLB", "role": "supplier", "country": "United States", "iso2": "US", "lat": 29.76, "lon": -95.37, "value_usd": 3.2e9},
    ],
    "SHEL": [
        {"name": "QatarEnergy", "ticker": "TTF=F", "role": "partner", "country": "Qatar", "iso2": "QA", "lat": 25.93, "lon": 51.54, "value_usd": 5.0e9},
        {"name": "Cheniere Energy (LNG Offtake)", "ticker": "LNG", "role": "supplier", "country": "United States", "iso2": "US", "lat": 29.74, "lon": -93.87, "value_usd": 3.8e9},
        {"name": "Petrobras (Pre-Salt JV)", "ticker": "PETR4", "role": "partner", "country": "Brazil", "iso2": "BR", "lat": -22.91, "lon": -43.18, "value_usd": 4.1e9},
    ],
}


def _facility_coord_for_ticker(ticker: str | None) -> tuple[float, float] | None:
    if not ticker:
        return None
    sym = _TICKER_ALIASES.get(_norm_ticker(ticker), _norm_ticker(ticker))
    hqs = [f for f in FACILITIES if _norm_ticker(f["ticker"]) == sym and f["kind"] == "hq"]
    if hqs:
        return float(hqs[0]["lat"]), float(hqs[0]["lon"])
    any_f = [f for f in FACILITIES if _norm_ticker(f["ticker"]) == sym]
    if any_f:
        return float(any_f[0]["lat"]), float(any_f[0]["lon"])
    return None


def _splc_cached_nodes(ticker: str) -> tuple[dict | None, list[dict]]:
    """Read cached SPLC graph (or fixture graph in fixtures mode) without triggering network builds."""
    try:
        from . import splc
        sec = splc.canonical(ticker)
        if config.MODE == "fixtures":
            g = splc.fixture_graph(sec)
        else:
            g = splc._load(sec)
        if not g:
            return None, []
        nodes = g.get("nodes") or {}
        links = g.get("links") or []
        out = []
        for ln in links:
            n = nodes.get(ln.get("node"))
            if not n:
                continue
            out.append({
                "name": n.get("name") or ln.get("node"),
                "ticker": n.get("ticker"),
                "role": ln.get("role") or "partner",
                "country": n.get("country") or "",
                "iso2": n.get("iso2"),
                "value_usd": ln.get("value_usd"),
            })
        return g.get("target"), out
    except Exception:
        return None, []


def h_company(q: dict, ticker: str) -> dict:
    """GET /api/maps/company/<ticker>: company HQ, physical facilities, and geo-mapped supply chain arcs."""
    raw = (ticker or "").strip().upper()
    if not raw:
        raise ValueError("ticker is required")
    norm = _norm_ticker(raw)
    canonical = _TICKER_ALIASES.get(norm, norm)
    facs = [f for f in FACILITIES if _norm_ticker(f["ticker"]) in (norm, canonical) or f["ticker"].upper() == raw]

    notes: list[str] = []
    splc_target, splc_items = _splc_cached_nodes(raw)

    # Determine HQ & company name
    hq_fac = next((f for f in facs if f["kind"] == "hq"), None) or (facs[0] if facs else None)
    if hq_fac:
        hq = {"name": hq_fac["name"], "country": hq_fac["country"], "lat": hq_fac["lat"], "lon": hq_fac["lon"]}
        comp_name = hq_fac["company"]
    elif splc_target:
        ll = _country_latlon(splc_target.get("country"), splc_target.get("iso2")) or (38.90, -77.04)
        hq = {"name": f"{splc_target.get('name') or raw} HQ", "country": splc_target.get("country") or "",
              "lat": ll[0], "lon": ll[1]}
        comp_name = splc_target.get("display") or splc_target.get("name") or raw
    else:
        hq = None
        comp_name = raw
        notes.append(f"No curated facility footprint or cached SPLC graph found for {raw}.")

    hq_pt = (float(hq["lat"]), float(hq["lon"])) if hq else None
    supply_chain: list[dict] = []
    seen: set[tuple[str, str]] = set()

    # Prefer curated geo-accurate supply chain first, then merge cached SPLC nodes
    for item in _CURATED_SUPPLY_CHAIN.get(canonical, []):
        key = (_norm_text(item["name"]), item["role"])
        if key in seen:
            continue
        seen.add(key)
        lat, lon = float(item["lat"]), float(item["lon"])
        coords = _arc_coords(hq_pt, (lat, lon)) if hq_pt else [[lat, lon]]
        supply_chain.append({
            "name": item["name"], "ticker": item.get("ticker"), "role": item["role"],
            "country": item["country"], "lat": lat, "lon": lon,
            "value_usd": item.get("value_usd"), "coords": coords,
        })

    for item in splc_items:
        key = (_norm_text(item["name"]), item["role"])
        if key in seen:
            continue
        ll = _facility_coord_for_ticker(item.get("ticker")) or _country_latlon(item.get("country"), item.get("iso2"))
        if not ll:
            continue
        seen.add(key)
        lat, lon = ll
        coords = _arc_coords(hq_pt, (lat, lon)) if hq_pt else [[lat, lon]]
        supply_chain.append({
            "name": item["name"], "ticker": item.get("ticker"), "role": item["role"],
            "country": item.get("country") or item.get("iso2") or "",
            "lat": lat, "lon": lon, "value_usd": item.get("value_usd"), "coords": coords,
        })
    if splc_items:
        notes.append(f"Merged {len(splc_items)} supply-chain relationship(s) from SPLC.")

    return {
        "ticker": raw,
        "name": comp_name,
        "hq": hq,
        "facilities": facs,
        "supply_chain": supply_chain,
        "notes": notes,
    }


# ------------------------------------------------------------------ Historical series for MAPS Chart tab

def _deterministic_series(seed_id: str, base: float, amp: float, days: int = 90) -> tuple[list[str], list[float]]:
    """Generate a reproducible seasonal + cyclical daily history without external calls."""
    digest = hashlib.sha256(seed_id.encode("utf-8")).digest()
    phase = (digest[0] / 255.0) * 2.0 * math.pi
    drift = ((digest[1] / 255.0) - 0.5) * 0.08 * base
    end = date(2026, 11, 30) if config.MODE == "fixtures" else date.today()
    dates, vals = [], []
    for i in range(days):
        d = end - timedelta(days=days - 1 - i)
        seasonal = amp * math.sin(2.0 * math.pi * i / 30.0 + phase)
        harmonic = (amp * 0.35) * math.cos(2.0 * math.pi * i / 7.0 + phase * 1.7)
        trend = drift * (i / max(1, days - 1))
        val = max(0.0, round(base + seasonal + harmonic + trend, 2))
        dates.append(d.isoformat())
        vals.append(val)
    return dates, vals


def h_series(q: dict) -> dict:
    """GET /api/maps/series?kind=...&id=...: historical series for the MAPS Chart tab (PortWatch, ENTSOG, or modelled seasonal)."""
    kind = (q.get("kind") or "").strip().lower()
    item_id = (q.get("id") or "").strip()
    if not item_id:
        raise ValueError("id is required")

    # 1. Chokepoint series (real PortWatch if live, else deterministic fallback)
    if kind in ("chokepoint", "chokepoints", ""):
        ch = next((c for c in CHOKEPOINTS if c["id"] == item_id), None)
        if ch:
            if config.MODE != "fixtures":
                try:
                    from . import krnsx
                    pw = krnsx.h_chokepoints({})
                    needle = ch.get("portwatch_match", "")
                    hit = next((r for r in (pw.get("chokepoints") or []) if needle in _norm_text(r.get("name"))), None)
                    if hit:
                        pts = [(d, v) for d, v in zip(hit.get("dates") or [], hit.get("total") or []) if v is not None]
                        if pts:
                            ds = [a for a, _ in pts]
                            vs = [round(float(b), 2) for _, b in pts]
                            return {
                                "id": ch["id"], "title": f"{ch['name']} — Daily Vessel Transits",
                                "unit": "vessels/day", "dates": ds, "values": vs,
                                "avg": round(sum(vs) / len(vs), 2),
                                "source": pw.get("source") or "IMF PortWatch",
                                "note": "Live IMF PortWatch daily AIS vessel transits.",
                            }
                except Exception:
                    pass
            ds, vs = _deterministic_series(f"choke:{ch['id']}", float(ch["daily_vessels"]), float(ch["daily_vessels"]) * 0.11)
            return {
                "id": ch["id"], "title": f"{ch['name']} — Daily Vessel Transits",
                "unit": "vessels/day", "dates": ds, "values": vs,
                "avg": round(sum(vs) / len(vs), 2),
                "source": "FIXTURE" if config.MODE == "fixtures" else "IMF PortWatch (seasonal baseline)",
                "note": "90-day transit profile anchored to benchmark daily vessel volume.",
            }
        if kind in ("chokepoint", "chokepoints"):
            raise LookupError(f"unknown chokepoint: {item_id}")

    # 2. Pipeline series (real ENTSOG via gasflows if live & linked, else seasonal capacity profile)
    if kind in ("pipeline", "pipelines", ""):
        pipe = next((p for p in PIPELINES if p["id"] == item_id), None)
        if pipe:
            edge_id = pipe.get("gasflow_edge_id")
            if config.MODE != "fixtures" and edge_id:
                try:
                    from . import gasflows
                    hist = gasflows.gas_history(edge_id, 1, budget=4.0)
                    pts = [(d, v) for d, v in zip(hist.get("dates") or [], hist.get("values") or []) if v is not None]
                    if pts:
                        pts = pts[-120:]
                        ds = [a for a, _ in pts]
                        vs = [round(float(b), 2) for _, b in pts]
                        return {
                            "id": pipe["id"], "title": f"{pipe['name']} — Physical Gas Flow ({edge_id})",
                            "unit": hist.get("unit") or pipe["unit"], "dates": ds, "values": vs,
                            "avg": round(sum(vs) / len(vs), 2),
                            "source": hist.get("source") or "ENTSOG Transparency Platform",
                            "note": "Daily physical gas flow via ENTSOG / gasflows.",
                        }
                except Exception:
                    pass
            base = 0.0 if pipe["diameter_class"] in ("not_operational", "planned") else float(pipe["capacity"]) * 0.72
            amp = 0.0 if base == 0.0 else base * 0.14
            ds, vs = _deterministic_series(f"pipe:{pipe['id']}", base, amp)
            return {
                "id": pipe["id"], "title": f"{pipe['name']} — Estimated Flow",
                "unit": pipe["unit"], "dates": ds, "values": vs,
                "avg": round(sum(vs) / len(vs), 2),
                "source": "FIXTURE" if config.MODE == "fixtures" else "Curated Capacity Baseline",
                "note": f"Status: {pipe['status']} (nameplate capacity {pipe['capacity']} {pipe['unit']}).",
            }
        if kind in ("pipeline", "pipelines"):
            raise LookupError(f"unknown pipeline: {item_id}")

    # 3. Trade flow series
    if kind in ("trade_flow", "trade_flows", ""):
        tf = next((t for t in TRADE_FLOWS if t["id"] == item_id), None)
        if tf:
            ds, vs = _deterministic_series(f"flow:{tf['id']}", 100.0, 12.0)
            return {
                "id": tf["id"], "title": f"{tf['name']} — Volume Index",
                "unit": "index (100=avg)", "dates": ds, "values": vs,
                "avg": round(sum(vs) / len(vs), 2),
                "source": "FIXTURE" if config.MODE == "fixtures" else "Maritime Corridor Index",
                "note": f"{tf['commodity']} corridor ({tf['volume_label']}, {tf['share_pct']}% global share).",
            }
        if kind in ("trade_flow", "trade_flows"):
            raise LookupError(f"unknown trade flow: {item_id}")

    # 4. Climate risk / geopolitics / facility
    if kind in ("climate_risk", "climate", ""):
        cz = next((z for z in CLIMATE_RISK if z["id"] == item_id), None)
        if cz:
            ds, vs = _deterministic_series(f"climate:{cz['id']}", float(cz["severity"]), 9.0)
            return {
                "id": cz["id"], "title": f"{cz['title']} — Hazard Severity Index",
                "unit": "severity (0-100)", "dates": ds, "values": vs,
                "avg": round(sum(vs) / len(vs), 2),
                "source": "FIXTURE" if config.MODE == "fixtures" else "Climate Risk Monitor",
                "note": cz["impact_summary"],
            }
        if kind in ("climate_risk", "climate"):
            raise LookupError(f"unknown climate zone: {item_id}")

    if kind in ("geopolitics", "geo", ""):
        gz = next((g for g in GEOPOLITICS if g["id"] == item_id), None)
        if gz:
            ds, vs = _deterministic_series(f"geo:{gz['id']}", float(gz["severity"]), 7.5)
            return {
                "id": gz["id"], "title": f"{gz['title']} — Risk Intensity",
                "unit": "index (0-100)", "dates": ds, "values": vs,
                "avg": round(sum(vs) / len(vs), 2),
                "source": "FIXTURE" if config.MODE == "fixtures" else "GDELT / Risk Monitor",
                "note": gz["summary"],
            }
        if kind in ("geopolitics", "geo"):
            raise LookupError(f"unknown geopolitical hotspot: {item_id}")

    if kind in ("facility", "facilities", ""):
        fac = next((f for f in FACILITIES if f["id"] == item_id), None)
        if fac:
            ds, vs = _deterministic_series(f"fac:{fac['id']}", 86.0, 6.5)
            return {
                "id": fac["id"], "title": f"{fac['name']} — Utilization Index",
                "unit": "% utilization", "dates": ds, "values": vs,
                "avg": round(sum(vs) / len(vs), 2),
                "source": "FIXTURE" if config.MODE == "fixtures" else "Asset Activity Baseline",
                "note": f"{fac['company']} ({fac['ticker']}) — {fac['capacity']}.",
            }
        if kind in ("facility", "facilities"):
            raise LookupError(f"unknown facility: {item_id}")

    raise LookupError(f"unknown series item: kind={kind!r} id={item_id!r}")


# ------------------------------------------------------------------ Geo-tagged News

_FIXTURE_NEWS: list[dict] = [
    {"title": "Red Sea tanker rerouting adds 12 days to Europe-bound diesel & LNG cargoes",
     "url": "https://example.com/maps-news/red-sea", "domain": "maritime-wire.example", "date": "2026-11-28",
     "country": "Yemen", "iso2": "YE", "region": "MEA", "ticker": "BZ=F", "tone": -4.2, "lat": 12.58, "lon": 43.33},
    {"title": "Norwegian pipeline exports via Europipe II and Langeled hit seasonal peak into NW Europe",
     "url": "https://example.com/maps-news/europipe", "domain": "energy-desk.example", "date": "2026-11-27",
     "country": "Norway", "iso2": "NO", "region": "EUR", "ticker": "TTF=F", "tone": 1.1, "lat": 59.28, "lon": 5.51},
    {"title": "TSMC ramps 2nm pilot production in Hsinchu while Phoenix Fab 21 expands wafer starts",
     "url": "https://example.com/maps-news/tsmc-2nm", "domain": "silicon-brief.example", "date": "2026-11-27",
     "country": "Taiwan", "iso2": "TW", "region": "APAC", "ticker": "TSM", "tone": 2.3, "lat": 24.77, "lon": 121.01},
    {"title": "Panama Canal authority keeps daily Neopanamax transits under watch ahead of dry season",
     "url": "https://example.com/maps-news/panama", "domain": "trade-log.example", "date": "2026-11-26",
     "country": "Panama", "iso2": "PA", "region": "LATAM", "ticker": "LNG", "tone": -1.9, "lat": 9.08, "lon": -79.68},
    {"title": "Brazil Santos and Ponta da Madeira terminals post record iron ore and soybean loadings to Asia",
     "url": "https://example.com/maps-news/brazil-ports", "domain": "latam-commodities.example", "date": "2026-11-26",
     "country": "Brazil", "iso2": "BR", "region": "LATAM", "ticker": "VALE3", "tone": 1.8, "lat": -23.96, "lon": -46.30},
    {"title": "Petrobras Rota 3 pre-salt gas corridor boosts domestic supply into Rio de Janeiro",
     "url": "https://example.com/maps-news/rota3", "domain": "energia-br.example", "date": "2026-11-25",
     "country": "Brazil", "iso2": "BR", "region": "LATAM", "ticker": "PETR4", "tone": 1.5, "lat": -22.74, "lon": -42.86},
    {"title": "US Gulf Coast LNG feedgas climbs near capacity at Sabine Pass and Corpus Christi",
     "url": "https://example.com/maps-news/us-lng", "domain": "gulf-energy.example", "date": "2026-11-25",
     "country": "United States", "iso2": "US", "region": "NAM", "ticker": "LNG", "tone": 1.4, "lat": 29.74, "lon": -93.87},
    {"title": "Pilbara cyclone watch prompts precautionary port scheduling at Port Hedland",
     "url": "https://example.com/maps-news/pilbara", "domain": "apac-mining.example", "date": "2026-11-24",
     "country": "Australia", "iso2": "AU", "region": "APAC", "ticker": "BHP", "tone": -2.4, "lat": -20.31, "lon": 118.57},
]

_REGION_QUERIES: dict[str, str] = {
    "EUR": "(Europe OR Germany OR Norway) (pipeline OR gas OR energy OR port)",
    "NAM": "(United States OR Canada OR Gulf Coast) (oil OR LNG OR refinery OR semiconductor)",
    "LATAM": "(Brazil OR Chile OR Panama) (mining OR port OR oil OR soybean OR canal)",
    "AMER": "(United States OR Canada OR Brazil OR Mexico OR Panama) (oil OR LNG OR mining OR port OR supply chain)",
    "BRAZIL": "(Brazil OR Petrobras OR Vale OR Santos) (oil OR iron ore OR port OR energy OR soybean)",
    "MEA": "(Hormuz OR Suez OR Red Sea OR Qatar OR Saudi) (oil OR LNG OR shipping)",
    "APAC": "(Taiwan OR China OR Singapore OR Pilbara) (semiconductor OR shipping OR iron ore OR LNG)",
    "GLOBAL": "(shipping OR pipeline OR LNG OR chokepoint OR supply chain)",
}
_REGION_ALIASES: dict[str, str] = {
    "EUROPE": "EUR",
    "AMERICAS": "AMER",
    "ASIA": "APAC",
    "MIDEAST": "MEA",
    "BRAZIL": "BRAZIL",
}


def h_news(q: dict) -> dict:
    """GET /api/maps/news?region=...&country=...&q=...&ticker=...: geo-tagged global supply-chain & energy headlines."""
    region_raw = (q.get("region") or "").strip().upper()
    region = _REGION_ALIASES.get(region_raw, region_raw)
    country = (q.get("country") or "").strip()
    query = (q.get("q") or "").strip()
    ticker = (q.get("ticker") or "").strip().upper()

    if config.MODE == "fixtures":
        items = list(_FIXTURE_NEWS)
        if region == "AMER":
            items = [x for x in items if x["region"] in ("NAM", "LATAM")]
        elif region == "BRAZIL":
            items = [x for x in items if x["iso2"] == "BR"]
        elif region and region != "GLOBAL":
            items = [x for x in items if x["region"] == region]
        if country:
            cn = _norm_text(country)
            items = [x for x in items if cn in _norm_text(x["country"]) or cn == _norm_text(x["iso2"])]
        if ticker:
            tk = _TICKER_ALIASES.get(_norm_ticker(ticker), _norm_ticker(ticker))
            items = [x for x in items if _norm_ticker(x["ticker"]) in (tk, _norm_ticker(ticker))]
        if query:
            qn = _norm_text(query)
            items = [x for x in items if qn in _norm_text(f"{x['title']} {x['country']} {x['ticker']}")]
        out = [{k: x.get(k) for k in ("title", "url", "domain", "date", "country", "tone", "lat", "lon")} for x in items]
        return {"items": out, "source": "FIXTURE"}

    # Live mode: delegate gracefully to inventoried gdelt_api
    try:
        from . import gdelt_api
        gq: dict[str, str] = {"limit": "25", "timespan": "2w"}
        if query:
            gq["q"] = query
        elif ticker:
            gq["ticker"] = ticker
        else:
            gq["q"] = _REGION_QUERIES.get(region, _REGION_QUERIES["GLOBAL"])
        if country:
            iso = dsetgeo.find(country) or country.upper()
            if len(iso) == 2:
                gq["country"] = iso
        elif region == "BRAZIL":
            gq["country"] = "BR"
        res = gdelt_api.h_articles(gq)
        out = []
        for a in (res.get("items") or []):
            ctry = a.get("country") or ""
            ll = _country_latlon(ctry) or _facility_coord_for_ticker(ticker)
            row = {
                "title": a.get("title") or "",
                "url": a.get("url") or "",
                "domain": a.get("domain") or "",
                "date": a.get("date") or "",
                "country": ctry,
                "tone": a.get("tone"),
            }
            if ll:
                row["lat"], row["lon"] = ll[0], ll[1]
            out.append(row)
        return {"items": out, "source": res.get("source") or "GDELT"}
    except Exception:
        # Clean non-blocking fallback if GDELT is rate-limited or offline
        out = [{k: x.get(k) for k in ("title", "url", "domain", "date", "country", "tone", "lat", "lon")} for x in _FIXTURE_NEWS[:4]]
        return {"items": out, "source": "fallback"}


# ------------------------------------------------------------------ Saved Custom Maps (kv store)

def _load_saved() -> list[dict]:
    raw = store.kv_get(SAVED_KV_KEY)
    if not raw:
        return []
    try:
        data = json.loads(raw)
        return data if isinstance(data, list) else []
    except ValueError:
        return []


def _save_list(items: list[dict]) -> None:
    store.kv_set(SAVED_KV_KEY, json.dumps(items[:MAX_SAVED_MAPS], ensure_ascii=False))


def h_saved(q: dict) -> dict:
    """GET /api/maps/saved: list saved custom map configurations from kv store."""
    return {"items": _load_saved()}


def h_saved_post(body: dict) -> dict:
    """POST /api/maps/saved: create, update, or delete a saved custom map view in kv store."""
    body = body or {}
    with _SAVED_LOCK:
        items = _load_saved()
        action = str(body.get("action") or "").strip().lower()
        if action == "delete" or body.get("delete") or body.get("remove"):
            target_id = str(body.get("id") or "").strip()
            if not target_id:
                raise ValueError("id is required to delete a saved map")
            items = [it for it in items if str(it.get("id")) != target_id]
            _save_list(items)
            return {"ok": True, "items": items}

        name = str(body.get("name") or body.get("title") or "").strip()[:120]
        if not name:
            raise ValueError("name is required")
        mid = str(body.get("id") or "").strip() or f"map_{uuid.uuid4().hex[:10]}"
        prev = next((it for it in items if str(it.get("id")) == mid), {})
        layers = [str(x) for x in (body.get("layers") or []) if str(x) in ALL_LAYERS]
        ts = now_iso()
        saved_at = str(body.get("saved_at") or ts)[:40]
        view_val = str(body.get("view") or prev.get("view") or "MAP").strip().upper()
        if view_val not in ("MAP", "TABLE", "CHART", "NEWS"):
            view_val = "MAP"
        op_raw = body.get("opacity") if isinstance(body.get("opacity"), dict) else prev.get("opacity")
        opacity = {
            k: max(0.0, min(1.0, float(v)))
            for k, v in (op_raw or {}).items()
            if k in ALL_LAYERS and isinstance(v, (int, float)) and not isinstance(v, bool)
        }
        flt_raw = body.get("filters") if isinstance(body.get("filters"), dict) else prev.get("filters")
        filters = {
            k: str(v)[:80]
            for k, v in (flt_raw or {}).items()
            if k in ("commodity", "hazard", "facility") and isinstance(v, str) and v
        }
        zone = body["zone"] if isinstance(body.get("zone"), dict) else (None if "zone" in body else prev.get("zone"))
        pins_src = body.get("pins") if isinstance(body.get("pins"), list) else prev.get("pins")
        pins = [
            {"lat": float(p["lat"]), "lon": float(p["lon"]), "text": str(p.get("text") or "")[:300]}
            for p in (pins_src or [])
            if isinstance(p, dict)
            and isinstance(p.get("lat"), (int, float)) and not isinstance(p.get("lat"), bool)
            and isinstance(p.get("lon"), (int, float)) and not isinstance(p.get("lon"), bool)
        ]
        tkr_val = body["ticker"] if "ticker" in body else prev.get("ticker")
        ticker = str(tkr_val).strip().upper()[:32] if isinstance(tkr_val, str) and tkr_val.strip() else None
        cmd = str(body.get("cmd") or prev.get("cmd") or f"MAPS SAVED:{mid}")[:80]
        entry = {
            "id": mid,
            "name": name,
            "region": str(body.get("region") or prev.get("region") or "GLOBAL").strip().upper(),
            "center": body["center"] if body.get("center") is not None else prev.get("center"),
            "zoom": body["zoom"] if body.get("zoom") is not None else prev.get("zoom"),
            "view": view_val,
            "layers": layers,
            "opacity": opacity,
            "filters": filters,
            "zone": zone,
            "pins": pins,
            "ticker": ticker,
            "cmd": cmd,
            "geometries": body.get("geometries") if isinstance(body.get("geometries"), list) else prev.get("geometries", []),
            "notes": str(body.get("notes") or "")[:500],
            "saved_at": saved_at,
            "updated_at": ts,
        }
        replaced = False
        for i, existing in enumerate(items):
            if str(existing.get("id")) == mid:
                items[i] = entry
                replaced = True
                break
        if not replaced:
            if len(items) >= MAX_SAVED_MAPS:
                raise ValueError(f"saved maps limit reached ({MAX_SAVED_MAPS})")
            items.insert(0, entry)
        _save_list(items)
        return {"ok": True, "item": entry, "items": items}


# ------------------------------------------------------------------ Main Catalog, Layers & Spatial Handlers

def h_catalog(q: dict) -> dict:
    """GET /api/maps/catalog: geospatial layer categories, legends, counts, and preset regions."""
    return {"categories": CATEGORIES, "regions": REGIONS}


def h_layers(q: dict) -> dict:
    """GET /api/maps/layers?layers=...&bbox=s,w,n,e&q=...&include_live=0|1: filtered multi-layer geospatial payload."""
    raw_layers = (q.get("layers") or "").strip()
    if raw_layers:
        requested = {x.strip() for x in raw_layers.split(",") if x.strip()}
        unknown = requested - set(ALL_LAYERS)
        if unknown:
            raise ValueError(f"unknown layer(s): {', '.join(sorted(unknown))}")
    else:
        requested = set(ALL_LAYERS)

    bbox = _parse_bbox_param(q.get("bbox"))
    bbox_geom = {"type": "bbox", "bbox": list(bbox)} if bbox else None
    live_bbox = _parse_bbox_param(q.get("live_bbox")) or bbox
    live_geom = {"type": "bbox", "bbox": list(live_bbox)} if live_bbox else None
    needle = _norm_text(q.get("q"))
    include_live = _flag(q.get("include_live"))

    notes: list[str] = []
    out_layers: dict[str, list[dict]] = {k: [] for k in ALL_LAYERS}

    def _filter_layer(lname: str, rows: list[dict], geom: dict | None = bbox_geom) -> list[dict]:
        res = rows
        if geom is not None:
            res = [r for r in res if _item_hits_geom(lname, r, geom)]
        if needle:
            res = [r for r in res if _matches_query(r, needle)]
        return res

    if "pipelines" in requested:
        out_layers["pipelines"] = _filter_layer("pipelines", PIPELINES)
    if "trade_flows" in requested:
        out_layers["trade_flows"] = _filter_layer("trade_flows", TRADE_FLOWS)
    if "chokepoints" in requested:
        out_layers["chokepoints"] = _filter_layer("chokepoints", _enrich_chokepoints(CHOKEPOINTS, notes))
    if "facilities" in requested:
        out_layers["facilities"] = _filter_layer("facilities", FACILITIES)
    if "climate_risk" in requested:
        out_layers["climate_risk"] = _filter_layer("climate_risk", _enrich_climate(CLIMATE_RISK, include_live, notes))
    if "geopolitics" in requested:
        out_layers["geopolitics"] = _filter_layer("geopolitics", GEOPOLITICS)

    if include_live:
        if "live_vessels" in requested:
            out_layers["live_vessels"] = _filter_layer("live_vessels", _live_vessels_layer(live_bbox, notes), live_geom)
        if "live_aircraft" in requested:
            out_layers["live_aircraft"] = _filter_layer("live_aircraft", _live_aircraft_layer(live_bbox, notes), live_geom)
    else:
        if "live_vessels" in requested or "live_aircraft" in requested:
            notes.append("Live AIS/ADS-B telemetry off (pass include_live=1 to enable).")

    return {
        "layers": out_layers,
        "notes": notes,
        "source": "FIXTURE" if config.MODE == "fixtures" else "PersonalBB Geospatial Atlas",
        "ingested_at": now_iso(),
        "fixture": config.MODE == "fixtures",
    }


def h_spatial(body: dict) -> dict:
    """POST /api/maps/spatial: spatial impact analysis over a drawn polygon, circle, or bbox."""
    body = body or {}
    geom = body.get("geometry")
    if not geom:
        raise ValueError("geometry is required")
    layers = body.get("layers")
    if layers is not None and not isinstance(layers, list):
        raise ValueError("layers must be a list of layer ids")
    return analyze_spatial(geom, layers)


ROUTES_GET = [
    (r"^/api/maps/catalog$", h_catalog),
    (r"^/api/maps/layers$", h_layers),
    (r"^/api/maps/company/([A-Za-z0-9._^=\-]+)$", h_company),
    (r"^/api/maps/series$", h_series),
    (r"^/api/maps/news$", h_news),
    (r"^/api/maps/saved$", h_saved),
]
ROUTES_POST = [
    (r"^/api/maps/spatial$", h_spatial),
    (r"^/api/maps/saved$", h_saved_post),
]
