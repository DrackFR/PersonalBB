"""C13 admission over HTTP (app.Server + admission.Intake): lanes, bounded queues, 503/429 + Retry-After, requests
that waited too long, idle connections, client disconnects, and a bounded thread count under a burst."""

from _isolation import TMP as _TMP  # noqa: F401  (must stay the first import: pins state/data dirs and PROFILE=test)

import http.client
import json
import os
import socket
import threading
import time
import unittest
from unittest import mock

from personalbb_worker import admission, ai, app
from personalbb_worker.net import SourceError


def wait_for(cond, timeout=5.0, step=0.01):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(step)
    return bool(cond())


class ClassifyTest(unittest.TestCase):
    def test_lanes_by_method_and_path(self):
        c = admission.classify
        for method, path, lane in (
                ("GET", "/api/health", "fast"), ("GET", "/api/admission", "fast"), ("GET", "/api/algo/jobs", "fast"),
                ("GET", "/api/algo/job/0123456789abcdef", "fast"), ("POST", "/api/algo/cancel", "fast"),
                ("OPTIONS", "/api/ai/ask", "fast"), ("OPTIONS", "/api/anything", "fast"),
                ("POST", "/api/ai/ask", "stream"), ("POST", "/api/ai/sear", "stream"), ("POST", "/api/ai/doc/summary", "stream"),
                ("POST", "/api/ai/workflows/render", "stream"), ("POST", "/api/ai/sql", "stream"),
                ("POST", "/api/ai/settings", "general"), ("POST", "/api/ai/workflows", "general"),
                ("POST", "/api/ai/conv/0123456789abcdef/delete", "general"), ("GET", "/api/ai/conv", "general"),
                ("GET", "/api/ai/status", "general"),
                ("GET", "/api/dcfmc/PETR4", "cpu"), ("GET", "/api/portopt", "cpu"), ("POST", "/api/plan/run", "cpu"),
                ("GET", "/api/garch/PETR4", "cpu"), ("GET", "/api/tscr", "cpu"), ("GET", "/api/tscr/conditions", "general"),
                ("GET", "/api/reg", "cpu"), ("GET", "/api/regimes", "general"),
                ("GET", "/api/prices/PETR4", "general"), ("POST", "/api/algo/run", "general"), ("POST", "/api/ledger", "general"),
                ("GET", "/api/healthz", "general"), ("", "", "general")):
            self.assertEqual(c(method, path), lane, (method, path))

    def test_request_head_parsing(self):
        head = b"GET /api/health?x=1 HTTP/1.1\r\nHost: 127.0.0.1:18100\r\nOrigin: http://tauri.localhost\r\n\r\n"
        self.assertEqual(admission.parse_head(head), ("GET", "/api/health", "http://tauri.localhost"))
        self.assertEqual(admission.parse_head(b"post /api/ai/ask HTTP/1.0\r\n"), ("POST", "/api/ai/ask", None))
        self.assertEqual(admission.parse_head(b"GET /api/he"), ("GET", "/api/he", None))  # cut short: general lane
        self.assertEqual(admission.parse_head(b"\x16\x03\x01"), ("", "", None))             # not HTTP (a TLS hello)
        self.assertEqual(admission.parse_head(b"\xff\xfe /x HTTP/1.1\r\n"), ("", "", None))

    def test_lane_numbers_come_from_the_environment(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("PERSONALBB_")}
        with mock.patch.dict(os.environ, env, clear=True):
            spec = admission.lane_specs()
            self.assertEqual({k: v["threads"] for k, v in spec.items()}, {"fast": 2, "general": 16, "stream": 6, "cpu": 1})
            self.assertEqual({k: v["queue"] for k, v in spec.items()}, {"fast": 32, "general": 64, "stream": 6, "cpu": 12})
        with mock.patch.dict(os.environ, {"PERSONALBB_HTTP_QUEUE": "3", "PERSONALBB_CPU_THREADS": "2"}):
            spec = admission.lane_specs(4)
            self.assertEqual((spec["general"]["threads"], spec["general"]["queue"], spec["cpu"]["threads"]), (4, 3, 2))

    def test_switch_interval_is_set_for_the_worker_process_only_when_asked(self):
        import sys
        before = sys.getswitchinterval()
        try:
            with mock.patch.dict(os.environ, {k: v for k, v in os.environ.items() if k != "PERSONALBB_SWITCH_INTERVAL_MS"}, clear=True):
                self.assertAlmostEqual(admission.tune_interpreter(), 0.0005)
                self.assertAlmostEqual(sys.getswitchinterval(), 0.0005)
            with mock.patch.dict(os.environ, {"PERSONALBB_SWITCH_INTERVAL_MS": "5"}):
                self.assertAlmostEqual(admission.tune_interpreter(), 0.005)
        finally:
            sys.setswitchinterval(before)


