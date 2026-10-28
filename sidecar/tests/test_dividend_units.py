"""brapi cash proceeds restated to current-share units (its closes already are), declared amount kept."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest

from personalbb_worker.sources.brapi import restate_dividends


class DividendUnitsTest(unittest.TestCase):
    def test_later_split_divides_earlier_proceeds(self):
        divs = [{"ex_date": "2022-03-02", "rate": 0.46}, {"ex_date": "2025-03-11", "rate": 0.34}]
        events = [{"date": "2024-04-15", "factor": 2}]  # BBAS3-style 2:1 split
        old, new = restate_dividends(divs, events)
        self.assertAlmostEqual(old["rate"], 0.23)
        self.assertEqual(old["rate_declared"], 0.46)
        self.assertEqual(old["share_factor"], 2)
        self.assertEqual(new, divs[1])  # after the split: untouched, no extra keys

    def test_same_cum_date_and_compounding(self):
        divs = [{"ex_date": "2020-01-10", "rate": 1.2}]
        events = [{"date": "2020-01-10", "factor": 1.2}, {"date": "2023-05-02", "factor": 5}, {"date": "2019-01-01", "factor": 3}]
        (d,) = restate_dividends(divs, events)
        self.assertAlmostEqual(d["rate"], 1.2 / 6)  # event on the same cum date counts; the 2019 one does not

    def test_reverse_split_and_missing_fields(self):
        divs = [{"ex_date": "2021-06-01", "rate": 0.05}, {"ex_date": "", "rate": 1.0}, {"ex_date": "2021-06-01", "rate": None}]
        out = restate_dividends(divs, [{"date": "2022-01-01", "factor": 0.1}, {"date": "", "factor": 2}])
        self.assertAlmostEqual(out[0]["rate"], 0.5)  # 10:1 reverse split: one new share = ten old
        self.assertEqual(out[1:], divs[1:])


if __name__ == "__main__":
    unittest.main()
