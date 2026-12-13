"""SND / YASN structured notes: Black-Scholes identities, Monte Carlo limits and the route."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import math
import unittest
from unittest import mock

from personalbb_worker import oas, ratesmath as M, strnotes as S


def flat_df(r):
    return lambda t: math.exp(-r * t)


BASE = {"years": 2.0, "s0": 100.0, "strike": 1.0, "participation": 1.0, "protection": 1.0, "cap": None, "coupon": 0.10,
        "ki": None, "autocall": 1.0, "coupon_barrier": 0.7, "freq": 2, "memory": False}


class BlackScholes(unittest.TestCase):
    def test_parity_and_digital(self):
        s, k, t, r, q, v = 100, 95, 1.5, 0.05, 0.01, 0.3
        c, p = S.bs("call", s, k, t, r, q, v), S.bs("put", s, k, t, r, q, v)
        self.assertAlmostEqual(c - p, s * math.exp(-q * t) - k * math.exp(-r * t), places=10)
        self.assertGreater(S.digital_prob(s, k, t, r, q, v), 0.5)
        self.assertEqual(S.bs("call", 100, 90, 0, 0.05, 0, 0.2), 10)

    def test_ppn(self):
        p = dict(BASE)
        v = S.price_ppn(p, 100, 2, 0.05, 0.0, 0.2)
        self.assertAlmostEqual(v["floor"], 100 * math.exp(-0.1))
        self.assertAlmostEqual(v["option"], S.bs("call", 100, 100, 2, 0.05, 0, 0.2))
        capped = S.price_ppn({**p, "cap": 0.3}, 100, 2, 0.05, 0.0, 0.2)
        self.assertLess(capped["value"], v["value"])
        fp = S.fair_participation(p, 100, 2, 0.05, 0, 0.2, 98.0)
        self.assertAlmostEqual(S.price_ppn({**p, "participation": fp}, 100, 2, 0.05, 0, 0.2)["value"], 98.0, places=9)

    def test_rc_and_digital(self):
        p = dict(BASE)
        rc = S.price_rc(p, 100, 2, 0.05, 0.0, 0.2)
        self.assertAlmostEqual(rc["value"], 120 * math.exp(-0.1) - S.bs("put", 100, 100, 2, 0.05, 0, 0.2), places=10)
        d = S.price_digital(p, 100, 2, 0.05, 0.0, 0.2)
        self.assertAlmostEqual(d["value"], 100 * math.exp(-0.1) + 20 * math.exp(-0.1) * d["probability"], places=10)


class MonteCarlo(unittest.TestCase):
    def test_ki_at_strike_equals_vanilla_put(self):
        p = {**BASE, "ki": 1.0}
        zs = S.normals(40000, 1)
        mc = S.mc_ki_put(p, 100, 2, 0.05, 0, 0.2, zs)
        self.assertAlmostEqual(mc, S.bs("put", 100, 100, 2, 0.05, 0, 0.2), delta=0.25)

    def test_autocall_limits(self):
        df = flat_df(0.05)
        # never called, never knocked in, coupon always paid: a plain coupon bond
        p = {**BASE, "autocall": 100.0, "ki": 0.0, "coupon_barrier": 0.0}
        v = S.value("AUTOCALL", p, 100, 0.25, df, 0.0, S.normals(400, 4))
        bond = sum(5 * df(t) for t in (0.5, 1, 1.5, 2)) + 100 * df(2)
        self.assertAlmostEqual(v["value"], bond, places=9)
        self.assertEqual(v["call_prob"], [0, 0, 0, 0])
        # always called at the first date (barrier 0): 100 + coupon at 6 months
        p2 = {**BASE, "autocall": 0.0, "ki": 0.0, "coupon_barrier": 0.0}
        v2 = S.value("AUTOCALL", p2, 100, 0.25, df, 0.0, S.normals(400, 4))
        self.assertAlmostEqual(v2["value"], 105 * df(0.5), places=9)
        self.assertAlmostEqual(v2["expected_life"], 0.5)

    def test_analyse_and_payoff(self):
        r = S.analyse("PPN", dict(BASE), 0.2, flat_df(0.05), 0.0, 98.0)
        self.assertGreater(r["delta_1pct"], 0)
        self.assertGreater(r["vega_1pt"], 0)
        self.assertAlmostEqual(r["margin"], 98.0 - r["value"])
        self.assertIn("fair_participation", r)
        self.assertEqual(S.payoff("RC", dict(BASE), 0.8), 20 + 80)
        self.assertEqual(S.payoff("DIGITAL", dict(BASE), 1.1), 120)
        self.assertEqual(S.payoff("PPN", {**BASE, "cap": 0.2}, 1.5), 120)


class Route(unittest.TestCase):
    def test_route(self):
        c = M.Curve([(t / 4, math.exp(-0.1 * t / 4)) for t in range(1, 81)])
        with mock.patch.object(oas, "curve_for", return_value=(c, {"name": "DI1", "source": "test"})), \
                mock.patch.object(S, "PATHS", 2000):
            r = S.h_notes({})
            self.assertEqual(r["structure"], "PPN")
            self.assertEqual(r["vol_from"], "default")
            a = S.h_notes({"structure": "AUTOCALL", "years": "3", "vol": "30", "coupon": "14", "freq": "2"})
            self.assertEqual(len(a["call_prob"]), 6)
            self.assertIsNotNone(a["stderr"])
            self.assertEqual(a["vol_from"], "user")
            rc = S.h_notes({"structure": "RC", "ki": "70", "vol": "25"})
            self.assertLess(rc["value"], rc["floor"])
            for bad in ({"structure": "X"}, {"market": "EU"}, {"freq": "3"}, {"years": "50"}):
                with self.assertRaises(ValueError):
                    S.h_notes(bad)


if __name__ == "__main__":
    unittest.main()
