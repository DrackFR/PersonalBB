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


class ShareTests(unittest.TestCase):
    def test_product_lines_name_their_commodities(self):
        cases = {"Iron Ore Pellets": ("MINERIO",), "Natural Gas": ("GAS",), "Crude oil and natural gas": ("GAS", "PETROLEO"),
                 "Refined petroleum products": ("PETROLEO",), "Copper": ("COBRE",), "Potash": ("FERTILIZANTE",),
                 "Service and other": (), "Golden Arches": ()}
        for label, want in cases.items():
            self.assertEqual(commexp.line_commodities(label), want, label)

    def test_shares_add_up_and_say_when_a_line_is_shared(self):
        got = commexp.shares_of([{"share": 0.6, "commodities": ["SOJA", "MILHO"]}, {"share": 0.3, "commodities": []},
                                 {"share": None, "commodities": ["SOJA"]}])
        self.assertEqual(got, {"by_commodity": {"SOJA": 0.6, "MILHO": 0.6}, "covered": 0.6, "shared": ["MILHO", "SOJA"]})
        self.assertEqual(commexp.shares_of([])["covered"], None)

    def test_brapi_year_and_sec_report_become_lines(self):
        b3 = commexp.b3_lines({"years": [
            {"fiscalYear": 2024, "periodEnd": "2024-12-31", "activities": [{"activity": "mining.copper", "share": 1.0, "value": 1}]},
            {"fiscalYear": 2025, "periodEnd": "2025-12-31", "currency": "BRL",
             "segments": [{"activity": "mining.iron_ore", "activityLabel": "Minério de ferro", "source": {"url": "u"}}],
             "activities": [{"activity": "mining.iron_ore", "share": 0.65, "value": 2}, {"activity": "other", "share": 0.35, "value": 1}]}]})
        self.assertEqual((b3["fiscal_year"], b3["lines"][0]["label"], b3["lines"][0]["commodities"], b3["url"]),
                         (2025, "Minério de ferro", ["MINERIO"], "u"))
        sec = commexp.sec_lines({"period_end": "2025-12-31", "currency": "USD", "form": "10-K", "products": {"rows": []},
                                 "segments": {"rows": [{"label": "Upstream", "value": 5, "share": 0.5}]}})
        self.assertEqual(sec["lines"][0]["commodities"], ["PETROLEO"])
        self.assertIsNone(commexp.b3_lines({"years": []}))

    def test_fixtures_and_bad_input(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            got = commexp.shares({"tickers": "vale3, XOM"})
        self.assertEqual(list(got["results"]), ["VALE3", "XOM"])
        self.assertEqual(got["results"]["VALE3"]["by_commodity"], {"MINERIO": 0.7})
        with self.assertRaises(ValueError):
            commexp.shares({"tickers": " "})

    def test_a_missing_brapi_token_is_reported_not_raised(self):
        with mock.patch.object(config, "MODE", "live"), \
             mock.patch("personalbb_worker.sources.brapi_stocks.revenue_sources", side_effect=RuntimeError("no token")), \
             mock.patch.object(commexp.secsegments, "read", side_effect=LookupError("none")):
            got = commexp.shares({"tickers": "VALE3,ZZZZ"})
        self.assertEqual(got["results"], {})
        self.assertEqual(len(got["errors"]), 2)

    def test_us_companies_name_known_commodities(self):
        for ticker, name, exposures in commexp.US_COMPANIES:
            self.assertTrue(name and exposures, ticker)
            for commodity, role in exposures.items():
                self.assertIn(commodity, commexp.COMMODITIES, ticker)
                self.assertIn(role, commexp.ROLES, ticker)


if __name__ == "__main__":
    unittest.main()
