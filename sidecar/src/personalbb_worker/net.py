"""HTTP fetching with an on-disk raw cache and provenance metadata.

Every downloaded file is stored once under DATA_DIR/raw/<source>/ next to a
.meta.json recording the URL and fetch time, so panels can show
"fonte · ingerido" honestly and repeated requests do not hit providers.

Resilience, per source: network errors and HTTP 429/502/503/504 are retried twice (idempotent requests only)
with exponential backoff and jitter, honouring Retry-After up to RETRY_AFTER_CAP; BREAKER_THRESHOLD failures in
a row open a circuit breaker that fails fast for BREAKER_COOLDOWN seconds; every HTTP response counts towards
the provider's monthly request counter (quota_usage), written in the background by a SideWriter so a busy
database never slows a request. Concurrent requests for one cached file share a single download (SingleFlight).
"""

import contextlib
import email.utils
import gzip
import http.client
import json
import os
import random
import sqlite3
import ssl
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from . import admission, config, store
from .redaction import redact_url

USER_AGENT = "PersonalBB/0.1 (private single-user research terminal)"


def _ssl_context() -> ssl.SSLContext:
    """Verification always on. Trust = the Windows store (what Python loads by default) plus the
    Mozilla CA list when one is available (SSL_CERT_FILE, or the bundle shipped with Git for Windows).
    Windows installs some newer roots only on first use, so e.g. the ECB's Sectigo E46 root would
    otherwise fail with "unable to get local issuer certificate"."""
    ctx = ssl.create_default_context()
    for path in (os.environ.get("SSL_CERT_FILE"), r"C:\Program Files\Git\mingw64\etc\ssl\certs\ca-bundle.crt",
                 r"C:\Program Files\Git\usr\ssl\certs\ca-bundle.crt"):
        if path and os.path.isfile(path):
            try:
                ctx.load_verify_locations(cafile=path)
                break
            except (ssl.SSLError, OSError):
                continue
    return ctx


_SSL = _ssl_context()


class SourceError(Exception):
    """A provider could not be reached or returned an error."""

    retry_after: float | None = None  # the server's (or the circuit breaker's) wait hint, seconds
    detail: str | None = None  # the API's own error message, when its error body is JSON with one
    saturated: bool = False  # C13: refused by this worker's download cap (admission.DOWNLOADS), not by the provider

    def __init__(self, source: str, message: str, status: int | None = None):
        super().__init__(f"{source}: {message}")
        self.source = source
        self.status = status


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_OFF: frozenset[str] | None = None  # sources of connectors switched off in SOURCES (connectors.set_enabled)


def disabled_sources() -> frozenset[str]:
    global _OFF
    if _OFF is None:
        try:
            from . import connectors  # late: connectors imports net
            _OFF = connectors.disabled_sources()
        except Exception:
            return frozenset()  # database not ready: allow, and read again on the next call
    return _OFF


def reset_disabled() -> None:
    global _OFF
    _OFF = None


def _require_online(source: str) -> None:
    if config.MODE == "fixtures":
        raise SourceError(source, "offline (fixtures mode)")
    if source in disabled_sources():
        raise SourceError(source, "desativado em SOURCES / disabled in SOURCES")


# ------------------------------------------------------------------ single-flight

class _Call:
    __slots__ = ("owner", "done", "result", "error")

    def __init__(self, owner: int):
        self.owner, self.done, self.result, self.error = owner, threading.Event(), None, None

    def wait(self):
        self.done.wait()
        if self.error is not None:
            raise self.error
        return self.result


class SingleFlight:
    """Collapse concurrent calls for one key into a single call: the first caller runs fn, the others wait and
    get its result or its exception. A key is held only while its call runs, so nothing accumulates. Waiters
    share the leader's result object: return immutable values (or copy) when callers may mutate them."""

    def __init__(self):
        self._lock = threading.Lock()
        self._calls: dict = {}

    def do(self, key, fn):
        me = threading.get_ident()
        with self._lock:
            call = self._calls.get(key)
            leader = call is None
            if leader:
                call = self._calls[key] = _Call(me)
        if not leader:
            if call.owner == me:  # fn asked for its own key again: waiting on itself would deadlock
                return fn()
            return call.wait()
        try:
            call.result = fn()
            return call.result
        except BaseException as e:
            call.error = e
            raise
        finally:
            with self._lock:
                del self._calls[key]
            call.done.set()

    def active(self, key) -> bool:
        with self._lock:
            return key in self._calls


