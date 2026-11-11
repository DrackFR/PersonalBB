"""C13 admission for ALGO backtests (algo.py on admission.JobQueue / ChildWatch): the queue quota (429), no thread per
request, cancel before start and during a run (in-process and a real child process), and a run over its time limit
that leaves neither a process nor a thread."""

from _isolation import TMP as _TMP  # noqa: F401  (throwaway state dir before importing the worker)

import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

from personalbb_worker import admission, algo
from personalbb_worker.lean import catalogue, feed

from test_admission import pid_alive, threads_named, wait_for
from test_algo_routes import SRC, bars

# Its own source text: the result cache is keyed by the code, not by the strategy's name, and other test modules
# run the unchanged SRC with the same parameters.
ADM_SRC = SRC.replace("test strategy", "admission test strategy")

# initialize() never returns: the run can only end by being cancelled or by its time limit (no data is requested).
STUCK = '''# Category: Test
# Description: never finishes
from AlgorithmImports import *
import time as clock  # after the star import, which brings datetime.time

class Stuck(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2022, 2, 1)
        clock.sleep(300)
'''


class Base(unittest.TestCase):
    def setUp(self):
        self.assertTrue(algo._queue.join(10), "an earlier test left ALGO jobs running")
        catalogue.save_user("AdmAlgo", ADM_SRC)
        catalogue.save_user("AdmStuck", STUCK)
        self.jobs = []

    def tearDown(self):
        for jid in self.jobs:
            try:
                algo.h_cancel({"job": jid})
            except LookupError:
                pass
        self.assertTrue(algo._queue.join(15))

    def run_job(self, sid="u:AdmAlgo", **body):
        j = algo.h_run({"id": sid, "force": True, **body})
        self.jobs.append(j["id"])
        return j["id"]

    def status(self, jid):
        return algo.h_job({"result": "0"}, jid)

    def done(self, jid, timeout=10):
        self.assertTrue(wait_for(lambda: self.status(jid)["status"] in ("done", "error"), timeout), self.status(jid))
        return self.status(jid)


class QueueTest(Base):
    def setUp(self):
        super().setUp()
        self.release, self.ran = threading.Event(), []
        self.addCleanup(self.release.set)

        def blocked(job, request):
            self.ran.append(job["id"])
            token = algo._token(job)
            while not self.release.is_set():
                token.wait(0.01)
                token.check()
            return real(job, request)
        real = algo._run_inproc
        for p in (mock.patch.object(algo, "INPROC", True),
                  mock.patch.object(algo, "PROVIDER", lambda: feed.StaticProvider({"SPY.US": bars()})),
                  mock.patch.object(algo, "_run_inproc", side_effect=blocked),
                  mock.patch.object(algo._queue, "max_queued", 2)):
            p.start()
            self.addCleanup(p.stop)

    def start_distinct(self, n):
        # different parameters = different cache keys, so the jobs can run side by side
        return [self.run_job(start=f"2022-03-{d:02d}") for d in range(1, n + 1)]

    def test_quota_is_a_429_and_no_thread_is_started_per_request(self):
        before = threading.active_count()
        ids = self.start_distinct(4)                                 # 2 run, 2 wait
        self.assertTrue(wait_for(lambda: len(self.ran) == 2))
        self.assertEqual([self.status(j)["status"] for j in ids], ["running", "running", "queued", "queued"])
        with self.assertRaises(admission.Busy) as cm:
            algo.h_run({"id": "u:AdmAlgo", "force": True, "start": "2022-04-01"})
        e = cm.exception
        self.assertEqual((e.status, e.retry_after, e.payload["kind"], e.payload["queued"], e.payload["limit"]), (429, 15, "algo", 2, 2))
        self.assertEqual(len(algo.h_jobs({})["jobs"]), len([j for j in algo._jobs.values()]))
        self.assertNotIn("2022-04-01", [j["params"].get("start") for j in algo._jobs.values()])   # nothing was recorded
        self.assertEqual(len(threads_named("job-algo-")), 2)         # the two runners, however many jobs were sent
        self.assertEqual(threads_named("algo-"), [])                 # the old thread per request is gone
        self.assertEqual(threading.active_count() - before, 2)
        snap = admission.snapshot()["jobs"]["algo"]
        self.assertEqual((snap["running"], snap["queued"], snap["parallel"], snap["rejected"] >= 1), (2, 2, 2, True))
        self.release.set()
        self.assertEqual([self.done(j)["status"] for j in ids], ["done"] * 4)
        self.assertTrue(algo._queue.join(5))
        self.assertEqual(threads_named("job-algo-"), [])
        self.assertNotIn("_handle", self.status(ids[0]))             # internal fields stay out of the API

    def test_cancel_before_start_never_runs(self):
        ids = self.start_distinct(3)
        self.assertTrue(wait_for(lambda: len(self.ran) == 2))
        waiting = ids[2]
        self.assertEqual(self.status(waiting)["status"], "queued")
        out = algo.h_cancel({"job": waiting})
        self.assertEqual((out["status"], out["error"]), ("error", "cancelado / cancelled"))   # terminal at once
        self.assertIsNotNone(out["finished_at"])
        self.assertEqual(admission.snapshot()["jobs"]["algo"]["queued"], 0)
        self.release.set()
        self.assertEqual([self.done(j)["status"] for j in ids[:2]], ["done", "done"])
        self.assertTrue(algo._queue.join(5))
        self.assertNotIn(waiting, self.ran)
        self.assertEqual(self.status(waiting)["status"], "error")

    def test_cancel_during_an_in_process_run_is_confirmed_within_two_seconds(self):
        jid = self.run_job(start="2022-03-01")
        self.assertTrue(wait_for(lambda: self.status(jid)["status"] == "running"))
        t0 = time.monotonic()
        algo.h_cancel({"job": jid})
        j = self.done(jid, 2)
        self.assertLess(time.monotonic() - t0, 2.0)
        self.assertEqual((j["status"], j["error"]), ("error", "cancelado / cancelled"))
        self.assertNotIn("result", algo.h_job({}, jid))
        self.assertTrue(algo._queue.join(5))
        self.assertEqual(threads_named("job-algo-"), [])


