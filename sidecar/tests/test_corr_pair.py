"""CORR pair view (two securities): ρ + Fisher CI, β, rolling ρ, alignment, guards (offline, synthetic series)."""

from _isolation import TMP  # noqa: F401  (isolate state before importing the worker)

import calendar
import math
import random
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import stats_api
from personalbb_worker.stats_api import corr_pair, fisher_ci, ols, pearson, rolling_corr

SINCE = "2000-01-01"


def _levels(log_rets: list[float], start=date(2024, 1, 1), p0=100.0, skip_weekends=False) -> dict[str, float]:
    out, p, d = {start.isoformat(): p0}, p0, start
    for r in log_rets:
        d += timedelta(days=1)
        while skip_weekends and d.weekday() >= 5:
            d += timedelta(days=1)
        p *= math.exp(r)
        out[d.isoformat()] = p
    return out


class PairMathTest(unittest.TestCase):
    def test_perfect_correlation_is_one(self):
        rng = random.Random(1)
        x = [rng.gauss(0, 0.01) for _ in range(300)]
        res = corr_pair(_levels([2 * v for v in x]), _levels(x), "D", SINCE, 63)
        self.assertAlmostEqual(res["corr"], 1.0, places=9)
        self.assertEqual(res["ci95"], [1.0, 1.0])
        self.assertAlmostEqual(res["beta"], 2.0, places=9)
        self.assertAlmostEqual(res["r2"], 1.0, places=9)
        self.assertIsNone(res["t_beta"])  # zero residuals: t undefined, not inf (JSON-safe)

    def test_negative_correlation(self):
        rng = random.Random(2)
        x = [rng.gauss(0, 0.01) for _ in range(200)]
        res = corr_pair(_levels([-v for v in x]), _levels(x), "D", SINCE, 21)
        self.assertAlmostEqual(res["corr"], -1.0, places=9)

    def test_independent_near_zero_ci_covers_zero(self):
        rng = random.Random(3)
        a = [rng.gauss(0, 0.02) for _ in range(1000)]
        b = [rng.gauss(0, 0.015) for _ in range(1000)]
        res = corr_pair(_levels(a), _levels(b), "D", SINCE, 63)
        self.assertLess(abs(res["corr"]), 0.1)
        lo, hi = res["ci95"]
        self.assertLess(lo, 0)
        self.assertGreater(hi, 0)
        self.assertAlmostEqual(hi - lo, 2 * 1.96 / math.sqrt(1000 - 3), delta=0.01)  # width ≈ 2·1.96/√(n−3) near ρ=0

    def test_beta_recovery_and_t_stat(self):
        rng = random.Random(4)
        b = [rng.gauss(0.0003, 0.012) for _ in range(800)]
        a = [0.0001 + 1.3 * v + rng.gauss(0, 0.006) for v in b]
        res = corr_pair(_levels(a), _levels(b), "D", SINCE, 63)
        self.assertAlmostEqual(res["beta"], 1.3, delta=0.05)
        self.assertGreater(res["t_beta"], 20)
        self.assertAlmostEqual(res["r2"], res["corr"] ** 2, places=12)
        self.assertGreater(res["vol_a"], res["vol_b"])

    def test_ols_and_pearson_direct(self):
        xs = [0.01, -0.02, 0.015, 0.003, -0.007, 0.02]
        ys = [0.5 * x + 0.001 for x in xs]
        reg = ols(xs, ys, 252)
        self.assertAlmostEqual(reg["beta"], 0.5)
        self.assertAlmostEqual(reg["alpha"], 0.001)
        self.assertAlmostEqual(reg["alpha_ann"], math.exp(0.252) - 1)
        self.assertAlmostEqual(pearson(xs, ys), 1.0)
        self.assertIsNone(fisher_ci(None, 50))
        self.assertIsNone(fisher_ci(0.5, 3))

    def test_rolling_window_length_and_dates(self):
        rng = random.Random(5)
        x = [rng.gauss(0, 0.01) for _ in range(120)]
        y = [v + rng.gauss(0, 0.01) for v in x]
        res = corr_pair(_levels(y), _levels(x), "D", SINCE, 30)
        self.assertEqual(res["n"], 120)
        self.assertEqual(len(res["rolling"]), 120 - 30 + 1)
        self.assertEqual(res["rolling"][-1]["date"], res["end"])
        self.assertEqual(res["rolling"][0]["date"], res["scatter"][29]["date"])
        self.assertTrue(all(-1 <= p["corr"] <= 1 for p in res["rolling"]))
        dates = [f"d{i:03d}" for i in range(10)]
        self.assertEqual(len(rolling_corr(dates, [float(i % 3) for i in range(10)], [float(i % 4) for i in range(10)], 4)), 7)

    def test_window_too_large_gives_note(self):
        rng = random.Random(6)
        x = [rng.gauss(0, 0.01) for _ in range(40)]
        res = corr_pair(_levels(x), _levels([v * 0.5 for v in x]), "D", SINCE, 63)
        self.assertEqual(res["rolling"], [])
        self.assertTrue(any("janela" in n for n in res["notes"]))

    def test_inner_join_alignment(self):
        rng = random.Random(7)
        r = [rng.gauss(0, 0.01) for _ in range(60)]
        a = _levels(r)                         # every calendar day
        b = _levels(r[:40], skip_weekends=True)  # business days only: different calendar
        res = corr_pair(a, b, "D", SINCE, 10)
        common = sorted(set(a) & set(b))
        self.assertEqual(res["start"], common[0])
        self.assertEqual(res["end"], common[-1])
        self.assertEqual(res["n"], len(common) - 1)
        self.assertEqual(len(res["curves"]), len(common))
        self.assertEqual(res["curves"][0], {"date": common[0], "a": 100.0, "b": 100.0, "rel": 100.0})
        last = res["curves"][-1]
        self.assertAlmostEqual(last["a"], a[common[-1]] / a[common[0]] * 100)
        self.assertAlmostEqual(last["rel"], last["a"] / last["b"] * 100)
        self.assertAlmostEqual(res["rel"], (1 + res["ret_a"]) / (1 + res["ret_b"]) - 1)

    def test_since_and_weekly_resample(self):
        rng = random.Random(8)
        x = [rng.gauss(0, 0.01) for _ in range(400)]
        a, b = _levels(x), _levels([v + rng.gauss(0, 0.005) for v in x])
        res = corr_pair(a, b, "W", "2024-06-01", 8)
        self.assertGreaterEqual(res["start"], "2024-06-01")
        self.assertEqual(res["per_year"], 52)
        self.assertTrue(33 <= res["n"] <= 36)  # 2024-06-01 .. 2025-02-04 ≈ 35 weeks

    def test_constant_series_note_not_nan(self):
        rng = random.Random(9)
        x = [rng.gauss(0, 0.01) for _ in range(100)]
        flat = {d: 50.0 for d in _levels(x)}
        res = corr_pair(_levels(x), flat, "D", SINCE, 21)
        self.assertIsNone(res["corr"])
        self.assertIsNone(res["ci95"])
        self.assertIsNone(res["beta"])
        self.assertTrue(all(p["corr"] is None for p in res["rolling"]))
        self.assertTrue(any("não varia" in n for n in res["notes"]))
        self.assertIsNone(res["level_corr"])

    def test_rate_like_series_gets_note_instead_of_corr(self):
        rng = random.Random(10)
        stock = [rng.gauss(0.0004, 0.02) for _ in range(300)]
        cdi = [0.00045 + rng.gauss(0, 0.000005) for _ in range(300)]  # ~constant daily accrual
        res = corr_pair(_levels(stock), _levels(cdi), "D", SINCE, 63, names=("PETR4", "CDI.IDX"))
        self.assertEqual(res["rate_like"], [False, True])
        self.assertIsNone(res["corr"])
        self.assertIsNone(res["beta"])
        self.assertEqual(res["scatter"], [])
        self.assertEqual(res["rolling"], [])
        self.assertTrue(any("CDI.IDX" in n and "taxa quase constante" in n for n in res["notes"]))
        self.assertEqual(len(res["curves"]), 301)  # curves and relative return still there
        self.assertIsNotNone(res["level_corr"])

    def test_nonpositive_levels_dropped(self):
        rng = random.Random(11)
        x = [rng.gauss(0, 0.01) for _ in range(50)]
        a, b = _levels(x), _levels(x)
        bad = sorted(b)[20]
        b[bad] = -37.6
        res = corr_pair(a, b, "D", SINCE, 10)
        self.assertEqual(res["n"], 49)
        self.assertTrue(any("≤ 0" in n for n in res["notes"]))

    def test_too_few_points(self):
        with self.assertRaises(ValueError):
            corr_pair(_levels([0.01] * 5), _levels([0.02] * 5), "D", SINCE, 3)


