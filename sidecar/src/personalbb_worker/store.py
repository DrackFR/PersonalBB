"""SQLite state: parsed facts, imported prices, macro observations, ledger.

Every fact row carries provenance (source, ingested_at) and, where the source
gives it, an availability timestamp (available_at) for point-in-time queries.

Schema compatibility (schema.py, docs/schema-compat.md): before anything is written, the database's user_version,
application_id and schema_capability rows are read on a read-only connection. A database written by a newer schema
than this worker's is opened read-only for the whole process (every connection mode=ro + query_only; a write raises
SchemaReadOnly with a user-facing message, and compat() reports why) and is never migrated, up or down. Otherwise
pending MIGRATIONS run after a backup into backups/pre-migration-<UTC time>/, each step in one transaction with its
user_version bump, and this worker's capabilities are recorded.
"""

import contextlib
import re
import sqlite3
import threading
import time
import urllib.parse
from pathlib import Path

from . import config, schema

_DB_PATH = config.STATE_DIR / "personalbb.sqlite"
_local = threading.local()
_init_lock = threading.Lock()
_initialized: set[str] = set()  # database files whose schema is current in this process
_compat: dict[str, dict] = {}   # database file -> outcome of the compatibility check (compat())

SCHEMA = """
CREATE TABLE IF NOT EXISTS security (
  id TEXT PRIMARY KEY,            -- e.g. BR:PETR4
  ticker TEXT NOT NULL,
  name TEXT,
  cnpj TEXT,
  cd_cvm TEXT,
  isin TEXT,
  class TEXT DEFAULT 'EQ',
  currency TEXT DEFAULT 'BRL',
  mic TEXT DEFAULT 'BVMF',
  source TEXT NOT NULL,
  ingested_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_security_ticker ON security(ticker);
CREATE INDEX IF NOT EXISTS ix_security_cvm ON security(cd_cvm);

CREATE TABLE IF NOT EXISTS company (
  cd_cvm TEXT PRIMARY KEY,
  cnpj TEXT, name TEXT, trade_name TEXT, sector TEXT, situation TEXT,
  registered TEXT, category TEXT, city TEXT, uf TEXT, control TEXT,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fundamental_fact (
  cd_cvm TEXT NOT NULL, doc TEXT NOT NULL,          -- DFP | ITR
  statement TEXT NOT NULL,                          -- DRE | BPA | BPP | DFC_MI
  dt_refer TEXT NOT NULL, versao INTEGER NOT NULL, ordem TEXT NOT NULL,
  dt_ini TEXT, dt_fim TEXT, cd_conta TEXT NOT NULL, ds_conta TEXT,
  value REAL, escala TEXT, moeda TEXT, available_at TEXT,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL
);
-- One row per account per period column: ITR files carry both the 3-month and the
-- year-to-date column for the same account, told apart only by dt_ini. dt_ini is NULL
-- for balance-sheet lines, hence the coalesce (NULLs never collide in a UNIQUE key).
CREATE UNIQUE INDEX IF NOT EXISTS ux_fundamental_fact ON fundamental_fact(
  cd_cvm, doc, statement, dt_refer, versao, ordem, cd_conta, coalesce(dt_ini, ''), coalesce(dt_fim, ''));

CREATE TABLE IF NOT EXISTS fact_loaded (
  cd_cvm TEXT NOT NULL, doc TEXT NOT NULL, year INTEGER NOT NULL, ingested_at TEXT NOT NULL,
  PRIMARY KEY (cd_cvm, doc, year)
);

CREATE TABLE IF NOT EXISTS price_bar (
  ticker TEXT NOT NULL, date TEXT NOT NULL,
  open REAL, high REAL, low REAL, close REAL, volume REAL, trades INTEGER,
  isin TEXT, source TEXT NOT NULL, ingested_at TEXT NOT NULL,
  PRIMARY KEY (ticker, date, source)
);

CREATE TABLE IF NOT EXISTS macro_obs (
  series TEXT NOT NULL, date TEXT NOT NULL, value REAL,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL,
  PRIMARY KEY (series, date)
);

CREATE TABLE IF NOT EXISTS screen_metric (
  year INTEGER NOT NULL, cd_cvm TEXT NOT NULL, name TEXT,
  metrics_json TEXT NOT NULL, available_at TEXT,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL,
  PRIMARY KEY (year, cd_cvm)
);

CREATE TABLE IF NOT EXISTS ledger_txn (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  trade_date TEXT NOT NULL,
  account TEXT NOT NULL,
  kind TEXT NOT NULL,        -- BUY SELL DIVIDEND JCP FEE DEPOSIT WITHDRAW SPLIT REVERSAL
  ticker TEXT,
  qty REAL DEFAULT 0,
  price REAL DEFAULT 0,
  amount REAL DEFAULT 0,     -- cash effect in account currency (signed)
  currency TEXT DEFAULT 'BRL',
  note TEXT,
  reverses_id INTEGER,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT NOT NULL);

-- What the workers that wrote this database knew of its schema (schema.py): one row per module capability, plus
-- "schema" (the format of these rows). A worker whose version of a capability is below its min_writer opens the
-- database read-only.
CREATE TABLE IF NOT EXISTS schema_capability (
  name TEXT PRIMARY KEY,
  version INTEGER NOT NULL,
  min_writer INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL
);
"""


