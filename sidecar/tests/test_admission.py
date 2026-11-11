"""C13 admission (admission.py): cancellation tokens, the download cap (also through net._send), job queues and
child-process supervision. The HTTP lanes are in test_admission_http.py, the ALGO queue in test_admission_algo.py."""

from _isolation import TMP as _TMP  # noqa: F401  (must stay the first import: pins state/data dirs and PROFILE=test)

import os
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

from personalbb_worker import admission, net


def wait_for(cond, timeout=5.0, step=0.01):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(step)
    return bool(cond())


def threads_named(prefix: str) -> list[str]:
    return sorted(t.name for t in threading.enumerate() if t.name.startswith(prefix))


def pid_alive(pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        code = wintypes.DWORD()
        return bool(k32.GetExitCodeProcess(wintypes.HANDLE(h), ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
    finally:
        k32.CloseHandle(wintypes.HANDLE(h))


class TokenTest(unittest.TestCase):
    def test_cancel_once_runs_callbacks_and_check_raises(self):
        t, seen = admission.CancelToken(), []
        t.on_cancel(lambda: seen.append("a"))
        t.on_cancel(lambda: 1 / 0)             # a failing callback does not stop the next one
        t.on_cancel(lambda: seen.append("b"))
        t.check()
        self.assertFalse(t.cancelled)
        self.assertTrue(t.cancel("timeout"))
        self.assertFalse(t.cancel("again"))
        self.assertEqual((seen, t.reason, t.cancelled), (["a", "b"], "timeout", True))
        t.on_cancel(lambda: seen.append("late"))  # already cancelled: runs at once
        self.assertEqual(seen[-1], "late")
        with self.assertRaises(admission.Cancelled) as cm:
            t.check()
        self.assertEqual(cm.exception.reason, "timeout")
        self.assertTrue(t.wait(0))

    def test_outside_a_request_the_token_is_never_cancelled(self):
        self.assertIs(admission.current_token(), admission.NEVER)
        self.assertFalse(admission.NEVER.cancel())
        admission.NEVER.on_cancel(lambda: self.fail("never"))
        admission.NEVER.check()
        admission.body_consumed()  # a no-op outside a request

    def test_use_token_and_carry_to_another_thread(self):
        t, seen = admission.CancelToken(), []
        with admission.use_token(t):
            self.assertIs(admission.current_token(), t)
            bound = admission.carry(lambda: seen.append(admission.current_token()))
            plain = threading.Thread(target=lambda: seen.append(admission.current_token()))
            plain.start()
            plain.join()
            th = threading.Thread(target=bound)
            th.start()
            th.join()
        self.assertEqual(seen, [admission.NEVER, t])
        self.assertIs(admission.current_token(), admission.NEVER)

    def test_environment_numbers_are_clamped(self):
        with mock.patch.dict(os.environ, {"X_N": "999", "X_BAD": "abc", "X_F": "0.5"}):
            self.assertEqual(admission.env_int("X_N", 4, 1, 64), 64)
            self.assertEqual(admission.env_int("X_BAD", 4, 1, 64), 4)
            self.assertEqual(admission.env_int("X_MISSING", 4, 1, 64), 4)
            self.assertEqual(admission.env_float("X_F", 20.0, 1.0, 60.0), 1.0)
            self.assertEqual(admission.env_float("X_BAD", 20.0, 1.0, 60.0), 20.0)


class DownloadGateTest(unittest.TestCase):
    def test_total_and_per_host_caps_hold_under_many_threads(self):
        gate = admission.DownloadGate(total=3, per_host=2, wait=10)
        lock, now, peak = threading.Lock(), {"all": 0, "a.test": 0, "b.test": 0}, {"all": 0, "a.test": 0, "b.test": 0}

        def one(host):
            release = gate.acquire(host)
            with lock:
                for k in ("all", host):
                    now[k] += 1
                    peak[k] = max(peak[k], now[k])
            time.sleep(0.02)
            with lock:
                for k in ("all", host):
                    now[k] -= 1
            release()
            release()  # idempotent

        ts = [threading.Thread(target=one, args=("a.test" if i % 2 else "b.test",)) for i in range(24)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(10)
        self.assertEqual(peak, {"all": 3, "a.test": 2, "b.test": 2})
        snap = gate.snapshot()
        self.assertEqual((snap["active"], snap["waiting"], snap["hosts"], snap["granted"], snap["peak"]), (0, 0, {}, 24, 3))

    def test_saturated_gate_gives_up_after_the_bounded_wait(self):
        gate = admission.DownloadGate(total=1, per_host=1, wait=0.15)
        release = gate.acquire("a.test")
        t0 = time.monotonic()
        with self.assertRaises(admission.Busy) as cm:
            gate.acquire("b.test")
        self.assertLess(time.monotonic() - t0, 2)
        self.assertEqual((cm.exception.status, cm.exception.payload["busy"], cm.exception.payload["scope"]), (503, True, "total"))
        self.assertGreaterEqual(cm.exception.retry_after, 1)
        release()
        gate.acquire("b.test")()
        self.assertEqual(gate.snapshot()["rejected"], 1)

    def test_a_cancelled_token_stops_the_wait(self):
        gate = admission.DownloadGate(total=1, per_host=1, wait=30)
        release = gate.acquire("a.test")
        token, out = admission.CancelToken(), []

        def waiter():
            try:
                gate.acquire("a.test", token)
            except admission.Cancelled as e:
                out.append(e.reason)
        th = threading.Thread(target=waiter)
        th.start()
        self.assertTrue(wait_for(lambda: gate.snapshot()["waiting"] == 1))
        t0 = time.monotonic()
        token.cancel("client disconnected")
        th.join(5)
        self.assertEqual(out, ["client disconnected"])
        self.assertLess(time.monotonic() - t0, 2)
        release()
        self.assertEqual(gate.snapshot()["active"], 0)


class _Resp:
    headers: dict = {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return b"ok"


class NetDownloadCapTest(unittest.TestCase):
    """net._send takes a slot of admission.DOWNLOADS for the request's host."""

    def setUp(self):
        for p in (mock.patch.object(net.config, "MODE", "live"), mock.patch.object(net, "_count_request", lambda s: None)):
            p.start()
            self.addCleanup(p.stop)
        for d in (net.STATS, net._breakers):
            d.pop("CapTest", None)

    def test_concurrent_downloads_never_exceed_the_cap(self):
        gate = admission.DownloadGate(total=4, per_host=2, wait=10)
        lock, now, peak = threading.Lock(), {}, {}

        def urlopen(req, timeout=None, context=None):
            host = req.full_url.split("/")[2]
            with lock:
                for k in ("all", host):
                    now[k] = now.get(k, 0) + 1
                    peak[k] = max(peak.get(k, 0), now[k])
            time.sleep(0.03)
            with lock:
                for k in ("all", host):
                    now[k] -= 1
            return _Resp()

        errors = []

        def one(i):
            try:
                net.get_bytes(f"https://h{i % 3}.test/file{i}", "CapTest")
            except Exception as e:  # noqa: BLE001
                errors.append(e)
        with mock.patch.object(admission, "DOWNLOADS", gate), mock.patch.object(net.urllib.request, "urlopen", urlopen):
            ts = [threading.Thread(target=one, args=(i,)) for i in range(30)]
            for t in ts:
                t.start()
            for t in ts:
                t.join(15)
        self.assertEqual(errors, [])
        self.assertEqual(peak["all"], 4)
        self.assertTrue(all(peak[f"h{i}.test"] == 2 for i in range(3)), peak)
        self.assertEqual(gate.snapshot()["active"], 0)

    def test_saturation_is_a_clear_source_error_not_the_providers_fault(self):
        gate = admission.DownloadGate(total=1, per_host=1, wait=0.1)
        release = gate.acquire("busy.test")
        called = []
        with mock.patch.object(admission, "DOWNLOADS", gate), \
                mock.patch.object(net.urllib.request, "urlopen", lambda *a, **k: called.append(1) or _Resp()):
            with self.assertRaises(net.SourceError) as cm:
                net.get_bytes("https://busy.test/x", "CapTest")
            e = cm.exception
            self.assertTrue(e.saturated)
            self.assertEqual((e.source, e.status), ("CapTest", None))
            self.assertGreaterEqual(e.retry_after, 1)
            self.assertIn("too many downloads", str(e))
            self.assertEqual(called, [])
            # not an error of the provider: no failure in its statistics, its circuit stays closed
            self.assertEqual(net.STATS.get("CapTest", {}).get("errors", 0), 0)
            self.assertEqual(net.STATS.get("CapTest", {}).get("failures_in_row", 0), 0)
            release()
            self.assertEqual(net.get_bytes("https://busy.test/x", "CapTest"), b"ok")
        self.assertFalse(net.SourceError("X", "boom").saturated)

    def test_a_cancelled_request_does_not_start_a_download(self):
        token, called = admission.CancelToken(), []
        token.cancel("client disconnected")
        with mock.patch.object(net.urllib.request, "urlopen", lambda *a, **k: called.append(1) or _Resp()), \
                admission.use_token(token):
            with self.assertRaises(admission.Cancelled):
                net.get_bytes("https://a.test/x", "CapTest")
        self.assertEqual(called, [])
        self.assertEqual(admission.DOWNLOADS.snapshot()["active"], 0)


class JobQueueTest(unittest.TestCase):
    def setUp(self):
        self.q = admission.JobQueue("t", parallel=2, max_queued=3, retry_after=7)
        self.addCleanup(lambda: self.q.join(5))

    def test_quota_bounded_threads_and_no_thread_left_when_idle(self):
        gate, ran = threading.Event(), []
        self.addCleanup(gate.set)

        def job(h):
            ran.append(h.id)
            gate.wait(10)
        handles = [self.q.submit(job) for _ in range(5)]          # 2 run, 3 wait
        self.assertTrue(wait_for(lambda: len(ran) == 2))
        with self.assertRaises(admission.Busy) as cm:
            self.q.submit(job)
        e = cm.exception
        self.assertEqual((e.status, e.retry_after, e.payload["kind"], e.payload["queued"], e.payload["limit"]), (429, 7, "t", 3, 3))
        self.assertEqual(len(threads_named("job-t-")), 2)
        snap = self.q.snapshot()
        self.assertEqual((snap["running"], snap["queued"], snap["threads"], snap["rejected"]), (2, 3, 2, 1))
        gate.set()
        self.assertTrue(self.q.join(5))
        self.assertEqual(sorted(ran), [h.id for h in handles])
        self.assertEqual([h.state for h in handles], ["done"] * 5)
        self.assertEqual(threads_named("job-t-"), [])              # runners end when there is nothing to run
        self.assertIn("t", admission.snapshot()["jobs"])

    def test_cancel_before_start_never_runs(self):
        gate, ran = threading.Event(), []
        self.addCleanup(gate.set)
        first = [self.q.submit(lambda h: gate.wait(10)) for _ in range(2)]
        queued = self.q.submit(lambda h: ran.append("queued job ran"))
        self.assertTrue(wait_for(lambda: self.q.snapshot()["running"] == 2))
        self.assertEqual(self.q.cancel(queued), "queued")
        self.assertEqual((queued.state, queued.token.cancelled, self.q.snapshot()["queued"]), ("cancelled", True, 0))
        gate.set()
        self.assertTrue(self.q.join(5))
        self.assertEqual(ran, [])
        self.assertEqual(self.q.cancel(queued), "finished")
        self.assertEqual(self.q.cancel(first[0]), "finished")

    def test_cancel_during_execution_is_seen_within_two_seconds(self):
        started, seen = threading.Event(), []

        def job(h):
            self.assertIs(admission.current_token(), h.token)
            started.set()
            while True:                       # a cooperative loop: one unit of work, then the token
                time.sleep(0.01)
                h.token.check()
        h = self.q.submit(job)
        self.assertTrue(started.wait(5))
        t0 = time.monotonic()
        self.assertEqual(self.q.cancel(h, "user"), "running")
        self.assertTrue(wait_for(lambda: h.state != "running", 2))
        seen.append(time.monotonic() - t0)
        self.assertLess(seen[0], 2.0)
        self.assertEqual((h.state, h.error), ("cancelled", "user"))
        self.assertTrue(self.q.join(5))
        self.assertEqual(threads_named("job-t-"), [])

    def test_timeout_cancels_the_token_and_leaves_no_thread(self):
        def job(h):
            h.token.wait(30)
            h.token.check()
        h = self.q.submit(job, timeout=0.2)
        self.assertTrue(self.q.join(5))
        self.assertEqual((h.state, h.error, h.timed_out), ("cancelled", "timeout", True))
        self.assertEqual(self.q.snapshot()["timeouts"], 1)
        self.assertEqual(threads_named("job-t-"), [])              # neither the runner nor its timer
        quick = self.q.submit(lambda h: None, timeout=30)          # a job that ends in time: its timer goes with it
        self.assertTrue(self.q.join(5))
        self.assertEqual((quick.state, quick.timed_out), ("done", False))
        self.assertEqual(threads_named("job-t-"), [])

    def test_same_key_never_runs_twice_at_once_and_does_not_hold_a_runner(self):
        lock, now, peak, order = threading.Lock(), {}, {}, []

        def job(key):
            def run(h):
                with lock:
                    now[key] = now.get(key, 0) + 1
                    peak[key] = max(peak.get(key, 0), now[key])
                    order.append(key)
                time.sleep(0.15)
                with lock:
                    now[key] -= 1
            return run
        a1 = self.q.submit(job("a"), key="a")
        a2 = self.q.submit(job("a"), key="a")
        b = self.q.submit(job("b"), key="b")
        self.assertTrue(self.q.join(5))
        self.assertEqual(peak, {"a": 1, "b": 1})
        self.assertEqual(order[:2], ["a", "b"])   # b took the second runner while a2 waited for a1
        self.assertLess(b.finished, a2.finished)
        self.assertEqual([h.state for h in (a1, a2, b)], ["done"] * 3)

    def test_a_failing_job_is_recorded_and_the_queue_goes_on(self):
        bad = self.q.submit(lambda h: 1 / 0)
        ok = self.q.submit(lambda h: None)
        self.assertTrue(self.q.join(5))
        self.assertEqual(bad.state, "error")
        self.assertIn("ZeroDivisionError", bad.error)
        self.assertEqual(ok.state, "done")

    def test_no_queue_at_all(self):
        q = admission.JobQueue("t0", parallel=1, max_queued=0)
        gate = threading.Event()
        self.addCleanup(gate.set)
        q.submit(lambda h: gate.wait(10))
        with self.assertRaises(admission.Busy):
            q.submit(lambda h: None)
        gate.set()
        self.assertTrue(q.join(5))


class NotebookQuotaTest(unittest.TestCase):
    def test_launch_is_refused_with_429_when_enough_servers_run(self):
        from pathlib import Path
        from personalbb_worker import notebook
        started = []
        with mock.patch.object(notebook, "safe_path", lambda name: Path(__file__)),                 mock.patch.object(notebook, "detect_runner", lambda: {"id": "fake", "kind": "marimo"}),                 mock.patch.object(notebook, "servers", lambda: [{"pid": i} for i in range(notebook.MAX_SERVERS)]),                 mock.patch.object(notebook.subprocess, "Popen", lambda *a, **k: started.append(a)):
            with self.assertRaises(admission.Busy) as cm:
                notebook.launch("x.py")
        e = cm.exception
        self.assertEqual((e.status, e.retry_after, e.payload["kind"], e.payload["limit"]), (429, 30, "notebook", notebook.MAX_SERVERS))
        self.assertEqual(started, [])                                # no process was started


SLEEPER = "import time; time.sleep(120)"
# The parent prints its child's pid, then both sleep: ending the parent alone would orphan the child.
FAMILY = ("import subprocess, sys, time; "
          "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)']); "
          "print(p.pid, flush=True); time.sleep(120)")


def spawn(code: str, **kw) -> subprocess.Popen:
    if os.name == "nt":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.Popen([sys.executable, "-I", "-c", code], stdin=subprocess.DEVNULL, **kw)


class ChildWatchTest(unittest.TestCase):
    def test_cancel_ends_the_child_within_two_seconds_and_joins_the_watcher(self):
        token = admission.CancelToken()
        proc = spawn(SLEEPER)
        self.addCleanup(admission.kill_tree, proc)
        with admission.ChildWatch(proc, token) as watch:
            self.assertEqual(threads_named("child-watch-"), [f"child-watch-{proc.pid}"])
            time.sleep(0.2)
            t0 = time.monotonic()
            token.cancel()
            proc.wait(5)
            took = time.monotonic() - t0
        self.assertLess(took, 2.0)
        self.assertTrue(watch.cancelled)
        self.assertFalse(watch.timed_out)
        self.assertIsNotNone(proc.poll())
        self.assertEqual(threads_named("child-watch-"), [])

    def test_over_the_limit_the_child_is_ended_and_nothing_is_left(self):
        proc = spawn(SLEEPER)
        self.addCleanup(admission.kill_tree, proc)
        t0 = time.monotonic()
        with admission.ChildWatch(proc, over_limit=lambda: time.monotonic() - t0 > 0.3, poll=0.05) as watch:
            proc.wait(10)
        self.assertTrue(watch.timed_out)
        self.assertLess(time.monotonic() - t0, 5)
        self.assertIsNotNone(proc.poll())
        self.assertFalse(pid_alive(proc.pid))
        self.assertEqual(threads_named("child-watch-"), [])

    def test_leaving_the_block_ends_a_child_that_is_still_alive(self):
        proc = spawn(SLEEPER)
        self.addCleanup(admission.kill_tree, proc)
        with self.assertRaises(RuntimeError):
            with admission.ChildWatch(proc):
                raise RuntimeError("the reader failed")
        self.assertIsNotNone(proc.poll())
        self.assertEqual(threads_named("child-watch-"), [])

    def test_a_child_that_ends_by_itself_needs_no_kill(self):
        proc = spawn("print('hi')", stdout=subprocess.PIPE)
        with admission.ChildWatch(proc) as watch:
            out = proc.stdout.read()
            proc.wait(10)
        proc.stdout.close()
        self.assertEqual((out.strip(), proc.returncode, watch.cancelled, watch.timed_out), (b"hi", 0, False, False))
        self.assertEqual(threads_named("child-watch-"), [])

    @unittest.skipUnless(os.name == "nt", "the whole tree is ended with taskkill /T; POSIX signals the child only")
    def test_grandchildren_go_too(self):
        token = admission.CancelToken()
        proc = spawn(FAMILY, stdout=subprocess.PIPE)
        self.addCleanup(admission.kill_tree, proc)
        with admission.ChildWatch(proc, token):
            grandchild = int(proc.stdout.readline())
            self.assertTrue(pid_alive(grandchild))
            token.cancel()
            proc.wait(5)
        proc.stdout.close()
        self.assertTrue(wait_for(lambda: not pid_alive(grandchild), 3))
        self.assertFalse(pid_alive(proc.pid))


if __name__ == "__main__":
    unittest.main()