class PairHandlerTest(unittest.TestCase):
    def _run(self, series: dict, **q):
        with mock.patch.object(stats_api, "closes", lambda t: (series[t.upper()], f"fake {t}")):
            return stats_api.h_corr_pair(q)

    def test_handler_shapes_and_alias(self):
        rng = random.Random(12)
        x = [rng.gauss(0, 0.01) for _ in range(800)]
        start = date.today() - timedelta(days=799)
        series = {"PETR4": _levels([v + rng.gauss(0, 0.01) for v in x], start), "BRENT": _levels(x, start)}
        d = self._run(series, a="petr4", b="brent", period="1Y", freq="D", window="21")
        self.assertEqual(d["a"]["id"], "PETR4")
        self.assertEqual(d["b"]["id"], "BRENT.CMD")
        self.assertEqual(d["b"]["unit"], "US$/bbl")
        self.assertEqual(d["window"], 21)
        self.assertEqual(d["sources"], ["fake PETR4", "fake BRENT"])
        self.assertGreater(d["corr"], 0.5)
        self.assertFalse(d["freq_forced"])
        for k in ("ci95", "beta", "alpha", "r2", "t_beta", "level_corr", "level_warning", "rolling", "scatter", "curves"):
            self.assertIn(k, d)

    def test_handler_cdi_guard_by_id(self):
        rng = random.Random(13)
        start = date.today() - timedelta(days=500)
        cdi = [0.0005 + 0.0002 * math.sin(i / 40) for i in range(500)]  # varies a lot: heuristic alone would not flag it
        series = {"VALE3": _levels([rng.gauss(0, 0.02) for _ in range(500)], start), "CDI": _levels(cdi, start)}
        d = self._run(series, a="VALE3", b="CDI")
        self.assertEqual(d["b"]["id"], "CDI.IDX")
        self.assertIsNone(d["corr"])
        self.assertTrue(any("CDI.IDX" in n for n in d["notes"]))

    def test_handler_monthly_series_forces_monthly(self):
        rng = random.Random(14)
        start = date.today() - timedelta(days=1500)
        daily = _levels([rng.gauss(0.0003, 0.015) for _ in range(1070)], start, skip_weekends=True)  # business days
        ipca, p = {}, 100.0
        for i in range(50):
            y, m = divmod(start.month - 1 + i, 12)
            end = date(start.year + y, m + 1, calendar.monthrange(start.year + y, m + 1)[1])  # month end
            p *= 1 + rng.uniform(-0.002, 0.012)
            ipca[end.isoformat()] = p
        # IPCA is dated on calendar month ends, the stock on business days only: joined by month, so months ending
        # on a weekend are kept (a plain date inner join would drop about a third of them).
        d = self._run({"PETR4": daily, "IPCA": ipca}, a="PETR4", b="IPCA", period="3Y", freq="D", window="63")
        self.assertTrue(d["freq_forced"])
        self.assertEqual(d["freq"], "M")
        self.assertEqual(d["window"], 12)
        self.assertTrue(any("mensal" in n for n in d["notes"]))
        self.assertTrue(34 <= d["n"] <= 36, d["n"])
        self.assertTrue(all(p["date"] in ipca for p in d["curves"]))  # dated on the later (month-end) date

    def test_handler_validation(self):
        with self.assertRaises(ValueError):
            stats_api.h_corr_pair({"a": "PETR4"})
        with self.assertRaises(ValueError):
            stats_api.h_corr_pair({"a": "PETR4", "b": "VALE3", "period": "7Y"})
        with self.assertRaises(ValueError):
            stats_api.h_corr_pair({"a": "PETR4", "b": "VALE3", "window": "2"})

    def test_default_bench_macro_is_ibov(self):
        self.assertEqual(stats_api.default_bench("BRENT.CMD"), "^BVSP")
        self.assertEqual(stats_api.default_bench("USDBRL.FX"), "^BVSP")
        self.assertEqual(stats_api.default_bench("AAPL.US"), "SPY.US")
        self.assertEqual(stats_api.default_bench("PETR4"), "^BVSP")


if __name__ == "__main__":
    unittest.main()