def _m1_fact_key(conn: sqlite3.Connection) -> None:
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='fundamental_fact'").fetchone()
    if row and "PRIMARY KEY" in row[0]:
        # The old key lacked dt_ini/dt_fim, so ITR loads kept only one of the 3-month and
        # year-to-date columns per account. Move the table to the new key, and forget which
        # filings were loaded so the next request re-parses them from the cached raw zips.
        with conn:
            conn.execute("ALTER TABLE fundamental_fact RENAME TO fundamental_fact_old")
            conn.executescript(SCHEMA)
            conn.execute("INSERT OR REPLACE INTO fundamental_fact SELECT * FROM fundamental_fact_old")
            conn.execute("DROP TABLE fundamental_fact_old")
            conn.execute("DELETE FROM fact_loaded")


# MIGRATIONS[i] takes a database from PRAGMA user_version i to i + 1. Append only: a step that shipped is never
# edited, removed or reordered. Steps see a database written by an older version, before SCHEMA's
# CREATE ... IF NOT EXISTS, so they must not assume any table exists. Each one runs in a single transaction together
# with its user_version bump (_run_step), on a connection whose commit() and `with` do nothing and whose
# executescript() runs the statements one by one inside that transaction: a step that fails, is interrupted or is
# killed leaves the database exactly at the previous version, and the next start runs it again. So a step must not
# commit, roll back or change a PRAGMA that cannot run inside a transaction (journal_mode, foreign_keys…), and it
# stays idempotent (a restored backup can run it again). A worker that finds a user_version above
# len(MIGRATIONS) opens the database read-only (schema.assess): older code never writes after a central step.
# Before the first pending step, store backs the database up into backups/pre-migration-<UTC time>/.
MIGRATIONS = (_m1_fact_key,)


class SchemaReadOnly(sqlite3.OperationalError):
    """A write refused because this worker opened the state database read-only (compat() says why); the message is
    meant for the user."""


def _is_readonly_error(e: sqlite3.OperationalError) -> bool:
    return getattr(e, "sqlite_errorname", "").startswith("SQLITE_READONLY") or "readonly database" in str(e)


def _guarded(name: str):
    base = getattr(sqlite3.Connection, name)

    def method(self, *args, **kwargs):
        try:
            return base(self, *args, **kwargs)
        except sqlite3.OperationalError as e:
            if self.read_only and _is_readonly_error(e):
                raise SchemaReadOnly(self.read_only) from e
            raise
    method.__name__ = name
    return method


class Connection(sqlite3.Connection):
    """Every state connection: on a database opened read-only, a refused write raises SchemaReadOnly with the
    user-facing reason instead of SQLite's "attempt to write a readonly database"."""
    read_only: str | None = None
    execute = _guarded("execute")
    executemany = _guarded("executemany")
    executescript = _guarded("executescript")
    commit = _guarded("commit")


