"""Push producers (PL-3): loops that run only while someone follows their topics, and publish into pushhub.HUB.

  sys:clock     the worker's clock once a second ({"ts": epoch ms, "n": counter}): a liveness and latency probe for
                the push path itself (docs/push.md), costs nothing when nobody follows it.
  quote:<id>    the running quote of one security, a row of GET /api/quotes (quotes.row: the same price path, the
                same ROW_TTL memo and the same net.py throttles). One loop for all followed ids, every QUOTES_S seconds
                (PERSONALBB_PUSH_QUOTES_S, default 15 — the UI's poll period), and at once for an id that was just
                followed. Through the memo an id reaches its provider at most once per ROW_TTL whatever the number of
                windows, panels or push connections; with nobody following, the loop and its threads do not exist.

A new streaming source (MetaTrader 5, a paid feed) is one more family: register it with HUB.register(family,
on_change) and publish from its own reader thread; OnDemand is for sources that must be polled.
"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import admission
from .pushhub import HUB, Hub, Refused

QUOTES_S = 15.0
QUOTE_MAX_IDS = 200      # followed quote ids refreshed per round (more are refreshed only when first followed)
QUOTE_POOL = 4           # rows fetched in parallel (h_quotes uses 6 for one request)


class OnDemand:
    """A polling loop for one topic family, alive only while the family has followers. `round_fn(topics)` publishes
    the given topics; it is called for every followed topic each `cadence` seconds and, between rounds, for topics
    that were just followed. The thread (named push-<family>) ends when the last follower leaves."""

    def __init__(self, hub: Hub, family: str, round_fn, cadence: float, on_exit=None, doc: str = ""):
        self.hub, self.family, self.round_fn, self.cadence, self.on_exit = hub, family, round_fn, cadence, on_exit
        self._lock = threading.Lock()
        self._kick = threading.Event()
        self._thread: threading.Thread | None = None
        self._stopping = False
        self.rounds = self.published = self.errors = 0
        self.last_round_ms: float | None = None
        hub.register(family, self.on_change, doc)

    def on_change(self, _family: str = "") -> None:
        with self._lock:
            if self._stopping:
                return
            if self._thread is None and self.hub.wanted(self.family):
                self._thread = threading.Thread(target=self._loop, name=f"push-{self.family}", daemon=True)
                self._thread.start()
        self._kick.set()

    def stop(self, timeout: float = 5.0) -> None:
        with self._lock:
            self._stopping = True
            t = self._thread
        self._kick.set()
        if t is not None and t is not threading.current_thread():
            t.join(timeout)

    @property
    def running(self) -> bool:
        return self._thread is not None

    def _loop(self) -> None:
        served: set[str] = set()
        next_round = 0.0
        try:
            while True:
                with self._lock:
                    topics = [] if self._stopping else self.hub.wanted(self.family)
                    if not topics:
                        self._thread = None
                        return
                now = time.monotonic()
                served &= set(topics)
                full = now >= next_round
                due = topics if full else [t for t in topics if t not in served]
                if due:
                    t0 = time.monotonic()
                    try:
                        self.published += self.round_fn(due) or 0
                    except Exception:  # noqa: BLE001 — a failing round is retried at the next one
                        self.errors += 1
                        import traceback
                        traceback.print_exc()
                    self.last_round_ms = round((time.monotonic() - t0) * 1000, 1)
                    served.update(due)
                    if full:
                        self.rounds += 1
                        next_round = time.monotonic() + self.cadence
                self._kick.clear()
                self._kick.wait(max(0.01, next_round - time.monotonic()))
        finally:
            if self.on_exit is not None:
                self.on_exit()

    def snapshot(self) -> dict:
        return {"running": self.running, "cadence_s": self.cadence, "followed": len(self.hub.wanted(self.family)),
                "rounds": self.rounds, "published": self.published, "errors": self.errors,
                "last_round_ms": self.last_round_ms}


# ---------------------------------------------------------------- sys:clock

def _clock_round(hub: Hub):
    n = [0]

    def round_fn(topics):
        if "sys:clock" not in topics:
            return 0
        n[0] += 1
        hub.publish("sys:clock", {"ts": round(time.time() * 1000), "n": n[0]})
        return 1
    return round_fn


# ---------------------------------------------------------------- quote:<id>

def _quote_round(hub: Hub, fetch=None):
    def round_fn(topics):
        from . import quotes
        get = fetch or quotes.row
        ids = []
        for t in topics[:QUOTE_MAX_IDS]:
            sid = t.split(":", 1)[1] if ":" in t else ""
            if sid and quotes.ID_RE.match(sid) and sid == sid.upper():
                ids.append(sid)
            else:
                try:
                    hub.publish(t, {"id": sid, "error": "id inválido / invalid id"}, replace=True)
                except Refused:
                    pass
        if not ids:
            return 0

        def one(sid):
            with admission.use_token(admission.NEVER):
                try:
                    return sid, get(sid)
                except Exception as e:  # noqa: BLE001 — quotes.row reports most failures in the row itself
                    return sid, {"id": sid, "error": str(e)}
        if len(ids) == 1:
            rows = [one(ids[0])]
        else:
            with ThreadPoolExecutor(max_workers=min(QUOTE_POOL, len(ids)), thread_name_prefix="push-quote") as pool:
                rows = list(pool.map(one, ids))
        n = 0
        for sid, row in rows:
            try:
                if hub.publish(f"quote:{sid}", dict(row or {}), replace=True) is not None:
                    n += 1
            except Refused:
                pass
        return n
    return round_fn


def _close_store():
    from . import store
    store.close()


PRODUCERS: dict[str, OnDemand] = {}


def install(hub: Hub = HUB, quote_fetch=None) -> dict[str, OnDemand]:
    """Register the built-in families on `hub` (pushserver does it for HUB at import; tests pass their own hub)."""
    out = {
        "sys": OnDemand(hub, "sys", _clock_round(hub), 1.0, doc="sys:clock — the worker's clock every second"),
        "quote": OnDemand(hub, "quote", _quote_round(hub, quote_fetch),
                          admission.env_float("PERSONALBB_PUSH_QUOTES_S", QUOTES_S, 2.0, 600.0),
                          on_exit=_close_store, doc="quote:<id> — a row of /api/quotes"),
    }
    if hub is HUB:
        PRODUCERS.update(out)
    return out

