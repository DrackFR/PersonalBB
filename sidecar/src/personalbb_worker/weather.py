"""CLOCK: world-clock city catalogue and current weather (Open-Meteo).

The clock itself runs in the UI (Intl with each city's IANA zone, so DST is handled there); the worker
only resolves city tokens and serves weather. Open-Meteo's forecast API is keyless and takes several
places in one call (comma-separated latitude/longitude lists); it is free for non-commercial use and its
data is CC BY 4.0, so every payload carries the attribution the panel shows. Its "current" block comes from
15-minutely weather-model data, not station observations, so "asof" is the model's validity time (the
panel labels it "válido às / as of", never "observed"). Weather is cached per city
for 15 minutes in the kv table; when a refresh fails the last copy is served marked stale, and cities
never fetched come back with empty weather and the error, so the clocks still render.
"""

import json
import re
import time
import unicodedata
import urllib.parse
from datetime import datetime, timedelta, timezone

from . import store
from .net import SourceError, get_json, now_iso

SOURCE = "Open-Meteo"
ATTRIBUTION = "Weather data by Open-Meteo.com"
LICENSE = "CC BY 4.0"
TTL = 15 * 60
MAX_CITIES = 12
URL = "https://api.open-meteo.com/v1/forecast"

# id, pt name, en name, region, IANA zone, lat, lon, extra tokens (names are matched too, without accents/spaces)
CITIES: list[tuple[str, str, str, str, str, float, float, tuple[str, ...]]] = [
    ("SAO", "São Paulo", "São Paulo", "SP, BR", "America/Sao_Paulo", -23.5505, -46.6333, ("SP", "GRU", "SAMPA")),
    ("RIO", "Rio de Janeiro", "Rio de Janeiro", "RJ, BR", "America/Sao_Paulo", -22.9068, -43.1729, ("RJ", "GIG")),
    ("BSB", "Brasília", "Brasília", "DF, BR", "America/Sao_Paulo", -15.7939, -47.8828, ("DF",)),
    ("NYC", "Nova York", "New York", "NY, US", "America/New_York", 40.7128, -74.0060, ("NY", "JFK")),
    ("CHI", "Chicago", "Chicago", "IL, US", "America/Chicago", 41.8781, -87.6298, ("ORD",)),
    ("YTO", "Toronto", "Toronto", "CA", "America/Toronto", 43.6532, -79.3832, ("TOR", "YYZ")),
    ("MEX", "Cidade do México", "Mexico City", "MX", "America/Mexico_City", 19.4326, -99.1332, ("CDMX", "MEXICO")),
    ("BUE", "Buenos Aires", "Buenos Aires", "AR", "America/Argentina/Buenos_Aires", -34.6037, -58.3816, ("BA", "EZE")),
    ("SCL", "Santiago", "Santiago", "CL", "America/Santiago", -33.4489, -70.6693, ()),
    ("LON", "Londres", "London", "GB", "Europe/London", 51.5074, -0.1278, ("LDN", "LHR")),
    ("PAR", "Paris", "Paris", "FR", "Europe/Paris", 48.8566, 2.3522, ("CDG",)),
    ("FRA", "Frankfurt", "Frankfurt", "DE", "Europe/Berlin", 50.1109, 8.6821, ("FFM",)),
    ("ZRH", "Zurique", "Zurich", "CH", "Europe/Zurich", 47.3769, 8.5417, ("ZUR",)),
    ("DXB", "Dubai", "Dubai", "AE", "Asia/Dubai", 25.2048, 55.2708, ()),
    ("BOM", "Mumbai", "Mumbai", "IN", "Asia/Kolkata", 19.0760, 72.8777, ("MUM", "BOMBAIM", "BOMBAY")),
    ("SIN", "Singapura", "Singapore", "SG", "Asia/Singapore", 1.3521, 103.8198, ("SGP", "SG")),
    ("HKG", "Hong Kong", "Hong Kong", "HK", "Asia/Hong_Kong", 22.3193, 114.1694, ("HK",)),
    ("SHA", "Xangai", "Shanghai", "CN", "Asia/Shanghai", 31.2304, 121.4737, ("SHG", "PVG")),
    ("TYO", "Tóquio", "Tokyo", "JP", "Asia/Tokyo", 35.6762, 139.6503, ("TOK", "TKY", "HND", "NRT")),
    ("SYD", "Sydney", "Sydney", "AU", "Australia/Sydney", -33.8688, 151.2093, ()),
    ("AKL", "Auckland", "Auckland", "NZ", "Pacific/Auckland", -36.8485, 174.7633, ()),
]
DEFAULT = ["SAO", "NYC", "LON", "HKG", "SYD"]
BY_ID = {c[0]: c for c in CITIES}


def _norm(s: str) -> str:
    """Upper case, accents and anything but letters/digits removed: 'São Paulo' -> 'SAOPAULO'."""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Z0-9]", "", s.upper())


ALIASES: dict[str, str] = {}
for _c in CITIES:
    for _tok in (_c[0], _c[1], _c[2], *_c[7]):
        ALIASES.setdefault(_norm(_tok), _c[0])
