"""TSSTORE (PL-1): the personal "ticker plant" — a collector that captures, on a schedule, what free sources will not
serve again later, into an append-only local time-series store with stable ids. Layout, formats, the contract with
the Supabase mirror (PL-2), budget, retention and gaps: docs/tsstore.md.

  store root      config.DATA_DIR / "tsstore"
  partitions      <dataset>/<yyyy>/<mm>/<dataset>-<yyyy>-<mm>-<dd>[-<part>].csv.gz   (part >= 2: a later version)
  catalogue       tsstore/catalogue.sqlite (own SQLite file, never personalbb.sqlite)
  file format     "csv.gz": gzip (mtime 0, so equal content gives equal bytes) of UTF-8 CSV with a header row, rows
                  sorted by (sec_id, ts); "parquet" only after an optional compaction through the `bigdata` pack

Datasets are declared in DATASETS (one entry each). Capture kinds: "intraday" (the finest interval each free source
gives, through intraday.fetch — never MetaTrader 5 — with net.py's throttles, breakers and download cap) and "eod"
(the end-of-day quote row of quotes.py / the price path). Derived datasets (bars_5m, bars_1h) are written only by the
retention roll-ups. A future source (a stream) writes through append().

Nothing captures in fixtures mode or under PERSONALBB_PROFILE test/dev (unless PERSONALBB_TEST_TSSTORE=1), and nothing
captures while the settings switch (`settings:tsstore`, kv) is off. Gaps are recorded, never filled with estimates.
"""

import contextlib
import csv
import gzip
import hashlib
import io
import json
import os
import re
import sqlite3
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import config, store

OWN_DATABASE = "tsstore/catalogue.sqlite"  # schema.py: DDL here is for that file, not personalbb.sqlite

CATALOGUE_VERSION = 1
FORMAT_CSV = "csv.gz"
FORMAT_PARQUET = "parquet"
SETTINGS_KEY = "settings:tsstore"
GIB = 1024 ** 3
DEFAULT_BUDGET = 8 * GIB
MIN_BUDGET = 256 * 1024 ** 2
BUDGET_TARGET = 0.9          # enforcement trims to 90 % of the budget, so it does not run on every pass
MAX_SECURITIES = 300         # watched ids captured at most (the rest are reported as skipped)
LOOP_SECONDS = 300           # the collector wakes up every 5 minutes (or when kicked)
START_DELAY = 120            # first pass two minutes after the worker started
PASS_SECONDS = 1200          # one pass stops fetching after 20 minutes; the next one goes on
REQUEST_GAP = 1.0            # seconds between two collector fetches (on top of net.MIN_INTERVAL per source)
YIELD_WAIT = 30.0            # seconds the collector waits for interactive downloads to finish before deferring
FLUSH_EVERY = 25             # securities between two writes of the open partitions
CLOSE_GRACE = 30 * 3600      # a day is closed this long after its UTC end (US after-hours cross midnight) ...
DATA_READY = 6 * 3600        # ... once a complete pass ran at least this long after the day's end
MAX_OPEN = 7 * 86400         # ... and anyway after a week (no free source serves 1-minute bars older than that)
SOURCE_DEPTH = 6 * 86400     # how far back the free sources still serve 1-minute bars (Yahoo: 7 days)
SUPERSEDED_KEEP = 7 * 86400  # superseded files stay on disk a week (for the mirror), then are removed (logged)
GAP_TOLERANCE = 120          # uncovered slivers shorter than this (seconds) are not gaps
RETRY_BASE = 1800            # a failed fetch is retried after 30 min, doubling, at most RETRY_MAX
RETRY_MAX = 6 * 3600
INELIGIBLE_RETRY = 7 * 86400
CRYPTO_EVERY = 6 * 3600      # 24/7 markets: a fetch of the last 24 h every 6 h
SESSION_MARGIN = 1800        # a session is captured 30 min after its capture window ends (delayed sources)
EOD_MAX_TRIES = 3            # an EOD row whose date lags the session is asked again at most this often
US_PER_HOUR = 30             # US EOD rows per hour at most (the price path may use Tiingo's free hourly budget)
RUN_LOG_DAYS = 400           # run_log rows older than this are deleted (gap reasons look back SOURCE_DEPTH only)
READ_MAX_DAYS = {60: 31, 300: 400, 3600: 3700, 86400: 40000}

_lock = threading.RLock()           # catalogue + file writes of this process
_io_lock = threading.RLock()        # a file is never replaced while this process reads it (Windows sharing rules)
_kick = threading.Event()
_state: dict = {"poller": False, "last_error": None, "running": False, "lock": None, "lock_error": None,
                "recovered": False, "last_pass": None, "over_budget": False, "deferred": 0}
_now = time.time                    # patched by tests
_sleep = time.sleep


# ------------------------------------------------------------------ datasets (declarative)

@dataclass(frozen=True)
class Retention:
    keep_days: int | None            # None: kept for good (unless the budget forces it)
    then: str = "keep"               # "rollup" into `into`, or "drop"
    into: str | None = None


@dataclass(frozen=True)
class Dataset:
    id: str
    title: str
    kind: str                        # "bars" | "eod"
    columns: tuple
    capture: str | None              # "intraday" | "eod" | None (derived by roll-ups only)
    retention: Retention
    interval: int | None = None      # bar seconds
    schema_version: int = 1
    sources: tuple = ()
    personal: bool = True            # what is stored follows the user's watch lists and ledger
    budget_order: int = 0            # who gives way first when over budget (lower first)
    notes: str = ""


BAR_COLUMNS = (("sec_id", "str"), ("ts", "int"), ("open", "num"), ("high", "num"), ("low", "num"), ("close", "num"),
               ("volume", "num"), ("n", "int"), ("src", "str"), ("cap", "int"))
EOD_COLUMNS = (("sec_id", "str"), ("ts", "int"), ("session", "str"), ("last", "num"), ("prev", "num"),
               ("chg", "num"), ("pct", "num"), ("open", "num"), ("high", "num"), ("low", "num"), ("volume", "num"),
               ("quote_time", "str"), ("currency", "str"), ("src", "str"), ("cap", "int"))
INTRADAY_SOURCES = ("brapi (token) / Yahoo (B3)", "Yahoo with pre/post-market (US)", "Coinbase / Binance (crypto)",
                    "Hyperliquid / Polymarket perps", "Yahoo (YF, FX, commodities, indices)")

DATASETS: dict[str, Dataset] = {d.id: d for d in (
    Dataset("bars_1m", "Barras de 1 minuto / 1-minute bars", "bars", BAR_COLUMNS, "intraday",
            Retention(365, "rollup", "bars_5m"), interval=60, sources=INTRADAY_SOURCES, budget_order=0,
            notes="the finest interval the free sources serve, for a few days only"),
    Dataset("bars_5m", "Barras de 5 minutos (de 1 min) / 5-minute bars (from 1 min)", "bars", BAR_COLUMNS, None,
            Retention(5 * 365, "rollup", "bars_1h"), interval=300, sources=("roll-up of bars_1m",), budget_order=1),
    Dataset("bars_1h", "Barras de 1 hora (de 5 min) / 1-hour bars (from 5 min)", "bars", BAR_COLUMNS, None,
            Retention(None), interval=3600, sources=("roll-up of bars_5m",), budget_order=2),
    Dataset("eod_quote", "Cotação de fechamento / end-of-day quote", "eod", EOD_COLUMNS, "eod",
            Retention(None), interval=86400, sources=("quotes.py / price path (brapi, COTAHIST, Tiingo, Finnhub, "
                                                      "Coinbase, macroseries…)",), budget_order=3),
)}

# Short codes of the source labels the worker's functions return (row column `src`).
SOURCE_CODES = {"brapi": "brapi", "Tiingo IEX": "tiingo_iex", "Coinbase": "coinbase", "Binance": "binance"}


def source_code(label: str | None) -> str:
    if not label:
        return ""
    if label in SOURCE_CODES:
        return SOURCE_CODES[label]
    low = label.lower()
    if low.startswith("yahoo"):
        return "yahoo"
    return re.sub(r"[^a-z0-9]+", "_", low).strip("_")[:24]


# ------------------------------------------------------------------ paths and catalogue

def root() -> Path:
    return config.DATA_DIR / "tsstore"


def db_path() -> Path:
    return config.DATA_DIR / OWN_DATABASE


# The catalogue's tables and indexes (built into DDL by _ddl(): this file's own database, never personalbb.sqlite, so
# no literal statement here is read as state-database DDL by the catalogue / exposure scanners — as sdr.py, cnpjdb.py).
TABLES = {
    "meta": "k TEXT PRIMARY KEY, v TEXT NOT NULL",
    "dataset": "id TEXT PRIMARY KEY, title TEXT NOT NULL, kind TEXT NOT NULL, schema_version INTEGER NOT NULL, columns TEXT NOT NULL, retention TEXT NOT NULL, sources TEXT NOT NULL, personal INTEGER NOT NULL, interval_s INTEGER, updated_at TEXT NOT NULL",
    "partition": "path TEXT PRIMARY KEY, dataset TEXT NOT NULL, day TEXT NOT NULL, part INTEGER NOT NULL DEFAULT 1, state TEXT NOT NULL CHECK (state IN ('open', 'closed', 'superseded', 'dropped')), format TEXT NOT NULL, bytes INTEGER NOT NULL, rows INTEGER NOT NULL, sha256 TEXT, min_ts TEXT, max_ts TEXT, closed_at TEXT, schema_version INTEGER NOT NULL, superseded_by TEXT, origin TEXT NOT NULL, file_present INTEGER NOT NULL DEFAULT 1, changed_at TEXT NOT NULL, seq INTEGER NOT NULL",
    "coverage": "dataset TEXT NOT NULL, sec_id TEXT NOT NULL, day TEXT NOT NULL, start_ts INTEGER NOT NULL, end_ts INTEGER NOT NULL, rows INTEGER NOT NULL, source TEXT, captured_at TEXT NOT NULL, PRIMARY KEY (dataset, sec_id, day, start_ts)",
    "day_state": "dataset TEXT NOT NULL, day TEXT NOT NULL, state TEXT NOT NULL, closed_at TEXT, gaps INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (dataset, day)",
    "gap": "id INTEGER PRIMARY KEY AUTOINCREMENT, dataset TEXT NOT NULL, sec_id TEXT NOT NULL, day TEXT NOT NULL, start_ts INTEGER NOT NULL, end_ts INTEGER NOT NULL, reason TEXT NOT NULL, detail TEXT, recorded_at TEXT NOT NULL, filled_at TEXT, filled_rows INTEGER, seq INTEGER NOT NULL",
    "attempt": "dataset TEXT NOT NULL, sec_id TEXT NOT NULL, last_try REAL, last_ok REAL, fails INTEGER NOT NULL DEFAULT 0, last_error TEXT, error_at REAL, ineligible INTEGER NOT NULL DEFAULT 0, target TEXT, tries INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (dataset, sec_id)",
    "watch_span": "sec_id TEXT NOT NULL, first_day TEXT NOT NULL, last_day TEXT NOT NULL, open INTEGER NOT NULL, why TEXT, PRIMARY KEY (sec_id, first_day)",
    "id_map": "sec_id TEXT NOT NULL, ticker TEXT NOT NULL, market TEXT NOT NULL, isin TEXT NOT NULL, figi TEXT NOT NULL, cnpj TEXT NOT NULL, cik TEXT NOT NULL, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, seq INTEGER NOT NULL, PRIMARY KEY (sec_id, isin, figi, cnpj, cik)",
    "retention_log": "id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, action TEXT NOT NULL, dataset TEXT NOT NULL, path TEXT, day TEXT, rows INTEGER, bytes INTEGER, into_path TEXT, reason TEXT NOT NULL, detail TEXT",
    "run_log": "id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, started_at REAL NOT NULL, ended_at REAL, complete INTEGER NOT NULL DEFAULT 0, secs INTEGER, ok INTEGER, failed INTEGER, deferred INTEGER, rows INTEGER, note TEXT",
    "pending_write": "path TEXT PRIMARY KEY, action TEXT NOT NULL, detail TEXT NOT NULL, started_at TEXT NOT NULL",
}
INDEXES = {
    "ix_partition_seq": "partition(seq)",
    "ix_partition_day": "partition(dataset, day)",
    "ix_gap_sec": "gap(dataset, sec_id, day)",
}