class LaneCase(unittest.TestCase):
    threads = 2
    env = {"PERSONALBB_HTTP_QUEUE": "2", "PERSONALBB_FAST_THREADS": "1", "PERSONALBB_STREAM_THREADS": "1",
           "PERSONALBB_STREAM_QUEUE": "1", "PERSONALBB_CPU_THREADS": "1", "PERSONALBB_CPU_QUEUE": "1"}

    def setUp(self):
        with mock.patch.dict(os.environ, self.env):
            self.srv = app.Server(("127.0.0.1", 0), app.Handler, threads=self.threads)
        self.port = self.srv.server_address[1]
        self.adm = self.srv._admission
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        patch = mock.patch.object(app.license, "allowed", lambda p: True)
        patch.start()
        self.addCleanup(patch.stop)
        self.release = threading.Event()
        self.addCleanup(self.release.set)
        self.entered = []

    def tearDown(self):
        self.release.set()
        self.srv.shutdown()
        self.srv.server_close()
        for t in self.srv._threads:
            t.join(5)

    def routes(self, get=(), post=()):
        for name, extra in (("ROUTES_GET", get), ("ROUTES_POST", post)):
            p = mock.patch.object(app, name, list(extra) + getattr(app, name))
            p.start()
            self.addCleanup(p.stop)

    def slow(self, q):
        self.entered.append(threading.current_thread().name)
        self.release.wait(10)
        return {"ok": True}

    def request(self, method, path, headers=None, body=None, timeout=10):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            c.request(method, path, body=body, headers={"Host": f"127.0.0.1:{self.port}", **(headers or {})})
            r = c.getresponse()
            return r, r.read()
        finally:
            c.close()

    def background(self, method, path, n, body=None):
        out = []

        def one():
            try:
                out.append(self.request(method, path, body=body)[0].status)
            except Exception as e:  # noqa: BLE001
                out.append(type(e).__name__)
        ts = [threading.Thread(target=one, name=f"client-{i}") for i in range(n)]
        for t in ts:
            t.start()
        self.addCleanup(lambda: [t.join(10) for t in ts])
        return out, ts

    def lane(self, name):
        return self.adm.lanes[name].snapshot()


