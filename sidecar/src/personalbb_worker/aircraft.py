"""AIR: aircraft in a map region, a watchlist, and recent trails of watched aircraft.

Providers (blueprint Deliverable 13): adsb.lol by default (free, ODbL 1.0);
OpenSky only when the user recorded the written permission its terms require
(see sources/opensky.py). Positions come from volunteer ADS-B/MLAT receivers:
coverage depends on where receivers are, gaps are normal, nothing is complete.

Request budget. Both providers meter per day (adsb.lol advertises 500/day,
OpenSky 400 credits anonymous / 4000 with an account). One upstream call per
provider at a time (concurrent panels share it), every response is cached per
snapped box for at least the provider floor (15 s / 10 s), and calls are paced
so the remaining daily budget lasts: interval = max(floor, min(time left in
the UTC day, 3 h) x cost / available). A 429 blocks the provider until its
retry hint. When paced, the last snapshot is served with its age.

Trails are built only from our own polling and only for watched aircraft:
one point per aircraft per 20 s at most, kept PERSONALBB_AIR_TRAIL_HOURS
(default 24) in the local sqlite state, never sent anywhere. `start_poller()`
(called once from app.main) keeps trails going while no map is open, using a
bounded share (30 %) of the adsb.lol budget; OpenSky is never polled in the
background.
"""

import json
import math
import os
import re
import threading
import time
from datetime import datetime, timezone

from . import config, store
from .net import SourceError, now_iso
from .sources import adsblol, opensky

PROVIDERS = {
    "adsblol": {"label": adsblol.SOURCE, "licence": "ODbL 1.0 (adsb.lol)", "floor": 15, "daily": 500,
                "url": "https://api.adsb.lol/docs"},
    "opensky": {"label": opensky.SOURCE, "licence": "OpenSky terms: written agreement for operational API use", "floor": 10,
                "daily": 400, "url": "https://opensky-network.org/about/terms-of-use"},
}
DEFAULT_PROVIDER = "adsblol"
DEFAULT_BBOX = (-24.0, -47.25, -23.0, -46.0)  # São Paulo: GRU, CGH, VCP approaches
HORIZON = 3 * 3600
SNAP = 0.25
MAX_CACHE = 24
MAX_SPAN = 40.0
TRAIL_HOURS = float(os.environ.get("PERSONALBB_AIR_TRAIL_HOURS", "24"))
TRAIL_SPACING = 20
TRAIL_GAP = 600
MAX_WATCH = 100
POLLER_SHARE = 0.3
POLLER_MIN = 300
ERROR_PAUSE = 30
COVERAGE_NOTE = ("Posições observadas por receptores ADS-B/MLAT voluntários: cobertura depende de onde há receptores; "
                 "aeronaves sem transponder compatível ou fora de alcance não aparecem.")