def _ddl() -> str:
    return ";\n".join([f"CREATE TABLE IF NOT EXISTS {n} ({c})" for n, c in TABLES.items()] +
                       [f"CREATE INDEX IF NOT EXISTS {n} ON {c}" for n, c in INDEXES.items()]) + ";"

_conns: dict[str, sqlite3.Connection] = {}


def _db() -> sqlite3.Connection:
    """The catalogue (created on first use). One connection per thread; every write holds _lock."""
    key = f"{threading.get_ident()}:{db_path()}"
    conn = _conns.get(key)
    if conn is None:
        db_path().parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db_path(), timeout=30, isolation_level=None, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        with _lock:
            conn.executescript(_ddl())
            _register_datasets(conn)
        _conns[key] = conn
    return conn


def close() -> None:
    """Close this process's catalogue connections (tests switch DATA_DIR)."""
    for k in list(_conns):
        with contextlib.suppress(Exception):
            _conns.pop(k).close()


@contextlib.contextmanager
def _txn(conn: sqlite3.Connection | None = None):
    conn = conn or _db()
    with _lock:
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")


def _seq(conn) -> int:
    """Next value of the catalogue-wide change counter (the mirror's cursor). Inside a transaction."""
    conn.execute("INSERT INTO meta(k, v) VALUES ('seq', '0') ON CONFLICT(k) DO NOTHING")
    conn.execute("UPDATE meta SET v = CAST(v AS INTEGER) + 1 WHERE k = 'seq'")
    return int(conn.execute("SELECT v FROM meta WHERE k = 'seq'").fetchone()[0])


def _meta_get(k: str, default=None):
    r = _db().execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
    return r[0] if r else default


def _meta_set(conn, k: str, v) -> None:
    conn.execute("INSERT INTO meta(k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v", (k, str(v)))


def _iso(ts: float | None) -> str | None:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _now_iso() -> str:
    return _iso(_now())


def _register_datasets(conn) -> None:
    now = _iso(time.time())
    for d in DATASETS.values():
        ret = {"keep_days": d.retention.keep_days, "then": d.retention.then, "into": d.retention.into}
        cols = [{"name": n, "type": t} for n, t in d.columns]
        conn.execute(
            "INSERT INTO dataset(id, title, kind, schema_version, columns, retention, sources, personal, interval_s, "
            "updated_at) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET title=excluded.title, "
            "kind=excluded.kind, schema_version=excluded.schema_version, columns=excluded.columns, "
            "retention=excluded.retention, sources=excluded.sources, personal=excluded.personal, "
            "interval_s=excluded.interval_s, updated_at=CASE WHEN dataset.columns = excluded.columns AND "
            "dataset.retention = excluded.retention AND dataset.title = excluded.title THEN dataset.updated_at "
            "ELSE excluded.updated_at END",
            (d.id, d.title, d.kind, d.schema_version, json.dumps(cols), json.dumps(ret), json.dumps(list(d.sources)),
             int(d.personal), d.interval, now))


def partition_path(dataset: str, day: str, part: int = 1, fmt: str = FORMAT_CSV) -> str:
    """Relative path (forward slashes) of a partition file: <dataset>/<yyyy>/<mm>/<dataset>-<yyyy>-<mm>-<dd>[-<part>]."""
    y, m, _ = day.split("-")
    suffix = "" if part == 1 else f"-{part}"
    return f"{dataset}/{y}/{m}/{dataset}-{day}{suffix}.{fmt}"


_PATH_RE = re.compile(r"^([a-z0-9_]+)/(\d{4})/(\d{2})/\1-(\d{4}-\d{2}-\d{2})(?:-(\d+))?\.(csv\.gz|parquet)$")


def parse_path(rel: str) -> tuple[str, str, int, str] | None:
    """(dataset, day, part, format) of a partition path, or None for anything else (and for traversal tricks)."""
    m = _PATH_RE.match(rel or "")
    if not m or m.group(4)[:4] != m.group(2) or m.group(4)[5:7] != m.group(3):
        return None
    return m.group(1), m.group(4), int(m.group(5) or 1), m.group(6)


def _abs(rel: str) -> Path:
    return root() / Path(*rel.split("/"))


# ------------------------------------------------------------------ file format

def _cell(v, typ: str) -> str:
    if v is None:
        return ""
    if typ == "num":
        f = float(v)
        if f != f or f in (float("inf"), float("-inf")):
            return ""
        if f.is_integer() and abs(f) < 1e15:
            return str(int(f))
        return repr(f)
    if typ == "int":
        return str(int(v))
    return str(v)


def _parse(s: str, typ: str):
    if s == "":
        return None
    if typ == "int":
        return int(s)
    if typ == "num":
        return float(s)
    return s


def encode(ds: Dataset, rows: list[dict]) -> bytes:
    """Rows (dicts) -> csv.gz bytes: header, then rows sorted by (sec_id, ts); gzip with mtime 0 (deterministic)."""
    names = [n for n, _ in ds.columns]
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(names)
    for r in sorted(rows, key=lambda r: (r["sec_id"], r["ts"])):
        w.writerow([_cell(r.get(n), t) for n, t in ds.columns])
    return gzip.compress(buf.getvalue().encode("utf-8"), compresslevel=9, mtime=0)


def decode(ds: Dataset, data: bytes, sec_id: str | None = None) -> list[dict]:
    """csv.gz bytes -> rows (dicts). Columns are read by the header's names (a later schema may add columns)."""
    text = gzip.decompress(data).decode("utf-8")
    rd = csv.reader(io.StringIO(text))
    header = next(rd, None) or []
    types = dict(ds.columns)
    out = []
    for rec in rd:
        if not rec:
            continue
        if sec_id is not None and rec[0] != sec_id:
            continue
        out.append({h: _parse(v, types.get(h, "str")) for h, v in zip(header, rec)})
    return out


