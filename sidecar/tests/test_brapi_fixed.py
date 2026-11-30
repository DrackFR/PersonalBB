"""Request contracts and point-in-time checks for the fixed-income/FII integration."""
import _isolation  # noqa: F401

import unittest
from unittest.mock import patch

from personalbb_worker import ai_exposure, config, debentures, tesouro
from personalbb_worker.net import SourceError
from personalbb_worker.sources import brapi_debentures, brapi_fii, brapi_tesouro


class BrApiFixedTest(unittest.TestCase):
    def test_debenture_filter_passthrough(self):
        query = dict.fromkeys(brapi_debentures.FILTERS, "value")
        with patch.object(config, "BRAPI_TOKEN", "test"), patch.object(brapi_debentures, "_get", return_value={}) as get:
            out = debentures.h_brapi_list({**query, "unrelated": "ignore", "refresh": "1"})
        get.assert_called_once_with("v2/debentures/list", query, brapi_debentures.SOURCE)
        self.assertEqual(out["source_used"], "brapi")

    def test_fii_cache_keys_follow_parameter_surface(self):
        with patch.object(brapi_fii, "_cached", return_value={"raw": {}}) as cached:
            for endpoint, keys in brapi_fii.API_PARAMS.items():
                with self.subTest(endpoint=endpoint):
                    params = dict.fromkeys(keys.split(), "example")
                    brapi_fii.endpoint(endpoint, {**params, "unknown": "ignore"})
                    args = cached.call_args.args
                    self.assertEqual(args[2:4], (f"v2/fii/{endpoint}", params))
            brapi_fii.endpoint("portfolio", {"symbols": "HGLG11", "allVersions": "true"})
            first = cached.call_args.args[0]
            brapi_fii.endpoint("portfolio", {"symbols": "HGLG11", "allVersions": "false"})
            self.assertNotEqual(first, cached.call_args.args[0])

    def test_delivery_cutoff_uses_exact_version_and_never_promotes_unknown(self):
        first = {"symbol": "HGLG11", "referenceDate": "2026-06-30", "cnpj": "123", "version": 1}
        rows = [first, {**first, "version": 2}, {**first, "version": 3}]
        with patch.object(brapi_fii, "_delivery_dates", return_value={
            ("123", "2026-06-30", "1"): "2026-07-25",
            ("123", "2026-06-30", "2"): "2026-09-01",
        }):
            result = brapi_fii._filter_filings("portfolio", {"fiis": rows}, "2026-08-01")
        self.assertEqual(result["fiis"], [{**first, "deliveryDate": "2026-07-25"}])
        self.assertEqual(result["unverifiedVersions"], 1)

    def test_treasury_indicators_fall_back_to_list(self):
        fixture = brapi_tesouro.fixture_titles()
        symbol = fixture["titles"][0]["symbol"]
        with patch.object(config, "BRAPI_TOKEN", "test"), patch.object(
            brapi_tesouro, "indicators", side_effect=SourceError("brapi", "HTTP 503", 503)
        ), patch.object(brapi_tesouro, "titles", return_value=fixture):
            out = tesouro.current([symbol])
        self.assertEqual(out["source_used"], "fallback")
        self.assertIn("503", out["brapi_error"])
        self.assertEqual(out["titles"], [fixture["titles"][0]])

    def test_income_portfolio_is_personal_and_uses_open_positions(self):
        self.assertEqual(ai_exposure.ROUTES["debentures"][r"^/api/income-portfolio$"], ai_exposure.PERSONAL)
        with patch.object(debentures.brapifirst, "portfolio_tickers", return_value=[]) as positions:
            out = debentures.h_income_portfolio({"scope": "portfolio"})
        positions.assert_called_once_with(("BRL",))
        self.assertEqual(out["rows"], [])
