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

    def test_br_and_eu(self):
        r = ilbe.h_ilbe({"region": "BR", "points": "4"})
        self.assertEqual(r["errors"], {})
        sw = r["swaps"]
        self.assertTrue(all(x["bei"] is not None for x in sw["rows"]))
        self.assertEqual(len(sw["history"]["360"]), 4)
        self.assertIn("rows", r["titles"])
        e = ilbe.h_ilbe({"region": "EU"})
        self.assertFalse(e["available"])
        with self.assertRaises(ValueError):
            ilbe.h_ilbe({"region": "XX"})


if __name__ == "__main__":
    unittest.main()
