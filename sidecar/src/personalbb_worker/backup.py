"""Daily backup of the state databases.

What the user wrote — ledger, theses, decisions, drawings, DCF cases, paper orders, alerts, SALT rules, ASK
conversations — lives in the SQLite files directly under STATE_DIR (today only personalbb.sqlite). Once a day each
one is copied with SQLite's online backup API, a consistent snapshot taken while the worker keeps writing, into
STATE_DIR/backups/YYYY-MM-DD/<file>. That file also holds what the worker rebuilds by itself from public data — the
parsed CVM statements, point-in-time shares and fund files, the search index and the kv rows cachegc may evict — and
those are the bulk of it, so they are left out of the copy (DERIVED_TABLES, cache rows of kv).

Retention keeps the newest set of each of the last 14 days that have one and of each of the last 8 ISO weeks that
have one. Before a schema migration step store takes the same kind of copy into backups/pre-migration-<UTC time>/
(pre_migration); those folders are outside retention and never deleted (docs/schema-compat.md).

Restore, with PersonalBB closed: `python -m personalbb_worker.backup restore YYYY-MM-DD [file]` (runbook:
docs/recovery.md). It refuses while a worker answers on this state's port, checks the backup (read-only, quick_check,
expected tables) and copies it into a temp file in STATE_DIR through SQLite's backup API, checked and flushed, before
it touches the current file. Only then are the current file and its -wal / -shm / -journal companions MOVED, never read,
deleted or vacuumed, into backups/pre-restore-<UTC time>/ (so a malformed or missing file restores like a healthy one,
and a stale -wal cannot be replayed over the restored data), and the copy is renamed into place. On any failure the
backup is untouched, files already set aside are moved back when their place is still free, and the exact recovery
steps are printed. Never delete -wal / -shm by hand: they may hold the newest writes.
"""
import errno
import hashlib
import json
import os
import re
import shutil
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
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
    """SQLite files directly in STATE_DIR (their -wal / -shm companions are not databases, and a dot file such as
    the temp copy of an interrupted restore is not one of the user's)."""
    return sorted(p for p in config.STATE_DIR.iterdir()
                  if p.is_file() and not p.name.startswith(".") and _is_sqlite(p))


