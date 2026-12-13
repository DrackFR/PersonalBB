"""FWCM: forward matrix from each market's curve, surface sampling and comparisons (pure + fixtures routes)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import math
import unittest
from unittest import mock

from personalbb_worker import config, fwcm, ratesmath as M


class Pure(unittest.TestCase):
    def test_us_flat_par_matrix(self):
        tenors = [["6 Mo", 0.5], ["1 Yr", 1], ["2 Yr", 2], ["5 Yr", 5], ["10 Yr", 10]]
        c = fwcm.us_zero_curve(tenors, [4.0] * 5)
        m = fwcm.matrix(c, "US", "par", starts=[0, 1, 2], tenors=[1, 3, 8])
        for row in m:
            for r in row["rates"]:
                self.assertAlmostEqual(r, 4.0, places=8)       # flat par curve → every forward par rate is 4 %
        z = fwcm.matrix(c, "US", "zero", starts=[2], tenors=[3])
        self.assertAlmostEqual(z[0]["rates"][0], 4.0, places=8)  # semiannual compounding, flat

    def test_eu_continuous_to_annual(self):
        c = fwcm.eu_zero_curve([(1, 3.0), (2, 3.0), (5, 3.0)])
        m = fwcm.matrix(c, "EU", "zero", starts=[1], tenors=[1])
        self.assertAlmostEqual(m[0]["rates"][0], (math.exp(0.03) - 1) * 100, places=9)
        self.assertIsNone(fwcm.matrix(c, "EU", "zero", starts=[3], tenors=[3])[0]["rates"][0])  # past 5Y

    def test_br_is_zero_flat_forward(self):
        c = fwcm.br_zero_curve([(252, 10.0), (504, 12.0)])
        m = fwcm.matrix(c, "BR", "par", starts=[1], tenors=[1])   # BR forces zero
        self.assertAlmostEqual(m[0]["rates"][0], (1.12 ** 2 / 1.10 - 1) * 100, places=9)
        t = fwcm.curve_table(c, "BR", grid=[1, 2, 3])
        self.assertEqual([x["years"] for x in t], [1, 2])
        self.assertIsNone(t[0]["par"])

    def test_sampling_and_spreads(self):
        days = ["2026-11-30", "2026-12-01", "2026-12-04", "2026-12-07", "2026-12-11"]
        self.assertEqual(fwcm.sample_dates(days, "W"), ["2026-12-04", "2026-12-11"])   # Mon 30/11 is in the week of 04/12
        self.assertEqual(fwcm.sample_dates(days, "M"), ["2026-11-30", "2026-12-11"])
        self.assertEqual(fwcm.pick_dates(days, ["2026-12-06", "2026-11-01"]), ["2026-12-04", None])
        s = [{"label": "a", "points": [{"tenor": "2Y", "years": 2, "rate": 4.0}, {"tenor": "5Y", "years": 5, "rate": 4.5}]},
             {"label": "b", "points": [{"tenor": "2Y", "years": 2, "rate": 4.25}, {"tenor": "7Y", "years": 7, "rate": 4.0}]}]
        sp = fwcm.spreads(s)
        self.assertEqual(sp[0]["points"], [{"tenor": "2Y", "years": 2, "bp": 25.0}])


class Routes(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(config, "MODE", "fixtures")
        p.start()
        self.addCleanup(p.stop)

    def test_matrix_routes(self):
        for region in ("US", "EU", "BR"):
            r = fwcm.h_fwcm({"region": region})
            self.assertEqual(len(r["matrix"]), len(fwcm.STARTS))
            self.assertTrue(any(x is not None for x in r["matrix"][0]["rates"]))
            self.assertTrue(r["curve"])
        with self.assertRaises(ValueError):
            fwcm.h_fwcm({"region": "JP"})
        with self.assertRaises(ValueError):
            fwcm.h_fwcm({"region": "US", "kind": "fwd"})

    def test_surface_and_compare(self):
        s = fwcm.h_surface({"region": "US", "years": "1", "step": "M"})
        self.assertTrue(12 <= len(s["dates"]) <= 13)
        self.assertEqual(len(s["values"][0]), len(s["tenors"]))
        c = fwcm.h_compare({"region": "EU"})
        self.assertEqual(len(c["series"]), 4)
        self.assertEqual(len(c["spreads"]), 3)
        r = fwcm.h_compare({"regions": "US,EU"})
        self.assertEqual([x["region"] for x in r["series"]], ["US", "EU"])
        self.assertTrue(all(p["bp"] is not None for p in r["spreads"][0]["points"]))
        with self.assertRaises(ValueError):
            fwcm.h_compare({"regions": "US,XX"})


class SwapRegions(unittest.TestCase):
    """Swap curves (swapcurves.py, DTCC SDR) as regions of FWCM / GC3D / ICVS, fixtures mode."""

    def setUp(self):
        p = mock.patch.object(config, "MODE", "fixtures")
        p.start()
        self.addCleanup(p.stop)

    def test_swap_table_from_sessions(self):
        sess = [{"date": "2026-12-10", "curves": {"USD-SOFR": {"2Y": {"rate": 4.6, "n": 3}}}},
                {"date": "2026-12-11", "curves": {"EUR-ESTR": {"2Y": {"rate": 2.8, "n": 3}}}}]
        t = fwcm.swap_table_from(sess, "USD-SOFR")
        self.assertEqual(list(t["rows"]), ["2026-12-10"])
        self.assertEqual(t["rows"]["2026-12-10"][fwcm.SWAP_TENORS.index("2Y")], 4.6)

    def test_forward_matrix_of_a_swap_curve(self):
        r = fwcm.h_fwcm({"region": "usd-sofr"})
        self.assertTrue(r["swap"])
        self.assertEqual(r["par_freq"], 1)
        spot = r["matrix"][0]["rates"]
        self.assertTrue(all(x is not None for x in spot[:6]))
        r10 = fwcm.SW.h_curve({"id": "USD-SOFR"})["tenors"]
        par10 = next(x["rate"] for x in r10 if x["tenor"] == "10Y")
        self.assertAlmostEqual(spot[fwcm.TENORS.index(10)], par10, places=4)  # spot-start par = the curve's own 10Y

    def test_surface_and_compare_with_swaps(self):
        s = fwcm.h_surface({"region": "EUR-ESTR", "step": "D"})
        self.assertGreater(len(s["dates"]), 200)
        self.assertEqual(s["kind"], "swap (DTCC)")
        c = fwcm.h_compare({"region": "GBP-SONIA"})
        self.assertEqual(len(c["series"]), 4)
        self.assertTrue(all(sp["points"] for sp in c["spreads"]))
        r = fwcm.h_compare({"regions": "US,USD-SOFR"})
        self.assertEqual([x["region"] for x in r["series"]], ["US", "USD-SOFR"])
        ten = next(p for p in r["spreads"][0]["points"] if p["years"] == 10)
        self.assertIsNotNone(ten["bp"])                                   # 10Y swap spread vs the Treasury


if __name__ == "__main__":
    unittest.main()
