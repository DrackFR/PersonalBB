"""Series arithmetic of the energy screens (energymath.py)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import unittest
from datetime import date

from personalbb_worker import energymath as m


class Math(unittest.TestCase):
    def test_changes_against_the_right_references(self):
        obs = {"2025-12-31": 50.0, "2025-12-02": 40.0, "2026-11-27": 80.0, "2026-12-03": 90.0, "2026-12-04": 99.0, "2026-12-01": None}
        got = m.changes(obs)
        self.assertEqual((got["date"], got["last"]), ("2026-12-04", 99.0))
        self.assertEqual(got["d"], 9.0)
        self.assertAlmostEqual(got["w_pct"], (99 / 80 - 1) * 100)
        self.assertEqual(got["ytd"], 49.0)
        self.assertEqual(got["y"], 59.0)   # the last observation on or before the same day one year earlier
        self.assertIsNone(m.changes({})["last"])
        self.assertIsNone(m.changes({"2026-01-01": 1.0})["d"])

    def test_percent_of_a_negative_base_is_blank(self):
        self.assertIsNone(m.changes({"2026-01-01": -2.0, "2026-01-02": 4.0})["d_pct"])

    def test_band_of_the_same_week_in_past_years(self):
        obs = {"2021-12-03": 10.0, "2022-12-02": 20.0, "2023-12-01": 30.0, "2024-12-06": 40.0, "2025-12-05": 50.0, "2020-12-04": 999.0}
        got = m.band5(obs, "2026-12-04")
        self.assertEqual((got["n"], got["min"], got["max"], got["avg"]), (5, 10.0, 50.0, 30.0))
        self.assertEqual(m.band5({"2025-06-01": 1.0}, "2026-12-04"), {"avg": None, "min": None, "max": None, "n": 0})
        self.assertEqual(m.band5({"2023-02-28": 7.0}, "2024-02-29")["n"], 1)   # 29 February

    def test_combine_needs_every_leg(self):
        a, b = {"d1": 3.0, "d2": 4.0, "d3": None}, {"d2": 1.0, "d3": 5.0}
        self.assertEqual(m.combine([a, b], lambda x, y: x - y), {"d2": 3.0})
        self.assertEqual(m.combine([], lambda: 0), {})

    def test_thin_keeps_the_last_point_and_months_back(self):
        rows = [[i, i] for i in range(2001)]
        out = m.thin(rows, 500)
        self.assertLessEqual(len(out), 501)
        self.assertEqual(out[-1], [2000, 2000])
        self.assertEqual(m.months_back(0, date(2026, 1, 15)), "2026-01")
        self.assertEqual(m.months_back(2, date(2026, 1, 15)), "2025-11")


if __name__ == "__main__":
    unittest.main()
