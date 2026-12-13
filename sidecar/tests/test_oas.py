"""OAS: Hull-White tree fit, straight-bond repricing, call/put monotonicity, OAS round trip, YTW and the route."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import math
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import oas, ratesmath as M


def flat(r=0.05, last=40.0):
    return M.Curve([(t / 4, math.exp(-r * t / 4)) for t in range(1, int(last * 4) + 1)])


SETTLE = date(2026, 1, 15)


class Tree(unittest.TestCase):
    def test_tree_reprices_discount_factors(self):
        c = flat(0.04)
        f = oas.df_fn(c)
        tr = oas.HWTree(f, 5.0, 100, 0.03, 0.01)
        # a zero-coupon bond paying 1 at step n = DF(5)
        self.assertAlmostEqual(tr.price({}, 1.0), math.exp(-0.04 * 5), places=9)
        # a zero-vol limit behaves like plain discounting with a spread
        self.assertAlmostEqual(tr.price({}, 1.0, 0.01), math.exp(-0.05 * 5), places=4)

    def test_straight_bond_matches_discounting(self):
        c = flat(0.05)
        r = oas.analyse("US", c, coupon=0.05, maturity=date(2031, 1, 15), settle=SETTLE, freq=2, calls=[], puts=[],
                        style="bermudan", a=0.03, sigma=0.01, oas=0.0, grids=False)
        direct = sum(f["cf"] * math.exp(-0.05 * f["years"]) for f in r["flows"])
        self.assertAlmostEqual(r["dirty"], direct, delta=0.02)
        self.assertAlmostEqual(r["option_value"], 0.0, places=9)
        self.assertGreater(r["oad"], 4.0)
        self.assertLess(r["oad"], 5.0)

    def test_call_lowers_and_put_raises_value(self):
        c = flat(0.05)
        kw = dict(coupon=0.06, maturity=date(2036, 1, 15), settle=SETTLE, freq=2, puts=[], style="american",
                  a=0.03, sigma=0.012, oas=0.0, grids=False)
        straight = oas.analyse("US", c, calls=[], **kw)
        called = oas.analyse("US", c, calls=[(date(2029, 1, 15), 100.0)], **kw)
        self.assertLess(called["dirty"], straight["dirty"])
        self.assertGreater(called["option_value"], 0.0)
        self.assertLess(called["oad"], straight["oad"])            # the call shortens duration
        kw2 = {**kw, "puts": [(date(2029, 1, 15), 100.0)], "style": "bermudan"}
        put = oas.analyse("US", c, calls=[], **kw2)
        self.assertGreater(put["dirty"], straight["dirty"])
        # more vol: a callable is worth less
        low = oas.analyse("US", c, calls=[(date(2029, 1, 15), 100.0)], **{**kw, "sigma": 0.005})
        self.assertGreater(low["dirty"], called["dirty"])

    def test_oas_round_trip_and_grids(self):
        c = flat(0.045)
        kw = dict(coupon=0.055, maturity=date(2034, 7, 15), settle=SETTLE, freq=2, calls=[(date(2028, 7, 15), 100.0)],
                  puts=[], style="american", a=0.03, sigma=0.01, steps=96)
        priced = oas.analyse("US", c, oas=0.0125, grids=False, **kw)
        back = oas.analyse("US", c, clean=priced["clean"], **kw)
        self.assertAlmostEqual(back["oas_bp"], 125.0, places=3)
        self.assertEqual(len(back["oas_by_vol"]), len(oas.VOL_GRID))
        o = [g["oas_bp"] for g in back["oas_by_vol"]]
        self.assertTrue(all(x > y for x, y in zip(o, o[1:])))        # higher vol, lower OAS for a callable
        p = [g["clean"] for g in back["price_by_oas"]]
        self.assertTrue(all(x > y for x, y in zip(p, p[1:])))
        self.assertGreater(back["z_spread_bp"], back["oas_bp"])     # Z includes the short call

    def test_ytw(self):
        c = flat(0.03)
        r = oas.analyse("US", c, coupon=0.06, maturity=date(2036, 1, 15), settle=SETTLE, freq=2,
                        calls=[(date(2028, 1, 15), 101.0), (date(2030, 1, 15), 100.0)], puts=[], style="bermudan",
                        a=0.03, sigma=0.01, clean=110.0, grids=False)
        rows = r["ytw"]
        self.assertEqual([x["to"] for x in rows], ["call", "call", "maturity"])
        worst = r["yield_to_worst"]
        self.assertEqual(worst["yield"], min(x["yield"] for x in rows))
        self.assertEqual(worst["to"], "call")                       # premium bond: worst to a call

    def test_schedule_and_coupons(self):
        self.assertEqual(oas.parse_schedule("2030-01-01:101, 2029-01-01"), [(date(2029, 1, 1), 100.0), (date(2030, 1, 1), 101.0)])
        with self.assertRaises(ValueError):
            oas.parse_schedule("2030-13-01:100")
        self.assertAlmostEqual(oas.coupon_amount("US", 0.05, 2), 2.5)
        self.assertAlmostEqual(oas.coupon_amount("BR", 0.10, 2), 100 * (1.1 ** 0.5 - 1))
        d = oas.describe("US", 0.05, date(2027, 1, 15), date(2026, 4, 15), 2)
        self.assertAlmostEqual(d["accrued0"], 2.5 * 90 / 181, delta=0.02)

    def test_realized_vol(self):
        pts = [0.04 + (0.0005 if i % 2 else 0) for i in range(40)]
        self.assertAlmostEqual(oas.realized_normal_vol(pts), 0.0005 * math.sqrt(252), delta=1e-5)
        self.assertIsNone(oas.realized_normal_vol([0.04] * 5))


HINT = {"sigma": 0.01, "source": None, "label": "default", "estimated": False}


@mock.patch.object(oas, "sigma_hint", return_value=HINT)
class Route(unittest.TestCase):
    def test_route_example_and_errors(self, _hint):
        c = flat(0.04)
        with mock.patch.object(oas, "curve_for", return_value=(c, {"name": "flat", "source": "test", "date": "2026-01-15"})):
            r = oas.h_oas({"market": "US", "steps": "60"})
            self.assertTrue(r["example"])
            self.assertTrue(r["callable"])
            self.assertEqual(r["style"], "american")
            self.assertIn("oas_by_vol", r)
            r2 = oas.h_oas({"market": "US", "maturity": "2035-06-15", "coupon": "4.5", "calls": "2029-06-15:100",
                            "price": "97", "sigma": "1.2", "steps": "60"})
            self.assertAlmostEqual(r2["clean"], 97.0, places=6)
            self.assertIsNotNone(r2["oas_bp"])
            self.assertEqual(r2["model"]["sigma_from"], "user")
            for bad in ({"market": "XX"}, {"maturity": "2000-01-01"}, {"freq": "3"}, {"style": "x"}, {"coupon": "abc"}):
                with self.assertRaises(ValueError):
                    oas.h_oas(bad)

    def test_route_br_clock(self, _hint):
        c = flat(0.13)
        with mock.patch.object(oas, "curve_for", return_value=(c, {"name": "DI1", "source": "test"})):
            r = oas.h_oas({"market": "BR", "maturity": "2031-01-02", "coupon": "12", "calls": "2028-01-03:100",
                           "oas": "50", "steps": "60"})
            self.assertEqual(r["market"], "BR")
            self.assertAlmostEqual(r["oas_bp"], 50.0, places=9)


if __name__ == "__main__":
    unittest.main()
