"""brapi cash proceeds restated to current-share units (its closes already are), declared amount kept; only
splits, reverse splits and bonus issues count as share events."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest

from personalbb_worker.sources.brapi import restate_dividends, share_events
from personalbb_worker.totalreturn import to_current_units


class DividendUnitsTest(unittest.TestCase):
    def test_later_split_divides_earlier_proceeds(self):
        divs = [{"ex_date": "2022-03-02", "rate": 0.46}, {"ex_date": "2025-03-11", "rate": 0.34}]
        events = [{"date": "2024-04-15", "factor": 2, "label": "DESDOBRAMENTO"}]  # BBAS3-style 2:1 split
        old, new = restate_dividends(divs, events)
        self.assertAlmostEqual(old["rate"], 0.23)
        self.assertEqual(old["rate_declared"], 0.46)
        self.assertEqual(old["share_factor"], 2)
        self.assertEqual(new, divs[1])  # after the split: untouched, no extra keys

    def test_same_cum_date_and_compounding(self):
        divs = [{"ex_date": "2020-01-10", "rate": 1.2}]
        events = [{"date": "2020-01-10", "factor": 1.2, "label": "BONIFICACAO"}, {"date": "2023-05-02", "factor": 5, "label": "DESDOBRAMENTO"},
                  {"date": "2019-01-01", "factor": 3, "label": "DESDOBRAMENTO"}]
        (d,) = restate_dividends(divs, events)
        self.assertAlmostEqual(d["rate"], 1.2 / 6)  # event on the same cum date counts; the 2019 one does not

    def test_reverse_split_and_missing_fields(self):
        divs = [{"ex_date": "2021-06-01", "rate": 0.05}, {"ex_date": "", "rate": 1.0}, {"ex_date": "2021-06-01", "rate": None}]
        out = restate_dividends(divs, [{"date": "2022-01-01", "factor": 0.1, "label": "GRUPAMENTO"}, {"date": "", "factor": 2, "label": "DESDOBRAMENTO"}])
        self.assertAlmostEqual(out[0]["rate"], 0.5)  # 10:1 reverse split: one new share = ten old
        self.assertEqual(out[1:], divs[1:])

    def test_mergers_and_redemptions_are_not_share_events(self):
        # BRAV3 / HBSA3: brapi lists a merger and a receipt redemption with factors that are not share-count changes.
        events = [{"date": "2024-07-01", "factor": 80.5, "label": "INCORPORACAO"}, {"date": "2023-01-02", "factor": 100, "label": "RESG TOTAL RV"},
                  {"date": "2022-05-01", "factor": 2, "label": "Bonificação"}]
        self.assertEqual(share_events(events), [("2022-05-01", 2.0)])  # accents and case don't matter
        divs = [{"ex_date": "2023-06-01", "rate": 1.0}]
        self.assertEqual(restate_dividends(divs, events), divs)
        self.assertEqual(to_current_units(["2023-06-01"], [40.0], [True], events), [40.0])


if __name__ == "__main__":
    unittest.main()
