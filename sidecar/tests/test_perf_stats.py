"""PERF Statistics page: /api/perf/stats on a mocked TWR curve, Monte Carlo and histogram (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import random
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import performance as P


def _curve(n, seed, mu=0.0005, sd=0.01):
    rng = random.Random(seed)
    v, out = 1.0, [1.0]
    for _ in range(n - 1):
        v *= 1 + rng.gauss(mu, sd)
        out.append(v)
    return out


class PerfStatsTest(unittest.TestCase):
    def _base(self, n=400, bench=True):
        d, dates = date(2025, 1, 2), []
        while len(dates) < n:
            if d.weekday() < 5:
                dates.append(d.isoformat())
            d += timedelta(days=1)
        port, b = _curve(n, 1), _curve(n, 2, 0.0003, 0.012)
        cdi = [1.0004 ** i for i in range(n)]
        return {"dates": dates, "port": port, "cdi": cdi, "bench": b if bench else [None] * n, "bench_id": "^BVSP",
                "bench_label": "Ibovespa", "period": "ALL", "mode": "carteira", "excluded": [], "errors": {},
                "metrics": {"bench": (b[-1] - 1) if bench else None}}

    def test_route_registered(self):
        self.assertIn((r"^/api/perf/stats$", P.h_perf_stats), P.ROUTES_GET)

    def test_stats_with_benchmark(self):
        with mock.patch.object(P, "h_perf", return_value=self._base()):
            r = P.h_perf_stats({"period": "ALL", "sims": "300", "horizon": "60"})
        s = r["summary"]["port"]
        self.assertAlmostEqual(s["total"], r["port"][-1] - 1)
        self.assertIn("beta", s)
        self.assertIsNotNone(r["summary"]["bench"]["sharpe"])
        self.assertEqual(r["rolling"]["window"], 126)
        self.assertEqual(len(r["rolling"]["dates"]), len(r["rolling"]["beta"]))
        self.assertLessEqual(len(r["drawdowns"]), 10)
        self.assertTrue(all(x["depth"] <= 0 for x in r["drawdowns"]))
        self.assertEqual(sum(r["hist"]["counts"]), 399)
        self.assertEqual(len(r["hist"]["bench"]), 40)
        mc = r["montecarlo"]
        self.assertEqual((mc["horizon"], mc["sims"]), (60, 300))
        self.assertEqual(mc["steps"][-1], 60)
        for a, b in zip(mc["p05"], mc["p95"]):
            self.assertLessEqual(a, b)
        self.assertTrue(0 <= mc["prob_loss"] <= 1)
        self.assertEqual(r["monthly"][0]["year"], 2025)

    def test_stats_without_benchmark_and_empty(self):
        with mock.patch.object(P, "h_perf", return_value=self._base(200, bench=False)):
            r = P.h_perf_stats({})
        self.assertIsNone(r["summary"]["bench"])
        self.assertIsNone(r["rolling"]["beta"])
        self.assertEqual(r["rolling"]["window"], 63)
        with mock.patch.object(P, "h_perf", return_value={"empty": True}):
            self.assertTrue(P.h_perf_stats({})["empty"])

    def test_monte_carlo_deterministic_and_constant(self):
        a = P.monte_carlo([0.01, -0.005, 0.002] * 10, 20, 200, seed=3)
        b = P.monte_carlo([0.01, -0.005, 0.002] * 10, 20, 200, seed=3)
        self.assertEqual(a["p50"], b["p50"])
        c = P.monte_carlo([0.001] * 30, 10, 100)
        self.assertAlmostEqual(c["terminal"]["p50"], 1.001 ** 10 - 1)
        self.assertEqual(c["prob_loss"], 0)
        self.assertEqual(c["max_drawdown"]["p01"], 0)

    def test_histogram(self):
        h = P.histogram([0.05, 0.15, 0.25, 0.35, 1.0], 4, 0.0, 0.4)
        self.assertEqual(h["counts"], [1, 1, 1, 2])           # 1.0 folds into the last bin
        self.assertEqual(len(h["edges"]), 5)


if __name__ == "__main__":
    unittest.main()