# ------------------------------------------------------------------ stats, throttle, breaker

# Per-provider call statistics for the SOURCES panel (in memory; reset on restart). One logical request = one
# call, however many tries it took ("retries" counts the extra tries); "short_circuited" counts the requests
# refused while the circuit was open (they never reach the network, so they are not calls).
STATS: dict[str, dict] = {}
# Minimum seconds between requests per provider (politeness / documented limits). The limit is per process: every
# thread of this worker shares one schedule per source, but two workers (the installed app and a dev worker) each
# keep their own. SEC EDGAR: 0.11 s is ~9 requests/s, under the SEC fair-access limit of 10/s.
MIN_INTERVAL = {"SEC EDGAR": 0.11, "Tiingo": 0.2, "Coinbase": 0.12, "Binance": 0.05, "Finnhub": 0.25, "CoinGecko": 1.0}
_last_call: dict[str, float] = {}  # source -> _monotonic() time of its last reserved slot
_lock = threading.Lock()

RETRY_STATUSES = frozenset({429, 502, 503, 504})
MAX_RETRIES = 2
BACKOFF_BASE = 0.5  # seconds before the first retry (then doubled), times a jitter factor in [0.5, 1)
RETRY_AFTER_CAP = 10.0  # a server asking for a longer wait is not retried: the panel falls back instead
RETRY_BUDGET = 20.0  # no new try once a request has used this long (a slow timeout is not repeated)
BREAKER_THRESHOLD = 5
BREAKER_COOLDOWN = 60.0
UNAVAILABLE = "fonte temporariamente indisponível"
_breakers: dict[str, dict] = {}
_sleep = time.sleep
_monotonic = time.monotonic


def _stats(source: str) -> dict:
    """STATS row of a source (caller holds _lock)."""
    return STATS.setdefault(source, {"calls": 0, "errors": 0, "retries": 0, "short_circuited": 0, "last_ok": None,
                                     "last_error": None, "last_error_at": None, "last_failed": False, "circuit": "closed",
                                     "failures_in_row": 0, "circuit_open_until": None})


def _stat(source: str, ok: bool, error: str | None = None) -> None:
    with _lock:
        s = _stats(source)
        s["calls"] += 1
        if ok:
            s["last_ok"] = now_iso()
            s["last_failed"] = False
        else:
            s["errors"] += 1
            s["last_error"], s["last_error_at"] = error, now_iso()
            s["last_failed"] = True


def record_error(source: str, error: str) -> None:
    """Record a post-fetch failure (e.g. canary/schema mismatch after HTTP 200) so SOURCES surfaces state='error'."""
    with _lock:
        s = _stats(source)
        s["errors"] += 1
        s["last_error"] = str(error)[:300]
        s["last_error_at"] = now_iso()
        s["last_failed"] = True


def _throttle(source: str) -> None:
    """Wait for this source's next free slot (MIN_INTERVAL seconds after the previous one), per process.

    The slot is reserved under the lock before sleeping, so concurrent callers queue at exact gap-spaced slots: no
    burst (an idle source gets one immediate slot, never a backlog of credit) and no drift (slots chain from the
    reserved time, not from when a sleeper woke up). Uses the patchable _monotonic/_sleep (a wall-clock jump can
    neither stall nor unleash requests)."""
    gap = MIN_INTERVAL.get(source)
    if not gap:
        return
    with _lock:
        now = _monotonic()
        last = _last_call.get(source)
        slot = now if last is None else max(now, last + gap)
        _last_call[source] = slot
    wait = slot - now
    if wait > 0:
        _sleep(wait)


