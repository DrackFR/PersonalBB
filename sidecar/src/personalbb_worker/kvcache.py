"""Small JSON results cached in the sqlite kv table, with provenance.

`cached(key, ttl, fetch)` returns (data, ingested_at, stale). When the refresh fails and an older copy
exists, that copy is served with stale=True instead of failing the panel (same policy as net.cached_file).
Concurrent misses for one key share a single fetch, and uses are recorded in kv_access (touch) so cachegc
can drop large entries nobody has read for a month.
"""

import json
import sqlite3
import threading
import time

from . import store
from .net import SideWriter, SingleFlight, SourceError, now_iso

TOUCH_EVERY = 6 * 3600  # eviction works in days: one kv_access write per key every few hours is plenty
ACCESS_TABLE = "CREATE TABLE IF NOT EXISTS kv_access (k TEXT PRIMARY KEY, at REAL NOT NULL)"
_flights = SingleFlight()
_touched: dict[str, float] = {}  # key -> when its use was last queued for kv_access (this process)
_touch_lock = threading.Lock()
_access = SideWriter("INSERT INTO kv_access(k, at) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET at = max(at, excluded.at)",
                     additive=False, setup=ACCESS_TABLE)


def ensure_access_table(conn: sqlite3.Connection) -> None:
    conn.execute(ACCESS_TABLE)


def touch(key: str) -> None:
    """Record that a cache entry was used. Memory only (written in the background), so a cache hit never waits on
    the database. Call it for kv rows that are pure caches (rebuilt by their fetch), never for user state."""
    now = time.time()
    with _touch_lock:
        if now - _touched.get(key, 0.0) < TOUCH_EVERY:
            return
        _touched[key] = now
    _access.add(key, now)


def pending_touches() -> set[str]:
    """Keys used recently whose kv_access stamp is not written yet (cachegc keeps them)."""
    return set(_access.pending())


def forget(keys) -> None:
    """Drop in-process touch memory for evicted keys, so their next use is recorded again."""
    with _touch_lock:
        for k in keys:
            _touched.pop(k, None)


def _load(key: str) -> tuple[str | None, dict | None]:
    """(stored text, record); a row that is not a cache record counts as missing."""
    hit = store.kv_get(key)
    try:
        rec = json.loads(hit) if hit else None
    except ValueError:
        return None, None
    return (hit, rec) if isinstance(rec, dict) and "epoch" in rec else (None, None)


def peek(key: str) -> tuple[object, str, float] | None:
    """(data, ingested_at, age in seconds) of a stored entry, without fetching; None when nothing is stored."""
    _, rec = _load(key)
    if not rec:
        return None
    touch(key)
    return rec["data"], rec["ingested_at"], time.time() - rec["epoch"]


def cached(key: str, ttl: float, fetch):
    _, old = _load(key)
    if old and time.time() - old["epoch"] < ttl:
        touch(key)
        return old["data"], old["ingested_at"], False
    blob, stale = _flights.do(key, lambda: _refresh(key, ttl, fetch))
    rec = json.loads(blob)  # each caller gets its own copy, with the same shape (tuples → lists) as on hits
    return rec["data"], rec["ingested_at"], stale


def _refresh(key: str, ttl: float, fetch) -> tuple[str, bool]:
    """(record as stored, stale), for one caller per key at a time."""
    hit, old = _load(key)
    if old and time.time() - old["epoch"] < ttl:  # refreshed by the call this one waited behind
        return hit, False
    try:
        data = fetch()
    except SourceError:
        if old:
            return hit, True
        raise
    blob = json.dumps({"epoch": time.time(), "ingested_at": now_iso(), "data": data}, ensure_ascii=False)
    store.kv_set(key, blob)
    touch(key)
    return blob, False
