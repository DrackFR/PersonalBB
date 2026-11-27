"""PL-3 push channel over HTTP (app.Server + pushserver.Broadcaster): the stream is handed from its fast-lane thread
to the broadcaster, snapshot then delta end to end, subscription edits without reconnecting, resync, caps, idle
connections that hold no lane thread, heartbeats, slow clients dropped, disconnect releases everything, shutdown."""

from _isolation import TMP as _TMP  # noqa: F401  (must stay the first import: pins state/data dirs and PROFILE=test)

import http.client
import itertools
import json
import os
import socket
import threading
import time
import unittest
from unittest import mock

from personalbb_worker import app, pushserver
from personalbb_worker.pushhub import HUB

_n = itertools.count()
if "ptest" not in HUB.families:
    HUB.register("ptest")


def wait_for(cond, timeout=5.0, step=0.01):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(step)
    return bool(cond())


class PushClient:
    """A raw HTTP/1.1 client of GET /api/push/stream that reads NDJSON lines."""

    def __init__(self, port, topics=(), flush=50, read=True, rcvbuf=None):
        self.sock = socket.socket()
        if rcvbuf:
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, rcvbuf)
        self.sock.connect(("127.0.0.1", port))
        q = f"?topics={','.join(topics)}&flush={flush}" if topics else f"?flush={flush}"
        self.sock.sendall(f"GET /api/push/stream{q} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                          f"Origin: http://127.0.0.1:1447\r\n\r\n".encode())
        self.buf = b""
        self.status = self.headers = None
        self.hello = None
        if read:
            self._head()
            if self.status == 200:
                self.hello = self.next()

    def _recv(self, timeout):
        self.sock.settimeout(timeout)
        data = self.sock.recv(65536)
        if not data:
            raise EOFError
        self.buf += data

    def _head(self, timeout=5):
        while b"\r\n\r\n" not in self.buf:
            self._recv(timeout)
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        lines = head.decode("latin-1").split("\r\n")
        self.status = int(lines[0].split()[1])
        self.headers = {k.lower(): v.strip() for k, v in (h.split(":", 1) for h in lines[1:])}

    def body(self):
        while len(self.buf) < int(self.headers.get("content-length", 0)):
            self._recv(5)
        return json.loads(self.buf)

    def next(self, timeout=5, skip_hb=True):
        end = time.monotonic() + timeout
        while True:
            while b"\n" not in self.buf:
                self._recv(max(0.01, end - time.monotonic()))
            line, self.buf = self.buf.split(b"\n", 1)
            m = json.loads(line)
            if skip_hb and m["t"] == "hb":
                continue
            return m

    def close(self):
        self.sock.close()


class PushCase(unittest.TestCase):
    env: dict = {}

    def setUp(self):
        with mock.patch.dict(os.environ, {"PERSONALBB_HTTP_QUEUE": "4", "PERSONALBB_FAST_THREADS": "2", **self.env}):
            self.srv = app.Server(("127.0.0.1", 0), app.Handler, threads=2)
        self.port = self.srv.server_address[1]
        self.adm = self.srv._admission
        self.push = self.srv.push
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        patch = mock.patch.object(app.license, "allowed", lambda p: True)
        patch.start()
        self.addCleanup(patch.stop)
        self.clients = []

    def tearDown(self):
        for c in self.clients:
            c.close()
        self.srv.shutdown()
        self.srv.server_close()
        for t in self.srv._threads:
            t.join(5)

    def client(self, *a, **kw):
        c = PushClient(self.port, *a, **kw)
        self.clients.append(c)
        return c

    def topic(self):
        return f"ptest:t{next(_n)}"

    def request(self, method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            c.request(method, path, body=json.dumps(body) if body is not None else None,
                      headers={"Host": f"127.0.0.1:{self.port}", "Content-Type": "application/json"})
            r = c.getresponse()
            return r.status, json.loads(r.read() or b"null")
        finally:
            c.close()

    def subs(self, c, **kw):
        return self.request("POST", "/api/push/subs", {"conn": c.hello["conn"], "key": c.hello["key"], **kw})


class StreamTest(PushCase):
    def test_snapshot_then_deltas_end_to_end(self):
        a = self.topic()
        HUB.publish(a, {"last": 10.0, "chg": 0.1})
        c = self.client([a, "Bad!topic"], flush=50)
        self.assertEqual(c.status, 200)
        self.assertEqual(c.headers["content-type"], "application/x-ndjson; charset=utf-8")
        self.assertEqual(c.headers["access-control-allow-origin"], "http://127.0.0.1:1447")
        h = c.hello
        self.assertEqual((h["t"], h["v"], h["flush_ms"], h["topics"]), ("hello", 1, 50, [a]))
        self.assertEqual(h["refused"], [{"topic": "Bad!topic", "reason": "invalid"}])
        self.assertEqual(c.next(), {"t": "snap", "topic": a, "seq": 1, "data": {"last": 10.0, "chg": 0.1}})
        t0 = time.perf_counter()
        HUB.publish(a, {"last": 10.5, "chg": 0.1})
        m = c.next()
        latency = time.perf_counter() - t0
        self.assertEqual(m, {"t": "delta", "topic": a, "seq": 2, "prev": 1, "data": {"last": 10.5}})
        self.assertLess(latency, 0.5)                                # an idle connection flushes at once
        for i in range(20):                                          # a burst inside one flush interval
            HUB.publish(a, {"last": 11.0 + i})
        got = []
        while not got or got[-1]["data"].get("last") != 30.0:
            got.append(c.next())
        self.assertLess(len(got), 20)                                # conflated
        self.assertEqual([g["prev"] for g in got], [2] + [g["seq"] for g in got[:-1]])  # no gap
        # the lane thread was given back: the fast lane is idle while the stream stays open
        self.assertEqual(self.adm.lanes["fast"].snapshot()["busy"], 0)
        self.assertEqual(self.push.snapshot()["connections"], 1)

    def test_edit_subscriptions_without_reconnecting_and_resync(self):
        a, b = self.topic(), self.topic()
        HUB.publish(a, {"v": 1})
        HUB.publish(b, {"v": 2})
        c = self.client([a])
        self.assertEqual(c.next()["topic"], a)
        status, out = self.subs(c, add=[b], remove=[a])
        self.assertEqual(status, 200)
        self.assertEqual((out["added"], out["removed"], out["topics"]), ([b], [a], 1))
        self.assertEqual(c.next(), {"t": "snap", "topic": b, "seq": 1, "data": {"v": 2}})
        HUB.publish(a, {"v": 3})                                     # unsubscribed: nothing comes
        HUB.publish(b, {"v": 4})
        self.assertEqual(c.next()["topic"], b)
        status, out = self.subs(c, resync=[b])
        self.assertEqual(out["resynced"], [b])
        self.assertEqual(c.next(), {"t": "snap", "topic": b, "seq": 2, "data": {"v": 4}})
        status, out = self.request("POST", "/api/push/subs", {"conn": c.hello["conn"], "key": "wrong", "add": [a]})
        self.assertEqual((status, out.get("gone")), (404, True))

    def test_status_route_and_lanes(self):
        c = self.client(["sys:clock"])
        self.assertEqual(c.next()["topic"], "sys:clock")             # the clock producer starts on demand
        status, out = self.request("GET", "/api/push/status")
        self.assertEqual(status, 200)
        self.assertEqual(out["broadcaster"]["connections"], 1)
        self.assertTrue(out["producers"]["sys"]["running"])
        from personalbb_worker import admission
        for m, p in (("GET", "/api/push/stream"), ("GET", "/api/push/status"), ("POST", "/api/push/subs")):
            self.assertEqual(admission.classify(m, p), "fast")
        c.close()
        self.assertTrue(wait_for(lambda: not pushserver.pushproducers.PRODUCERS["sys"].running))


class BoundsTest(PushCase):
    env = {"PERSONALBB_PUSH_CONNS": "60"}

    def test_fifty_idle_connections_hold_no_lane_thread(self):
        before = set(threading.enumerate())
        topic = self.topic()
        clients = [self.client([topic]) for _ in range(50)]
        self.assertTrue(all(c.status == 200 for c in clients))
        new = [t for t in threading.enumerate() if t not in before]
        self.assertEqual([t.name for t in new], ["push-broadcast"])   # one thread for all of them
        self.assertTrue(all(t.is_alive() for t in self.srv._threads))
        self.assertEqual(len(self.srv._threads), 1 + 2 + 2 + 6 + 1)  # unchanged: intake + general + fast + stream + cpu
        lanes = self.adm.snapshot()["lanes"]
        self.assertEqual(sum(v["busy"] for v in lanes.values()), 0)
        self.assertEqual(lanes["fast"]["served"], 50)
        t0 = time.monotonic()
        self.assertEqual(self.request("GET", "/api/health")[0], 200)
        self.assertLess(time.monotonic() - t0, 1.0)
        self.assertEqual(self.push.snapshot()["connections"], 50)
        HUB.publish(topic, {"v": 1})
        self.assertTrue(all(c.next()["data"] == {"v": 1} for c in clients))
        for c in clients:
            c.close()
        self.assertTrue(wait_for(lambda: self.push.snapshot()["connections"] == 0))
        self.assertEqual(HUB.wanted("ptest"), [])

    def test_disconnect_releases_everything(self):
        a = self.topic()
        c = self.client([a])
        cid = c.hello["conn"]
        self.assertIn(cid, HUB.subs)
        self.assertEqual(HUB.wanted("ptest"), [a])
        c.close()
        self.assertTrue(wait_for(lambda: cid not in HUB.subs))
        self.assertEqual(HUB.wanted("ptest"), [])
        self.assertEqual(self.push.snapshot()["connections"], 0)
        self.assertGreaterEqual(self.push.closed_by_client, 1)


class CapTest(PushCase):
    env = {"PERSONALBB_PUSH_CONNS": "2"}

    def test_connection_cap_is_503_with_retry_after(self):
        self.client()
        self.client()
        third = self.client(read=False)
        third._head()
        self.assertEqual(third.status, 503)
        self.assertEqual(third.headers["retry-after"], "10")
        body = third.body()
        self.assertEqual((body["busy"], body["lane"], body["limit"]), (True, "push", 2))
        self.assertEqual(self.push.snapshot()["refused"], 1)


class HeartbeatTest(PushCase):
    env = {"PERSONALBB_PUSH_HEARTBEAT_S": "0.2"}

    def test_heartbeat_when_idle(self):
        c = self.client()
        self.assertEqual(c.hello["hb_ms"], 200)
        t0 = time.monotonic()
        m = c.next(timeout=2, skip_hb=False)
        self.assertEqual(m["t"], "hb")
        self.assertLess(time.monotonic() - t0, 1.0)


class SlowClientTest(PushCase):
    env = {"PERSONALBB_PUSH_QUEUE_KB": "64", "PERSONALBB_PUSH_STALL_S": "0.5"}

    def test_a_client_that_stops_reading_is_dropped_and_memory_stays_bounded(self):
        topics = [self.topic() for _ in range(64)]
        c = self.client(topics, flush=50, rcvbuf=4096)
        cid = c.hello["conn"]
        peak, stop = [0], threading.Event()

        def flood():
            n = 0
            while not stop.is_set():
                n += 1
                for t in topics:
                    HUB.publish(t, {"n": n, "pad": "x" * 8000})
                time.sleep(0.01)

        def watch():
            while not stop.is_set():
                for row in self.push.snapshot()["list"]:
                    peak[0] = max(peak[0], row["queued_bytes"])
                time.sleep(0.005)
        threads = [threading.Thread(target=flood), threading.Thread(target=watch)]
        for t in threads:
            t.start()
        try:
            self.assertTrue(wait_for(lambda: cid not in HUB.subs, 20))
        finally:
            stop.set()
            for t in threads:
                t.join(5)
        snap = self.push.snapshot()
        self.assertEqual(snap["connections"], 0)
        self.assertGreaterEqual(snap["dropped_slow"] + snap["dropped_stalled"], 1)
        # bounded: the low-water mark plus one batch of serialised topics, never the whole flood
        self.assertLess(peak[0], pushserver.LOW_WATER + pushserver.COLLECT_BATCH * 9000 + 65536)
        HUB.publish(topics[0], {"n": -1})                            # nothing left to deliver to
        self.assertEqual(HUB.wanted("ptest"), [])


class BigSnapshotTest(PushCase):
    env = {"PERSONALBB_PUSH_QUEUE_KB": "1024"}

    def test_a_snapshot_larger_than_the_queue_cap_is_sent_in_pieces(self):
        topics = [self.topic() for _ in range(300)]
        for t in topics:
            HUB.publish(t, {"pad": "x" * 8000})                       # 300 x 8 KB = 2.4 MB > the 1 MB cap
        c = self.client(topics)
        got = set()
        while len(got) < len(topics):
            m = c.next(10)
            self.assertEqual(m["t"], "snap")
            got.add(m["topic"])
        self.assertEqual(self.push.snapshot()["dropped_slow"], 0)
        self.assertEqual(self.push.snapshot()["connections"], 1)


class ShutdownTest(PushCase):
    def test_server_close_says_bye_closes_sockets_and_ends_the_thread(self):
        c = self.client([self.topic()])
        self.assertTrue(self.push.thread_alive)
        thread = self.push._thread
        self.srv.shutdown()
        self.srv.server_close()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(c.next(), {"t": "bye", "reason": "shutdown"})
        with self.assertRaises((EOFError, ConnectionError)):
            c.next(timeout=2)
        self.assertEqual(self.push.snapshot()["connections"], 0)
        self.srv = app.Server(("127.0.0.1", 0), app.Handler, threads=1)   # for tearDown
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()


if __name__ == "__main__":
    unittest.main()