def _breaker_enter(source: str) -> None:
    """Fail fast while the source's circuit is open; once the cooldown is over let a single probe through."""
    with _lock:
        s = _stats(source)
        b = _breakers.setdefault(source, {"open_until": None, "probing": False})
        if b["open_until"] is None:
            return
        now = _monotonic()
        if now >= b["open_until"] and not b["probing"]:
            b["probing"] = True
            s["circuit"] = "half_open"
            return
        s["short_circuited"] += 1
        wait = max(b["open_until"] - now, 1.0)
    err = SourceError(source, UNAVAILABLE)
    err.retry_after = wait
    raise err


def _breaker_exit(source: str, healthy: bool | None) -> None:
    """Outcome of a request that passed _breaker_enter: True = the source answered, False = unreachable or
    overloaded, None = unknown (an unexpected exception: an open circuit stays open and probes again)."""
    with _lock:
        s = _stats(source)
        b = _breakers.setdefault(source, {"open_until": None, "probing": False})
        probe, b["probing"] = b["probing"], False
        if healthy is None:
            if probe:
                s["circuit"] = "open"
        elif healthy:
            b["open_until"] = None
            s.update(circuit="closed", failures_in_row=0, circuit_open_until=None)
        else:
            s["failures_in_row"] += 1
            if probe or s["failures_in_row"] >= BREAKER_THRESHOLD:
                b["open_until"] = _monotonic() + BREAKER_COOLDOWN
                until = datetime.now(timezone.utc).timestamp() + BREAKER_COOLDOWN
                s.update(circuit="open", circuit_open_until=datetime.fromtimestamp(until, timezone.utc)
                         .isoformat(timespec="seconds"))


def _retry_after(h) -> float | None:
    """The server's wait hint in seconds: Retry-After as seconds or as an HTTP date (or adsb.lol's own header)."""
    for k in ("X-Rate-Limit-Retry-After-Seconds", "Retry-After"):
        v = h.get(k) if h is not None else None
        if not v:
            continue
        try:
            return max(0.0, float(v))
        except ValueError:
            pass
        try:
            when = email.utils.parsedate_to_datetime(v)
        except (TypeError, ValueError):
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())
    return None


def _retry_delay(attempt: int, retry_after: float | None, started: float) -> float | None:
    """Seconds to wait before try number attempt + 2, or None to give up."""
    if attempt >= MAX_RETRIES or (retry_after is not None and retry_after > RETRY_AFTER_CAP):
        return None
    delay = max(retry_after or 0.0, BACKOFF_BASE * 2 ** attempt * random.uniform(0.5, 1.0))
    if _monotonic() - started + delay > RETRY_BUDGET:
        return None
    return delay


def _http_error(source: str, e: urllib.error.HTTPError) -> SourceError:
    err = SourceError(source, f"HTTP {e.code}", e.code)
    err.__cause__ = e
    err.retry_after = _retry_after(e.headers)
    try:
        j = json.loads(e.read(4096).decode("utf-8"))
        msg = (j.get("error") or {}).get("message") if isinstance(j.get("error"), dict) else j.get("message") or j.get("error")
        err.detail = str(msg)[:300] if msg else None
    except Exception:  # noqa: BLE001 — any unreadable error body just means no detail
        err.detail = None
    finally:
        e.close()
    return err


def _network_error(source: str, e: Exception) -> SourceError:
    err = SourceError(source, f"network error: {getattr(e, 'reason', e)}")
    err.__cause__ = e
    return err


def _is_cert_error(e: Exception) -> bool:
    return isinstance(getattr(e, "reason", e), ssl.SSLCertVerificationError)


def _fatal(source: str, message: str) -> SourceError:
    """A failure no retry can fix (a malformed URL, a certificate that does not verify): recorded in STATS, but
    neither retried nor counted by the circuit breaker."""
    _stat(source, False, message)
    return SourceError(source, message)


def _unhealthy_status(code: int) -> bool:
    """For the circuit breaker: rate limiting and server failures. 501/505 (unsupported by design) and 4xx are
    answers from a working server."""
    return code in RETRY_STATUSES or (500 <= code < 600 and code not in (501, 505))


_NETWORK_ERRORS = (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException)