def _statements(script: str) -> list[str]:
    """The statements of an executescript() script, split where SQLite's own tokenizer sees a statement end."""
    out, start = [], 0
    for i, ch in enumerate(script):
        if ch == ";" and sqlite3.complete_statement(script[start:i + 1]):
            out.append(script[start:i + 1])
            start = i + 1
    if script[start:].strip():
        out.append(script[start:])
    return out


_TXN_CONTROL = re.compile(r"(?:\s+|--[^\n]*(?:\n|$)|/\*.*?\*/)*(BEGIN|COMMIT|END|ROLLBACK)\b", re.I | re.S)


class _StepConnection:
    """What a migration step gets: the connection, inside the transaction _run_step opened for it. Only what a step
    needs (no cursor(), no attribute forwarding): statements that would end or nest the transaction are refused, and
    every statement must leave it open."""
    __slots__ = ("_conn",)

    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    def _run(self, method, sql, arg):
        m = _TXN_CONTROL.match(sql)
        if m:
            raise RuntimeError(f"a migration step cannot run {m.group(1).upper()}: its transaction belongs to "
                               f"_run_step (raise an exception to roll the step back)")
        cur = method(sql, arg)
        if not self._conn.in_transaction:
            raise RuntimeError("the migration step's transaction ended in the middle of the step")
        return cur

    def execute(self, sql, params=()):
        return self._run(self._conn.execute, sql, params)

    def executemany(self, sql, seq):
        return self._run(self._conn.executemany, sql, seq)

    def executescript(self, script: str) -> None:
        for stmt in _statements(script):  # sqlite3's executescript() would COMMIT first
            self.execute(stmt)

    def commit(self) -> None:
        pass  # the step's transaction commits with its user_version bump

    def rollback(self) -> None:
        raise RuntimeError("a migration step cannot roll back on its own: raise an exception instead")

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> bool:
        return False  # an exception goes on to _run_step, which rolls the whole step back

    def __getattr__(self, name):
        raise AttributeError(f"a migration step's connection has no {name!r}: use execute, executemany or "
                             f"executescript")


@contextlib.contextmanager
def _transaction(conn: sqlite3.Connection):
    """One explicit write transaction: committed when the block ends, rolled back on any exception (Ctrl+C too)."""
    if conn.in_transaction:
        conn.commit()
    level = conn.isolation_level
    conn.isolation_level = None  # no implicit BEGIN/COMMIT from the sqlite3 module inside the block
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass  # SQLite rolls back by itself when the connection closes; the original error matters
            raise
    finally:
        conn.isolation_level = level


class _Raced(Exception):
    """Another worker changed the database between the check and this worker's write: decide again (read-only)."""

    def __init__(self, reason: str, verdict: dict | None = None):
        super().__init__(reason)
        self.verdict = verdict


def _run_step(conn: sqlite3.Connection, n: int) -> None:
    with _transaction(conn):
        found = conn.execute("PRAGMA user_version").fetchone()[0]
        if found != n:  # under the write lock: another worker migrated (or restored) the file meanwhile
            raise _Raced(f"user_version is {found}, not {n}: another worker changed the database")
        MIGRATIONS[n](_StepConnection(conn))
        if not conn.in_transaction:
            raise RuntimeError(f"migration step {n + 1} ended its own transaction")
        conn.execute(f"PRAGMA user_version = {n + 1}")  # part of the same transaction


def _migrate(conn: sqlite3.Connection, before=None) -> list[int]:
    """Bring an existing database up to SCHEMA. Must run before SCHEMA's CREATE ... IF NOT EXISTS. `before(version)`
    runs once before the first pending step (store's pre-migration backup); an exception from it stops everything.
    Returns the user_versions reached, one per step that ran."""
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version == 0 and conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone() is None:
        # A new database: SCHEMA creates it in its current shape, there is nothing to convert.
        conn.execute(f"PRAGMA user_version = {len(MIGRATIONS)}")
        return []
    if version > len(MIGRATIONS):
        # Written by a newer worker (an update rolled back, or a newer dev build): never migrated down. _prepare does
        # not get here (it opens such a database read-only); a direct caller only gets the warning.
        print(f"store: database schema v{version} is newer than this worker's v{len(MIGRATIONS)}", flush=True)
        return []
    if version < len(MIGRATIONS) and before is not None:
        before(version)
    done = []
    for n in range(version, len(MIGRATIONS)):
        _run_step(conn, n)
        done.append(n + 1)
    return done