class ChildProcessTest(Base):
    """The real path: lean/child.py in a child process (no data is requested, nothing is downloaded)."""

    def setUp(self):
        super().setUp()
        self.procs = []
        real = subprocess.Popen

        def recording(*a, **kw):
            p = real(*a, **kw)
            if a and a[0][0] == sys.executable:                      # the backtest child, not kill_tree's taskkill
                self.procs.append(p)
            return p
        p = mock.patch.object(algo.subprocess, "Popen", side_effect=recording)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(lambda: [admission.kill_tree(p) for p in self.procs])

    def test_cancel_ends_the_child_and_is_confirmed_within_two_seconds(self):
        jid = self.run_job("u:AdmStuck")
        self.assertTrue(wait_for(lambda: self.procs and self.status(jid)["status"] == "running", 10))
        proc = self.procs[0]
        time.sleep(1.0)                                              # let the interpreter start and reach initialize()
        self.assertIsNone(proc.poll())
        self.assertEqual(threads_named("child-watch-"), [f"child-watch-{proc.pid}"])
        t0 = time.monotonic()
        algo.h_cancel({"job": jid})
        j = self.done(jid, 2)
        took = time.monotonic() - t0
        self.assertLess(took, 2.0)
        self.assertEqual((j["status"], j["error"]), ("error", "cancelado / cancelled"))
        self.assertIsNotNone(proc.poll())
        self.assertFalse(pid_alive(proc.pid))
        self.assertTrue(algo._queue.join(5))
        self.assertEqual(threads_named("child-watch-") + threads_named("job-algo-"), [])
        self.assertEqual(list(algo.run_dir().glob(f"{jid}.*")), [])  # its request / log files went with it

    def test_a_run_over_its_time_limit_leaves_no_process_and_no_thread(self):
        with mock.patch.object(algo, "DEADLINE", 0.5), mock.patch.object(algo, "KILL_MARGIN", 0.5):
            jid = self.run_job("u:AdmStuck")
            j = self.done(jid, 20)
        self.assertEqual(j["status"], "error")
        self.assertEqual(j.get("killed"), "time")
        self.assertIn("without a result", j["error"])
        self.assertEqual(len(self.procs), 1)
        self.assertIsNotNone(self.procs[0].poll())
        self.assertFalse(pid_alive(self.procs[0].pid))
        self.assertTrue(algo._queue.join(5))
        self.assertEqual(threads_named("child-watch-") + threads_named("job-algo-") + threads_named("algo-"), [])

    def test_cancel_right_after_start_never_leaves_a_child(self):
        jid = self.run_job("u:AdmStuck")
        algo.h_cancel({"job": jid})                                  # before or just as the runner picks it up
        j = self.done(jid, 5)
        self.assertEqual((j["status"], j["error"]), ("error", "cancelado / cancelled"))
        self.assertTrue(algo._queue.join(5))
        self.assertTrue(all(p.poll() is not None for p in self.procs))
        self.assertEqual(threads_named("child-watch-") + threads_named("job-algo-"), [])


if __name__ == "__main__":
    unittest.main()