def _send(req: urllib.request.Request, source: str, timeout: float, retry: bool, consume):
    """One logical request: circuit-breaker check, then up to 1 + MAX_RETRIES tries of consume(open response).

    consume reads what it needs (it may also keep the response open). Network errors and HTTP 429/502/503/504
    are retried only when `retry` (the request is idempotent). A failure raises SourceError and is recorded
    once in STATS; the caller records success. Messages never include the URL (it may carry a token)."""
    _require_online(source)
    _breaker_enter(source)
    started = _monotonic()
    healthy = release = None
    try:
        release = _download_slot(req, source)  # C13: global and per-host cap on concurrent downloads
        for attempt in range(MAX_RETRIES + 1):
            healthy = None
            invalid_url = False
            admission.current_token().check()  # C13: the request was abandoned or the job cancelled: stop here
            _throttle(source)
            try:
                resp = urllib.request.urlopen(req, timeout=timeout, context=_SSL)
            except urllib.error.HTTPError as e:
                _count_request(source)
                err, transient, healthy = _http_error(source, e), e.code in RETRY_STATUSES, not _unhealthy_status(e.code)
            except (http.client.InvalidURL, ValueError):
                # Its text quotes the path and query string (which may carry a token): never copied, nor chained
                # (raised below, outside this handler, so neither __cause__ nor __context__ holds it).
                invalid_url = True
            except _NETWORK_ERRORS as e:
                if _is_cert_error(e):
                    raise _fatal(source, "certificado TLS inválido / invalid TLS certificate") from e
                err, transient, healthy = _network_error(source, e), True, False
            else:
                _count_request(source)
                try:
                    out = consume(resp)
                except _NETWORK_ERRORS as e:
                    err, transient, healthy = _network_error(source, e), True, False
                else:
                    healthy = True
                    return out
            if invalid_url:
                raise _fatal(source, "URL inválida / invalid URL") from None
            delay = _retry_delay(attempt, err.retry_after, started) if retry and transient else None
            if delay is None:
                _stat(source, False, "network error" if err.status is None else f"HTTP {err.status}")
                raise err
            with _lock:
                _stats(source)["retries"] += 1
            _sleep(delay)
    finally:
        if release is not None:
            release()
        _breaker_exit(source, healthy)


def _download_slot(req: urllib.request.Request, source: str):
    """A slot of admission.DOWNLOADS for this request's host (C13): at most 24 downloads at once and 6 per host by
    default, whatever the number of threads asking. Waits up to DOWNLOADS.wait seconds, then raises a SourceError
    marked `saturated` with a retry_after hint — the worker's own limit, so it is neither counted against the
    provider in STATS nor by its circuit breaker. Returns the release function. open_stream holds its slot until the
    response headers arrive, not while the stream is read."""
    try:
        host = urllib.parse.urlsplit(getattr(req, "full_url", "") or "").hostname or source
    except ValueError:
        host = source
    try:
        return admission.DOWNLOADS.acquire(host, admission.current_token())
    except admission.Busy as e:
        retry_after = e.retry_after
    err = SourceError(source, "muitos downloads em andamento — tente de novo em instantes / too many downloads in progress")
    err.retry_after, err.saturated = float(retry_after), True
    raise err


def _request(source: str, url: str, **kw) -> urllib.request.Request:
    """urllib.request.Request, whose ValueError for a malformed URL ("unknown url type: '…'") quotes the whole URL,
    query string and token included: replaced by a SourceError without it, raised outside the handler so neither
    __cause__ nor __context__ keeps the original."""
    try:
        return urllib.request.Request(url, **kw)
    except ValueError:
        pass
    raise _fatal(source, "URL inválida / invalid URL") from None


def _read_all(resp) -> tuple[bytes, dict]:
    with resp:
        return resp.read(), {k.lower(): v for k, v in resp.headers.items()}


def _gunzip(data: bytes) -> bytes:
    # Some servers (IBGE API, g1 RSS) send gzip even when it was not requested.
    return gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data


# ------------------------------------------------------------------ background writes

