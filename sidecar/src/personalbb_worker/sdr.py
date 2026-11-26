"""SDRV: volumes of OTC derivatives publicly reported to the swap data repository (sources/dtcc_sdr.py): credit, rates, FX.

Nothing is downloaded by a GET. POST /api/sdr/load starts one background job (one at a time, cancellable, with progress
in /api/sdr/status) that fetches the end-of-day files of the asked sessions, or today's intraday slices, reduces each to
aggregates and drops the zip. The base is a SQLite file of its own under DATA_DIR/sdr/ (a re-downloadable public cache):

  sdr_agg    dataset x day x instrument x venue x flags x tenor x half hour -> trades, USD notional, local notional
  sdr_trade  the trades of the last sessions (the tape behind a row)
  sdr_file   one row per file: url, size, row counts, corrections, what was left out
  sdr_inst / sdr_venue / sdr_alias / sdr_meta

Rules (stated in the panel):
  * session = the UTC day of the file. Trades executed on an earlier day (late reports) and events that are not a
    negotiated trade (novation, compression, exercise, clearing) are kept but left out unless asked for.
  * corrections replace, cancellations remove, inside the session's own file; those of earlier sessions are counted only.
  * USD: the trade's own USD leg; else its first-leg notional at the ECB reference rate of the session (or the last one
    before it), else Yahoo's daily close. Converted volume is marked; what could not be converted counts as a trade
    with no volume.
  * capped ("+") notionals count at the cap: a volume that includes them is a lower bound, and its capped part is given.
  * AVAT = volume up to the last complete half hour over the mean of the previous sessions up to the same half hour."""

import contextlib
import re
import sqlite3
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import config
from .net import SourceError, now_iso
from .sources import dtcc_sdr as src
from .sources import ecb, yahoo

OWN_DATABASE = "sdr/sdr.sqlite"  # schema.py: DDL here is for that file (under DATA_DIR)

ASSETS = {"credit": ("credit", "sec"), "rates": ("rates",), "fx": ("fx",)}
SUBS = {"credit": ("swaps", "mortgage", "single", "options", "other"),
        "rates": ("swaps", "ois", "inflation", "basis", "options", "fra", "other"),
        "fx": ("forwards", "options", "swaps")}
APPROX_BYTES = {"credit": 200_000, "rates": 1_650_000, "fx": 3_300_000}  # per session, before anything is stored
DEFAULTS = {"keep_days": 130, "tape_days": 5}
LIMITS = {"keep_days": (5, 520), "tape_days": (1, 20)}
MAX_SESSIONS = 130
SLICE_BATCH = 6        # requests in flight (net also spaces them)
SLICE_RUN = 1500       # at most this many slices per dataset and run: the next run goes on from there
PINNED_TAPES = 3       # tapes of older sessions loaded on request that are kept

_TABLES = {
    "sdr_meta": "k TEXT PRIMARY KEY, v TEXT",
    "sdr_file": "ds INTEGER, day INTEGER, status TEXT, kind TEXT, url TEXT, bytes INTEGER, row_count INTEGER, trades INTEGER, "
                "corrected INTEGER, cancelled INTEGER, other_days INTEGER, lifecycle INTEGER, unusable INTEGER, late INTEGER, "
                "events INTEGER, capped INTEGER, converted INTEGER, unconverted INTEGER, last_slice INTEGER, tape INTEGER, "
                "pinned INTEGER DEFAULT 0, loaded_at TEXT, PRIMARY KEY (ds, day)",
    "sdr_inst": "id INTEGER PRIMARY KEY, asset TEXT, sub TEXT, name TEXT, kind TEXT, ccy TEXT, UNIQUE (asset, sub, name, kind, ccy)",
    "sdr_venue": "id INTEGER PRIMARY KEY, mic TEXT UNIQUE, kind TEXT",
    "sdr_agg": "ds INTEGER, day INTEGER, inst INTEGER, venue INTEGER, flags INTEGER, tenor INTEGER, slot INTEGER, trades INTEGER, "
               "usd REAL, loc REAL, PRIMARY KEY (ds, day, inst, venue, flags, tenor, slot)) WITHOUT ROWID",
    "sdr_trade": "ds INTEGER, day INTEGER, id INTEGER, inst INTEGER, ts INTEGER, eff INTEGER, exp INTEGER, tenor INTEGER, "
                 "venue INTEGER, flags INTEGER, loc REAL, usd REAL, px REAL, pxk TEXT, prem REAL, premccy TEXT, upf REAL, ev TEXT, "
                 "opt TEXT, PRIMARY KEY (ds, day, id)) WITHOUT ROWID",
    "sdr_alias": "ds INTEGER, day INTEGER, id INTEGER, root INTEGER, PRIMARY KEY (ds, day, id)) WITHOUT ROWID",
}


def db_path() -> Path:
    return config.DATA_DIR / "sdr" / "sdr.sqlite"


