"""Daily backup of the state databases.

What the user wrote — ledger, theses, decisions, drawings, DCF cases, paper orders, alerts, SALT rules, ASK
conversations — lives in the SQLite files directly under STATE_DIR (today only personalbb.sqlite). Once a day each
one is copied with SQLite's online backup API, a consistent snapshot taken while the worker keeps writing, into
STATE_DIR/backups/YYYY-MM-DD/<file>. That file also holds what the worker rebuilds by itself from public data — the
parsed CVM statements, point-in-time shares and fund files, the search index and the kv rows cachegc may evict — and
those are the bulk of it, so they are left out of the copy (DERIVED_TABLES, cache rows of kv).

Retention keeps the newest set of each of the last 14 days that have one and of each of the last 8 ISO weeks that
have one.

Restore, with PersonalBB closed: `python -m personalbb_worker.backup restore YYYY-MM-DD [file]`. It sets the current
file aside under backups/pre-restore-<time>/ and writes the backup over it through SQLite, so the -wal file a killed
worker leaves behind is consumed instead of being replayed over the restored data. By hand: delete
personalbb.sqlite-wal and personalbb.sqlite-shm, then copy the backup over STATE_DIR/personalbb.sqlite.
"""
import re
import shutil
import sqlite3
import sys
import threading
import time
import traceback
from contextlib import closing
from datetime import date
from pathlib import Path

from . import config
from .net import now_iso

KEEP_DAILY = 14
KEEP_WEEKLY = 8
# Rebuilt on demand from public data. Each group goes with the table recording what was loaded (fact_loaded,
# pit_loaded, cvmf_loaded, nse_state), so a restored database loads it all again. Named one by one: a table a module
# adds later is backed up until someone decides it is rebuildable.
DERIVED_TABLES = (
    "fundamental_fact", "fact_loaded",                                         # CVM statements (store)
    "pit_shares", "pit_fund", "pit_company", "pit_listing", "pit_loaded",      # pitshares
    "cvmf_cda_pos", "cvmf_cda_fund", "cvmf_cda_agg", "cvmf_flow", "cvmf_reg",  # cvmfunds
    "cvmf_fii", "cvmf_loaded",
    "nse_fts", "nse_doc", "nse_state",                                         # nse search index
)
START_DELAY = 90  # seconds; the UI's first burst of requests goes first
CHECK_EVERY = 3600
RETRY_AFTER_FAILURE = 6 * 3600  # a failing copy of a large database is not repeated every hour

_SQLITE_MAGIC = b"SQLite format 3\x00"
_SET_NAME = re.compile(r"\d{4}-\d{2}-\d{2}")
_lock = threading.Lock()
_state = {"poller": False, "last": None, "error": None}


def backups_dir() -> Path:
    return config.STATE_DIR / "backups"


def databases() -> list[Path]:
    """SQLite files directly in STATE_DIR (their -wal / -shm companions are not databases)."""
    return sorted(p for p in config.STATE_DIR.iterdir() if p.is_file() and _is_sqlite(p))