def _is_sqlite(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(len(_SQLITE_MAGIC)) == _SQLITE_MAGIC
    except OSError:
        return False


def _snapshot(src: Path, dst: Path) -> dict:
    """Copy src into dst without what the worker rebuilds, as one self-contained, checked file. src is opened
    read-only: closing a read-write connection would checkpoint and delete its -wal, which a newer worker (or one that
    was killed) may still need as it is."""
    with closing(_open_ro(src)) as s, closing(sqlite3.connect(dst)) as d:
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


PRE_MIGRATION_MANIFEST = "pre-migration.json"


def _content_sha256(path: Path) -> str:
    """Digest of a copy's logical content: user_version, every schema object and every row of every table, in
    storage order (the same for the same content). Read-only."""
    h = hashlib.sha256()
    with closing(_open_ro(path)) as c:
        h.update(f"user_version={c.execute('PRAGMA user_version').fetchone()[0]}\n".encode())
        objects = c.execute("SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name").fetchall()
        for row in objects:
            h.update(repr(row).encode())
        for kind, name, _, sql in objects:
            if kind == "table" and not (sql or "").upper().startswith("CREATE VIRTUAL"):
                h.update(f"\n{name}\n".encode())
                for row in c.execute(f'SELECT * FROM "{name}"'):
                    h.update(repr(row).encode())
    return h.hexdigest()


def _manifest(folder: Path) -> dict:
    try:
        return json.loads((folder / PRE_MIGRATION_MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def pre_migration(src: Path) -> dict:
    """A copy of `src` taken by store right before it runs a schema migration step (or records a non-additive
    module change): the same consistent, checked snapshot as a daily set (user data complete, what the worker
    rebuilds left out), in <src folder>/backups/pre-migration-<UTC time>/<file>, with pre-migration.json (source,
    user_version, sha256 of the content). Written into a .tmp- folder and renamed when complete, so a pre-migration
    folder always holds a whole copy; such folders are never pruned by retention nor deleted by the worker. When the
    newest one already holds exactly this content (a step that keeps failing, start after start), the new copy is
    dropped and that folder is returned with "reused": True. Any failure removes only this call's partial copy and
    raises: store then does not migrate."""
    root = src.parent / "backups"
    with _lock:
        root.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        work = root / f".tmp-pre-migration-{stamp}-{os.getpid()}"
        work.mkdir()
        try:
            info = _snapshot(src, work / src.name)
            with closing(_open_ro(work / src.name)) as c:
                version = c.execute("PRAGMA user_version").fetchone()[0]
            manifest = {"source": str(src), "user_version": version, "sha256": _content_sha256(work / src.name)}
            folders = sorted((p for p in root.iterdir() if p.is_dir() and p.name.startswith("pre-migration-")),
                             key=lambda p: p.name, reverse=True)
            if folders and (folders[0] / src.name).is_file() \
                    and {k: _manifest(folders[0]).get(k) for k in manifest} == manifest:
                shutil.rmtree(work, ignore_errors=True)  # only this call's copy, identical to that folder's
                return {"dir": str(folders[0]), "reused": True, **info}
            (work / PRE_MIGRATION_MANIFEST).write_text(json.dumps({**manifest, "taken_at": now_iso()}, indent=1),
                                                       encoding="utf-8")
            final, n = root / f"pre-migration-{stamp}", 1
            while _exists(final):
                n += 1
                final = root / f"pre-migration-{stamp}-{n}"
            work.rename(final)
        except BaseException:
            shutil.rmtree(work, ignore_errors=True)  # only this call's partial copy
            raise
    return {"dir": str(final), "reused": False, **info}


def _pre_migration_sets(root: Path) -> list[dict]:
    if not root.is_dir():
        return []
    out = []
    for p in sorted((p for p in root.iterdir() if p.is_dir() and p.name.startswith("pre-migration-")),
                    key=lambda p: p.name, reverse=True):
        files = [{"name": f.name, "bytes": f.stat().st_size} for f in sorted(p.iterdir()) if f.is_file()]
        out.append({"name": p.name, "files": files, "bytes": sum(f["bytes"] for f in files)})
    return out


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
            "automatic": _state["poller"], "last_run": _state["last"], "error": _state["error"],
            "pre_migration": _pre_migration_sets(root)}


# ---- restore -------------------------------------------------------------------------------------------------------

# Files SQLite keeps next to a database. Set aside with it: a -wal or hot -journal left in place would be replayed over
# the restored file. Moved before the database itself, so a hard kill midway leaves the database without its
# companions (consistent as of its last checkpoint) rather than a stale -wal waiting for a new, empty database.
COMPANIONS = ("-journal", "-wal", "-shm")
# Tables every backup of that file has (store.SCHEMA since the first release): a file without them is not one.
EXPECTED_TABLES = {"personalbb.sqlite": ("ledger_txn", "kv")}
_TMP_PREFIX = ".restore-"


class RestoreError(RuntimeError):
    """A restore that did not happen; the message says what was left where and how to recover."""


class WorkerRunning(RestoreError):
    """A worker may have the state open: restoring under it would be undone or corrupted by its next write."""


def _shell_lock_path() -> Path:
    # The desktop shell's "I own the worker" lock (main.rs try_lock): std::env::temp_dir() is TMP/TEMP, like here.
    return Path(tempfile.gettempdir()) / f"personalbb-worker-{config.PORT}.lock"


def worker_running() -> str | None:
    """Why a worker may be using STATE_DIR right now, or None. The worker writes no pid or lock file into STATE_DIR,
    so it is found the way the desktop shell finds it: something accepting connections on config.HOST:config.PORT
    (18100 for the installed app, PERSONALBB_PORT otherwise), or the shell's lock file held open (Windows: opened
    share-exclusive while the shell supervises its worker). Conservative: any listener on that port counts, and a
    probe that cannot run (sockets blocked) counts too."""
    host = "127.0.0.1" if config.HOST in ("", "0.0.0.0", "::") else config.HOST
    try:
        with socket.create_connection((host, config.PORT), timeout=1):
            return f"a program is listening on {host}:{config.PORT}, the PersonalBB worker's port"
    except (ConnectionRefusedError, TimeoutError):
        pass  # nothing listening
    except OSError as e:
        return f"could not check whether a worker listens on {host}:{config.PORT} ({e})"
    lock = _shell_lock_path()
    if os.name == "nt" and lock.is_file():
        try:
            with open(lock, "rb"):
                pass
        except PermissionError:
            return f"the PersonalBB window holds {lock} (it supervises a worker and restarts it when it stops)"
        except OSError:
            pass
    return None


def _open_ro(path: Path) -> sqlite3.Connection:
    p = path.as_posix()
    if p.startswith("//"):  # UNC \\server\share\…: file:////server/share/… (file://server/… names a host SQLite refuses)
        p = "//" + p
    return sqlite3.connect(f"file:{urllib.parse.quote(p, safe='/:')}?mode=ro", uri=True, timeout=30)


def _check_copy(path: Path, name: str) -> dict[str, int]:
    """Row count of each table in `path`, after checking it is a sound SQLite file holding what `name` should hold.
    Opened read-only: used on the chosen backup and on the temp copy, never on the file being replaced."""
    if not _is_sqlite(path):
        raise RestoreError(f"{path} is not a SQLite database")
    try:
        with closing(_open_ro(path)) as c:
            check = c.execute("PRAGMA quick_check").fetchone()[0]
            if check != "ok":
                raise RestoreError(f"{path} failed its integrity check: {check}")
            tables = [t for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE "
                                              "'sqlite_%' AND sql NOT LIKE 'CREATE VIRTUAL%' ORDER BY name")]
            missing = [t for t in EXPECTED_TABLES.get(name, ()) if t not in tables]
            if not tables or missing:
                raise RestoreError(f"{path} is not a backup of {name}: "
                                   + (f"tables {', '.join(missing)} missing" if missing else "it has no tables"))
            return {t: c.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}
    except sqlite3.DatabaseError as e:
        raise RestoreError(f"{path} cannot be read ({e}); pick the set of another day") from e


def _copy_into(source: Path, tmp: Path) -> None:
    """The backup into `tmp` through SQLite's backup API (a page-exact, self-contained copy)."""
    with closing(_open_ro(source)) as src, closing(sqlite3.connect(tmp)) as dst:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")


def _fsync(path: Path) -> None:
    with open(path, "rb+") as f:
        os.fsync(f.fileno())


def _move(src: Path, dst: Path) -> None:
    os.replace(src, dst)  # a rename: same volume (backups/ is inside STATE_DIR), never a copy-and-delete


def _exists(p: Path) -> bool:
    return p.exists() or p.is_symlink()


def _remove_temp(tmp: Path) -> list[str]:
    """Delete a temp copy (only ever a copy of a backup set); the names that could not be deleted."""
    left = []
    for p in (tmp, *(tmp.with_name(tmp.name + s) for s in COMPANIONS)):
        try:
            p.unlink(missing_ok=True)
        except OSError:
            left.append(str(p))
    return left


def _aside_dir() -> Path:
    base = backups_dir() / f"pre-restore-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}"
    d, n = base, 1
    while True:
        try:
            d.mkdir(parents=True)
            return d
        except FileExistsError:
            n += 1
            d = base.with_name(f"{base.name}-{n}")


def _failure_report(exc: BaseException, day: date, name: str, source: Path, still_aside: list, aside: Path | None,
                    back: list[str], temp_left: list[str], swapped: bool = False) -> str:
    state = config.STATE_DIR
    why = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
    if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
        why += " (the disk is full: free space on the drive holding the state folder)"
    elif isinstance(exc, PermissionError):
        why += " (a program still has the file open: close PersonalBB, every window, and any SQLite viewer)"
    if swapped:  # the interrupt landed after the rename that completes the restore
        files = ", ".join(dst.name for _, dst in still_aside)
        lines = [f"restore of {name} from {day.isoformat()} completed just before it was interrupted ({why}).",
                 f"{state / name} now holds the backup {source} (not changed)."]
        if still_aside:
            lines.append(f"Your previous files ({files}) are in {aside}. They were moved, not read or changed.")
        lines.append("To undo the restore, see \"Undo a restore\" in docs/recovery.md.")
        if temp_left:
            lines.append(f"Leftover temp files (safe to delete): {', '.join(temp_left)}.")
        return "\n".join(lines)
    lines = [f"restore of {name} from {day.isoformat()} did not complete: {why}",
             f"The backup {source} was not changed."]
    if not still_aside:
        lines.append(f"The files set aside were moved back into {state}: the state is as it was before the restore."
                     if back else f"Nothing was moved: {state / name} and its -wal/-shm files are as they were.")
    else:
        files = ", ".join(dst.name for _, dst in still_aside)
        lines.append(f"Your previous files ({files}) are in {aside}. They were moved, not read or changed.")
        if back:
            lines.append(f"Already moved back into {state}: {', '.join(back)}. Do not start PersonalBB before step 2: "
                         f"{name} and its -wal/-shm must be together (SQLite discards a -wal it cannot match).")
            lines += ["To put them back together, with PersonalBB closed:",
                      f"  1. move any {name}, {name}-wal, {name}-shm or {name}-journal now in {state}, other than "
                      f"the ones just listed as moved back, into a new folder (do not delete them);"]
        else:
            lines += ["To go back to them, with PersonalBB closed:",
                      f"  1. move any other {name}, {name}-wal, {name}-shm or {name}-journal now in {state} into a "
                      f"new folder (do not delete them);"]
        lines.append(f"  2. move every file from {aside} back into {state}.")
    if temp_left:
        lines.append(f"A temp copy of the backup could not be removed: {', '.join(temp_left)} (safe to delete: it is "
                     f"only a copy of {source}).")
    lines.append(f"To try again: close PersonalBB, fix the cause above, then run "
                 f"`python -m personalbb_worker.backup restore {day.isoformat()}"
                 f"{'' if name == 'personalbb.sqlite' else ' ' + name}`. Runbook: docs/recovery.md.")
    return "\n".join(lines)


def restore(day: date, name: str = "personalbb.sqlite") -> dict:
    """Put the backup of `name` from `day`'s set in place of STATE_DIR/name, with the worker stopped (its open
    connections and per-process schema checks would not see the swap; refused while one answers on config.PORT).

    1. the backup is checked read-only (quick_check, expected tables) and copied into a temp file in STATE_DIR with
       SQLite's backup API; the copy is checked again (same row counts) and flushed to disk;
    2. the current file and its companions, whatever their state (healthy, malformed, empty, missing), are moved
       unread into backups/pre-restore-<UTC time>/;
    3. the copy is renamed into place.
    A failure in 1 moves nothing; a failure in 2 or 3 moves the set-aside files back if their place is still free
    (what was moved is read from the disk, so an interrupt landing right after a rename is accounted for; one landing
    right after the swap in 3 is reported as a completed restore). Either way the backup is untouched and
    RestoreError carries the recovery steps (an interrupt prints them to stderr and propagates)."""
    if not name or Path(name).name != name or name.startswith(".") or name.endswith(COMPANIONS):
        raise ValueError(f"not a state database name: {name!r}")
    source = backups_dir() / day.isoformat() / name
    if not source.is_file():
        raise FileNotFoundError(f"no backup of {name} on {day.isoformat()}")
    target = config.STATE_DIR / name
    with _lock:
        busy = worker_running()
        if busy:
            raise WorkerRunning(f"restore refused: {busy}. Close PersonalBB (every window) and run it again; nothing "
                                f"was changed.")
        for old in config.STATE_DIR.glob(f"{_TMP_PREFIX}{name}-*"):  # a copy left by an interrupted restore
            _remove_temp(old)
        counts = _check_copy(source, name)
        tmp = config.STATE_DIR / f"{_TMP_PREFIX}{name}-{os.getpid()}-{time.time_ns()}.tmp"
        moved: list[tuple[Path, Path]] = []  # every set-aside rename, recorded BEFORE it runs
        aside = None
        swapping = False
        try:
            _copy_into(source, tmp)
            copied = _check_copy(tmp, name)
            if copied != counts:
                raise RestoreError(f"the copy of {source} does not match it (row counts differ)")
            _fsync(tmp)
            busy = worker_running()  # again: a window may have restarted its worker meanwhile
            if busy:
                raise WorkerRunning(f"restore refused: {busy}. Close PersonalBB (every window) and run it again")
            # Companions first, the main file last: cut short, the main file stays in place without its -wal (sound
            # as of its last checkpoint) rather than a -wal without the file it belongs to.
            present = [p for p in (*(target.with_name(name + s) for s in COMPANIONS), target) if _exists(p)]
            if present:
                aside = _aside_dir()
                for p in present:
                    moved.append((p, aside / p.name))
                    _move(p, aside / p.name)
            swapping = True
            _move(tmp, target)
        except BaseException as exc:
            # What was moved is read from the disk, not from how far the code got: a Ctrl+C can land right after a
            # rename returns. `aside` was created empty for this restore, so a file there was moved there by it.
            done = [(p, dst) for p, dst in moved if _exists(dst)]
            swapped = swapping and not _exists(tmp) and _exists(target)
            # Put the set-aside files back only where nothing has appeared since (a worker restarted by an open window
            # would have created a new, empty database there; after a completed swap the restored file is there).
            # Main file first: cut short, a -wal is never back in the state folder without its main file.
            if done and not swapped and not any(_exists(p) for p, _ in done):
                for p, dst in reversed(done):
                    try:
                        _move(dst, p)
                    except BaseException:  # stop; the report says which file is where
                        break
            back = [p.name for p, dst in done if not _exists(dst) and _exists(p)]
            still_aside = [(p, dst) for p, dst in done if _exists(dst)]
            if aside is not None and not still_aside:
                try:
                    aside.rmdir()  # empty: never removes a file
                except OSError:
                    pass
            temp_left = _remove_temp(tmp)
            report = _failure_report(exc, day, name, source, still_aside, aside, back, temp_left, swapped)
            if not isinstance(exc, Exception):  # KeyboardInterrupt / SystemExit: keep it, but say what was left
                print(report, file=sys.stderr, flush=True)
                raise
            raise (type(exc) if isinstance(exc, RestoreError) else RestoreError)(report) from exc
    return {"restored": str(target), "from": str(source),
            "previous": str(aside / name) if any(p == target for p, _ in moved) else None,
            "set_aside": str(aside) if aside else None, "moved": [dst.name for _, dst in moved], "tables": counts}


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
    try:
        out = restore(date.fromisoformat(argv[1]), *argv[2:])
    except (RestoreError, OSError, ValueError) as e:  # RestoreError's message holds the recovery steps
        print(str(e), file=sys.stderr)
        return 1
    print(f"restored {out['restored']} from {out['from']}"
          + (f"; previous files ({', '.join(out['moved'])}) moved to {out['set_aside']}" if out["moved"] else
             "; there was no previous file"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
