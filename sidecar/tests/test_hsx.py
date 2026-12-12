"""HSN / HSP / SGP: rebasing, percentage and log spreads, OLS / TLS hedge ratio and z-score by hand, half-life on a
simulated AR(1), date alignment and parameter validation (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import random
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import hsx


def days(n):
    return [(date.today() - timedelta(days=n - 1 - i)).isoformat() for i in range(n)]


def ar1(n, phi, s, seed):
    rng, e = random.Random(seed), [0.0]
    for _ in range(n - 1):
        e.append(phi * e[-1] + rng.gauss(0, s))
    return e


def pair(n=800, beta=1.4, phi=0.9, seed=3):
    rng, lb = random.Random(seed), [math.log(30)]
    for _ in range(n - 1):
        lb.append(lb[-1] + rng.gauss(0, 0.012))
    la = [0.3 + beta * x + u for x, u in zip(lb, ar1(n, phi, 0.008, seed + 1))]
    return [math.exp(v) for v in la], [math.exp(v) for v in lb]


class PureTest(unittest.TestCase):
    def test_rebase_and_norm_spread(self):
        r = hsx.norm_spread([20, 22, 18], [50, 50, 60])
        self.assertEqual([round(x, 6) for x in r["a_norm"]], [100, 110, 90])
        self.assertEqual([round(x, 6) for x in r["b_norm"]], [100, 100, 120])
        self.assertEqual([round(x, 6) for x in r["spread"]], [0, 10, -30])

    def test_pct_and_log_spread(self):
        r = hsx.pct_spread([11, 9], [10, 12])
        self.assertAlmostEqual(r["pct"][0], 10)
        self.assertAlmostEqual(r["pct"][1], -25)
        self.assertAlmostEqual(r["log_ratio"][0], math.log(1.1))
        self.assertAlmostEqual(r["log_ratio"][1], math.log(0.75))

    def test_ols_and_tls_by_hand(self):
        x, y = [1.0, 2.0, 3.0, 4.0], [2.0, 3.0, 5.0, 8.0]  # Sxx = 5, Sxy = 10, Syy = 21
        ols = hsx.hedge(y, x, "ols")
        self.assertAlmostEqual(ols["beta"], 2.0)
        self.assertAlmostEqual(ols["alpha"], -0.5)
        for got, want in zip(ols["spread"], [0.5, -0.5, -0.5, 0.5]):
            self.assertAlmostEqual(got, want)
        tls = hsx.hedge(y, x, "tls")
        self.assertAlmostEqual(tls["beta"], (16 + math.sqrt(256 + 400)) / 20)
        self.assertAlmostEqual(tls["alpha"], 4.5 - tls["beta"] * 2.5)

    def test_rolling_z_by_hand(self):
        r = hsx.rolling_bands([1.0, 2.0, 3.0, 7.0], 3)
        self.assertEqual(r["z"][:2], [None, None])
        self.assertAlmostEqual(r["mean"][2], 2.0)
        self.assertAlmostEqual(r["sd"][2], 1.0)
        self.assertAlmostEqual(r["z"][2], 1.0)
        self.assertAlmostEqual(r["z"][3], (7 - 4) / math.sqrt(7))
        self.assertIsNone(hsx.rolling_bands([5.0] * 5, 3)["z"][-1])

    def test_half_life_of_known_ar1(self):
        phi = 0.9
        hl = hsx.half_life(ar1(20000, phi, 1.0, 7))["half_life"]
        self.assertAlmostEqual(hl, -math.log(2) / math.log(phi), delta=0.6)
        self.assertIsNone(hsx.half_life([1.01 ** i for i in range(100)])["half_life"])

    def test_stat_spread(self):
        pa, pb = pair()
        r = hsx.stat_spread(pa, pb, 60, "ols")
        self.assertAlmostEqual(r["beta"], 1.4, delta=0.08)
        self.assertLess(r["adf"]["stat"], r["adf"]["crit"]["1%"])
        self.assertAlmostEqual(r["adf"]["beta_ols"], r["beta"])
        self.assertTrue(3 < r["half_life"] < 12)
        self.assertEqual(r["z_now"], r["z"][-1])
        self.assertEqual(r["roll_corr"][:60], [None] * 60)
        self.assertIsNotNone(r["roll_corr"][60])
        self.assertEqual(len(r["spread"]), len(pa))
        with self.assertRaises(ValueError):
            hsx.stat_spread(pa[:40], pb[:40])
        with self.assertRaises(ValueError):
            hsx.stat_spread(pa[:100], pb[:100], window=200)


class AlignAndParamsTest(unittest.TestCase):
    def test_align_counts_dropped(self):
        a = {"2026-01-01": 1, "2026-01-02": 2, "2026-01-05": 3, "2026-01-06": 0}
        b = {"2026-01-02": 5, "2026-01-05": 6, "2026-01-06": 7, "2026-01-07": 8, "2025-12-30": 4}
        ds, pa, pb, dropped = hsx.align(a, b, "2026-01-01")
        self.assertEqual(ds, ["2026-01-02", "2026-01-05"])
        self.assertEqual((pa, pb), ([2, 3], [5, 6]))
        self.assertEqual(dropped, {"a_only": 1, "b_only": 2, "total": 3})

    def test_params(self):
        self.assertEqual(hsx.params({}), {"mode": "norm", "period": "1Y", "hedge": "ols", "window": 60, "start": ""})
        self.assertEqual(hsx.params({"mode": "stat"})["period"], "2Y")
        for bad in ({"mode": "x"}, {"period": "7Y"}, {"hedge": "pca"}, {"window": "5"}, {"window": "abc"},
                    {"start": "2026-13-01"}, {"start": "20260101"}):
            with self.assertRaises(ValueError, msg=bad):
                hsx.params(bad)


class HandlerTest(unittest.TestCase):
    def test_handler_start_and_errors(self):
        ds = days(30)
        closes = {"AAA3": {d: 10.0 + i for i, d in enumerate(ds)}, "BBB3": {d: 20.0 for d in ds[:-1]}}
        fake = lambda tickers: ({t: closes[t] for t in tickers if t in closes}, {}, {t: "x" for t in tickers})
        with mock.patch.object(hsx, "load_series", fake):
            r = hsx.h_hsx({"mode": "norm", "start": ds[10]}, "aaa3", "bbb3")
            self.assertEqual(r["dates"][0], ds[10])
            self.assertEqual(r["a_norm"][0], 100)
            self.assertEqual(r["dropped"]["total"], 1)
            self.assertEqual(r["n"], 19)
            with self.assertRaises(ValueError):
                hsx.h_hsx({}, "AAA3", "AAA3")
            with self.assertRaises(LookupError):
                hsx.h_hsx({}, "AAA3", "ZZZ3")
            with self.assertRaises(ValueError):
                hsx.h_hsx({"start": "2999-01-01"}, "AAA3", "BBB3")


if __name__ == "__main__":
    unittest.main()
