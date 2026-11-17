"""SHIP: live AIS vessel positions around Brazilian ports (AISStream, free API key).

One collector thread owns one WebSocket (AISStream allows 3 per account/IP; we
use one) subscribed to the port boxes below plus up to two map views panels
asked for recently. It starts when a SHIP panel asks for data and closes after
IDLE_STOP seconds without requests: no consumer, no connection. Reconnects use
exponential backoff with jitter; AISStream does not replay missed messages, so
gaps stay gaps.

Latest positions and merged static data live in a bounded in-memory cache
(MAX_VESSELS, expiring after EXPIRE_S without a position); recent trails are
in memory too (one point a minute while moving, at most TRAIL_POINTS), so they
cover only the time the collector has been running and vanish on restart.
Nothing is written to disk.

What this is not: AIS is self-reported and heard by volunteer terrestrial
receivers, so coverage thins offshore and between receivers; positions are
observations, destinations/ETAs are what the crew typed, and there is no
cargo, manifest or berth data.
"""

import json
import math
import random
import socket
import threading
import time
from collections import deque
from datetime import datetime, timezone

from . import config, secrets
from .net import SourceError, now_iso
from .sources import aisstream
from .sources.aisstream import WebSocketClosed

PORTS = {
    "SANTOS": {"name": "Santos", "bbox": (-24.20, -46.55, -23.85, -46.05)},
    "PARANAGUA": {"name": "Paranaguá", "bbox": (-25.70, -48.70, -25.35, -48.10)},
    "SEPETIBA": {"name": "Itaguaí / Sepetiba", "bbox": (-23.15, -44.20, -22.85, -43.70)},
    "TUBARAO": {"name": "Tubarão / Vitória", "bbox": (-20.45, -40.40, -20.10, -39.95)},
}
DEFAULT_PORT = "SANTOS"
MAX_VIEW_SPAN = 6.0      # degrees per side; larger map views are served from cache but not subscribed
MAX_VIEWS = 2
VIEW_TTL = 120
SNAP = 0.5
IDLE_STOP = 300
MAX_VESSELS = 3000
EXPIRE_S = 2 * 3600
TRAIL_POINTS = 240
TRAIL_SPACING = 60
TRAIL_KEEPALIVE = 900
TRAIL_GAP = 1800
RESUB_MIN = 5
RECV_TIMEOUT = 5
PING_AFTER = 30
DEAD_AFTER = 120
NOTE = ("Posições AIS observadas por receptores terrestres voluntários (AISStream): cobertura parcial, menor ao largo; "
        "destino e ETA são informados pela tripulação. Não há dados de carga nem manifesto.")

# Maritime Identification Digits (first 3 digits of a ship MMSI) -> flag state. Only well-known MIDs.
_MID = {}
for _codes, _flag in [
    ((209, 210, 212), "Cyprus"), ((211, 218), "Germany"), ((219, 220), "Denmark"), ((224, 225), "Spain"),
    ((226, 227, 228), "France"), ((215, 229, 248, 249, 256), "Malta"), ((230,), "Finland"),
    ((232, 233, 234, 235), "United Kingdom"), ((236,), "Gibraltar"), ((237, 239, 240, 241), "Greece"),
    ((244, 245, 246), "Netherlands"), ((247,), "Italy"), ((255, 263), "Portugal"), ((257, 258, 259), "Norway"),
    ((265, 266), "Sweden"), ((271,), "Turkey"), ((273,), "Russia"), ((303, 338, 366, 367, 368, 369), "United States"),
    ((308, 309, 311), "Bahamas"), ((316,), "Canada"), ((345,), "Mexico"),
    ((351, 352, 353, 354, 355, 356, 357, 370, 371, 372, 373, 374), "Panama"), ((412, 413, 414), "China"),
    ((416,), "Taiwan"), ((419,), "India"), ((431, 432), "Japan"), ((440, 441), "South Korea"), ((477,), "Hong Kong"),
    ((525,), "Indonesia"), ((533,), "Malaysia"), ((538,), "Marshall Islands"), ((548,), "Philippines"),
    ((563, 564, 565, 566), "Singapore"), ((636, 637), "Liberia"), ((701,), "Argentina"), ((710,), "Brazil"),
    ((720,), "Bolivia"), ((725,), "Chile"), ((730,), "Colombia"), ((735,), "Ecuador"), ((755,), "Paraguay"),
    ((760,), "Peru"), ((770,), "Uruguay"), ((775,), "Venezuela")]:
    for _c in _codes:
        _MID[_c] = _flag


def flag_of(mmsi: int) -> str | None:
    s = str(mmsi)
    return _MID.get(int(s[:3])) if len(s) == 9 and s[0] in "234567" else None


