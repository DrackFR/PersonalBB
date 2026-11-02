"""PAIR: OLS hedge ratio, ADF with AIC lag selection, Engle–Granger with MacKinnon critical values / p-values, half-life,
z-score back-test (no look-ahead, fees) and the scanner (offline, simulated series)."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import random
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import corrmap, pairs


def rw(rng, n, s=0.01, x0=0.0):
    x = [x0]
    for _ in range(n - 1):
        x.append(x[-1] + rng.gauss(0, s))
    return x


def ar1(rng, n, phi, s):
    e = [0.0]
    for _ in range(n - 1):
        e.append(phi * e[-1] + rng.gauss(0, s))
    return e


def business_days(n, start):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def coint_pair(seed=1, n=900, beta=1.3, phi=0.9, s=0.01):
    rng = random.Random(seed)
    lb = rw(rng, n, 0.012, math.log(30))
    e = ar1(rng, n, phi, s)
    la = [0.2 + beta * x + u for x, u in zip(lb, e)]
    return [math.exp(v) for v in la], [math.exp(v) for v in lb]


class PValueTest(unittest.TestCase):
    def test_pvalues_at_asymptotic_critical_values(self):
        for N in (1, 2):
            for (t0, _, _), p in zip(pairs.CRIT_C[N], (0.01, 0.05, 0.10)):
                self.assertAlmostEqual(pairs.mackinnon_p(t0, N), p, delta=0.0025 if p > 0.01 else 0.0008)

    def test_pvalue_surface_continuous_and_monotone(self):
        for N in (1, 2):
            star = pairs.P_C[N][0]
            self.assertAlmostEqual(pairs.mackinnon_p(star - 1e-9, N), pairs.mackinnon_p(star + 1e-9, N), delta=0.002)
            xs = [-6 + 0.05 * i for i in range(130)]
            ps = [pairs.mackinnon_p(x, N) for x in xs]
            self.assertTrue(all(a <= b + 1e-12 for a, b in zip(ps, ps[1:])))
        self.assertEqual(pairs.mackinnon_p(-30, 2), 0.0)
        self.assertEqual(pairs.mackinnon_p(3, 2), 1.0)

    def test_finite_sample_critical_values(self):
        c = pairs.mackinnon_crit(2, 500)
        self.assertAlmostEqual(c["5%"], -3.33613 - 6.1101 / 500 - 6.823 / 500 ** 2, places=12)
        self.assertLess(c["1%"], c["5%"])
        self.assertLess(c["5%"], c["10%"])


class AdfTest(unittest.TestCase):
    def test_lag0_matches_closed_form(self):
        rng = random.Random(3)
        x = ar1(rng, 400, 0.95, 1.0)
        res = pairs.adf(x, constant=False, maxlag=0)
        y = [b - a for a, b in zip(x, x[1:])]
        z = x[:-1]
        g = sum(a * b for a, b in zip(z, y)) / sum(a * a for a in z)
        ssr = sum((b - g * a) ** 2 for a, b in zip(z, y))
        se = math.sqrt(ssr / (len(y) - 1) / sum(a * a for a in z))
        self.assertAlmostEqual(res["stat"], g / se, places=9)
        self.assertEqual(res["lag"], 0)

    def test_aic_picks_the_true_ar_order(self):
        rng = random.Random(5)
        # Δx follows AR(2): the ADF regression needs 2 lagged differences
        dx = [0.0, 0.0]
        for _ in range(3000):
            dx.append(0.5 * dx[-1] - 0.3 * dx[-2] + rng.gauss(0, 1))
        x = [0.0]
        for v in dx:
            x.append(0.98 * x[-1] + v)   # mildly stationary level
        self.assertIn(pairs.adf(x)["lag"], (2, 3))

    def test_stationary_vs_random_walk(self):
        rng = random.Random(9)
        st = pairs.adf([5 + v for v in ar1(rng, 1000, 0.8, 1.0)], constant=True)
        self.assertLess(st["stat"], pairs.mackinnon_crit(1, 999)["1%"])
        walk = pairs.adf(rw(rng, 1000, 1.0), constant=True)
        self.assertGreater(pairs.mackinnon_p(walk["stat"], 1), 0.05)


class EngleGrangerTest(unittest.TestCase):
    def test_cointegrated_pair(self):
        pa, pb = coint_pair()
        eg = pairs.engle_granger([math.log(v) for v in pa], [math.log(v) for v in pb])
        self.assertLess(eg["pvalue"], 0.01)
        self.assertAlmostEqual(eg["beta"], 1.3, delta=0.08)
        self.assertLess(eg["stat"], eg["crit"]["1%"])

    def test_size_under_the_null(self):
        rng = random.Random(21)
        rej = sum(1 for _ in range(150) if pairs.engle_granger(rw(rng, 400), rw(rng, 400))["pvalue"] < 0.05)
        self.assertGreater(rej / 150, 0.005)
        self.assertLess(rej / 150, 0.13)

    def test_scan_size_under_the_null_with_both_directions(self):
        # the raw minimum over the two directions rejects ~8% of unrelated pairs; the scan's adjusted p stays ≤ ~5%
        rng = random.Random(5)
        base = date(2020, 1, 1)
        ds = [(base + timedelta(days=i)).isoformat() for i in range(300)]
        raw = adj = 0
        for _ in range(120):
            a = dict(zip(ds, [math.exp(v) for v in rw(rng, 300, 0.01, 3)]))
            b = dict(zip(ds, [math.exp(v) for v in rw(rng, 300, 0.01, 3)]))
            r = pairs.scan_pair(a, b, "2000-01-01")
            raw += r["pvalue_raw"] < 0.05
            adj += r["pvalue"] < 0.05
        self.assertLessEqual(adj, raw)
        self.assertLess(adj / 120, 0.09)

    def test_half_life(self):
        rng = random.Random(2)
        hl = pairs.half_life(ar1(rng, 6000, 0.95, 1.0))
        self.assertAlmostEqual(hl["half_life"], math.log(2) / -math.log(0.95), delta=2.0)
        self.assertIsNone(pairs.half_life([float(i) for i in range(200)])["half_life"])   # explosive / trending

    def test_rolling_beta_matches_window_ols(self):
        rng = random.Random(4)
        x = rw(rng, 300)
        y = [2 * a + rng.gauss(0, 0.002) for a in x]
        rb = pairs.rolling_beta(x, y, 60)
        self.assertIsNone(rb[58])
        ref = pairs.linreg(x[100:160], y[100:160])["beta"]
        self.assertAlmostEqual(rb[159], ref, places=8)


class SimulateTest(unittest.TestCase):
    def test_entries_exits_and_timing(self):
        dates = [f"d{i:02d}" for i in range(8)]
        z = [0.0, 2.5, 1.0, 0.3, -2.4, -1.0, -0.2, 0.0]
        ra = [0.0, 0.01, 0.02, -0.01, 0.0, 0.03, 0.01, 0.05]
        rb = [0.0] * 8
        sim = pairs.simulate(dates, z, ra, rb, 0.0, 2.0, 0.5, 0.0)
        # short opened at close 1 earns days 2 and 3 (−A), closed at close 3; long opened at 4 earns 5 and 6
        self.assertEqual(sim["pos"], [0, -1, -1, 0, 1, 1, 0])
        self.assertAlmostEqual(sim["rets"][1], -0.02)
        self.assertAlmostEqual(sim["rets"][4], 0.03)
        self.assertEqual(sim["rets"][6], 0.0)       # day 7's +5% is after the exit
        t1, t2 = sim["trades"]
        self.assertEqual((t1["entry"], t1["exit"], t1["side"], t1["days"]), ("d01", "d03", "short", 2))
        self.assertAlmostEqual(t1["ret"], (1 - 0.02) * (1 + 0.01) - 1)
        self.assertEqual((t2["side"], t2["days"]), ("long", 2))

    def test_fees_and_forced_close(self):
        dates = [f"d{i}" for i in range(5)]
        z = [-3.0, -2.5, -2.2, -2.1, -2.0]
        ra = [0.0, 0.01, 0.01, 0.01, 0.01]
        sim = pairs.simulate(dates, z, ra, [0.0] * 5, 1.0, 2.0, 0.5, 10.0)
        self.assertEqual(len(sim["trades"]), 1)
        tr = sim["trades"][0]
        self.assertTrue(tr["forced"])
        self.assertEqual(tr["exit"], "d4")
        eq = 1.0
        for r in sim["rets"]:
            eq *= 1 + r
        self.assertAlmostEqual(tr["ret"], eq - 1, places=12)   # the only trade: its return is the whole equity
        self.assertAlmostEqual(eq, (1 + 0.005 - 0.001) ** 2 * (1 + 0.005) ** 2, places=12)   # 10 bps in and out

    def test_analyse_splits_and_no_oos_lookahead(self):
        pa, pb = coint_pair(seed=7, n=1000)
        dates = business_days(1000, date(2020, 1, 1))
        res = pairs.analyse(dates, pa, pb, split=0.7)
        self.assertEqual(res["split_index"], 700)
        self.assertTrue(res["eg"]["cointegrated_5"])
        self.assertLess(res["oos_adf"]["pvalue"], 0.05)
        self.assertGreater(res["backtest"]["is"]["metrics"]["trades"], 0)
        self.assertIn("oos", res["backtest"])
        self.assertEqual(len(res["z"]), 1000)
        # changing out-of-sample prices does not move the hedge ratio or the in-sample results
        pa2 = pa[:700] + [v * 1.2 for v in pa[700:]]
        res2 = pairs.analyse(dates, pa2, pb, split=0.7)
        self.assertEqual(res["beta"], res2["beta"])
        self.assertEqual(res["backtest"]["is"]["metrics"], res2["backtest"]["is"]["metrics"])
        self.assertEqual(res["z"][:700], res2["z"][:700])
        with self.assertRaises(ValueError):
            pairs.analyse(dates[:50], pa[:50], pb[:50])


class ScanAndHandlerTest(unittest.TestCase):
    def setUp(self):
        n = 800
        self.dates = business_days(n, date.today() - timedelta(days=round(n * 7 / 5)))
        pa, pb = coint_pair(seed=3, n=n, beta=0.9)
        rng = random.Random(8)
        self.series = {"AAAA3": dict(zip(self.dates, pa)), "BBBB4": dict(zip(self.dates, pb))}
        for t in ("CCCC3", "DDDD3", "EEEE3"):
            self.series[t] = dict(zip(self.dates, [math.exp(v) for v in rw(rng, n, 0.015, math.log(20))]))

    def load(self, tickers, fn=None, workers=4):
        return ({t: self.series[t] for t in tickers if t in self.series},
                {t: "sem preços" for t in tickers if t not in self.series}, {t: "TEST" for t in tickers})

    def test_scan_ranks_the_cointegrated_pair_first(self):
        with mock.patch.object(corrmap, "load_closes", self.load):
            res = pairs.h_pair_scan({"tickers": "AAAA3,BBBB4,CCCC3,DDDD3,EEEE3,ZZZZ3"})
        self.assertEqual(res["tested"], 10)
        top = res["pairs"][0]
        self.assertEqual({top["a"], top["b"]}, {"AAAA3", "BBBB4"})
        self.assertLess(top["pvalue"], 0.01)
        for r in res["pairs"]:   # both directions tried: Bonferroni over the two
            self.assertAlmostEqual(r["pvalue"], min(1.0, 2 * r["pvalue_raw"]))
        self.assertEqual(res["errors"], {"ZZZZ3": "sem preços"})
        self.assertEqual([p["rank"] for p in res["pairs"]], list(range(1, len(res["pairs"]) + 1)))
        with mock.patch.object(corrmap, "load_closes", self.load):
            self.assertTrue(pairs.h_pair_scan({"tickers": "AAAA3,BBBB4,CCCC3,DDDD3,EEEE3,ZZZZ3"})["cached"])

    def test_pair_handler(self):
        with mock.patch.object(corrmap, "load_closes", self.load):
            res = pairs.h_pair({"a": "aaaa3", "b": "BBBB4", "years": "3", "entry": "2", "exit": "0.5"})
            self.assertEqual((res["a"], res["b"]), ("AAAA3", "BBBB4"))
            self.assertAlmostEqual(res["beta"], 0.9, delta=0.1)
            for q in ({"a": "AAAA3", "b": "AAAA3"}, {"a": "AAAA3"}, {"a": "AAAA3", "b": "BBBB4", "exit": "2", "entry": "1"},
                      {"a": "AAAA3", "b": "BBBB4", "split": "10"}):
                with self.assertRaises(ValueError):
                    pairs.h_pair(q)
            with self.assertRaises(LookupError):
                pairs.h_pair({"a": "AAAA3", "b": "ZZZZ3"})
        with self.assertRaises(ValueError):
            pairs.h_pair_scan({"tickers": ",".join(f"T{i:03d}A3" for i in range(16))})


if __name__ == "__main__":
    unittest.main()