class SaturationTest(LaneCase):
    def test_full_queue_is_503_with_retry_after_while_health_still_answers(self):
        self.routes(get=[(r"^/api/slow$", self.slow)])
        out, ts = self.background("GET", "/api/slow", 4)            # 2 being served, 2 waiting: the lane is full
        self.assertTrue(wait_for(lambda: (self.lane("general")["busy"], self.lane("general")["queued"]) == (2, 2)))

        r, body = self.request("GET", "/api/slow", {"Origin": "http://tauri.localhost"})
        self.assertEqual(r.status, 503)
        self.assertEqual(r.getheader("Retry-After"), "2")
        self.assertEqual(r.getheader("Access-Control-Allow-Origin"), "http://tauri.localhost")  # the UI can read it
        j = json.loads(body)
        self.assertEqual((j["busy"], j["lane"], j["retry_after"]), (True, "general", 2))
        self.assertIn("server busy", j["error"])
        r, _ = self.request("GET", "/api/slow", {"Origin": "https://evil.example"})
        self.assertEqual((r.status, r.getheader("Access-Control-Allow-Origin")), (503, None))

        t0 = time.monotonic()                                       # the fast lane has its own thread
        for _ in range(5):
            self.assertEqual(self.request("GET", "/api/health")[0].status, 200)
        self.assertLess(time.monotonic() - t0, 2.0)
        r, body = self.request("GET", "/api/admission")
        snap = json.loads(body)
        self.assertEqual(r.status, 200)
        g = snap["http"]["lanes"]["general"]
        self.assertEqual((g["threads"], g["busy"], g["queued"], g["queue_limit"], g["rejected_full"]), (2, 2, 2, 2, 2))
        self.assertEqual(self.request("OPTIONS", "/api/slow", {"Origin": "http://tauri.localhost"})[0].status, 204)

        self.release.set()
        for t in ts:
            t.join(10)
        self.assertEqual(out, [200] * 4)                            # what was admitted is served
        self.assertEqual(len(self.entered), 4)
        self.assertEqual(self.request("GET", "/api/slow")[0].status, 200)

    def test_a_request_that_waited_too_long_is_refused_instead_of_run(self):
        self.routes(get=[(r"^/api/slow$", self.slow)])
        general = self.adm.lanes["general"]
        general.max_wait = 0.2
        out, ts = self.background("GET", "/api/slow", 3)            # 2 served; the third waits
        self.assertTrue(wait_for(lambda: (self.lane("general")["busy"], self.lane("general")["queued"]) == (2, 1)))
        time.sleep(0.4)
        self.release.set()
        for t in ts:
            t.join(10)
        self.assertEqual(sorted(out), [200, 200, 503])
        self.assertEqual(len(self.entered), 2)                      # the late one never reached its handler
        self.assertEqual(self.lane("general")["rejected_waited"], 1)

    def test_stream_and_cpu_lanes_fill_up_without_touching_the_others(self):
        def streaming(body):
            def events():
                yield {"type": "start"}
                self.release.wait(10)
                yield {"type": "done"}
            return ai.Stream(events())
        self.routes(get=[(r"^/api/dcfmc/X$", self.slow), (r"^/api/cached$", lambda q: {"cached": True})],
                    post=[(r"^/api/ai/ask$", streaming)])
        s_out, s_ts = self.background("POST", "/api/ai/ask", 2, body=b"{}")   # 1 streaming + 1 waiting
        c_out, c_ts = self.background("GET", "/api/dcfmc/X", 2)               # 1 computing + 1 waiting
        self.assertTrue(wait_for(lambda: (self.lane("stream")["busy"], self.lane("stream")["queued"],
                                          self.lane("cpu")["busy"], self.lane("cpu")["queued"]) == (1, 1, 1, 1)))
        r, body = self.request("POST", "/api/ai/ask", body=b"{}")
        self.assertEqual((r.status, r.getheader("Retry-After"), json.loads(body)["lane"]), (503, "5", "stream"))
        r, body = self.request("GET", "/api/dcfmc/X")
        self.assertEqual((r.status, r.getheader("Retry-After"), json.loads(body)["lane"]), (503, "5", "cpu"))
        t0 = time.monotonic()
        for _ in range(5):                                          # navigation is untouched: general and fast lanes
            self.assertEqual(self.request("GET", "/api/cached")[0].status, 200)
            self.assertEqual(self.request("GET", "/api/health")[0].status, 200)
        self.assertLess(time.monotonic() - t0, 2.0)
        self.assertEqual(self.lane("general")["busy"], 0)
        self.release.set()
        for t in s_ts + c_ts:
            t.join(10)
        self.assertEqual((s_out, c_out), ([200, 200], [200, 200]))

    def test_handler_quota_is_429_and_download_cap_is_503_both_with_retry_after(self):
        def quota(q):
            raise admission.Busy("fila cheia / queue full", 429, retry_after=15, kind="algo", queued=8, limit=8)

        def saturated(q):
            e = SourceError("brapi", "too many downloads in progress")
            e.saturated, e.retry_after = True, 5.0
            raise e

        def provider_down(q):
            raise SourceError("brapi", "HTTP 500", 500)

        def abandoned(q):
            raise admission.Cancelled("client disconnected")
        self.routes(get=[(r"^/api/quota$", quota), (r"^/api/saturated$", saturated), (r"^/api/down$", provider_down),
                         (r"^/api/abandoned$", abandoned)])
        r, body = self.request("GET", "/api/quota")
        j = json.loads(body)
        self.assertEqual((r.status, r.getheader("Retry-After")), (429, "15"))
        self.assertEqual((j["busy"], j["kind"], j["queued"], j["limit"], j["retry_after"]), (True, "algo", 8, 8, 15))
        r, body = self.request("GET", "/api/saturated")
        j = json.loads(body)
        self.assertEqual((r.status, r.getheader("Retry-After"), j["busy"], j["source"]), (503, "5", True, "brapi"))
        r, body = self.request("GET", "/api/down")                  # a provider failure stays a 502 without the header
        self.assertEqual((r.status, r.getheader("Retry-After")), (502, None))
        with self.assertRaises((http.client.HTTPException, OSError)):
            self.request("GET", "/api/abandoned")                   # nobody to answer: the connection just closes
        self.assertEqual(self.request("GET", "/api/health")[0].status, 200)


