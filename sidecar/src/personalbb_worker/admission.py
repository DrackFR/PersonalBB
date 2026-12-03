"""Admission control (C13, audit finding A07): who may start work, how much may wait, how it is cancelled.

Stdlib only and import-free inside the package (app, net and algo import it; it imports none of them).
docs/admission.md has the inventory, the numbers and the measurements.

Four pieces:

  Intake / lanes   The HTTP server's connections. One selector thread reads the first bytes of every accepted
                   connection *without consuming them* (MSG_PEEK), so no worker thread ever waits on a socket that
                   has not sent its request, and sends it to a lane: a fixed pool of threads with a bounded queue.
                     fast     /api/health, /api/admission, ALGO job polling and cancel, CORS preflights
                     stream   model calls and NDJSON streams (POST /api/ai/...), held for minutes
                     cpu      simulation / optimisation / fitting routes (CPU_PATHS): one at a time, because Python
                              threads share one interpreter lock (see tune_interpreter)
                     general  everything else
                   A full lane answers 503 + Retry-After at once (written by the intake thread, CORS included);
                   a request that waited longer than the lane's max_wait is answered 503 instead of being run.
  CancelToken      Cooperative cancellation. Every request and job has one: current_token() in the thread that
                   serves it. A request's token is cancelled when its client disconnects (the intake thread watches
                   the socket once the request body was read); a job's by JobQueue.cancel or its timeout.
  DownloadGate     DOWNLOADS: a global and a per-host cap on concurrent downloads (net._send), with a bounded wait.
  JobQueue         Background jobs of one kind: `parallel` runner threads at most (started on demand, gone when
                   idle), `max_queued` waiting at most (then Busy 429), cancel before start (removed from the
                   queue) or during (token), optional timeout. ChildWatch does the same for a child process:
                   cancelled or over its limit, the whole process tree is terminated, then killed, and neither the
                   process nor the watcher thread outlives the `with` block.

Hook for ASK (ai.py is not edited by C13): admission.current_token() inside a handler or a stream generator is
the request's token — `.cancelled` turns True within milliseconds of the client closing the connection, also
while the model is silent and nothing is being written; `.on_cancel(fn)` registers a callback (app.Handler already
registers Stream.cancel). A reservation that must be released when the request is abandoned can hang on it.
"""

import collections
import contextlib
import json
import os
import queue
import selectors
import socket
import subprocess
import threading
import time
import weakref


def env_int(name: str, default: int, lo: int, hi: int) -> int:
    try:
        n = int(os.environ.get(name) or default)
    except ValueError:
        return default
    return max(lo, min(n, hi))


def env_float(name: str, default: float, lo: float, hi: float) -> float:
    try:
        x = float(os.environ.get(name) or default)
    except ValueError:
        return default
    return max(lo, min(x, hi))


SWITCH_INTERVAL_MS = 0.5


def tune_interpreter() -> float:
    """Shorten the interpreter's thread switch interval for the worker process (app.main calls it); returns it in
    seconds. Python threads share one interpreter lock. With the default interval (5 ms) a thread that just did I/O
    waits a long time to get the lock back from a thread that is computing, and one request needs it back dozens of
    times: measured on the load test (docs/admission.md), /api/health took 1.0 s (p95) while ONE simulation ran and
    2.3 s with three. Below 1 ms the hand-over is immediate on Windows: 6 ms. The price: two threads that compute at
    the same time now trade the lock constantly and get much less done (-69% with two, -89% with three), which is why
    the cpu lane has ONE thread — simulations run one after the other, at the same total speed as before.
    PERSONALBB_SWITCH_INTERVAL_MS changes it (5 = Python's default)."""
    import sys
    seconds = env_float("PERSONALBB_SWITCH_INTERVAL_MS", SWITCH_INTERVAL_MS, 0.05, 100.0) / 1000
    sys.setswitchinterval(seconds)
    return seconds


# ------------------------------------------------------------------ errors

class Busy(Exception):
    """A limit is reached; the caller should try again later. status 503 = this worker is saturated (a lane, the
    download cap); 429 = a per-kind quota (too many queued jobs of one kind). app.Handler answers with that status,
    the payload and a Retry-After header."""

    def __init__(self, message: str, status: int = 503, retry_after: float = 2, **extra):
        super().__init__(message)
        self.status = status
        self.retry_after = max(1, int(round(retry_after)))
        self.payload = {"error": message, "busy": True, "retry_after": self.retry_after, **extra}


class Cancelled(Exception):
    """The request's client went away, or the job was cancelled or timed out (CancelToken.check)."""

    def __init__(self, reason: str = "cancelled"):
        super().__init__(reason)
        self.reason = reason


def busy_message(seconds: int) -> str:
    return f"servidor ocupado — tente de novo em {seconds} s / server busy — try again in {seconds} s"


# ------------------------------------------------------------------ cancellation

