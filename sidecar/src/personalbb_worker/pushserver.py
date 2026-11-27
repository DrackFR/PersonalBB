"""Push channel worker → UI (PL-3): one long-lived NDJSON response per connection, owned by ONE broadcaster thread.

    GET  /api/push/stream?topics=a,b&flush=250   the stream (application/x-ndjson, HTTP/1.0: ends when the socket closes)
    POST /api/push/subs   {conn, key, add?, remove?, resync?}   edit that connection's topics without reconnecting
    GET  /api/push/status                         hub, connections, producers (diagnostics, from memory)

How a connection avoids holding a lane thread: the GET is classified to the fast lane (admission.FAST_PATHS). Its
handler checks the caps, writes the response headers, calls admission.detach() — the lane thread then returns
without closing the socket — and hands the socket to the server's Broadcaster. That thread (push-broadcast, started
with the first connection, ended by Server.server_close) owns every push socket: non-blocking writes through one
selector, a byte budget per connection, heartbeats, and the hub's flushes. 50 idle push connections cost 50 sockets
and zero threads (test_push_http).

Messages, limits and rules: docs/push.md. The pure state (topics, seq, conflation, expiry) is pushhub.py.
"""

import collections
import contextlib
import hmac
import json
import secrets
import selectors
import socket
import threading
import time
import weakref

from . import admission, pushproducers
from .pushhub import FLUSH_MS, HUB, TOPICS_PER_CONN, Hub

PROTOCOL = 1
MAX_CONNS = 32            # push connections per worker (one per app normally; one per window without Web Locks)
MAX_QUEUED_KB = 2048      # bytes waiting to be written to one connection before it is dropped as too slow
LOW_WATER = 256 * 1024    # with more than this waiting, no new messages are serialised (the hub keeps conflating)
HEARTBEAT_S = 15.0        # a heartbeat line after this long without any other line
STALL_S = 30.0            # bytes waiting and none accepted by the client for this long: dropped
COLLECT_BATCH = 64        # topics serialised per connection per turn (a snapshot of 512 topics goes out in pieces)
CHUNK = 256 * 1024
MAX_SUBS_EDIT = 512       # topics in one POST /api/push/subs list

_BROADCASTERS: "weakref.WeakSet[Broadcaster]" = weakref.WeakSet()


def _line(msg: dict) -> bytes:
    return (json.dumps(msg, ensure_ascii=False, separators=(",", ":"), default=str) + "\n").encode("utf-8")


class _Conn:
    __slots__ = ("id", "key", "sock", "out", "opened", "last_line", "last_progress", "sent_bytes", "lines", "addr",
                 "events", "flush_ms", "dropped")

    def __init__(self, cid, key, sock, addr, flush_ms):
        now = time.monotonic()
        self.id, self.key, self.sock, self.addr, self.flush_ms = cid, key, sock, addr, flush_ms
        self.out = bytearray()
        self.opened = self.last_line = self.last_progress = now
        self.sent_bytes = self.lines = 0
        self.events = 0
        self.dropped: str | None = None