class ThreadBoundTest(LaneCase):
    threads = 3
    env = {**LaneCase.env, "PERSONALBB_HTTP_QUEUE": "8"}

    def test_a_burst_never_grows_the_thread_count(self):
        def brief(q):
            time.sleep(0.03)
            return {"ok": True}
        self.routes(get=[(r"^/api/brief$", brief)])
        expected = 1 + 3 + 1 + 1 + 1                                # intake + general + fast + stream + cpu
        self.assertEqual(len(self.srv._threads), expected)
        mine = set(self.srv._threads)
        before = {t for t in threading.enumerate()}
        peak, stop = [0], threading.Event()

        def sample():
            while not stop.is_set():
                extra = [t for t in threading.enumerate() if t not in before and not t.name.startswith("client-")]
                peak[0] = max(peak[0], len(extra))
                time.sleep(0.002)
        sampler = threading.Thread(target=sample, name="client-sampler")
        before.add(sampler)
        sampler.start()
        out, ts = self.background("GET", "/api/brief", 80)
        for t in ts:
            t.join(20)
        stop.set()
        sampler.join(5)
        self.assertEqual(peak[0], 0)                                # not one thread was created for the 80 requests
        self.assertTrue(all(t.is_alive() for t in mine))
        self.assertEqual(len(out), 80)
        self.assertTrue(set(out) <= {200, 503}, set(out))
        self.assertGreaterEqual(out.count(200), 3 + 8)              # at least the threads + the queue got through
        g = self.lane("general")
        self.assertEqual(g["served"] + g["rejected_full"] + g["rejected_waited"], 80)
        self.assertEqual(g["served"], out.count(200))

    def test_idle_connections_hold_no_thread_and_are_closed(self):
        with mock.patch.object(app.Handler, "timeout", 0.3):
            idle = [socket.create_connection(("127.0.0.1", self.port)) for _ in range(12)]
            try:
                self.assertTrue(wait_for(lambda: self.adm.snapshot()["pending"] == 12))
                self.assertEqual(sum(self.lane(n)["busy"] for n in self.adm.lanes), 0)
                t0 = time.monotonic()
                self.assertEqual(self.request("GET", "/api/health")[0].status, 200)
                self.assertLess(time.monotonic() - t0, 1.0)
                self.assertTrue(wait_for(lambda: self.adm.snapshot()["idle_closed"] == 12, 5))
                self.assertTrue(wait_for(lambda: self.adm.snapshot()["pending"] == 0, 2))
            finally:
                for s in idle:
                    s.close()

    def test_too_many_silent_connections_are_refused(self):
        self.adm.pending_limit = 3
        idle = [socket.create_connection(("127.0.0.1", self.port)) for _ in range(3)]
        try:
            self.assertTrue(wait_for(lambda: self.adm.snapshot()["pending"] == 3))
            extra = socket.create_connection(("127.0.0.1", self.port))
            extra.settimeout(5)
            data = extra.recv(4096)
            extra.close()
            self.assertTrue(data.startswith(b"HTTP/1.0 503"), data[:40])
            self.assertIn(b"Retry-After: 2", data)
            self.assertEqual(self.adm.snapshot()["rejected_pending"], 1)
        finally:
            for s in idle:
                s.close()


