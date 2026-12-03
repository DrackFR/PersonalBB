"""Beta regression, correlation matrix and resampling (offline, synthetic series)."""

import _isolation  # noqa: F401  (must stay the first import: pins state/data dirs and PROFILE=test)

import math
import random
import unittest
from datetime import date, timedelta

from personalbb_worker.stats import aligned_returns, corr_matrix, regress, resample_last, returns


def _series(rets: list[float], start=date(2024, 1, 1), p0=100.0) -> dict[str, float]:
    out, p, d = {}, p0, start
    out[d.isoformat()] = p
    for r in rets:
        d += timedelta(days=1)
        p *= 1 + r
        out[d.isoformat()] = p
    return out


class StatsTest(unittest.TestCase):
    def test_beta_recovers_known_slope(self):
        rng = random.Random(7)
        mkt = [rng.gauss(0.0005, 0.01) for _ in range(400)]
        sec = [0.0002 + 1.5 * m + rng.gauss(0, 0.002) for m in mkt]
        xy = aligned_returns(_series(sec), _series(mkt), "D", "2000-01-01")
        r = regress(xy, 252)
        self.assertAlmostEqual(r["beta_raw"], 1.5, delta=0.03)
        self.assertAlmostEqual(r["beta_adj"], 0.67 * r["beta_raw"] + 0.33)
        self.assertGreater(r["r2"], 0.95)
        self.assertEqual(r["n"], 400)

    def test_alignment_uses_common_dates_only(self):
        a = {"2024-01-01": 10, "2024-01-02": 11, "2024-01-03": 12, "2024-01-04": 13}
        b = {"2024-01-01": 100, "2024-01-03": 110, "2024-01-04": 121}  # no 01-02 (holiday on that market)
        xy = aligned_returns(a, b, "D", "2000-01-01")
        self.assertEqual([d for d, _, _ in xy], ["2024-01-03", "2024-01-04"])
        self.assertAlmostEqual(xy[0][2], 12 / 10 - 1)   # security return spans the missing day
        self.assertAlmostEqual(xy[0][1], 110 / 100 - 1)

    def test_resample_keeps_last_close(self):
        s = {"2024-01-29": 1, "2024-01-30": 2, "2024-02-01": 3, "2024-02-02": 4}
        self.assertEqual(resample_last(s, "M"), {"2024-01-30": 2, "2024-02-02": 4})
        self.assertEqual(list(resample_last(s, "W").values()), [4])  # all in ISO week 5

    def test_too_few_points(self):
        with self.assertRaises(ValueError):
            regress([("d", 0.01, 0.02)] * 3, 252)

    def test_corr_matrix(self):
        rng = random.Random(3)
        base = [rng.gauss(0, 0.01) for _ in range(300)]
        noise = [rng.gauss(0, 0.01) for _ in range(300)]
        m = corr_matrix({"A": _series(base), "B": _series([-x for x in base]), "C": _series(noise)}, "D", "2000-01-01")
        self.assertAlmostEqual(m["matrix"][0][0], 1.0)
        self.assertAlmostEqual(m["matrix"][0][1], -1.0, places=6)
        self.assertLess(abs(m["matrix"][0][2]), 0.2)
        self.assertEqual(m["matrix"][1][0], m["matrix"][0][1])

    def test_returns(self):
        r = returns({"2024-01-01": 100, "2024-01-02": 110})
        self.assertTrue(math.isclose(r["2024-01-02"], 0.1))


if __name__ == "__main__":
    unittest.main()