def _connect() -> sqlite3.Connection:
    """The writer's connection (job threads only): creates the file and its tables."""
    p = db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(p, timeout=30, isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    for name, cols in _TABLES.items():
        conn.execute(f"CREATE TABLE IF NOT EXISTS {name} ({cols}" + ("" if cols.endswith("WITHOUT ROWID") else ")"))
    return conn


@contextlib.contextmanager
def _reader():
    """A read-only connection, or None before the first load (the file is never created here)."""
    conn = None
    if db_path().is_file():
        try:
            conn = sqlite3.connect(db_path(), timeout=10)
            conn.execute("PRAGMA query_only=ON")
            conn.row_factory = sqlite3.Row
            conn.execute("SELECT 1 FROM sdr_file LIMIT 1")
        except sqlite3.Error:
            if conn is not None:
                conn.close()
            conn = None
    try:
        yield conn
    finally:
        if conn is not None:
            conn.close()


def _ymd(d: date) -> int:
    return d.year * 10000 + d.month * 100 + d.day


def _iso(n: int | None) -> str | None:
    return f"{n // 10000:04d}-{n // 100 % 100:02d}-{n % 100:02d}" if n else None


def _settings(conn) -> dict:
    out = dict(DEFAULTS)
    if conn is not None:
        for k, v in conn.execute("SELECT k, v FROM sdr_meta WHERE k IN ('keep_days', 'tape_days')"):
            with contextlib.suppress(ValueError):
                out[k] = int(v)
    return out


# ------------------------------------------------------------------ currency conversion

class Rates:
    """USD per unit of a currency on a session: ECB euro reference rates (one request per job), else Yahoo's daily close."""

    ALIAS = {"CNH": "CNY"}

    def __init__(self, first: date):
        self.first = first
        self.note: str | None = None
        self._ecb: dict[str, dict[str, float]] | None = None
        self._yahoo: dict[str, dict[str, float]] = {}

    def _load_ecb(self) -> dict:
        if self._ecb is None:
            try:
                self._ecb = ecb.rates([], self.first - timedelta(days=10))[0]
            except (SourceError, ValueError, KeyError) as e:
                self._ecb, self.note = {}, str(e)
        return self._ecb

    @staticmethod
    def _at(obs: dict[str, float], day: date) -> float | None:
        lo = (day - timedelta(days=7)).isoformat()
        hits = [d for d, v in obs.items() if lo <= d <= day.isoformat() and v]
        return obs[max(hits)] if hits else None

    def _load_yahoo(self, ccy: str) -> dict:
        if ccy not in self._yahoo:
            out: dict[str, float] = {}
            try:
                for b in yahoo.history(f"{ccy}=X", self.first - timedelta(days=10))["bars"]:
                    if b[4]:
                        out[b[0]] = 1 / float(b[4])  # USDxxx -> USD per unit
            except (SourceError, LookupError, ValueError, TypeError):
                pass
            self._yahoo[ccy] = out
        return self._yahoo[ccy]

    def usd(self, ccy: str, day: date) -> float | None:
        ccy = self.ALIAS.get(ccy, ccy)
        if ccy == "USD":
            return 1.0
        if not re.fullmatch(r"[A-Z]{3}", ccy or ""):
            return None
        e = self._load_ecb()
        eurusd = self._at(e.get("USD", {}), day)
        if eurusd:
            if ccy == "EUR":
                return eurusd
            per_eur = self._at(e.get(ccy, {}), day)
            if per_eur:
                return eurusd / per_eur
        return self._at(self._load_yahoo(ccy), day)


# ------------------------------------------------------------------ writing one day

def _ids(conn, table: str, cols: tuple[str, ...], cache: dict, key: tuple) -> int:
    if key not in cache:
        marks = ",".join("?" * len(cols))
        conn.execute(f"INSERT OR IGNORE INTO {table} ({','.join(cols)}) VALUES ({marks})", key)
        where = " AND ".join(f"{c} = ?" for c in cols[:1] if table == "sdr_venue") or " AND ".join(f"{c} = ?" for c in cols)
        cache[key] = conn.execute(f"SELECT id FROM {table} WHERE {where}", key[:1] if table == "sdr_venue" else key).fetchone()[0]
    return cache[key]


def save_day(conn, ds: str, day: date, book: "src.Book", rates, *, kind: str, url: str, size: int, last_slice: int = 0,
             tape: bool = True, pinned: bool = False) -> dict:
    """Writes (replaces) one dataset-day: aggregates, the tape when asked, and the file row. One transaction."""
    code, dn = src.CODE[ds], _ymd(day)
    asset = next(a for a, sets in ASSETS.items() if ds in sets)
    insts: dict = {}
    venues: dict = {}
    agg: dict[tuple, list] = {}
    tape_rows = []
    n = {"late": 0, "events": 0, "capped": 0, "converted": 0, "unconverted": 0}
    conn.execute("BEGIN IMMEDIATE")
    try:
        for t in book.trades.values():
            f, usd = t.flags, t.usd
            if usd is None:
                r = rates.usd(t.ccy, day) if rates is not None else None
                if r is None:
                    f |= src.UNCONV
                else:
                    usd = t.loc * r
                    f |= src.CONVERTED
            t.flags, t.usd = f, usd
            n["late"] += bool(f & src.LATE)
            n["events"] += bool(f & src.NOT_TRAD)
            n["capped"] += bool(f & src.CAPPED)
            n["converted"] += bool(f & src.CONVERTED)
            n["unconverted"] += bool(f & src.UNCONV)
            inst = _ids(conn, "sdr_inst", ("asset", "sub", "name", "kind", "ccy"), insts, (asset, t.sub, t.name, t.kind, t.ccy))
            ven = _ids(conn, "sdr_venue", ("mic", "kind"), venues, (t.mic, src.venue_kind(t.mic)))
            slot = src.SLOTS if f & src.LATE else t.ts.hour * 2 + t.ts.minute // 30
            a = agg.setdefault((inst, ven, f, t.tenor, slot), [0, 0.0, 0.0])
            a[0] += 1
            a[1] += usd or 0.0
            a[2] += t.loc
            if tape:
                tape_rows.append((code, dn, t.id, inst, int(t.ts.replace(tzinfo=timezone.utc).timestamp()), _ymd(t.eff) if t.eff else None,
                                  _ymd(t.exp) if t.exp else None, t.tenor, ven, f, t.loc, usd, t.px, t.pxk or None, t.prem,
                                  t.premccy or None, t.upf, t.ev or None, t.opt or None))
        for table in ("sdr_agg", "sdr_trade", "sdr_alias"):
            conn.execute(f"DELETE FROM {table} WHERE ds = ? AND day = ?", (code, dn))
        conn.executemany("INSERT INTO sdr_agg VALUES (?,?,?,?,?,?,?,?,?,?)", [(code, dn, *k, *v) for k, v in sorted(agg.items())])
        conn.executemany(f"INSERT INTO sdr_trade VALUES ({','.join('?' * 19)})", tape_rows)
        if kind == "slice":
            conn.executemany("INSERT INTO sdr_alias VALUES (?,?,?,?)", [(code, dn, i, r) for i, r in book.alias.items()])
        st = book.stats
        conn.execute(
            "INSERT OR REPLACE INTO sdr_file VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (code, dn, "ok", kind, url, size, st["rows"], len(book.trades), st["corrected"], st["cancelled"], st["other_days"],
             st["lifecycle"], st["unusable"], n["late"], n["events"], n["capped"], n["converted"], n["unconverted"], last_slice,
             int(tape), int(pinned), now_iso()))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return {"trades": len(book.trades), "agg": len(agg), **n}