# ICAO 24-bit address blocks (ICAO Annex 10 vol. III allocation) -> state of registry. Only blocks we are
# sure of; anything else stays None. The address says where the aircraft is registered, not where it flies from.
_COUNTRY_BLOCKS = [
    (0x008000, 0x00FFFF, "South Africa"), (0x010000, 0x017FFF, "Egypt"), (0x020000, 0x027FFF, "Morocco"),
    (0x040000, 0x040FFF, "Ethiopia"), (0x04C000, 0x04CFFF, "Kenya"), (0x064000, 0x064FFF, "Nigeria"),
    (0x06A000, 0x06A3FF, "Qatar"), (0x090000, 0x090FFF, "Angola"), (0x0A0000, 0x0A7FFF, "Algeria"),
    (0x0AC000, 0x0ACFFF, "Colombia"), (0x0B0000, 0x0B0FFF, "Cuba"), (0x0C2000, 0x0C2FFF, "Panama"),
    (0x0D0000, 0x0D7FFF, "Mexico"), (0x0D8000, 0x0DFFFF, "Venezuela"), (0x100000, 0x1FFFFF, "Russia"),
    (0x300000, 0x33FFFF, "Italy"), (0x340000, 0x37FFFF, "Spain"), (0x380000, 0x3BFFFF, "France"),
    (0x3C0000, 0x3FFFFF, "Germany"), (0x400000, 0x43FFFF, "United Kingdom"), (0x440000, 0x447FFF, "Austria"),
    (0x448000, 0x44FFFF, "Belgium"), (0x450000, 0x457FFF, "Bulgaria"), (0x458000, 0x45FFFF, "Denmark"),
    (0x460000, 0x467FFF, "Finland"), (0x468000, 0x46FFFF, "Greece"), (0x470000, 0x477FFF, "Hungary"),
    (0x478000, 0x47FFFF, "Norway"), (0x480000, 0x487FFF, "Netherlands"), (0x488000, 0x48FFFF, "Poland"),
    (0x490000, 0x497FFF, "Portugal"), (0x498000, 0x49FFFF, "Czechia"), (0x4A0000, 0x4A7FFF, "Romania"),
    (0x4A8000, 0x4AFFFF, "Sweden"), (0x4B0000, 0x4B7FFF, "Switzerland"), (0x4B8000, 0x4BFFFF, "Turkey"),
    (0x4CA000, 0x4CAFFF, "Ireland"), (0x4CC000, 0x4CCFFF, "Iceland"), (0x4D0000, 0x4D03FF, "Luxembourg"),
    (0x4D2000, 0x4D23FF, "Malta"), (0x508000, 0x50FFFF, "Ukraine"), (0x710000, 0x717FFF, "Saudi Arabia"),
    (0x718000, 0x71FFFF, "South Korea"), (0x738000, 0x73FFFF, "Israel"), (0x750000, 0x757FFF, "Malaysia"),
    (0x758000, 0x75FFFF, "Philippines"), (0x768000, 0x76FFFF, "Singapore"), (0x780000, 0x7BFFFF, "China"),
    (0x7C0000, 0x7FFFFF, "Australia"), (0x800000, 0x83FFFF, "India"), (0x840000, 0x87FFFF, "Japan"),
    (0x880000, 0x887FFF, "Thailand"), (0x896000, 0x896FFF, "United Arab Emirates"), (0x899000, 0x8993FF, "Taiwan"),
    (0x8A0000, 0x8AFFFF, "Indonesia"), (0xA00000, 0xAFFFFF, "United States"), (0xC00000, 0xC3FFFF, "Canada"),
    (0xC80000, 0xC87FFF, "New Zealand"), (0xE00000, 0xE3FFFF, "Argentina"), (0xE40000, 0xE7FFFF, "Brazil"),
    (0xE80000, 0xE80FFF, "Chile"), (0xE84000, 0xE84FFF, "Ecuador"), (0xE88000, 0xE88FFF, "Paraguay"),
    (0xE8C000, 0xE8CFFF, "Peru"), (0xE90000, 0xE90FFF, "Uruguay"), (0xE94000, 0xE94FFF, "Bolivia"),
]


def country_of(icao24: str) -> str | None:
    try:
        a = int(icao24, 16)
    except (TypeError, ValueError):
        return None
    return next((c for lo, hi, c in _COUNTRY_BLOCKS if lo <= a <= hi), None)


# ------------------------------------------------------------------ budget

_budget_lock = threading.Lock()


def _utc_day(ts: float | None = None) -> str:
    return datetime.fromtimestamp(ts or time.time(), timezone.utc).strftime("%Y-%m-%d")


def _to_midnight(now: float) -> float:
    return 86400 - (now % 86400)


def _bstate(p: str) -> dict:
    raw = store.kv_get(f"air:budget:{p}")
    st = json.loads(raw) if raw else {}
    if st.get("day") != _utc_day():
        st = {"day": _utc_day(), "used": 0, "poller_used": 0, "remaining_hdr": None, "limit": st.get("limit"),
              "blocked_until": st.get("blocked_until", 0), "last_call": st.get("last_call", 0), "last_error": None}
    return st


def _bsave(p: str, st: dict) -> None:
    store.kv_set(f"air:budget:{p}", json.dumps(st))


def _limit(p: str, st: dict) -> int:
    if p == "opensky":
        return opensky.DAILY[opensky.auth_mode()]
    return int(st.get("limit") or PROVIDERS[p]["daily"])


def _remaining(p: str, st: dict) -> int:
    rem = _limit(p, st) - st["used"]
    if p == "opensky" and st.get("remaining_hdr") is not None:
        rem = st["remaining_hdr"]  # OpenSky reports the exact credit balance
    return max(0, int(rem))


