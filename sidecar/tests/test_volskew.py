import _isolation  # noqa: F401

import unittest
from unittest import mock

from personalbb_worker import config, volskew


def quote(day, expiry, side, strike, iv, du=20):
    return {"trade_date": day, "expiration": expiry, "side": side, "strike": strike, "iv": iv, "spot": 100.0, "du": du}


class PureTest(unittest.TestCase):
    def test_skew_without_extrapolation(self):
        row = volskew.skew_row([(0.8, 0.50), (1.0, 0.30), (1.2, 0.20)], None)
        self.assertAlmostEqual(row["iv90"], 0.40)
        self.assertAlmostEqual(row["iv110"], 0.25)
        self.assertAlmostEqual(row["skew_90_110"], 0.15)
        self.assertAlmostEqual(row["atm_iv"], 0.30)
        row = volskew.skew_row([(0.95, 0.32), (1.05, 0.28)], 0.31)
        self.assertEqual((row["iv90"], row["iv110"], row["skew_90_110"], row["atm_iv"]), (None, None, None, 0.31))

    def test_capture_history_uses_the_otm_side_of_the_nearest_expiry(self):
        rows = [quote("2026-04-01", "2026-04-17", "put", 80, 0.50), quote("2026-04-01", "2026-04-17", "put", 100, 0.90),
                quote("2026-04-01", "2026-04-17", "call", 100, 0.30), quote("2026-04-01", "2026-04-17", "call", 120, 0.20),
                quote("2026-04-01", "2026-04-17", "call", 80, 0.90),       # in the money: ignored
                quote("2026-04-01", "2026-05-15", "put", 80, 0.99, du=40),  # a later expiry
                quote("2026-04-01", "2026-04-03", "put", 80, 0.99, du=2),   # too close
                quote("2026-04-02", "2026-04-17", "call", 100, 0.30)]       # one quote: no skew that day
        out = volskew.capture_history(rows)
        self.assertEqual([(r["date"], r["expiry"]) for r in out], [("2026-04-01", "2026-04-17")])
        self.assertAlmostEqual(out[0]["skew_90_110"], 0.15)

    def test_spread_view(self):
        out = volskew.spread_view({"iv": [0.30, 0.25, 0.40], "rv": [0.20, None, 0.20]})
        self.assertAlmostEqual(out["spread"][0], 0.10)
        self.assertIsNone(out["spread"][1])
        self.assertAlmostEqual(out["spread_stats"]["mean"], 0.15)
        self.assertAlmostEqual(out["ratio"], 2.0)
        self.assertGreater(out["spread_levels"]["p1"], out["spread_levels"]["mean"])
        empty = volskew.spread_view({"iv": [], "rv": []})
        self.assertEqual((empty["spread"], empty["ratio"], empty["spread_levels"]["mean"]), ([], None, None))

    def test_parameters(self):
        for bad in ({"period": "3M"}, {"rv_n": 2}):
            with self.assertRaises(ValueError):
                volskew.vcmp("VIX", **bad)
        with self.assertRaises(ValueError):
            volskew.h_skew({"n": "50"}, "DEMO3")

    def test_vcmp_keeps_the_first_name_when_the_second_fails(self):
        def side(name, period, rv_n):
            if name == "BAD":
                raise LookupError("no history")
            return {"name": name, "errors": []}
        with mock.patch.object(volskew, "vol_side", side):
            out = volskew.vcmp("AAA", vs="BAD")
            self.assertIsNone(out["vs"])
            self.assertEqual(out["errors"], ["BAD: no history"])
            self.assertIsNone(volskew.vcmp("AAA", vs="aaa")["vs"])


class FixturesTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(config, "MODE", "fixtures")
        p.start()
        self.addCleanup(p.stop)

    def test_skew_of_the_demo_chain(self):
        out = volskew.h_skew({}, "DEMO3")
        self.assertEqual((out["market"], out["fixture"], out["history"]), ("B3", True, []))
        self.assertTrue(any(e["skew_90_110"] is not None or e["rr25"] is not None for e in out["expiries"]))

    def test_vcmp_of_the_demo_shows_realised_only(self):
        out = volskew.h_vcmp({"period": "1Y"}, "DEMO3")
        main = out["main"]
        self.assertEqual((main["name"], main["iv"], main["spread"]), ("DEMO3", [], []))
        self.assertNotIn("poller", main)


if __name__ == "__main__":
    unittest.main()
