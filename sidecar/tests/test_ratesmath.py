"""ratesmath: compounding, bootstrap, forwards, bond risk, carry/roll, spreads and hedges — hand-checked numbers."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import math
import unittest

from personalbb_worker import ratesmath as M


class Compounding(unittest.TestCase):
    def test_round_trip(self):
        for comp in ("ann", "cont", 2, 12):
            d = M.df_from_rate(0.07, 3.5, comp)
            self.assertAlmostEqual(M.rate_from_df(d, 3.5, comp), 0.07, places=12)

    def test_known_values(self):
        self.assertAlmostEqual(M.df_from_rate(0.10, 2, "ann"), 1 / 1.21, places=12)
        self.assertAlmostEqual(M.df_from_rate(0.04, 1, 2), 1 / 1.02 ** 2, places=12)
        self.assertAlmostEqual(M.convert(0.04, 1, 2, "ann"), 1.02 ** 2 - 1, places=12)   # 4.04 %


class Bootstrap(unittest.TestCase):
    def test_flat_par_curve_gives_flat_zero(self):
        c = M.bootstrap_par([(0.25, 0.04), (0.5, 0.04), (1, 0.04), (2, 0.04), (5, 0.04), (10, 0.04)])
        for t in (0.5, 1, 3, 7.5, 10):
            self.assertAlmostEqual(c.zero(t, 2), 0.04, places=10)
        self.assertAlmostEqual(c.df(10), 1.02 ** -20, places=12)

    def test_two_step_by_hand(self):
        # 6M bill 4 %, 1Y par 5 %, 2Y par 6 % (1.5Y par interpolated: 5.5 %)
        c = M.bootstrap_par([(0.5, 0.04), (1, 0.05), (2, 0.06)])
        self.assertAlmostEqual(c.df(0.5), 1 / 1.02, places=12)
        self.assertAlmostEqual(c.df(1), 0.9516977522716404, places=12)      # (1 − 0.025·DF(0.5)) / 1.025
        self.assertAlmostEqual(c.df(1.5), 0.9215255742080821, places=12)
        self.assertAlmostEqual(c.df(2), 0.887758772329831, places=12)
        self.assertAlmostEqual(c.zero(1, 2), 0.05012562429156642, places=12)
        self.assertAlmostEqual(c.zero(2, 2), 0.060422351896025184, places=12)
        self.assertIsNone(c.df(2.5))                                         # no extrapolation

    def test_forwards(self):
        c = M.bootstrap_par([(0.5, 0.04), (1, 0.05), (2, 0.06)])
        self.assertAlmostEqual(M.forward_rate(c, 1, 2, "ann"), 0.0720229210171679, places=12)   # DF1/DF2 − 1
        self.assertAlmostEqual(M.forward_par(c, 1, 1, 2), 0.0706787521421466, places=12)
        # a forward starting today is the spot par rate
        self.assertAlmostEqual(M.forward_par(c, 0, 2, 2), 0.06, places=12)
        m = M.forward_matrix(c, [0, 1], [1, 2], kind="zero", comp="ann")
        self.assertIsNone(m[1][1])                                           # 1y into 2y runs past the curve
        self.assertAlmostEqual(m[0][1], c.zero(2, "ann"), places=12)

    def test_log_linear_is_flat_forward(self):
        c = M.curve_from_zeros([(1, 0.10), (2, 0.12)], "ann")
        f = M.forward_rate(c, 1, 2, "ann")
        self.assertAlmostEqual(f, 1.12 ** 2 / 1.10 - 1, places=12)
        self.assertAlmostEqual(M.forward_rate(c, 1.2, 1.7, "ann"), f, places=12)   # constant inside the interval


class Bonds(unittest.TestCase):
    def test_par_bond_risk(self):
        flows = M.bullet_flows(2, 0.06, 2)
        self.assertEqual(flows, [(0.5, 3.0), (1.0, 3.0), (1.5, 3.0), (2.0, 103.0)])
        r = M.risk(flows, 0.06, 2)
        self.assertAlmostEqual(r["price"], 100.0, places=10)
        self.assertAlmostEqual(r["macaulay"], 1.9143056774473404, places=6)
        self.assertAlmostEqual(r["modified"], 1.8585492014051848, places=6)
        self.assertAlmostEqual(r["dv01"], 1.8585492014051848 * 100 * 1e-4, places=6)
        self.assertGreater(r["convexity"], 0)

    def test_accrued(self):
        self.assertEqual(M.accrued(2.0, 0.06, 2), 0.0)
        self.assertAlmostEqual(M.accrued(1.75, 0.06, 2), 1.5, places=10)   # half a period elapsed

    def test_yield_from_price(self):
        flows = M.bullet_flows(5, 0.05, 2)
        self.assertAlmostEqual(M.yield_from_price(flows, M.price(flows, 0.0437, 2), 2), 0.0437, places=10)

    def test_horizon_zero_coupon_carry(self):
        # LTN-like 2y zero at 11 % (DU/252 annual), 3-month horizon financed at 10 %: carry only, no roll, no shock
        flows = [(2.0, 1000.0)]
        h = 0.25
        r = M.horizon(flows, 0.11, 0.11, 0.11, h, 1.10 ** h, "ann")
        p0 = 1000 / 1.11 ** 2
        self.assertAlmostEqual(r["p0"], p0, places=9)
        self.assertAlmostEqual(r["carry"], p0 * (1.11 ** h - 1.10 ** h), places=9)
        self.assertAlmostEqual(r["roll"], 0.0, places=12)
        self.assertAlmostEqual(r["total"], r["carry"], places=12)

    def test_horizon_roll_and_shock(self):
        flows = [(2.0, 1000.0)]
        r = M.horizon(flows, 0.11, 0.105, 0.115, 0.25, 1.0, "ann")
        p_carry, p_roll, p_end = 1000 / 1.11 ** 1.75, 1000 / 1.105 ** 1.75, 1000 / 1.115 ** 1.75
        self.assertAlmostEqual(r["roll"], p_roll - p_carry, places=9)
        self.assertAlmostEqual(r["shock"], p_end - p_roll, places=9)
        self.assertAlmostEqual(r["total"], p_end - 1000 / 1.11 ** 2, places=9)

    def test_horizon_coupon_inside(self):
        flows = M.bullet_flows(1, 0.06, 2)        # coupon at 0.5 inside a 0.5 horizon
        r = M.horizon(flows, 0.06, 0.06, 0.06, 0.5, 1.0, 2)
        self.assertAlmostEqual(r["coupons"], 3.0, places=12)
        self.assertAlmostEqual(r["p_end"], 103 / 1.03, places=9)


class Spreads(unittest.TestCase):
    def test_z_spread_flat_curve(self):
        curve = M.curve_from_zeros([(0.5, 0.10), (5, 0.10)], "ann")
        flows = [(2.0, 1000.0)]
        dirty = 1000 / 1.11 ** 2                           # 811.6224332440547
        self.assertAlmostEqual(dirty, 811.6224332440547, places=9)
        self.assertAlmostEqual(M.z_spread(flows, curve, dirty, "ann"), 0.01, places=9)
        # multi-flow on a flat curve: z-spread = yield − curve rate
        f2 = [(0.5, 48.80885), (1.0, 48.80885), (1.5, 48.80885), (2.0, 1048.80885)]
        self.assertAlmostEqual(M.z_spread(f2, curve, M.price(f2, 0.115, "ann"), "ann"), 0.015, places=9)
        self.assertIsNone(M.z_spread([(6.0, 100.0)], curve, 50.0))   # past the curve
        self.assertAlmostEqual(M.i_spread(0.115, 0.10), 0.015, places=12)

    def test_asw_par(self):
        curve = M.curve_from_zeros([(1, 0.05), (3, 0.05)], "ann")
        flows = M.bullet_flows(3, 0.05, 1)
        fair = M.price(flows, 0.05, "ann")
        self.assertAlmostEqual(fair, 100.0, places=9)
        self.assertAlmostEqual(M.asw_par(flows, curve, fair), 0.0, places=12)
        ann = 1 / 1.05 + 1 / 1.05 ** 2 + 1 / 1.05 ** 3     # 2.7232480293
        self.assertAlmostEqual(M.asw_par(flows, curve, 99.0), 1.0 / (100 * ann), places=12)

    def test_di1_dv01_and_hedge(self):
        self.assertAlmostEqual(M.di1_pu(0.10, 252), 90909.0909090909, places=6)
        self.assertAlmostEqual(M.di1_dv01(0.10, 252), 8.264462809917354, places=9)
        self.assertAlmostEqual(M.hedge_ratio(826.4462809917354, M.di1_dv01(0.10, 252)), 100.0, places=9)
        self.assertIsNone(M.hedge_ratio(1.0, 0.0))


class Overnight(unittest.TestCase):
    def test_act360_weekend(self):
        fix = [("2026-12-04", 5.0), ("2026-12-07", 6.0)]   # Friday 5 % for 3 days, Monday 6 % for 1 day
        r = M.compounded_average(fix, "2026-12-04", "2026-12-08", 360)
        self.assertAlmostEqual(r["rate"], 5.250625000000175, places=9)
        self.assertEqual(r["days"], 4)
        self.assertIsNone(M.compounded_average(fix, "2026-12-01", "2026-12-08", 360))   # no fixing on/before start

    def test_constant_rate_cdi(self):
        fix = [(f"2026-12-{d:02d}", 10.0) for d in (1, 2, 3, 4, 7)]
        r = M.compounded_bd(fix, "2026-12-01", "2026-12-08")
        self.assertAlmostEqual(r["rate"], 10.0, places=10)
        self.assertEqual(r["days"], 5)
        self.assertAlmostEqual(r["factor"], 1.1 ** (5 / 252), places=12)


if __name__ == "__main__":
    unittest.main()
