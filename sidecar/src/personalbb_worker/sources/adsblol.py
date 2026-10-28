"""adsb.lol v2 API: aircraft positions from a volunteer ADS-B/MLAT receiver network.

Free public API, data under ODbL 1.0 (https://api.adsb.lol/docs). The operator
asks production users to get in touch and says API keys will be required in
the future. Responses carry an IETF-style budget, e.g.
`x-ratelimit-limit: 4, 4;w=1, 60;w=60, 500;w=86400` (4/s, 60/min, 500/day).

Units in the feed: feet, knots, ft/min; `alt_baro` may be the literal "ground".
Normalized records use metres, m/s and Unix seconds, and keep barometric and
geometric altitude apart. Coverage = where volunteers run receivers.
"""

import math
import re
import time

from .httpmeta import request_json

SOURCE = "adsb.lol"
BASE = "https://api.adsb.lol"
LICENCE = "ODbL 1.0"
MAX_RADIUS_NM = 250
FT, KT, FPM = 0.3048, 0.514444, 0.00508

_POS_SOURCE = {"adsb_icao": "ADS-B", "adsb_icao_nt": "ADS-B", "adsb_other": "ADS-B", "adsr_icao": "ADS-R",
               "adsr_other": "ADS-R", "mlat": "MLAT", "tisb_icao": "TIS-B", "tisb_other": "TIS-B",
               "tisb_trackfile": "TIS-B", "mode_s": "Mode S", "adsc": "ADS-C", "other": "other", "unknown": None}


def parse_limits(h: dict) -> dict:
    """{"daily": 500, "per_minute": 60, "remaining": 3} from x-ratelimit-* headers (missing -> absent)."""
    out = {}
    for m in re.finditer(r"(\d+)\s*;\s*w=(\d+)", h.get("x-ratelimit-limit", "")):
        n, w = int(m.group(1)), int(m.group(2))
        if w >= 86400:
            out["daily"] = n
        elif w == 60:
            out["per_minute"] = n
    if (h.get("x-ratelimit-remaining") or "").strip().isdigit():
        out["remaining"] = int(h["x-ratelimit-remaining"])
    return out


def radius_for_bbox(s: float, w: float, n: float, e: float) -> tuple[float, float, int, bool]:
    """Centre and radius (nautical miles) of the circle that covers the box, capped at the API maximum.
    Returns (lat, lon, radius_nm, truncated). A radius query is not a box: callers filter to the box."""
    lat, lon = (s + n) / 2, (w + e) / 2

    def nm(a1, o1, a2, o2):
        p1, p2, dl, do = math.radians(a1), math.radians(a2), math.radians(a2 - a1), math.radians(o2 - o1)
        x = math.sin(dl / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(do / 2) ** 2
        return 3440.065 * 2 * math.asin(min(1.0, math.sqrt(x)))

    r = max(nm(lat, lon, a, o) for a in (s, n) for o in (w, e))
    r = max(1, math.ceil(r))
    return round(lat, 4), round(lon, 4), min(r, MAX_RADIUS_NM), r > MAX_RADIUS_NM


def _num(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def normalize(ac: dict, now: float) -> dict | None:
    """One `ac` entry -> canonical record. Position fields are None when the aircraft has no usable
    position (it then belongs in a status count, never at 0,0)."""
    hx = str(ac.get("hex") or "").strip().lower()
    if not hx:
        return None
    non_icao = hx.startswith("~")
    hx = hx.lstrip("~")
    lat, lon = _num(ac.get("lat")), _num(ac.get("lon"))
    has_pos = lat is not None and lon is not None and abs(lat) <= 90 and abs(lon) <= 180 and not (lat == 0 and lon == 0)
    alt_baro = ac.get("alt_baro")
    on_ground = alt_baro == "ground"
    seen_pos, seen = _num(ac.get("seen_pos")), _num(ac.get("seen"))
    vr = _num(ac.get("baro_rate"))
    if vr is None:
        vr = _num(ac.get("geom_rate"))
    gs, alt_b, alt_g = _num(ac.get("gs")), _num(alt_baro), _num(ac.get("alt_geom"))
    emergency = ac.get("emergency")
    return {
        "icao24": hx, "id_kind": "non-icao" if non_icao else "icao",
        "callsign": (str(ac.get("flight") or "").strip() or None),
        "registration": ac.get("r") or None, "type": ac.get("t") or None, "desc": ac.get("desc") or None,
        "operator": ac.get("ownOp") or None, "origin_country": None,
        "lat": round(lat, 5) if has_pos else None, "lon": round(lon, 5) if has_pos else None,
        "on_ground": on_ground,
        "alt_baro_m": round(alt_b * FT) if alt_b is not None else None,
        "alt_geom_m": round(alt_g * FT) if alt_g is not None else None,
        "gs_ms": round(gs * KT, 1) if gs is not None else None,
        "track": _num(ac.get("track")), "vrate_ms": round(vr * FPM, 2) if vr is not None else None,
        "squawk": ac.get("squawk") or None, "category": ac.get("category") or None,
        "emergency": emergency if emergency and emergency != "none" else None,
        "pos_time": round(now - seen_pos, 1) if has_pos and seen_pos is not None else None,
        "last_contact": round(now - seen, 1) if seen is not None else None,
        # Ages on the feed's own clock (a skewed local clock must not make positions look fresh or stale).
        "pos_age_s": round(seen_pos, 1) if has_pos and seen_pos is not None else None,
        "contact_age_s": round(seen, 1) if seen is not None else None,
        "position_source": _POS_SOURCE.get(ac.get("type"), ac.get("type")),
    }


def _get(path: str) -> tuple[list[dict], dict, float]:
    d, h = request_json(f"{BASE}{path}", SOURCE, timeout=25)
    d = d if isinstance(d, dict) else {}
    now = (_num(d.get("now")) or 0) / 1000 or time.time()
    out = [r for r in (normalize(a, now) for a in d.get("ac") or [] if isinstance(a, dict)) if r]
    return out, h, now


def point(lat: float, lon: float, radius_nm: int):
    """Aircraft within radius_nm (<= 250) of a point -> (records, headers, feed_time)."""
    return _get(f"/v2/point/{lat:.4f}/{lon:.4f}/{int(min(radius_nm, MAX_RADIUS_NM))}")


def by_hex(hexes: list[str]):
    """Several ICAO 24-bit addresses in one request (comma-separated)."""
    clean = [h for h in (x.strip().lower() for x in hexes) if re.fullmatch(r"[0-9a-f]{6}", h)]
    if not clean:
        return [], {}, None
    return _get("/v2/hex/" + ",".join(clean[:100]))


def by_callsign(callsigns: list[str]):
    clean = [c for c in (x.strip().upper() for x in callsigns) if re.fullmatch(r"[A-Z0-9]{2,8}", c)]
    if not clean:
        return [], {}, None
    return _get("/v2/callsign/" + ",".join(clean[:100]))
