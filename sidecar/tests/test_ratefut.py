"""Rate futures (WBF/WIR) and DV01 hedge: bond maths, JPX parser, routes (fixtures)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, ratefut as R
from personalbb_worker.sources import rfr_feeds as F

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


if __name__ == "__main__":
    unittest.main()