class Broadcaster:
    """The push sockets of one HTTP server (app.Server.push). Thread-safe entry points: open/start/abort (lane thread
    of the stream GET), edit (lane thread of the POST), close (server shutdown), snapshot."""

    def __init__(self, hub: Hub = HUB, max_conns: int | None = None, max_queued: int | None = None,
                 heartbeat: float | None = None, stall: float | None = None):
        self.hub = hub
        self.max_conns = max_conns or admission.env_int("PERSONALBB_PUSH_CONNS", MAX_CONNS, 1, 400)
        self.max_queued = max_queued or admission.env_int("PERSONALBB_PUSH_QUEUE_KB", MAX_QUEUED_KB, 16, 65536) * 1024
        self.heartbeat = heartbeat or admission.env_float("PERSONALBB_PUSH_HEARTBEAT_S", HEARTBEAT_S, 0.05, 300.0)
        self.stall = stall or admission.env_float("PERSONALBB_PUSH_STALL_S", STALL_S, 0.1, 600.0)
        self.topics_per_conn = admission.env_int("PERSONALBB_PUSH_TOPICS", TOPICS_PER_CONN, 1, 4096)
        self._lock = threading.Lock()
        self._conns: dict[str, _Conn] = {}
        self._commands: collections.deque = collections.deque()
        self._thread: threading.Thread | None = None
        self._wake_r = self._wake_w = None
        self._woken = False
        self._closing = False
        self.accepted = self.refused = self.closed_by_client = self.dropped_slow = self.dropped_stalled = 0
        self.peak = 0
        self.turns = 0
        _BROADCASTERS.add(self)
        if hub.notify is None:
            hub.notify = _notify_all

    # ---------------------------------------------------------------- lane threads

    def open(self, sock, addr, flush_ms: int | None) -> _Conn:
        """Reserve a place (raises admission.Busy 503 when full or closing). Nothing is written yet."""
        with self._lock:
            if self._closing:
                raise admission.Busy("push encerrando / push shutting down", 503, retry_after=5, lane="push")
            if len(self._conns) >= self.max_conns:
                self.refused += 1
                raise admission.Busy(f"conexões push esgotadas ({self.max_conns}) / push connections full "
                                     f"({self.max_conns})", 503, retry_after=10, lane="push", limit=self.max_conns)
            cid = secrets.token_hex(8)
            conn = _Conn(cid, secrets.token_urlsafe(18), sock, addr, flush_ms)
            sub = self.hub.open(cid, flush_ms, self.topics_per_conn)
            conn.flush_ms = round(sub.flush_s * 1000)
            self._conns[cid] = conn
            self.peak = max(self.peak, len(self._conns))
        return conn

    def start(self, conn: _Conn, topics) -> None:
        """The headers went out: subscribe the initial topics, queue the hello, hand the socket to the thread."""
        added, refused = self.hub.subscribe(conn.id, topics) if topics else ([], [])
        conn.out += _line({"t": "hello", "v": PROTOCOL, "conn": conn.id, "key": conn.key, "flush_ms": conn.flush_ms,
                           "hb_ms": round(self.heartbeat * 1000), "max_topics": self.topics_per_conn,
                           "topics": added, "refused": refused})
        with self._lock:
            self.accepted += 1
            if self._thread is None and not self._closing:
                self._wake_r, self._wake_w = socket.socketpair()
                self._wake_r.setblocking(False)
                self._wake_w.setblocking(False)
                self._thread = threading.Thread(target=self._loop, name="push-broadcast", daemon=True)
                self._thread.start()
        self._command("add", conn)

    def abort(self, conn: _Conn) -> None:
        with self._lock:
            self._conns.pop(conn.id, None)
        self.hub.close(conn.id)

    def find(self, cid: str, key: str) -> _Conn | None:
        with self._lock:
            conn = self._conns.get(cid)
        if conn is None or not hmac.compare_digest(str(key or ""), conn.key):
            return None
        return conn

    def edit(self, conn: _Conn, add=(), remove=(), resync=()) -> dict:
        removed = self.hub.unsubscribe(conn.id, remove) if remove else []
        added, refused = self.hub.subscribe(conn.id, add) if add else ([], [])
        again = self.hub.resync(conn.id, resync) if resync else []
        sub = self.hub.subs.get(conn.id)
        return {"ok": True, "added": added, "refused": refused, "removed": removed, "resynced": again,
                "topics": len(sub.follows) if sub else 0}

    # ---------------------------------------------------------------- thread

    def _command(self, op, obj) -> None:
        with self._lock:
            self._commands.append((op, obj))
        self.wake()

    def wake(self) -> None:
        w = self._wake_w
        if w is None or self._woken:
            return
        self._woken = True
        with contextlib.suppress(OSError):
            w.send(b"\0")

    def close(self, timeout: float = 5.0) -> None:
        """Server shutdown: every connection gets {"t": "bye"} (best effort) and is closed; the thread ends."""
        with self._lock:
            if self._closing:
                return
            self._closing = True
            t = self._thread
        if t is None:
            return
        self._woken = False
        self.wake()
        t.join(timeout)

    def _loop(self) -> None:
        sel = selectors.DefaultSelector()
        sel.register(self._wake_r, selectors.EVENT_READ, None)
        live: dict[str, _Conn] = {}
        try:
            while True:
                with self._lock:
                    cmds = list(self._commands)
                    self._commands.clear()
                    closing = self._closing
                for op, conn in cmds:
                    if op == "add":
                        try:
                            conn.sock.setblocking(False)
                            sel.register(conn.sock, selectors.EVENT_READ, conn)
                            conn.events = selectors.EVENT_READ
                            live[conn.id] = conn
                        except (OSError, ValueError):
                            self._drop(sel, live, conn, "error")
                if closing:
                    break
                self.turns += 1
                now = time.monotonic()
                for conn in list(live.values()):
                    self._service(sel, live, conn, now)
                timeout = self._timeout(live, time.monotonic())
                for key, mask in sel.select(timeout):
                    if key.data is None:
                        with contextlib.suppress(OSError):
                            while self._wake_r.recv(4096):
                                pass
                        # cleared after draining: a wake() in between finds the flag set and sends nothing, which
                        # is harmless because the loop now goes round once more and services every connection
                        self._woken = False
                        continue
                    conn = key.data
                    if conn.id not in live:
                        continue
                    if mask & selectors.EVENT_READ:
                        self._readable(sel, live, conn)
                    if conn.id in live and mask & selectors.EVENT_WRITE:
                        self._write(conn, time.monotonic())
        except Exception:  # noqa: BLE001 — never leave sockets behind
            import traceback
            traceback.print_exc()
        finally:
            for conn in list(live.values()):
                with contextlib.suppress(OSError):
                    conn.sock.send(_line({"t": "bye", "reason": "shutdown"}))
                self._drop(sel, live, conn, "shutdown")
            with self._lock:
                left = [c for c in self._conns.values() if c.id not in live]
                cmds = [c for op, c in self._commands]
                self._commands.clear()
            for conn in left + cmds:
                self._drop(sel, live, conn, "shutdown")
            sel.close()
            with contextlib.suppress(OSError):
                self._wake_r.close()
            with contextlib.suppress(OSError):
                self._wake_w.close()
            self._wake_w = None

    def _service(self, sel, live, conn: _Conn, now: float) -> None:
        if len(conn.out) < LOW_WATER:
            msgs = self.hub.collect(conn.id, limit=COLLECT_BATCH)
            for m in msgs:
                conn.out += _line(m)
            conn.lines += len(msgs)
            if msgs:
                conn.last_line = now
        if not conn.out and now - conn.last_line >= self.heartbeat:
            conn.out += _line({"t": "hb", "ts": round(time.time() * 1000)})
            conn.last_line = now
        if conn.out:
            self._write(conn, now)
        if conn.id not in live:
            return
        if len(conn.out) > self.max_queued:
            self.dropped_slow += 1
            return self._drop(sel, live, conn, "slow")
        if conn.out and now - conn.last_progress > self.stall:
            self.dropped_stalled += 1
            return self._drop(sel, live, conn, "stalled")
        want = selectors.EVENT_READ | (selectors.EVENT_WRITE if conn.out else 0)
        if want != conn.events:
            with contextlib.suppress(KeyError, ValueError, OSError):
                sel.modify(conn.sock, want, conn)
                conn.events = want

    def _timeout(self, live, now: float) -> float:
        t = 1.0
        for conn in live.values():
            due = self.hub.due(conn.id)
            if due is not None:
                t = min(t, due - now)
            if not conn.out:
                t = min(t, conn.last_line + self.heartbeat - now)
        return max(0.0, t)

    def _write(self, conn: _Conn, now: float) -> None:
        try:
            with memoryview(conn.out) as mv:
                n = conn.sock.send(mv[:CHUNK])
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            conn.dropped = "error"
            n = -1
        if n > 0:
            del conn.out[:n]
            conn.sent_bytes += n
            conn.last_progress = now
        elif n < 0:
            conn.out.clear()

    def _readable(self, sel, live, conn: _Conn) -> None:
        """A push client never sends after its request: readable means it closed (or sent junk, which is read and
        ignored, a bounded amount per turn)."""
        try:
            data = conn.sock.recv(4096)
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            data = b""
        if not data:
            self.closed_by_client += 1
            self._drop(sel, live, conn, "client closed")

    def _drop(self, sel, live, conn: _Conn, reason: str) -> None:
        live.pop(conn.id, None)
        conn.dropped = conn.dropped or reason
        with self._lock:
            self._conns.pop(conn.id, None)
        with contextlib.suppress(KeyError, ValueError, OSError):
            sel.unregister(conn.sock)
        self.hub.close(conn.id)
        with contextlib.suppress(OSError):
            conn.sock.shutdown(socket.SHUT_RDWR)
        with contextlib.suppress(OSError):
            conn.sock.close()

    # ---------------------------------------------------------------- status

    @property
    def thread_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def snapshot(self) -> dict:
        now = time.monotonic()
        with self._lock:
            conns = list(self._conns.values())
        subs = self.hub.subs
        return {"connections": len(conns), "max_connections": self.max_conns, "peak": self.peak,
                "accepted": self.accepted, "refused": self.refused, "closed_by_client": self.closed_by_client,
                "dropped_slow": self.dropped_slow, "dropped_stalled": self.dropped_stalled,
                "thread": self.thread_alive, "turns": self.turns,
                "limits": {"queued_bytes": self.max_queued, "low_water_bytes": LOW_WATER,
                           "heartbeat_s": self.heartbeat, "stall_s": self.stall,
                           "topics_per_connection": self.topics_per_conn, "default_flush_ms": FLUSH_MS},
                "list": [{"conn": c.id[:6], "age_s": round(now - c.opened, 1), "flush_ms": c.flush_ms,
                          "topics": len(subs[c.id].follows) if c.id in subs else 0, "queued_bytes": len(c.out),
                          "sent_bytes": c.sent_bytes, "lines": c.lines} for c in conns]}


