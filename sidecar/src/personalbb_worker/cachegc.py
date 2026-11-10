"""Cache housekeeping: keeps the raw download cache under config.RAW_CACHE_MAX_BYTES and drops big kv cache rows
nobody has read for a month. GET /api/cache/gc reports what a run would do, POST /api/cache/gc runs it, and a
background poller runs it once a day.

What a run may delete:
* DATA_DIR/raw/<source>/<file> with its .meta.json — written only by net.cached_file, so always downloadable
  again — least recently used first (the later of mtime and atime; cached_file marks every hit in atime) and
  only while the folder is over the limit. Never a file being downloaded, used in the last RECENT_USE seconds
  (a panel may be reading it) or still within the TTL it was fetched with (its caller would fetch it again).
* Leftovers: .part temp files older than PART_STALE (a writer that died) and .meta.json files without data.
* kv rows over KV_LARGE_BYTES unused for KV_IDLE_DAYS, among those whose use is recorded in kv_access
  (kvcache.cached and brapi.quote: pure caches — the big ones are the brapi histories behind macro:brapi:* and
  quant:series2:*, and brapi:<ticker>:<range>:v3 quotes), and brapi quotes stored under an older cache version.
  Cache rows written before uses were recorded (the kvcache record shape {epoch, ingested_at, data}, or a current
  brapi quote) are enrolled on the first run as used then, so they age out like the others. A row read straight
  from kv by a module that never calls kvcache.touch looks idle: its next miss refetches it, but a reader that
  only uses what is already there (no fetch of its own) should touch the key on every hit.

User data is out of reach: COTAHIST imports become price_bar rows (the uploaded file is not kept), and every
other kv row (settings, alerts, doc:<url> stamps, local histories) is never recorded in kv_access.
DATA_DIR/docs (documents opened in the viewer, <sha256>.<ext>, indexed by nse for full-text search) is reported
but never collected: a filing can change or vanish upstream (docviewer keeps first_sha256 to show that), so the
copy the user read is evidence, not a cache, and it does not count towards RAW_CACHE_MAX_BYTES.

VACUUM holds the database's write lock for its whole run, and every other writer gives up after store's 30 s busy
timeout. So it runs only when more than VACUUM_MIN_FREE bytes of free pages would be reclaimed, and
automatically (daily poller, plain POST) only while the database is at most VACUUM_AUTO_MAX_BYTES, which
rewrites in a few seconds. A bigger one is vacuumed only on request: POST /api/cache/gc {"vacuum": true}.
"""

import contextlib
import json
import sqlite3
import stat
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import config, kvcache, net, store
from .sources import brapi

DAY = 86400
RECENT_USE = 3600
PART_STALE = 6 * 3600
LEGACY_TTL = 7 * DAY  # files fetched before cached_file recorded the TTL it was called with
KV_IDLE_DAYS = 30
KV_LARGE_BYTES = 32 * 1024
VACUUM_MIN_FREE = 100 * 1024**2
VACUUM_AUTO_MAX_BYTES = 512 * 1024**2
# The kvcache record shape (epoch, ingested_at, data), for enrolling cache rows written before uses were recorded.
_CACHE_RECORD = ("json_valid(v) AND json_type(v, '$.epoch') IN ('integer', 'real') "
                 "AND json_type(v, '$.ingested_at') = 'text' AND json_type(v, '$.data') IS NOT NULL")
SAMPLE = 20  # items listed per category in a report
POLL_DELAY = 15 * 60  # first check after start-up, off the busy warm-up
POLL_CHECK = 3600
LAST_RUN_KEY = "cachegc:last_run"

_run_lock = threading.Lock()
_poll = {"on": False, "last_error": None}
_poll_lock = threading.Lock()


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="seconds")


# ------------------------------------------------------------------ raw files

@dataclass
class _File:
    path: Path
    size: int  # with its .meta.json
    used: float  # last use: the later of mtime and atime (epoch)
    sig: tuple  # (inode, mtime_ns, size) at scan time: a file that changed since is left alone
    meta: Path | None = None  # its .meta.json, deleted with it
    data: Path | None = None  # for a .meta.json without data: the data file that must still be missing


@dataclass
class _Scan:
    total: int = 0
    files: int = 0
    candidates: list = field(default_factory=list)
    leftovers: list = field(default_factory=list)
    protected: dict = field(default_factory=lambda: {"writing": 0, "recent": 0, "fresh": 0})
    by_source: dict = field(default_factory=dict)


def _sig(st) -> tuple:
    return st.st_ino, st.st_mtime_ns, st.st_size


def _used(st) -> float:
    return max(st.st_mtime, st.st_atime)