ALIASES.setdefault("CIDADEDOMEXICO", "MEX")


def resolve_cities(raw: str | None) -> tuple[list[str], list[str], list[str]]:
    """'NYC,LON TYO' / 'NEW YORK, SAO PAULO' -> (ids in order without repeats, unknown tokens, ids past MAX_CITIES).

    Groups are separated by commas; inside a group, words are matched greedily (up to three joined words),
    so multi-word names work without quotes. Empty input means the default list. Only the first MAX_CITIES
    cities are kept; the rest come back as the third list so the panel can say they were left out."""
    raw = (raw or "").strip()
    if not raw:
        return list(DEFAULT), [], []
    ids: list[str] = []
    unknown: list[str] = []
    for group in raw.split(","):
        words = [w for w in group.split() if _norm(w)]
        i = 0
        while i < len(words):
            for k in (3, 2, 1):
                if i + k <= len(words) and (hit := ALIASES.get(_norm("".join(words[i:i + k])))):
                    if hit not in ids:
                        ids.append(hit)
                    i += k
                    break
            else:
                unknown.append(words[i].upper())
                i += 1
    return ids[:MAX_CITIES], unknown, ids[MAX_CITIES:]


def parse_cities(raw: str | None) -> tuple[list[str], list[str]]:
    """(ids kept, unknown tokens) — resolve_cities without the overflow list."""
    ids, unknown, _ = resolve_cities(raw)
    return ids, unknown


def city_info(cid: str) -> dict:
    c = BY_ID[cid]
    return {"id": c[0], "name": c[1], "name_en": c[2], "region": c[3], "tz": c[4], "lat": c[5], "lon": c[6]}


# WMO weather interpretation codes (Open-Meteo docs) -> (pt, en, icon). Icons: sun/moon (clear, by day or
# night), suncloud (partly cloudy by day), clouds (partly cloudy at night: two clouds, no moon), cloud
# (overcast), fog, rain (drizzle, rain, showers), snow, storm.
WMO: dict[int, tuple[str, str, str]] = {
    0: ("Céu limpo", "Clear sky", "clear"),
    1: ("Céu quase limpo", "Mainly clear", "clear"),
    2: ("Parcialmente nublado", "Partly cloudy", "partly"),
    3: ("Nublado", "Overcast", "cloud"),
    45: ("Nevoeiro", "Fog", "fog"),
    48: ("Nevoeiro com geada", "Depositing rime fog", "fog"),
    51: ("Garoa fraca", "Light drizzle", "rain"),
    53: ("Garoa moderada", "Moderate drizzle", "rain"),
    55: ("Garoa forte", "Dense drizzle", "rain"),
    56: ("Garoa congelante fraca", "Light freezing drizzle", "rain"),
    57: ("Garoa congelante forte", "Dense freezing drizzle", "rain"),
    61: ("Chuva fraca", "Slight rain", "rain"),
    63: ("Chuva moderada", "Moderate rain", "rain"),
    65: ("Chuva forte", "Heavy rain", "rain"),
    66: ("Chuva congelante fraca", "Light freezing rain", "rain"),
    67: ("Chuva congelante forte", "Heavy freezing rain", "rain"),
    71: ("Neve fraca", "Slight snowfall", "snow"),
    73: ("Neve moderada", "Moderate snowfall", "snow"),
    75: ("Neve forte", "Heavy snowfall", "snow"),
    77: ("Grãos de neve", "Snow grains", "snow"),
    80: ("Pancadas de chuva fracas", "Slight rain showers", "rain"),
    81: ("Pancadas de chuva moderadas", "Moderate rain showers", "rain"),
    82: ("Pancadas de chuva violentas", "Violent rain showers", "rain"),
    85: ("Pancadas de neve fracas", "Slight snow showers", "snow"),
    86: ("Pancadas de neve fortes", "Heavy snow showers", "snow"),
    95: ("Trovoada", "Thunderstorm", "storm"),
    96: ("Trovoada com granizo fraco", "Thunderstorm with slight hail", "storm"),
    99: ("Trovoada com granizo forte", "Thunderstorm with heavy hail", "storm"),
}


def describe(code, is_day) -> tuple[str | None, str | None, str | None]:
    """(desc_pt, desc_en, icon) for a WMO code; is_day picks sun/moon and suncloud/clouds."""
    try:
        hit = WMO.get(int(code)) if code is not None else None
    except (TypeError, ValueError):
        hit = None
    if not hit:
        return None, None, None
    pt, en, kind = hit
    night = is_day is not None and not is_day
    icon = {"clear": "moon" if night else "sun", "partly": "clouds" if night else "suncloud"}.get(kind, kind)
    return pt, en, icon


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def parse_location(loc: dict) -> dict:
    """One Open-Meteo location object -> the weather fields of a city row."""
    cur = loc.get("current") or {}
    daily = loc.get("daily") or {}
    hi = (daily.get("temperature_2m_max") or [None])[0]
    lo = (daily.get("temperature_2m_min") or [None])[0]
    code = cur.get("weather_code")
    is_day = cur.get("is_day")
    is_day = bool(is_day) if is_day is not None else None
    desc_pt, desc_en, icon = describe(code, is_day)
    asof = None
    if cur.get("time"):
        try:
            off = timedelta(seconds=int(loc.get("utc_offset_seconds") or 0))
            asof = datetime.fromisoformat(cur["time"]).replace(tzinfo=timezone(off)).isoformat(timespec="minutes")
        except (TypeError, ValueError):
            asof = None
    return {"temp": _num(cur.get("temperature_2m")), "hi": _num(hi), "lo": _num(lo),
            "code": int(code) if isinstance(code, (int, float)) else None, "is_day": is_day,
            "desc_pt": desc_pt, "desc_en": desc_en, "icon": icon, "asof": asof}


