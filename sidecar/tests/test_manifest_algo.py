"""C12 for ALGO: a change in the input data invalidates the cached result (same day, same code and parameters), the
same input and seed reproduce the same metrics and manifest, and the job record carries the manifest's fingerprint.
Runs in process with test bars (algo.INPROC / PROVIDER), offline."""

from _isolation import TMP as _TMP  # noqa: F401  (throwaway state dir before importing the worker)

import copy  # noqa: E402
import math  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import unittest  # noqa: E402
from datetime import date, timedelta  # noqa: E402
from unittest import mock  # noqa: E402

from personalbb_worker import algo, manifest, store  # noqa: E402
from personalbb_worker.lean import catalogue, feed, runner  # noqa: E402


def bars(n=200, d0=date(2022, 1, 3), drift=0.004):
    out, d, p = [], d0, 50.0
    while len(out) < n:
        if d.weekday() < 5:
            o = p
            p = p * (1 + drift * math.sin(len(out) / 7))
            out.append((d.isoformat(), o, max(o, p) * 1.01, min(o, p) * 0.99, p, 1e5))
        d += timedelta(days=1)
    return out


EMA = '''from AlgorithmImports import *

class ManifestEma(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2022, 2, 1)
        self.set_end_date(2022, 9, 1)
        self.add_equity("SPY", Resolution.DAILY)
        self.fast = self.ema("SPY", 5)
        self.slow = self.ema("SPY", 20)
    def on_data(self, data):
        if not self.slow.is_ready:
            return
        if self.fast.current.value > self.slow.current.value:
            self.set_holdings("SPY", 1)
        else:
            self.liquidate("SPY")
'''

RAND = '''from AlgorithmImports import *
import random

class ManifestRand(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2022, 2, 1)
        self.set_end_date(2022, 9, 1)
        self.add_equity("SPY", Resolution.DAILY)
    def on_data(self, data):
        self.set_holdings("SPY", round(random.random(), 2) + np.random.random() * 0)
'''

VOLATILE = {"computed_at", "seconds", "data_seconds"}


def stable(res: dict) -> dict:
    out = {k: v for k, v in res.items() if k not in VOLATILE | {"manifest"}}
    m = dict(res["manifest"])
    for k in ("computed_at", "build"):
        m.pop(k, None)
    out["manifest"] = m
    return out


