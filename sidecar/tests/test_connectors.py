"""Offline tests for market routing, crypto pair parsing and connector status."""

import unittest

import _isolation  # noqa: F401  (temp state/data dirs before importing the worker)

from personalbb_worker import connectors, markets
from personalbb_worker.sources import crypto
from personalbb_worker.sources.cvm import _qlabel


class RoutingTest(unittest.TestCase):
    def test_route(self):
        self.assertIsNone(markets.route("PETR4"))
        r = markets.route("aapl.us")
        self.assertEqual((r.market, r.symbol, r.id), ("US", "AAPL", "AAPL.US"))
        r = markets.route("BTC.CRYPTO")
        self.assertEqual((r.market, r.symbol, r.id), ("CRYPTO", "BTC-USD", "BTC-USD.CRYPTO"))
        self.assertEqual(markets.route("ETH-BRL.CR").id, "ETH-BRL.CRYPTO")

    def test_crypto_normalize(self):
        self.assertEqual(crypto.normalize("btc"), "BTC-USD")
        self.assertEqual(crypto.normalize("BTCBRL"), "BTC-BRL")
        self.assertEqual(crypto.normalize("SOLUSDT"), "SOL-USDT")
        self.assertEqual(crypto.normalize("eth/eur"), "ETH-EUR")

    def test_quarter_label(self):
        self.assertEqual(_qlabel("2026-06-30"), "2T26")
        self.assertEqual(_qlabel("2025-12-31"), "4T25")


class ConnectorTest(unittest.TestCase):
    def test_status_never_contains_secret_values(self):
        rows = connectors.status()
        self.assertTrue({"brapi", "edgar", "tiingo", "coinbase", "binance"} <= {c["id"] for c in rows})
        for c in rows:
            self.assertNotIn("value", c)
            self.assertIn(c["state"], {"ok", "idle", "needs_key", "error", "manual"})

    def test_sec_contact_must_have_email(self):
        with self.assertRaises(ValueError):
            connectors.set_key("edgar", "just a name")

    def test_unknown_and_keyless(self):
        with self.assertRaises(LookupError):
            connectors.set_key("nope", "x")
        with self.assertRaises(ValueError):
            connectors.set_key("coinbase", "x")

    def test_disable_blocks_network_and_shows_off(self):
        from personalbb_worker import config, net
        mode = config.MODE
        config.MODE = "live"
        try:
            connectors.set_enabled("coinbase", False)
            row = next(c for c in connectors.status() if c["id"] == "coinbase")
            self.assertEqual((row["state"], row["enabled"]), ("off", False))
            with self.assertRaisesRegex(net.SourceError, "desativado"):
                net._require_online("Coinbase")
            net._require_online("Binance")  # others unaffected
            connectors.set_enabled("coinbase", True)
            self.assertTrue(next(c for c in connectors.status() if c["id"] == "coinbase")["enabled"])
            net._require_online("Coinbase")
        finally:
            connectors.set_enabled("coinbase", True)
            config.MODE = mode
        with self.assertRaises(LookupError):
            connectors.set_enabled("nope", False)


if __name__ == "__main__":
    unittest.main()
