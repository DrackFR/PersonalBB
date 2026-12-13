"""ILBE: breakeven arithmetic, US rows from par tables, BR swap history budget (pure + fixtures routes)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import json
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, ilbe, store


class Pure(unittest.TestCase):
    def test_fisher_and_forward(self):
        self.assertAlmostEqual(ilbe.fisher(14.0, 7.5), (1.14 / 1.075 - 1) * 100, places=12)   # 6.0465 %
        self.assertIsNone(ilbe.fisher(None, 7.5))
        # 5y at 2 %, 10y at 2.5 % → 5y5y = (1.025^10 / 1.02^5)^(1/5) − 1 = 3.00245 %
        self.assertAlmostEqual(ilbe.fwd_breakeven(2.0, 5, 2.5, 10), ((1.025 ** 10 / 1.02 ** 5) ** 0.2 - 1) * 100, places=12)
        self.assertAlmostEqual(ilbe.fwd_breakeven(2.0, 5, 2.5, 10), 3.00245, places=5)
        self.assertIsNone(ilbe.fwd_breakeven(2.0, 10, 2.5, 5))

    def test_us_rows(self):
        nominal = {"tenors": [["5 Yr", 5], ["10 Yr", 10], ["2 Yr", 2]], "rows": {"2026-12-11": [4.73, 4.88, 4.74]}}
        real = {"tenors": [["5 YR", 5], ["10 YR", 10]], "rows": {"2026-12-10": [2.64, 2.79]}}
        rows = ilbe.us_rows(nominal, real, "2026-12-11")      # real taken on or before the day
        self.assertEqual([r["years"] for r in rows], [5, 10])
        self.assertAlmostEqual(rows[0]["bei"], 2.09, places=9)
        self.assertAlmostEqual(rows[1]["bei_fisher"], (1.0488 / 1.0279 - 1) * 100, places=9)

    def test_swap_file_budget(self):
        day = date(2026, 12, 11)
        kv = {"swap:b3:20261211": json.dumps({"date": "2026-12-11", "curves": {"PRE": [], "DIC": []}})}
        budget = [0]
        with mock.patch("personalbb_worker.swaps.session_file") as fetch, mock.patch.object(store, "kv_get", side_effect=kv.get):
            self.assertEqual(ilbe._swap_file(day, budget)["date"], "2026-12-11")   # cached: no download
            self.assertIsNone(ilbe._swap_file(date(2026, 12, 4), budget))           # not cached, no budget
            fetch.assert_not_called()
            fetch.return_value = {"date": "2026-12-04", "curves": {}}
            budget = [1]
            self.assertEqual(ilbe._swap_file(date(2026, 12, 4), budget)["date"], "2026-12-04")
            self.assertEqual(budget, [0])


class Inflation(unittest.TestCase):
    def test_uk_table(self):
        ser = {"IUDSNZC": [("2026-11-10", 4.0), ("2026-12-10", 4.1)], "IUDMNZC": [("2026-12-10", 4.5)], "IUDLNZC": [("2026-12-10", 5.0)],
               "IUDSRZC": [("2026-12-10", 0.8)], "IUDMRZC": [("2026-12-10", 1.2)],
               "IUDSIZC": [("2026-11-10", 3.2), ("2026-12-10", 3.3)], "IUDMIZC": [("2026-12-10", 3.4)], "IUDLIZC": []}
        t = ilbe.uk_table(ser, 1)
        self.assertEqual(t["date"], "2026-12-10")
        r5, r10, r20 = t["rows"]
        self.assertAlmostEqual(r5["bei"], 3.3)
        self.assertAlmostEqual(r5["d1M"], 10.0)
        self.assertIsNone(r20["real"])
        self.assertIsNone(r20["bei"])
        self.assertAlmostEqual(t["fwd5y5y"], ilbe.fwd_breakeven(3.3, 5, 3.4, 10))
        with self.assertRaises(LookupError):
            ilbe.uk_table({}, 1)

    def test_swap_history(self):
        sess = [{"date": "2026-12-10", "inflation": {"USD-CPI": {"5Y": {"rate": 2.5, "n": 3}, "10Y": {"rate": 2.6, "n": 2}}}},
                {"date": "2026-12-11", "inflation": {"USD-CPI": {"5Y": {"rate": 2.55, "n": 3}}}}]
        h = ilbe.swap_history(sess, "USD-CPI")
        self.assertEqual([p["date"] for p in h["5Y"]], ["2026-12-10", "2026-12-11"])
        self.assertEqual(len(h["5y5y"]), 1)
        self.assertEqual(h["2Y"], [])


class Routes(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(config, "MODE", "fixtures")
        p.start()
        self.addCleanup(p.stop)

    def test_us(self):
        r = ilbe.h_ilbe({"region": "US", "years": "1"})
        self.assertEqual([x["years"] for x in r["rows"]], [5, 7, 10, 20, 30])
        self.assertIsNotNone(r["fwd5y5y"])
        self.assertTrue(r["history"]["10"])
        self.assertEqual(r["swaps"]["rows"][0]["id"], "USD-CPI")
        ten = next(x for x in r["rows"] if x["years"] == 10)
        self.assertIsNotNone(ten["swap"])
        self.assertAlmostEqual(ten["swap_basis_bp"], (ten["swap"] - ten["bei_fisher"]) * 100)

    def test_uk(self):
        r = ilbe.h_ilbe({"region": "UK", "years": "1"})
        self.assertEqual([x["years"] for x in r["gilts"]["rows"]], [5, 10, 20])
        self.assertIsNotNone(r["gilts"]["fwd5y5y"])
        self.assertEqual(r["swaps"]["rows"][0]["id"], "GBP-RPI")

    def test_indices(self):
        r = ilbe.h_indices({})
        self.assertEqual(r["rows"][0]["name"], "IMA-B")
        self.assertTrue(r["rows"][0]["linker"])
        self.assertAlmostEqual(r["rows"][0]["duration_years"], 1660 / 252)
        self.assertIn("IMA-B", r["history"])

    def test_br_and_eu(self):
        r = ilbe.h_ilbe({"region": "BR", "points": "4"})
        self.assertEqual(r["errors"], {})
        sw = r["swaps"]
        self.assertTrue(all(x["bei"] is not None for x in sw["rows"]))
        self.assertEqual(len(sw["history"]["360"]), 4)
        self.assertIn("rows", r["titles"])
        e = ilbe.h_ilbe({"region": "EU"})
        self.assertEqual([x["id"] for x in e["swaps"]["rows"]], ["EUR-HICPX", "EUR-FRCPI"])
        self.assertTrue(e["swaps"]["history"]["EUR-HICPX"]["5y5y"])
        self.assertEqual([x["years"] for x in e["real"]], [2, 5, 10, 20, 30])
        with self.assertRaises(ValueError):
            ilbe.h_ilbe({"region": "XX"})


if __name__ == "__main__":
    unittest.main()