def ro_uri(path) -> str:
    """A read-only SQLite URI for `path`. A UNC path (\\\\server\\share\\…) becomes file:////server/share/…:
    file://server/… would name a host, which SQLite refuses."""
    p = Path(path).as_posix()
    if p.startswith("//"):
        p = "//" + p
    return f"file:{urllib.parse.quote(p, safe='/:')}?mode=ro"


_ro_uri = ro_uri


def _connect(path, read_only: str | None = None, **kwargs) -> Connection:
    kwargs.setdefault("timeout", 30)
    if read_only is None:
        return sqlite3.connect(path, factory=Connection, **kwargs)
    conn = sqlite3.connect(ro_uri(path), uri=True, factory=Connection, **kwargs)
    conn.read_only = read_only
    conn.execute("PRAGMA query_only = ON")
    return conn


def _inspect(conn: sqlite3.Connection) -> dict:
    """What the compatibility check reads (only reads). Capability rows that cannot be read (a table in another
    format, say) come back as schema.Unreadable, which assess() turns into read-only."""
    objects = {name: kind for name, kind in conn.execute("SELECT name, type FROM sqlite_master")}
    rows = None
    if objects.get(schema.CAPABILITY_TABLE) == "table":
        try:
            rows = {name: (version, min_writer) for name, version, min_writer in
                    conn.execute(f"SELECT name, version, min_writer FROM {schema.CAPABILITY_TABLE}")}
        except (sqlite3.Error, ValueError, TypeError) as e:
            rows = schema.Unreadable(f"{type(e).__name__}: {e}")
    return {"user_version": conn.execute("PRAGMA user_version").fetchone()[0],
            "application_id": conn.execute("PRAGMA application_id").fetchone()[0],
            "objects": objects, "capabilities": rows}


_EMPTY = {"user_version": 0, "application_id": 0, "objects": {}, "capabilities": None}
# A hot rollback journal: only a read-write connection may roll it back (what every worker always did on open).
_HOT_JOURNAL = ("SQLITE_READONLY_ROLLBACK", "SQLITE_READONLY_RECOVERY")


class _Damaged(Exception):
    """The file must not be opened at all (by SQLite, not even read-only): the reason."""


class DatabaseNotReady(sqlite3.OperationalError):
    """The state file looks like one another process is creating right now: undecided, check again later."""


_SQLITE_MAGIC = b"SQLite format 3\x00"


def _has_data(p: Path) -> bool:
    try:
        return p.stat().st_size > 0
    except OSError:
        return False


def damaged_reason(path) -> str | None:
    """Why SQLite must not open `path` at all, not even mode=ro, or None. Checked from the file system alone (no SQLite,
    no worker state), so any reader can call it before connecting (store, research notebooks):
    - the main file is missing or empty (0 bytes) but its -wal holds data: opening would discard that -wal
      (CLAUDE.md §1.4);
    - the main file does not start with the SQLite header.
    Raises DatabaseNotReady instead when another process seems to be creating the file: an empty, missing or all-zero
    main file next to a rollback -journal only. A journal holds only before-images, so there is nothing of the user's
    to lose; the caller retries later. None for a missing or empty file with nothing beside it (a new database)."""
    path = Path(path)
    wal = _has_data(path.with_name(path.name + "-wal"))
    journal = _has_data(path.with_name(path.name + "-journal"))
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        size = None
    if not size:
        what = "missing" if size is None else "empty (0 bytes)"
        if wal:
            return f"{path.name} is {what} but {path.name}-wal holds data: not opened, so SQLite cannot discard it"
        if journal:
            raise DatabaseNotReady(f"{path.name} is {what} next to a -journal: another process seems to be creating "
                                   f"it; try again in a moment")
        return None
    try:
        with open(path, "rb") as f:
            head = f.read(100)
    except OSError:
        return None  # SQLite reports it
    if head.startswith(_SQLITE_MAGIC):
        return None
    if journal and not wal and not head.strip(b"\x00"):
        raise DatabaseNotReady(f"{path.name} has no header yet (all zeros) next to a -journal: another process seems "
                               f"to be creating it; try again in a moment")
    return f"{path.name} is not a SQLite database (it starts with {head[:16]!r}): not opened"


