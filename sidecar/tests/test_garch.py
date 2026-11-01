"""GARCH(1,1) QMLE, forecasts and the Vol State (offline, simulated series)."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import random
import time
import unittest
from datetime import date, timedelta

from personalbb_worker import garch


def simulate(n: int, omega: float, alpha: float, beta: float, seed: int = 11) -> list[float]:
    rng = random.Random(seed)
    h = omega / (1 - alpha - beta)
    out = []
    for _ in range(n):
        r = math.sqrt(h) * rng.gauss(0, 1)
        out.append(r)
        h = omega + alpha * r * r + beta * h
    return out


def prices(rets: list[float], start=date(2015, 1, 1), p0=50.0) -> tuple[list[str], list[float]]:
    ds, cs, d, p = [start.isoformat()], [p0], start, p0
    for r in rets:
        d += timedelta(days=1)
        p *= math.exp(r)
        ds.append(d.isoformat())
        cs.append(p)
    return ds, cs


class FitTest(unittest.TestCase):
    def test_recovers_known_params(self):
        w, a, b = 2e-6, 0.08, 0.90
        rets = simulate(5000, w, a, b)
        t0 = time.perf_counter()
        p = garch.fit(rets)
        took = time.perf_counter() - t0
        self.assertEqual(p["method"], "qmle")
        self.assertAlmostEqual(p["alpha"], a, delta=0.025)
        self.assertAlmostEqual(p["beta"], b, delta=0.035)
        self.assertAlmostEqual(p["persistence"], a + b, delta=0.015)
        lr = math.sqrt(p["omega"] / (1 - p["persistence"]) * 252)
        self.assertAlmostEqual(lr, math.sqrt(w / (1 - a - b) * 252), delta=0.03)
        self.assertLess(took, 2.0)

    def test_fit_beats_start_and_constraints(self):
        p = garch.fit(simulate(1500, 1e-5, 0.15, 0.80, seed=3))
        self.assertGreater(p["omega"], 0)
        self.assertGreaterEqual(p["alpha"], 0)
        self.assertGreaterEqual(p["beta"], 0)
        self.assertLess(p["persistence"], 1)

    def test_loglik_in_decimal_units(self):
        rets = simulate(3000, 2e-6, 0.08, 0.90, seed=5)
        p = garch.fit(rets)
        e2 = [(r - p["mu"]) ** 2 for r in rets]
        direct = -garch.nll(p["omega"], p["alpha"], p["beta"], e2, p["sample_var"])
        self.assertAlmostEqual(p["loglik"], direct, delta=1e-3 * abs(direct))
        self.assertGreater(p["loglik"], 0)          # daily σ≈1%: decimal log-density ≈ +3.7 per obs
        self.assertAlmostEqual(p["aic"], 6 - 2 * p["loglik"], places=6)

    def test_persistence_capped_near_integrated(self):
        for seed in range(4):
            p = garch.fit(simulate(3000, 1e-6, 0.06, 0.9395, seed=seed))
            self.assertLessEqual(p["persistence"], garch.PMAX + 1e-12)
            hl = garch.half_life(p["persistence"])
            self.assertIsNotNone(hl)
            self.assertLess(hl, 7000)
            lr = math.sqrt(p["omega"] / (1 - p["persistence"]) * 252) * 100
            self.assertLess(lr, 200)

    def test_nll_matches_hand_computation(self):
        e2 = [0.0001, 0.0004, 0.0]
        w, a, b, h0 = 1e-5, 0.1, 0.8, 0.0002
        h, s = h0, 0.0
        for x in e2:
            s += math.log(h) + x / h + math.log(2 * math.pi)
            h = w + a * x + b * h
        self.assertAlmostEqual(garch.nll(w, a, b, e2, h0), 0.5 * s)

    def test_nelder_mead_quadratic(self):
        x, fx, _ = garch.nelder_mead(lambda v: (v[0] - 1) ** 2 + 3 * (v[1] + 2) ** 2, [0.0, 0.0])
        self.assertAlmostEqual(x[0], 1, places=3)
        self.assertAlmostEqual(x[1], -2, places=3)


class FormulaTest(unittest.TestCase):
    def test_forecast_formula(self):
        w, p, h1 = 2e-6, 0.95, 4e-4
        lr = w / (1 - p)
        f = garch.forecast(h1, w, p, 30)
        self.assertEqual(len(f), 30)
        self.assertAlmostEqual(f[0]["vol"], math.sqrt(h1 * 252) * 100)
        self.assertAlmostEqual(f[0]["avg"], f[0]["vol"])
        h10 = lr + p ** 9 * (h1 - lr)
        self.assertAlmostEqual(f[9]["vol"], math.sqrt(h10 * 252) * 100)
        hs = [lr + p ** (k - 1) * (h1 - lr) for k in range(1, 31)]
        self.assertAlmostEqual(f[29]["avg"], math.sqrt(sum(hs) / 30 * 252) * 100)
        # Converges monotonically towards σ∞ from above.
        self.assertTrue(all(x["vol"] >= y["vol"] for x, y in zip(f, f[1:])))
        self.assertGreater(f[-1]["vol"], math.sqrt(lr * 252) * 100)

    def test_half_life(self):
        self.assertAlmostEqual(garch.half_life(0.5), 1.0)
        self.assertAlmostEqual(garch.half_life(0.98), math.log(0.5) / math.log(0.98))
        self.assertIsNone(garch.half_life(1.0))
        self.assertIsNone(garch.half_life(0.0))

    def test_realised_vol(self):
        rets = [0.01, -0.01] * 15
        rv = garch.realised(rets, 21)
        self.assertIsNone(rv[19])
        xs = rets[9:30]
        m = sum(xs) / 21
        sd = math.sqrt(sum((x - m) ** 2 for x in xs) / 20)
        self.assertAlmostEqual(rv[-1], sd * math.sqrt(252) * 100)

    def test_quantile(self):
        self.assertEqual(garch.quantile([1, 2, 3, 4, 5], 0.5), 3)
        self.assertAlmostEqual(garch.quantile([0, 10], 0.85), 8.5)


class EdgeTest(unittest.TestCase):
    def test_short_series(self):
        with self.assertRaises(ValueError):
            garch.fit([0.01, -0.01] * 30)

    def test_zero_returns(self):
        with self.assertRaises(ValueError):
            garch.fit([0.0] * 500)
        ds, cs = prices([0.0] * 500)
        with self.assertRaises(ValueError):
            garch.analyse(ds, cs)

    def test_some_zero_returns(self):
        rets = simulate(800, 5e-6, 0.1, 0.85, seed=5)
        rets[100:160] = [0.0] * 60      # a suspended stretch
        p = garch.fit(rets)
        self.assertTrue(math.isfinite(p["loglik"]))


class AnalyseTest(unittest.TestCase):
    def setUp(self):
        self.ds, self.cs = prices(simulate(2600, 3e-6, 0.09, 0.89, seed=21))
        self.g = garch.analyse(self.ds, self.cs)

    def test_payload(self):
        g = self.g
        n = len(self.ds) - 1
        self.assertEqual(len(g["dates"]), n)
        self.assertEqual(len(g["vol"]), n)
        self.assertEqual(len(g["rv"]), n)
        self.assertEqual(g["as_of"], self.ds[-1])
        self.assertEqual(sum(g["hist"]["counts"]), n)
        self.assertEqual(len(g["hist"]["edges"]), garch.HIST_BINS + 1)
        self.assertTrue(0 < g["percentile"] <= 100)
        self.assertEqual({r["year"] for r in g["ridge"]["years"]}, {d[:4] for d in g["dates"]})
        for r in g["ridge"]["years"]:
            self.assertAlmostEqual(sum(r["density"]), 1.0)
        p = g["params"]
        self.assertAlmostEqual(p["half_life"], math.log(0.5) / math.log(p["persistence"]))
        self.assertAlmostEqual(g["forecast"][0]["vol"], g["now"], places=6)

    def test_vol_state(self):
        vs = garch.vol_state(self.g["dates"], self.g["vol"])
        n = len(self.g["vol"])
        self.assertEqual(sum(map(sum, vs["counts"])), n - 1)
        for row in vs["probs"]:
            self.assertAlmostEqual(sum(row), 1.0)
        shares = [s["share"] for s in vs["states"]]
        self.assertAlmostEqual(sum(shares), 100.0)
        self.assertAlmostEqual(shares[0], 50, delta=1)
        self.assertAlmostEqual(shares[2], 15, delta=1)
        self.assertEqual(len(vs["phase"]), n - 1)
        self.assertAlmostEqual(vs["delta_pp"], self.g["vol"][-1] - self.g["vol"][-2])
        for s, pii in zip(vs["states"], (vs["probs"][i][i] for i in range(3))):
            self.assertAlmostEqual(s["expected_duration"], 1 / (1 - pii))

    def test_state_rule(self):
        self.assertEqual(garch.state_of(1.0, 2.0, 3.0), 0)
        self.assertEqual(garch.state_of(2.0, 2.0, 3.0), 1)
        self.assertEqual(garch.state_of(3.0, 2.0, 3.0), 1)
        self.assertEqual(garch.state_of(3.1, 2.0, 3.0), 2)

    def test_handler_caches_by_last_bar(self):
        cl = dict(zip(self.ds, self.cs))
        calls = []

        def closes(t):
            calls.append(t)
            return cl, "test"
        a = garch.garch_for("simu3", 10, closes)
        b = garch.garch_for("SIMU3", 10, closes)
        self.assertFalse(a["cached"])
        self.assertTrue(b["cached"])
        self.assertEqual(a["params"], b["params"])
        nxt = (date.fromisoformat(self.ds[-1]) + timedelta(days=1)).isoformat()
        cl[nxt] = self.cs[-1] * 1.05
        c = garch.garch_for("SIMU3", 10, closes)
        self.assertFalse(c["cached"])
        self.assertEqual(c["as_of"], nxt)
        self.assertGreater(c["now"], b["now"])


if __name__ == "__main__":
    unittest.main()
