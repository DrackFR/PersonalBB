"""Rate futures (WBF/WIR) and DV01 hedge: bond maths, JPX parser, routes (fixtures)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, ratefut as R, store
from personalbb_worker.sources import eurex, rfr_feeds as F

JPX = ('"note",,,,,,,,,,,\n"note2",,,,,,,,,,,\n'
       "Issue Code,Issue Name,Put/Call,Contract Month,Strike Price,Settlement Price,Theoretical Price,Underlying Price,Volatility ,"
       "Interest Rate,Days until Maturity,Underlying Name\n"
       "162030018,FUT_225_270311,,202703,,57760,57760,57564.61,,1.8919,91,Nikkei 225\n"
       "161120001,FUT_JBL_261214,,202612,,129.21,,,,,10,10-year JGB\n"
       "162030001,FUT_JBL_270315,,202703,,128.45,,,,,102,10-year JGB\n"
       "162030009,FUT_TOA3M_270317,,202703,,99.2350,,,,,95,3-Month TONA\n"
       "162030010,FUT_TOA3M_270616,,202706,,,,,,,186,3-Month TONA\n")
PAGE = '<a href="/english/markets/derivatives/settlement-price/tvdivq00000014l6-att/rb_e20261211.csv">CSV</a>'


class BondMath(unittest.TestCase):
    def test_price_yield_round_trip(self):
        self.assertAlmostEqual(R.bond_price(6.0, 6.0, 10), 100.0, places=9)
        y = R.implied_yield(R.bond_price(4.25, 6.0, 6.6), 6.0, 6.6)
        self.assertAlmostEqual(y, 4.25, places=6)
        self.assertIsNone(R.implied_yield(1000.0, 6.0, 6.6))

    def test_dv01(self):
        d = R.bond_dv01(4.0, 6.0, 6.6)
        self.assertGreater(d, 0.05)
        self.assertLess(d, 0.08)  # ~ duration 5.5 × price ~111 / 10000
        dated = R.bond_dv01_dated(1_000_000, 4.0, date(2036, 12, 12), 4.0, date(2026, 12, 12))
        self.assertAlmostEqual(dated, R.bond_dv01(4.0, 4.0, 10) * 10_000, delta=dated * 0.01)
        with self.assertRaises(ValueError):
            R.bond_dv01_dated(1, 4, date(2020, 1, 1), 4, date(2026, 1, 1))
        self.assertAlmostEqual(R.contracts(1000.0, 80.0), -12.5)
        self.assertIsNone(R.contracts(1000.0, None))


class Jpx(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(F.parse_jpx_link(PAGE), ("/english/markets/derivatives/settlement-price/tvdivq00000014l6-att/rb_e20261211.csv", "2026-12-11"))
        self.assertIsNone(F.parse_jpx_link("<html></html>"))
        rows = F.parse_jpx_settle(JPX)
        self.assertEqual([r["product"] for r in rows], ["JBL", "JBL", "TOA3M"])
        self.assertEqual(rows[0]["month"], "2026-12")
        self.assertEqual(rows[0]["last_trade"], "2026-12-14")
        self.assertEqual(rows[2]["settle"], 99.235)
        self.assertEqual(rows[0]["days"], 10)


class Routes(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(config, "MODE", "fixtures")
        p.start()
        self.addCleanup(p.stop)

    def test_futures(self):
        r = R.h_futures({})
        zn = next(b for b in r["bonds"] if b["id"] == "ZN")
        self.assertIsNotNone(zn["implied_yield"])
        self.assertGreater(zn["dv01"], 0)
        jb20 = next(b for b in r["bonds"] if b["id"] == "JB20")
        self.assertIsNone(jb20["implied_yield"])  # no notional coupon on file: price only
        sr3 = next(s for s in r["stirs"] if s["id"] == "SR3")
        self.assertAlmostEqual(sr3["strip"][0]["implied"], 4.0)
        self.assertTrue(r["unavailable"])
        bund = next(b for b in r["bonds"] if b["id"] == "FGBL")
        self.assertEqual((bund["exchange"], bund["source"], bund["currency"]), ("Eurex", "Eurex", "EUR"))
        self.assertGreater(bund["dv01"], 50)
        h = R.h_hedge({"ccy": "EUR", "kind": "dv01", "dv01": "10000"})
        self.assertTrue(any(x["instrument"] == "FGBL" and x["contracts"] < 0 for x in h["futures"]))

    def test_hedge(self):
        h = R.h_hedge({"ccy": "USD", "kind": "dv01", "dv01": "10000"})
        zn = next(x for x in h["futures"] if x["instrument"] == "ZN")
        self.assertAlmostEqual(zn["contracts"], -10000 / zn["per_contract"])
        self.assertTrue(all(s["side"] == "pay" for s in h["swaps"]))
        b = R.h_hedge({"ccy": "GBP", "kind": "bond", "face": "1000000", "coupon": "4", "maturity": "2036-06-07", "yield": "4.5"})
        self.assertGreater(b["dv01"], 0)
        self.assertTrue(any(x["instrument"] == "G-LONG" for x in b["futures"]))
        s = R.h_hedge({"ccy": "EUR", "kind": "swap", "tenor": "10Y", "notional": "10000000", "side": "pay"})
        self.assertLess(s["dv01"], 0)
        self.assertTrue(all(x["side"] == "receive" for x in s["swaps"]))
        for q in ({"kind": "dv01"}, {"kind": "bond"}, {"kind": "xx"}, {"kind": "swap", "ccy": "XXX"}, {"kind": "dv01", "dv01": "abc"}):
            with self.assertRaises(ValueError, msg=q):
                R.h_hedge(q)




EUREX = {"header": {"tradingDates": ["11-12-2026 12:00", "10-12-2026 12:00"]},
         "meta": {"productCode": "FGBL", "isin": "DE0009652644", "productType": "F"},
         "dataRows": [{"date": "20270608", "open": 0.0, "high": 0.0, "low": 0.0, "last": 0.0, "dSettle": 123.9, "volume": 0.0,
                       "openInt": 0.0, "contractType": "M"},
                      {"date": "20270308", "open": 124.39, "high": 124.66, "low": 124.35, "last": 124.5,
                       "dSettle": 124.57999999999994, "volume": 896693.0, "openInt": 1732529.0, "contractType": "M"}]}


class Eurex(unittest.TestCase):
    def test_parse_merge_and_front_month(self):
        rec = eurex.parse(EUREX, "FGBL")
        self.assertEqual((rec["date"], [m["month"] for m in rec["months"]]), ("2026-12-11", ["2027-03", "2027-06"]))
        self.assertEqual(rec["months"][0]["settle"], 124.58)
        self.assertIsNone(rec["months"][1]["open"])  # a month that did not trade: blank, not zero
        old = {"date": "2026-12-10", "months": [{"month": "2027-03", "settle": 124.0}]}
        merged = eurex.merge(old, rec)
        q = R.eurex_quotes({"FGBL": merged})["FGBL"]
        self.assertEqual((q["last"], q["prev"], q["month"], q["oi"]), (124.58, 124.0, "2027-03", 1732529.0))
        self.assertEqual(eurex.merge(merged, rec)["prev"], merged["prev"])  # same day read twice: the previous day stays
        with self.assertRaises(Exception):
            eurex.parse(EUREX, "FGBM")

    def test_snapshot_reads_one_and_queues_the_rest(self):
        for root in eurex.PRODUCTS:
            store.kv_set(f"eurex:{root}", "")
        with mock.patch.object(eurex.net, "get_json", return_value=EUREX) as get, mock.patch.object(eurex, "_start") as start:
            records, pending = eurex.snapshot()
        self.assertEqual((list(records), get.call_count), (["FGBL"], 1))
        self.assertEqual(start.call_args[0][0], list(eurex.PRODUCTS)[1:])
        self.assertIn("FOAT", pending)
        self.assertEqual(eurex.net.MIN_INTERVAL[eurex.SOURCE], 30.0)
        with mock.patch.object(eurex.net, "get_json", side_effect=AssertionError("cached")), mock.patch.object(eurex, "_start"):
            self.assertEqual(eurex.snapshot(("FGBL",))[0]["FGBL"]["date"], "2026-12-11")
        store.kv_set("eurex:FGBL", "")


if __name__ == "__main__":
    unittest.main()