def _fresh(meta_path: Path, now: float) -> bool:
    meta = net.read_meta(meta_path)
    if not meta:
        return False
    ttl = meta.get("ttl")
    return now - meta["fetched_epoch"] < (ttl if isinstance(ttl, (int, float)) else LEGACY_TTL)


def _scan(now: float) -> _Scan:
    root = net.raw_root()
    stats = {}
    for p in root.rglob("*") if root.is_dir() else ():
        try:
            st = p.stat()
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode):
            stats[p] = st
    out = _Scan()
    for p, st in stats.items():
        out.total += st.st_size
        out.files += 1
        src = out.by_source.setdefault(p.relative_to(root).parts[0], {"files": 0, "bytes": 0})
        src["files"] += 1
        src["bytes"] += st.st_size
        if p.name.endswith(net.PART_SUFFIX):
            if now - st.st_mtime > PART_STALE:
                out.leftovers.append(_File(p, st.st_size, _used(st), _sig(st)))
            else:
                out.protected["writing"] += st.st_size
        elif p.name.endswith(net.META_SUFFIX):
            data = p.with_name(p.name[:-len(net.META_SUFFIX)])
            if data not in stats and not net.file_in_flight(data):
                out.leftovers.append(_File(p, st.st_size, _used(st), _sig(st), data=data))
        else:
            meta = p.with_name(p.name + net.META_SUFFIX)
            item = _File(p, st.st_size + (stats[meta].st_size if meta in stats else 0), _used(st), _sig(st),
                         meta if meta in stats else None)
            if net.file_in_flight(p):
                out.protected["writing"] += item.size
            elif now - item.used < RECENT_USE:
                out.protected["recent"] += item.size
            elif item.meta and _fresh(item.meta, now):
                out.protected["fresh"] += item.size
            else:
                out.candidates.append(item)
    return out


def _pick(scan: _Scan, limit: int) -> list[_File]:
    """Least recently used candidates until the cache (leftovers already gone) fits the limit."""
    excess = scan.total - sum(f.size for f in scan.leftovers) - limit
    picked = []
    for f in sorted(scan.candidates, key=lambda f: f.used):
        if excess <= 0:
            break
        picked.append(f)
        excess -= f.size
    return picked


def _delete(f: _File) -> bool:
    """Remove a file picked by a scan, unless it is being written, was used or replaced since, or is open
    (Windows refuses to delete an open file)."""
    if net.file_in_flight(f.path) or (f.data and (f.data.exists() or net.file_in_flight(f.data))):
        return False
    try:
        st = f.path.stat()
        if _sig(st) != f.sig or _used(st) > f.used:
            return False
        f.path.unlink()
    except OSError:
        return False
    if f.meta:
        with contextlib.suppress(OSError):
            f.meta.unlink()
    return True


def _summary(files: list[_File], root: Path) -> dict:
    return {"files": len(files), "bytes": sum(f.size for f in files),
            "sample": [{"path": f.path.relative_to(root).as_posix(), "bytes": f.size, "last_used": _iso(f.used)}
                       for f in files[:SAMPLE]]}


def _raw_report(scan: _Scan, evicted: list[_File], leftovers: list[_File], limit: int) -> dict:
    root = net.raw_root()
    freed = sum(f.size for f in evicted) + sum(f.size for f in leftovers)
    return {"root": str(root), "limit_bytes": limit, "total_bytes": scan.total, "files": scan.files,
            "over_limit": scan.total > limit, "evict": _summary(evicted, root), "leftovers": _summary(leftovers, root),
            "protected_bytes": scan.protected, "after_bytes": scan.total - freed,
            "still_over_limit": scan.total - freed > limit,
            "by_source": sorted(({"source": k, **v} for k, v in scan.by_source.items()), key=lambda r: -r["bytes"])}


def _docs_usage() -> dict:
    """Size of DATA_DIR/docs, for the report only (see the module docstring)."""
    root = config.DATA_DIR / "docs"
    sizes = [p.stat().st_size for p in root.iterdir() if p.is_file()] if root.is_dir() else []
    return {"root": str(root), "files": len(sizes), "bytes": sum(sizes), "collected": False}


# ------------------------------------------------------------------ kv rows and VACUUM

@contextlib.contextmanager
def _connect():
    """A connection of its own (autocommit), so the run's transaction and VACUUM never meet a caller's."""
    store.db()  # creates the schema when this is the first use of the database
    conn = store.connect(timeout=30, isolation_level=None)  # read-only when the schema is newer (C11)
    try:
        kvcache.ensure_access_table(conn)
        yield conn
    finally:
        conn.close()