def type_group(code) -> str | None:
    """AIS ship-and-cargo type code -> broad group (UI translates)."""
    if not isinstance(code, int) or code <= 0:
        return None
    if 20 <= code <= 29:
        return "wig"
    if code == 30:
        return "fishing"
    if code in (31, 32, 52):
        return "tug"
    if code in (33,):
        return "dredging"
    if code == 35:
        return "military"
    if code in (36, 37):
        return "pleasure"
    if 40 <= code <= 49:
        return "hsc"
    if code in (50, 51, 53, 54, 55, 58):
        return "service"
    if 60 <= code <= 69:
        return "passenger"
    if 70 <= code <= 79:
        return "cargo"
    if 80 <= code <= 89:
        return "tanker"
    return "other"


# ------------------------------------------------------------------ state

_lock = threading.Lock()
_start_lock = threading.Lock()
_vessels: dict[int, dict] = {}
_trails: dict[int, deque] = {}
_views: dict[tuple, float] = {}
_state = {"thread": None, "connected": False, "since": None, "compressed": False, "connects": 0, "reconnects": 0,
          "messages": 0, "positions": 0, "statics": 0, "invalid": 0, "out_of_order": 0, "dropped": 0,
          "last_msg": None, "last_error": None, "key_problem": False, "boxes": [], "last_request": 0.0,
          "next_retry": None}
_stop = threading.Event()


def _snap_view(s, w, n, e) -> tuple:
    return (math.floor(s / SNAP) * SNAP, math.floor(w / SNAP) * SNAP, math.ceil(n / SNAP) * SNAP, math.ceil(e / SNAP) * SNAP)


def _contains(outer, inner) -> bool:
    return outer[0] <= inner[0] and outer[1] <= inner[1] and outer[2] >= inner[2] and outer[3] >= inner[3]


def _desired_boxes() -> list[tuple]:
    """Port boxes plus recent panel views not already inside a port box (most recent first, at most MAX_VIEWS)."""
    now = time.time()
    with _lock:
        for k in [k for k, t in _views.items() if now - t > VIEW_TTL]:
            _views.pop(k, None)
        views = sorted(_views, key=lambda k: -_views[k])[:MAX_VIEWS]
    ports = [p["bbox"] for p in PORTS.values()]
    return ports + sorted(v for v in views if not any(_contains(p, v) for p in ports))


def _note_view(bbox) -> None:
    """Remember a panel's map view so the collector subscribes it (unless a port box already covers it)."""
    s, w, n, e = bbox
    if any(_contains(p["bbox"], bbox) for p in PORTS.values()):
        return
    if n - s <= MAX_VIEW_SPAN and e - w <= MAX_VIEW_SPAN:
        with _lock:
            _views[_snap_view(*bbox)] = time.time()


# ------------------------------------------------------------------ ingestion

def _moved(a: tuple, lat: float, lon: float) -> bool:
    return abs(a[1] - lat) > 0.0003 or abs(a[2] - lon) > 0.0003  # ~30 m


def ingest(data: bytes, now: float, key: str = "") -> None:
    """Decode one message and merge it into the cache (positions and static parts kept separately)."""
    try:
        msg = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        _state["invalid"] += 1
        return
    if isinstance(msg, dict) and (msg.get("error") or msg.get("Error")):
        text = str(msg.get("error") or msg.get("Error"))[:200]
        _state["last_error"] = text.replace(key, "***") if key else text
        if "key" in text.lower():
            _state["key_problem"] = True
        return
    rec = aisstream.normalize(msg, now)
    _state["messages"] += 1
    if not rec:
        return
    if rec["kind"] == "invalid_position":
        _state["invalid"] += 1
        return
    mmsi = rec["mmsi"]
    with _lock:
        v = _vessels.get(mmsi)
        if v is None:
            if len(_vessels) >= MAX_VESSELS:
                oldest = min(_vessels, key=lambda m: _vessels[m]["last_msg"])
                _vessels.pop(oldest, None)
                _trails.pop(oldest, None)
                _state["dropped"] += 1
            v = _vessels[mmsi] = {"mmsi": mmsi, "first_seen": now, "flag": flag_of(mmsi)}
        v["last_msg"] = now
        if rec.get("meta_name"):
            v["meta_name"] = rec["meta_name"]
        if rec["kind"] == "position":
            if v.get("t") and rec["t"] < v["t"]:
                _state["out_of_order"] += 1  # older than what we have: keep it out of the latest position
            else:
                for k in ("lat", "lon", "sog_kn", "cog", "heading", "nav_status", "class", "t", "t_source", "received"):
                    v[k] = rec[k]
                tr = _trails.setdefault(mmsi, deque(maxlen=TRAIL_POINTS))
                last = tr[-1] if tr else None
                if not last or (rec["t"] - last[0] >= TRAIL_SPACING and _moved(last, rec["lat"], rec["lon"])) \
                        or rec["t"] - last[0] >= TRAIL_KEEPALIVE:
                    tr.append((rec["t"], rec["lat"], rec["lon"], rec["sog_kn"]))
            _state["positions"] += 1
        else:
            _state["statics"] += 1
        static = rec.get("static") or {}
        if static:
            v.update(static)  # only fields actually present in this report (parts A/B merge independently)
            v["static_at"] = now
        _state["last_msg"] = now