def _decode_any(ds: Dataset, rel: str, data: bytes, sec_id: str | None = None) -> list[dict]:
    if rel.endswith(".parquet"):
        return _parquet_rows(ds, _abs(rel), sec_id)
    return decode(ds, data, sec_id)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_atomic(path: Path, data: bytes) -> None:
    """Temp file in the same folder, fsync, then rename over the target: a crash leaves the old file or the new one,
    never a torn one. The catalogue row is written only after this returns."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        with _io_lock:
            for i in range(20):  # another process may hold the file open for a moment (Windows sharing rules)
                try:
                    os.replace(tmp, path)
                    break
                except PermissionError:
                    if i == 19:
                        raise
                    _sleep(0.05)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    if os.name != "nt":  # make the rename itself durable where a folder can be fsynced
        with contextlib.suppress(OSError):
            dfd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)


def _read_bytes(rel: str) -> bytes:
    with _io_lock:
        return _abs(rel).read_bytes()


def _unlink(rel: str) -> None:
    with _io_lock:
        with contextlib.suppress(FileNotFoundError):
            _abs(rel).unlink()


def _bounds(ds: Dataset, rows: list[dict]) -> tuple[str | None, str | None]:
    if not rows:
        return None, None
    ts = [r["ts"] for r in rows]
    return _iso(min(ts)), _iso(max(ts))


# ------------------------------------------------------------------ settings

def _default_settings() -> dict:
    return {"enabled": False, "budget_bytes": DEFAULT_BUDGET, "retention_days": {}, "extra": [], "exclude": [],
            "max_securities": MAX_SECURITIES, "read_hook": True, "compact_parquet": False}


def settings() -> dict:
    s = _default_settings()
    try:
        raw = json.loads(store.kv_get(SETTINGS_KEY) or "null")
    except (ValueError, sqlite3.Error):
        raw = None
    if isinstance(raw, dict):
        s.update({k: raw[k] for k in s if k in raw})
    return s


def clean_settings(body: dict) -> dict:
    out = {}
    if "enabled" in body:
        out["enabled"] = bool(body["enabled"])
    if "budget_gib" in body or "budget_bytes" in body:
        b = float(body["budget_gib"]) * GIB if "budget_gib" in body else float(body["budget_bytes"])
        if not (b == b) or b < MIN_BUDGET or b > 4096 * GIB:
            raise ValueError("orçamento deve ficar entre 0,25 e 4096 GiB / budget must be between 0.25 and 4096 GiB")
        out["budget_bytes"] = int(b)
    if "retention_days" in body:
        rd = body["retention_days"] or {}
        if not isinstance(rd, dict):
            raise ValueError("retention_days deve ser um objeto {dataset: dias} / retention_days must be an object")
        clean = {}
        for k, v in rd.items():
            if k not in DATASETS or DATASETS[k].retention.then == "keep":
                raise ValueError(f"dataset sem retenção ajustável: {k} / dataset without adjustable retention: {k}")
            if v is None:
                continue
            v = int(v)
            if v < 7 or v > 36500:
                raise ValueError("retenção entre 7 e 36500 dias / retention between 7 and 36500 days")
            clean[k] = v
        out["retention_days"] = clean
    for k in ("extra", "exclude"):
        if k in body:
            ids = body[k] or []
            if isinstance(ids, str):
                ids = re.split(r"[,\s]+", ids)
            out[k] = sorted({_canon(str(i)) for i in ids if str(i).strip() and _ID_RE.match(str(i).strip())})[:500]
    if "max_securities" in body:
        n = int(body["max_securities"])
        if n < 1 or n > 2000:
            raise ValueError("max_securities entre 1 e 2000 / max_securities between 1 and 2000")
        out["max_securities"] = n
    for k in ("read_hook", "compact_parquet"):
        if k in body:
            out[k] = bool(body[k])
    return out


def save_settings(body: dict) -> dict:
    s = {**settings(), **clean_settings(body)}
    store.kv_set(SETTINGS_KEY, json.dumps(s))
    if s["enabled"]:
        _kick.set()
    return s


def keep_days(ds: Dataset, s: dict | None = None) -> int | None:
    s = s or settings()
    return (s.get("retention_days") or {}).get(ds.id, ds.retention.keep_days)


def auto_off() -> str | None:
    """Why the collector never starts by itself in this process, else None."""
    if config.MODE == "fixtures":
        return "modo fixtures / fixtures mode"
    prof = os.environ.get("PERSONALBB_PROFILE", "").strip().lower()
    if prof in ("test", "dev") and os.environ.get("PERSONALBB_TEST_TSSTORE", "").strip() != "1":
        return (f"perfil {prof}: coleta desligada (PERSONALBB_TEST_TSSTORE=1 liga) / "
                f"{prof} profile: collection off (PERSONALBB_TEST_TSSTORE=1 turns it on)")
    return None


# ------------------------------------------------------------------ securities: ids, calendars, watch set

_ID_RE = re.compile(r"^[A-Za-z0-9._\-=^]{1,32}$")


def _canon(raw: str) -> str:
    """The worker's stable security id (what /api/prices takes): markets.route()'s id, the B3 ticker upper-cased."""
    s = raw.strip().upper()
    try:
        from . import markets
        r = markets.route(s)
    except Exception:  # noqa: BLE001
        r = None
    return r.id if r is not None else s


def calendar_of(sec_id: str) -> str | None:
    """"B3", "US", "24x7", "weekday" (sessions not modelled: whole UTC weekdays), or None (no intraday market)."""
    from . import intraday, markets
    r = markets.route(sec_id)
    if r is None:
        return "B3"
    if r.id == "IBOV.IDX":
        return "B3"
    if r.market == "US":
        return "US"
    if r.market in ("CRYPTO", "PERP"):
        return "24x7"
    if r.market == "YF":
        return "weekday"
    if markets.is_macro(r):
        return "weekday" if r.id in intraday.YAHOO_MACRO else None
    return None


def _day_bounds(day: str) -> tuple[int, int]:
    d = date.fromisoformat(day)
    start = int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())
    return start, start + 86400


def _utc_day(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).date().isoformat()


def sessions(cal: str, day: str) -> list[tuple[int, int]]:
    """Regular session(s) of a UTC day as Unix-second intervals: what a gap is measured against."""
    from . import markethours
    d = date.fromisoformat(day)
    ds, de = _day_bounds(day)
    if cal == "B3":
        s = markethours._sessions("B3", d)
    elif cal == "US":
        s = markethours._sessions("NYSE", d)
    elif cal == "weekday":
        return [(ds, de)] if d.weekday() < 5 else []
    elif cal == "24x7":
        return [(ds, de)]
    else:
        return []
    return [(int(s[0].timestamp()), int(s[1].timestamp()))] if s else []


def capture_window(cal: str, day: str) -> tuple[int, int] | None:
    """What the source serves for a local session day (US includes pre/post market, captured through Yahoo)."""
    from . import markethours
    d = date.fromisoformat(day)
    if cal == "US":
        if not markethours._sessions("NYSE", d):
            return None
        tz = markethours._ny(d)
        return (int(datetime(d.year, d.month, d.day, 4, tzinfo=tz).timestamp()),
                int(datetime(d.year, d.month, d.day, 20, tzinfo=tz).timestamp()))
    s = sessions(cal, day)
    if not s:
        return None
    if cal == "B3":
        return s[0][0], s[0][1] + 900  # closing call / last delayed minutes
    return s[0]


def last_completed_window(cal: str, now: float) -> tuple[str, tuple[int, int]] | None:
    """(session day, window) of the latest capture window that ended SESSION_MARGIN before now."""
    today = datetime.fromtimestamp(now, timezone.utc).date()
    for i in range(0, 12):
        day = (today - timedelta(days=i)).isoformat()
        w = capture_window(cal, day)
        if w and w[1] + SESSION_MARGIN <= now:
            return day, w
    return None


def _local_ids(sec_id: str) -> dict:
    """Ids resolved from local tables and caches only (no network): ISIN / CNPJ / CVM code from `security`, CIK from
    `us_security`, FIGI from an OpenFIGI answer secmaster already cached. Blank when unknown."""
    from . import markets
    r = markets.route(sec_id)
    out = {"ticker": sec_id, "market": "B3" if r is None else r.market, "isin": "", "figi": "", "cnpj": "", "cik": ""}
    if r is not None:
        out["ticker"] = r.symbol
    try:
        if r is None:
            row = store.one("SELECT isin, cnpj FROM security WHERE ticker=? ORDER BY isin IS NULL LIMIT 1", (sec_id,))
            if row:
                out["isin"] = row.get("isin") or ""
                out["cnpj"] = re.sub(r"\D", "", row.get("cnpj") or "")
        elif r.market == "US":
            row = store.one("SELECT cik FROM us_security WHERE ticker=? LIMIT 1", (r.symbol,))
            if row and row.get("cik") is not None:
                out["cik"] = str(row["cik"])
    except sqlite3.Error:  # table not created yet (nothing loaded): unknown, never fetched here
        pass
    keys = [f"secm:figi:ID_ISIN:{out['isin']}:%"] if out["isin"] else []
    keys.append(f"secm:figi:TICKER:{out['ticker']}:%")
    try:
        for k in keys:
            hit = store.one("SELECT v FROM kv WHERE k LIKE ? LIMIT 1", (k,))
            data = (json.loads(hit["v"]) or {}).get("data") if hit else None
            for x in data or []:
                f = isinstance(x, dict) and (x.get("compositeFIGI") or x.get("figi"))
                if f:
                    out["figi"] = f
                    break
            if out["figi"]:
                break
    except (sqlite3.Error, ValueError, AttributeError):
        pass
    return out


def _ledger_held() -> list[str]:
    """Tickers with an open quantity, replayed from the ledger's entries (quantities only: no prices, no PTAX)."""
    try:
        from . import ledger
        qty: dict[str, float] = {}
        for e in ledger._active():
            t = e.get("ticker")
            if not t:
                continue
            if e["kind"] == "BUY":
                qty[t] = qty.get(t, 0.0) + (e.get("qty") or 0)
            elif e["kind"] == "SELL":
                qty[t] = qty.get(t, 0.0) - (e.get("qty") or 0)
            elif e["kind"] == "SPLIT" and e.get("price"):
                qty[t] = qty.get(t, 0.0) * e["price"]
        return [t for t, q in qty.items() if abs(q) > 1e-9]
    except Exception:  # noqa: BLE001 — an empty or read-only ledger: nothing held
        return []


def _table_ids(sql: str) -> list[str]:
    try:
        return [r["t"] for r in store.rows(sql) if r.get("t")]
    except sqlite3.Error:
        return []


def watch_set(s: dict | None = None) -> dict:
    """The securities the user follows: W lists (as synced to ALRT, alert_watch), open ledger positions, enabled SALT
    rules with a ticker, plus `extra`, minus `exclude`. {ids: [...], why: {id: [reasons]}, skipped: [...]}."""
    s = s or settings()
    why: dict[str, list[str]] = {}
    for reason, ids in (("holding", _ledger_held()),
                        ("watchlist", _table_ids("SELECT ticker AS t FROM alert_watch")),
                        ("alert", _table_ids("SELECT DISTINCT ticker AS t FROM salt_rule WHERE enabled=1 AND "
                                             "kind IN ('above','below','move','high52','low52','volume','tech')")),
                        ("extra", list(s.get("extra") or []))):
        for raw in ids:
            if not raw or not _ID_RE.match(str(raw)):
                continue
            sid = _canon(str(raw))
            if sid.endswith(".CIX"):
                continue  # a custom index is a formula over other series, not a market
            why.setdefault(sid, [])
            if reason not in why[sid]:
                why[sid].append(reason)
    excl = set(s.get("exclude") or [])
    order = {"holding": 0, "alert": 1, "watchlist": 2, "extra": 3}
    ids = sorted((i for i in why if i not in excl), key=lambda i: (min(order[w] for w in why[i]), i))
    cap = int(s.get("max_securities") or MAX_SECURITIES)
    return {"ids": ids[:cap], "why": why, "skipped": ids[cap:], "excluded": sorted(excl & set(why))}


def _update_watch(conn, ids: list[str], why: dict, now: float) -> None:
    today = _utc_day(now)
    open_ = {r["sec_id"]: r["first_day"] for r in conn.execute("SELECT sec_id, first_day FROM watch_span WHERE open=1")}
    for sid in ids:
        if sid in open_:
            conn.execute("UPDATE watch_span SET last_day=?, why=? WHERE sec_id=? AND first_day=?",
                         (today, ",".join(why.get(sid, [])), sid, open_[sid]))
        else:
            conn.execute("INSERT INTO watch_span(sec_id, first_day, last_day, open, why) VALUES (?,?,?,1,?) "
                         "ON CONFLICT(sec_id, first_day) DO UPDATE SET last_day=excluded.last_day, open=1",
                         (sid, today, today, ",".join(why.get(sid, []))))
    for sid in set(open_) - set(ids):
        conn.execute("UPDATE watch_span SET open=0 WHERE sec_id=? AND open=1", (sid,))


def _record_ids(conn, sec_id: str, now: float) -> None:
    ids = _local_ids(sec_id)
    day = _utc_day(now)
    key = (sec_id, ids["isin"], ids["figi"], ids["cnpj"], ids["cik"])
    hit = conn.execute("SELECT last_seen FROM id_map WHERE sec_id=? AND isin=? AND figi=? AND cnpj=? AND cik=?",
                       key).fetchone()
    if hit and hit[0] == day:
        return
    if hit:
        conn.execute("UPDATE id_map SET last_seen=?, ticker=?, market=?, seq=? WHERE sec_id=? AND isin=? AND figi=? "
                     "AND cnpj=? AND cik=?", (day, ids["ticker"], ids["market"], _seq(conn), *key))
    else:
        conn.execute("INSERT INTO id_map(sec_id, ticker, market, isin, figi, cnpj, cik, first_seen, last_seen, seq) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?)", (sec_id, ids["ticker"], ids["market"], ids["isin"], ids["figi"],
                                                      ids["cnpj"], ids["cik"], day, day, _seq(conn)))


# ------------------------------------------------------------------ writing partitions

def _live(conn, dataset: str, day: str) -> sqlite3.Row | None:
    """The current (open or closed, file present) partition of a dataset's day."""
    return conn.execute("SELECT * FROM partition WHERE dataset=? AND day=? AND state IN ('open','closed') "
                        "ORDER BY part DESC LIMIT 1", (dataset, day)).fetchone()


def _merge(old: list[dict], new: list[dict], overwrite: bool) -> tuple[list[dict], int, int]:
    """Union keyed by (sec_id, ts). overwrite: a new value replaces the stored one (an open partition: the source's
    latest word, e.g. the bar still forming); else the first capture stays. (rows, added, changed)."""
    out = {(r["sec_id"], r["ts"]): r for r in old}
    added = changed = 0
    for r in new:
        k = (r["sec_id"], r["ts"])
        cur = out.get(k)
        if cur is None:
            out[k] = r
            added += 1
        elif overwrite and any(cur.get(c) != r.get(c) for c in r if c != "cap"):
            out[k] = r
            changed += 1
    return list(out.values()), added, changed


def _pending(conn, rel: str, action: str, detail: dict) -> None:
    conn.execute("INSERT OR REPLACE INTO pending_write(path, action, detail, started_at) VALUES (?,?,?,?)",
                 (rel, action, json.dumps(detail), _now_iso()))