def _reserve(p: str, st: dict) -> int:
    """Calls kept back for the background watchlist poller (adsb.lol only, only with a watchlist)."""
    if p != "adsblol" or not any(_watch_index()):
        return 0
    return max(0, int(_limit(p, st) * POLLER_SHARE) - st.get("poller_used", 0))


def _interval(p: str, st: dict, cost: int, now: float) -> float:
    avail = _remaining(p, st) - _reserve(p, st)
    if avail < cost:
        return _to_midnight(now) + 60
    return max(PROVIDERS[p]["floor"], min(_to_midnight(now), HORIZON) * cost / avail)


def _next_allowed(p: str, st: dict, cost: int, now: float) -> float:
    return max(st.get("blocked_until") or 0, (st.get("last_call") or 0) + _interval(p, st, cost, now))


def _spend(p: str, cost: int, hdrs: dict, poller: bool = False) -> None:
    with _budget_lock:
        st = _bstate(p)
        st["used"] += cost
        if poller:
            st["poller_used"] = st.get("poller_used", 0) + cost
        else:
            st["last_call"] = time.time()
        if p == "adsblol":
            lim = adsblol.parse_limits(hdrs or {}).get("daily")
            if lim:
                st["limit"] = lim
        elif str((hdrs or {}).get("x-rate-limit-remaining", "")).strip().lstrip("-").isdigit():
            st["remaining_hdr"] = int(hdrs["x-rate-limit-remaining"])
        st["last_error"] = None
        _bsave(p, st)


def _on_error(p: str, e: SourceError, poller: bool = False) -> None:
    """Back off: a 429 blocks until the provider's hint (or the end of the UTC day for OpenSky credits),
    other failures pause the provider briefly so retries do not hammer it."""
    with _budget_lock:
        st = _bstate(p)
        now = time.time()
        if e.status == 429:
            hint = getattr(e, "retry_after", None)
            wait = hint if hint else (_to_midnight(now) if p == "opensky" else 600)
            st["used"] += 1
            if poller:
                st["poller_used"] = st.get("poller_used", 0) + 1
        else:
            wait = ERROR_PAUSE
        st["blocked_until"] = max(st.get("blocked_until") or 0, now + wait)
        st["last_error"] = str(e)
        _bsave(p, st)


def _budget_view(p: str, st: dict, cost: int, now: float) -> dict:
    blocked = st.get("blocked_until") or 0
    return {"used": st["used"], "limit": _limit(p, st), "remaining": _remaining(p, st), "cost": cost,
            "reserve": _reserve(p, st), "window": "UTC day", "interval_s": round(_interval(p, st, cost, now)),
            "blocked_until": datetime.fromtimestamp(blocked, timezone.utc).isoformat(timespec="seconds") if blocked > now else None,
            "last_error": st.get("last_error")}


# ------------------------------------------------------------------ region snapshots

_cache: dict[tuple, dict] = {}
_locks = {p: threading.Lock() for p in PROVIDERS}


def _parse_bbox(s: str | None) -> tuple[float, float, float, float]:
    if not s:
        return DEFAULT_BBOX
    try:
        south, west, north, east = (float(x) for x in s.split(","))
    except ValueError:
        raise ValueError("bbox = sul,oeste,norte,leste em graus decimais / bbox = south,west,north,east in decimal degrees") from None
    if not (-90 <= south < north <= 90 and -180 <= west < east <= 180):
        raise ValueError("bbox inválido (sul < norte, oeste < leste; sem cruzar o antimeridiano) / invalid bbox (south < north, west < east; not crossing the antimeridian)")
    if north - south > MAX_SPAN or east - west > MAX_SPAN:
        raise ValueError(f"área grande demais (máx. {MAX_SPAN:.0f}° por lado) — aproxime o mapa / area too large (max. {MAX_SPAN:.0f}° per side) — zoom the map in")
    return south, west, north, east


def _snap(s: float, w: float, n: float, e: float) -> tuple[float, float, float, float]:
    """Grow the box outward to a 0.25° grid so small pans reuse the same snapshot."""
    f = lambda x: round(math.floor(x / SNAP) * SNAP, 4)  # noqa: E731
    c = lambda x: round(math.ceil(x / SNAP) * SNAP, 4)  # noqa: E731
    return max(-90.0, f(s)), max(-180.0, f(w)), min(90.0, c(n)), min(180.0, c(e))