def fetch(ids: list[str]) -> dict[str, dict]:
    """Current weather for several cities in one Open-Meteo call -> {id: weather fields}."""
    if not ids:
        return {}
    cs = [BY_ID[i] for i in ids]
    q = {"latitude": ",".join(f"{c[5]:.4f}" for c in cs), "longitude": ",".join(f"{c[6]:.4f}" for c in cs),
         "current": "temperature_2m,weather_code,is_day", "daily": "temperature_2m_max,temperature_2m_min",
         "timezone": "auto", "forecast_days": 1}
    try:
        d = get_json(f"{URL}?{urllib.parse.urlencode(q, safe=',')}", SOURCE, timeout=20)
    except ValueError as e:  # not JSON
        raise SourceError(SOURCE, "resposta não é JSON / response is not JSON") from e
    if isinstance(d, dict) and d.get("error"):
        raise SourceError(SOURCE, str(d.get("reason") or "erro / error"))
    locs = d if isinstance(d, list) else [d]  # one place -> a bare object, several -> a list in request order
    if len(locs) != len(ids) or not all(isinstance(x, dict) for x in locs):
        raise SourceError(SOURCE, "resposta inesperada / unexpected response")
    return {cid: parse_location(loc) for cid, loc in zip(ids, locs)}


def _key(cid: str) -> str:
    return f"weather:v1:{cid}"


def current(ids: list[str]) -> tuple[dict[str, dict], str | None]:
    """{id: {..weather, ingested_at, stale}} for the ids (15 min cache per city) and the refresh error, if any.

    Fresh cache hits are served as is; the rest is fetched in one call. If that call fails, older copies are
    served with stale=True and cities never fetched are left out (the caller shows them without weather)."""
    out: dict[str, dict] = {}
    old: dict[str, dict] = {}
    need: list[str] = []
    for cid in ids:
        hit = store.kv_get(_key(cid))
        rec = json.loads(hit) if hit else None
        if rec and time.time() - rec["epoch"] < TTL:
            out[cid] = {**rec["data"], "ingested_at": rec["ingested_at"], "stale": False}
        else:
            need.append(cid)
            if rec:
                old[cid] = rec
    if not need:
        return out, None
    try:
        got = fetch(need)
    except SourceError as e:
        for cid, rec in old.items():
            out[cid] = {**rec["data"], "ingested_at": rec["ingested_at"], "stale": True}
        return out, str(e)
    ingested = now_iso()
    for cid, w in got.items():
        store.kv_set(_key(cid), json.dumps({"epoch": time.time(), "ingested_at": ingested, "data": w}, ensure_ascii=False))
        out[cid] = {**w, "ingested_at": ingested, "stale": False}
    return out, None


EMPTY = {"temp": None, "hi": None, "lo": None, "code": None, "is_day": None, "desc_pt": None, "desc_en": None, "icon": None,
         "asof": None, "ingested_at": None, "stale": False}


def _meta() -> dict:
    return {"source": "Open-Meteo.com", "attribution": ATTRIBUTION, "license": LICENSE, "unit": "C", "ttl_min": TTL // 60,
            "max_cities": MAX_CITIES}


def h_cities(q):
    """Resolve city tokens without touching the network (the UI draws the clocks from this right away)."""
    ids, unknown, dropped = resolve_cities(q.get("cities"))
    return {"cities": [{k: v for k, v in city_info(i).items() if k not in ("lat", "lon")} for i in ids], "unknown": unknown,
            "dropped": dropped, "max_cities": MAX_CITIES,
            "default": DEFAULT, "catalogue": [{"id": c[0], "name": c[1], "name_en": c[2], "region": c[3]} for c in CITIES]}


def h_weather(q):
    ids, unknown, dropped = resolve_cities(q.get("cities"))
    weather, error = current(ids)
    rows = [{**city_info(i), **EMPTY, **weather.get(i, {})} for i in ids]
    stamps = [r["ingested_at"] for r in rows if r["ingested_at"]]
    return {"cities": rows, "unknown": unknown, "dropped": dropped, "error": error, "stale": any(r["stale"] for r in rows),
            "ingested_at": min(stamps) if stamps else None, "fetched_at": now_iso(), **_meta()}


ROUTES_GET = [(r"^/api/weather/cities$", h_cities), (r"^/api/weather$", h_weather)]
