"""AGEX: the exposure map is consistent, filters and price marks."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)
import unittest
from unittest import mock

from personalbb_worker import agri, commexp, config


class MapTests(unittest.TestCase):
    def test_every_exposure_names_a_known_commodity_and_role(self):
        tickers = [t for t, _, _ in commexp.COMPANIES]
        self.assertEqual(len(tickers), len(set(tickers)))
        for ticker, name, exposures in commexp.COMPANIES:
            self.assertRegex(ticker, r"^[A-Z]{4}\d{1,2}$")
            self.assertTrue(name and exposures)
            for commodity, role in exposures.items():
                self.assertIn(commodity, commexp.COMMODITIES, ticker)
                self.assertIn(role, commexp.ROLES, ticker)
        for key, (_, _, _, crop) in commexp.COMMODITIES.items():
            self.assertTrue(crop is None or crop in agri.CROPS, key)
            self.assertTrue(commexp.select(key), key)

    def test_price_marks_leave_missing_series_blank(self):
        data = {"Soybeans": {"unit": "$/mt", "obs": {"2025-11": 400.0, "2026-11": 500.0}}, "Gold": {"unit": "$/toz", "obs": {"2026-11": 1.0}}}
        marks = commexp.price_marks(data)
        self.assertAlmostEqual(marks["SOJA"]["change_1y"], 0.25)
        self.assertIsNone(marks["OURO"]["change_1y"])
        self.assertNotIn("MILHO", marks)


class RouteTests(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(config, "MODE", "fixtures")
        patch.start()
        self.addCleanup(patch.stop)

    def test_filters(self):
        self.assertEqual([c["ticker"] for c in commexp.overview({"ticker": "slce3.sa"})["companies"]], ["SLCE3"])
        wheat = commexp.overview({"commodity": "trigo"})
        self.assertIn("MDIA3", [c["ticker"] for c in wheat["companies"]])
        self.assertEqual(wheat["prices"], {})
        with self.assertRaises(ValueError):
            commexp.overview({"commodity": "XYZ"})
        with self.assertRaises(LookupError):
            commexp.overview({"ticker": "WEGE3"})


if __name__ == "__main__":
    unittest.main()
