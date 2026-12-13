"""DLIB conventions search and IRDD trade pricer: dates, accruals, schedule, par / DV01 (pure) and the routes (fixtures)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import math
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, dlib, irdd
from personalbb_worker import ratesmath as M


def flat(r: float, last: float = 40) -> M.Curve:
    return M.Curve([(t / 4, math.exp(-r * t / 4)) for t in range(1, int(last * 4) + 1)])


class Library(unittest.TestCase):
    def test_entries_unique_and_typed(self):
        ids = [e["id"] for e in dlib.ENTRIES]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertGreaterEqual(len(ids), 60)
        for e in dlib.ENTRIES:
            self.assertIn(e["family"], dlib.FAMILIES)
            self.assertTrue(set(e["fields"]) <= set(dlib.FIELDS), e["id"])
            self.assertTrue(e["source"].startswith("https://"), e["id"])

    def test_search(self):
        self.assertTrue(all(e["family"] == "INFL" for e in dlib.search("", "INFL")))
        hits = dlib.search("gilt")
        self.assertIn("ICE-LONG-GILT", [e["id"] for e in hits])
        self.assertIsNone(next(e for e in hits if e["id"] == "ICE-LONG-GILT")["checked"])
        self.assertEqual(next(e for e in dlib.search("sofr ois") if e["id"] == "USD-SOFR-OIS")["checked"], dlib.CHECKED)
        with self.assertRaises(ValueError):
            dlib.h_dlib({"family": "XX"})


class Dates(unittest.TestCase):
    def test_adjust(self):
        sat = date(2026, 10, 31)  # Saturday, month end: MF rolls back to Friday 30th
        self.assertEqual(irdd.adjust(sat, "MF", "USD"), date(2026, 10, 30))
        self.assertEqual(irdd.adjust(sat, "F", "USD"), date(2026, 11, 2))
        self.assertEqual(irdd.adjust(date(2026, 12, 25), "F", "EUR"), date(2026, 12, 28))
        self.assertEqual(irdd.adjust(sat, "U", "USD"), sat)

    def test_add_months_and_tenor(self):
        self.assertEqual(irdd.add_months(date(2026, 1, 31), 1), date(2026, 2, 28))
        self.assertEqual(irdd.parse_tenor("5Y"), (60, 0))
        self.assertEqual(irdd.parse_tenor("3w"), (0, 21))
        for bad in ("", "Y", "5Q", "0Y", "70Y"):
            with self.assertRaises(ValueError):
                irdd.parse_tenor(bad)

    def test_year_frac(self):
        a, b = date(2026, 1, 15), date(2026, 7, 15)
        self.assertAlmostEqual(irdd.year_frac(a, b, "ACT/360"), 181 / 360)
        self.assertAlmostEqual(irdd.year_frac(a, b, "ACT/365F"), 181 / 365)
        self.assertAlmostEqual(irdd.year_frac(a, b, "30/360"), 0.5)
        self.assertAlmostEqual(irdd.year_frac(date(2026, 1, 31), date(2026, 3, 31), "30/360"), 60 / 360)
        self.assertAlmostEqual(irdd.year_frac(date(2026, 7, 1), date(2027, 7, 1), "ACT/ACT"), 1.0)
        with self.assertRaises(ValueError):
            irdd.year_frac(a, b, "XX")

    def test_schedule_stub(self):
        s = irdd.schedule(date(2026, 12, 16), date(2029, 3, 16), 12, "MF", "USD")
        self.assertEqual(len(s), 3)  # short front stub of 3 months, then two years
        self.assertEqual(s[0][0], date(2026, 12, 16))
        self.assertEqual(s[-1][1], date(2029, 3, 16))
        self.assertTrue(all(a < b for a, b in s))
        one = irdd.schedule(date(2026, 12, 16), date(2027, 12, 16), 0, "F", "BRL")
        self.assertEqual(len(one), 1)


class Pricing(unittest.TestCase):
    def terms(self, **kw):
        t = {"start": date(2026, 12, 16), "end": date(2031, 12, 16), "notional": 10_000_000.0, "rate": None, "side": "pay",
             "fixed_months": 12, "fixed_dc": "ACT/360", "float_months": 12, "float_dc": "ACT/360", "lag": 2, "bdc": "MF", "cal": "USD"}
        t.update(kw)
        return t

    def test_par_npv_zero_and_dv01(self):
        c = flat(0.04)
        r = irdd.price(c, date(2026, 12, 14), self.terms())
        self.assertAlmostEqual(r["npv"], 0.0, delta=1e-6)
        self.assertAlmostEqual(r["fixed_rate"], r["par_rate"])
        self.assertGreater(r["dv01"], 0)  # pay fixed gains when rates rise
        self.assertAlmostEqual(r["dv01"], r["pv01"], delta=r["pv01"] * 0.05)
        self.assertEqual(len(r["fixed"]), 5)
        rec = irdd.price(c, date(2026, 12, 14), self.terms(side="receive", rate=r["par_rate"] + 0.1))
        self.assertGreater(rec["npv"], 0)  # receiving above par
        self.assertLess(rec["dv01"], 0)

    def test_brl_zero_coupon(self):
        c = flat(0.13, 10)
        t = self.terms(fixed_months=0, fixed_dc="BUS/252", float_months=0, float_dc="BUS/252", lag=0, bdc="F", cal="BRL",
                       end=date(2028, 1, 3))
        r = irdd.price(c, date(2026, 12, 16), t)
        self.assertEqual(len(r["fixed"]), 1)
        self.assertAlmostEqual(r["npv"], 0.0, delta=1e-4)
        self.assertGreater(r["dv01"], 0)

    def test_curve_too_short(self):
        with self.assertRaises(ValueError):
            irdd.price(flat(0.04, 3), date(2026, 12, 14), self.terms())


class Routes(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(config, "MODE", "fixtures")
        p.start()
        self.addCleanup(p.stop)

    def test_price_route(self):
        r = irdd.h_price({"product": "EUR-EURIBOR6M-IRS", "tenor": "10Y", "rate": "2.5", "side": "receive"})
        self.assertEqual(r["curve"], "EUR-EURIBOR")
        self.assertEqual(r["terms"]["fixed_dc"], "30/360")
        self.assertEqual(len(r["float"]), 2 * len(r["fixed"]))
        self.assertEqual(r["fixed_rate"], 2.5)
        self.assertTrue(r["fixture"])
        o = irdd.h_price({"product": "USD-SOFR-OIS", "tenor": "2Y", "fixed_months": "6", "fixed_dc": "30/360"})
        self.assertEqual(o["overrides"], {"fixed_months": "6", "fixed_dc": "30/360"})
        self.assertEqual(len(o["fixed"]), 4)
        self.assertAlmostEqual(o["npv"], 0.0, delta=1e-4)

    def test_product_case(self):
        self.assertEqual(irdd.canon("brl-dixpre"), "BRL-DIxPRE")
        r = irdd.h_price({"product": "brl-dixpre", "tenor": "2Y"})
        self.assertEqual(r["product"], "BRL-DIxPRE")
        self.assertEqual(len(r["fixed"]), 1)

    def test_price_errors(self):
        for q in ({"product": "XX"}, {"start": "2000-01-01"}, {"side": "buy"}, {"fixed_dc": "X"}, {"fixed_months": "5"}, {"tenor": "9Q"}):
            with self.assertRaises(ValueError, msg=q):
                irdd.h_price(q)

    def test_dlib_route(self):
        d = dlib.h_dlib({"family": "OPT"})
        self.assertTrue(d["rows"])
        self.assertIn("OPT", d["families"])


if __name__ == "__main__":
    unittest.main()
