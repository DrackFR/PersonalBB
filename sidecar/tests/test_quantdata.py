"""Quant data layer: proceeds restated for later share events, CDI accrual, PTAX conversion, universe dedupe (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from unittest import mock

from personalbb_worker import movers, quantdata, stats_api, store, totalreturn


class RestateTest(unittest.TestCase):
    def test_divide_by_later_events_only(self):
        dates = ["2024-01-02", "2024-01-03", "2024-04-15", "2024-04-16", "2024-06-03", "2024-06-04"]
        divs = {1: 2.0, 3: 1.0, 5: 0.5}                    # ex dates; cum = previous session
        events = [{"date": "2024-04-15", "factor": 2, "label": "DESDOBRAMENTO"}, {"date": "2024-06-03", "factor": 0.5, "label": "GRUPAMENTO"}]   # split, then reverse split
        out = quantdata.restate_divs(dates, divs, events)
        self.assertAlmostEqual(out[1], 2.0 / (2 * 0.5))    # both events after its cum date
        self.assertAlmostEqual(out[3], 1.0 / (2 * 0.5))    # cum 2024-04-15 = split's cum date: declared per old share
        self.assertAlmostEqual(out[5], 0.5 / 0.5)

    def test_series_restates_brazil_and_respects_flag(self):
        rec = {"ticker": "BBAS3", "kind": "br", "dates": ["2024-01-02", "2024-01-03", "2024-01-04"],
               "closes": [20.0, 19.0, 20.0], "divs": {1: 2.0}, "splits": {}, "sources": ["test"], "notes": [], "basis": ""}
        events = {"items": [{"date": "2024-04-15", "factor": 2, "label": "DESDOBRAMENTO"}]}
        store.db().execute("DELETE FROM kv WHERE k LIKE 'quant:series%'")
        store.db().commit()
        with mock.patch.object(totalreturn, "record", return_value=rec), mock.patch.object(stats_api, "h_events", return_value=events):
            s = quantdata.series("BBAS3")
        self.assertEqual(s["divs"], [["2024-01-03", 1.0]])
        self.assertAlmostEqual(s["tr"][1], 1.0 * (19 + 1) / 20)
        store.db().execute("DELETE FROM kv WHERE k LIKE 'quant:series%'")
        store.db().commit()
        with mock.patch.object(totalreturn, "record", return_value={**rec, "divs_current_units": True}), \
                mock.patch.object(stats_api, "h_events", return_value=events) as ev:
            s = quantdata.series("BBAS3")
        self.assertEqual(s["divs"], [["2024-01-03", 2.0]])
        ev.assert_not_called()


class CdiFxTest(unittest.TestCase):
    def test_cdi_index_accrues_previous_days(self):
        rates = {"2024-01-02": 0.01, "2024-01-03": 0.02, "2024-01-05": 0.03}
        idx = quantdata.cdi_index(["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-08"], rates)
        self.assertEqual(idx[0], 1.0)
        self.assertAlmostEqual(idx[1], 1.01)
        self.assertAlmostEqual(idx[2], 1.01 * 1.02)
        self.assertAlmostEqual(idx[3], 1.01 * 1.02 * 1.03)

    def test_to_brl(self):
        s = {"ticker": "AAPL.US", "currency": "USD", "dates": ["2024-01-01", "2024-01-02", "2024-01-03"],
             "close": [10.0, 11.0, 12.0], "tr": [1.0, 1.1, 1.2], "divs": [["2024-01-03", 0.1]]}
        rate = quantdata.carry({"2024-01-02": 5.0, "2024-01-03": 5.5})
        b = quantdata.to_brl(s, rate)
        self.assertEqual(b["dates"], ["2024-01-02", "2024-01-03"])   # before the first fixing: dropped
        self.assertEqual(b["close"], [55.0, 66.0])
        self.assertAlmostEqual(b["divs"][0][1], 0.55)
        self.assertEqual(b["currency"], "BRL")


class UniverseTest(unittest.TestCase):
    def test_one_class_per_company(self):
        rows = [{"ticker": t, "close": 10.0, "change_pct": 0.01, "volume": v, "market_cap": 1e10}
                for t, v in [("PETR4", 9e7), ("PETR3", 5e7), ("VALE3", 8e7), ("ITUB4", 6e7), ("ITUB3", 1e6)]]
        with mock.patch.object(movers, "universe", return_value=rows):
            u = quantdata.universe(10)
        self.assertEqual([r["ticker"] for r in u], ["PETR4", "VALE3", "ITUB4"])


if __name__ == "__main__":
    unittest.main()
