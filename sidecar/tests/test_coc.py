"""COC: scenario shapes, the per-bond analysis (risk, carry/roll, spreads) and the routes (fixtures)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import unittest
from datetime import date
from unittest import mock

from personalbb_worker import coc, config, ratesmath as M


class Pure(unittest.TestCase):
    def test_twist(self):
        self.assertEqual(coc.twist_bp(1, 1), -25.0)
        self.assertEqual(coc.twist_bp(30, 1), 25.0)
        self.assertAlmostEqual(coc.twist_bp(6, 1), 0.0, places=12)       # midpoint of 2..10
        self.assertAlmostEqual(coc.twist_bp(4, -1), 12.5, places=12)     # flattener: short end up
        self.assertAlmostEqual(coc.scenario_shock(10, 25, 1), 0.005, places=12)   # bear steepener at 10Y: +50 bp
        self.assertEqual(coc.twist_bp(5, 0), 0.0)

    def test_analyse_zero_on_flat_curve(self):
        curve = M.curve_from_zeros([(0.25, 0.10), (5, 0.10)], "ann")
        flows = [(2.0, 1000.0)]
        a = coc.analyse(flows, 0.11, curve, "ann", 0.25, 1.10 ** 0.25, 0.10, 0.10, 1000.0)
        self.assertAlmostEqual(a["price"], 1000 / 1.11 ** 2, places=9)
        self.assertAlmostEqual(a["z_spread_bp"], 100.0, places=5)
        self.assertAlmostEqual(a["i_spread_bp"], 100.0, places=9)
        self.assertAlmostEqual(a["roll"], 0.0, places=9)                 # flat curve: no roll-down
        p0 = 1000 / 1.11 ** 2
        self.assertAlmostEqual(a["carry"], p0 * (1.11 ** 0.25 - 1.10 ** 0.25), places=9)
        self.assertAlmostEqual(a["scenarios"]["P0"], a["total_pct"], places=12)
        self.assertLess(a["scenarios"]["P+100"], a["scenarios"]["P0"])
        self.assertGreater(a["asw_bp"], 0)

    def test_analyse_roll_down(self):
        # upward curve: 2y 11 %, 1.75y 10.5 % → the bond's yield rolls 50 bp lower, price up
        flows = [(2.0, 1000.0)]
        a = coc.analyse(flows, 0.115, None, "ann", 0.25, 1.0, 0.11, 0.105, 1000.0)
        self.assertAlmostEqual(a["y_roll"], 0.11, places=12)
        self.assertAlmostEqual(a["roll"], 1000 / 1.11 ** 1.75 - 1000 / 1.115 ** 1.75, places=9)
        self.assertNotIn("z_spread_bp", a)

    def test_matured_inside_horizon(self):
        a = coc.analyse([(0.1, 1000.0)], 0.1, None, "ann", 0.25, 1.0, 0.1, None, 1000.0)
        self.assertIsNone(a["carry"])
        self.assertIsNone(a["scenarios"])

    def test_br_flows(self):
        fl = coc.br_flows("LTN", date(2029, 1, 1), date(2026, 12, 11))
        self.assertEqual(len(fl), 1)
        self.assertEqual(fl[0][1], 1000.0)
        self.assertGreater(fl[0][0], 2.0)


class Routes(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(config, "MODE", "fixtures")
        p.start()
        self.addCleanup(p.stop)

    def test_br(self):
        r = coc.h_coc({"market": "BR", "months": "3"})
        nominal = [x for x in r["rows"] if x["kind"] in ("LTN", "NTN-F")]
        self.assertTrue(nominal)
        x = nominal[-1]
        for k in ("price", "modified", "convexity", "dv01", "z_spread_bp", "i_spread_bp", "asw_bp"):
            self.assertIsNotNone(x[k], k)
        self.assertIn("contracts_per_1000", x["hedge"])
        self.assertEqual(len(r["scenarios"]), len(coc.SCENARIOS))
        with self.assertRaises(ValueError):
            coc.h_coc({"market": "BR", "months": "2"})

    def test_us_and_history(self):
        r = coc.h_coc({"market": "US", "months": "6"})
        ten = next(x for x in r["rows"] if x["symbol"] == "UST10Y")
        self.assertAlmostEqual(ten["price"], 100.0, places=8)            # par bond
        self.assertAlmostEqual(ten["hedge"]["ratio"], 1.0, places=12)
        self.assertIsNotNone(ten["carry"])
        h = coc.h_history({"market": "US", "tenor": "10", "years": "1"})
        self.assertTrue(h["points"])
        with self.assertRaises(ValueError):
            coc.h_coc({"market": "JP"})


if __name__ == "__main__":
    unittest.main()