def _is_sqlite(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(len(_SQLITE_MAGIC)) == _SQLITE_MAGIC
    except OSError:
        return False


def _snapshot(src: Path, dst: Path) -> dict:
    """Copy src into dst without what the worker rebuilds, as one self-contained, checked file."""
    with closing(sqlite3.connect(src, timeout=30)) as s, closing(sqlite3.connect(dst)) as d:
        s.backup(d)
        d.execute("PRAGMA journal_mode=DELETE")  # the copy inherits WAL mode; a backup is a single file
        tables = {name for (name,) in d.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        dropped = [t for t in DERIVED_TABLES if t in tables]
        for t in dropped:
            d.execute(f'DROP TABLE "{t}"')
        cache_rows = _drop_cache_rows(d, tables)
        d.commit()
        if dropped or cache_rows:
            d.execute("VACUUM")
        check = d.execute("PRAGMA quick_check").fetchone()[0]
    if check != "ok":
        raise RuntimeError(f"backup of {src.name} failed its integrity check: {check}")
    return {"name": dst.name, "bytes": dst.stat().st_size, "dropped": dropped, "cache_rows": cache_rows}


def _drop_cache_rows(conn: sqlite3.Connection, tables: set) -> int:
    """kv rows written by kvcache.cached are recorded in kv_access; settings and other user rows never are."""
    if not {"kv", "kv_access"} <= tables:
        return 0
    n = conn.execute("DELETE FROM kv WHERE k IN (SELECT k FROM kv_access)").rowcount
    conn.execute("DELETE FROM kv_access")
    return n


def _sets(root: Path) -> dict[date, Path]:
    if not root.is_dir():
        return {}
    return {date.fromisoformat(p.name): p for p in root.iterdir() if p.is_dir() and _SET_NAME.fullmatch(p.name)}


def retained(days) -> dict[date, list[str]]:
    """The sets retention keeps and why ("daily", "weekly"): the newest set of each of the last KEEP_DAILY days and
    of each of the last KEEP_WEEKLY ISO weeks that have one. There is at most one set per day."""
    newest = sorted(days, reverse=True)
    kept = {d: ["daily"] for d in newest[:KEEP_DAILY]}
    weeks: dict[tuple, date] = {}
    for d in newest:
        weeks.setdefault(d.isocalendar()[:2], d)
    for d in list(weeks.values())[:KEEP_WEEKLY]:
        kept.setdefault(d, []).append("weekly")
    return kept


def prune() -> list[str]:
    """Delete the sets retention does not keep; returns their dates."""
    sets = _sets(backups_dir())
    kept = retained(sets)
    removed = sorted(d for d in sets if d not in kept)
    for d in removed:
        shutil.rmtree(sets[d])
    return [d.isoformat() for d in removed]


def _recover_leftovers(root: Path) -> None:
    """Undo what an interrupted run left: a half-written set, or a replaced set whose successor never landed."""
    for p in root.glob(".tmp-*"):
        shutil.rmtree(p, ignore_errors=True)
    for p in root.glob(".old-*"):
        final = root / p.name.removeprefix(".old-")
        if final.exists():
            shutil.rmtree(p, ignore_errors=True)
        else:
            p.rename(final)


def _install(work: Path, final: Path) -> None:
    """Move a finished set into place. A set already there for that day is set aside first and deleted only once
    the new one is in, so the day is never left without a set."""
    old = final.with_name(f".old-{final.name}")
    if final.exists():
        final.rename(old)
    work.rename(final)
    shutil.rmtree(old, ignore_errors=True)


def run(day: date | None = None) -> dict:
    """Take the set for `day` (default today) now, replacing one taken earlier that day, then apply retention."""
    day = day or date.today()
    with _lock:
        root = backups_dir()
        root.mkdir(parents=True, exist_ok=True)
        _recover_leftovers(root)
        work = root / f".tmp-{day.isoformat()}"
        work.mkdir()
        try:
            files = [_snapshot(db, work / db.name) for db in databases()]
            _install(work, root / day.isoformat())
        except Exception as e:
            shutil.rmtree(work, ignore_errors=True)
            _state["error"] = f"{type(e).__name__}: {e}"
            raise
        removed = prune()
        _state.update(last=now_iso(), error=None)
    return {"date": day.isoformat(), "files": files, "removed": removed}


def listing() -> dict:
    root = backups_dir()
    sets = _sets(root)
    kept = retained(sets)
    items = []
    for d in sorted(sets, reverse=True):
        files = [{"name": f.name, "bytes": f.stat().st_size} for f in sorted(sets[d].iterdir()) if f.is_file()]
        items.append({"date": d.isoformat(), "kept_as": kept.get(d, []), "files": files,
                      "bytes": sum(f["bytes"] for f in files)})
    return {"dir": str(root), "sets": items, "bytes": sum(i["bytes"] for i in items),
            "keep": {"daily": KEEP_DAILY, "weekly": KEEP_WEEKLY},
            "automatic": _state["poller"], "last_run": _state["last"], "error": _state["error"]}


def restore(day: date, name: str = "personalbb.sqlite") -> dict:
    """Write the backup of `name` from `day`'s set over STATE_DIR/name. Only with the worker stopped: its open
    connections and per-process schema checks would not see the swap. The current file is kept first."""
    source = backups_dir() / day.isoformat() / name
    if not source.is_file():
        raise FileNotFoundError(f"no backup of {name} on {day.isoformat()}")
    target = config.STATE_DIR / name
    kept = None
    with _lock, closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(target, timeout=30)) as dst:
        if dst.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0]:
            kept = backups_dir() / f"pre-restore-{time.strftime('%Y%m%d-%H%M%S')}"
            kept.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(kept / name)) as aside:
                dst.backup(aside)
        src.backup(dst)
        check = dst.execute("PRAGMA quick_check").fetchone()[0]
    if check != "ok":
        raise RuntimeError(f"restored {name} failed its integrity check: {check}")
    return {"restored": str(target), "from": str(source), "previous": str(kept / name) if kept else None}


def _tick() -> bool:
    """Take today's set unless it exists; False when that failed."""
    if (backups_dir() / date.today().isoformat()).is_dir():
        return True
    try:
        run()
        return True
    except Exception:  # reported in /api/backup; the poller must survive to try again
        traceback.print_exc()
        return False


def _loop() -> None:
    time.sleep(START_DELAY)
    while True:
        time.sleep(CHECK_EVERY if _tick() else RETRY_AFTER_FAILURE)


def start_poller() -> None:
    """One set a day while the worker runs (idempotent; no-op in fixtures mode)."""
    if config.MODE == "fixtures" or _state["poller"]:
        return
    _state["poller"] = True
    threading.Thread(target=_loop, name="backup", daemon=True).start()


def h_list(q):
    """Backups of the state databases (ledger, theses, decisions, drawings…): sets newest first, with their size and
    why retention keeps them, plus the last automatic run and its error."""
    return listing()


def h_now(body):
    """Take today's backup set now (replacing one taken earlier today), then apply retention."""
    return run()


ROUTES_GET = [(r"^/api/backup$", h_list)]
ROUTES_POST = [(r"^/api/backup/now$", h_now)]


def main(argv: list[str]) -> int:
    if len(argv) not in (2, 3) or argv[0] != "restore":
        print("usage: python -m personalbb_worker.backup restore YYYY-MM-DD [file]  (with PersonalBB closed)",
              file=sys.stderr)
        return 2
    out = restore(date.fromisoformat(argv[1]), *argv[2:])
    print(f"restored {out['restored']} from {out['from']}" + (f"; previous file kept at {out['previous']}"
                                                              if out["previous"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