def _inside(r: dict, bbox) -> bool:
    s, w, n, e = bbox
    return r["lat"] is not None and s <= r["lat"] <= n and w <= r["lon"] <= e


def _covering(p: str, bbox) -> dict | None:
    """Most recent cached snapshot of a larger box that contains this one."""
    s, w, n, e = bbox
    best = None
    for (pp, b), entry in _cache.items():
        if pp == p and b[0] <= s and b[1] <= w and b[2] >= n and b[3] >= e and (not best or entry["epoch"] > best["epoch"]):
            best = entry
    return best


def _fetch(p: str, bbox, cost: int) -> dict:
    s, w, n, e = bbox
    truncated = False
    if p == "adsblol":
        lat, lon, radius, truncated = adsblol.radius_for_bbox(s, w, n, e)
        recs, hdrs, feed_t = adsblol.point(lat, lon, radius)
        auth = "public"
    else:
        recs, hdrs, feed_t = opensky.states(s, w, n, e)
        auth = opensky.auth_mode()
    _spend(p, cost, hdrs)
    for r in recs:
        if not r.get("origin_country") and r.get("id_kind") == "icao":
            r["origin_country"] = country_of(r["icao24"])
    return {"epoch": time.time(), "fetched_at": now_iso(), "feed_time": feed_t, "bbox": bbox, "auth": auth,
            "aircraft": [r for r in recs if _inside(r, bbox)],
            "no_position": sum(1 for r in recs if r["lat"] is None), "truncated": truncated}


def _out(base: dict, entry: dict | None, p: str, cost: int, paced: bool, error: str | None = None) -> dict:
    now = time.time()
    st = _bstate(p)
    idx = _watch_index()
    ac = [] if not entry else entry["aircraft"] if entry["bbox"] == base["bbox"] else [r for r in entry["aircraft"] if _inside(r, base["bbox"])]
    ac = [{**r, "watched": _matches(r, idx)} for r in ac]
    nxt = _next_allowed(p, st, cost, now)
    return {**base, "aircraft": ac, "count": len(ac),
            "no_position": entry.get("no_position") if entry else None,
            "truncated": bool(entry and entry.get("truncated")),
            "auth": (entry or {}).get("auth") or ("public" if p == "adsblol" else opensky.auth_mode()),
            "fetched_at": entry.get("fetched_at") if entry else None,
            "feed_time": entry.get("feed_time") if entry else None,
            "age_s": round(now - entry["epoch"]) if entry else None,
            "paced": paced, "pending": entry is None, "next_in": max(0, round(nxt - now)),
            "budget": _budget_view(p, st, cost, now), "error": error, "trail_hours": TRAIL_HOURS, "note": COVERAGE_NOTE}


def region(q: dict) -> dict:
    """GET /api/air/aircraft?bbox=s,w,n,e&src=adsblol|opensky"""
    p = (q.get("src") or DEFAULT_PROVIDER).lower()
    if p not in PROVIDERS:
        raise ValueError(f"fonte desconhecida: {p} (adsblol | opensky) / unknown source: {p} (adsblol | opensky)")
    bbox = _snap(*_parse_bbox(q.get("bbox")))
    meta = PROVIDERS[p]
    base = {"provider": p, "source": meta["label"], "licence": meta["licence"], "bbox": bbox}
    if p == "opensky" and not opensky.permission():
        return {**base, "permission_required": True, "aircraft": [], "count": 0, "auth": opensky.auth_mode(),
                "terms_url": meta["url"], "note": COVERAGE_NOTE}
    if config.MODE == "fixtures":
        return {**base, "offline": True, "aircraft": [], "count": 0, "note": COVERAGE_NOTE}
    cost = opensky.credit_cost(*bbox) if p == "opensky" else 1
    key = (p, bbox)
    with _locks[p]:  # one upstream call per provider at a time; concurrent panels get the fresh snapshot
        now = time.time()
        hit = _cache.get(key)
        if hit and now - hit["epoch"] < meta["floor"]:
            return _out(base, hit, p, cost, paced=False)
        if _next_allowed(p, _bstate(p), cost, now) > now:
            return _out(base, hit or _covering(p, bbox), p, cost, paced=True)
        try:
            entry = _fetch(p, bbox, cost)
        except SourceError as e:
            _on_error(p, e)
            served = hit or _covering(p, bbox)
            if served:
                return _out(base, served, p, cost, paced=True, error=str(e))
            raise
        _cache[key] = entry
        if len(_cache) > MAX_CACHE:
            for k in sorted(_cache, key=lambda k: _cache[k]["epoch"])[: len(_cache) - MAX_CACHE]:
                _cache.pop(k, None)
    _record(entry["aircraft"], meta["label"])
    return _out(base, entry, p, cost, paced=False)


