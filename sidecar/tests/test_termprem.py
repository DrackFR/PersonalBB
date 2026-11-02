"""TERMP: Fisher real rate, CMN targets, the ACM view (window, changes, percentile, thinning), the ex-ante real rate
alignment (Focus on or before each DI date), the Taylor rule (formula, carried gap, stance), the HP gaps, and the
handler — sections failing independently, parameter checks — offline."""

import _isolation  # noqa: F401

import math
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import config, termprem as T
from personalbb_worker.net import SourceError


def acm_table(n_days: int) -> dict:
    d0 = date(2024, 1, 1)
    dates = [(d0 + timedelta(days=k)).isoformat() for k in range(n_days)]
    return {"dates": dates, "TP": {n: [0.01 * k for k in range(n_days)] for n in range(1, 11)},
            "Y": {n: [4.0] * n_days for n in range(1, 11)}, "RNY": {n: [4.0 - 0.01 * k for k in range(n_days)] for n in range(1, 11)}}


class PiecesTest(unittest.TestCase):
    def test_fisher_and_targets(self):
        self.assertAlmostEqual(T.fisher(10.0, 4.0), (1.10 / 1.04 - 1) * 100)
        self.assertEqual(T.target_for(2010), 4.5)
        self.assertEqual(T.target_for(2019), 4.25)
        self.assertEqual(T.target_for(2023), 3.25)
        self.assertEqual(T.target_for(2026), 3.0)
        self.assertEqual(T.target_for(1999), 4.5)

    def test_thin_keeps_the_last_point(self):
        idx = T.thin(10_000, 100)
        self.assertLessEqual(len(idx), 101)
        self.assertEqual(idx[-1], 9_999)
        self.assertEqual(T.thin(5, 100), [0, 1, 2, 3, 4])

    def test_acm_view(self):
        t = acm_table(800)
        v = T.acm_view(t, 1)
        self.assertEqual(v["latest"]["date"], t["dates"][-1])
        self.assertEqual(v["dates"][0], (date.fromisoformat(t["dates"][-1]) - timedelta(days=365)).isoformat())
        self.assertAlmostEqual(v["latest"]["chg_bp"]["TP"]["1M"], 30.0)  # +0.01 pp a day
        self.assertAlmostEqual(v["latest"]["chg_bp"]["RNY"]["1Y"], -365.0)
        self.assertEqual(v["latest"]["chg_bp"]["Y"]["1M"], 0.0)
        self.assertEqual(v["latest"]["tp10_pctl"], 1.0)
        self.assertEqual([c["n"] for c in v["latest"]["curve"]], list(range(1, 11)))
        self.assertEqual(set(v["lines"]), {f"{k}{n}" for k in ("Y", "RNY", "TP") for n in (2, 5, 10)})

    def test_real_rate_uses_the_survey_known_on_each_day(self):
        di = [("2026-10-01", 14.0), ("2026-10-02", 14.2), ("2026-10-05", 14.1)]
        infl = {"2026-10-02": 4.0, "2026-09-30": 5.0}
        r = T.real_rate(di, infl)
        self.assertEqual(r["infl"], [5.0, 4.0, 4.0])
        self.assertAlmostEqual(r["real"][0], T.fisher(14.0, 5.0))
        self.assertEqual(r["latest"]["date"], "2026-10-05")
        self.assertIsNone(T.real_rate([("2026-01-01", 10.0)], {"2026-02-01": 4.0})["latest"])

    def test_taylor_formula_carry_and_stance(self):
        months = ["2026-07", "2026-08", "2026-09"]
        selic = {m: 15.0 for m in months}
        infl = {"2026-07": 4.0, "2026-08": 4.5, "2026-09": 5.0}
        gap = {"2026-07": 1.0, "2026-08": -2.0}
        di = {m: 14.0 for m in months}
        out = T.taylor(months, selic, infl, gap, di, 5.0, 0.5, 0.5)
        r0, _, r2 = out["rows"]
        self.assertAlmostEqual(r0["taylor"], 5 + 4 + 0.5 * (4 - 3) + 0.5 * 1)
        self.assertAlmostEqual(r0["gap_pp"], r0["taylor"] - 15)
        self.assertTrue(r2["gap_carried"])
        self.assertEqual(r2["gap"], -2.0)
        self.assertAlmostEqual(r2["stance"], T.fisher(14.0, 5.0) - 5.0)
        self.assertEqual(out["last_gap"], "2026-08")

    def test_output_gaps(self):
        ibc = {f"{2015 + k // 12}-{k % 12 + 1:02d}": 100 * math.exp(0.002 * k) for k in range(60)}
        two = T.output_gap(ibc, True)
        self.assertLess(max(abs(v) for v in two.values()), 1e-6)  # a pure log-linear trend has no gap
        one = T.output_gap(ibc, False)
        self.assertEqual(min(one), "2017-12")  # the one-sided gap starts after cycles.HP_MIN months
        self.assertLess(max(abs(v) for v in one.values()), 1e-6)


class HandlerTest(unittest.TestCase):
    def test_fixtures(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            out = T.h_termp({"window": "5y", "gap": "two", "r_star": "4.5"})
        self.assertEqual(out["errors"], {})
        self.assertTrue(out["fixture"])
        self.assertEqual(out["taylor"]["params"]["r_star"], 4.5)
        self.assertTrue(out["taylor"]["rows"])
        self.assertIsNotNone(out["real"]["latest"])
        self.assertTrue(out["acm"]["fixture"])

    def test_sections_fail_independently(self):
        with mock.patch.object(config, "MODE", "fixtures"), \
                mock.patch.object(T.nyfed, "acm", side_effect=SourceError("NY Fed", "fora do ar")):
            out = T.h_termp({})
        self.assertIn("acm", out["errors"])
        self.assertTrue(out["taylor"]["rows"])
        with mock.patch.object(config, "MODE", "live"), \
                mock.patch.object(T.nyfed, "acm", side_effect=SourceError("NY Fed", "fora do ar")), \
                mock.patch.object(T.bcb, "series", return_value={"obs": [], "error": "offline"}), \
                self.assertRaises(LookupError):
            T.h_termp({})

    def test_bad_params(self):
        for q in ({"window": "3Y"}, {"gap": "x"}, {"r_star": "abc"}, {"a_pi": "9"}):
            with self.assertRaises(ValueError, msg=str(q)):
                T.h_termp(q)


if __name__ == "__main__":
    unittest.main()