# ------------------------------------------------------------------ collector

def _run() -> None:
    backoff = 1.0
    while not _stop.is_set():
        if time.time() - _state["last_request"] > IDLE_STOP:
            break
        key = secrets.get(aisstream.SECRET)
        if not key:
            _state["last_error"] = "AISSTREAM_API_KEY não definido"
            break
        boxes = _desired_boxes()
        ws = None
        t0, got = time.time(), False
        try:
            ws = aisstream.connect(key, boxes)
            ws.sock.settimeout(RECV_TIMEOUT)
            _state.update(connected=True, since=now_iso(), compressed=ws.compressed, boxes=boxes, next_retry=None,
                          connects=_state["connects"] + 1)
            last_sub, last_frame, last_ping = time.time(), time.time(), 0.0
            while not _stop.is_set():
                now = time.time()
                if now - _state["last_request"] > IDLE_STOP:
                    _state["last_error"] = None
                    return
                want = _desired_boxes()
                if want != _state["boxes"] and now - last_sub >= RESUB_MIN:  # protocol limit: 1 update/s
                    ws.send_text(json.dumps(aisstream.subscription(key, want)))
                    _state["boxes"], last_sub = want, now
                try:
                    _, data = ws.recv()
                except (socket.timeout, TimeoutError):
                    if now - last_frame > DEAD_AFTER:
                        raise WebSocketClosed(None, f"sem dados há {DEAD_AFTER} s / no data for {DEAD_AFTER} s") from None
                    if now - last_frame > PING_AFTER and now - last_ping > PING_AFTER:
                        ws.ping(b"pbb")
                        last_ping = now
                    continue
                last_frame = time.time()
                ingest(data, last_frame, key)
                got, backoff = True, 1.0
                _state["key_problem"] = False
        except (SourceError, WebSocketClosed, OSError, ValueError) as e:
            msg = str(e).replace(key, "***")
            if not got and time.time() - t0 < 10:
                # AISStream drops the connection right after a subscription it rejects (bad key, bad box).
                _state["key_problem"] = True
                msg = f"conexão encerrada logo após a inscrição — verifique AISSTREAM_API_KEY ({msg}) / connection closed right after subscribing — check AISSTREAM_API_KEY ({msg})"
                backoff = max(backoff, 30.0)
            _state["last_error"] = msg
        except Exception as e:  # never let a parsing bug kill the collector silently
            _state["last_error"] = f"{type(e).__name__}: {e}".replace(key, "***")
        finally:
            if ws:
                ws.close()
            _state["connected"] = False
        if _stop.is_set():
            break
        _state["reconnects"] += 1
        wait = min(backoff, 300) * (0.75 + random.random() / 2)
        _state["next_retry"] = datetime.fromtimestamp(time.time() + wait, timezone.utc).isoformat(timespec="seconds")
        if _stop.wait(wait):
            break
        backoff = min(backoff * 2, 300)


def _ensure_running() -> None:
    if config.MODE == "fixtures":
        return
    with _start_lock:
        t = _state["thread"]
        if t is not None and t.is_alive():
            return
        _stop.clear()
        t = threading.Thread(target=_run, daemon=True, name="ais-collector")
        _state["thread"] = t
        t.start()


def stop() -> None:
    """Close the stream (tests, shutdown). The next SHIP request starts it again."""
    _stop.set()
    t = _state["thread"]
    if t is not None and t.is_alive():
        t.join(timeout=10)
    _state["thread"] = None


# ------------------------------------------------------------------ read side / routes

def _parse_bbox(s: str | None) -> tuple:
    if not s:
        return PORTS[DEFAULT_PORT]["bbox"]
    if s.upper() in PORTS:
        return PORTS[s.upper()]["bbox"]
    try:
        south, west, north, east = (float(x) for x in s.split(","))
    except ValueError:
        raise ValueError("bbox = sul,oeste,norte,leste em graus decimais (ou SANTOS, PARANAGUA, SEPETIBA, TUBARAO) / bbox = south,west,north,east in decimal degrees (or SANTOS, PARANAGUA, SEPETIBA, TUBARAO)") from None
    if not (-90 <= south < north <= 90 and -180 <= west < east <= 180):
        raise ValueError("bbox inválido (sul < norte, oeste < leste) / invalid bbox (south < north, west < east)")
    return south, west, north, east


def _expire(now: float) -> None:
    for m in [m for m, v in _vessels.items() if now - (v.get("received") or v["first_seen"]) > EXPIRE_S]:
        _vessels.pop(m, None)
        _trails.pop(m, None)