class SideWriter:
    """Best-effort bookkeeping rows (request counters, cache-use stamps) kept off the request path: add() only
    updates memory, and a daemon thread writes the pending values every FLUSH_EVERY seconds through a connection
    of its own that never waits for the write lock (busy_timeout 0) — a busy database just keeps them pending
    for the next round. `sql` takes (key, value); additive values are summed until written, others replaced.
    Values still pending when the process exits are lost: fine for advisory counts and stamps."""

    def __init__(self, sql: str, additive: bool, setup: str | None = None):
        self._sql, self._additive, self._setup = sql, additive, setup
        self._lock = threading.Lock()  # pending values and the write itself (which never waits)
        self._pending: dict = {}
        self._conn_lock = threading.Lock()
        self._conn: tuple | None = None  # (db path, connection): reopened when store's path changes
        _side_writers.append(self)

    def add(self, key, value) -> None:
        with self._lock:
            self._pending[key] = self._pending.get(key, 0) + value if self._additive else value
        _start_side_flusher()

    def pending(self) -> dict:
        with self._lock:
            return dict(self._pending)

    def read(self, fn) -> tuple:
        """(fn(), pending values) seen together, so a value is never counted both as written and as pending."""
        with self._lock:
            return fn(), dict(self._pending)

    def flush(self) -> bool:
        """Write the pending values now; False when the database was busy (they stay pending)."""
        with self._conn_lock:
            try:
                conn = self._connection()
                with self._lock:
                    if self._pending:
                        with conn:
                            conn.executemany(self._sql, list(self._pending.items()))
                        self._pending.clear()
            except sqlite3.Error:
                return False
            return True

    def _connection(self) -> sqlite3.Connection:
        if self._conn and self._conn[0] != store._DB_PATH:
            self._conn[1].close()
            self._conn = None
        if self._conn is None:
            store.db()  # creates the schema when this is the first use of the database
            conn = store.connect(timeout=0, check_same_thread=False)  # read-only when the schema is newer (C11)
            try:
                if self._setup:
                    conn.execute(self._setup)
            except sqlite3.Error:
                conn.close()
                raise
            self._conn = (store._DB_PATH, conn)
        return self._conn[1]


FLUSH_EVERY = 2.0
_side_writers: list[SideWriter] = []
_side_flusher = {"on": False}
_side_flusher_lock = threading.Lock()


def flush_side_writes() -> bool:
    """Write every SideWriter's pending values now (cachegc does before judging what is idle); False if any stayed
    pending."""
    return all([w.flush() for w in _side_writers])


def _start_side_flusher() -> None:
    with _side_flusher_lock:
        if _side_flusher["on"]:
            return
        _side_flusher["on"] = True

    def loop():
        while True:
            time.sleep(FLUSH_EVERY)
            flush_side_writes()

    threading.Thread(target=loop, daemon=True, name="side-writes").start()


# ------------------------------------------------------------------ monthly quota counter

# Monthly request limits per provider, where the plan's is known (brapi Pro: 500k/month; other plans differ).
QUOTA_LIMITS = {"brapi": int(os.environ.get("PERSONALBB_BRAPI_QUOTA", "500000"))}
_quota = SideWriter("INSERT INTO kv(k, v) VALUES (?, CAST(? AS TEXT)) "
                    "ON CONFLICT(k) DO UPDATE SET v = CAST(CAST(v AS INTEGER) + CAST(excluded.v AS INTEGER) AS TEXT)",
                    additive=True)


def quota_provider(source: str) -> str:
    """brapi's endpoints (quotes, every Pro dataset, the asset list) share one token quota."""
    return "brapi" if source.lower().startswith("brapi") else source


def _month() -> str:
    return time.strftime("%Y-%m")  # local calendar month, like the providers' (Brazilian) billing months


def _count_request(source: str) -> None:
    _quota.add(f"quota:{quota_provider(source)}:{_month()}", 1)