class CancelToken:
    """Set once, by anyone; read by the code doing the work. Callbacks run in the cancelling thread, once."""

    def __init__(self):
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._callbacks: list = []
        self.reason: str | None = None

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def cancel(self, reason: str = "cancelled") -> bool:
        """True when this call cancelled it (False: it already was)."""
        with self._lock:
            if self._event.is_set():
                return False
            self.reason = reason
            self._event.set()
            callbacks, self._callbacks = self._callbacks, []
        for fn in callbacks:
            try:
                fn()
            except Exception:  # noqa: BLE001 — one failing callback must not stop the others
                pass
        return True

    def on_cancel(self, fn) -> None:
        """Call fn() when cancelled (at once when it already is)."""
        with self._lock:
            if not self._event.is_set():
                self._callbacks.append(fn)
                return
        fn()

    def wait(self, timeout: float | None = None) -> bool:
        return self._event.wait(timeout)

    def check(self) -> None:
        if self._event.is_set():
            raise Cancelled(self.reason or "cancelled")


class _NeverToken(CancelToken):
    """The token of code that runs outside any request or job (pollers, scripts): never cancelled."""

    def cancel(self, reason: str = "cancelled") -> bool:
        return False

    def on_cancel(self, fn) -> None:
        return None


NEVER = _NeverToken()
_local = threading.local()


def current_token() -> CancelToken:
    """The token of the request or job this thread is serving; NEVER outside one. Asking for it is what starts the
    disconnect watch of an HTTP request (requests that never ask cost nothing)."""
    req = getattr(_local, "request", None)
    if req is not None:
        req.arm()
        return req.token
    return getattr(_local, "token", None) or NEVER


@contextlib.contextmanager
def use_token(token: CancelToken):
    """Make `token` this thread's current token for the block (job runners; fan-out threads through carry)."""
    prev_req, prev = getattr(_local, "request", None), getattr(_local, "token", None)
    _local.request, _local.token = None, token
    try:
        yield token
    finally:
        _local.request, _local.token = prev_req, prev


def carry(fn):
    """fn bound to the caller's token, for work handed to another thread (a ThreadPoolExecutor of a handler):
    pool.submit(admission.carry(load), ticker). Without it the pool thread's downloads see NEVER."""
    token = current_token()

    def bound(*args, **kw):
        with use_token(token):
            return fn(*args, **kw)
    return bound


def body_consumed() -> None:
    """The HTTP layer read the request body: from now on anything readable on the socket is the client leaving, so
    the disconnect watch may start (a GET has no body and needs no call)."""
    req = getattr(_local, "request", None)
    if req is not None:
        req.body_done = True


def detach() -> None:
    """The handler handed its connection to another owner (PL-3: pushserver's broadcaster thread keeps the push
    stream open): when the handler returns, the lane thread is freed but must not close the socket."""
    req = getattr(_local, "request", None)
    if req is not None:
        req.detached = True


def answered() -> None:
    """The HTTP layer is about to write the complete answer (or finished a stream): the work is over, so the client
    closing its side from now on is the normal end of an HTTP/1.0 exchange, not a cancellation. Without this a
    client that hangs up right after the last byte could be counted as a disconnect (and the token cancelled) in
    the instant before the lane thread disarms the watch."""
    req = getattr(_local, "request", None)
    if req is not None:
        req.disarm()


# ------------------------------------------------------------------ downloads

DOWNLOADS_TOTAL = 24      # sockets to providers at once; before C13 only (HTTP threads x per-request pools) bounded it
DOWNLOADS_PER_HOST = 6    # what a browser opens to one origin; polite to every provider
DOWNLOAD_WAIT = 20.0      # seconds a download may wait for a slot (the UI gives a request 30 s)


class DownloadGate:
    """At most `total` downloads at once, `per_host` to one host. acquire() waits up to `wait` seconds for a slot,
    then raises Busy; a cancelled token stops the wait with Cancelled."""

    def __init__(self, total: int | None = None, per_host: int | None = None, wait: float | None = None):
        self.total = total or env_int("PERSONALBB_DOWNLOADS", DOWNLOADS_TOTAL, 1, 512)
        self.per_host = per_host or env_int("PERSONALBB_DOWNLOADS_PER_HOST", DOWNLOADS_PER_HOST, 1, 512)
        self.wait = env_float("PERSONALBB_DOWNLOAD_WAIT", DOWNLOAD_WAIT, 0.0, 600.0) if wait is None else wait
        self._cond = threading.Condition()
        self._active = 0
        self._hosts: dict[str, int] = {}
        self._waiting = 0
        self.peak = 0
        self.rejected = 0
        self.granted = 0

    def acquire(self, host: str, token: CancelToken = NEVER):
        """A slot for one download to `host`; returns its release() (idempotent)."""
        host = (host or "?").lower()
        deadline = time.monotonic() + self.wait
        with self._cond:
            self._waiting += 1
            try:
                while self._active >= self.total or self._hosts.get(host, 0) >= self.per_host:
                    token.check()
                    left = deadline - time.monotonic()
                    if left <= 0:
                        self.rejected += 1
                        scope = "total" if self._active >= self.total else "host"
                        raise Busy("muitos downloads em andamento — tente de novo em instantes / "
                                   "too many downloads in progress — try again in a moment",
                                   503, retry_after=5, scope=scope)
                    self._cond.wait(min(left, 0.25))  # short naps: the token has no way to wake this condition
                token.check()
                self._active += 1
                self._hosts[host] = self._hosts.get(host, 0) + 1
                self.peak = max(self.peak, self._active)
                self.granted += 1
            finally:
                self._waiting -= 1
        released = []

        def release():
            if released:
                return
            released.append(1)
            with self._cond:
                self._active -= 1
                n = self._hosts.get(host, 1) - 1
                if n > 0:
                    self._hosts[host] = n
                else:
                    self._hosts.pop(host, None)
                self._cond.notify_all()
        return release

    def snapshot(self) -> dict:
        with self._cond:
            return {"active": self._active, "waiting": self._waiting, "limit": self.total, "per_host": self.per_host,
                    "wait_seconds": self.wait, "peak": self.peak, "granted": self.granted, "rejected": self.rejected,
                    "hosts": dict(sorted(self._hosts.items()))}


