import _isolation  # noqa: F401

import unittest
from unittest import mock

from personalbb_worker import config, irr

DATES = ["2025-12-30", "2025-12-31", "2026-03-02", "2026-03-31", "2026-04-01"]
REC = {"dates": DATES, "closes": [8.0, 10.0, 10.0, 12.0, 11.0], "divs": {4: 1.0}, "splits": {}, "name": "A",
       "currency": "BRL"}


def row(t, sector, v):
    return {"ticker": t, "sector": sector, "r": {p: v for p in irr.PERIODS}}


class PureTest(unittest.TestCase):
    def test_period_returns(self):
        got = irr.period_returns(REC)
        self.assertAlmostEqual(got["1D"]["pr"], 11 / 12 - 1)
        self.assertAlmostEqual(got["1D"]["tr"], 0.0)            # the dividend makes up the fall
        self.assertAlmostEqual(got["YTD"]["pr"], 0.1)
        self.assertAlmostEqual(got["YTD"]["tr"], 0.2)
        self.assertIsNone(got["1Y"])                            # history too short

    def test_scanner_rows(self):
        rows = [{"name": "PETR4", "exchange": "BMFBOVESPA", "description": "Petrobras", "close": 30, "change": 2.0,
                 "Perf.W": None, "sector": "Energy Minerals"}]
        with mock.patch.object(irr.wsboards, "to_id", lambda x, market: x["name"]):
            got = irr.scanner_rows(rows + rows, "brazil")
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0]["r"]["1D"], got[0]["r"]["1W"], got[0]["name"]), (0.02, None, "Petrobras"))

    def test_rank_and_sector_filter(self):
        rows = [row("A", "Finance", 0.05), row("B", "Finance", -0.02), row("C", "Energy Minerals", 0.01),
                row("D", None, None)]
        out = irr.rank(rows, "1M", 2)
        self.assertEqual([r["ticker"] for r in out["leaders"]], ["A", "C"])
        self.assertEqual([r["ticker"] for r in out["laggards"]], ["B", "C"])
        self.assertEqual((out["count"], out["ranked"], out["missing"], out["up"], out["down"]), (4, 3, 1, 2, 1))
        self.assertEqual([s["sector"] for s in out["sectors"]], ["Finance", "Energy Minerals"])
        out = irr.rank(rows, "1M", 5, "ENERGY MINERALS")          # a command tail arrives in capitals
        self.assertEqual([r["ticker"] for r in out["leaders"]], ["C"])
        self.assertEqual(len(out["sectors"]), 2)


class ViewTest(unittest.TestCase):
    def test_index_is_price_return_and_total_on_request(self):
        rows = [row("A", "Finance", 0.05), row("B", "Finance", -0.02)]
        with mock.patch.object(config, "MODE", "live"), \
                mock.patch.object(irr, "scan_universe", lambda uid: (rows, "2026-04-01T00:00:00+00:00", False)), \
                mock.patch.object(irr.totalreturn, "record", lambda t: REC):
            out = irr.view("^bvsp", period="ytd", tr=True)
            self.assertEqual((out["universe"], out["basis"], out["period"]), ("^BVSP", "price", "YTD"))
            self.assertAlmostEqual(out["leaders"][0]["tr"], 0.2)
            self.assertNotIn("tr", rows[0])                       # the cached rows are not changed
            with self.assertRaises(ValueError):
                irr.view("NOPE")
            with self.assertRaises(ValueError):
                irr.view(period="2Y")

    def test_list_is_total_return_and_keeps_the_good_names(self):
        def record(t):
            if t == "BAD":
                raise LookupError("BAD: no history")
            return REC
        with mock.patch.object(irr.totalreturn, "record", record):
            out = irr.h_irr({"tickers": "aaa,bad,aaa", "period": "YTD"})
        self.assertEqual((out["basis"], out["count"], len(out["errors"])), ("total", 1, 1))
        self.assertAlmostEqual(out["leaders"][0]["r"]["YTD"], 0.2)
        self.assertAlmostEqual(out["leaders"][0]["pr"]["YTD"], 0.1)

    def test_fixtures_mode(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            out = irr.h_irr({"period": "1M"})
        self.assertEqual([r["ticker"] for r in out["leaders"]], ["DEMO3"])
        self.assertTrue(irr.h_universes({})["universes"])


if __name__ == "__main__":
    unittest.main()
