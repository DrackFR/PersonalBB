"""SDIAG statistical diagnostics (memorystats.py) on simulated series with fixed seeds — offline."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import random
import statistics
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import memorystats as ms


def _bdays(n: int, start=date(2012, 1, 2)) -> list[str]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def _levels(x: list[float], start: float = 0.0) -> list[float]:
    out = [start]
    for v in x:
        out.append(out[-1] + v)
    return out


def white(n=1500, seed=1, sd=0.01):
    rng = random.Random(seed)
    return [rng.gauss(0, sd) for _ in range(n)]


def ar1(n=1500, phi=0.5, seed=2):
    rng = random.Random(seed)
    x = [0.0]
    for _ in range(n - 1):
        x.append(phi * x[-1] + rng.gauss(0, 0.01))
    return x


def garch(n=2000, seed=3):
    rng = random.Random(seed)
    out, s2, e = [], 1e-4, 0.0
    for _ in range(n):
        s2 = 1e-6 + 0.10 * e * e + 0.88 * s2
        e = math.sqrt(s2) * rng.gauss(0, 1)
        out.append(e)
    return out


def student3(n=3000, seed=4):
    rng = random.Random(seed)
    return [rng.gauss(0, 1) / math.sqrt(sum(rng.gauss(0, 1) ** 2 for _ in range(3)) / 3) for _ in range(n)]


class MomentsTest(unittest.TestCase):
    def test_hand_computed_moments_and_jb(self):
        x = [1.0, 2.0, 3.0, 4.0, 10.0]
        n, m = 5, 4.0
        m2 = sum((v - m) ** 2 for v in x) / n        # 10
        m3 = sum((v - m) ** 3 for v in x) / n        # (−27 − 8 − 1 + 0 + 216) / 5 = 36
        m4 = sum((v - m) ** 4 for v in x) / n        # (81 + 16 + 1 + 0 + 1296) / 5 = 278.8
        self.assertEqual((m2, m3), (10.0, 36.0))
        self.assertAlmostEqual(m4, 278.8)
        g1, g2, G1, G2 = ms.skew_kurt(x)
        self.assertAlmostEqual(g1, 36 / 10 ** 1.5)                      # 1.1384200
        self.assertAlmostEqual(g2, 2.788 - 3)                            # −0.212
        self.assertAlmostEqual(G1, g1 * math.sqrt(20) / 3)
        self.assertAlmostEqual(G2, (6 * g2 + 6) * 4 / (3 * 2))
        jb = ms.jarque_bera(x)
        self.assertAlmostEqual(jb["stat"], 5 / 6 * (1.296 + 0.212 ** 2 / 4))
        self.assertAlmostEqual(jb["p"], math.exp(-jb["stat"] / 2))     # χ²(2) survival
        mo = ms.moments(x)
        self.assertAlmostEqual(mo["sd"], math.sqrt(12.5))
        self.assertAlmostEqual(mo["se"]["mean"], math.sqrt(12.5 / 5))

    def test_white_noise_is_normal_and_uncorrelated(self):
        x = white()
        r = ms.diagnose(_bdays(len(x) + 1), _levels(x, 100.0), "DIFF")
        self.assertEqual(r["n"], 1500)
        self.assertGreater(r["jarque_bera"]["p"], 0.01)
        self.assertGreater(r["dagostino"]["p"], 0.01)
        self.assertLess(abs(r["moments"]["skew"]), 3 * r["moments"]["se"]["skew"])
        self.assertGreater(r["dependence"]["ljung_box"][1]["p"], 0.05)
        self.assertGreater(r["dependence"]["mcleod_li"][1]["p"], 0.05)
        self.assertEqual(r["freq"], "D")
        self.assertIsNone(r["moments"].get("ann"))      # DIFF is not a return: no annualised mean / vol

    def test_dagostino_size_under_the_null(self):
        rng = random.Random(9)
        zs, zk, rej = [], [], 0
        for _ in range(400):
            x = [rng.gauss(0, 1) for _ in range(50)]
            d = ms.dagostino(x)
            zs.append(d["z_skew"])
            zk.append(d["z_kurt"])
            rej += d["p"] < 0.05
        # the transforms make Z(√b1) and Z(b2) ≈ N(0, 1) already at n = 50, and the omnibus test holds its size
        self.assertAlmostEqual(statistics.mean(zs), 0, delta=0.15)
        self.assertAlmostEqual(statistics.stdev(zs), 1, delta=0.12)
        self.assertAlmostEqual(statistics.mean(zk), 0, delta=0.15)
        self.assertAlmostEqual(statistics.stdev(zk), 1, delta=0.15)
        self.assertTrue(8 <= rej <= 36, rej)            # 5 % of 400 = 20
        self.assertIsNone(ms.dagostino(x[:19]))

    def test_fat_tails_rejected_and_bootstrap_se_wider(self):
        x = student3()
        r = ms.diagnose(_bdays(len(x) + 1), _levels(x), "DIFF")
        self.assertLess(r["jarque_bera"]["p"], 1e-6)
        self.assertLess(r["dagostino"]["p"], 1e-6)
        self.assertGreater(r["moments"]["kurt"], 2)
        self.assertGreater(r["moments"]["se_boot"]["kurt"], 3 * r["moments"]["se"]["kurt"])
        h = r["tails"]["hill_left"]
        self.assertEqual(h["k"], 150)                   # 5 % of n
        self.assertTrue(1.8 < h["alpha"] < 4.0, h["alpha"])   # t(3): α = 3
        self.assertIn("kurtosis_may_not_exist", r["warnings"])
        self.assertEqual(ms.hill(x, 40)["k"], 40)

    def test_tail_measures(self):
        x = [float(i) for i in range(-50, 50)]       # −50 … 49
        t = ms.var_es(x, 0.05)
        # 5 % quantile of 100 points (linear interpolation): position 4.95 → −45.05
        self.assertAlmostEqual(t["var_left"], 45.05)
        self.assertAlmostEqual(t["es_left"], -statistics.mean([-50, -49, -48, -47, -46]))
        self.assertEqual(t["n_left"], 5)
        self.assertAlmostEqual(t["var_right"], 44.05)
        z = statistics.NormalDist().inv_cdf(0.05)
        self.assertAlmostEqual(t["gauss_var_left"], -(-0.5 + z * statistics.stdev(x)))


class DependenceMemoryTest(unittest.TestCase):
    def test_ar1_autocorrelation_and_variance_ratio(self):
        x = ar1()
        r = ms.diagnose(_bdays(len(x) + 1), _levels(x), "DIFF")
        self.assertAlmostEqual(r["dependence"]["acf"][0], 0.5, delta=0.06)
        self.assertLess(r["dependence"]["ljung_box"][0]["p"], 1e-6)
        vr2 = r["memory"]["vr"][0]
        self.assertEqual(vr2["q"], 2)
        self.assertAlmostEqual(vr2["vr"], 1.5, delta=0.08)     # VR(2) = 1 + ρ₁
        self.assertGreater(vr2["z_robust"], 5)
        # short memory lifts H above the shuffle band: H > 0.5 is not long memory by itself
        self.assertGreater(r["memory"]["rs"]["h"], r["memory"]["null"]["rs"][2])

    def test_variance_ratio_by_hand(self):
        x = [0.01, -0.02, 0.015, 0.0, -0.005, 0.02, -0.01, 0.005, 0.01, -0.015, 0.0, 0.02]
        T, q = len(x), 2
        mu = sum(x) / T
        va = sum((v - mu) ** 2 for v in x) / (T - 1)
        m = q * (T - q + 1) * (1 - q / T)
        vc = sum((x[t] + x[t - 1] - 2 * mu) ** 2 for t in range(1, T)) / m
        out = ms.variance_ratio(x, (2,))
        self.assertAlmostEqual(out[0]["vr"], vc / va)
        self.assertAlmostEqual(out[0]["z"], (vc / va - 1) / math.sqrt(2 * 3 * 1 / (3 * 2 * T)))

    def test_white_noise_variance_ratio_near_one(self):
        r = ms.variance_ratio(white(3000, seed=5))
        self.assertEqual([v["q"] for v in r], [2, 4, 8, 16])
        for v in r:
            self.assertLess(abs(v["z"]), 3)
            self.assertGreater(v["p_robust"], 0.003)

    def test_garch_arch_effects_without_mean_dependence(self):
        x = garch()
        r = ms.diagnose(_bdays(len(x) + 1), _levels(x), "DIFF")
        self.assertLess(r["dependence"]["mcleod_li"][1]["p"], 1e-6)   # volatility clustering
        self.assertGreater(r["moments"]["kurt"], 0.5)
        self.assertLess(r["jarque_bera"]["p"], 1e-4)
        self.assertAlmostEqual(r["memory"]["vr"][0]["vr"], 1, delta=0.1)

    def test_hurst_white_noise_bias_and_correction(self):
        x = white(2000, seed=8)
        h = ms.hurst_rs(x)
        # classical R/S of white noise sits above 0.5 at these block sizes (small-sample bias); its iid expectation
        # explains it and the Anis–Lloyd–Peters corrected value comes back to ≈ 0.5
        self.assertTrue(0.52 < h["h_iid"] < 0.62, h["h_iid"])
        self.assertAlmostEqual(h["h_corrected"], 0.5, delta=0.07)
        self.assertAlmostEqual(ms.dfa(x)["alpha"], 0.5, delta=0.08)
        null = ms.shuffle_null(x)
        self.assertTrue(null["rs"][0] <= h["h"] <= null["rs"][2] + 0.03)
        # E[R/S](s) by the formula for s = 10: (9.5/10) · Γ(4.5)/(√π Γ(5)) · Σ √((10−i)/i)
        g = math.gamma(4.5) / (math.sqrt(math.pi) * math.gamma(5))
        self.assertAlmostEqual(ms.rs_expected(10), 0.95 * g * sum(math.sqrt((10 - i) / i) for i in range(1, 10)))

    def test_random_walk_levels_versus_returns(self):
        x = white(1500, seed=6)
        lv = _levels(x, 50.0)
        ds = _bdays(len(lv))
        lev = ms.diagnose(ds, lv, "LEVEL", kind="security")
        self.assertIn("level_nonstationary", lev["warnings"])
        self.assertIn("price_levels", lev["warnings"])
        self.assertGreater(lev["memory"]["rs"]["h"], 0.9)          # the OpenBB pitfall: "H ≈ 1" on a random walk
        self.assertGreater(lev["memory"]["dfa"]["alpha"], 1.3)
        self.assertFalse(lev["memory"]["increments"])
        diff = ms.diagnose(ds, lv, "DIFF")
        self.assertAlmostEqual(diff["memory"]["dfa"]["alpha"], 0.5, delta=0.1)
        self.assertEqual(ms.diagnose(ds, lv, "AUTO")["tr"], "DIFF")
        self.assertEqual(ms.diagnose(ds[1:], x, "AUTO")["tr"], "LEVEL")


class InputTest(unittest.TestCase):
    def test_transforms_and_errors(self):
        ds = _bdays(4)
        for got, want in zip(ms.transform(ds, [100, 110, 99, 99], "PCT")[1], [0.1, -0.1, 0.0]):
            self.assertAlmostEqual(got, want)
        self.assertAlmostEqual(ms.transform(ds, [100, 110, 99, 99], "RET")[1][0], math.log(1.1))
        with self.assertRaises(ValueError):
            ms.transform(ds, [1, -1, 2, 3], "RET")
        with self.assertRaises(ValueError):
            ms.diagnose(_bdays(20), [float(i) for i in range(20)], "DIFF")    # too short
        with self.assertRaises(ValueError):
            ms.diagnose(_bdays(60), [1.0] * 60, "LEVEL")                     # constant
        self.assertEqual(ms.detect_freq(["2024-01-31", "2024-02-29", "2024-03-31", "2024-04-30"]), "M")

    def test_handler_security_series_and_expr(self):
        x = white(800, seed=12)
        prices = [100 * math.exp(v) for v in _levels(x)]
        ds = _bdays(len(prices), start=date.today() - timedelta(days=1200))
        sec = {"kind": "security", "id": "XPTO3", "label": "XPTO3", "unit": "", "source": "test", "dates": ds,
               "values": prices, "stale": False}
        ms._cache.clear()
        with mock.patch("personalbb_worker.forecast.load_input", return_value=sec) as li:
            a = ms.h_mstats({"id": "xpto3"})
            b = ms.h_mstats({"id": "XPTO3"})
        li.assert_called_with("XPTO3", 5)
        self.assertEqual(a["tr"], "RET")
        self.assertFalse(a["cached"])
        self.assertTrue(b["cached"])
        self.assertAlmostEqual(a["moments"]["ann"]["vol"], 0.01 * math.sqrt(252), delta=0.02)
        calc_out = {"obs": [{"date": d, "value": v} for d, v in zip(ds, x)], "sources": ["SGS"], "stale": False}
        with mock.patch("personalbb_worker.calc.h_calc", return_value=calc_out) as hc:
            c = ms.h_mstats({"id": "YOY(SGS:433)", "years": "10"})
        hc.assert_called_with({"expr": "YOY(SGS:433)", "years": "10"})
        self.assertEqual(c["kind"], "expr")
        self.assertEqual(c["tr"], "LEVEL")             # AUTO on a stationary series keeps the level
        with self.assertRaises(ValueError):
            ms.h_mstats({"id": "XPTO3", "tr": "LOG"})
        with self.assertRaises(ValueError):
            ms.h_mstats({})


if __name__ == "__main__":
    unittest.main()