def _write_partition(dataset: str, day: str, rows: list[dict], origin: str = "capture",
                     close_now: bool = False) -> dict:
    """Merge rows into a dataset's day: the open partition is rewritten (temp + fsync + rename); a closed one is never
    touched — rows it lacks make a new version (part + 1) that supersedes it. Returns {path, added, changed}."""
    ds = DATASETS[dataset]
    conn = _db()
    with _lock:
        cur = _live(conn, dataset, day)
        if cur is not None and cur["format"] != FORMAT_CSV and cur["state"] == "open":
            raise RuntimeError(f"{cur['path']}: open partition in {cur['format']}")
        old = _decode_any(ds, cur["path"], _read_bytes(cur["path"])) if cur is not None else []
        is_open = cur is not None and cur["state"] == "open"
        if cur is None and not close_now:  # a day already closed (gaps recorded) gets its late rows as a closed file
            close_now = bool(conn.execute("SELECT 1 FROM day_state WHERE dataset=? AND day=? AND state='closed'",
                                          (dataset, day)).fetchone())
        merged, added, changed = _merge(old, rows, overwrite=is_open or cur is None)
        if cur is not None and not added and not changed:
            return {"path": cur["path"], "added": 0, "changed": 0}
        if is_open:
            rel, part = cur["path"], cur["part"]
            action, detail = "update_open", {}
        else:
            last = conn.execute("SELECT MAX(part) FROM partition WHERE dataset=? AND day=?", (dataset, day)).fetchone()[0]
            part = (last or 0) + 1
            rel = partition_path(dataset, day, part)
            action = "new_version" if cur is not None else ("new_closed" if close_now else "new_open")
            detail = {"supersedes": cur["path"]} if cur is not None else {}
        detail.update({"dataset": dataset, "day": day, "part": part, "origin": origin})
        with _txn(conn):
            _pending(conn, rel, action, detail)
        data = encode(ds, merged)
        _write_atomic(_abs(rel), data)
        with _txn(conn):
            _apply_written(conn, rel, data, merged, action, detail)
        return {"path": rel, "added": added, "changed": changed}


def _apply_written(conn, rel: str, data: bytes, rows: list[dict], action: str, detail: dict) -> None:
    """Catalogue side of a file write (also replayed by recovery after a crash between the rename and here)."""
    ds = DATASETS[detail["dataset"]]
    lo, hi = _bounds(ds, rows)
    now = _now_iso()
    closed = action in ("new_version", "new_closed")
    state = "closed" if closed else "open"
    conn.execute(
        "INSERT INTO partition(path, dataset, day, part, state, format, bytes, rows, sha256, min_ts, max_ts, closed_at, "
        "schema_version, superseded_by, origin, file_present, changed_at, seq) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,?,1,?,?) "
        "ON CONFLICT(path) DO UPDATE SET state=excluded.state, bytes=excluded.bytes, rows=excluded.rows, "
        "sha256=excluded.sha256, min_ts=excluded.min_ts, max_ts=excluded.max_ts, closed_at=excluded.closed_at, "
        "file_present=1, changed_at=excluded.changed_at, seq=excluded.seq",
        (rel, ds.id, detail["day"], detail["part"], state, FORMAT_CSV, len(data), len(rows),
         _sha(data) if closed else None, lo, hi, now if closed else None, ds.schema_version, detail.get("origin", "capture"),
         now, _seq(conn)))
    if detail.get("supersedes"):
        conn.execute("UPDATE partition SET state='superseded', superseded_by=?, changed_at=?, seq=? WHERE path=?",
                     (rel, now, _seq(conn), detail["supersedes"]))
    conn.execute("DELETE FROM pending_write WHERE path=?", (rel,))


def _add_coverage(conn, dataset: str, sec_id: str, day: str, start: int, end: int, rows: int, source: str) -> None:
    """Union a covered interval into the day's coverage of a security (overlapping or touching intervals merge)."""
    cur = [dict(r) for r in conn.execute("SELECT * FROM coverage WHERE dataset=? AND sec_id=? AND day=?",
                                         (dataset, sec_id, day))]
    keep, s, e, n, src = [], start, end, rows, source
    for c in cur:
        if c["end_ts"] >= s and c["start_ts"] <= e:
            s, e, n = min(s, c["start_ts"]), max(e, c["end_ts"]), max(n, c["rows"])
            src = src or c["source"]
        else:
            keep.append(c)
    conn.execute("DELETE FROM coverage WHERE dataset=? AND sec_id=? AND day=?", (dataset, sec_id, day))
    for c in keep + [{"start_ts": s, "end_ts": e, "rows": n, "source": src, "captured_at": _now_iso()}]:
        conn.execute("INSERT INTO coverage(dataset, sec_id, day, start_ts, end_ts, rows, source, captured_at) "
                     "VALUES (?,?,?,?,?,?,?,?)", (dataset, sec_id, day, c["start_ts"], c["end_ts"], c["rows"],
                                                   c["source"], c["captured_at"]))


def append(dataset: str, rows: list[dict], coverage: list[tuple] = (), source: str = "") -> dict:
    """Write rows into a dataset (the way a future streaming source — MetaTrader 5, a websocket — writes: from its own
    thread, in batches). rows: dicts with the dataset's columns (`sec_id`, `ts` required; `src`, `cap` filled in).
    coverage: (sec_id, start_ts, end_ts, rows) the source vouches it served completely; gaps are measured against it.
    Rows of a closed day make a new version. Returns {written: {day: {...}}, rows}."""
    ds = DATASETS[dataset]
    cap = int(_now())
    by_day: dict[str, list[dict]] = {}
    for r in rows:
        if r.get("sec_id") is None or r.get("ts") is None:
            raise ValueError("rows need sec_id and ts")
        r = {**r, "src": r.get("src") or source, "cap": r.get("cap") or cap}
        day = r["session"] if ds.kind == "eod" and r.get("session") else _utc_day(r["ts"])
        by_day.setdefault(day, []).append(r)
    written = {day: _write_partition(dataset, day, rs) for day, rs in sorted(by_day.items())}
    if coverage:
        conn = _db()
        with _txn(conn):
            for sid, start, end, n in coverage:
                for day, s, e in _split_days(int(start), int(end)):
                    _add_coverage(conn, dataset, sid, day, s, e, n, source)
            _fill_gaps(conn, dataset, {sid for sid, *_ in coverage})
    return {"written": written, "rows": len(rows)}


def _split_days(start: int, end: int) -> list[tuple[str, int, int]]:
    out = []
    s = start
    while s < end:
        day = _utc_day(s)
        de = _day_bounds(day)[1]
        out.append((day, s, min(end, de)))
        s = de
    return out


def _fill_gaps(conn, dataset: str, secs: set) -> None:
    """Gaps of closed days that later captures covered (data a source served late): marked filled, never deleted."""
    for sid in secs:
        for g in conn.execute("SELECT * FROM gap WHERE dataset=? AND sec_id=? AND filled_at IS NULL",
                              (dataset, sid)).fetchall():
            cov = [(c["start_ts"], c["end_ts"], c["rows"]) for c in conn.execute(
                "SELECT * FROM coverage WHERE dataset=? AND sec_id=? AND day=?", (dataset, sid, g["day"]))]
            if cov and not _subtract((g["start_ts"], g["end_ts"]), [(s, e) for s, e, n in cov if n > 0]):
                conn.execute("UPDATE gap SET filled_at=?, filled_rows=?, seq=? WHERE id=?",
                             (_now_iso(), sum(n for *_, n in cov), _seq(conn), g["id"]))


# ------------------------------------------------------------------ capture

def _fetch_intraday(sec_id: str, range_: str) -> tuple[list[dict], str]:
    """1-minute bars through the worker's own source functions (net.py throttles, breakers, download cap), never
    MetaTrader 5, never written to the kv cache."""
    from . import intraday
    out = intraday.fetch(sec_id, "1m", range_, mt5=False, keep=False)
    return out.get("bars") or [], out.get("source") or ""


def _fetch_eod(sec_id: str) -> dict:
    from . import quotes
    return quotes._fetch_row(sec_id)


FETCH = {"intraday": _fetch_intraday, "eod": _fetch_eod}  # tests replace these


def _yield_to_user(deadline: float) -> bool:
    """Wait while interactive downloads are in flight (the collector runs one fetch at a time, outside them).
    False when they lasted past YIELD_WAIT: the security is left for the next pass."""
    from . import admission
    for _ in range(int(YIELD_WAIT / 0.5)):
        if admission.DOWNLOADS.snapshot()["active"] == 0:
            return True
        if _now() > deadline:
            return False
        _sleep(0.5)
    return admission.DOWNLOADS.snapshot()["active"] == 0


def _attempt(conn, dataset: str, sid: str) -> dict:
    r = conn.execute("SELECT * FROM attempt WHERE dataset=? AND sec_id=?", (dataset, sid)).fetchone()
    return dict(r) if r else {"dataset": dataset, "sec_id": sid, "last_try": None, "last_ok": None, "fails": 0,
                              "last_error": None, "error_at": None, "ineligible": 0, "target": None, "tries": 0}


