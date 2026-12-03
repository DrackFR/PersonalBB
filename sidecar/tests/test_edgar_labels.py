"""SEC statements: fiscal-period labels, derived fourth quarters and split restatement of per-share rows."""

import _isolation  # noqa: F401  (must stay the first import: pins state/data dirs and PROFILE=test)

import unittest

from personalbb_worker.sources.edgar import _period_label, derive_q4, split_factor


class PeriodLabelTest(unittest.TestCase):
    def test_fiscal_quarter_and_year(self):
        # NVIDIA: quarter ended 2026-07-26 is Q2 of fiscal 2027
        self.assertEqual(_period_label([{"fy": 2027, "fp": "Q2"}], "2026-07-26", True), "Q2 FY27")
        self.assertEqual(_period_label([{"fy": 2026, "fp": "FY"}], "2026-01-25", False), "FY 2026")
        self.assertEqual(_period_label([{"fy": 2026, "fp": "FY"}], "2026-01-25", True), "Q4 FY26")

    def test_fallback_without_fiscal_tags(self):
        self.assertEqual(_period_label([{"fy": None, "fp": None}], "2025-10-26", True), "Q 2025")
        self.assertEqual(_period_label([], "2025-01-26", False), "FY 2025")


class Q4Test(unittest.TestCase):
    def _p(self, v, fy, fp, start="x"):
        return {"value": v, "fy": fy, "fp": fp, "start": start, "restated": False, "first_filed": "2026-02-25"}

    def test_flow_is_year_minus_three_quarters(self):
        qs = {"2025-04-27": self._p(44, 2026, "Q1"), "2025-07-27": self._p(47, 2026, "Q2"), "2025-10-26": self._p(57, 2026, "Q3")}
        out = derive_q4(qs, {"2026-01-25": self._p(216, 2026, "FY", "2025-01-27")}, additive=True)
        self.assertEqual(out["2026-01-25"]["value"], 68)
        self.assertEqual(out["2026-01-25"]["start"], "2025-10-27")
        self.assertTrue(out["2026-01-25"]["derived"])

    def test_missing_quarter_or_non_additive_is_skipped(self):
        qs = {"2025-04-27": self._p(44, 2026, "Q1")}
        self.assertEqual(derive_q4(qs, {"2026-01-25": self._p(216, 2026, "FY")}, additive=True), {})
        self.assertEqual(derive_q4({}, {"2026-01-25": self._p(4.9, 2026, "FY")}, additive=False), {})

    def test_balance_uses_year_end_value(self):
        out = derive_q4({}, {"2026-01-25": self._p(500, 2026, "FY", None)}, additive=True)
        self.assertEqual(out["2026-01-25"]["value"], 500)


class SplitTest(unittest.TestCase):
    def test_only_splits_after_the_filing_count(self):
        splits = [("2021-07-20", 4.0), ("2024-06-10", 10.0)]
        self.assertEqual(split_factor("2022-03-18", splits), 10.0)   # NVIDIA FY2022 10-K
        self.assertEqual(split_factor("2021-02-26", splits), 40.0)
        self.assertEqual(split_factor("2025-02-26", splits), 1.0)


if __name__ == "__main__":
    unittest.main()
