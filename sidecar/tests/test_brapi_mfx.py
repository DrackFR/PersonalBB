import _isolation
from datetime import date
import unittest
from unittest.mock import patch

from personalbb_worker import brapi_mfx_routes, config
from personalbb_worker.sources import bcb, brapi_mfx


class BrapiMfxTest(unittest.TestCase):

    def test_request_forwards_only_documented_parameters(self):
        payload = {"coins": []}
        with patch.object(config, "MODE", "live"), patch.object(config, "BRAPI_TOKEN", "test"), \
             patch.object(brapi_mfx.brapi_pro, "_get", return_value=payload) as get, \
             patch.object(brapi_mfx.kvcache, "cached", side_effect=lambda key, ttl, fetch: (fetch(), "today", False)):
            out = brapi_mfx.request("crypto", coin="BTC", currency="BRL", interval="1h", range="5d", scope="tickers")
        get.assert_called_once_with("v2/crypto", {"coin": "BTC", "currency": "BRL", "interval": "1h", "range": "5d"}, "brapi crypto")
        self.assertEqual(out["source_used"], "brapi")

    def test_fixture_catalogue_does_not_call_provider(self):
        with patch.object(config, "MODE", "fixtures"), patch.object(brapi_mfx.brapi_pro, "_get") as get:
            with self.assertRaises(brapi_mfx.brapi_pro.TokenMissing):
                brapi_mfx.request("macro/available")
        get.assert_not_called()

    def test_fx_reverse_inverts_and_swaps_sides(self):
        with patch.object(brapi_mfx, "request", side_effect=[
            {"currencies": [{"name": "USD-BRL"}]},
            {"currency": [{"fromCurrency": "USD", "toCurrency": "BRL", "bidPrice": "5",
                           "askPrice": "5.2", "updatedAtTimestamp": "1770415348"}],
             "stale": False, "ingested_at": "today"},
        ]):
            out = brapi_mfx.fx_quote("BRL", "USD")
        self.assertEqual((out["bid"], out["ask"]), (1 / 5.2, 1 / 5))

    def test_macro_uses_only_matching_units(self):
        fallback = {"obs": []}
        with patch.object(config, "MODE", "live"), patch.object(config, "BRAPI_TOKEN", "test"), \
             patch.object(brapi_mfx, "request", return_value={"results": [
                 {"slug": "cdi", "unit": "percentPerYear", "frequency": "daily"}]}), \
             patch.object(bcb, "series", return_value=fallback):
            out = bcb.market_series("12", 1)
        self.assertEqual(out["source_used"], "fallback")
        self.assertIn("catalogo", out["brapi_error"])

    def test_macro_matching_observations(self):
        rows = [{"date": date.today().isoformat(), "value": 0.05}]
        with patch.object(config, "MODE", "live"), patch.object(config, "BRAPI_TOKEN", "test"), \
             patch.object(brapi_mfx, "request", side_effect=[
                 {"results": [{"slug": "cdi", "unit": "percentPerDay", "frequency": "daily"}]},
                 {"results": [{"series": {"slug": "cdi"}, "observations": rows}],
                  "stale": False, "ingested_at": "today"},
             ]):
            out = bcb.market_series("12", 1)
        self.assertEqual(out["source_used"], "brapi")
        self.assertEqual(out["obs"], rows)

    def test_portfolio_converts_only_at_available_rates(self):
        positions = {"positions": [{"ticker": "A.US", "currency": "USD", "qty": 2, "last": 4}]}
        with patch.object(brapi_mfx_routes.ledger, "positions", return_value=positions), \
             patch.object(brapi_mfx_routes, "_convert", return_value={"price": 5, "source_used": "brapi"}):
            out = brapi_mfx_routes.handle("currency", {"scope": "portfolio"})
        self.assertEqual(out["value_brl"], 40)
        self.assertEqual(out["rows"][0]["fx"]["source_used"], "brapi")