def _notify_all() -> None:
    for b in list(_BROADCASTERS):
        b.wake()


pushproducers.install(HUB)


# ---------------------------------------------------------------- HTTP

class Attach:
    """What the stream route returns: app.Handler._run hands the request to take() instead of writing JSON."""

    def __init__(self, topics: list[str], flush_ms: int | None):
        self.topics, self.flush_ms = topics, flush_ms

    def take(self, handler) -> None:
        b = getattr(handler.server, "push", None)
        if b is None:
            return handler._send(503, {"error": "push indisponível / push unavailable", "busy": True, "retry_after": 10})
        try:
            conn = b.open(handler.connection, handler.client_address, self.flush_ms)
        except admission.Busy as e:
            return handler._send(e.status, e.payload)
        try:
            handler.send_response(200)
            handler.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            handler.send_header("Cache-Control", "no-cache, no-store")
            handler.send_header("X-Accel-Buffering", "no")
            handler._cors()
            handler.end_headers()
            handler.wfile.flush()
        except OSError:
            b.abort(conn)
            raise
        admission.answered()   # the client hanging up from now on is the stream's normal end, not a cancellation
        admission.detach()     # the lane thread returns without closing the socket: the broadcaster owns it
        handler.close_connection = True
        b.start(conn, self.topics)


