"""OpenSky Network REST API (/states/all with a bounding box), opt-in.

Terms (https://opensky-network.org/about/terms-of-use, read 2026-10-28):
operational REST API use, "including integration into a live product, service,
or automated system (even if only internal)", requires a previous written
agreement with OpenSky. So this adapter only runs when the user has recorded
that permission in OPENSKY_PERMISSION (free text: who granted it and when),
resolved like every other secret (Credential Manager -> env -> setx).

Budget (https://openskynetwork.github.io/opensky-api/rest.html): credits per
day, 400 anonymous / 4000 with an account / 8000 active feeders. A bbox call
costs 1 credit up to 25 sq deg, 2 up to 100, 3 up to 400, 4 above (or global).
X-Rate-Limit-Remaining reports the balance; a 429 carries
X-Rate-Limit-Retry-After-Seconds. Anonymous data has 10 s time resolution.

Optional OAuth2 client credentials: OPENSKY_CLIENT_ID + OPENSKY_CLIENT_SECRET
(account page -> API client). Tokens last 30 minutes and are kept in memory only.
"""

import threading
import time

from .. import secrets
from ..net import SourceError
from ..net import request_json

SOURCE = "OpenSky"
BASE = "https://opensky-network.org/api"
TOKEN_URL = "https://auth.opensky-network.org/auth/realms/opensky-network/protocol/openid-connect/token"
PERMISSION, CLIENT_ID, CLIENT_SECRET = "OPENSKY_PERMISSION", "OPENSKY_CLIENT_ID", "OPENSKY_CLIENT_SECRET"
DAILY = {"anonymous": 400, "oauth2": 4000}
# OpenSky aircraft category (index 17 with extended=1) -> ADS-B emitter category, as adsb.lol reports it.
_CATEGORY = {2: "A1", 3: "A2", 4: "A3", 5: "A4", 6: "A5", 7: "A6", 8: "A7", 9: "B1", 10: "B2", 11: "B3", 12: "B4",
             14: "B6", 15: "B7", 16: "C1", 17: "C2", 18: "C3", 19: "C4", 20: "C5"}
_POS_SOURCE = {0: "ADS-B", 1: "ASTERIX", 2: "MLAT", 3: "FLARM"}

_token = {"value": None, "expires": 0.0}
_tlock = threading.Lock()


def permission() -> str:
    return secrets.get(PERMISSION)


def auth_mode() -> str:
    return "oauth2" if secrets.get(CLIENT_ID) and secrets.get(CLIENT_SECRET) else "anonymous"


def credit_cost(s: float, w: float, n: float, e: float) -> int:
    area = abs(n - s) * abs(e - w)
    return 1 if area <= 25 else 2 if area <= 100 else 3 if area <= 400 else 4


def _bearer(force: bool = False) -> str | None:
    cid, sec = secrets.get(CLIENT_ID), secrets.get(CLIENT_SECRET)
    if not (cid and sec):
        return None
    with _tlock:
        if not force and _token["value"] and time.time() < _token["expires"] - 60:
            return _token["value"]
        d, _ = request_json(TOKEN_URL, SOURCE, data={"grant_type": "client_credentials", "client_id": cid, "client_secret": sec})
        tok = (d or {}).get("access_token") if isinstance(d, dict) else None
        if not tok:
            raise SourceError(SOURCE, "OAuth2: no access token in response")
        _token.update(value=tok, expires=time.time() + float((d or {}).get("expires_in") or 1800))
        return tok


def _num(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def normalize(sv: list, now: float) -> dict | None:
    """One state vector (array) -> canonical record (metres, m/s, Unix seconds)."""
    if not isinstance(sv, list) or len(sv) < 17 or not sv[0]:
        return None
    lon, lat = _num(sv[5]), _num(sv[6])
    has_pos = lat is not None and lon is not None and not (lat == 0 and lon == 0)
    cat = sv[17] if len(sv) > 17 else None
    return {
        "icao24": str(sv[0]).lower(), "id_kind": "icao", "callsign": (sv[1] or "").strip() or None,
        "registration": None, "type": None, "desc": None, "operator": None, "origin_country": sv[2] or None,
        "lat": round(lat, 5) if has_pos else None, "lon": round(lon, 5) if has_pos else None,
        "on_ground": bool(sv[8]),
        "alt_baro_m": round(sv[7]) if _num(sv[7]) is not None else None,
        "alt_geom_m": round(sv[13]) if _num(sv[13]) is not None else None,
        "gs_ms": round(sv[9], 1) if _num(sv[9]) is not None else None,
        "track": _num(sv[10]), "vrate_ms": _num(sv[11]),
        "squawk": sv[14] or None, "category": _CATEGORY.get(cat) if isinstance(cat, int) else None,
        "emergency": None,
        "pos_time": _num(sv[3]) if has_pos else None, "last_contact": _num(sv[4]),
        "pos_age_s": round(max(0.0, now - sv[3]), 1) if has_pos and _num(sv[3]) is not None else None,
        "contact_age_s": round(max(0.0, now - sv[4]), 1) if _num(sv[4]) is not None else None,
        "position_source": _POS_SOURCE.get(sv[16]) if isinstance(sv[16], int) else None,
    }


def states(s: float, w: float, n: float, e: float) -> tuple[list[dict], dict, float]:
    """State vectors inside the box -> (records, headers, feed_time). Requires OPENSKY_PERMISSION."""
    if not permission():
        raise SourceError(SOURCE, "OPENSKY_PERMISSION não definido (os termos exigem acordo prévio por escrito) / OPENSKY_PERMISSION not set (the terms require prior written agreement)")
    url = f"{BASE}/states/all?lamin={s:.4f}&lomin={w:.4f}&lamax={n:.4f}&lomax={e:.4f}&extended=1"
    tok = _bearer()
    try:
        d, h = request_json(url, SOURCE, headers={"Authorization": f"Bearer {tok}"} if tok else None)
    except SourceError as err:
        if err.status != 401 or not tok:
            raise
        tok = _bearer(force=True)  # token expired early: refresh once
        d, h = request_json(url, SOURCE, headers={"Authorization": f"Bearer {tok}"})
    d = d if isinstance(d, dict) else {}
    now = _num(d.get("time")) or time.time()
    out = [r for r in (normalize(sv, now) for sv in d.get("states") or []) if r]
    return out, h, now