class DisconnectTest(LaneCase):
    def raw(self, request: bytes) -> socket.socket:
        s = socket.create_connection(("127.0.0.1", self.port))
        s.sendall(request)
        return s

    def test_get_token_is_cancelled_when_the_client_goes_away(self):
        seen, result = threading.Event(), []

        def handler(q):
            token = admission.current_token()
            seen.set()
            result.append((token.wait(5), token.reason, time.monotonic()))
            token.check()
        self.routes(get=[(r"^/api/work$", handler)])
        s = self.raw(f"GET /api/work HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode())
        self.assertTrue(seen.wait(5))
        time.sleep(0.1)
        t0 = time.monotonic()
        s.close()
        self.assertTrue(wait_for(lambda: result, 3))
        cancelled, reason, at = result[0]
        self.assertEqual((cancelled, reason), (True, "client disconnected"))
        self.assertLess(at - t0, 2.0)
        self.assertTrue(wait_for(lambda: self.adm.snapshot()["client_disconnects"] == 1))
        self.assertEqual(self.request("GET", "/api/health")[0].status, 200)

    def test_a_request_that_ends_normally_is_not_counted_as_a_disconnect(self):
        tokens = []

        def handler(q):
            tokens.append(admission.current_token())
            return {"ok": True}
        self.routes(get=[(r"^/api/work$", handler)])
        for _ in range(5):
            self.assertEqual(self.request("GET", "/api/work")[0].status, 200)
        time.sleep(0.2)
        self.assertEqual(self.adm.snapshot()["client_disconnects"], 0)
        self.assertEqual([t.cancelled for t in tokens], [False] * 5)
        self.assertEqual(len(set(map(id, tokens))), 5)              # one token per request

    def test_a_silent_stream_is_cancelled_when_its_client_leaves(self):
        streams, state = [], {}

        def streaming(body):
            st = ai.Stream(None)

            def events():
                yield {"type": "start"}
                t0 = time.monotonic()
                while not st.cancelled and time.monotonic() - t0 < 8:   # the model is thinking: nothing is written
                    time.sleep(0.01)
                state["cancelled_after"] = time.monotonic()
            st.events = events()
            streams.append(st)
            return st
        self.routes(post=[(r"^/api/ai/ask$", streaming)])
        body = b'{"text": "x"}'
        s = self.raw(f"POST /api/ai/ask HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nContent-Type: application/json\r\n"
                     f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
        s.settimeout(5)
        buf = b""
        while b'"start"' not in buf:
            buf += s.recv(4096)
        self.assertIn(b"200", buf.split(b"\r\n", 1)[0])
        t0 = time.monotonic()
        s.close()
        self.assertTrue(wait_for(lambda: streams and streams[0].cancelled, 3))
        self.assertTrue(wait_for(lambda: "cancelled_after" in state, 3))
        self.assertLess(state["cancelled_after"] - t0, 2.0)
        self.assertTrue(wait_for(lambda: self.lane("stream")["busy"] == 0, 3))   # its thread is free again

    def test_post_body_is_not_mistaken_for_a_disconnect(self):
        got = []

        def handler(body):
            token = admission.current_token()   # asked after the body was read: the watch starts now
            time.sleep(0.2)
            got.append((body, token.cancelled))
            return {"ok": True}
        self.routes(post=[(r"^/api/echo$", handler)])
        r, _ = self.request("POST", "/api/echo", {"Content-Type": "application/json"}, body=json.dumps({"n": 1}))
        self.assertEqual(r.status, 200)
        self.assertEqual(got, [({"n": 1}, False)])


class ShutdownTest(LaneCase):
    def test_close_ends_every_thread_and_queued_connections_are_served(self):
        self.routes(get=[(r"^/api/slow$", self.slow)])
        out, ts = self.background("GET", "/api/slow", 3)
        self.assertTrue(wait_for(lambda: (self.lane("general")["busy"], self.lane("general")["queued"]) == (2, 1)))
        threads = list(self.srv._threads)
        self.srv.shutdown()
        self.srv.server_close()
        self.release.set()
        for t in threads:
            t.join(5)
            self.assertFalse(t.is_alive(), t.name)
        for t in ts:
            t.join(5)
        self.assertEqual(out, [200] * 3)
        self.srv = app.Server(("127.0.0.1", 0), app.Handler, threads=1)   # for tearDown
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()


if __name__ == "__main__":
    unittest.main()
