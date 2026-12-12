import _isolation  # noqa: F401

import math
import statistics
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, pebd


def point(end, available, eps, **extra):
    return {"period_end": end, "available": available, "shares": 1.0, "claims": None,
            "ttm": {"PE": eps, "PB": None, "PS": None, "EVEBITDA": None}, **extra}


POINTS = [point("2023-12-31", "2024-03-01", 2.0), point("2024-03-31", "2024-05-10", 4.0),
          point("2024-06-30", "2024-08-10", -1.0)]
PRICES = [("2024-02-28", 10.0), ("2024-03-01", 10.0), ("2024-03-04", 14.0), ("2024-05-09", 12.0),
          ("2024-05-10", 12.0), ("2024-06-03", 24.0), ("2024-08-12", 20.0)]


class ComputeTest(unittest.TestCase):
    def setUp(self):
        self.out = pebd.compute(PRICES, POINTS, "PE", 3)
        self.rows = {r["date"]: r for r in self.out["series"]}

    def test_no_figure_before_its_filing_date(self):
        self.assertEqual(self.rows["2024-02-28"]["reason"], "not_filed_yet")
        self.assertEqual(self.rows["2024-05-09"]["period_end"], "2023-12-31")
        self.assertEqual(self.rows["2024-05-09"]["multiple"], 6.0)
        self.assertEqual(self.rows["2024-05-10"]["multiple"], 3.0)

    def test_multiples_statistics_and_negative_days(self):
        got = [r["multiple"] for r in self.out["series"]]
        self.assertEqual(got, [None, 5.0, 7.0, 6.0, 3.0, 6.0, None])
        self.assertEqual(self.rows["2024-08-12"]["reason"], "negative")
        s = self.out["stats"]
        self.assertEqual((s["n"], s["mean"], s["median"], s["min"], s["max"]), (5, 5.4, 6.0, 3.0, 7.0))
        self.assertAlmostEqual(s["std"], math.sqrt(2.3))  # deviations -.4 1.6 .6 -2.4 .6: sum of squares 9.2 / 4
        self.assertIsNone(s["current"])
        self.assertIsNone(s["percentile"])
        self.assertEqual(self.out["null_days"], {"not_filed_yet": 1, "negative": 1})

    def test_band_lines_current_and_percentile(self):
        out = pebd.compute(PRICES[:-1], POINTS[:2], "PE", 3)
        std = statistics.stdev([5.0, 7.0, 6.0, 3.0, 6.0])
        self.assertAlmostEqual(out["levels"]["p1"], 5.4 + std)
        self.assertAlmostEqual(out["lines"]["mean"][1], 5.4 * 2.0)
        self.assertAlmostEqual(out["lines"]["mean"][4], 5.4 * 4.0)
        self.assertIsNone(out["lines"]["mean"][0])
        self.assertAlmostEqual(out["today"]["mean"]["price"], 21.6)
        self.assertAlmostEqual(out["today"]["m2"]["price"], (5.4 - 2 * std) * 4.0)
        self.assertAlmostEqual(out["today"]["mean"]["upside"], 21.6 / 24.0 - 1)
        self.assertAlmostEqual(out["stats"]["percentile"], 80.0)  # 4 of 5 values are <= 6
        self.assertAlmostEqual(out["stats"]["sigmas"], (6.0 - 5.4) / std)

    def test_ev_ebitda_adds_and_removes_claims(self):
        p = {"period_end": "2023-12-31", "available": "2024-01-15", "shares": 10.0, "claims": 50.0,
             "ttm": {"EVEBITDA": 30.0}}
        out = pebd.compute([("2024-02-01", 13.0), ("2024-02-02", 19.0)], [p], "EVEBITDA", 3)
        self.assertEqual([r["multiple"] for r in out["series"]], [6.0, 8.0])  # (13+5)/3, (19+5)/3
        self.assertAlmostEqual(out["today"]["mean"]["price"], 7.0 * 3.0 - 5.0)

    def test_missing_date_uses_a_lag_and_late_restatement_of_an_old_period_is_ignored(self):
        pts = [point("2024-03-31", None, 2.0), point("2023-12-31", "2024-07-02", 100.0)]
        out = pebd.compute([("2024-06-28", 10.0), ("2024-07-01", 10.0), ("2024-07-03", 10.0)], pts, "PE", 3)
        self.assertEqual([r["multiple"] for r in out["series"]], [None, 5.0, 5.0])  # 2024-03-31 + 90 = 06-29
        self.assertEqual(out["series"][1]["basis"], "assumed")

    def test_stale_and_missing_are_null_with_reason(self):
        out = pebd.compute([("2025-12-01", 10.0)], [point("2023-12-31", "2024-03-01", 2.0)], "PE", 3)
        self.assertEqual(out["current"]["reason"], "stale")
        out = pebd.compute([("2024-04-01", 10.0)], [point("2023-12-31", "2024-03-01", 2.0)], "PB", 3)
        self.assertEqual(out["current"]["reason"], "missing")
        self.assertIsNone(out["today"]["mean"]["price"])

    def test_window_and_bad_metric(self):
        out = pebd.compute([("2020-01-02", 1.0), ("2024-01-02", 2.0)], [], "PE", 3)
        self.assertEqual(len(out["series"]), 1)
        with self.assertRaises(ValueError):
            pebd.compute(PRICES, POINTS, "XX", 3)


def fact(start, end, val, form, filed):
    return {"start": start, "end": end, "val": val, "form": form, "filed": filed}


class UsPointsTest(unittest.TestCase):
    def test_ttm_from_first_filing_and_split_adjusted_shares(self):
        ni = [fact("2023-01-01", "2023-12-31", 100, "10-K", "2024-02-20"),
              fact("2023-01-01", "2023-03-31", 20, "10-Q", "2023-05-01"),
              fact("2024-01-01", "2024-03-31", 30, "10-Q", "2024-05-01"),
              fact("2023-01-01", "2023-12-31", 999, "10-K", "2025-02-20")]  # later restatement: not used
        facts = {"facts": {"us-gaap": {"NetIncomeLoss": {"units": {"USD": ni}}},
                           "dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": [
                               {"end": "2024-04-20", "val": 10, "filed": "2024-05-01"},
                               {"end": "2024-02-10", "val": 10, "filed": "2024-02-20"}]}}}}}
        pts = {p["period_end"]: p for p in pebd.us_points(facts, [("2024-06-10", 4.0)], "2023-06-01")}
        self.assertEqual((pts["2023-12-31"]["ttm"]["PE"], pts["2023-12-31"]["available"]), (100.0, "2024-02-20"))
        self.assertEqual(pts["2024-03-31"]["ttm"]["PE"], 110.0)  # 30 + 100 - 20
        self.assertEqual(pts["2024-03-31"]["shares"], 40.0)


class FixtureTest(unittest.TestCase):
    def test_fixtures_mode(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            out = pebd.pebd("demo3", "PE", 3)
            self.assertEqual(out["currency"], "BRL")
            self.assertEqual(out["current"]["value"], 1.6)  # 16,000 thousand / 10 million shares
            self.assertEqual(out["current"]["period_end"], f"{date.today().year - 1}-12-31")
            self.assertGreater(out["stats"]["n"], 0)
            ev = pebd.h_pebd({"metric": "EVEBITDA", "years": "3Y"}, "DEMO3")
            self.assertEqual(ev["stats"]["n"], 0)
            self.assertIn("missing_da", ev["null_days"])
            with self.assertRaises(LookupError):
                pebd.pebd("PETR4", "PE", 3)


if __name__ == "__main__":
    unittest.main()