def quota_usage(month: str | None = None) -> dict:
    """Requests per provider in a calendar month (local time; default the current one):
    {provider: {"month", "requests", "limit", "pct"}}. Every HTTP response counts, errors included (providers
    bill those too); requests that never got an answer do not. Providers with a known limit are always listed.
    Reads only (a WAL read never waits for writers); counts not yet written are added from memory."""
    month = month or _month()
    suffix = f":{month}"
    store.db()  # a thread's first use opens its connection: done before holding the writer's lock
    rows, pending = _quota.read(lambda: store.rows("SELECT k, v FROM kv WHERE k LIKE ?", (f"quota:%{suffix}",)))
    counts = {p: 0 for p in QUOTA_LIMITS}
    for k, n in [(r["k"], int(r["v"])) for r in rows] + list(pending.items()):
        if k.endswith(suffix):
            p = k[len("quota:"):-len(suffix)]
            counts[p] = counts.get(p, 0) + n
    out = {}
    for p, n in sorted(counts.items()):
        limit = QUOTA_LIMITS.get(p)
        out[p] = {"month": month, "requests": n, "limit": limit, "pct": round(100 * n / limit, 2) if limit else None}
    return out


# ------------------------------------------------------------------ requests

def get_bytes(url: str, source: str, timeout: float = 60, headers: dict | None = None) -> bytes:
    """GET with provider stats, retries and the circuit breaker. Error messages never include the URL."""
    req = _request(source, url, headers={"User-Agent": USER_AGENT, "Accept": "*/*", **(headers or {})})
    data, _ = _send(req, source, timeout, True, _read_all)
    _stat(source, True)
    return _gunzip(data)


def get_json(url: str, source: str, timeout: float = 30, headers: dict | None = None):
    return json.loads(get_bytes(url, source, timeout, headers).decode("utf-8"))


