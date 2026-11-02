"""SQLite state: parsed facts, imported prices, macro observations, ledger.

Every fact row carries provenance (source, ingested_at) and, where the source
gives it, an availability timestamp (available_at) for point-in-time queries.
"""

import sqlite3
import threading

from . import config

_DB_PATH = config.STATE_DIR / "personalbb.sqlite"
_local = threading.local()
_init_lock = threading.Lock()
_initialized: set[str] = set()  # database files whose schema is current in this process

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
# CREATE ... IF NOT EXISTS, so they must not assume any table exists, and they must be idempotent: a step runs
# again if the worker stops between the step and the version bump.
MIGRATIONS = (_m1_fact_key,)


def _migrate(conn: sqlite3.Connection) -> None:
    """Bring an existing database up to SCHEMA. Must run before SCHEMA's CREATE ... IF NOT EXISTS."""
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version == 0 and conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone() is None:
        # A new database: SCHEMA creates it in its current shape, there is nothing to convert.
        conn.execute(f"PRAGMA user_version = {len(MIGRATIONS)}")
        return
    if version > len(MIGRATIONS):
        # Written by a newer worker (an update rolled back). Refusing would lock the user out of their own data,
        # and the steps so far only add or re-key, so keep going.
        print(f"store: database schema v{version} is newer than this worker's v{len(MIGRATIONS)}", flush=True)
        return
    for n in range(version, len(MIGRATIONS)):
        MIGRATIONS[n](conn)
        conn.execute(f"PRAGMA user_version = {n + 1}")
        conn.commit()


def _prepare(conn: sqlite3.Connection) -> None:
    """WAL, migrations and SCHEMA once per database file and process: every new thread used to repeat them all
    on its own connection, and two threads switching a fresh file to WAL at once could fail."""
    key = str(_DB_PATH)
    with _init_lock:
        if key in _initialized:
            return
        conn.execute("PRAGMA journal_mode=WAL")
        _migrate(conn)
        conn.executescript(SCHEMA)
        _initialized.add(key)


def db() -> sqlite3.Connection:
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = sqlite3.connect(_DB_PATH, timeout=30)
        conn.row_factory = sqlite3.Row
        _prepare(conn)
        _local.conn = conn
    return conn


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
    db().execute("INSERT OR REPLACE INTO kv(k, v) VALUES (?, ?)", (k, v))
    db().commit()