def _split(raw) -> list[str]:
    if isinstance(raw, str):
        raw = raw.replace(",", " ").split()
    if not isinstance(raw, (list, tuple)):
        return []
    out = []
    for x in raw[:MAX_SUBS_EDIT]:
        x = str(x).strip()
        if x and x not in out:
            out.append(x)
    return out


def h_stream(q):
    """Push stream (PL-3, docs/push.md): one long-lived NDJSON response — hello, then snapshots, deltas, heartbeats.

    q: topics= comma-separated topics to follow at once (quote:PETR4,sys:clock); flush= ms between flushes, 50–5000
    (default 250)"""
    try:
        flush = int(q["flush"]) if q.get("flush") else None
    except ValueError:
        raise ValueError("flush must be an integer (ms)") from None
    return Attach(_split(q.get("topics") or ""), flush)


def h_status(q):
    """Push channel state (PL-3): connections and their queues, hub topics per family, producers. Diagnostics only."""
    live = [b for b in list(_BROADCASTERS) if not b._closing]
    return {"protocol": PROTOCOL, "hub": HUB.snapshot(),
            "broadcaster": live[-1].snapshot() if live else None,
            "producers": {k: p.snapshot() for k, p in pushproducers.PRODUCERS.items()}}


def h_subs(body):
    """Edit the topics of one push connection: {conn, key, add?: [...], remove?: [...], resync?: [...]}."""
    cid, key = str(body.get("conn") or ""), str(body.get("key") or "")
    for b in list(_BROADCASTERS):
        conn = b.find(cid, key)
        if conn is not None:
            return b.edit(conn, _split(body.get("add")), _split(body.get("remove")), _split(body.get("resync")))
    e = LookupError("conexão push desconhecida / unknown push connection")
    e.status, e.payload = 404, {"error": str(e), "gone": True}
    raise e


ROUTES_GET = [(r"^/api/push/stream$", h_stream), (r"^/api/push/status$", h_status)]
ROUTES_POST = [(r"^/api/push/subs$", h_subs)]
