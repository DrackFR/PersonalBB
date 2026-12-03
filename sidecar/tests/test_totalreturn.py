"""Total-return indices: dividends reinvested on the ex date, splits, raw COTAHIST restated, periods (offline)."""

import _isolation  # noqa: F401  (must stay the first import: pins state/data dirs and PROFILE=test)

import unittest
from datetime import date

from personalbb_worker.totalreturn import analyse, base_index, chain, dy_12m, to_current_units


def _rec(dates, closes, divs=None, splits=None, kind="br"):
    return {"ticker": "AAAA3", "dates": dates, "closes": closes, "divs": divs or {}, "splits": splits or {}, "kind": kind,
            "sources": ["t"], "notes": [], "basis": "t"}


class ChainTest(unittest.TestCase):
    def test_dividend_reinvested_on_ex_date(self):
        # 10 → 9 on the ex date with 1.00 paid: price −10%, total return flat
        pr, tr = chain([10.0, 9.0, 9.9], {1: 1.0}, {})
        self.assertAlmostEqual(pr[1], 0.9)
        self.assertAlmostEqual(tr[1], 1.0)
        self.assertAlmostEqual(tr[2], 1.1)

    def test_split_is_neutral(self):
        # 4:1 split on day 1: raw close 100 → 25 is no loss; then +4%
        pr, tr = chain([100.0, 25.0, 26.0], {}, {1: 4.0})
        self.assertAlmostEqual(pr[1], 1.0)
        self.assertAlmostEqual(tr[2], 1.04)

    def test_raw_cotahist_restated_in_current_shares(self):
        dates = ["2024-05-22", "2024-05-23", "2024-05-24", "2024-05-27"]
        # 1-for-10 reverse split, last cum date 2024-05-24: raw bars up to it are 10× smaller in today's shares
        events = [{"date": "2024-05-24", "factor": 0.1, "label": "GRUPAMENTO"}]
        out = to_current_units(dates, [1.30, 1.35, 1.26, 12.5], [True, True, True, False], events)
        self.assertAlmostEqual(out[0], 13.0)
        self.assertAlmostEqual(out[2], 12.6)
        self.assertEqual(out[3], 12.5)


class AnalyseTest(unittest.TestCase):
    def test_periods_years_and_contribution(self):
        dates = ["2024-12-30", "2025-06-02", "2025-12-30", "2026-06-01", "2026-10-27"]
        closes = [10.0, 10.0, 11.0, 10.0, 12.0]
        a = analyse(_rec(dates, closes, divs={3: 1.0}), "MAX", date(2026, 10, 28))
        m = a["metrics"]
        self.assertAlmostEqual(m["pr"], 0.2)
        self.assertAlmostEqual(m["tr"], (11 / 10) * (11 / 11) * (12 / 10) - 1)
        self.assertAlmostEqual(m["div_contrib"], m["tr"] - m["pr"])
        self.assertAlmostEqual(a["periods"]["YTD"]["pr"], 12 / 11 - 1)    # from the last close of 2025
        self.assertIsNone(a["periods"]["3Y"])                             # history too short
        self.assertEqual([y["year"] for y in a["years"]], [2025, 2026])
        self.assertAlmostEqual(a["years"][0]["tr"], 0.1)
        self.assertTrue(a["years"][1]["partial"])
        self.assertEqual(a["tr"][0], 1.0)

    def test_short_history_is_flagged(self):
        a = analyse(_rec(["2026-10-01", "2026-10-27"], [10.0, 11.0]), "5Y", date(2026, 10, 28))
        self.assertTrue(a["partial"])
        self.assertAlmostEqual(a["metrics"]["tr"], 0.1)

    def test_base_index_and_yield(self):
        self.assertEqual(base_index(["2026-01-02", "2026-01-05"], "2026-01-04"), 0)
        self.assertIsNone(base_index(["2026-01-02"], "2025-12-31"))
        dates = ["2025-09-01", "2026-03-02", "2026-09-01", "2026-10-27"]
        # 2.00 paid before a 2:1 split counts as 1.00 per current share; 0.50 after it; last close 15
        self.assertAlmostEqual(dy_12m(dates, [30.0, 30.0, 15.0, 15.0], {1: 2.0, 3: 0.5}, {2: 2.0}, date(2026, 10, 28)), 1.5 / 15)


if __name__ == "__main__":
    unittest.main()