def request_json(url: str, source: str, headers: dict | None = None, data: dict | None = None,
                 timeout: float = 30, json_body: object = None, idempotent: bool | None = None) -> tuple[object, dict]:
    """(decoded JSON, lower-cased response headers) — for providers whose quotas live in the headers.

    GET by default; POST with `data` (form fields) or `json_body` (sent as JSON). Same rules as get_bytes:
    verified TLS, offline in fixtures mode, provider stats and throttling, no URL in error messages. GETs are
    retried on transient failures; a POST only when the caller passes idempotent=True (a read-only query).
    On HTTP errors the SourceError carries .retry_after (the server's wait hint, seconds) and .detail (the API's
    own error message when the body is JSON with one)."""
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json", **(headers or {})}
    body = None
    if json_body is not None:
        body = json.dumps(json_body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    elif data is not None:
        body = urllib.parse.urlencode(data).encode()
    req = _request(source, url, data=body, headers=hdrs)
    raw, out_h = _send(req, source, timeout, body is None if idempotent is None else idempotent, _read_all)
    raw = _gunzip(raw)
    try:
        out = json.loads(raw.decode("utf-8")) if raw.strip() else None
    except (UnicodeDecodeError, ValueError) as e:
        _stat(source, False, "invalid JSON")
        raise SourceError(source, "resposta não é JSON / response is not JSON") from e
    _stat(source, True)
    return out, out_h


def open_stream(url: str, source: str, headers: dict | None = None, json_body: object = None, timeout: float = 600):
    """POST (or GET) and return the open response for line-by-line reading (server-sent events). The caller
    closes it and records success with record_ok(source). HTTP errors raise SourceError like request_json.
    Never retried: a stream is a fresh (billed) generation every time."""
    hdrs = {"User-Agent": USER_AGENT, "Accept": "text/event-stream", **(headers or {})}
    body = None
    if json_body is not None:
        body = json.dumps(json_body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = _request(source, url, data=body, headers=hdrs)
    return _send(req, source, timeout, False, lambda resp: resp)


def record_ok(source: str, ok: bool = True, error: str | None = None) -> None:
    """Provider stats for calls made with open_stream (their outcome is known only after reading)."""
    _stat(source, ok, error)


def post_json(url: str, body: dict | None, source: str, timeout: float = 90, headers: dict | None = None,
              idempotent: bool = False):
    """JSON POST (B3 Boletim Diário and FINRA answer filtered queries on POST only). Pass idempotent=True for
    read-only queries so transient failures are retried like a GET."""
    return request_json(url, source, headers=headers, timeout=timeout, json_body=body or {}, idempotent=idempotent)[0]


# ------------------------------------------------------------------ raw file cache

META_SUFFIX = ".meta.json"
PART_SUFFIX = ".part"  # temp files of writers in flight (cachegc never deletes a young one)
USE_MARK_EVERY = 600  # seconds: how stale a file's recorded last use may get before a hit refreshes it
_file_flights = SingleFlight()


def raw_root() -> Path:
    return config.DATA_DIR / "raw"


def file_in_flight(path: Path) -> bool:
    """Whether cached_file is downloading (or re-validating) this file right now."""
    return _file_flights.active(str(path))


def read_meta(meta_path: Path) -> dict | None:
    """The provenance record, or None when missing or unreadable (a torn or corrupt file counts as missing)."""
    try:
        meta = json.loads(meta_path.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if not (isinstance(meta, dict) and isinstance(meta.get("fetched_epoch"), (int, float))):
        return None
    if isinstance(meta.get("url"), str):  # files written before the url was redacted on write
        meta["url"] = redact_url(meta["url"])
    return meta


def _atomic_write(path: Path, data: bytes) -> None:
    """Write through a uniquely named temp file in the same folder, then rename it over the target: readers see
    the old or the new file, never a mix, and concurrent writers never share a temp file."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=PART_SUFFIX)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _mark_used(path: Path) -> None:
    """Record a cache hit in the file's access time for cachegc's LRU. Explicit, because many systems never
    update atime on reads (noatime/relatime, NTFS defaults); mtime stays exact (indexers key on it)."""
    try:
        st = path.stat()
        if time.time() - st.st_atime > USE_MARK_EVERY:
            os.utime(path, ns=(time.time_ns(), st.st_mtime_ns))
    except OSError:
        pass


def _fresh(path: Path, meta: dict | None, ttl_seconds: float) -> bool:
    return bool(meta) and path.exists() and time.time() - meta["fetched_epoch"] < ttl_seconds


def cached_file(url: str, source: str, name: str, ttl_seconds: float, headers: dict | None = None) -> tuple[Path, dict]:
    """Return (path, meta) for a raw file, downloading if missing or older than ttl.

    If the refresh fails but a previous copy exists, the stale copy is returned
    with meta["stale"] = True rather than failing the panel. Concurrent callers for
    one file share a single download.
    """
    folder = raw_root() / source.lower().replace(" ", "_")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    meta = read_meta(folder / (name + META_SUFFIX))
    if _fresh(path, meta, ttl_seconds):
        _mark_used(path)
        return path, meta
    path, meta = _file_flights.do(str(path), lambda: _refresh_file(url, source, path, ttl_seconds, headers))
    return path, dict(meta)


def _refresh_file(url: str, source: str, path: Path, ttl_seconds: float, headers: dict | None) -> tuple[Path, dict]:
    meta_path = path.with_name(path.name + META_SUFFIX)
    meta = read_meta(meta_path)
    if _fresh(path, meta, ttl_seconds):  # refreshed by the download this call waited behind
        return path, meta
    try:
        data = get_bytes(url, source, timeout=300, headers=headers)
    except SourceError:
        if meta and path.exists():
            _mark_used(path)
            return path, {**meta, "stale": True}
        raise
    _atomic_write(path, data)
    # ttl is recorded so cachegc never evicts a file its caller still considers fresh.
    meta = {"url": redact_url(url), "source": source, "fetched_at": now_iso(), "fetched_epoch": time.time(),
            "bytes": len(data), "ttl": ttl_seconds}
    _atomic_write(meta_path, json.dumps(meta).encode("utf-8"))
    return path, meta


def raw_cache_usage() -> dict:
    root = raw_root()
    total = 0
    files = 0
    if root.exists():
        for p in root.rglob("*"):
            if p.is_file():
                total += p.stat().st_size
                files += 1
    return {"bytes": total, "files": files, "limit_bytes": config.RAW_CACHE_MAX_BYTES}