def _untracked(conn: sqlite3.Connection) -> list[str]:
    """Large cache rows with no kv_access entry: written before uses were recorded."""
    rows = conn.execute(f"SELECT k, {_CACHE_RECORD} FROM kv WHERE length(CAST(v AS BLOB)) >= ? "
                        "AND NOT EXISTS (SELECT 1 FROM kv_access a WHERE a.k = kv.k)", (KV_LARGE_BYTES,))
    return [k for k, is_record in rows if is_record or brapi.is_cache_key(k)]


def _enroll(conn: sqlite3.Connection, keys: list[str], now: float) -> None:
    """Start the idle clock of untracked cache rows now: their real last use is unknown, so none is dropped
    before KV_IDLE_DAYS without a use."""
    if not keys:
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.executemany("INSERT OR IGNORE INTO kv_access(k, at) VALUES (?, ?)", [(k, now) for k in keys])
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def _kv_candidates(conn: sqlite3.Connection, cutoff: float) -> tuple[list, list]:
    """([(key, bytes, last use)] idle and large, [(key, bytes)] superseded brapi quotes). Keys with a use not yet
    written to kv_access are left out."""
    recent = kvcache.pending_touches()
    idle = [r for r in conn.execute("SELECT kv.k, length(CAST(kv.v AS BLOB)), a.at FROM kv_access a "
                                    "JOIN kv ON kv.k = a.k WHERE a.at < ? AND length(CAST(kv.v AS BLOB)) >= ? "
                                    "ORDER BY a.at", (cutoff, KV_LARGE_BYTES))
            if r[0] not in recent]
    old = [(k, n) for k, n in conn.execute("SELECT k, length(CAST(v AS BLOB)) FROM kv WHERE k LIKE 'brapi:%'")
           if brapi.is_superseded_key(k)]
    return idle, old


def _kv_evict(conn: sqlite3.Connection, idle: list, old: list, cutoff: float) -> tuple[list, list]:
    """Delete in one transaction; an idle row used since it was listed is kept. Returns what was deleted."""
    gone_idle, gone_old = [], []
    conn.execute("BEGIN IMMEDIATE")
    try:
        for row in idle:
            cur = conn.execute("DELETE FROM kv WHERE k = ? AND EXISTS (SELECT 1 FROM kv_access WHERE k = ? AND at < ?)",
                               (row[0], row[0], cutoff))
            if cur.rowcount:
                gone_idle.append(row)
        for row in old:
            if conn.execute("DELETE FROM kv WHERE k = ?", (row[0],)).rowcount:
                gone_old.append(row)
        conn.execute("DELETE FROM kv_access WHERE k NOT IN (SELECT k FROM kv)")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    kvcache.forget(r[0] for r in gone_idle)
    return gone_idle, gone_old


def _kv_report(idle: list, old: list, enrolled: int) -> dict:
    return {"idle_days": KV_IDLE_DAYS, "min_bytes": KV_LARGE_BYTES, "enrolled": enrolled,
            "idle": {"keys": len(idle), "bytes": sum(r[1] for r in idle),
                     "sample": [{"key": k, "bytes": n, "last_used": _iso(at)} for k, n, at in idle[:SAMPLE]]},
            "superseded": {"keys": len(old), "bytes": sum(r[1] for r in old),
                           "sample": [{"key": k, "bytes": n} for k, n in old[:SAMPLE]]}}


