"""CARX: auction prices, the country table and the routes (carbonmarket.py)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import socket
import unittest
from unittest import mock

from personalbb_worker import carbonmarket as C, config


class Math(unittest.TestCase):
    def test_auctions_of_a_day_are_weighted_by_volume(self):
        rows = [{"date": "2026-01-07", "price": 70.0, "volume": 3000.0}, {"date": "2026-01-07", "price": 80.0, "volume": 1000.0},
                {"date": "2026-01-08", "price": None, "volume": 5.0}, {"date": "2027-01-07", "price": 90.0, "volume": None}]
        got = C.auction_points(rows)
        self.assertEqual([(p["date"], p["price"], p["volume"]) for p in got], [("2026-01-07", 72.5, 4000.0), ("2027-01-07", 90.0, None)])
        years = C.year_stats(got)
        self.assertEqual((years[0]["year"], years[0]["revenue"], years[0]["auctions"]), ("2026", 290000.0, 1))
        self.assertIsNone(years[1]["revenue"])

    def test_country_table(self):
        co2 = {"rows": {"BRA": {2020: [400e6], 2024: [480e6], 2025: [500e6]}, "USA": {2025: [5000e6]}, "XXX": {2025: [1.0]}}}
        pc = {"rows": {"BRA": {2025: [2.3]}}}
        cov = {"rows": {"USA": {2025: [9.0, 0.0, 9.0]}}}
        rows = C.country_rows(co2, pc, cov)
        self.assertEqual([r["code"] for r in rows], ["USA", "BRA"])
        br = rows[1]
        self.assertEqual((br["mt"], br["per_capita"], br["covered_pct"]), (500.0, 2.3, None))
        self.assertAlmostEqual(br["y_pct"], (500 / 480 - 1) * 100)
        self.assertAlmostEqual(br["y5_pct"], 25.0)
        self.assertEqual(rows[0]["ets_pct"], 9.0)
        self.assertIsNone(rows[0]["y_pct"])
        self.assertIsNone(C.country_rows(co2, None, None)[1]["per_capita"])


class Routes(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(config, "MODE", "fixtures"),
                  mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network used"))):
            p.start()
            self.addCleanup(p.stop)

    def test_every_route_answers(self):
        price = C.h_price({})
        self.assertTrue(price["last"]["last"] and price["years"] and price["fixture"])
        self.assertEqual(price["years"][0]["year"], str(C.FIRST_YEAR))
        self.assertIn("BRA", {r["code"] for r in C.h_countries({})["rows"]})
        cdm = C.h_cdm({})
        self.assertEqual((cdm["registered"], cdm["brazil_total"], cdm["hosts"][0]["id"]), (3, 1, "CN"))
        self.assertEqual(cdm["hosts"][0]["name_pt"], "China")


if __name__ == "__main__":
    unittest.main()