class AlgoManifestTest(unittest.TestCase):
    def setUp(self):
        self.data = {"SPY.US": bars()}
        for p in (mock.patch.object(algo, "INPROC", True),
                  mock.patch.object(algo, "PROVIDER", lambda: feed.StaticProvider(copy.deepcopy(self.data)))):
            p.start()
            self.addCleanup(p.stop)
        catalogue.save_user("ManifestEma", EMA)
        catalogue.save_user("ManifestRand", RAND)
        catalogue.save_user("ManifestOpen", EMA.replace("ManifestEma", "ManifestOpen")
                            .replace("        self.set_end_date(2022, 9, 1)\n", ""))

    def wait(self, jid):
        for _ in range(500):
            j = algo.h_job({"result": "0"}, jid)
            if j["status"] in ("done", "error"):
                return algo.h_job({}, jid)
            time.sleep(0.02)
        self.fail("job did not finish")

    def run_job(self, sid="u:ManifestEma", **body):
        done = self.wait(algo.h_run({"id": sid, **body})["id"])
        self.assertEqual(done["status"], "done", done.get("error"))
        return done

    def test_data_change_invalidates_the_cache(self):
        params = algo.parse_params({"start": "2022-02-01"})
        key = algo.cache_key(EMA, params)
        first = self.run_job(start="2022-02-01", force=True)
        self.assertFalse(first["cached"])
        res = first["result"]
        spy = next(i for i in res["manifest"]["inputs"] if i["name"] == "SPY.US")
        until = res["hash_until"]
        self.assertEqual(until, "2022-09-01")  # the strategy's set_end_date, not the last bar loaded
        self.assertEqual(res["manifest"]["params"]["hash_until"], until)
        self.assertEqual((spy["rows"], spy["first"], spy["last"], spy["until"]),
                         (sum(1 for b in self.data["SPY.US"] if b[0] <= until), "2022-01-03", res["consumed_until"],
                          until))
        self.assertEqual(first["manifest"]["fingerprint"], res["manifest"]["fingerprint"])
        self.assertTrue(store.kv_get(key))
        hit = self.run_job(start="2022-02-01")
        self.assertTrue(hit["cached"])
        self.assertEqual(hit["result"]["manifest"]["fingerprint"], res["manifest"]["fingerprint"])
        # a same-day reimport corrects one close: same key, but the cached result is not served
        b = list(self.data["SPY.US"][100])
        b[4] *= 1.05
        self.data["SPY.US"][100] = tuple(b)
        self.assertEqual(algo.cache_key(EMA, params), key)
        again = self.run_job(start="2022-02-01")
        self.assertFalse(again["cached"])
        self.assertIn("SPY.US", again["cache_invalidated"])
        self.assertNotEqual(again["manifest"]["fingerprint"], first["manifest"]["fingerprint"])
        self.assertNotEqual(again["manifest"]["data_revision"], first["manifest"]["data_revision"])
        self.assertTrue(self.run_job(start="2022-02-01")["cached"])  # the new result is cached for the new data
        # B3: bars after a fixed end do not invalidate it — a refreshed last bar (brapi's today, every 15 min) or an
        # import that extends the series
        last = list(self.data["SPY.US"][-1])
        last[4] *= 1.07
        self.data["SPY.US"][-1] = tuple(last)
        self.assertTrue(self.run_job(start="2022-02-01")["cached"])
        d = date.fromisoformat(last[0]) + timedelta(days=3)
        self.data["SPY.US"].append((d.isoformat(), 60.0, 61.0, 59.0, 60.5, 1e5))
        self.assertTrue(self.run_job(start="2022-02-01")["cached"])
        # … while a bar up to that end does
        b = list(self.data["SPY.US"][150])
        self.assertLessEqual(b[0], until)
        b[4] *= 0.97
        self.data["SPY.US"][150] = tuple(b)
        self.assertFalse(self.run_job(start="2022-02-01")["cached"])
        # a series that could not load and loads now
        self.assertIn("now available", algo.inputs_changed([{"name": "SPY.US", "missing": True}]) or "")
        self.assertIn("without input hashes", algo.inputs_changed(None))

    def test_open_ended_run_is_invalidated_by_new_bars(self):
        """Round-2 B2: no set_end_date and no end parameter — the run reads every bar, so an import that adds bars the
        same day must not be served the old result; a correction before its end invalidates it too."""
        self.data = {"SPY.US": bars(200)}
        first = self.run_job("u:ManifestOpen", start="2022-02-01", force=True)["result"]
        self.assertIsNone(first["hash_until"])
        self.assertEqual(first["consumed_until"], self.data["SPY.US"][-1][0])
        self.assertTrue(self.run_job("u:ManifestOpen", start="2022-02-01")["cached"])
        self.data = {"SPY.US": bars(230)}  # 30 more bars imported the same day
        again = self.run_job("u:ManifestOpen", start="2022-02-01")
        self.assertFalse(again["cached"])
        self.assertIn("SPY.US", again["cache_invalidated"])
        forced = self.run_job("u:ManifestOpen", start="2022-02-01", force=True)["result"]
        self.assertEqual(again["result"]["consumed_until"], forced["consumed_until"])
        self.assertNotEqual(again["result"]["consumed_until"], first["consumed_until"])
        self.assertEqual(again["result"]["stats"], forced["stats"])
        self.assertTrue(self.run_job("u:ManifestOpen", start="2022-02-01")["cached"])
        b = list(self.data["SPY.US"][120])
        b[4] *= 1.04
        self.data["SPY.US"][120] = tuple(b)
        self.assertFalse(self.run_job("u:ManifestOpen", start="2022-02-01")["cached"])

    def test_end_parameter_is_a_fixed_end(self):
        """The same open strategy with an end parameter: bars after it do not invalidate, a bar before it does."""
        self.data = {"SPY.US": bars(200)}
        res = self.run_job("u:ManifestOpen", start="2022-02-01", end="2022-08-01", force=True)["result"]
        self.assertEqual(res["hash_until"], "2022-08-01")
        self.data = {"SPY.US": bars(230)}
        self.assertTrue(self.run_job("u:ManifestOpen", start="2022-02-01", end="2022-08-01")["cached"])
        b = list(self.data["SPY.US"][100])
        self.assertLess(b[0], "2022-08-01")
        b[4] *= 1.04
        self.data["SPY.US"][100] = tuple(b)
        self.assertFalse(self.run_job("u:ManifestOpen", start="2022-02-01", end="2022-08-01")["cached"])

    def test_cancel_during_the_cache_check_ends_the_job(self):
        """B2: a job cancelled while its cached result is being checked ends as error/cancelled (the UI polls until a
        terminal status)."""
        self.run_job(start="2022-02-01", force=True)
        started, release = threading.Event(), threading.Event()

        def slow_check(inputs):
            started.set()
            release.wait(5)
            return None
        with mock.patch.object(algo, "inputs_changed", side_effect=slow_check):
            jid = algo.h_run({"id": "u:ManifestEma", "start": "2022-02-01"})["id"]
            self.assertTrue(started.wait(5))
            self.assertEqual(algo.h_job({"result": "0"}, jid)["status"], "running")
            algo.h_cancel({"job": jid})
            release.set()
            done = self.wait(jid)
        self.assertEqual((done["status"], done["error"]), ("error", "cancelado / cancelled"))
        self.assertFalse(done.get("cached"))

    def test_cancel_while_waiting_ends_the_job(self):
        """B2: cancelled before the job thread got its turn (another job holds the slot / key)."""
        lock = algo._key_lock(algo.cache_key(EMA, algo.parse_params({"start": "2022-02-01"})))
        with lock:
            jid = algo.h_run({"id": "u:ManifestEma", "start": "2022-02-01", "force": True})["id"]
            time.sleep(0.05)
            algo.h_cancel({"job": jid})
        done = self.wait(jid)
        self.assertEqual((done["status"], done["error"]), ("error", "cancelado / cancelled"))
        self.assertNotIn("result", done)

    def test_simultaneous_requests_run_once(self):
        """Item 3: two requests for the same invalidated result: one runs, the other gets its cached result."""
        self.run_job(start="2022-02-01", force=True)
        b = list(self.data["SPY.US"][100])
        b[4] *= 1.05
        self.data["SPY.US"][100] = tuple(b)
        runs = []
        real = algo._run_inproc

        def counted(job, request):
            runs.append(job["id"])
            time.sleep(0.2)
            return real(job, request)
        with mock.patch.object(algo, "_run_inproc", side_effect=counted):
            j1 = algo.h_run({"id": "u:ManifestEma", "start": "2022-02-01"})["id"]
            j2 = algo.h_run({"id": "u:ManifestEma", "start": "2022-02-01"})["id"]
            d1, d2 = self.wait(j1), self.wait(j2)
        self.assertEqual(len(runs), 1)
        self.assertEqual(sorted([d1["cached"], d2["cached"]]), [False, True])
        self.assertEqual(d1["manifest"]["fingerprint"], d2["manifest"]["fingerprint"])

    def test_seed_zero_is_the_default_key_and_the_child_hash_seed_is_fixed(self):
        self.assertEqual(algo.cache_key(EMA, algo.parse_params({"seed": "0"})), algo.cache_key(EMA, algo.parse_params({})))
        self.assertNotEqual(algo.cache_key(EMA, algo.parse_params({"seed": "1"})), algo.cache_key(EMA, algo.parse_params({})))
        self.assertEqual(algo._child_env()["PYTHONHASHSEED"], "0")

    def test_data_the_hashes_do_not_cover_is_listed(self):
        res = runner.run(EMA, {"start": "2022-02-01"}, feed.StaticProvider(copy.deepcopy(self.data)), capture_stdout=False)
        self.assertEqual(res["not_fingerprinted"], [])
        bt = type("BT", (), {"_facts": {"PETR4": {"pe": 5}}, "_universe_members": {0: {"X"}}, "_options": object()})()
        self.assertEqual(len(runner._data_used(bt)), 3)
        m = algo.result_manifest({**res, "not_fingerprinted": runner._data_used(bt)}, {"strategy": "u:x"},
                                 {"source": EMA, "params": {}})
        self.assertFalse(m["complete"])

    def test_engine_code_is_in_the_key(self):
        params = algo.parse_params({})
        k1 = algo.cache_key(EMA, params)
        with mock.patch.object(algo, "engine_code", return_value="f" * 64):
            self.assertNotEqual(algo.cache_key(EMA, params), k1)
        self.assertTrue(k1.startswith(f"algo:v{algo.CACHE_VERSION}."))

    def test_same_input_and_seed_reproduce_metrics_and_manifest(self):
        a = self.run_job(start="2022-02-01", force=True)["result"]
        b = self.run_job(start="2022-02-01", force=True)["result"]
        self.assertEqual(a["stats"], b["stats"])
        self.assertEqual(a["equity"], b["equity"])
        self.assertEqual(stable(a), stable(b))
        self.assertEqual(a["manifest"]["result_sha256"], b["manifest"]["result_sha256"])
        self.assertTrue(manifest.verify(a["manifest"])["ok"])
        self.assertEqual(a["manifest"]["seed"], 0)
        self.assertEqual(a["manifest"]["engine"]["code_sha256"], algo.engine_code())

    def test_seeded_randomness_is_reproducible(self):
        a = self.run_job("u:ManifestRand", start="2022-02-01", seed="7", force=True)["result"]
        b = self.run_job("u:ManifestRand", start="2022-02-01", seed="7", force=True)["result"]
        c = self.run_job("u:ManifestRand", start="2022-02-01", seed="8", force=True)["result"]
        self.assertEqual(a["equity"], b["equity"])
        self.assertEqual(stable(a), stable(b))
        self.assertEqual(a["manifest"]["seed"], 7)
        self.assertNotEqual(a["equity"], c["equity"])
        self.assertNotEqual(a["manifest"]["fingerprint"], c["manifest"]["fingerprint"])
        with self.assertRaises(ValueError):
            algo.parse_params({"seed": "x"})

    def test_runner_restores_the_callers_random_state(self):
        import random
        random.seed(123)
        expected = random.Random(123).random()
        runner.run(RAND, {"start": "2022-02-01", "seed": 5}, feed.StaticProvider(copy.deepcopy(self.data)),
                   capture_stdout=False)
        self.assertEqual(random.random(), expected)


if __name__ == "__main__":
    unittest.main()