def _free_bytes(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA freelist_count").fetchone()[0] * conn.execute("PRAGMA page_size").fetchone()[0]


def _db_bytes() -> int:
    return sum(p.stat().st_size for p in (store._DB_PATH, Path(f"{store._DB_PATH}-wal")) if p.exists())


def _vacuum_plan(free: int, force: bool) -> dict:
    """Whether VACUUM should run (see the module docstring), with the numbers behind the decision."""
    size = _db_bytes()
    out = {"free_bytes": free, "min_free_bytes": VACUUM_MIN_FREE, "db_bytes": size,
           "auto_max_bytes": VACUUM_AUTO_MAX_BYTES, "run": False, "reason": None}
    if free <= VACUUM_MIN_FREE:
        out["reason"] = "pouco espaço livre a recuperar"
    elif size > VACUUM_AUTO_MAX_BYTES and not force:
        out["reason"] = "banco grande: rode com {\"vacuum\": true} quando o app estiver ocioso"
    else:
        out["run"] = True
    return out


def _vacuum(conn: sqlite3.Connection, force: bool) -> dict:
    plan_ = _vacuum_plan(_free_bytes(conn), force)
    out = {"ran": False, **{k: v for k, v in plan_.items() if k != "run"}}
    if not plan_["run"]:
        return out
    try:
        conn.execute("VACUUM")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # VACUUM goes through the WAL: hand the space back
    except sqlite3.OperationalError as e:  # another writer held the database: the next run tries again
        return {**out, "error": str(e)}
    return {**out, "ran": True, "db_bytes_after": _db_bytes()}


# ------------------------------------------------------------------ runs

def plan() -> dict:
    """What collect() would delete now (nothing is touched)."""
    now = time.time()
    limit = config.RAW_CACHE_MAX_BYTES
    scan = _scan(now)
    evict = _pick(scan, limit)
    with _connect() as conn:
        enroll = _untracked(conn)
        idle, old = _kv_candidates(conn, now - KV_IDLE_DAYS * DAY)
        free = _free_bytes(conn)
    kv_bytes = sum(r[1] for r in idle) + sum(r[1] for r in old)
    raw = _raw_report(scan, evict, scan.leftovers, limit)
    vacuum = _vacuum_plan(free + kv_bytes, force=False)
    return {"dry_run": True, "at": _iso(now), "raw": raw, "kv": _kv_report(idle, old, len(enroll)),
            "docs": _docs_usage(), "vacuum": {"would_run": vacuum.pop("run"), **vacuum},
            "freed_bytes": raw["total_bytes"] - raw["after_bytes"] + kv_bytes}


def collect(vacuum: bool = False) -> dict:
    """Run the GC now: every file is re-checked just before it is removed. One run at a time. vacuum=True runs
    VACUUM whatever the database's size (the user asked for it)."""
    with _run_lock:
        now = time.time()
        limit = config.RAW_CACHE_MAX_BYTES
        scan = _scan(now)
        evicted = [f for f in _pick(scan, limit) if _delete(f)]
        leftovers = [f for f in scan.leftovers if _delete(f)]
        cutoff = now - KV_IDLE_DAYS * DAY
        net.flush_side_writes()  # recent uses into kv_access first; any still pending are skipped below
        with _connect() as conn:
            enroll = _untracked(conn)
            _enroll(conn, enroll, now)
            idle, old = _kv_evict(conn, *_kv_candidates(conn, cutoff), cutoff)
            vac = _vacuum(conn, vacuum)
        raw = _raw_report(scan, evicted, leftovers, limit)
        freed = raw["total_bytes"] - raw["after_bytes"] + sum(r[1] for r in idle) + sum(r[1] for r in old)
        report = {"dry_run": False, "at": _iso(now), "raw": raw, "kv": _kv_report(idle, old, len(enroll)),
                  "docs": _docs_usage(), "vacuum": vac, "freed_bytes": freed,
                  "duration_s": round(time.time() - now, 3)}
        store.kv_set(LAST_RUN_KEY, json.dumps({"epoch": now, "at": report["at"], "freed_bytes": freed,
                                               "vacuum": vac["ran"]}))
        return report


def last_run() -> dict | None:
    hit = store.kv_get(LAST_RUN_KEY)
    try:
        return json.loads(hit) if hit else None
    except ValueError:
        return None


def start_poller(every: float = DAY) -> None:
    """Run collect() in the background once every `every` seconds. The last run is kept in kv, so restarting the
    worker does not run it again early; checks start POLL_DELAY after start-up, then hourly. Idempotent."""
    with _poll_lock:
        if _poll["on"]:
            return
        _poll["on"] = True

    def loop():
        time.sleep(POLL_DELAY)
        while True:
            try:
                if time.time() - ((last_run() or {}).get("epoch") or 0) >= every:
                    collect()
                _poll["last_error"] = None
            except Exception as e:  # noqa: BLE001 — the poller must survive; the error shows in GET /api/cache/gc
                _poll["last_error"] = f"{type(e).__name__}: {e}"
            time.sleep(POLL_CHECK)

    threading.Thread(target=loop, daemon=True, name="cache-gc").start()


# ------------------------------------------------------------------ routes

def h_gc_plan(q):
    """Cache GC dry run: raw files the next run would evict (LRU, over the size limit), leftovers, idle kv cache
    rows, protected bytes, plus the last run and the daily poller's state."""
    return {**plan(), "last_run": last_run(), "poller": {"on": _poll["on"], "last_error": _poll["last_error"]}}


def h_gc_run(body):
    """Run the cache GC now (raw cache LRU over the limit, leftovers, idle kv cache rows, VACUUM when worth it).
    Body {"vacuum": true} also VACUUMs a database too big for the automatic one (it blocks writers meanwhile)."""
    return collect(vacuum=(body or {}).get("vacuum") is True)


ROUTES_GET = [(r"^/api/cache/gc$", h_gc_plan)]
ROUTES_POST = [(r"^/api/cache/gc$", h_gc_run)]
