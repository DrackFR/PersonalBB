"""SOVM: rating scale, the country rows (spreads, ratings, debt) and the routes (fixtures); DLIB search."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import unittest
from unittest import mock

from personalbb_worker import config, dlib, sovm


class Pure(unittest.TestCase):
    def test_rating_score(self):
        self.assertEqual(sovm.rating_score("AAA"), 1)
        self.assertEqual(sovm.rating_score("Aaa"), 1)
        self.assertEqual(sovm.rating_score("BB"), 12)
        self.assertEqual(sovm.rating_score("Ba1"), 11)
        self.assertEqual(sovm.rating_score("SD"), 22)
        self.assertEqual(sovm.rating_score("BBB- (*-)"), 10)
        self.assertIsNone(sovm.rating_score(""))
        self.assertIsNone(sovm.rating_score("NR"))

    def test_build_rows(self):
        series = {"DE": [("2026-09-01", 3.3), ("2026-10-01", 3.4)], "US": [("2026-09-01", 5.0), ("2026-10-01", 5.1)],
                  "IT": [("2026-09-01", 4.6), ("2026-10-01", 4.7)]}
        ratings = {"SP": {"Italy": {"rating": "BBB+", "outlook": "Stable", "date": "2026-04-01"}},
                   "MOODYS": {"Italy": {"rating": "Baa2"}}, "FITCH": {}}
        debt = {"ITA": {"2025": 135.0, "2026": 137.9}}
        daily = {"US": ("2026-12-11", 4.88, "Treasury par"), "BR": ("2026-12-11", 14.35, "DI1")}
        rows = {r["iso"]: r for r in sovm.build_rows(series, ratings, debt, daily)}
        it = rows["IT"]
        self.assertAlmostEqual(it["vs_de_bp"], 130.0, places=9)
        self.assertAlmostEqual(it["vs_us_bp"], -40.0, places=9)
        self.assertAlmostEqual(it["d1m_bp"], 10.0, places=9)
        self.assertIsNone(it["d12m_bp"])
        self.assertAlmostEqual(it["rating_score"], (8 + 9) / 2, places=12)
        self.assertEqual(it["debt_gdp"], 137.9)
        br = rows["BR"]
        self.assertIsNone(br["y10"])
        self.assertAlmostEqual(br["daily"]["vs_us_bp"], (14.35 - 4.88) * 100, places=9)
        order = [r["iso"] for r in sovm.build_rows(series, ratings, debt, daily)]
        self.assertLess(order.index("US"), order.index("IT"))          # sorted by spread vs UST, widest first


class Routes(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(config, "MODE", "fixtures")
        p.start()
        self.addCleanup(p.stop)

    def test_routes(self):
        r = sovm.h_sovm({})
        self.assertEqual(len(r["rows"]), len(sovm.COUNTRIES))
        h = sovm.h_history({"country": "it", "years": "2"})
        self.assertTrue(h["points"])
        self.assertIsNotNone(h["points"][-1]["vs_de_bp"])
        with self.assertRaises(ValueError):
            sovm.h_history({"country": "BR"})
        f = sovm.h_futures({})
        self.assertEqual(len(f["rows"]), len(sovm.FUTURES))
        self.assertTrue(f["unavailable"])


class Dlib(unittest.TestCase):
    def test_search(self):
        all_rows = dlib.h_dlib({})["rows"]
        self.assertEqual(len(all_rows), len(dlib.ENTRIES))
        self.assertTrue(all(e["family"] in dlib.FAMILIES and e["source"].startswith("https://") for e in all_rows))
        self.assertTrue(all(k in dlib.FIELDS for e in all_rows for k in e["fields"]))
        self.assertLessEqual({"B3-DI1", "CME-SR3", "CME-ZQ", "CBOT-ZN", "EUREX-FGBL"}, {e["id"] for e in dlib.h_dlib({"family": "fut"})["rows"]})
        self.assertEqual([e["id"] for e in dlib.h_dlib({"q": "sonia"})["rows"]], ["GBP-SONIA-OIS", "ICE-SONIA3M"])
        self.assertIn("BRL-DIxPRE", [e["id"] for e in dlib.h_dlib({"q": "du/252 zero-coupon"})["rows"]])
        with self.assertRaises(ValueError):
            dlib.h_dlib({"family": "CDS"})


if __name__ == "__main__":
    unittest.main()