def _is_busy(e: BaseException) -> bool:
    """SQLite's "try again later" (another connection holds a lock): undecided, never a lasting state."""
    if not isinstance(e, sqlite3.OperationalError) or isinstance(e, SchemaReadOnly):
        return False
    name = getattr(e, "sqlite_errorname", "") or ""
    return name.startswith(("SQLITE_BUSY", "SQLITE_LOCKED")) or "database is locked" in str(e) \
        or "database table is locked" in str(e)


def _probe(path) -> dict | None:
    """_inspect() on a read-only connection; None for a new database (no file, or an empty one with nothing beside
    it). Raises _Damaged without opening anything when damaged_reason() names one, or for a malformed file, and
    DatabaseNotReady (undecided) for a file another process is creating."""
    reason = damaged_reason(path)
    if reason:
        raise _Damaged(reason)
    try:
        if path.stat().st_size == 0:
            return None
    except FileNotFoundError:
        return None
    try:
        with contextlib.closing(sqlite3.connect(ro_uri(path), uri=True, timeout=30)) as conn:
            return _inspect(conn)
    except sqlite3.DatabaseError as e:
        name = getattr(e, "sqlite_errorname", "")
        if name.startswith(("SQLITE_NOTADB", "SQLITE_CORRUPT")):
            # never a read-write open of a damaged file: closing one deletes its -wal (docs/recovery.md)
            raise _Damaged(f"{type(e).__name__}: {e}") from e
        if name not in _HOT_JOURNAL:
            raise  # busy, I/O, permissions…: not decided; the next db() checks again
        with contextlib.closing(sqlite3.connect(path, timeout=30)) as conn:
            return _inspect(conn)


def _header_user_version(path) -> int | None:
    """user_version from a SQLite file's header (bytes 60-63), without opening it with SQLite."""
    try:
        with open(path, "rb") as f:
            head = f.read(100)
    except OSError:
        return None
    if len(head) < 100 or not head.startswith(b"SQLite format 3\x00"):
        return None
    return int.from_bytes(head[60:64], "big")


def _pre_migration_sets(path) -> list[tuple[str, int | None]]:
    """(folder name, user_version of its copy), newest first."""
    root = path.parent / "backups"
    try:
        names = sorted((p.name for p in root.iterdir() if p.is_dir() and p.name.startswith("pre-migration-")),
                       reverse=True)
    except OSError:
        return []
    return [(n, _header_user_version(root / n / path.name)) for n in names]


class _BackupFailed(Exception):
    pass


def _backup_before_migration(path, version: int, why: str) -> str:
    from . import backup  # here, not at the top: backup imports net, which imports store
    try:
        out = backup.pre_migration(path)
    except Exception as e:
        if _is_busy(e):
            raise  # undecided: the next db() tries again
        raise _BackupFailed(f"{type(e).__name__}: {e}") from e
    print(f"store: backup of {path.name} (v{version}) before {why}: {out['dir']}"
          + (" (unchanged since that copy: reused)" if out.get("reused") else ""), flush=True)
    return out["dir"]


