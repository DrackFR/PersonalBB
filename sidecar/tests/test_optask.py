"""POPT (optask.py): task validation, optimisation on the PBB-BR1 model, frontier, back-test, saved tasks and proposals."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from contextlib import ExitStack
from unittest import mock

import pa_fixture as fx
from personalbb_worker import optask

TASK = {
    "name": "Momentum tilt", "bench": "IBOV", "start": "benchmark", "cash": 1_000_000, "cost_bps": 10,
    "goals": [{"action": "max", "field": "MOM", "tradeoff": 1}, {"action": "min", "field": "te", "tradeoff": 0.5}],
    "universes": [{"source": "benchmark", "rule": "trade"}],
    "constraints": [{"field": "turnover", "group": "*", "relative": "portfolio", "max": 30, "tradeoff": 0}],
    "properties": [{"security": "*", "relative": "benchmark", "min": -4, "max": 4, "lot": 1}],
}


class ValidationTest(unittest.TestCase):
    def test_defaults_and_errors(self):
        t = optask.normalize_task({})
        self.assertEqual(t["bench"], "IBOV")
        self.assertEqual(len(t["goals"]), 3)
        for bad in ({"start": "x"}, {"goals": [{"action": "up", "field": "te"}]},
                    {"constraints": [{"field": "nope"}]}, {"constraints": [{"field": "turnover", "min": 5, "max": 1}]},
                    {"universes": [{"source": "?"}]}, {"properties": [{"relative": "x"}]}):
            with self.assertRaises(ValueError, msg=bad):
                optask.normalize_task(bad)
        with self.assertRaises(ValueError):
            optask.normalize_task({"goals": [{"field": "NOPE"}]}, ["MKT", "MOM"])


class RunTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fx.model()

    def _with(self, fn, *a, **k):
        with ExitStack() as st:
            fx.patched(st)
            return fn(*a, **k)

    def test_run_respects_constraints_and_improves_the_goal(self):
        r = self._with(optask.run, TASK, "unit-test")
        self.assertIn(r["solver"]["status"], ("solved", "max_iter"))
        w = {s["ticker"]: s["w1"] for s in r["securities"]}
        self.assertAlmostEqual(sum(w.values()), 1.0, delta=1e-4)
        self.assertGreaterEqual(min(w.values()), -1e-5)
        for s in r["securities"]:
            self.assertLessEqual(s["w1"] - s["wb"], 0.04 + 1e-3, s["ticker"])
            self.assertGreaterEqual(s["w1"] - s["wb"], -0.04 - 1e-3, s["ticker"])
        self.assertLessEqual(r["optimal"]["turnover"], 0.30 + 1e-3)
        mom0 = r["initial"]["exposures"]["MOM"]["active"]
        mom1 = r["optimal"]["exposures"]["MOM"]["active"]
        self.assertAlmostEqual(mom0, 0.0, places=6)               # starts at the benchmark
        self.assertGreater(mom1, 0.05)
        self.assertGreater(r["optimal"]["te"], 0.0)
        self.assertTrue(all(c["ok"] for c in r["checks"]), r["checks"])
        self.assertTrue(r["trades"])
        p = optask.proposal("unit-test")
        self.assertAlmostEqual(sum(p["weights"].values()), 1.0, delta=1e-4)
        self.assertEqual(p["label"], "POPT · unit-test")

    def test_te_cap(self):
        t = {**TASK, "constraints": TASK["constraints"] + [{"field": "te", "group": "*", "relative": "benchmark", "max": 1.0}]}
        r = self._with(optask.run, t)
        self.assertLessEqual(r["optimal"]["te"], 0.01 + 5e-4)

    def test_frontier_trades_risk_for_score(self):
        r = self._with(optask.frontier, TASK, 7)
        pts = r["points"]
        self.assertEqual(len(pts), 7)
        self.assertGreaterEqual(pts[0]["te"], pts[-1]["te"] - 1e-6)
        self.assertGreaterEqual(pts[0]["score"], pts[-1]["score"] - 1e-6)

    def test_backtest(self):
        r = self._with(optask.backtest, TASK)
        m, _ = fx.model()
        n_snap = len([s for s in m["snapshots"] if s["date"] < m["as_of"]])
        self.assertEqual(len(r["series"]), n_snap + 1)
        self.assertEqual(r["series"][-1]["date"], m["as_of"])
        st = r["stats"]
        self.assertAlmostEqual(st["active"], st["total_opt"] - st["total_bench"], places=12)
        self.assertGreaterEqual(st["avg_turnover"], 0.0)

    def test_trade_limit_wins_over_unreachable_weight_bounds(self):
        # held names at 16.7% (and a foreign one at 11.1%) outside the index: max +4% active is out of reach of a 5% trade
        t = {**TASK, "start": "ledger", "cash": 0,
             "universes": [{"source": "portfolio", "rule": "trade"}, {"source": "benchmark", "rule": "trade"}],
             "constraints": [{"field": "trade_size", "group": "*", "relative": "portfolio", "max": 5, "tradeoff": 0}],
             "properties": [{"security": "*", "relative": "benchmark", "min": -4, "max": 4, "lot": 100}]}
        pf = fx.portfolio()
        book = {"empty": False, "value": pf["value"], "closes": pf["closes"],
                "priced": [{"ticker": k, "weight": w, "currency": pf["currency"][k]} for k, w in pf["weights"].items()]}
        with mock.patch("personalbb_worker.exposure.load_book", return_value=book):
            r = self._with(optask.run, t)
        self.assertTrue(all(c["ok"] for c in r["checks"]), r["checks"])
        self.assertTrue(any("out of reach" in n for n in r["notes"]), r["notes"])
        for tr in r["trades"]:
            self.assertLessEqual(abs(tr["dw"]), 0.05 + 1e-3, tr["ticker"])
        far = [s for s in r["securities"] if s["w0"] - s["wb"] > 0.095]
        self.assertGreaterEqual(len(far), 6)
        for s in far:  # sold as much as the trade limit allows, not left half-way
            self.assertAlmostEqual(s["w1"], s["w0"] - 0.05, delta=2e-3, msg=s["ticker"])
        foreign = next(tr for tr in r["trades"] if tr["ticker"] == fx.FOREIGN)
        self.assertEqual(foreign["lot"], 1)  # the "*" lot of 100 is the B3 round lot
        self.assertGreaterEqual(foreign["q1"], 0.0)

    def test_saved_tasks(self):
        saved = optask.p_save({"task": TASK, "name": "Tarefa A"})
        self.assertEqual(saved["name"], "Tarefa A")
        items = optask.h_tasks({})["items"]
        self.assertIn("Tarefa A", [i["name"] for i in items])
        got = optask.h_task({}, "Tarefa%20A")
        self.assertEqual(got["payload"]["goals"][0]["field"], "MOM")
        optask.p_delete({}, "Tarefa%20A")
        self.assertNotIn("Tarefa A", [i["name"] for i in optask.h_tasks({})["items"]])
        with self.assertRaises(LookupError):
            optask.proposal("Tarefa A")

    def test_fields(self):
        f = self._with(optask.fields)
        ids = [x["id"] for x in f["fields"]]
        self.assertEqual(ids[:4], ["te", "risk", "beta", "turnover"])
        self.assertIn("MOM", ids)
        self.assertTrue(f["sectors"])


if __name__ == "__main__":
    unittest.main()
