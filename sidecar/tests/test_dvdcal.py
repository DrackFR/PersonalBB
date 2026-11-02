"""DVDCAL: window, status, yields on price and cost, per-ticker isolation and the universe (offline)."""

import _isolation  # noqa: F401

import unittest
from datetime import date
from unittest import mock

from personalbb_worker import dvdcal, fixtures
from personalbb_worker.net import SourceError

TODAY = date(2026, 11, 2)
ITEMS = [
    {"ex_date": "2026-12-10", "pay_date": "2026-12-30", "rate": 0.50, "label": "JCP"},       # data-com ahead
    {"ex_date": "2026-10-20", "pay_date": "2026-11-20", "rate": 1.00, "label": "DIVIDENDO"},  # to be paid
    {"ex_date": "2026-09-01", "pay_date": "2026-09-20", "rate": 0.25, "label": "DIVIDENDO"},  # paid, in window
    {"ex_date": "2025-12-01", "pay_date": "2025-12-20", "rate": 0.75, "label": "DIVIDENDO"},  # ttm only
    {"ex_date": "2024-05-01", "pay_date": "2024-05-20", "rate": 9.00, "label": "DIVIDENDO"},  # outside both
]


class TickerRowsTest(unittest.TestCase):
    def rows(self, hold=None):
        return dvdcal.ticker_rows("ABCD3", ITEMS, {"date": "2026-10-30", "close": 20.0}, hold, TODAY, 90, 120)

    def test_window_status_and_yield(self):
        rows, s = self.rows()
        self.assertEqual([r["status"] for r in rows], ["com_futura", "a_pagar", "pago"])
        self.assertAlmostEqual(rows[1]["yield"], 0.05)
        self.assertIsNone(rows[0]["yoc"])
        self.assertEqual((s["next_com"], s["next_pay"]), ("2026-12-10", "2026-11-20"))
        self.assertAlmostEqual(s["ttm"], 2.0)  # 1.00 + 0.25 + 0.75: data-com in the last 365 days, not after today
        self.assertAlmostEqual(s["ttm_yield"], 0.10)

    def test_yield_on_cost_and_receivable_only_when_unpaid(self):
        rows, s = self.rows({"qty": 100.0, "avg": 10.0})
        self.assertAlmostEqual(rows[0]["yoc"], 0.05)
        self.assertEqual([r["receivable"] for r in rows], [50.0, 100.0, None])
        self.assertAlmostEqual(s["ttm_yoc"], 0.20)

    def test_no_price_no_yield(self):
        rows, s = dvdcal.ticker_rows("ABCD3", ITEMS, None, None, TODAY, 90, 120)
        self.assertIsNone(rows[0]["yield"])
        self.assertIsNone(s["ttm_yield"])


class CalendarTest(unittest.TestCase):
    def test_one_failing_ticker_is_reported_not_fatal(self):
        def divs(t):
            if t == "BAD3":
                raise SourceError("brapi", "HTTP 500")
            return {"items": ITEMS, "source": "brapi", "name": t, "currency": "BRL", "ingested_at": "2026-11-01T10:00:00+00:00",
                    "stale": False}
        with mock.patch.object(dvdcal, "_dividends", side_effect=divs), \
                mock.patch.object(dvdcal, "holdings", return_value={"ABCD3": {"qty": 10.0, "avg": 5.0}}), \
                mock.patch.object(dvdcal, "_last_close", return_value={"date": "2026-10-30", "close": 20.0}):
            out = dvdcal.calendar(["ABCD3", "BAD3", "WXYZ4"], 90, 120, TODAY)
        self.assertEqual([e["ticker"] for e in out["errors"]], ["BAD3"])
        self.assertEqual({s["ticker"] for s in out["tickers"]}, {"ABCD3", "WXYZ4"})
        # upcoming first by the date that matters next, then paid ones (most recent first)
        self.assertEqual([(r["ticker"], r["status"]) for r in out["rows"]][:4],
                         [("ABCD3", "a_pagar"), ("WXYZ4", "a_pagar"), ("ABCD3", "com_futura"), ("WXYZ4", "com_futura")])
        self.assertEqual(out["receivable"], 15.0)  # only ABCD3 is held: 10 x (1.00 + 0.50)
        self.assertEqual(out["source"], "brapi")

    def test_too_many_tickers(self):
        with self.assertRaises(ValueError):
            dvdcal.calendar([f"T{i:03d}3" for i in range(dvdcal.MAX_TICKERS + 1)])


class UniverseTest(unittest.TestCase):
    def test_typed_tickers_deduplicated(self):
        self.assertEqual(dvdcal.universe("petr4, vale3 PETR4", None), (["PETR4", "VALE3"], None))
        with self.assertRaises(ValueError):
            dvdcal.universe("", None)

    def test_index_members(self):
        with mock.patch.object(dvdcal.members, "members", return_value={"rows": [{"ticker": "PETR4"}, {"ticker": "VALE3"}]}):
            self.assertEqual(dvdcal.universe(None, "IBOV"), (["PETR4", "VALE3"], None))

    def test_fixtures_mode_end_to_end(self):
        with mock.patch.object(dvdcal.config, "MODE", "fixtures"):
            out = dvdcal.h_dvdcal({"index": "IBOV", "back": "800"})
        self.assertEqual(out["note"], "modo fixtures: índice substituído por DEMO3")
        self.assertEqual(out["tickers"][0]["ticker"], fixtures.TICKER)
        self.assertTrue(out["rows"])
        self.assertTrue(all(r["yield"] for r in out["rows"]))


if __name__ == "__main__":
    unittest.main()
