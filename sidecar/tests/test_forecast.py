"""FCST: model math against hand computations / known values, tests, intervals and the handler (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import random
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import forecast as F


def _months(n, start=date(2010, 1, 1)):
    return [F._add_months(start, k).isoformat() for k in range(n)]


def _ar1(n, phi, seed, mu=0.0, sd=1.0):
    rng = random.Random(seed)
    x, out = 0.0, []
    for _ in range(n + 200):
        x = phi * x + rng.gauss(0, sd)
        out.append(mu + x)
    return out[200:]


class NumericsTest(unittest.TestCase):
    def test_nelder_mead_rosenbrock(self):
        f = lambda x: (1 - x[0]) ** 2 + 100 * (x[1] - x[0] ** 2) ** 2
        x, fx, _ = F.nelder_mead(f, [-1.2, 1.0], max_eval=4000)
        self.assertAlmostEqual(x[0], 1, places=3)
        self.assertAlmostEqual(x[1], 1, places=3)

    def test_chi2_and_adf_pvalues(self):
        self.assertAlmostEqual(F.chi2_sf(3.841459, 1), 0.05, places=5)
        self.assertAlmostEqual(F.chi2_sf(18.307038, 10), 0.05, places=5)
        self.assertAlmostEqual(F.chi2_sf(2.0, 2), math.exp(-1), places=10)
        self.assertAlmostEqual(F.adf_pvalue(-2.86), 0.05, places=2)
        self.assertAlmostEqual(F.adf_pvalue(-3.43), 0.01, places=2)

    def test_pacf_transform_roundtrip(self):
        phi = [0.5, -0.3, 0.2]
        r = F.ar_to_pacf(phi)
        self.assertIsNotNone(r)
        for a, b in zip(F.pacf_to_ar(r), phi):
            self.assertAlmostEqual(a, b, places=12)
        self.assertIsNone(F.ar_to_pacf([1.2]))


class TestsTest(unittest.TestCase):
    def test_adf_kpss_on_random_walk_and_noise(self):
        rng = random.Random(5)
        noise = [rng.gauss(0, 1) for _ in range(400)]
        walk, s = [], 0.0
        for e in noise:
            s += e
            walk.append(s)
        self.assertTrue(F.adf(noise)["unit_root_rejected"])
        self.assertFalse(F.adf(walk)["unit_root_rejected"])
        self.assertFalse(F.kpss(noise)["stationarity_rejected"])
        self.assertTrue(F.kpss(walk)["stationarity_rejected"])
        self.assertEqual(F.ndiffs(noise), 0)
        self.assertEqual(F.ndiffs(walk), 1)

    def test_seasonal_strength(self):
        y = [10 + 3 * math.sin(2 * math.pi * t / 12) + 0.05 * (t % 5) for t in range(120)]
        self.assertGreater(F.seasonal_strength(y, 12), 0.9)
        rng = random.Random(2)
        self.assertLess(F.seasonal_strength([rng.gauss(0, 1) for _ in range(120)], 12), 0.64)

    def test_ljung_box_white_noise(self):
        rng = random.Random(8)
        lb = F.ljung_box([rng.gauss(0, 1) for _ in range(500)], 20)
        self.assertGreater(lb["p"], 0.01)
        lb2 = F.ljung_box(_ar1(500, 0.7, 3), 20)
        self.assertLess(lb2["p"], 1e-6)


class ModelsTest(unittest.TestCase):
    def test_naive_drift_snaive_by_hand(self):
        y = [1.0, 2.0, 4.0, 5.0, 7.0]
        nv = F.fit_naive(y, 1, "NAIVE")
        self.assertEqual(nv["fc"](3, False)["mean"], [7.0] * 3)
        sig = math.sqrt((1 + 4 + 1 + 4) / 4)
        b = nv["fc"](2)
        self.assertAlmostEqual(b["hi95"][1] - 7.0, F.Z95 * sig * math.sqrt(2), places=12)
        dr = F.fit_naive(y, 1, "DRIFT")
        self.assertEqual(dr["fc"](2, False)["mean"], [8.5, 10.0])
        sn = F.fit_naive([1, 2, 3, 4, 5, 6, 7, 8], 4, "SNAIVE")
        self.assertEqual(sn["fc"](6, False)["mean"], [5, 6, 7, 8, 5, 6])

    def test_ses_filter_by_hand_and_optimum(self):
        y = [3.0, 5.0, 4.0, 6.0]
        sse, (l, _, _), fitted = F._ets_filter(y, 0.5, 0, 0, 1, 3.0, 0, [], None, 1, keep=True)
        self.assertEqual(fitted, [3.0, 3.0, 4.0, 4.0])          # l: 3, 4, 4, 5
        self.assertAlmostEqual(l, 5.0)
        self.assertAlmostEqual(sse, 0 + 4 + 0 + 4)
        rng = random.Random(4)
        z = [10 + rng.gauss(0, 1) + 0.02 * t for t in range(80)]
        fit = F.fit_ets(z, "SES")
        best = fit["aicc"]
        # the optimum beats a grid of α with the same free initial level
        for a in (0.05, 0.2, 0.5, 0.9):
            grid = min(F._ets_filter(z, a, 0, 0, 1, l0, 0, [], None, 1)[0] for l0 in [z[0] + d / 10 for d in range(-20, 21)])
            sse_fit = F._ets_filter(z, fit["params"]["alpha"], 0, 0, 1, fit["params"]["l0"], 0, [], None, 1)[0]
            self.assertLessEqual(sse_fit, grid + 1e-6)
        self.assertTrue(math.isfinite(best))

    def test_holt_on_a_line_is_exact(self):
        y = [5 + 2 * t for t in range(30)]
        fit = F.fit_ets(y, "HOLT")
        fc = fit["fc"](5, False)["mean"]
        for h, v in enumerate(fc, 1):
            self.assertAlmostEqual(v, 5 + 2 * (29 + h), places=4)

    def test_holt_winters_on_deterministic_seasonal(self):
        s = [3.0, -1.0, 0.5, -2.5]
        y = [20 + 0.5 * t + s[t % 4] for t in range(48)]
        for mid in ("HWA", "HWAD"):
            fit = F.fit_ets(y, mid, 4)
            fc = fit["fc"](8, False)["mean"]
            for h, v in enumerate(fc, 1):
                t = 47 + h
                self.assertAlmostEqual(v, 20 + 0.5 * t + s[t % 4], delta=0.05 if mid == "HWA" else 0.6, msg=mid)
        ym = [(20 + 0.5 * t) * (1 + s[t % 4] / 20) for t in range(48)]
        fit = F.fit_ets(ym, "HWM", 4)
        fc = fit["fc"](4, True, random.Random(1))
        for h, v in enumerate(fc["mean"], 1):
            t = 47 + h
            self.assertAlmostEqual(v, (20 + 0.5 * t) * (1 + s[t % 4] / 20), delta=0.1)
        self.assertEqual(fc["method"], "bootstrap")

    def test_ets_interval_formula_ses(self):
        rng = random.Random(1)
        y = [rng.gauss(0, 1) for _ in range(100)]
        fit = F.fit_ets(y, "SES")
        a, sig = fit["params"]["alpha"], fit["sigma"]
        b = fit["fc"](4)
        for h in range(1, 5):
            self.assertAlmostEqual(b["hi95"][h - 1] - b["mean"][h - 1], F.Z95 * sig * math.sqrt(1 + (h - 1) * a * a), places=9)

    def test_arima_recovers_ar1_and_ma1(self):
        y = _ar1(2000, 0.6, 11, mu=5.0)
        fit = F.fit_arima(y, (1, 0, 0, 0), 0, 0, 1)
        self.assertAlmostEqual(fit["params"]["ar1"], 0.6, delta=0.05)
        self.assertAlmostEqual(fit["params"]["mu"], 5.0, delta=0.2)
        rng = random.Random(3)
        e = [rng.gauss(0, 1) for _ in range(2001)]
        ma = [e[t] + 0.5 * e[t - 1] for t in range(1, 2001)]
        fit = F.fit_arima(ma, (0, 1, 0, 0), 0, 0, 1)   # order = (p, q, P, Q)
        self.assertAlmostEqual(fit["params"]["ma1"], 0.5, delta=0.06)
        auto = F.auto_arima(_ar1(600, 0.7, 4), 1, 0, 0)
        self.assertGreaterEqual(auto["order4"][0] + auto["order4"][1], 1)

    def test_arima_forecast_and_psi(self):
        y = _ar1(1500, 0.8, 2)
        fit = F.fit_arima(y, (1, 0, 0, 0), 0, 0, 1, mean=False)
        phi = fit["params"]["ar1"]
        b = fit["fc"](3)
        self.assertAlmostEqual(b["mean"][0], phi * y[-1], places=9)
        self.assertAlmostEqual(b["mean"][2], phi ** 3 * y[-1], places=9)
        var3 = fit["sigma"] ** 2 * (1 + phi ** 2 + phi ** 4)
        self.assertAlmostEqual(b["hi95"][2] - b["mean"][2], F.Z95 * math.sqrt(var3), places=9)
        # ARIMA(0,1,0) without drift = naive
        w = [sum(_ar1(300, 0.0, 9)[:k + 1]) for k in range(300)]
        rw = F.fit_arima(w, (0, 0, 0, 0), 1, 0, 1, mean=False)
        self.assertEqual(rw["fc"](4, False)["mean"], [w[-1]] * 4)

    def test_theta_formula(self):
        rng = random.Random(6)
        y = [50 + 0.3 * t + rng.gauss(0, 1) for t in range(60)]
        fit = F.fit_theta(y)
        a, b = fit["params"]["alpha"], fit["params"]["b0"]
        ses = F.fit_ets(y, "SES")
        n = len(y)
        lT = F._ets_filter(y, a, 0, 0, 1, fit["params"]["l0"], 0, [], None, 1)[1][0]
        for h, v in enumerate(fit["fc"](3, False)["mean"], 1):
            self.assertAlmostEqual(v, lT + 0.5 * b * (h - 1 + 1 / a - (1 - a) ** n / a), places=9)
        self.assertAlmostEqual(b, 0.3, delta=0.05)
        self.assertIsNotNone(ses)

    def test_interval_coverage_random_walk(self):
        """95 % one-step and 5-step naive intervals cover roughly 95 % of random-walk outcomes."""
        rng = random.Random(17)
        hits1 = hits5 = total = 0
        for k in range(150):
            y, s = [], 100.0
            for _ in range(85):
                s += rng.gauss(0, 1)
                y.append(s)
            fit = F.fit_naive(y[:80], 1, "NAIVE")
            b = fit["fc"](5)
            hits1 += b["lo95"][0] <= y[80] <= b["hi95"][0]
            hits5 += b["lo95"][4] <= y[84] <= b["hi95"][4]
            total += 1
        self.assertGreater(hits1 / total, 0.88)
        self.assertGreater(hits5 / total, 0.88)
        self.assertLess(hits1 / total, 1.0)


class RunTest(unittest.TestCase):
    def test_run_monthly_seasonal(self):
        rng = random.Random(1)
        dates = _months(144)
        vals = [100 + 0.3 * t + 5 * math.sin(2 * math.pi * t / 12) + rng.gauss(0, 0.5) for t in range(144)]
        r = F.run(dates, vals, 12)
        self.assertEqual((r["freq"], r["m"], r["h"]), ("M", 12, 12))
        self.assertEqual(r["future"][0], "2022-01-01")
        ids = {m["id"] for m in r["models"]}
        self.assertTrue({"NAIVE", "SNAIVE", "HWA", "ARIMA", "THETA", "ENS"} <= ids)
        best = next(m for m in r["models"] if m["id"] == r["best"])
        self.assertLess(best["backtest"]["mase"], 1.0)
        self.assertIn(r["best"], ("HWA", "HWAD", "HWM", "HWMD", "SEAS", "ARIMA", "ENS", "THETA"))
        for m in r["models"]:
            self.assertEqual(len(m["forecast"]), 12)
            self.assertTrue(all(a <= b <= c for a, b, c in zip(m["lo95"], m["lo80"], m["hi80"])))
        self.assertEqual(r["tests"]["D"], 1)

    def test_run_daily_prices_log(self):
        rng = random.Random(2)
        d, p, dates, vals = date(2024, 1, 1), 30.0, [], []
        while len(vals) < 300:
            if d.weekday() < 5:
                p *= math.exp(rng.gauss(0, 0.02))
                dates.append(d.isoformat())
                vals.append(p)
            d += timedelta(days=1)
        r = F.run(dates, vals, 10, log=True)
        self.assertEqual((r["freq"], r["m"]), ("D", 1))
        self.assertTrue(r["log"])
        nv = next(m for m in r["models"] if m["id"] == "NAIVE")
        self.assertAlmostEqual(nv["forecast"][0], vals[-1], places=4)
        self.assertTrue(all(x > 0 for x in nv["lo95"]))
        self.assertTrue(all(date.fromisoformat(x).weekday() < 5 for x in r["future"]))
        self.assertTrue(any("passeio aleatório" in n for n in r["notes"]))

    def test_freq_detection(self):
        self.assertEqual(F.detect_freq(_months(30)), "M")
        self.assertEqual(F.detect_freq([F._add_months(date(2000, 1, 1), 3 * k).isoformat() for k in range(30)]), "Q")
        self.assertEqual(F.detect_freq([date(2000 + k, 1, 1).isoformat() for k in range(20)]), "A")
        self.assertEqual(F.detect_freq([(date(2020, 1, 6) + timedelta(days=7 * k)).isoformat() for k in range(30)]), "W")

    def test_handler_series_and_cache(self):
        rng = random.Random(3)
        dates = _months(120)
        obs = [{"date": d, "value": 0.4 + 0.2 * math.sin(2 * math.pi * k / 12) + rng.gauss(0, 0.1)} for k, d in enumerate(dates)]
        s = {"id": "SGS:433", "label": "IPCA", "unit": "%", "freq": "M", "obs": obs, "source": "BCB"}
        F._cache.clear()
        with mock.patch("personalbb_worker.app._series", return_value=s) as m:
            r = F.h_fcst({"id": "SGS:433", "h": "6"})
            r2 = F.h_fcst({"id": "sgs%3A433", "h": "6"})
        self.assertEqual(m.call_count, 2)
        self.assertIs(r, r2)                                # second call served from the cache
        self.assertEqual(r["label"], "IPCA")
        self.assertFalse(r["log"])                           # series: no log by default (and IPCA has ≤ 0 months)
        self.assertEqual(r["h"], 6)
        with self.assertRaises(ValueError):
            F.h_fcst({})


if __name__ == "__main__":
    unittest.main()