def _public(v: dict, now: float) -> dict:
    out = {k: v.get(k) for k in ("mmsi", "lat", "lon", "sog_kn", "cog", "heading", "nav_status", "class", "imo",
                                  "callsign", "type", "length", "beam", "draught", "destination", "eta", "flag", "t_source")}
    out["name"] = v.get("name") or v.get("meta_name")
    out["type_group"] = type_group(v.get("type"))
    out["observed_at"] = datetime.fromtimestamp(v["t"], timezone.utc).isoformat(timespec="seconds") if v.get("t") else None
    # Age on our receipt clock plus the feed's own delay (clamped: a skewed local clock must not make it negative).
    out["age_s"] = round(now - v["received"] + max(0.0, v["received"] - v["t"])) if v.get("received") else None
    out["static"] = bool(v.get("static_at"))
    return out


def _status_view(now: float) -> dict:
    s = _state
    t = s["thread"]
    return {"running": bool(t is not None and t.is_alive()), "connected": s["connected"], "since": s["since"],
            "compressed": s["compressed"], "connects": s["connects"], "reconnects": s["reconnects"],
            "messages": s["messages"], "positions": s["positions"], "statics": s["statics"], "invalid": s["invalid"],
            "out_of_order": s["out_of_order"], "dropped": s["dropped"],
            "last_msg_age_s": round(now - s["last_msg"]) if s["last_msg"] else None,
            "last_error": s["last_error"], "key_problem": s["key_problem"], "next_retry": s["next_retry"],
            "boxes": [list(b) for b in s["boxes"]], "tracked": len(_vessels), "idle_stop_s": IDLE_STOP}


def _ports() -> list[dict]:
    return [{"id": k, "name": p["name"], "bbox": list(p["bbox"])} for k, p in PORTS.items()]


def vessels(q: dict) -> dict:
    """GET /api/ship/vessels?bbox=s,w,n,e|SANTOS: latest positions inside the box + collector status."""
    bbox = _parse_bbox(q.get("bbox"))
    now = time.time()
    _state["last_request"] = now
    base = {"source": aisstream.SOURCE, "bbox": list(bbox), "ports": _ports(), "note": NOTE, "fetched_at": now_iso()}
    if config.MODE == "fixtures":
        return {**base, "offline": True, "vessels": [], "count": 0}
    if not secrets.get(aisstream.SECRET):
        return {**base, "key_required": True, "secret": aisstream.SECRET, "signup": "https://aisstream.io/authenticate",
                "vessels": [], "count": 0}
    _note_view(bbox)
    _ensure_running()
    s, w, n, e = bbox
    with _lock:
        _expire(now)
        rows = [_public(v, now) for v in _vessels.values()
                if v.get("lat") is not None and s <= v["lat"] <= n and w <= v["lon"] <= e]
        no_pos = sum(1 for v in _vessels.values() if v.get("lat") is None)
    subscribed = any(_contains(b, bbox) for b in _desired_boxes())
    return {**base, "vessels": rows, "count": len(rows), "no_position": no_pos, "subscribed": subscribed,
            "status": _status_view(now)}


def vessel(q: dict, mmsi: str) -> dict:
    """GET /api/ship/vessel/<mmsi>: details plus the in-memory trail, split at gaps > 30 min."""
    m = int(mmsi)
    now = time.time()
    _state["last_request"] = now
    with _lock:
        v = _vessels.get(m)
        if not v:
            raise LookupError(f"MMSI {m} não está no cache (sem mensagem recente na área inscrita) / MMSI {m} is not in the cache (no recent message in the subscribed area)")
        out = _public(v, now)
        pts = list(_trails.get(m, ()))
    segments: list[list[list[float]]] = []
    prev = None
    for t, lat, lon, _ in pts:
        if prev is None or t - prev > TRAIL_GAP:
            segments.append([])
        segments[-1].append([lat, lon])
        prev = t
    return {**out, "first_seen": datetime.fromtimestamp(v["first_seen"], timezone.utc).isoformat(timespec="seconds"),
            "trail": [{"t": t, "lat": la, "lon": lo, "sog_kn": sg} for t, la, lo, sg in pts], "segments": segments,
            "trail_note": "trilha só do período em que o coletor esteve ligado (memória; some ao reiniciar)",
            "source": aisstream.SOURCE}


def status(q: dict | None = None) -> dict:
    """GET /api/ship/status"""
    return {**_status_view(time.time()), "key": bool(secrets.get(aisstream.SECRET)), "ports": _ports(), "mode": config.MODE}


ROUTES_GET = [
    (r"^/api/ship/vessels$", vessels),
    (r"^/api/ship/vessel/(\d{9})$", vessel),
    (r"^/api/ship/status$", status),
]
