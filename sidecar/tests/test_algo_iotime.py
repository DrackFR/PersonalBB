"""ALGO data-loading time: downloads do not count against the backtest limit (lean/iotime.py), they have their own
cap, the child reports them in its heartbeat and the parent's kill timer follows them."""

from _isolation import TMP as _TMP  # noqa: F401  (throwaway state dir before importing the worker)

import io
import json
import sys
import time
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import algo, config
from personalbb_worker.lean import feed, iotime, runner


def bars(n=120, d0=date(2022, 1, 3)):
    out, d, p = [], d0, 50.0
    while len(out) < n:
        if d.weekday() < 5:
            p *= 1.001
            out.append((d.isoformat(), p, p * 1.01, p * 0.99, p, 1e5))
        d += timedelta(days=1)
    return out


SRC = '''from AlgorithmImports import *

class T(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2022, 1, 10)
        self.set_end_date(2022, 5, 1)
        self.add_equity("SPY", Resolution.DAILY)
    def on_data(self, data):
        if not self.portfolio.invested:
            self.set_holdings("SPY", 1)
'''


class SlowProvider(feed.StaticProvider):
    """A cold cache: every price load takes `delay` seconds (a download)."""

    def __init__(self, delay, **kw):
        super().__init__({"SPY.US": bars()}, **kw)
        self.delay = delay

    def _load(self, sec_id):
        time.sleep(self.delay)
        return super()._load(sec_id)


class TimedProviderTest(unittest.TestCase):
    def test_measures_calls_and_passes_attributes(self):
        inner = SlowProvider(0.05)
        p = iotime.TimedProvider(inner, data_limit_s=100)
        self.assertEqual(p.snapshot(), {"io": 0.0, "busy": False, "what": "", "calls": 0})
        self.assertEqual(len(p.load("SPY.US").dates), 120)
        self.assertGreaterEqual(p.io_seconds, 0.04)
        self.assertEqual(p.calls, 1)
        self.assertIs(p.bars, inner.bars)              # plain attributes pass through untimed
        self.assertIs(p.inner, inner)
        self.assertFalse(p.over_limit)

    def test_snapshot_while_loading(self):
        import threading
        p = iotime.TimedProvider(SlowProvider(1.0))
        t = threading.Thread(target=p.load, args=("SPY.US",))
        t.start()
        time.sleep(0.2)
        early = p.snapshot()       # a short call (or a cache hit) does not show as loading
        time.sleep(0.5)
        snap = p.snapshot()
        t.join()
        self.assertFalse(early["busy"])
        self.assertGreater(early["io"], 0.1)
        self.assertTrue(snap["busy"])
        self.assertIn("SPY.US", snap["what"])
        self.assertFalse(p.snapshot()["busy"])

    def test_limit_zero_means_no_cap_in_both_processes(self):
        self.assertEqual(iotime.allowed_io(5000.0, 0), 5000.0)
        self.assertEqual(iotime.allowed_io(5000.0, 1800), 1800)
        self.assertFalse(iotime.TimedProvider(feed.StaticProvider({}), data_limit_s=0).over_limit)

    def test_copy_does_not_recurse(self):
        import copy
        p = iotime.TimedProvider(feed.StaticProvider({"SPY.US": bars()}))
        copy.copy(p)  # used to recurse in __getattr__ before _inner existed

    def test_data_limit_not_swallowed_by_strategy(self):
        guarded = SRC.replace('        self.add_equity("SPY", Resolution.DAILY)\n',
                              '        try:\n            self.add_equity("SPY", Resolution.DAILY)\n'
                              '        except Exception:\n            pass\n')
        prov = iotime.TimedProvider(SlowProvider(0.3), data_limit_s=0.1)
        prov._done = 0.2  # already past the cap: the next call must stop the run, not return to the strategy
        r = runner.run(guarded, {}, prov, "<t>", [], deadline_s=60, capture_stdout=False)
        self.assertEqual(r["status"], "error")
        self.assertIn("DataTimeLimit", r["error"])
        self.assertEqual(r["error_kind"], "timeout")

    def test_nested_calls_count_once(self):
        class Nested(feed.StaticProvider):
            def facts(self, ticker, data_id, bt=None):
                time.sleep(0.05)
                return None
        p = iotime.TimedProvider(Nested({}))
        # the outer call's own time only; a nested call through the proxy would not double it
        p.facts("X", "X.US")
        self.assertLess(p.io_seconds, 0.2)
        self.assertEqual(p.calls, 1)