DOWNLOADS = DownloadGate()


# ------------------------------------------------------------------ jobs

_QUEUES: "weakref.WeakValueDictionary[str, JobQueue]" = weakref.WeakValueDictionary()


class JobHandle:
    """One submitted job. state: queued → running → done | error | cancelled (cancelled also when it never ran)."""

    __slots__ = ("id", "key", "fn", "timeout", "token", "state", "error", "created", "started", "finished",
                 "timed_out")

    def __init__(self, jid: int, fn, key, timeout):
        self.id, self.fn, self.key, self.timeout = jid, fn, key, timeout
        self.token = CancelToken()
        self.state = "queued"
        self.error: str | None = None
        self.created = time.monotonic()
        self.started: float | None = None
        self.finished: float | None = None
        self.timed_out = False

    @property
    def active(self) -> bool:
        return self.state in ("queued", "running")


class JobQueue:
    """Jobs of one kind: at most `parallel` run at once, on runner threads named job-<kind>-N that are started on
    demand and end when nothing is left to run; at most `max_queued` wait — running + queued never exceed
    parallel + max_queued, and submit raises Busy 429 beyond that.
    Jobs with the same `key` never run at the same time: the later one stays queued without holding a runner.

    fn(handle) runs with handle.token as the thread's current token. A timeout cancels the token with the reason
    "timeout": a thread cannot be killed, so fn must check its token (or run its work in a child process under
    ChildWatch); until it returns it keeps its runner — the number of threads never grows past `parallel`."""

    def __init__(self, kind: str, parallel: int = 2, max_queued: int = 8, retry_after: float = 10):
        self.kind, self.parallel, self.max_queued, self.retry_after = kind, parallel, max_queued, retry_after
        self._lock = threading.Lock()
        self._idle = threading.Condition(self._lock)
        self._queued: collections.deque[JobHandle] = collections.deque()
        self._running: dict[int, JobHandle] = {}
        self._threads: set[threading.Thread] = set()
        self._ending: list[threading.Thread] = []  # runners that found nothing to run and are returning (join)
        self._seq = 0
        self._names = 0
        self.submitted = self.rejected = self.cancelled_queued = self.cancelled_running = self.timeouts = 0
        _QUEUES[kind] = self

    # -- submit / cancel

    def submit(self, fn, key=None, timeout: float | None = None) -> JobHandle:
        with self._lock:
            if len(self._queued) + len(self._running) >= self.parallel + self.max_queued:
                self.rejected += 1
                n = len(self._queued)
                raise Busy(f"fila de {self.kind} cheia ({n} aguardando) — tente de novo depois / "
                           f"{self.kind} queue full ({n} waiting) — try again later",
                           429, self.retry_after, kind=self.kind, queued=n, limit=self.max_queued)
            self._seq += 1
            h = JobHandle(self._seq, fn, key, timeout)
            self._queued.append(h)
            self.submitted += 1
            self._spawn()
        return h

    def cancel(self, handle: JobHandle, reason: str = "cancelled") -> str:
        """"queued": it was still waiting and will never run; "running": its token is now cancelled; "finished"."""
        with self._lock:
            if handle.state == "queued":
                with contextlib.suppress(ValueError):
                    self._queued.remove(handle)
                handle.state, handle.error, handle.finished = "cancelled", reason, time.monotonic()
                self.cancelled_queued += 1
                self._idle.notify_all()
                where = "queued"
            elif handle.state == "running":
                self.cancelled_running += 1
                where = "running"
            else:
                return "finished"
        handle.token.cancel(reason)
        return where

    # -- runners

    def _key_busy(self, key) -> bool:
        return key is not None and any(h.key == key for h in self._running.values())

    def _pick(self) -> JobHandle | None:
        for h in self._queued:
            if not self._key_busy(h.key):
                self._queued.remove(h)
                return h
        return None

    def _spawn(self) -> None:
        """Start a runner when one more job could run now (caller holds the lock)."""
        startable = sum(1 for h in self._queued if not self._key_busy(h.key))
        idle_runners = len(self._threads) - len(self._running)
        if startable > idle_runners and len(self._threads) < self.parallel:
            self._names += 1
            t = threading.Thread(target=self._runner, name=f"job-{self.kind}-{self._names}", daemon=True)
            self._threads.add(t)
            t.start()

    def _runner(self) -> None:
        me = threading.current_thread()
        while True:
            with self._lock:
                h = self._pick()
                if h is None:
                    self._threads.discard(me)
                    self._ending = [t for t in self._ending if t.is_alive()] + [me]
                    self._idle.notify_all()
                    return
                h.state, h.started = "running", time.monotonic()
                self._running[h.id] = h
                self._spawn()
            self._run(h)
            with self._lock:
                self._running.pop(h.id, None)
                h.finished = time.monotonic()
                self._spawn()

    def _run(self, h: JobHandle) -> None:
        timer = None
        if h.timeout:
            def expire():
                h.timed_out = True
                with self._lock:
                    self.timeouts += 1
                h.token.cancel("timeout")
            timer = threading.Timer(h.timeout, expire)
            timer.name, timer.daemon = f"job-{self.kind}-timeout-{h.id}", True
            timer.start()
        try:
            with use_token(h.token):
                h.fn(h)
            h.state = "cancelled" if h.token.cancelled else "done"
            h.error = h.token.reason if h.token.cancelled else None
        except Cancelled as e:
            h.state, h.error = "cancelled", e.reason
        except BaseException as e:  # noqa: BLE001 — a job's failure is its own record, the runner goes on
            h.state, h.error = "error", f"{type(e).__name__}: {e}"
        finally:
            if timer is not None:
                timer.cancel()
                timer.join()

    # -- inspection

    def join(self, timeout: float | None = None) -> bool:
        """Wait until nothing is queued or running and every runner thread has ended (tests, shutdown)."""
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._lock:
            while self._queued or self._running or self._threads:
                left = None if deadline is None else deadline - time.monotonic()
                if left is not None and left <= 0:
                    return False
                self._idle.wait(left if left is None else min(left, 0.1))
            ending, self._ending = self._ending, []
        for t in ending:  # they have left the queue; wait for the threads themselves to be gone
            t.join(None if deadline is None else max(0.0, deadline - time.monotonic()))
        return not any(t.is_alive() for t in ending)

    def snapshot(self) -> dict:
        with self._lock:
            return {"running": len(self._running), "queued": len(self._queued), "threads": len(self._threads),
                    "parallel": self.parallel, "max_queued": self.max_queued, "submitted": self.submitted,
                    "rejected": self.rejected, "cancelled_queued": self.cancelled_queued,
                    "cancelled_running": self.cancelled_running, "timeouts": self.timeouts}