def load_book(conn, ds: str, day: date) -> "src.Book":
    """The book of a partly loaded day, rebuilt from its tape (the next slices correct and cancel against it)."""
    book = src.Book(ds, day)
    code, dn = src.CODE[ds], _ymd(day)
    insts = {r[0]: r[1:] for r in conn.execute("SELECT id, sub, name, kind, ccy FROM sdr_inst")}
    mics = {r[0]: r[1] for r in conn.execute("SELECT id, mic FROM sdr_venue")}

    def d(x):
        return date(x // 10000, x // 100 % 100, x % 100) if x else None

    for r in conn.execute("SELECT id, inst, ts, eff, exp, tenor, venue, flags, loc, usd, px, pxk, prem, premccy, upf, ev, opt "
                          "FROM sdr_trade WHERE ds = ? AND day = ?", (code, dn)):
        t = src.Trade()
        t.id = r[0]
        t.sub, t.name, t.kind, t.ccy = insts[r[1]]
        t.ts = datetime.fromtimestamp(r[2], timezone.utc).replace(tzinfo=None)
        t.eff, t.exp, t.tenor, t.mic = d(r[3]), d(r[4]), r[5], mics[r[6]]
        t.flags, t.loc, t.usd, t.px, t.pxk, t.prem, t.premccy, t.upf, t.ev, t.opt = (*r[7:11], r[11] or "", r[12], r[13] or "", r[14],
                                                                                    r[15] or "", r[16] or "")
        t.keys = None
        if t.flags & (src.CONVERTED | src.UNCONV):  # converted again when the day is saved
            t.usd, t.flags = None, t.flags & ~(src.CONVERTED | src.UNCONV)
        book.trades[t.id] = t
    book.alias = {r[0]: r[1] for r in conn.execute("SELECT id, root FROM sdr_alias WHERE ds = ? AND day = ?", (code, dn))}
    f = conn.execute("SELECT row_count, corrected, cancelled, other_days, lifecycle, unusable FROM sdr_file WHERE ds = ? AND day = ?",
                     (code, dn)).fetchone()
    if f:
        book.stats.update(rows=f[0], corrected=f[1], cancelled=f[2], other_days=f[3], lifecycle=f[4], unusable=f[5])
    return book


def purge(conn) -> None:
    """Retention: aggregates of the newest keep_days sessions, the tape of the newest tape_days (and the last few older
    ones loaded on request)."""
    s = _settings(conn)
    for code in src.CODE.values():
        days = [r[0] for r in conn.execute("SELECT day FROM sdr_file WHERE ds = ? AND status = 'ok' ORDER BY day DESC", (code,))]
        if len(days) > s["keep_days"]:
            cut = days[s["keep_days"] - 1]
            for table in ("sdr_agg", "sdr_trade", "sdr_alias", "sdr_file"):
                conn.execute(f"DELETE FROM {table} WHERE ds = ? AND day < ?", (code, cut))
        keep = set(days[:s["tape_days"]])
        keep |= {r[0] for r in conn.execute("SELECT day FROM sdr_file WHERE ds = ? AND pinned = 1 ORDER BY loaded_at DESC LIMIT ?",
                                            (code, PINNED_TAPES))}
        for (dn,) in conn.execute("SELECT day FROM sdr_file WHERE ds = ? AND tape = 1", (code,)).fetchall():
            if dn not in keep:
                conn.execute("DELETE FROM sdr_trade WHERE ds = ? AND day = ?", (code, dn))
                conn.execute("UPDATE sdr_file SET tape = 0, pinned = 0 WHERE ds = ? AND day = ?", (code, dn))


# ------------------------------------------------------------------ the job

_job_lock = threading.Lock()  # held while a load runs
_state_lock = threading.Lock()
_job: dict = {"state": "idle"}
_cancel = threading.Event()


def _set(**kw) -> None:
    with _state_lock:
        _job.update(kw, updated_at=now_iso())


def job() -> dict:
    with _state_lock:
        return dict(_job)


class _Cancelled(Exception):
    pass


def _check() -> None:
    if _cancel.is_set():
        raise _Cancelled


def sessions_back(last: date, n: int) -> list[date]:
    """The n weekdays up to `last`, newest first."""
    out, d = [], last
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return out


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def plan(conn, sets: list[str], days: list[date], refresh: bool, tape_day: date | None, now: datetime) -> list[tuple[str, date]]:
    """The (dataset, day) files to fetch, newest day first; what is stored, or known to be missing, is skipped."""
    have = {(r[0], r[1]): r for r in conn.execute("SELECT ds, day, status, kind, tape, loaded_at FROM sdr_file")}
    out = []
    for d in days:
        for ds in sets:
            h = have.get((src.CODE[ds], _ymd(d)))
            if h is not None and not refresh:
                if h[2] == "ok" and h[3] == "eod" and not (tape_day == d and not h[4]):
                    continue
                # a day with no file is asked for again only while it may still appear
                if h[2] == "none" and (now.date() - d).days > 4:
                    continue
            out.append((ds, d))
    return out


def _load_eod(conn, todo, rates: Rates, tape_days: int, pin: date | None) -> dict:
    done = {"files": 0, "missing": 0, "trades": 0, "bytes": 0}
    newest = sorted({d for _, d in todo} | {date.fromisoformat(_iso(r[0])) for r in conn.execute(
        "SELECT DISTINCT day FROM sdr_file WHERE status = 'ok'")}, reverse=True)[:tape_days]
    for i, (ds, d) in enumerate(todo):
        _check()
        url = src.file_url(ds, d)
        _set(phase="download", dataset=ds, day=d.isoformat(), files_done=i, files_total=len(todo), file_bytes=0)
        data = src.fetch(url, progress=lambda n: _set(file_bytes=n), cancelled=_cancel.is_set)
        if data is None:
            done["missing"] += 1
            prior = conn.execute("SELECT status FROM sdr_file WHERE ds = ? AND day = ?", (src.CODE[ds], _ymd(d))).fetchone()
            if prior is None or prior[0] != "ok":
                conn.execute("INSERT OR REPLACE INTO sdr_file (ds, day, status, kind, url, loaded_at) VALUES (?,?,?,?,?,?)",
                             (src.CODE[ds], _ymd(d), "none", "eod", url, now_iso()))
            continue
        _set(phase="parse")
        book = src.Book(ds, d)
        book.feed(src.rows(data))
        _set(phase="store")
        got = save_day(conn, ds, d, book, rates, kind="eod", url=url, size=len(data), tape=d in newest or d == pin, pinned=d == pin)
        done["files"] += 1
        done["trades"] += got["trades"]
        done["bytes"] += len(data)
        _set(bytes_done=done["bytes"], trades_done=done["trades"])
    return done


def _load_slices(conn, ds: str, day: date, rates: Rates) -> dict:
    """Today's slices after the last one stored, in parallel batches, up to SLICE_RUN; the day is rebuilt and saved."""
    row = conn.execute("SELECT kind, last_slice, bytes FROM sdr_file WHERE ds = ? AND day = ? AND status = 'ok'",
                       (src.CODE[ds], _ymd(day))).fetchone()
    if row and row[0] == "eod":
        return {"slices": 0, "complete": True}
    n0, size = (row[1] or 0, row[2] or 0) if row else (0, 0)
    book = load_book(conn, ds, day) if row else src.Book(ds, day)
    n, end, got = n0, False, 0

    def save():
        save_day(conn, ds, day, book, rates, kind="slice", url=src.slice_url(ds, day, n), size=size, last_slice=n, tape=True)

    with ThreadPoolExecutor(max_workers=SLICE_BATCH) as pool:
        try:
            while not end and got < SLICE_RUN:
                _check()
                _set(phase="slices", dataset=ds, day=day.isoformat(), slice=n, slices_done=got, slices_max=SLICE_RUN)
                batch = list(pool.map(lambda k: src.fetch(src.slice_url(ds, day, k)), range(n + 1, n + 1 + SLICE_BATCH)))
                rows: list[dict] = []
                try:
                    for data in batch:
                        if data is None:
                            end = True
                            break
                        rows.extend(list(src.rows(data)))
                        size += len(data)
                        n += 1
                        got += 1
                finally:
                    book.feed(rows)  # exactly the slices counted in n, also when one of the batch is unreadable
        finally:
            if n > n0:
                save()
    return {"slices": got, "last": n, "complete": end}


def run_load(req: dict) -> None:
    """Thread body: the whole load under the job lock; the outcome goes to the job state."""
    conn = None
    try:
        conn = _connect()
        now = _utcnow()
        assets = list(ASSETS) if req["asset"] == "all" else [req["asset"]]
        sets = [ds for a in assets for ds in ASSETS[a]]
        last = src.last_published(now)
        if req.get("tape_day"):
            days = [req["tape_day"]]
        elif req.get("from"):
            d, days = req["to"] or last, []
            while d >= req["from"] and len(days) < MAX_SESSIONS:
                if d.weekday() < 5:
                    days.append(d)
                d -= timedelta(days=1)
        else:
            days = sessions_back(last, req["sessions"]) if req["sessions"] else []
        rates = Rates(min(days + [now.date()]))
        todo = plan(conn, sets, days, req["refresh"], req.get("tape_day"), now)
        _set(files_total=len(todo), files_done=0)
        out = _load_eod(conn, todo, rates, _settings(conn)["tape_days"], req.get("tape_day"))
        if req["intraday"] and now.weekday() < 5:
            out["slices"] = {ds: _load_slices(conn, ds, now.date(), rates) for ds in sets}
        _set(phase="retention")
        purge(conn)
        _set(state="done", phase="done", finished_at=now_iso(), result=out, error=None, fx_note=rates.note,
             files_done=len(todo))
    except _Cancelled:
        _set(state="cancelled", phase="cancelled", finished_at=now_iso(), error=None)
    except SourceError as e:
        _set(**({"state": "cancelled", "phase": "cancelled", "error": None} if _cancel.is_set() else {"state": "error", "error": str(e)}),
             finished_at=now_iso())
    except Exception as e:  # noqa: BLE001 — the job reports any failure instead of dying silently
        print(f"SDR load failed: {type(e).__name__}: {e}", file=sys.stderr, flush=True)  # local log only
        # an OSError's text may carry a local path: the public status shows its type only
        detail = type(e).__name__ if isinstance(e, (OSError, sqlite3.Error)) else f"{type(e).__name__}: {e}"
        _set(state="error", finished_at=now_iso(), error=f"falha ao gravar a base / failed to store the base ({detail})")
    finally:
        if conn is not None:
            conn.close()
        _job_lock.release()


def _date(s, what: str) -> date | None:
    if not s:
        return None
    try:
        return date.fromisoformat(str(s))
    except ValueError:
        raise ValueError(f"{what}: data inválida (AAAA-MM-DD) / {what}: invalid date (YYYY-MM-DD)") from None


def parse_request(body: dict) -> dict:
    asset = str(body.get("asset") or "all").lower()
    if asset != "all" and asset not in ASSETS:
        raise ValueError("asset: credit, rates, fx, all")
    req = {"asset": asset, "intraday": body.get("intraday") is True, "refresh": body.get("refresh") is True,
           "tape_day": _date(body.get("tape_day"), "tape_day"), "from": _date(body.get("from"), "from"), "to": _date(body.get("to"), "to")}
    if req["from"] and req["to"] and req["from"] > req["to"]:
        raise ValueError("de: depois de até / from: after to")
    try:
        n = int(body.get("sessions") or 0)
    except (TypeError, ValueError):
        raise ValueError("sessions: inteiro / integer") from None
    if not 0 <= n <= MAX_SESSIONS:
        raise ValueError(f"sessions: 0–{MAX_SESSIONS}")
    req["sessions"] = n
    if not (n or req["intraday"] or req["tape_day"] or req["from"]):
        raise ValueError("nada a carregar: informe sessions, from/to, tape_day ou intraday / nothing to load: give sessions, from/to, "
                         "tape_day or intraday")
    return req


def start(req: dict) -> dict:
    if config.MODE == "fixtures":
        raise ValueError("modo fixtures: sem rede para baixar os arquivos da DTCC / fixtures mode: no network to download the DTCC files")
    if not _job_lock.acquire(blocking=False):
        return {**status(), "started": False, "message": "já existe uma carga em andamento / a load is already running"}
    _cancel.clear()
    with _state_lock:
        _job.clear()
        _job.update(state="running", phase="starting", started_at=now_iso(), updated_at=now_iso(), error=None, asset=req["asset"],
                    intraday=req["intraday"], files_done=0, files_total=0, bytes_done=0, trades_done=0)
    try:
        threading.Thread(target=run_load, args=(req,), daemon=True, name="sdr-load").start()
    except BaseException:
        _job_lock.release()
        raise
    return {**status(), "started": True}


def h_load(body):
    """Starts a load: {asset: credit|rates|fx|all, sessions | from, to | tape_day, intraday, refresh}. One at a time."""
    return start(parse_request(body or {}))


def h_cancel(_body):
    """Cancels the running load; what it stored stays."""
    _cancel.set()
    return {"cancelling": job().get("state") == "running", "job": job()}


def h_settings(body):
    """Retention (how many sessions of aggregates and of tape stay on disk)."""
    vals = {}
    for k, (lo, hi) in LIMITS.items():
        if k in (body or {}):
            try:
                v = int(body[k])
            except (TypeError, ValueError):
                raise ValueError(f"{k}: inteiro / integer") from None
            if not lo <= v <= hi:
                raise ValueError(f"{k}: {lo}–{hi}")
            vals[k] = v
    if not _job_lock.acquire(blocking=False):
        raise ValueError("espere a carga terminar / wait for the load to finish")
    try:
        conn = _connect()
        try:
            for k, v in vals.items():
                conn.execute("INSERT OR REPLACE INTO sdr_meta VALUES (?, ?)", (k, str(v)))
            purge(conn)
        finally:
            conn.close()
    finally:
        _job_lock.release()
    return status()


def h_clear(_body):
    """Deletes the local base (public data, downloadable again)."""
    if not _job_lock.acquire(blocking=False):
        raise ValueError("espere a carga terminar / wait for the load to finish")
    try:
        if db_path().is_file():
            conn = _connect()
            try:
                for table in ("sdr_agg", "sdr_trade", "sdr_alias", "sdr_file", "sdr_inst", "sdr_venue"):
                    conn.execute(f"DELETE FROM {table}")
                with contextlib.suppress(sqlite3.Error):
                    conn.execute("VACUUM")
            finally:
                conn.close()
    finally:
        _job_lock.release()
    return status()


# ------------------------------------------------------------------ reading

def _days(conn, sets: tuple[str, ...], union: bool = False) -> dict[int, dict]:
    """The stored days: {yyyymmdd: file row} of the first dataset of `sets` that has any (single names are the SEC's days;
    the CFTC's only while no SEC file is stored). `union`: the days of every dataset, the first one's row winning."""
    out: dict[int, dict] = {}
    for ds in sets:
        for r in conn.execute("SELECT * FROM sdr_file WHERE ds = ? AND status = 'ok'", (src.CODE[ds],)):
            out.setdefault(r["day"], dict(r))
        if out and not union:
            break
    return out


def status() -> dict:
    """What is stored, what a download would cost, and the running job; touches nothing."""
    j = job()
    out = {"state": "empty", "job": j if j.get("state") != "idle" else None, "source": src.LABEL, "url": src.URL,
           "last_published": src.last_published(_utcnow()).isoformat(), "today": _utcnow().date().isoformat(),
           "fixture": config.MODE == "fixtures", "assets": {}, "db_bytes": 0, "settings": dict(DEFAULTS), "limits": LIMITS}
    with _reader() as conn:
        if conn is not None:
            out["settings"] = _settings(conn)
            out["db_bytes"] = sum(p.stat().st_size for p in (db_path(), Path(f"{db_path()}-wal")) if p.is_file())
        for a, sets in ASSETS.items():
            info = {"days": [], "approx_bytes": APPROX_BYTES[a], "files": 0}
            if conn is not None:
                rows = _days(conn, sets, union=True)
                info["days"] = [{"day": _iso(n), "kind": r["kind"], "tape": bool(r["tape"]), "trades": r["trades"], "loaded_at": r["loaded_at"],
                                 "last_slice": r["last_slice"]} for n, r in sorted(rows.items(), reverse=True)]
                codes = [src.CODE[s] for s in sets]
                marks = ",".join("?" * len(codes))
                tot = conn.execute(f"SELECT COUNT(*), SUM(bytes), COUNT(DISTINCT day) FROM sdr_file WHERE status = 'ok' AND kind = 'eod' "
                                   f"AND ds IN ({marks})", codes).fetchone()
                info["files"] = tot[0]
                if tot[0] and tot[2] >= 2:
                    info["approx_bytes"] = int(tot[1] / tot[2])
                if rows:
                    out["state"] = "ready"
            out["assets"][a] = info
    if j.get("state") == "running":
        out["state"] = "loading"
    return out


def h_status(_q):
    """Stored sessions per asset class, download sizes, retention and the running load (read only)."""
    return status()


_SAFE = re.compile(r"[\w .,&/'()+\-:%$*!@#\[\]·’]{1,60}")


class Filter:
    """The WHERE of a query on sdr_agg / sdr_trade (aliased x) joined with sdr_inst i and sdr_venue v."""

    def __init__(self, q: dict):
        self.asset = (q.get("asset") or "credit").lower()
        if self.asset not in ASSETS:
            raise ValueError("asset: credit, rates, fx")
        self.sub = (q.get("sub") or SUBS[self.asset][0]).lower()
        if self.sub not in SUBS[self.asset]:
            raise ValueError(f"sub: {', '.join(SUBS[self.asset])}")
        self.sets = ASSETS[self.asset]
        # the dataset whose days are the sessions: single names are the SEC's, the rest the CFTC's
        self.lead = ("sec", "credit") if self.sub == "single" else (self.sets[0],)
        self.w = ["x.ds IN (%s)" % ",".join(str(src.CODE[s]) for s in self.sets), "i.asset = ?", "i.sub = ?"]
        self.p: list = [self.asset, self.sub]
        for key, col in (("ccy", "i.ccy"), ("name", "i.name"), ("kind", "i.kind")):
            val = q.get(key)
            if val:
                if not _SAFE.fullmatch(val):
                    raise ValueError(f"{key}: valor inválido / invalid value")
                self.w.append(f"{col} = ?")
                self.p.append(val)
        if q.get("tenor"):
            if q["tenor"] not in src.TENORS:
                raise ValueError(f"tenor: {', '.join(src.TENORS)}")
            self.w.append("x.tenor = ?")
            self.p.append(src.TENORS.index(q["tenor"]))
        ven = (q.get("venue") or "all").strip()
        if ven in ("sef", "mtf", "off", "other"):
            self.w.append("v.kind = ?")
            self.p.append(ven)
        elif ven == "on":
            self.w.append("v.kind <> 'off'")
        elif ven.startswith("mic:") and re.fullmatch(r"mic:[A-Z0-9]{0,8}", ven):
            self.w.append("v.mic = ?")
            self.p.append(ven[4:])
        elif ven != "all":
            raise ValueError("venue: all, on, sef, mtf, off, other, mic:XXXX")
        self.late = q.get("late") == "1"
        base = list(self.w)
        self.base = (" AND ".join(base), list(self.p))  # before the flag switches: what they leave out is counted
        self._flag(q, "onrun", src.ONRUN)
        self._flag(q, "cleared", src.CLEARED)
        self._flag(q, "block", src.BLOCK)
        self._flag(q, "package", src.PACKAGE)
        self._flag(q, "pb", src.PRIME)
        if not self.late:
            self.w.append(f"(x.flags & {src.LATE}) = 0")
        if q.get("events") != "1":
            self.w.append(f"(x.flags & {src.NOT_TRAD}) = 0")

    def _flag(self, q: dict, key: str, bit: int) -> None:
        val = q.get(key)
        if val in ("1", "only"):
            self.w.append(f"(x.flags & {bit}) <> 0")
        elif val in ("0", "no"):
            self.w.append(f"(x.flags & {bit}) = 0")
        elif val not in (None, "", "all"):
            raise ValueError(f"{key}: all, only, no")

    def sql(self, extra: str = "") -> tuple[str, list]:
        return " AND ".join(self.w) + extra, list(self.p)


_FROM = "sdr_agg x JOIN sdr_inst i ON i.id = x.inst JOIN sdr_venue v ON v.id = x.venue"


def _n_avg(q) -> int:
    try:
        n = int(q.get("n") or 20)
    except ValueError:
        raise ValueError("n: 1–60") from None
    if not 1 <= n <= 60:
        raise ValueError("n: 1–60")
    return n


def _pick(conn, flt: Filter, q: dict) -> tuple[dict[int, dict], int | None]:
    """(stored sessions of the sub-tab, the session asked for: ?day= or the newest)."""
    days = _days(conn, flt.lead)
    want = _date(q.get("day"), "day")
    if want is not None:
        dn = _ymd(want)
        if dn not in days:
            raise LookupError(f"sessão {want.isoformat()} não carregada / session {want.isoformat()} is not loaded")
        return days, dn
    return days, (max(days) if days else None)


def _at_slot(conn, flt: Filter, days: dict[int, dict], dn: int) -> tuple[int, bool]:
    """(number of half hours to compare, whether the session is still partial). A partial session is compared up to its
    last complete half hour: the one before the latest execution stored."""
    full = src.SLOTS + (1 if flt.late else 0)
    if days[dn]["kind"] == "eod":
        return full, False
    top = conn.execute("SELECT MAX(slot) FROM sdr_agg WHERE ds IN (%s) AND day = ? AND slot < ?" % ",".join(str(src.CODE[s]) for s in flt.lead),
                       (dn, src.SLOTS)).fetchone()[0]
    return (top or 0), True


def _slot_label(n: int) -> str:
    return f"{n // 2:02d}:{30 * (n % 2):02d}"


def _not_ready(asset: str) -> dict:
    """Nothing stored for this asset class: the status, with a state that never says "ready" (status() says "ready" when
    any class has data, and a "ready" answer without facets broke the Rates / FX tabs while only Credit was loaded)."""
    st = status()
    return {**st, "state": "loading" if st["state"] == "loading" else "empty", "rows": [], "asset": asset}


def h_volumes(q):
    """The table: one row per instrument of the sub-tab for one session, with AVAT against the previous n sessions."""
    flt, n = Filter(q), _n_avg(q)
    with _reader() as conn:
        days, dn = _pick(conn, flt, q) if conn is not None else ({}, None)
        if dn is None:
            return _not_ready(flt.asset)
        at, partial = _at_slot(conn, flt, days, dn)
        prev = sorted((d for d, r in days.items() if d < dn and r["kind"] == "eod"), reverse=True)[:n]
        where, p = flt.sql(" AND x.day = ?")
        today = conn.execute(
            f"SELECT i.name name, i.ccy ccy, SUM(x.trades) n, SUM(x.usd) usd, SUM(x.loc) loc, "
            f"SUM(CASE WHEN x.slot < {at} THEN x.usd ELSE 0 END) at_usd, SUM(CASE WHEN x.slot < {at} THEN x.trades ELSE 0 END) at_n, "
            f"SUM(CASE WHEN x.flags & {src.CAPPED} THEN x.usd ELSE 0 END) cap_usd, SUM(CASE WHEN x.flags & {src.CAPPED} THEN x.trades ELSE 0 END) cap_n, "
            f"SUM(CASE WHEN x.flags & {src.CONVERTED} THEN x.usd ELSE 0 END) conv_usd, SUM(CASE WHEN x.flags & {src.UNCONV} THEN x.trades ELSE 0 END) unconv, "
            f"SUM(CASE WHEN v.kind = 'sef' THEN x.usd ELSE 0 END) sef, SUM(CASE WHEN v.kind = 'off' THEN x.usd ELSE 0 END) off "
            f"FROM {_FROM} WHERE {where} GROUP BY i.name, i.ccy", (*p, dn)).fetchall()
        rows: dict[str, dict] = {}
        for r in today:
            g = rows.setdefault(r["name"], {"name": r["name"], "ccys": {}, "trades": 0, "usd": 0.0, "at_usd": 0.0, "at_trades": 0, "capped_usd": 0.0,
                                            "capped_trades": 0, "converted_usd": 0.0, "unconverted": 0, "sef_usd": 0.0, "off_usd": 0.0})
            g["ccys"][r["ccy"]] = {"n": r["n"], "loc": r["loc"]}
            for k, c in (("trades", "n"), ("usd", "usd"), ("at_usd", "at_usd"), ("at_trades", "at_n"), ("capped_usd", "cap_usd"), ("capped_trades", "cap_n"),
                         ("converted_usd", "conv_usd"), ("unconverted", "unconv"), ("sef_usd", "sef"), ("off_usd", "off")):
                g[k] += r[c] or 0
        avg: dict[str, list[float]] = {}
        tot = [0.0, 0.0]
        if prev:
            where, p = flt.sql(" AND x.day IN (%s)" % ",".join(map(str, prev)))
            for r in conn.execute(f"SELECT i.name name, SUM(x.usd) u, SUM(CASE WHEN x.slot < {at} THEN x.usd ELSE 0 END) a FROM {_FROM} "
                                  f"WHERE {where} GROUP BY i.name", p):
                avg[r["name"]] = [r["u"] / len(prev), r["a"] / len(prev)]
                tot[0] += r["u"] / len(prev)
                tot[1] += r["a"] / len(prev)
        out_rows = []
        total = sum(g["usd"] for g in rows.values())
        for g in rows.values():
            ccys = g.pop("ccys")
            ccy = max(ccys.items(), key=lambda kv: kv[1]["n"])[0]
            a = avg.get(g["name"])
            g.update(ccy=ccy, local=ccys[ccy]["loc"] if len(ccys) == 1 else None, share=g["usd"] / total if total else None,
                     avg_daily=a[0] if a else None, avg_at=a[1] if a else None,
                     avat=g["at_usd"] / a[1] - 1 if a and a[1] > 0 else None)
            out_rows.append(g)
        out_rows.sort(key=lambda g: -g["usd"])

        def s(k):
            return sum(g[k] for g in out_rows)
        t = {k: s(k) for k in ("trades", "usd", "at_usd", "at_trades", "capped_usd", "capped_trades", "converted_usd", "unconverted", "sef_usd", "off_usd")}
        t.update(share=1.0 if total else None, avg_daily=tot[0] if prev else None, avg_at=tot[1] if prev else None,
                 avat=t["at_usd"] / tot[1] - 1 if prev and tot[1] > 0 else None)
        base_w, base_p = flt.base
        left = conn.execute(f"SELECT SUM(CASE WHEN x.flags & {src.LATE} THEN x.trades ELSE 0 END) late, "
                            f"SUM(CASE WHEN x.flags & {src.NOT_TRAD} THEN x.trades ELSE 0 END) events, "
                            f"SUM(CASE WHEN x.flags & {src.PRIME} THEN x.trades ELSE 0 END) pb, "
                            f"SUM(CASE WHEN x.flags & {src.PACKAGE} THEN x.trades ELSE 0 END) package, "
                            f"SUM(CASE WHEN x.flags & {src.BLOCK} THEN x.trades ELSE 0 END) block "
                            f"FROM {_FROM} WHERE {base_w} AND x.day = ?", (*base_p, dn)).fetchone()
        facet_w = "x.ds IN (%s) AND i.asset = ? AND i.sub = ? AND x.day = ?" % ",".join(str(src.CODE[c]) for c in flt.sets)
        fp = (flt.asset, flt.sub, dn)

        def facet(col):
            return [r[0] for r in conn.execute(f"SELECT {col} c, SUM(x.trades) n FROM {_FROM} WHERE {facet_w} GROUP BY c ORDER BY n DESC", fp)]
        ten = sorted(t_ for t_ in facet("x.tenor") if t_ >= 0)
        ven = [{"mic": r["mic"], "kind": r["kind"], "name": src.venue_name(r["mic"]), "trades": r["n"]} for r in conn.execute(
            f"SELECT v.mic, v.kind, SUM(x.trades) n FROM {_FROM} WHERE {facet_w} GROUP BY v.mic, v.kind ORDER BY n DESC", fp)]
        subs = [r[0] for r in conn.execute("SELECT DISTINCT i.sub FROM sdr_agg x JOIN sdr_inst i ON i.id = x.inst WHERE x.ds IN (%s) AND x.day = ?"
                                           % ",".join(str(src.CODE[c]) for c in flt.sets), (dn,))]
        files = [dict(r) for r in conn.execute("SELECT * FROM sdr_file WHERE ds IN (%s) AND day = ?" % ",".join(str(src.CODE[c]) for c in flt.sets), (dn,))]
        for f in files:
            f["day"] = _iso(f["day"])
            code = f.pop("ds")
            f["dataset"] = next(k for k, c in src.CODE.items() if c == code)
        return {"state": "ready", "asset": flt.asset, "sub": flt.sub, "subs": [x for x in SUBS[flt.asset] if x in subs], "day": _iso(dn),
                "partial": partial, "at": at, "at_label": _slot_label(min(at, src.SLOTS)), "n_avg": len(prev),
                "avg_days": [_iso(prev[-1]), _iso(prev[0])] if prev else None, "rows": out_rows, "total": t, "left_out": dict(left),
                "facets": {"ccy": facet("i.ccy"), "name": facet("i.name"), "kind": facet("i.kind"), "tenor": [src.TENORS[k] for k in ten], "venue": ven},
                "days": [{"day": _iso(d), "kind": r["kind"], "tape": bool(r["tape"])} for d, r in sorted(days.items(), reverse=True)],
                "files": files, "ingested_at": max((f["loaded_at"] for f in files), default=None), "source": src.LABEL, "url": src.URL,
                "job": job() if job().get("state") == "running" else None}


def h_history(q):
    """Daily volume of the filtered rows (or of one: ?name=) for every stored session up to ?day=."""
    flt = Filter(q)
    with _reader() as conn:
        days, dn = _pick(conn, flt, q) if conn is not None else ({}, None)
        if dn is None:
            return _not_ready(flt.asset)
        where, p = flt.sql(" AND x.day <= ?")
        got = {r["day"]: r for r in conn.execute(
            f"SELECT x.day day, SUM(x.usd) usd, SUM(x.trades) n, SUM(CASE WHEN x.flags & {src.CAPPED} THEN x.usd ELSE 0 END) cap, "
            f"SUM(CASE WHEN v.kind = 'sef' THEN x.usd ELSE 0 END) sef, SUM(CASE WHEN v.kind = 'off' THEN x.usd ELSE 0 END) off, "
            f"SUM(CASE WHEN v.kind IN ('mtf', 'other') THEN x.usd ELSE 0 END) oth, SUM(x.loc) loc, COUNT(DISTINCT i.ccy) ccys "
            f"FROM {_FROM} WHERE {where} GROUP BY x.day", (*p, dn))}
        obs = []
        for d in sorted(days):
            if d > dn:
                continue
            r = got.get(d)
            obs.append({"day": _iso(d), "partial": days[d]["kind"] != "eod", "usd": r["usd"] if r else 0.0, "trades": r["n"] if r else 0,
                        "capped_usd": r["cap"] if r else 0.0, "sef": r["sef"] if r else 0.0, "off": r["off"] if r else 0.0, "other": r["oth"] if r else 0.0,
                        "local": r["loc"] if r and r["ccys"] == 1 else None})
        return {"state": "ready", "asset": flt.asset, "sub": flt.sub, "name": q.get("name") or None, "obs": obs, "source": src.LABEL}


def h_intraday(q):
    """Half-hour volumes of one session by venue group, with the mean of the previous n sessions (AVAT by time of day)."""
    flt, n = Filter(q), _n_avg(q)
    with _reader() as conn:
        days, dn = _pick(conn, flt, q) if conn is not None else ({}, None)
        if dn is None:
            return _not_ready(flt.asset)
        at, partial = _at_slot(conn, flt, days, dn)
        prev = sorted((d for d, r in days.items() if d < dn and r["kind"] == "eod"), reverse=True)[:n]
        slots = [{"slot": k, "time": _slot_label(k), "sef": 0.0, "off": 0.0, "other": 0.0, "trades": 0, "avg": None} for k in range(src.SLOTS)]
        where, p = flt.sql(f" AND x.day = ? AND x.slot < {src.SLOTS}")
        for r in conn.execute(f"SELECT x.slot s, v.kind k, SUM(x.usd) u, SUM(x.trades) n FROM {_FROM} WHERE {where} GROUP BY x.slot, v.kind", (*p, dn)):
            c = slots[r["s"]]
            c[r["k"] if r["k"] in ("sef", "off") else "other"] += r["u"] or 0.0
            c["trades"] += r["n"]
        if prev:
            for c in slots:
                c["avg"] = 0.0
            where, p = flt.sql(f" AND x.slot < {src.SLOTS} AND x.day IN (%s)" % ",".join(map(str, prev)))
            for r in conn.execute(f"SELECT x.slot s, SUM(x.usd) u FROM {_FROM} WHERE {where} GROUP BY x.slot", p):
                slots[r["s"]]["avg"] = (r["u"] or 0.0) / len(prev)
        return {"state": "ready", "asset": flt.asset, "sub": flt.sub, "day": _iso(dn), "partial": partial, "at": at,
                "prev_day": _iso(prev[0]) if prev else None, "n_avg": len(prev), "slots": slots, "source": src.LABEL}


_FLAG_NAMES = ((src.CLEARED, "cleared"), (src.BLOCK, "block"), (src.PACKAGE, "package"), (src.PRIME, "pb"), (src.CAPPED, "capped"),
               (src.ONRUN, "onrun"), (src.LATE, "late"), (src.CONVERTED, "converted"), (src.UNCONV, "unconverted"))


def h_trades(q):
    """The tape: the trades behind the filtered rows of one session, newest first."""
    flt = Filter(q)
    try:
        limit, offset = int(q.get("limit") or 200), int(q.get("offset") or 0)
    except ValueError:
        raise ValueError("limit/offset: inteiros / integers") from None
    if not 1 <= limit <= 2000 or offset < 0:
        raise ValueError("limit: 1–2000")
    with _reader() as conn:
        days, dn = _pick(conn, flt, q) if conn is not None else ({}, None)
        if dn is None:
            return _not_ready(flt.asset)
        out = {"state": "ready", "asset": flt.asset, "sub": flt.sub, "day": _iso(dn), "partial": days[dn]["kind"] != "eod", "rows": [], "total": 0,
               "source": src.LABEL, "url": src.URL, "ingested_at": days[dn]["loaded_at"], "approx_bytes": APPROX_BYTES[flt.asset]}
        if not days[dn]["tape"]:
            return {**out, "state": "no_tape"}
        frm = _FROM.replace("sdr_agg", "sdr_trade")
        where, p = flt.sql(" AND x.day = ?")
        out["total"] = conn.execute(f"SELECT COUNT(*) FROM {frm} WHERE {where}", (*p, dn)).fetchone()[0]
        for r in conn.execute(f"SELECT x.*, i.name name, i.kind kind, i.ccy ccy, v.mic mic, v.kind vk FROM {frm} WHERE {where} "
                              f"ORDER BY x.ts DESC, x.id DESC LIMIT ? OFFSET ?", (*p, dn, limit, offset)):
            f = r["flags"]
            out["rows"].append({"id": str(r["id"]), "time": datetime.fromtimestamp(r["ts"], timezone.utc).isoformat(timespec="seconds"),
                                "name": r["name"], "kind": r["kind"], "ccy": r["ccy"], "tenor": src.TENORS[r["tenor"]] if r["tenor"] >= 0 else None,
                                "effective": _iso(r["eff"]), "expiry": _iso(r["exp"]), "notional": r["loc"], "usd": r["usd"], "price": r["px"],
                                "price_kind": r["pxk"], "premium": r["prem"], "premium_ccy": r["premccy"], "upfront": r["upf"], "event": r["ev"],
                                "option": r["opt"], "mic": r["mic"], "venue": src.venue_name(r["mic"]), "venue_kind": r["vk"],
                                **{name: bool(f & bit) for bit, name in _FLAG_NAMES}})
        return out


ROUTES_GET: list = [
    (r"^/api/sdr/status$", h_status),
    (r"^/api/sdr/volumes$", h_volumes),
    (r"^/api/sdr/history$", h_history),
    (r"^/api/sdr/intraday$", h_intraday),
    (r"^/api/sdr/trades$", h_trades),
]
ROUTES_POST: list = [
    (r"^/api/sdr/load$", h_load),
    (r"^/api/sdr/cancel$", h_cancel),
    (r"^/api/sdr/settings$", h_settings),
    (r"^/api/sdr/clear$", h_clear),
]