# ------------------------------------------------------------------ watchlist + trails (sqlite)

_ready = False
_watch_cache: dict = {"idx": None}
_last_ts: dict[str, float] = {}
_last_prune = [0.0]


def _db():
    global _ready
    conn = store.db()
    if not _ready:
        conn.execute("CREATE TABLE IF NOT EXISTS air_watch (ident TEXT PRIMARY KEY, kind TEXT NOT NULL, label TEXT, "
                     "added_at TEXT NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS air_track (icao24 TEXT NOT NULL, ts REAL NOT NULL, callsign TEXT, "
                     "lat REAL NOT NULL, lon REAL NOT NULL, alt_m REAL, gs_ms REAL, track REAL, on_ground INTEGER, "
                     "source TEXT NOT NULL, PRIMARY KEY (icao24, ts))")
        conn.execute("CREATE INDEX IF NOT EXISTS ix_air_track_ts ON air_track(ts)")
        conn.execute("CREATE INDEX IF NOT EXISTS ix_air_track_cs ON air_track(callsign, ts)")
        conn.commit()
        _ready = True
    return conn


def classify(ident: str, kind: str | None = None) -> tuple[str, str]:
    """('e49ec9', 'icao24') or ('TAM3695', 'callsign'). Six hex digits mean an ICAO address unless the
    kind says otherwise; prefixes HEX:/ICAO: and CS: force the kind when typed."""
    s = re.sub(r"\s+", "", str(ident or "")).upper()
    m = re.match(r"^(HEX|ICAO|ICAO24|CS|CALLSIGN):(.*)$", s)
    if m:
        kind, s = ("callsign" if m.group(1) in ("CS", "CALLSIGN") else "icao24"), m.group(2)
    if kind not in (None, "", "icao24", "callsign"):
        raise ValueError("kind = icao24 | callsign")
    if kind == "icao24" or (not kind and re.fullmatch(r"[0-9A-F]{6}", s)):
        if not re.fullmatch(r"[0-9A-F]{6}", s):
            raise ValueError("ICAO24 = 6 dígitos hexadecimais, ex.: E49EC9 / ICAO24 = 6 hexadecimal digits, e.g. E49EC9")
        return s.lower(), "icao24"
    if not re.fullmatch(r"[A-Z0-9]{2,8}", s):
        raise ValueError("indicativo (callsign) = 2 a 8 letras/dígitos, ex.: TAM3695 / callsign = 2 to 8 letters/digits, e.g. TAM3695")
    return s, "callsign"


def _watch_index() -> tuple[frozenset, frozenset]:
    if _watch_cache["idx"] is None:
        rows = _db().execute("SELECT ident, kind FROM air_watch").fetchall()
        _watch_cache["idx"] = (frozenset(r["ident"] for r in rows if r["kind"] == "icao24"),
                               frozenset(r["ident"] for r in rows if r["kind"] == "callsign"))
    return _watch_cache["idx"]


def _matches(r: dict, idx) -> bool:
    return r["icao24"] in idx[0] or (r.get("callsign") or "") in idx[1]