# ------------------------------------------------------------------ child processes

KILL_GRACE = 3.0


def kill_tree(proc: subprocess.Popen, grace: float = KILL_GRACE) -> None:
    """End proc and its children, and wait for it. POSIX: SIGTERM, `grace` seconds, SIGKILL. Windows has no polite
    signal for a windowless process: taskkill /T /F ends the tree, TerminateProcess is the fallback."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=5,
                           stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        with contextlib.suppress(OSError):
            proc.terminate()
        try:
            proc.wait(grace)
        except subprocess.TimeoutExpired:
            pass
    if proc.poll() is None:
        with contextlib.suppress(OSError):
            proc.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(grace)


class ChildWatch:
    """with ChildWatch(proc, token, over_limit) as w: ...read the child's output, wait for it...

    A watcher thread (child-watch-<pid>) ends the process tree when the token is cancelled or over_limit() turns
    true (checked every `poll` seconds; w.timed_out says which). Leaving the block — normally or through an
    exception — ends a child that is still alive and joins the watcher: nothing outlives it."""

    def __init__(self, proc: subprocess.Popen, token: CancelToken = NEVER, over_limit=None, poll: float = 0.25,
                 grace: float = KILL_GRACE):
        self.proc, self.token, self.over_limit, self.poll, self.grace = proc, token, over_limit, poll, grace
        self.timed_out = False
        self.cancelled = False
        self._done = threading.Event()
        self._wake = threading.Event()  # set by the token or by the end of the block: neither waits for a poll
        self._thread = threading.Thread(target=self._watch, name=f"child-watch-{proc.pid}", daemon=True)

    def _watch(self) -> None:
        self.token.on_cancel(self._wake.set)
        while not self._done.is_set():
            if self.token.cancelled:
                self.cancelled = True
                return kill_tree(self.proc, self.grace)
            if self.over_limit is not None and self.over_limit():
                self.timed_out = True
                return kill_tree(self.proc, self.grace)
            if self.proc.poll() is not None:
                return
            self._wake.wait(self.poll)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._done.set()
        self._wake.set()
        self._thread.join()
        kill_tree(self.proc, self.grace)  # no-op when it already ended
        return False


# ------------------------------------------------------------------ HTTP lanes

FAST, GENERAL, STREAM, CPU = "fast", "general", "stream", "cpu"

# Fast lane: answered from memory, never from the network or a long query. Health keeps the shell from restarting
# a busy worker; job polling and cancel keep "cancel confirmed within 2 s" true while the other lanes are full.
FAST_PATHS = frozenset({"/api/health", "/api/admission", "/api/algo/jobs",
                        "/api/push/stream", "/api/push/status"})  # PL-3: the stream GET only hands its socket over
FAST_PREFIXES = ("/api/algo/job/",)
FAST_POST = frozenset({"/api/algo/cancel", "/api/push/subs"})
# Stream lane: every POST under /api/ai/ calls a model (ask, sear, optimize, doc summary / Q&A, news brief, SQL,
# workflow render / distill) except the bookkeeping ones below.
STREAM_PREFIX = "/api/ai/"
STREAM_EXEMPT = frozenset({"/api/ai/settings", "/api/ai/consent", "/api/ai/workflows", "/api/ai/workflows/delete",
                           "/api/ai/workflows/import", "/api/ai/memory",  # memory: AF-5.1 (deletes end in /delete)
                           "/api/ai/report/quote",  # AF-5.2: a quote makes no model call (the report itself does)
                           "/api/ai/watch"})  # AF-5.4: watcher settings; everything under /api/ai/watch/ too (below)
STREAM_EXEMPT_PREFIXES = ("/api/ai/watch/", "/api/ai/telemetry/", "/api/ai/workspace/")  # AF-5.4 / PBB-01 / PBB-10: bookkeeping & workspace diff ops, not LLM streams
# CPU lane: simulations, optimisers and model fits (PORTOPT, BTST, OBT, RBT, DCFMC, PLAN, GARCH/VOLS, REGM, RMAP,
# FCST, REG, PAIR scan, HYPO run, TSCR, FACT, VTGT). A judgement list: add a route when it computes for seconds.
CPU_PATHS = frozenset({"/api/portopt", "/api/btst", "/api/bt/run", "/api/bt/optimize", "/api/plan/run", "/api/rmap",
                       "/api/fcst", "/api/reg", "/api/pair/scan", "/api/hypo/run", "/api/tscr", "/api/fact", "/api/vtgt",
                       "/api/factor-risk", "/api/portopt/constrained"})
CPU_PREFIXES = ("/api/obt/", "/api/rbt/", "/api/dcfmc/", "/api/garch/", "/api/vols/", "/api/regm/")

HTTP_THREADS_DEFAULT = 16
PEEK_BYTES = 4096


def classify(method: str, path: str) -> str:
    """The lane of a request, from its method and path (no query string)."""
    if method == "OPTIONS":
        return FAST
    if method == "GET" and (path in FAST_PATHS or path.startswith(FAST_PREFIXES)):
        return FAST
    if method == "POST":
        if path in FAST_POST:
            return FAST
        if path.startswith(STREAM_PREFIX) and path not in STREAM_EXEMPT and not path.endswith("/delete")                 and not path.startswith(STREAM_EXEMPT_PREFIXES):
            return STREAM
    if path in CPU_PATHS or path.startswith(CPU_PREFIXES):
        return CPU
    return GENERAL


def parse_head(data: bytes) -> tuple[str, str, str | None]:
    """(method, path, Origin) from the first bytes of a request; ("", "", None) when they are not a request line."""
    line, _, rest = data.partition(b"\n")
    parts = line.split()
    if len(parts) < 2:
        return "", "", None
    try:
        method, target = parts[0].decode("ascii").upper(), parts[1].decode("ascii")
    except UnicodeDecodeError:
        return "", "", None
    origin = None
    for h in rest.split(b"\n"):
        if h[:7].lower() == b"origin:":
            origin = h[7:].strip().decode("latin-1")
            break
    return method, target.split("?", 1)[0].split("#", 1)[0], origin


def lane_specs(general_threads: int | None = None) -> dict[str, dict]:
    """Threads, queue length, Retry-After and longest queue wait per lane (docs/admission.md has the reasons).
    Read from the environment when a server starts, so a test or a small machine can shrink them."""
    g = general_threads or env_int("PERSONALBB_HTTP_THREADS", HTTP_THREADS_DEFAULT, 1, 256)
    wait = env_float("PERSONALBB_HTTP_MAX_WAIT", 20.0, 0.05, 600.0)
    return {
        FAST: {"threads": env_int("PERSONALBB_FAST_THREADS", 2, 1, 16), "queue": env_int("PERSONALBB_FAST_QUEUE", 32, 1, 1024),
               "retry_after": 1, "max_wait": min(wait, 5.0)},
        GENERAL: {"threads": g, "queue": env_int("PERSONALBB_HTTP_QUEUE", 64, 1, 4096), "retry_after": 2, "max_wait": wait},
        STREAM: {"threads": env_int("PERSONALBB_STREAM_THREADS", 6, 1, 64), "queue": env_int("PERSONALBB_STREAM_QUEUE", 6, 1, 256),
                 "retry_after": 5, "max_wait": wait},
        CPU: {"threads": env_int("PERSONALBB_CPU_THREADS", 1, 1, 32), "queue": env_int("PERSONALBB_CPU_QUEUE", 12, 1, 1024),
              "retry_after": 5, "max_wait": wait},
    }


class _Conn:
    __slots__ = ("sock", "addr", "since", "origin", "bodyless")

    def __init__(self, sock, addr):
        self.sock, self.addr, self.since, self.origin, self.bodyless = sock, addr, time.monotonic(), None, False


class _Lane:
    def __init__(self, name: str, spec: dict):
        self.name = name
        self.threads, self.retry_after, self.max_wait = spec["threads"], spec["retry_after"], spec["max_wait"]
        self.limit = spec["queue"]
        self.q: queue.SimpleQueue = queue.SimpleQueue()  # bounded by `inside`, counted by the intake thread
        self.inside = 0  # connections admitted and not finished: being served + waiting; never > threads + limit
        self.busy = 0
        self.served = self.rejected = self.shed = 0
        self.wait_max = 0.0

    def snapshot(self) -> dict:
        return {"threads": self.threads, "busy": self.busy, "queued": max(0, self.inside - self.busy), "queue_limit": self.limit,
                "served": self.served, "rejected_full": self.rejected, "rejected_waited": self.shed,
                "max_wait_seconds": self.max_wait, "longest_wait_ms": round(self.wait_max * 1000, 1),
                "retry_after": self.retry_after}


class _Request:
    """The request a lane thread is serving: its token, and the disconnect watch (started on the first
    current_token() call once the body was read)."""

    __slots__ = ("intake", "sock", "token", "body_done", "dup", "finished", "detached")

    def __init__(self, intake, sock, body_done: bool):
        self.intake, self.sock, self.body_done = intake, sock, body_done
        self.token = CancelToken()
        self.dup = None
        self.finished = False
        self.detached = False  # PL-3: detach() — the socket now belongs to someone else

    def arm(self) -> None:
        if self.dup is not None or not self.body_done or self.finished:
            return
        try:
            if self.sock.gettimeout() is None:  # a blocking socket: a non-blocking duplicate would change it too
                self.body_done = False
                return
            dup = self.sock.dup()
            dup.setblocking(False)
        except OSError:
            self.body_done = False
            return
        self.dup = dup
        self.intake._command("watch", dup, self)

    def disarm(self) -> None:
        self.finished = True
        if self.dup is not None:
            self.intake._command("unwatch", self.dup, None)
            self.dup = None


_INTAKES: "weakref.WeakSet[Intake]" = weakref.WeakSet()
LINGER_S = 0.5     # a refused connection stays half-open this long so its 503 is read before the close
LINGER_MAX = 256   # at most this many refused connections wait for their close
_SELECT_LIMIT = 500 if os.name == "nt" else 4000  # select() takes 512 sockets on Windows


class Intake:
    """The admission side of the HTTP server (app.Server owns one).

    accept(sock, addr)       from the accept loop: never blocks.
    serve(sock, addr)        callback run on a lane thread for an admitted connection: handles the request.
    discard(sock)            callback that closes a connection (served or not).
    idle_timeout()           seconds a connection may stay silent before it is closed (and the socket timeout of a
                             connection handed to a lane).
    """

    def __init__(self, serve, discard, general_threads: int | None = None, origins=(), idle_timeout=lambda: 60,
                 on_thread_exit=None):
        self._serve, self._discard, self._origins, self._idle_timeout = serve, discard, origins, idle_timeout
        self._on_thread_exit = on_thread_exit
        self.lanes = {name: _Lane(name, spec) for name, spec in lane_specs(general_threads).items()}
        workers = sum(lane.threads for lane in self.lanes.values())
        self.pending_limit = max(4, min(env_int("PERSONALBB_HTTP_PENDING", 128, 1, 4000), _SELECT_LIMIT - workers - 8))
        self._lock = threading.Lock()
        self._commands: collections.deque = collections.deque()
        self._wake_r, self._wake_w = socket.socketpair()
        self._wake_r.setblocking(False)
        self._wake_w.setblocking(False)
        self._closing = False
        self._stopped = False  # the intake thread has ended: nobody reads the commands any more
        self.pending = 0
        self.rejected_pending = self.idle_closed = self.disconnects = self.errors = 0
        self._lingering: collections.deque = collections.deque()  # (close at, socket) of refused connections
        self.threads: list[threading.Thread] = [threading.Thread(target=self._loop, name="http-intake", daemon=True)]
        for lane in self.lanes.values():
            prefix = "http" if lane.name == GENERAL else f"http-{lane.name}"
            self.threads += [threading.Thread(target=self._work, args=(lane,), name=f"{prefix}-{i}", daemon=True)
                             for i in range(lane.threads)]
        for t in self.threads:
            t.start()
        _INTAKES.add(self)

    # -- called from other threads

    def accept(self, sock, addr) -> None:
        sock.setblocking(False)
        self._command("new", _Conn(sock, addr), None)

    def _command(self, op: str, obj, extra) -> None:
        with self._lock:
            stopped = self._stopped
            if not stopped:
                self._commands.append((op, obj, extra))
        if stopped:
            return self._orphan(op, obj)
        try:
            self._wake_w.send(b"\0")
        except OSError:
            pass  # full of wake-ups already (or closing: the loop's last pass takes the command)

    def _orphan(self, op: str, obj) -> None:
        """A command nobody will run: close what it carries."""
        if op == "new":
            self._discard(obj.sock)
        else:
            with contextlib.suppress(OSError):
                obj.close()

    def close(self) -> None:
        if self._closing:
            return
        self._closing = True
        with contextlib.suppress(OSError):
            self._wake_w.send(b"\0")
        for lane in self.lanes.values():
            for _ in range(lane.threads):
                lane.q.put(None)  # after the connections already queued, which are still served

    # -- intake thread

    def _loop(self) -> None:
        sel = selectors.DefaultSelector()
        sel.register(self._wake_r, selectors.EVENT_READ, None)
        waiting: dict = {}   # socket -> _Conn, connections that have not sent anything yet
        watched: dict = {}   # duplicate socket -> _Request in flight (None once its watch ended)
        try:
            while not self._closing:
                try:
                    self._turn(sel, waiting, watched)
                except Exception:  # noqa: BLE001 — the intake must survive anything one connection does
                    self.errors += 1
                    import traceback
                    traceback.print_exc()
        finally:
            with self._lock:
                self._stopped = True
                left = list(self._commands)
                self._commands.clear()
            for conn in list(waiting.values()):
                self._drop(sel, waiting, conn)
            self._sweep_lingering(everything=True)
            for dup in list(watched):
                with contextlib.suppress(OSError):
                    dup.close()
            for op, obj, _ in left:
                self._orphan(op, obj)
            sel.close()
            self._wake_r.close()
            self._wake_w.close()

    def _turn(self, sel, waiting: dict, watched: dict) -> None:
        self._sweep_lingering()
        for key, _ in sel.select(self._next_timeout(waiting)):
            if key.data is None:
                with contextlib.suppress(OSError):
                    while self._wake_r.recv(4096):
                        pass
            elif key.data == "new":
                self._first_bytes(sel, waiting, key.fileobj)
            else:
                self._client_event(sel, watched, key.fileobj)
        while self._commands:
            op, obj, extra = self._commands.popleft()
            if op == "new":
                if len(waiting) >= self.pending_limit:
                    self.rejected_pending += 1
                    self._reject(obj, GENERAL, self.lanes[GENERAL].retry_after)
                    continue
                waiting[obj.sock] = obj
                sel.register(obj.sock, selectors.EVENT_READ, "new")
                self._first_bytes(sel, waiting, obj.sock)  # usually there already: no second select round
            elif op == "watch":
                if extra.finished or len(waiting) + len(watched) >= _SELECT_LIMIT:
                    with contextlib.suppress(OSError):
                        obj.close()
                    continue
                watched[obj] = extra
                sel.register(obj, selectors.EVENT_READ, "watch")
            else:  # unwatch
                if obj in watched:
                    if watched.pop(obj) is not None:
                        with contextlib.suppress(KeyError, ValueError, OSError):
                            sel.unregister(obj)
                with contextlib.suppress(OSError):
                    obj.close()
        self._expire(sel, waiting)
        self.pending = len(waiting)

    def _next_timeout(self, waiting: dict) -> float:
        if not waiting:
            return 1.0
        oldest = min(c.since for c in waiting.values())
        return max(0.01, min(1.0, oldest + (self._idle_timeout() or 60) - time.monotonic()))

    def _expire(self, sel, waiting: dict) -> None:
        if not waiting:
            return
        limit = time.monotonic() - (self._idle_timeout() or 60)
        for conn in [c for c in waiting.values() if c.since <= limit]:
            self.idle_closed += 1
            self._drop(sel, waiting, conn)

    def _drop(self, sel, waiting: dict, conn: _Conn) -> None:
        waiting.pop(conn.sock, None)
        with contextlib.suppress(KeyError, ValueError, OSError):
            sel.unregister(conn.sock)
        self._discard(conn.sock)

    def _first_bytes(self, sel, waiting: dict, sock) -> None:
        conn = waiting.get(sock)
        if conn is None:
            return
        try:
            data = sock.recv(PEEK_BYTES, socket.MSG_PEEK)
        except (BlockingIOError, InterruptedError):
            return  # nothing yet: stays registered
        except OSError:
            return self._drop(sel, waiting, conn)
        if not data:  # connected and closed without a request (a browser's unused preconnect)
            return self._drop(sel, waiting, conn)
        waiting.pop(sock, None)
        with contextlib.suppress(KeyError, ValueError, OSError):
            sel.unregister(sock)
        method, path, conn.origin = parse_head(data)
        lane = self.lanes[classify(method, path)]
        conn.bodyless = method in ("GET", "HEAD", "OPTIONS")  # no body to wait for: the disconnect watch may start
        with self._lock:
            # Full = every thread taken and the queue at its limit. Counted on what is inside the lane, not on the
            # queue's length: a connection an idle thread is about to pick up is not "waiting".
            full = lane.inside >= lane.threads + lane.limit
            if not full:
                lane.inside += 1
        if full:
            lane.rejected += 1
            return self._reject(conn, lane.name, lane.retry_after)
        conn.since = time.monotonic()
        try:
            sock.settimeout(self._idle_timeout() or 60)
        except OSError:
            with self._lock:
                lane.inside -= 1
            return self._discard(sock)
        lane.q.put(conn)

    def _client_event(self, sel, watched: dict, dup) -> None:
        req = watched.get(dup)
        if req is None:
            return
        try:
            gone = dup.recv(1, socket.MSG_PEEK) == b""
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            gone = True
        # Either way the watch ends: bytes after the request are not a disconnect, and would wake select forever.
        # The duplicate itself is closed by the request's unwatch.
        watched[dup] = None
        with contextlib.suppress(KeyError, ValueError, OSError):
            sel.unregister(dup)
        if gone and not req.finished:
            self.disconnects += 1
            req.token.cancel("client disconnected")

    def _reject(self, conn: _Conn, lane: str, retry_after: int, status: int = 503) -> None:
        """503 + Retry-After straight onto the socket (the request was only peeked at, never parsed)."""
        body = json.dumps({"error": busy_message(retry_after), "busy": True, "lane": lane, "retry_after": retry_after},
                          ensure_ascii=False).encode("utf-8")
        head = (f"HTTP/1.0 {status} Service Unavailable\r\nContent-Type: application/json; charset=utf-8\r\n"
                f"Content-Length: {len(body)}\r\nRetry-After: {retry_after}\r\nConnection: close\r\n")
        if conn.origin in self._origins:
            head += f"Access-Control-Allow-Origin: {conn.origin}\r\nVary: Origin\r\n"
        try:
            conn.sock.setblocking(False)
            conn.sock.send(head.encode("latin-1") + b"\r\n" + body)  # a few hundred bytes: fits a fresh send buffer
            for _ in range(64):  # read what the client already sent, or closing would reset the connection
                if not conn.sock.recv(65536):
                    break
        except OSError:
            pass
        # Do not close yet: bytes of the request that arrive after this point (a POST body right behind its
        # headers) would turn the close into a reset, and on Windows a reset can discard the 503 before the client
        # reads it. Say "no more data" and close a moment later.
        with contextlib.suppress(OSError):
            conn.sock.shutdown(socket.SHUT_WR)
        with self._lock:
            self._lingering.append((time.monotonic() + LINGER_S, conn.sock))
        self._sweep_lingering()

    def _sweep_lingering(self, everything: bool = False) -> None:
        """Close the rejected connections whose moment has passed (all of them at shutdown, and the oldest beyond
        LINGER_MAX so a flood of refusals cannot hold sockets). Called on every intake turn and every refusal."""
        now, due = time.monotonic(), []
        with self._lock:
            while self._lingering and (everything or self._lingering[0][0] <= now or len(self._lingering) > LINGER_MAX):
                due.append(self._lingering.popleft()[1])
        for sock in due:
            with contextlib.suppress(OSError):
                while sock.recv(65536):  # non-blocking: what arrived meanwhile
                    pass
            self._discard(sock)

    # -- lane threads

    def _work(self, lane: _Lane) -> None:
        try:
            while (conn := lane.q.get()) is not None:
                waited = time.monotonic() - conn.since
                with self._lock:
                    lane.busy += 1
                    lane.wait_max = max(lane.wait_max, waited)
                try:
                    if waited > lane.max_wait:  # the client has most likely given up: do not start the work
                        lane.shed += 1
                        self._reject(conn, lane.name, lane.retry_after)
                        continue
                    req = _local.request = _Request(self, conn.sock, conn.bodyless)
                    try:
                        self._serve(conn.sock, conn.addr)
                    finally:
                        _local.request = None
                        req.disarm()  # before the socket closes: the client hanging up now is not a cancellation
                        if not req.detached:
                            self._discard(conn.sock)
                        lane.served += 1
                finally:
                    with self._lock:
                        lane.busy -= 1
                        lane.inside -= 1
        finally:
            if self._on_thread_exit is not None:
                self._on_thread_exit()

    def snapshot(self) -> dict:
        return {"lanes": {name: lane.snapshot() for name, lane in self.lanes.items()},
                "threads": len(self.threads), "pending": self.pending, "pending_limit": self.pending_limit,
                "rejected_pending": self.rejected_pending, "idle_closed": self.idle_closed,
                "client_disconnects": self.disconnects, "intake_errors": self.errors}


# ------------------------------------------------------------------ diagnostics

def snapshot() -> dict:
    servers = [i for i in list(_INTAKES) if not i._closing]
    return {"http": servers[-1].snapshot() if servers else None,
            "downloads": DOWNLOADS.snapshot(),
            "jobs": {kind: q.snapshot() for kind, q in sorted(_QUEUES.items())},
            "process_threads": threading.active_count()}


def h_admission(q):
    """Admission state (C13): per HTTP lane the threads, busy, queued and rejected counts; concurrent downloads and the caps; job queues (running, queued, limits); the process's thread count. Diagnostics only, answered from memory."""
    return snapshot()


ROUTES_GET = [(r"^/api/admission$", h_admission)]
ROUTES_POST: list = []