def _save_attempt(conn, a: dict) -> None:
    cols = ("dataset", "sec_id", "last_try", "last_ok", "fails", "last_error", "error_at", "ineligible", "target", "tries")
    conn.execute(f"INSERT OR REPLACE INTO attempt({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                 tuple(a.get(c) for c in cols))


def _backoff_ok(a: dict, now: float) -> bool:
    if a["ineligible"]:
        return now - (a["last_try"] or 0) >= INELIGIBLE_RETRY
    if not a["fails"]:
        return True
    return now - (a["last_try"] or 0) >= min(RETRY_MAX, RETRY_BASE * 2 ** (a["fails"] - 1))


def _covered_until(conn, dataset: str, sid: str) -> int | None:
    r = conn.execute("SELECT MAX(end_ts) FROM coverage WHERE dataset=? AND sec_id=?", (dataset, sid)).fetchone()
    return r[0] if r and r[0] is not None else None


def due(conn, ds: Dataset, sid: str, now: float) -> tuple[bool, str | None]:
    """(due, range to ask) for one security of a captured dataset."""
    cal = calendar_of(sid)
    if cal is None:
        return False, None
    a = _attempt(conn, ds.id, sid)
    if not _backoff_ok(a, now):
        return False, None
    until = _covered_until(conn, ds.id, sid)
    ok = a.get("last_ok")
    if ds.capture == "intraday":
        if cal == "24x7":
            if ok is not None and now - ok < CRYPTO_EVERY:
                return False, None
            return True, "5d" if until is None or now - until > 86400 else "1d"
        last = last_completed_window(cal, now)
        # due once per completed session: a successful answer after the session's window ended settles it, bars or
        # not (a holiday the calendar does not know must not be asked for again every loop)
        if last is None or (ok is not None and ok >= last[1][1] + SESSION_MARGIN):
            return False, None
        # "1d" is the source's latest session: only when we already hold part of the last completed window and no
        # newer session has started (else "1d" would answer today's and skip it); otherwise what it still serves
        newer = _window_started_after(cal, last[0], now)
        prev = _previous_window(cal, last[0])
        have_before = until is not None and (prev is None or until >= prev[1])
        rng = "1d" if have_before and not newer else "5d"
        return True, rng + ("x" if cal == "US" else "")
    if ds.capture == "eod":
        if cal == "24x7":
            return False, None  # 24/7 markets: no closing quote; bars_1m holds them whole
        last = last_completed_window(cal, now)
        if last is None:
            return False, None
        target = last[0]
        have = conn.execute("SELECT 1 FROM coverage WHERE dataset=? AND sec_id=? AND day>=?",
                            (ds.id, sid, target)).fetchone()
        if have:
            return False, None
        if a.get("target") == target and (a.get("tries") or 0) >= EOD_MAX_TRIES:
            return False, None
        return True, target
    return False, None


def _window_started_after(cal: str, day: str, now: float) -> bool:
    d = date.fromisoformat(day)
    today = datetime.fromtimestamp(now, timezone.utc).date() + timedelta(days=1)
    while d < today:
        d += timedelta(days=1)
        w = capture_window(cal, d.isoformat())
        if w and w[0] <= now:
            return True
    return False


def _previous_window(cal: str, day: str) -> tuple[int, int] | None:
    """The capture window of the session before `day` (within two weeks)."""
    d = date.fromisoformat(day)
    for i in range(1, 15):
        w = capture_window(cal, (d - timedelta(days=i)).isoformat())
        if w:
            return w
    return None


def _bar_rows(sid: str, bars: list[dict], src: str, cap: int, now: float) -> list[dict]:
    out = []
    for b in bars:
        t = b.get("time")
        if t is None or b.get("close") is None:
            continue
        t = int(t)
        if t > now + 120:
            continue
        out.append({"sec_id": sid, "ts": t, "open": b.get("open"), "high": b.get("high"), "low": b.get("low"),
                    "close": b.get("close"), "volume": b.get("volume"), "n": 1, "src": src, "cap": cap})
    return out


def _bars_coverage(cal: str, rows: list[dict], now: float, range_: str) -> list[tuple[str, int, int, int]]:
    """What a successful answer vouches for: for calendar markets each local session day that has bars, its whole
    capture window (clipped to now); for 24/7 markets the asked window. (day, start, end, rows) per UTC day."""
    out: dict[tuple, int] = {}
    if cal == "24x7":
        span = {"1d": 86400, "5d": 5 * 86400}.get(range_.rstrip("x"), 86400)
        for day, s, e in _split_days(int(now - span), int(now)):
            out[(day, s, e)] = sum(1 for r in rows if s <= r["ts"] < e)
        return [(d, s, e, n) for (d, s, e), n in out.items()]
    days = {}
    for r in rows:
        days.setdefault(_session_day(cal, r["ts"]), []).append(r)
    for local_day, rs in days.items():
        w = capture_window(cal, local_day)
        if w is None:  # bars on a day the calendar has no session (an unmodelled holiday rule): kept, no coverage
            continue
        for day, s, e in _split_days(w[0], min(w[1], int(now))):
            out[(day, s, e)] = sum(1 for r in rs if s <= r["ts"] < e)
    return [(d, s, e, n) for (d, s, e), n in out.items()]


def _session_day(cal: str, ts: int) -> str:
    """Local session date of a bar (B3: BRT; US: New York; else UTC)."""
    from . import markethours
    if cal == "B3":
        return datetime.fromtimestamp(ts, markethours.BRT).date().isoformat()
    if cal == "US":
        d = datetime.fromtimestamp(ts, timezone(timedelta(hours=-5))).date()
        return datetime.fromtimestamp(ts, markethours._ny(d)).date().isoformat()
    return _utc_day(ts)


def _eod_row(sid: str, row: dict, cap: int) -> dict | None:
    if not row or row.get("last") is None or not row.get("date"):
        return None
    try:
        start, _ = _day_bounds(str(row["date"])[:10])
    except ValueError:
        return None
    return {"sec_id": sid, "ts": start, "session": str(row["date"])[:10], "last": row.get("last"),
            "prev": row.get("prev"), "chg": row.get("chg"), "pct": row.get("pct"), "open": row.get("open"),
            "high": row.get("high"), "low": row.get("low"), "volume": row.get("volume"),
            "quote_time": row.get("time"), "currency": row.get("currency"), "src": source_code(row.get("source")),
            "cap": cap}


class _Batch:
    """Rows and coverage gathered during a pass, written every FLUSH_EVERY securities: the catalogue (coverage,
    attempts) is updated only after the files holding the rows were renamed into place."""

    def __init__(self):
        self.rows: dict[str, list[dict]] = {}
        self.cov: list[tuple] = []
        self.attempts: list[dict] = []
        self.secs = 0

    def flush(self) -> int:
        n = 0
        for dataset, rows in self.rows.items():
            if rows:
                n += append(dataset, rows)["rows"]
        conn = _db()
        with _txn(conn):
            for dataset, sid, day, s, e, cnt, src in self.cov:
                _add_coverage(conn, dataset, sid, day, s, e, cnt, src)
            for a in self.attempts:
                _save_attempt(conn, a)
            for dataset in {c[0] for c in self.cov}:
                _fill_gaps(conn, dataset, {c[1] for c in self.cov if c[0] == dataset})
        self.rows, self.cov, self.attempts, self.secs = {}, [], [], 0
        return n


def _over_hourly(conn, sid: str, now: float, counts: dict) -> bool:
    """US EOD rows asked in the last hour (attempts already written plus this pass's) reached US_PER_HOUR."""
    if not markets_us(sid):
        return False
    n = conn.execute("SELECT COUNT(*) FROM attempt WHERE dataset='eod_quote' AND last_try>=? AND sec_id LIKE '%.US'",
                     (now - 3600,)).fetchone()[0]
    return n + counts.get("us", 0) >= US_PER_HOUR


def capture_pass(now: float | None = None, deadline: float | None = None) -> dict:
    """One pass: every due (dataset, security), one fetch at a time, yielding to interactive downloads."""
    now = _now() if now is None else now
    deadline = deadline or now + PASS_SECONDS
    s = settings()
    conn = _db()
    w = watch_set(s)
    with _txn(conn):
        _update_watch(conn, w["ids"], w["why"], now)
        run_id = conn.execute("INSERT INTO run_log(kind, started_at, secs) VALUES ('capture', ?, ?)",
                              (now, len(w["ids"]))).lastrowid
    stats = {"ok": 0, "failed": 0, "deferred": 0, "rows": 0, "ineligible": 0, "due": 0}
    batch = _Batch()
    over = _state.get("over_budget")
    first = True
    us_count = {"us": 0}
    for ds in DATASETS.values():
        if not ds.capture:
            continue
        if over and ds.budget_order == 0:
            stats["deferred"] += len(w["ids"])  # over budget: the finest dataset waits (status says so)
            continue
        for sid in w["ids"]:
            is_due, arg = due(conn, ds, sid, now)
            if not is_due:
                continue
            stats["due"] += 1
            if _now() > deadline or (ds.capture == "eod" and _over_hourly(conn, sid, now, us_count)):
                stats["deferred"] += 1
                continue
            if not first:
                _sleep(REQUEST_GAP)
            first = False
            if not _yield_to_user(deadline):
                stats["deferred"] += 1
                continue
            a = _attempt(conn, ds.id, sid)
            a["last_try"] = _now()
            cap = int(_now())
            cal = calendar_of(sid)
            try:
                if ds.capture == "intraday":
                    bars, src = FETCH["intraday"](sid, arg)
                    rows = _bar_rows(sid, bars, source_code(src), cap, _now())
                    batch.rows.setdefault(ds.id, []).extend(rows)
                    for day, st, en, n in _bars_coverage(cal, rows, _now(), arg):
                        batch.cov.append((ds.id, sid, day, st, en, n, source_code(src)))
                    if not rows:  # the source answered with nothing: the session it should have served is "covered
                        last = last_completed_window(cal, _now())  # with 0 rows" — a no_data gap at close
                        if last and cal != "24x7":
                            for day, st, en in _split_days(*last[1]):
                                batch.cov.append((ds.id, sid, day, st, en, 0, source_code(src)))
                    stats["rows"] += len(rows)
                else:
                    if markets_us(sid):
                        us_count["us"] += 1
                    row = _eod_row(sid, FETCH["eod"](sid), cap)
                    if row is None:
                        raise LookupError("sem cotação / no quote")
                    batch.rows.setdefault(ds.id, []).append(row)
                    ds_, de_ = _day_bounds(row["session"])
                    batch.cov.append((ds.id, sid, row["session"], ds_, de_, 1, row["src"]))
                    a["tries"] = (a["tries"] or 0) + 1 if a.get("target") == arg else 1
                    a["target"] = arg
                    stats["rows"] += 1
                a.update(last_ok=_now(), fails=0, ineligible=0)
                stats["ok"] += 1
            except LookupError as e:  # no intraday market (CDI, a monthly series) or no quote at all
                a.update(ineligible=1 if ds.capture == "intraday" else 0, last_error=str(e)[:300], error_at=_now())
                if ds.capture == "eod":
                    a["fails"] = (a["fails"] or 0) + 1
                stats["ineligible"] += 1
            except Exception as e:  # noqa: BLE001 — SourceError, ValueError…: retried with backoff, gap if it lasts
                a.update(fails=(a["fails"] or 0) + 1, last_error=str(e)[:300], error_at=_now())
                stats["failed"] += 1
            batch.attempts.append(a)
            with _txn(conn):
                _record_ids(conn, sid, now)
            batch.secs += 1
            if batch.secs >= FLUSH_EVERY:
                batch.flush()
    batch.flush()
    complete = stats["deferred"] == 0
    with _txn(conn):
        conn.execute("UPDATE run_log SET ended_at=?, complete=?, ok=?, failed=?, deferred=?, rows=?, note=? WHERE id=?",
                     (_now(), int(complete), stats["ok"], stats["failed"], stats["deferred"], stats["rows"],
                      json.dumps({"due": stats["due"], "ineligible": stats["ineligible"],
                                  "skipped": len(w["skipped"])}), run_id))
        if complete:
            _meta_set(conn, "last_complete_pass", now)
        if not _meta_get("first_day"):
            _meta_set(conn, "first_day", _utc_day(now))
    _state["deferred"] = stats["deferred"]
    return {**stats, "secs": len(w["ids"]), "complete": complete}


def markets_us(sid: str) -> bool:
    return sid.endswith(".US")


# ------------------------------------------------------------------ closing days, gaps

def _subtract(iv: tuple[int, int], covers: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Parts of iv not inside any cover, slivers under GAP_TOLERANCE dropped."""
    out, cur = [], iv[0]
    for s, e in sorted(covers):
        if e <= cur or s >= iv[1]:
            continue
        if s > cur:
            out.append((cur, min(s, iv[1])))
        cur = max(cur, e)
        if cur >= iv[1]:
            break
    if cur < iv[1]:
        out.append((cur, iv[1]))
    return [(s, e) for s, e in out if e - s >= GAP_TOLERANCE]


def _watched_on(conn, day: str) -> set[str]:
    return {r[0] for r in conn.execute("SELECT DISTINCT sec_id FROM watch_span WHERE first_day<=? AND last_day>=?",
                                       (day, day))}


def _gap_reason(conn, dataset: str, sid: str, end_ts: int) -> tuple[str, str | None]:
    a = _attempt(conn, dataset, sid)
    if a["error_at"] and a["error_at"] >= end_ts - 86400 and (a["last_ok"] or 0) < a["error_at"]:
        return "source_error", a["last_error"]
    ran = conn.execute("SELECT 1 FROM run_log WHERE kind='capture' AND started_at BETWEEN ? AND ? LIMIT 1",
                       (end_ts, end_ts + SOURCE_DEPTH)).fetchone()
    if not ran:
        return "collector_off", "o coletor não rodou enquanto a fonte ainda servia / the collector did not run while the source still served it"
    if a["ineligible"]:
        return "not_applicable", a["last_error"]
    return "not_served", "a fonte respondeu sem este trecho / the source answered without this span"


def close_day(conn, ds: Dataset, day: str, now: float) -> dict:
    """Close a dataset's day: the open file gets its sha256 and becomes immutable; every watched security's expected
    session not covered by a capture is recorded as a gap (with the reason), none is estimated."""
    gaps = 0
    with _txn(conn):
        cur = _live(conn, ds.id, day)
        if cur is not None and cur["state"] == "open":
            data = _read_bytes(cur["path"])
            rows = decode(ds, data)
            lo, hi = _bounds(ds, rows)
            conn.execute("UPDATE partition SET state='closed', sha256=?, bytes=?, rows=?, min_ts=?, max_ts=?, "
                         "closed_at=?, changed_at=?, seq=? WHERE path=?",
                         (_sha(data), len(data), len(rows), lo, hi, _now_iso(), _now_iso(), _seq(conn), cur["path"]))
        for sid in sorted(_watched_on(conn, day)):
            cal = calendar_of(sid)
            if cal is None:
                continue
            if ds.kind == "eod" and cal == "24x7":
                continue
            expected = sessions(cal, day) if ds.kind == "bars" else (
                [_day_bounds(day)] if sessions(cal, day) else [])
            if not expected:
                continue
            cov = [dict(r) for r in conn.execute("SELECT * FROM coverage WHERE dataset=? AND sec_id=? AND day=?",
                                                 (ds.id, sid, day))]
            good = [(c["start_ts"], c["end_ts"]) for c in cov if c["rows"] > 0]
            empty = [(c["start_ts"], c["end_ts"]) for c in cov if c["rows"] == 0]
            for iv in expected:
                for s, e in _subtract(iv, good):
                    if any(es <= s and e <= ee for es, ee in empty):
                        reason, detail = "no_data", "a fonte respondeu com zero barras / the source answered with no bars"
                    else:
                        reason, detail = _gap_reason(conn, ds.id, sid, e)
                    conn.execute("INSERT INTO gap(dataset, sec_id, day, start_ts, end_ts, reason, detail, recorded_at, "
                                 "seq) VALUES (?,?,?,?,?,?,?,?,?)",
                                 (ds.id, sid, day, s, e, reason, detail, _now_iso(), _seq(conn)))
                    gaps += 1
        conn.execute("INSERT OR REPLACE INTO day_state(dataset, day, state, closed_at, gaps) VALUES (?,?,'closed',?,?)",
                     (ds.id, day, _now_iso(), gaps))
    return {"dataset": ds.id, "day": day, "gaps": gaps}


def close_pass(now: float | None = None) -> list[dict]:
    now = _now() if now is None else now
    conn = _db()
    first = _meta_get("first_day")
    if not first:
        return []
    last_complete = float(_meta_get("last_complete_pass", 0) or 0)
    done = []
    for ds in DATASETS.values():
        if not ds.capture:
            continue
        closed = {r[0] for r in conn.execute("SELECT day FROM day_state WHERE dataset=? AND state='closed'", (ds.id,))}
        open_days = {r[0] for r in conn.execute("SELECT day FROM partition WHERE dataset=? AND state='open'", (ds.id,))}
        d = min([date.fromisoformat(first)] + [date.fromisoformat(x) for x in open_days])
        today = datetime.fromtimestamp(now, timezone.utc).date()
        while d < today:
            day = d.isoformat()
            d += timedelta(days=1)
            if day in closed:
                continue
            end = _day_bounds(day)[1]
            ready = now >= end + CLOSE_GRACE and last_complete >= end + DATA_READY
            if ready or now >= end + MAX_OPEN:
                done.append(close_day(conn, ds, day, now))
    return done


# ------------------------------------------------------------------ retention, roll-ups, budget

def rollup_rows(rows: list[dict], interval: int) -> list[dict]:
    """Aggregate bars into `interval`-second buckets per security: first open, max high, min low, last close, summed
    volume (None when every input volume is None), n = how many base bars went in (fewer than the ratio means the
    source had no bar for some minutes). Bars are never invented: an empty bucket has no row."""
    out: dict[tuple, dict] = {}
    for r in sorted(rows, key=lambda r: (r["sec_id"], r["ts"])):
        k = (r["sec_id"], r["ts"] - r["ts"] % interval)
        b = out.get(k)
        n = r.get("n") or 1
        if b is None:
            out[k] = {"sec_id": k[0], "ts": k[1], "open": r.get("open"), "high": r.get("high"), "low": r.get("low"),
                      "close": r.get("close"), "volume": r.get("volume"), "n": n, "src": r.get("src"),
                      "cap": r.get("cap")}
            continue
        if b["open"] is None:
            b["open"] = r.get("open")
        for f, fn in (("high", max), ("low", min)):
            v = r.get(f)
            if v is not None:
                b[f] = v if b[f] is None else fn(b[f], v)
        if r.get("close") is not None:
            b["close"] = r["close"]
        if r.get("volume") is not None:
            b["volume"] = r["volume"] if b["volume"] is None else b["volume"] + r["volume"]
        b["n"] += n
        if r.get("src") and r["src"] not in (b["src"] or "").split("+"):
            b["src"] = f"{b['src']}+{r['src']}" if b["src"] else r["src"]
        b["cap"] = max(b["cap"] or 0, r.get("cap") or 0) or None
    return list(out.values())


def _log(conn, action: str, dataset: str, rel: str | None, day: str | None, rows: int | None, nbytes: int | None,
         into: str | None, reason: str, detail: str | None = None) -> None:
    conn.execute("INSERT INTO retention_log(at, action, dataset, path, day, rows, bytes, into_path, reason, detail) "
                 "VALUES (?,?,?,?,?,?,?,?,?,?)", (_now_iso(), action, dataset, rel, day, rows, nbytes, into, reason, detail))


def _drop(conn, p: sqlite3.Row, reason: str, into: str | None, action: str) -> None:
    conn.execute("UPDATE partition SET state='dropped', file_present=0, changed_at=?, seq=? WHERE path=?",
                 (_now_iso(), _seq(conn), p["path"]))
    _log(conn, action, p["dataset"], p["path"], p["day"], p["rows"], p["bytes"], into, reason)


def rollup_partition(path: str, reason: str = "age") -> dict:
    """Roll a closed partition into its dataset's `into` (or drop it when the rule says drop / there is none): the
    coarser file is written first, then the catalogue marks the finer one dropped (logged), then its file is deleted."""
    conn = _db()
    with _lock:
        p = conn.execute("SELECT * FROM partition WHERE path=?", (path,)).fetchone()
        if p is None or p["state"] != "closed":
            raise ValueError(f"{path}: not a closed partition")
        ds = DATASETS[p["dataset"]]
        into = DATASETS.get(ds.retention.into) if ds.retention.then == "rollup" else None
        out_path = None
        if into is not None:
            rows = _decode_any(ds, path, _read_bytes(path))
            res = _write_partition(into.id, p["day"], rollup_rows(rows, into.interval), origin="rollup", close_now=True)
            out_path = res["path"]
        with _txn(conn):
            _drop(conn, p, reason, out_path, "rollup" if into is not None else "drop")
        _unlink(path)
        return {"path": path, "into": out_path, "action": "rollup" if into is not None else "drop"}


def drop_partition(path: str, reason: str) -> dict:
    conn = _db()
    with _lock:
        p = conn.execute("SELECT * FROM partition WHERE path=?", (path,)).fetchone()
        if p is None or p["state"] not in ("closed", "superseded"):
            raise ValueError(f"{path}: not a closed partition")
        with _txn(conn):
            if p["state"] == "superseded":
                conn.execute("UPDATE partition SET file_present=0, changed_at=?, seq=? WHERE path=?",
                             (_now_iso(), _seq(conn), path))
                _log(conn, "delete_superseded", p["dataset"], path, p["day"], p["rows"], p["bytes"], p["superseded_by"],
                     reason)
            else:
                _drop(conn, p, reason, None, "drop")
        _unlink(path)
        return {"path": path, "action": "drop"}


def total_bytes(conn=None) -> int:
    conn = conn or _db()
    return int(conn.execute("SELECT COALESCE(SUM(bytes), 0) FROM partition WHERE file_present=1 AND state != 'dropped'")
               .fetchone()[0])


def retention_pass(now: float | None = None) -> dict:
    """Age rules first (superseded files after a week, then each dataset's keep_days), then the byte budget: superseded
    files, then the oldest closed days of the finest dataset rolled up early, then the next one, then the oldest
    1-hour days dropped. Every action is a retention_log row."""
    now = _now() if now is None else now
    s = settings()
    conn = _db()
    acts = []
    cutoff_sup = _iso(now - SUPERSEDED_KEEP)
    for p in conn.execute("SELECT path FROM partition WHERE state='superseded' AND file_present=1 AND changed_at<?",
                          (cutoff_sup,)).fetchall():
        acts.append(drop_partition(p["path"], "age"))
    for ds in sorted(DATASETS.values(), key=lambda d: d.budget_order):
        kd = keep_days(ds, s)
        if kd is None:
            continue
        cutoff = _utc_day(now - kd * 86400)
        for p in conn.execute("SELECT path FROM partition WHERE dataset=? AND state='closed' AND day<? ORDER BY day",
                              (ds.id, cutoff)).fetchall():
            acts.append(rollup_partition(p["path"], "age"))
    budget = int(s.get("budget_bytes") or DEFAULT_BUDGET)
    target = int(budget * BUDGET_TARGET)
    if total_bytes(conn) > budget:
        for p in conn.execute("SELECT path FROM partition WHERE state='superseded' AND file_present=1").fetchall():
            acts.append(drop_partition(p["path"], "budget"))
        for ds in sorted(DATASETS.values(), key=lambda d: d.budget_order):
            if total_bytes(conn) <= target:
                break
            if ds.kind != "bars":
                continue
            for p in conn.execute("SELECT path FROM partition WHERE dataset=? AND state='closed' ORDER BY day",
                                  (ds.id,)).fetchall():
                if total_bytes(conn) <= target:
                    break
                if ds.retention.then == "rollup":
                    acts.append(rollup_partition(p["path"], "budget"))
                else:
                    acts.append(drop_partition(p["path"], "budget"))
    over = total_bytes(conn) > budget
    _state["over_budget"] = over
    with _txn(conn):  # pass bookkeeping (one row per 5-minute loop) is kept 400 days; gaps and coverage stay
        conn.execute("DELETE FROM run_log WHERE started_at < ?", (now - RUN_LOG_DAYS * 86400,))
    if s.get("compact_parquet"):
        with contextlib.suppress(Exception):
            acts.extend(compact_pass(now))
    return {"actions": acts, "bytes": total_bytes(conn), "budget": budget, "over_budget": over}


# ------------------------------------------------------------------ optional Parquet compaction (pack bigdata)

def _parquet_rows(ds: Dataset, path: Path, sec_id: str | None) -> list[dict]:
    from . import packs
    packs.require("bigdata")
    import duckdb  # noqa: PLC0415 — optional pack, imported only here
    con = duckdb.connect()
    try:
        sql = f"SELECT * FROM read_parquet(?)" + (" WHERE sec_id = ?" if sec_id is not None else "")
        cur = con.execute(sql, [str(path)] + ([sec_id] if sec_id is not None else []))
        names = [c[0] for c in cur.description]
        return [dict(zip(names, r)) for r in cur.fetchall()]
    finally:
        con.close()


def compact_partition(path: str) -> dict:
    """A closed csv.gz partition -> a new Parquet (zstd) version that supersedes it. Needs the `bigdata` pack: once
    compacted, the history can only be read while the pack is installed (docs/tsstore.md)."""
    from . import packs
    packs.require("bigdata")
    import duckdb  # noqa: PLC0415
    conn = _db()
    with _lock:
        p = conn.execute("SELECT * FROM partition WHERE path=?", (path,)).fetchone()
        if p is None or p["state"] != "closed" or p["format"] != FORMAT_CSV:
            raise ValueError(f"{path}: not a closed csv.gz partition")
        ds = DATASETS[p["dataset"]]
        part = conn.execute("SELECT MAX(part) FROM partition WHERE dataset=? AND day=?", (p["dataset"], p["day"])).fetchone()[0] + 1
        rel = partition_path(p["dataset"], p["day"], part, FORMAT_PARQUET)
        cols = ", ".join(f"{n}::{'BIGINT' if t == 'int' else 'DOUBLE' if t == 'num' else 'VARCHAR'} AS {n}"
                         for n, t in ds.columns)
        tmp = _abs(rel).with_name(f".{_abs(rel).name}.part")
        with _txn(conn):
            _pending(conn, rel, "compact", {"dataset": ds.id, "day": p["day"], "part": part, "supersedes": path})
        con = duckdb.connect()
        try:
            con.execute(f"COPY (SELECT {cols} FROM read_csv(?, header=true, all_varchar=true) ORDER BY sec_id, ts) "
                        f"TO '{tmp.as_posix()}' (FORMAT PARQUET, COMPRESSION ZSTD)", [str(_abs(path))])
        finally:
            con.close()
        with open(tmp, "rb+") as fh:
            os.fsync(fh.fileno())
        os.replace(tmp, _abs(rel))
        data = _abs(rel).read_bytes()
        with _txn(conn):
            conn.execute(
                "INSERT INTO partition(path, dataset, day, part, state, format, bytes, rows, sha256, min_ts, max_ts, "
                "closed_at, schema_version, origin, file_present, changed_at, seq) "
                "VALUES (?,?,?,?,'closed',?,?,?,?,?,?,?,?,'compaction',1,?,?)",
                (rel, ds.id, p["day"], part, FORMAT_PARQUET, len(data), p["rows"], _sha(data), p["min_ts"], p["max_ts"],
                 _now_iso(), ds.schema_version, _now_iso(), _seq(conn)))
            conn.execute("UPDATE partition SET state='superseded', superseded_by=?, changed_at=?, seq=? WHERE path=?",
                         (rel, _now_iso(), _seq(conn), path))
            _log(conn, "compact", ds.id, path, p["day"], p["rows"], p["bytes"], rel, "settings")
            conn.execute("DELETE FROM pending_write WHERE path=?", (rel,))
        return {"path": path, "into": rel}


def compact_pass(now: float) -> list[dict]:
    from . import packs
    if not packs.available("bigdata"):
        return []
    conn = _db()
    cutoff = _utc_day(now - 30 * 86400)
    return [compact_partition(r["path"]) for r in conn.execute(
        "SELECT path FROM partition WHERE state='closed' AND format=? AND day<? ORDER BY day LIMIT 50",
        (FORMAT_CSV, cutoff)).fetchall()]


# ------------------------------------------------------------------ crash recovery

def recover() -> dict:
    """After a crash: temp files removed; a write whose file was renamed into place but whose catalogue row was not
    written is completed from the file (the file is whole: rename is atomic); a write whose file never arrived is
    forgotten (its rows were not vouched for: the securities stay due). Files of dropped partitions are deleted;
    open partitions are re-measured from their files."""
    conn = _db()
    out = {"temp_removed": 0, "completed": 0, "abandoned": 0, "dropped_removed": 0, "remeasured": 0}
    with _lock:
        if root().is_dir():
            for p in root().rglob(".*.part"):
                with contextlib.suppress(OSError):
                    p.unlink()
                    out["temp_removed"] += 1
        for pw in conn.execute("SELECT * FROM pending_write").fetchall():
            rel, detail = pw["path"], json.loads(pw["detail"])
            f = _abs(rel)
            ok = False
            if f.is_file():
                try:
                    data = f.read_bytes()
                    if pw["action"] == "compact":
                        ok = False  # a Parquet file whose catalogue row is missing: removed, the csv.gz stays live
                    else:
                        rows = decode(DATASETS[detail["dataset"]], data)
                        with _txn(conn):
                            _apply_written(conn, rel, data, rows, pw["action"], detail)
                        ok = True
                except (OSError, EOFError, gzip.BadGzipFile, ValueError, csv.Error, KeyError):
                    ok = False
            if ok:
                out["completed"] += 1
                continue
            known = conn.execute("SELECT 1 FROM partition WHERE path=?", (rel,)).fetchone()
            if not known:
                with contextlib.suppress(OSError):
                    f.unlink()
            with _txn(conn):
                conn.execute("DELETE FROM pending_write WHERE path=?", (rel,))
            out["abandoned"] += 1
        for p in conn.execute("SELECT path FROM partition WHERE state='dropped'").fetchall():
            if _abs(p["path"]).exists():
                _unlink(p["path"])
                out["dropped_removed"] += 1
        for p in conn.execute("SELECT * FROM partition WHERE state='open'").fetchall():
            f = _abs(p["path"])
            try:
                data = f.read_bytes()
                rows = decode(DATASETS[p["dataset"]], data)
            except (OSError, EOFError, gzip.BadGzipFile, ValueError, csv.Error):
                continue
            if len(data) != p["bytes"] or len(rows) != p["rows"]:
                lo, hi = _bounds(DATASETS[p["dataset"]], rows)
                with _txn(conn):
                    conn.execute("UPDATE partition SET bytes=?, rows=?, min_ts=?, max_ts=?, changed_at=? WHERE path=?",
                                 (len(data), len(rows), lo, hi, _now_iso(), p["path"]))
                out["remeasured"] += 1
    _state["recovered"] = True
    return out


# ------------------------------------------------------------------ the mirror's API (PL-2)

_PART_COLS = ("path", "dataset", "day", "part", "state", "format", "bytes", "rows", "sha256", "min_ts", "max_ts",
              "closed_at", "schema_version", "superseded_by", "origin", "file_present", "changed_at", "seq")


def changed_partitions(cursor: int = 0, limit: int = 500) -> dict:
    """Partitions whose catalogue row changed after `cursor` and that are not open (closed, superseded, dropped), in
    change order. {partitions: [...], cursor: <pass it back next time>, more: bool}."""
    limit = max(1, min(int(limit), 5000))
    rows = [dict(r) for r in _db().execute(
        f"SELECT {','.join(_PART_COLS)} FROM partition WHERE seq>? AND state!='open' ORDER BY seq LIMIT ?",
        (int(cursor), limit + 1))]
    more = len(rows) > limit
    rows = rows[:limit]
    return {"partitions": rows, "cursor": rows[-1]["seq"] if rows else int(cursor), "more": more}


def partition_row(path: str) -> dict | None:
    """The catalogue row of one path (any state), or None."""
    r = _db().execute(f"SELECT {','.join(_PART_COLS)} FROM partition WHERE path=?", (path,)).fetchone()
    return dict(r) if r else None


def open_partition(path: str) -> bytes:
    """Bytes of a closed or superseded partition still on disk, checked against its recorded sha256."""
    conn = _db()
    p = conn.execute("SELECT * FROM partition WHERE path=?", (path,)).fetchone()
    if p is None or p["state"] not in ("closed", "superseded") or not p["file_present"]:
        raise LookupError(f"{path}: no closed file here")
    data = _read_bytes(path)
    if _sha(data) != p["sha256"]:
        raise ValueError(f"{path}: sha256 mismatch (file changed on disk)")
    return data


def register_partition(path: str, data: bytes, meta: dict) -> dict:
    """Restore a partition fetched from the mirror (another computer): the bytes must match meta['sha256']; the file
    is written atomically and catalogued as closed (or superseded, as the mirror says) with origin 'mirror'. A path
    already holding the same bytes is a no-op; different bytes are refused. A day's open partition is never
    replaced: the restored file then becomes the closed version it supersedes later, by part number."""
    parsed = parse_path(path)
    if parsed is None:
        raise ValueError(f"{path}: not a partition path")
    dataset, day, part, fmt = parsed
    if dataset not in DATASETS or meta.get("dataset", dataset) != dataset or meta.get("day", day) != day:
        raise ValueError(f"{path}: dataset/day disagree with the metadata")
    sha = _sha(data)
    if sha != meta.get("sha256"):
        raise ValueError(f"{path}: sha256 does not match the metadata")
    state = meta.get("state") or "closed"
    if state not in ("closed", "superseded"):
        raise ValueError(f"{path}: only closed or superseded partitions are registered")
    ds = DATASETS[dataset]
    rows = decode(ds, data) if fmt == FORMAT_CSV else None
    conn = _db()
    with _lock:
        cur = conn.execute("SELECT * FROM partition WHERE path=?", (path,)).fetchone()
        if cur is not None and cur["file_present"] and cur["sha256"] == sha:
            return {"path": path, "status": "same"}
        if cur is not None and cur["state"] in ("open", "closed", "superseded") and cur["file_present"]:
            raise ValueError(f"{path}: a different file is already here")
        with _txn(conn):
            _pending(conn, path, "mirror", {"dataset": dataset, "day": day, "part": part})
        _write_atomic(_abs(path), data)
        lo, hi = _bounds(ds, rows) if rows is not None else (meta.get("min_ts"), meta.get("max_ts"))
        with _txn(conn):
            conn.execute(
                "INSERT INTO partition(path, dataset, day, part, state, format, bytes, rows, sha256, min_ts, max_ts, "
                "closed_at, schema_version, superseded_by, origin, file_present, changed_at, seq) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,'mirror',1,?,?) ON CONFLICT(path) DO UPDATE SET "
                "state=excluded.state, bytes=excluded.bytes, rows=excluded.rows, sha256=excluded.sha256, "
                "min_ts=excluded.min_ts, max_ts=excluded.max_ts, closed_at=excluded.closed_at, origin='mirror', "
                "superseded_by=excluded.superseded_by, file_present=1, changed_at=excluded.changed_at, seq=excluded.seq",
                (path, dataset, day, part, state, fmt, len(data), len(rows) if rows is not None else int(meta.get("rows") or 0),
                 sha, lo, hi, meta.get("closed_at") or _now_iso(), int(meta.get("schema_version") or ds.schema_version),
                 meta.get("superseded_by"), _now_iso(), _seq(conn)))
            conn.execute("DELETE FROM pending_write WHERE path=?", (path,))
        return {"path": path, "status": "registered"}


def bytes_by_dataset() -> dict:
    """{dataset: {bytes, files, rows, closed, open, superseded, dropped}} of the files on disk (dropped: count only)."""
    out = {d: {"bytes": 0, "files": 0, "rows": 0, "open": 0, "closed": 0, "superseded": 0, "dropped": 0}
           for d in DATASETS}
    for r in _db().execute("SELECT dataset, state, file_present, COUNT(*) AS n, SUM(bytes) AS b, SUM(rows) AS rws "
                           "FROM partition GROUP BY dataset, state, file_present"):
        o = out.setdefault(r["dataset"], {"bytes": 0, "files": 0, "rows": 0, "open": 0, "closed": 0, "superseded": 0,
                                          "dropped": 0})
        o[r["state"]] += r["n"]
        if r["file_present"] and r["state"] != "dropped":
            o["bytes"] += r["b"] or 0
            o["files"] += r["n"]
            if r["state"] != "superseded":
                o["rows"] += r["rws"] or 0
    return out


def datasets() -> list[dict]:
    """The `dataset` table (what the mirror creates its own rows from)."""
    return [{**dict(r), "columns": json.loads(r["columns"]), "retention": json.loads(r["retention"]),
             "sources": json.loads(r["sources"])} for r in _db().execute("SELECT * FROM dataset ORDER BY id")]


def id_map(cursor: int = 0) -> list[dict]:
    """Rows of the id mapping used at capture time (sec_id ↔ ticker, ISIN, FIGI, CNPJ, CIK) changed after cursor."""
    return [dict(r) for r in _db().execute("SELECT * FROM id_map WHERE seq>? ORDER BY seq", (int(cursor),))]


def gaps(cursor: int = 0, limit: int = 1000) -> list[dict]:
    return [dict(r) for r in _db().execute("SELECT * FROM gap WHERE seq>? ORDER BY seq LIMIT ?", (int(cursor), limit))]


# ------------------------------------------------------------------ read path

def _interval_seconds(interval: str) -> int:
    m = re.fullmatch(r"(\d+)([mhd])", interval or "")
    if not m:
        raise ValueError("interval: 1m, 5m, 15m, 30m, 1h, 1d…")
    return int(m.group(1)) * {"m": 60, "h": 3600, "d": 86400}[m.group(2)]


def read_bars(sec_id: str, interval: str = "1m", start: float | None = None, end: float | None = None) -> dict:
    """Stored bars of one security in [start, end) at `interval`, from the finest stored dataset that divides it, day by
    day (a day rolled up to 5 minutes answers 5-minute or coarser requests only). Each bar carries `dataset` and `src`
    (where it came from). Never estimates a missing bar. {bars, sources, gaps, days, interval}."""
    iv = _interval_seconds(interval)
    sid = _canon(sec_id)
    now = _now()
    end = now if end is None else float(end)
    span = READ_MAX_DAYS.get(iv) or max(v for k, v in READ_MAX_DAYS.items() if k <= iv)
    start = end - min(span, 31) * 86400 if start is None else float(start)
    if (end - start) / 86400 > span:
        raise ValueError(f"no máximo {span} dias a {interval} / at most {span} days at {interval}")
    candidates = sorted((d for d in DATASETS.values() if d.kind == "bars" and iv % d.interval == 0),
                        key=lambda d: d.interval)
    if not candidates:
        raise ValueError(f"nenhum dataset serve {interval} / no dataset serves {interval}")
    conn = _db()
    by_day: dict[str, sqlite3.Row] = {}
    for d in candidates:
        for p in conn.execute("SELECT * FROM partition WHERE dataset=? AND day>=? AND day<=? AND state IN "
                              "('open','closed') AND file_present=1", (d.id, _utc_day(start), _utc_day(end - 1))):
            if p["day"] not in by_day:
                by_day[p["day"]] = p
    bars: list[dict] = []
    used = {}
    for day in sorted(by_day):
        p = by_day[day]
        ds = DATASETS[p["dataset"]]
        try:
            rows = _decode_any(ds, p["path"], _read_bytes(p["path"]) if p["format"] == FORMAT_CSV else b"", sid)
        except Exception as e:  # noqa: BLE001 — e.g. a Parquet day without the bigdata pack: reported, not guessed
            used[p["path"]] = f"ilegível / unreadable: {e}"[:200]
            continue
        rows = [r for r in rows if start <= r["ts"] < end]
        if ds.interval != iv:
            rows = rollup_rows(rows, iv)
        for r in rows:
            r["dataset"] = ds.id
        bars.extend(rows)
        used[p["path"]] = len(rows)
    bars.sort(key=lambda r: r["ts"])
    gl = [dict(r) for r in conn.execute("SELECT dataset, day, start_ts, end_ts, reason, detail, filled_at FROM gap "
                                        "WHERE sec_id=? AND end_ts>? AND start_ts<? ORDER BY start_ts",
                                        (sid, int(start), int(end)))]
    return {"security": sid, "interval": interval, "start": int(start), "end": int(end), "bars": bars,
            "partitions": used, "gaps": gl}


def extend_intraday(out: dict, window_seconds: int) -> dict:
    """intraday.py's hook: the source's bars first; stored bars only for the part of the window before the source's
    first bar (what it no longer serves). Every bar is labelled `origin` = "source" or "store" (+ `dataset`)."""
    bars = [{**b, "origin": "source"} for b in out.get("bars") or []]
    now = _now()
    first = min((b["time"] for b in bars), default=int(now))
    try:
        got = read_bars(out.get("security") or "", out.get("interval") or "1m", max(now - window_seconds, 0), first)
    except Exception as e:  # noqa: BLE001 — the hook never breaks the live answer
        return {**out, "bars": bars, "stored": {"bars": 0, "error": str(e)[:200]}}
    old = [{"time": r["ts"], "open": r.get("open"), "high": r.get("high"), "low": r.get("low"), "close": r.get("close"),
            "volume": r.get("volume"), "origin": "store", "dataset": r["dataset"], "src": r.get("src")}
           for r in got["bars"] if r.get("close") is not None]
    info = {"bars": len(old), "from": old[0]["time"] if old else None, "to": old[-1]["time"] if old else None,
            "gaps": len(got["gaps"]),
            "note": "barras antigas do arquivo local (TSSTORE) / older bars from the local store (TSSTORE)"}
    return {**out, "bars": old + bars, "stored": info}


# ------------------------------------------------------------------ the poller

def run_once(now: float | None = None) -> dict:
    """One collector round: recovery (first time), capture, close, retention. Settings off: nothing."""
    s = settings()
    if not s["enabled"]:
        return {"enabled": False}
    if not _state["recovered"]:
        recover()
    cap = capture_pass(now)
    closed = close_pass(now)
    ret = retention_pass(now)
    _state["last_pass"] = {"at": _now_iso(), "capture": cap, "closed": len(closed),
                           "retention_actions": len(ret["actions"]), "bytes": ret["bytes"]}
    return {"capture": cap, "closed": closed, "retention": ret}


def _acquire_lock():
    """One collector per store across processes (two dev windows on a shared data folder): root/.lock, held for the
    thread's lifetime. None when another process holds it."""
    root().mkdir(parents=True, exist_ok=True)
    f = open(root() / ".lock", "a+b")
    try:
        f.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def _loop() -> None:
    _sleep(START_DELAY)
    while True:
        try:
            if settings()["enabled"]:
                if _state["lock"] is None:
                    _state["lock"] = _acquire_lock()
                    _state["lock_error"] = None if _state["lock"] else (
                        "outro processo do PersonalBB coleta neste arquivo / another PersonalBB process collects here")
                if _state["lock"] is not None:
                    _state["running"] = True
                    try:
                        run_once()
                        _state["last_error"] = None
                    finally:
                        _state["running"] = False
        except Exception as e:  # noqa: BLE001 — the poller never dies; the status shows the error
            _state["last_error"] = f"{type(e).__name__}: {e}"[:400]
        _kick.wait(LOOP_SECONDS)
        _kick.clear()


def start_poller() -> None:
    """The collector thread (app._start_pollers; idempotent). Never in fixtures mode nor a test/dev profile."""
    if _state["poller"] or auto_off():
        return
    _state["poller"] = True
    threading.Thread(target=_loop, daemon=True, name="tsstore-collector").start()


def next_run(now: float | None = None) -> dict:
    """When each captured dataset's next security becomes due (estimate from the calendars; the loop wakes every
    LOOP_SECONDS)."""
    now = _now() if now is None else now
    conn = _db()
    out = {}
    for ds in DATASETS.values():
        if not ds.capture:
            continue
        due_now = 0
        for sid in [r[0] for r in conn.execute("SELECT sec_id FROM watch_span WHERE open=1")]:
            if due(conn, ds, sid, now)[0]:
                due_now += 1
        out[ds.id] = {"due_now": due_now}
    return out


# ------------------------------------------------------------------ routes

def h_status(q):
    """TSSTORE status: datasets with bytes, files and retention; total bytes vs budget; last capture; open gaps;
    what is due; settings; why the collector is off. Personal (the stored securities follow the watch lists)."""
    s = settings()
    conn = _db()
    by = bytes_by_dataset()
    total = total_bytes(conn)
    last = conn.execute("SELECT * FROM run_log WHERE kind='capture' ORDER BY id DESC LIMIT 1").fetchone()
    open_gaps = conn.execute("SELECT COUNT(*) FROM gap WHERE filled_at IS NULL").fetchone()[0]
    recent = [dict(r) for r in conn.execute("SELECT dataset, sec_id, day, start_ts, end_ts, reason, detail, filled_at "
                                            "FROM gap ORDER BY id DESC LIMIT 20")]
    rlog = [dict(r) for r in conn.execute("SELECT * FROM retention_log ORDER BY id DESC LIMIT 20")]
    ds_out = []
    for d in DATASETS.values():
        days = conn.execute("SELECT MIN(day), MAX(day) FROM partition WHERE dataset=? AND state IN ('open','closed')",
                            (d.id,)).fetchone()
        ds_out.append({"id": d.id, "title": d.title, "kind": d.kind, "interval_s": d.interval,
                       "captured": bool(d.capture), "keep_days": keep_days(d, s), "then": d.retention.then,
                       "into": d.retention.into, "first_day": days[0], "last_day": days[1], **by.get(d.id, {})})
    w = watch_set(s)
    return {"enabled": s["enabled"], "auto_off": auto_off(), "running": _state["running"],
            "collector": "on" if _state["poller"] else "off", "lock_error": _state["lock_error"],
            "last_error": _state["last_error"], "root": "DATA_DIR/tsstore",
            "bytes": total, "budget_bytes": int(s["budget_bytes"]), "over_budget": total > int(s["budget_bytes"]),
            "datasets": ds_out,
            "last_capture": dict(last) if last else None, "last_pass": _state["last_pass"],
            "gaps": {"open": open_gaps, "recent": recent}, "retention_log": rlog,
            "watch": {"count": len(w["ids"]), "skipped": len(w["skipped"]), "excluded": w["excluded"]},
            "next": {"loop_seconds": LOOP_SECONDS, **next_run()},
            "settings": {k: s[k] for k in ("enabled", "budget_bytes", "retention_days", "max_securities",
                                           "read_hook", "compact_parquet", "extra", "exclude")}}


def h_bars(q, sec_id):
    """Stored bars of one security. q: interval= 1m|5m|15m|30m|1h|1d (default 1m), from= / to= (Unix seconds or
    YYYY-MM-DD, UTC), at most 31 days of 1-minute bars per request."""
    def when(v):
        if v in (None, ""):
            return None
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(v)):
            return float(_day_bounds(str(v))[0])
        return float(v)
    return read_bars(sec_id, q.get("interval") or "1m", when(q.get("from")), when(q.get("to")))


def h_settings(body: dict) -> dict:
    """POST /api/tsstore/settings {enabled?, budget_gib?, retention_days?, extra?, exclude?, max_securities?,
    read_hook?, compact_parquet?} → status."""
    save_settings(body or {})
    return h_status({})


def h_run(body: dict) -> dict:
    """POST /api/tsstore/run: wake the collector now (it runs in its own thread; nothing here fetches)."""
    if auto_off():
        return {"started": False, "reason": auto_off()}
    _kick.set()
    return {"started": _state["poller"], "reason": None if _state["poller"] else "coletor não iniciado / collector not started"}


ROUTES_GET = [
    (r"^/api/tsstore$", h_status),
    (r"^/api/tsstore/bars/([A-Za-z0-9._^=\-]+)$", h_bars),
]
ROUTES_POST = [
    (r"^/api/tsstore/settings$", h_settings),
    (r"^/api/tsstore/run$", h_run),
]