class DeadlineTest(unittest.TestCase):
    def test_slow_download_does_not_hit_the_backtest_limit(self):
        # loading takes 0.6 s; the backtest limit is 0.3 s of computing: before the fix this was a TimeoutError
        r = runner.run(SRC, {}, SlowProvider(0.6), "<t>", [], deadline_s=0.3, capture_stdout=False)
        self.assertEqual(r["status"], "completed", r.get("error"))
        self.assertGreaterEqual(r["data_seconds"], 0.5)

    def test_data_limit_still_applies(self):
        prov = iotime.TimedProvider(SlowProvider(0.3), data_limit_s=0.1)
        r = runner.run(SRC, {}, prov, "<t>", [], deadline_s=60, capture_stdout=False)
        self.assertEqual(r["status"], "error")
        self.assertIn("data loading time limit", r["error"])
        self.assertEqual(r["error_kind"], "timeout")

    def test_computing_time_still_limited(self):
        busy = SRC.replace("    def on_data(self, data):\n",
                           "    def on_data(self, data):\n        import time as _t\n        _t.sleep(0.05)\n")
        r = runner.run(busy, {}, feed.StaticProvider({"SPY.US": bars()}), "<t>", [], deadline_s=0.3,
                       capture_stdout=False)
        self.assertEqual(r["status"], "error")
        self.assertEqual(r["error"], "TimeoutError: backtest time limit reached")


class ChildAndParentTest(unittest.TestCase):
    def test_child_heartbeat_reports_data_time(self):
        from personalbb_worker.lean import child
        out = config.STATE_DIR / "child_io.json"
        req = {"source": SRC, "filename": "x.py", "folders": [], "params": {}, "out": str(out), "deadline": 0.5}
        with mock.patch.object(feed, "DirectProvider", lambda: SlowProvider(1.3)), \
                mock.patch.object(sys, "stdin", io.StringIO(json.dumps(req))), \
                mock.patch.object(sys, "stdout", io.StringIO()) as so:
            self.assertEqual(child.main(), 0)
        lines = [json.loads(x) for x in so.getvalue().splitlines()]
        beats = [x for x in lines if "io" in x]
        self.assertTrue(beats, lines)
        self.assertTrue(any(b["busy"] and "SPY.US" in b["what"] for b in beats))
        self.assertTrue(lines[-1].get("done"))
        res = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(res["status"], "completed", res.get("error"))
        self.assertGreaterEqual(res["data_seconds"], 1.2)

    def test_inproc_job_reports_data_seconds(self):
        with mock.patch.object(algo, "INPROC", True), \
                mock.patch.object(algo, "PROVIDER", lambda: SlowProvider(0.4)), \
                mock.patch.object(algo, "DEADLINE", 0.2), \
                mock.patch("personalbb_worker.lean.catalogue.resolve") as res:
            path = config.STATE_DIR / "io_strategy.py"
            path.write_text(SRC, encoding="utf-8")
            res.return_value = ({"name": "io_strategy"}, path)
            with mock.patch("personalbb_worker.lean.catalogue.folders_for", return_value=[]):
                job = algo.h_run({"id": "u:io_strategy", "force": True})
                t0 = time.time()
                while algo.h_job({"result": "0"}, job["id"])["status"] not in ("done", "error") and time.time() - t0 < 20:
                    time.sleep(0.05)
            j = algo.h_job({}, job["id"])
        self.assertEqual(j["status"], "done", j.get("error"))
        self.assertGreaterEqual(j["result"]["data_seconds"], 0.35)


if __name__ == "__main__":
    unittest.main()
