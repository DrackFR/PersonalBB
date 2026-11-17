"""perfstats: QuantStats-equivalent metrics on hand-checkable curves."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import unittest
from datetime import date, timedelta

from personalbb_worker import perfstats


def _dates(n, start=date(2024, 1, 1)):
    return [(start + timedelta(days=i)).isoformat() for i in range(n)]


class SummaryTest(unittest.TestCase):
    def test_constant_growth(self):
        v = [100 * 1.001 ** i for i in range(366)]
        s = perfstats.summary(_dates(366), v, periods=365)
        self.assertAlmostEqual(s["total"], 1.001 ** 365 - 1)
        self.assertAlmostEqual(s["cagr"], (1.001 ** 365) ** (365.25 / 365) - 1, places=6)
        self.assertEqual(s["max_drawdown"], 0.0)
        self.assertIsNone(s["sortino"])  # no down periods
        self.assertIsNone(s["omega"])
        self.assertEqual(s["win_rate"], 1.0)

    def test_drawdown_episode_and_ratios(self):
        v = [100, 110, 99, 88, 121, 120, 132]
        d = _dates(len(v))
        s = perfstats.summary(d, v)
        self.assertAlmostEqual(s["max_drawdown"], 88 / 110 - 1)
        eps = perfstats.drawdowns(d, v)
        self.assertEqual(eps[0]["start"], d[1])
        self.assertEqual(eps[0]["trough"], d[3])
        self.assertEqual(eps[0]["end"], d[4])
        self.assertEqual(eps[1]["end"], d[6])  # 121 -> 120 -> 132
        r = [b / a - 1 for a, b in zip(v, v[1:])]
        self.assertAlmostEqual(s["omega"], sum(x for x in r if x > 0) / -sum(x for x in r if x < 0))
        self.assertAlmostEqual(s["calmar"], s["cagr"] / abs(s["max_drawdown"]))

    def test_benchmark_beta_one_and_captures(self):
        v = [100, 101, 99, 102, 104, 103, 105]
        s = perfstats.summary(_dates(len(v)), v, bench=list(v))
        self.assertAlmostEqual(s["beta"], 1.0)
        self.assertAlmostEqual(s["correlation"], 1.0)
        self.assertAlmostEqual(s["up_capture"], 1.0)
        self.assertAlmostEqual(s["down_capture"], 1.0)
        self.assertIsNone(s["information_ratio"])  # zero tracking error
        lev = [100] + [100 * (1 + 2 * (b / a - 1)) for a, b in zip(v, v[1:])]
        lev = [100]
        for a, b in zip(v, v[1:]):
            lev.append(lev[-1] * (1 + 2 * (b / a - 1)))
        self.assertAlmostEqual(perfstats.summary(_dates(len(v)), lev, bench=v)["beta"], 2.0)

    def test_rf_and_missing_bench(self):
        v = [100, 102, 101, 103]
        rf = [1.0, 1.001, 1.002, 1.003]
        s = perfstats.summary(_dates(4), v, rf_index=rf, bench=[None, 1, 1.01, None])
        self.assertNotIn("beta", s)  # fewer than 3 benchmark pairs
        self.assertIsNotNone(s["sharpe"])
        self.assertEqual(perfstats.summary(["2024-01-01"], [1.0]), {"error": "série curta demais / series too short"})

    def test_monthly_and_rolling(self):
        d = _dates(400)
        v = [100 * (1 + 0.0005 * i + 0.01 * math.sin(i / 7)) for i in range(400)]
        rows = perfstats.monthly(d, v)
        self.assertEqual(rows[0]["year"], 2024)
        self.assertEqual(len(rows[0]["months"]), 12)
        jan = v[30] / v[0] - 1
        self.assertAlmostEqual(rows[0]["months"][0], jan)
        ro = perfstats.rolling(d, v, window=60, bench=v)
        self.assertEqual(len(ro["dates"]), len(v) - 60)
        self.assertAlmostEqual(ro["beta"][-1], 1.0)


if __name__ == "__main__":
    unittest.main()