def _record(recs: list[dict], source: str) -> int:
    """Append positions of watched aircraft (observed time, >= TRAIL_SPACING apart); prune old points."""
    idx = _watch_index()
    if not idx[0] and not idx[1]:
        return 0
    conn = _db()
    rows = []
    for r in recs:
        if r.get("lat") is None or not r.get("pos_time") or not _matches(r, idx):
            continue
        ic = r["icao24"]
        if ic not in _last_ts:
            last = conn.execute("SELECT MAX(ts) AS t FROM air_track WHERE icao24=?", (ic,)).fetchone()["t"]
            _last_ts[ic] = last or 0
        if r["pos_time"] - _last_ts[ic] < TRAIL_SPACING:
            continue
        _last_ts[ic] = r["pos_time"]
        alt = r.get("alt_baro_m") if r.get("alt_baro_m") is not None else r.get("alt_geom_m")
        rows.append((ic, r["pos_time"], r.get("callsign"), r["lat"], r["lon"], alt, r.get("gs_ms"), r.get("track"),
                     1 if r.get("on_ground") else 0, source))
    if rows:
        conn.executemany("INSERT OR IGNORE INTO air_track VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
    if time.time() - _last_prune[0] > 600:
        conn.execute("DELETE FROM air_track WHERE ts < ?", (time.time() - TRAIL_HOURS * 3600,))
        _last_prune[0] = time.time()
    conn.commit()
    return len(rows)


def watch_list(q: dict | None = None) -> dict:
    """GET /api/air/watch: watched identities with their latest recorded point."""
    conn = _db()
    items = []
    for w in conn.execute("SELECT * FROM air_watch ORDER BY added_at").fetchall():
        col = "icao24" if w["kind"] == "icao24" else "callsign"
        last = conn.execute(f"SELECT * FROM air_track WHERE {col}=? ORDER BY ts DESC LIMIT 1", (w["ident"],)).fetchone()
        n = conn.execute(f"SELECT COUNT(*) AS n FROM air_track WHERE {col}=?", (w["ident"],)).fetchone()["n"]
        items.append({**dict(w), "points": n, "last": dict(last) if last else None,
                      "last_seen": datetime.fromtimestamp(last["ts"], timezone.utc).isoformat(timespec="seconds") if last else None})
    return {"items": items, "trail_hours": TRAIL_HOURS, "poller": dict(_poller), "max": MAX_WATCH}


def watch_edit(body: dict) -> dict:
    """POST /api/air/watch {ident, kind?, label?, remove?}"""
    ident, kind = classify(body.get("ident"), body.get("kind"))
    conn = _db()
    if body.get("remove"):
        conn.execute("DELETE FROM air_watch WHERE ident=?", (ident,))
        _watch_cache["idx"] = None
        icaos, calls = _watch_index()
        # Trails exist only for watched aircraft: drop points nothing on the list still matches.
        keep, params = [], []
        if icaos:
            keep.append(f"icao24 IN ({','.join('?' * len(icaos))})")
            params += sorted(icaos)
        if calls:
            keep.append(f"coalesce(callsign, '') IN ({','.join('?' * len(calls))})")
            params += sorted(calls)
        conn.execute(f"DELETE FROM air_track WHERE NOT ({' OR '.join(keep) or '0'})", params)
        _last_ts.clear()
    else:
        n = conn.execute("SELECT COUNT(*) AS n FROM air_watch").fetchone()["n"]
        exists = conn.execute("SELECT 1 FROM air_watch WHERE ident=?", (ident,)).fetchone()
        if n >= MAX_WATCH and not exists:
            raise ValueError(f"lista cheia ({MAX_WATCH}) / list full ({MAX_WATCH})")
        label = str(body.get("label") or "").strip()[:60] or None
        conn.execute("INSERT OR REPLACE INTO air_watch VALUES (?,?,?,coalesce((SELECT added_at FROM air_watch WHERE ident=?),?))",
                     (ident, kind, label, ident, now_iso()))
    conn.commit()
    _watch_cache["idx"] = None
    return watch_list()


def trail(q: dict, icao24: str) -> dict:
    """GET /api/air/trail/<icao24>?hours=N: recorded points, split into segments at gaps > 10 min
    (and at antimeridian jumps) so the map never draws an invented straight line across a gap."""
    ic = icao24.lower()
    try:
        hours = min(max(float(q.get("hours") or TRAIL_HOURS), 0.1), TRAIL_HOURS)
    except ValueError:
        raise ValueError("hours deve ser um número / hours must be a number") from None
    pts = [dict(r) for r in _db().execute(
        "SELECT ts, lat, lon, alt_m, gs_ms, track, on_ground, callsign, source FROM air_track "
        "WHERE icao24=? AND ts >= ? ORDER BY ts", (ic, time.time() - hours * 3600)).fetchall()]
    segments: list[list[list[float]]] = []
    prev = None
    for p in pts:
        if prev is None or p["ts"] - prev["ts"] > TRAIL_GAP or abs(p["lon"] - prev["lon"]) > 180:
            segments.append([])
        segments[-1].append([p["lat"], p["lon"]])
        prev = p
    idx = _watch_index()
    return {"icao24": ic, "hours": hours, "points": pts, "segments": segments, "gap_s": TRAIL_GAP,
            "watched": ic in idx[0] or bool(pts and pts[-1].get("callsign") in idx[1]),
            "source": "histórico local (só aeronaves vigiadas)"}


# ------------------------------------------------------------------ background watchlist poller

_poller = {"running": False, "provider": adsblol.SOURCE, "last_run": None, "last_result": None, "last_error": None,
           "next_run": None, "interval_s": None}


def _poller_interval(reqs: int) -> float:
    st = _bstate("adsblol")
    share = max(1, int(_limit("adsblol", st) * POLLER_SHARE))
    return max(POLLER_MIN, 86400 * max(1, reqs) / share)


def poll_watch_once() -> dict:
    """One poller cycle: one adsb.lol request for all watched hex codes, one for all callsigns."""
    icaos, calls = _watch_index()
    if not icaos and not calls:
        return {"skipped": "lista vazia"}
    st = _bstate("adsblol")
    now = time.time()
    if (st.get("blocked_until") or 0) > now:
        return {"skipped": "fonte em pausa (limite/erro)"}
    reqs = (1 if icaos else 0) + (1 if calls else 0)
    if st.get("poller_used", 0) + reqs > int(_limit("adsblol", st) * POLLER_SHARE) or _remaining("adsblol", st) < reqs:
        return {"skipped": "cota diária do monitor esgotada"}
    recs: list[dict] = []
    for fn, ids in ((adsblol.by_hex, sorted(icaos)), (adsblol.by_callsign, sorted(calls))):
        if not ids:
            continue
        try:
            got, hdrs, _ = fn(ids)
        except SourceError as e:
            _on_error("adsblol", e, poller=True)
            raise
        _spend("adsblol", 1, hdrs, poller=True)
        recs += got
    n = _record(recs, adsblol.SOURCE)
    return {"seen": sum(1 for r in recs if r.get("lat") is not None), "recorded": n, "requests": reqs}


def start_poller() -> None:
    """Background trail collection for the watchlist (idempotent; no-op in fixtures mode)."""
    if config.MODE == "fixtures" or _poller["running"]:
        return
    _poller["running"] = True

    def loop():
        time.sleep(30)
        while True:
            icaos, calls = _watch_index()
            reqs = (1 if icaos else 0) + (1 if calls else 0)
            try:
                if reqs:
                    _poller.update(last_run=now_iso(), last_result=poll_watch_once(), last_error=None)
            except SourceError as e:
                _poller["last_error"] = str(e)
            except Exception as e:  # keep the thread alive; the status endpoint shows the failure
                _poller["last_error"] = f"{type(e).__name__}: {e}"
            wait = _poller_interval(reqs) if reqs else 60
            _poller.update(interval_s=round(wait) if reqs else None,
                           next_run=datetime.fromtimestamp(time.time() + wait, timezone.utc).isoformat(timespec="seconds") if reqs else None)
            time.sleep(wait)

    threading.Thread(target=loop, daemon=True, name="air-watch-poller").start()


def status(q: dict | None = None) -> dict:
    """GET /api/air/status: budgets, poller and trail storage."""
    now = time.time()
    provs = {}
    for p, meta in PROVIDERS.items():
        st = _bstate(p)
        provs[p] = {"source": meta["label"], "licence": meta["licence"], "url": meta["url"],
                    "auth": "public" if p == "adsblol" else opensky.auth_mode(),
                    "enabled": p == "adsblol" or bool(opensky.permission()), "budget": _budget_view(p, st, 1, now)}
    n = _db().execute("SELECT COUNT(*) AS n FROM air_track").fetchone()["n"]
    return {"providers": provs, "poller": dict(_poller), "watch": sum(len(x) for x in _watch_index()),
            "trail_hours": TRAIL_HOURS, "trail_points": n, "mode": config.MODE}


ROUTES_GET = [
    (r"^/api/air/aircraft$", region),
    (r"^/api/air/watch$", watch_list),
    (r"^/api/air/trail/([0-9A-Fa-f]{6})$", trail),
    (r"^/api/air/status$", status),
]
ROUTES_POST = [(r"^/api/air/watch$", watch_edit)]
