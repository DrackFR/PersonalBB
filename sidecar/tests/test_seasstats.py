"""SEAS significance: month/weekday returns, t and Welch p-values against known values, Holm/Bonferroni, the
bootstrap CI, ANOVA F and the handler on a constructed series with a planted January effect (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import random
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import seasstats as S


def _series(years=20, jan=0.0, monday=0.0, seed=1, end=date(2025, 12, 31)):
    """Business-day closes: noise, plus a fixed daily drift through January (jan) and on Mondays (monday)."""
    rng = random.Random(seed)
    d = date(end.year - years + 1, 1, 1) - timedelta(days=5)
    p, out = 100.0, {}
    while d <= end:
        if d.weekday() < 5:
            r = rng.gauss(0, 0.01) + (jan if d.month == 1 else 0.0) + (monday if d.weekday() == 0 else 0.0)
            p *= 1 + r
            out[d.isoformat()] = p
        d += timedelta(days=1)
    return out


class PureTest(unittest.TestCase):
    def test_monthly_returns_skip_running_month_and_gaps(self):
        c = {"2024-01-31": 100.0, "2024-02-29": 110.0, "2024-03-28": 99.0, "2024-05-31": 120.0, "2024-06-10": 130.0}
        r = S.monthly_returns(c, today="2024-06-15")
        self.assertEqual([m for m, _ in r], ["2024-02", "2024-03"])    # April missing: May dropped; June running
        self.assertAlmostEqual(r[0][1], 0.10)

    def test_daily_returns_weekday_of_later_session(self):
        c = {"2024-01-05": 100.0, "2024-01-08": 101.0, "2024-01-09": 100.0}   # Fri, Mon, Tue
        r = S.daily_returns(c)
        self.assertEqual([wd for _, wd, _ in r], [0, 1])
        self.assertAlmostEqual(r[0][2], 0.01)

    def test_p_values_known(self):
        self.assertAlmostEqual(S.p_t(2.0, 10), 0.07339, places=4)       # Student t, two-sided
        self.assertAlmostEqual(S.p_t(1.96, 1e6), 0.05, places=3)
        self.assertAlmostEqual(S.p_f(3.0, 2, 20), 0.07255, places=4)     # F(2, 20) upper tail
        self.assertEqual(S.p_f(0.0, 2, 20), 1.0)

    def test_holm_and_bonferroni(self):
        ps = [0.01, 0.04, 0.03, None, 0.20]
        self.assertEqual(S.bonferroni(ps), [0.04, 0.16, 0.12, None, 0.8])
        h = S.holm(ps)
        self.assertAlmostEqual(h[0], 0.04)       # 4 × 0.01
        self.assertAlmostEqual(h[2], 0.09)       # 3 × 0.03
        self.assertAlmostEqual(h[1], 0.09)       # max(2 × 0.04, previous)
        self.assertAlmostEqual(h[4], 0.20)
        self.assertIsNone(h[3])

    def test_bootstrap_ci_deterministic_and_covers_mean(self):
        xs = [0.01 * math.sin(i) + 0.002 for i in range(40)]
        a = S.bootstrap_ci(xs, 1000, 7)
        self.assertEqual(a, S.bootstrap_ci(xs, 1000, 7))
        m = sum(xs) / len(xs)
        self.assertLess(a[0], m)
        self.assertGreater(a[1], m)
        self.assertEqual(S.bootstrap_ci([0.1, 0.2], 100, 1), (None, None))

    def test_welch_vs_others_and_anova(self):
        rng = random.Random(3)
        groups = [[rng.gauss(0.05 if k == 0 else 0.0, 0.02) for _ in range(25)] for k in range(12)]
        g = S.group_stats(groups, 300)
        r0 = g["rows"][0]
        self.assertTrue(r0["sig"])
        self.assertTrue(r0["sig_vs"])
        self.assertGreater(r0["diff_vs"], 0.03)
        self.assertLess(g["anova"]["p"], 1e-6)
        self.assertEqual(sum(r["sig"] for r in g["rows"][1:]), 0)


class HandlerTest(unittest.TestCase):
    def test_planted_january_effect(self):
        closes = _series(jan=0.004)              # ≈ +8% each January, noise σ ≈ 4.5% a month
        bars = [{"date": d, "close": c} for d, c in sorted(closes.items())]
        with mock.patch.object(S, "_closes", return_value=(closes, {"bars": bars, "sources": ["test"], "security": {"name": "X"}})):
            r = S.h_seas_sig({"years": "20"}, "test3")
        self.assertEqual(r["ticker"], "TEST3")
        jan = r["months"][0]
        self.assertEqual((jan["pt"], jan["en"]), ("Jan", "Jan"))
        self.assertTrue(jan["sig"])
        self.assertTrue(jan["sig_vs"])
        self.assertEqual(jan["n"], 20)
        self.assertGreater(jan["ci_lo"], 0)
        self.assertLessEqual(sum(m["sig"] for m in r["months"][1:]), 1)     # at most one chance hit elsewhere
        self.assertEqual(len(r["weekdays"]), 5)
        self.assertGreater(r["n_days"], 4000)
        self.assertIn("Holm", r["method"]["pt"])

    def test_no_effect_no_flags(self):
        closes = _series(seed=9)
        with mock.patch.object(S, "_closes", return_value=(closes, {"bars": [], "sources": ["test"]})):
            r = S.h_seas_sig({}, "NOISE3")
        self.assertEqual(sum(m["sig"] for m in r["months"]), 0)
        self.assertEqual(sum(d["sig"] for d in r["weekdays"]), 0)

    def test_bad_years_and_short_history(self):
        with self.assertRaises(ValueError):
            S.h_seas_sig({"years": "2"}, "X")
        with mock.patch.object(S, "_closes", return_value=({"2024-01-02": 1.0}, {})):
            with self.assertRaises(LookupError):
                S.h_seas_sig({}, "X")


if __name__ == "__main__":
    unittest.main()