def _set_up(conn: sqlite3.Connection) -> None:
    """SCHEMA, application_id and the schema_capability rows in one transaction that first checks the database again
    under the write lock (_Raced if another worker made it incompatible meanwhile: nothing is created, not even an
    empty table); then WAL mode, which cannot change inside a transaction. Nothing is written when all of it is
    already in place."""
    with _transaction(conn):
        info = _inspect(conn)
        verdict = schema.assess(info["user_version"], len(MIGRATIONS), info["application_id"], info["capabilities"])
        if not verdict["writable"]:
            raise _Raced("; ".join(verdict["reasons"]), verdict)
        for stmt in _statements(SCHEMA):
            conn.execute(stmt)
        rows = schema.merge(info["capabilities"], time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        if info["application_id"] != schema.APPLICATION_ID:
            conn.execute(f"PRAGMA application_id = {schema.APPLICATION_ID}")
        if rows:
            conn.executemany(f"INSERT INTO {schema.CAPABILITY_TABLE}(name, version, min_writer, updated_at) "
                             "VALUES (?, ?, ?, ?) ON CONFLICT(name) DO UPDATE SET "
                             "version = max(version, excluded.version), "
                             "min_writer = max(min_writer, excluded.min_writer), updated_at = excluded.updated_at",
                             [(n, *r) for n, r in rows.items()])
    conn.execute("PRAGMA journal_mode=WAL")  # after the check above succeeded; a no-op when already WAL


def _new_state(path, info: dict, verdict: dict) -> dict:
    verdict.update(path=str(path), migrated=[], pre_migration_backup=None, error=None,
                   worker={"user_version": len(MIGRATIONS), "capabilities": dict(schema.CAPABILITIES),
                           "min_writer": dict(schema.MIN_WRITER)},
                   unknown_objects=sorted(n for n in info["objects"]
                                          if n not in schema.CATALOGUE and not n.startswith("sqlite_")))
    return verdict


def _read_only(state: dict, kind: str, reason: str, error: str | None = None) -> None:
    state.update(writable=False, state=kind, error=error)
    state["reasons"].append(reason)


def _upgrade(conn: sqlite3.Connection, path, state: dict) -> None:
    """On the read-write connection: check again under the write lock, back up, migrate, SCHEMA, record."""
    with _transaction(conn):  # the probe ran unlocked: another worker may have changed the file since
        info = _inspect(conn)
    verdict = schema.assess(info["user_version"], len(MIGRATIONS), info["application_id"], info["capabilities"])
    if not verdict["writable"]:
        state.update({k: verdict[k] for k in ("writable", "state", "newer_capabilities", "database")})
        state["reasons"] = verdict["reasons"] + ["it changed between the read-only check and the read-write open"]
        return
    fresh = info["user_version"] == 0 and not info["objects"]

    def backup_once(version: int, why: str = f"migrating it to v{len(MIGRATIONS)}") -> None:
        if state["pre_migration_backup"] is None:
            state["pre_migration_backup"] = _backup_before_migration(path, version, why)

    stage = "migration"
    try:
        state["migrated"] = _migrate(conn, backup_once)
        stage = "schema set-up"
        if not fresh and schema.raises_min_writer(info["capabilities"]):
            backup_once(info["user_version"], "recording a non-additive module change (min_writer)")
        _set_up(conn)
    except _BackupFailed as e:
        _read_only(state, "backup_failed", f"pre-migration backup failed: {e}", str(e))
    except _Raced as e:
        v = e.verdict or {}
        _read_only(state, v.get("state") or "newer", f"changed by another worker meanwhile: {e}", str(e))
    except Exception as e:  # rolled back: the database is at its last good version, untouched by this step
        if _is_busy(e):
            raise  # busy / locked: undecided, not cached; the next db() checks and tries again
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        err = f"{type(e).__name__}: {e}"
        if stage == "migration":
            _read_only(state, "migration_failed", f"migration step {version + 1} failed and was rolled back ({err}); "
                                                  f"the database stays at v{version}", err)
        else:
            _read_only(state, "migration_failed", f"{stage} failed ({err}); the database is at v{version}", err)


def _finish(path, state: dict) -> dict:
    sets = _pre_migration_sets(path)
    state["pre_migration_backups"] = [n for n, _ in sets]
    usable = [n for n, v in sets if v is not None and v <= len(MIGRATIONS)]  # ones this worker could open writable
    state["message"] = schema.message(state["state"], usable)
    if not state["writable"]:
        print(f"store: {path} opened READ-ONLY ({state['state']}): {'; '.join(state['reasons'])}", flush=True)
    return state


def _check_and_upgrade(path) -> dict:
    try:
        info = _probe(path) or _EMPTY
    except _Damaged as e:
        state = _new_state(path, _EMPTY, {"writable": False, "state": "damaged", "reasons": [str(e)],
                                          "newer_capabilities": {}, "database": None})
        state["error"] = str(e)
        return _finish(path, state)
    state = _new_state(path, info, schema.assess(info["user_version"], len(MIGRATIONS), info["application_id"],
                                                 info["capabilities"]))
    if state["writable"]:
        conn = _connect(path)
        try:
            _upgrade(conn, path, state)
        finally:
            conn.close()
    return _finish(path, state)


class DatabaseDamaged(SchemaReadOnly):
    """The state database was not opened at all (compat() state "damaged"): every use raises this."""


_last_error: dict[str, str] = {}  # database file -> why its last check could not decide (retried on the next db())


def _prepare() -> dict:
    """The compatibility check, migrations, WAL and SCHEMA once per database file and process: every new thread used
    to repeat them all on its own connection, and two threads switching a fresh file to WAL at once could fail."""
    key = str(_DB_PATH)
    with _init_lock:
        if key not in _initialized:
            try:
                _compat[key] = _check_and_upgrade(_DB_PATH)
            except Exception as e:
                _last_error[key] = f"{type(e).__name__}: {e}"
                raise
            _last_error.pop(key, None)
            _initialized.add(key)
        return _compat[key]


def _open(**kwargs) -> Connection:
    state = _prepare()
    if state["state"] == "damaged":
        raise DatabaseDamaged(state["message"])  # never opened, not even read-only
    return _connect(_DB_PATH, None if state["writable"] else state["message"], **kwargs)


def db() -> sqlite3.Connection:
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = _open()
        conn.row_factory = sqlite3.Row
        _local.conn = conn
    return conn


def connect(**kwargs) -> sqlite3.Connection:
    """A connection of the caller's own to the state database (sqlite3.connect's keyword arguments), after the
    compatibility check: read-only when this worker must not write. Modules that keep a connection outside db()
    (cachegc's runs, net's side writers) open it here rather than with sqlite3.connect."""
    return _open(**kwargs)


def compat() -> dict:
    """The compatibility check of the state database, for health / diagnostics / a UI banner: writable, state (ok,
    newer, foreign, unreadable, damaged, backup_failed, migration_failed), message (pt-BR, for the user; None when
    ok), reasons, what the database and this worker know (user_version, capabilities), newer capabilities, objects
    this worker does not catalogue, the steps it migrated and the pre-migration backups."""
    return dict(_prepare())


def writable() -> bool:
    return _prepare()["writable"]


def compat_summary() -> dict:
    """writable / state / message without waiting: never opens the database nor takes the set-up lock (for
    /api/health, which the shell probes every few seconds, even while a first open is migrating). "pending" until
    the first db() of this process has checked the file; "error" (with the error) while checks fail undecided."""
    key = str(_DB_PATH)
    state = _compat.get(key)
    if state is None:
        if key in _last_error:
            return {"writable": None, "state": "error", "message": None, "error": _last_error[key]}
        return {"writable": None, "state": "pending", "message": None}
    return {k: state[k] for k in ("writable", "state", "message")}


def close() -> None:
    """Close this thread's connection, if it opened one (for a thread that is about to end)."""
    conn = getattr(_local, "conn", None)
    if conn is not None:
        _local.conn = None
        conn.close()


def schema_version() -> int:
    return db().execute("PRAGMA user_version").fetchone()[0]


def rows(sql: str, params=()) -> list[dict]:
    return [dict(r) for r in db().execute(sql, params).fetchall()]


def one(sql: str, params=()) -> dict | None:
    r = db().execute(sql, params).fetchone()
    return dict(r) if r else None


def kv_get(k: str) -> str | None:
    r = one("SELECT v FROM kv WHERE k=?", (k,))
    return r["v"] if r else None


def kv_set(k: str, v: str) -> None:
    conn = db()
    try:
        conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES (?, ?)", (k, v))
        conn.commit()
    except BaseException:
        if conn.in_transaction:
            with contextlib.suppress(sqlite3.Error):
                conn.rollback()
        raise
