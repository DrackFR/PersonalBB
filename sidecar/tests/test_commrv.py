"""CRVP: crush and parity arithmetic, percentiles, week alignment, routes in fixtures mode."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import commrv, config
from personalbb_worker.net import SourceError


class MathTests(unittest.TestCase):
    def test_crush_and_parity(self):
        self.assertAlmostEqual(commrv.crush(300, 50, 1100), 300 * 0.022 + 50 * 0.11 - 11)
        self.assertAlmostEqual(commrv.oil_share(300, 50), 5.5 / 12.1)
        self.assertIsNone(commrv.div(1, 0))
        equivalent, premium = commrv.mill_parity(3000.0, 5.0, 20.0)
        self.assertAlmostEqual(equivalent, 3000 / 5 / 3567 * 100)
        self.assertAlmostEqual(premium, 20.0 / equivalent - 1)

    def test_percentile_z_and_the_five_year_window(self):
        start = date(2016, 1, 4)
        series = [((start + timedelta(weeks=i)).isoformat(), float(i)) for i in range(520)]
        got = commrv.describe(series)
        self.assertEqual(got["value"], 519.0)
        self.assertEqual(got["pct"], 1.0)
        self.assertGreater(got["z"], 1.5)
        self.assertGreater(got["mean5"], got["mean"])
        self.assertEqual((got["min"], got["max"], got["n"]), (0.0, 519.0, 520))
        short = commrv.describe(series[:5])
        self.assertIsNone(short["pct"])
        self.assertIsNone(short["z"])
        self.assertIsNone(commrv.describe([]))
        monthly = commrv.describe([(f"2025-{m:02d}", float(m)) for m in range(1, 13)] + [(f"2026-{m:02d}", float(m)) for m in range(1, 13)])
        self.assertEqual(monthly["n"], 24)
        self.assertEqual(monthly["pct5"], 1.0)

    def test_weeks_are_aligned_even_when_the_dates_differ(self):
        bars = {"A": [("2026-12-07", 10.0), ("2026-11-30", 9.0)], "B": [("2026-12-11", 5.0)]}
        self.assertEqual(commrv.weekly_join(bars, ("A", "B")), [("2026-12-11", [10.0, 5.0])])
        self.assertEqual(commrv.weekly_join(bars, ("A", "C")), [])
        items = commrv.futures_items({"ZS=F": [("2026-12-07", 1100.0)], "ZC=F": [("2026-12-07", 440.0)]})
        self.assertEqual([(i["id"], i["value"]) for i in items], [("soy_corn", 2.5)])

    def test_pump_ratio_series(self):
        cells = {"ETANOL": {"2026-12-06": {"BR": [9.0, 2]}, "2026-11-29": {"BR": [0, 0]}},
                 "GASOLINA": {"2026-12-06": {"BR": [13.0, 2]}, "2026-11-29": {"BR": [6, 1]}}}
        got = commrv.pump_item(cells)
        self.assertEqual(got["n"], 1)
        self.assertAlmostEqual(got["value"], round(4.5 / 6.5, 4))
        self.assertIsNone(commrv.pump_item({}))


class RouteTests(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(config, "MODE", "fixtures")
        patch.start()
        self.addCleanup(patch.stop)

    def test_overview(self):
        got = commrv.overview({})
        ids = {i["id"] for i in got["items"]}
        self.assertEqual(got["errors"], [])
        self.assertTrue({"soy_crush", "cattle_corn", "arabica_robusta", "urea_maize", "pump_parity", "mill_parity"} <= ids)
        for item in got["items"]:
            self.assertTrue({"id", "group", "pt", "en", "unit", "value", "date", "source", "pct", "series"} <= set(item), item["id"])

    def test_a_failing_source_only_drops_its_ratios(self):
        with mock.patch.object(commrv, "_bars", mock.Mock(side_effect=SourceError("Yahoo Finance", "fora"))):
            got = commrv.overview({})
        self.assertTrue(got["errors"])
        self.assertIn("urea_maize", {i["id"] for i in got["items"]})
        self.assertNotIn("soy_crush", {i["id"] for i in got["items"]})


if __name__ == "__main__":
    unittest.main()
