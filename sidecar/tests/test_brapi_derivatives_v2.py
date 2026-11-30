import _isolation  # noqa: F401

import unittest
from unittest.mock import patch

from personalbb_worker import brapifirst, futures, ledger
from personalbb_worker.sources import brapi_futopts, brapi_options


class BrapiDerivativesV2Test(unittest.TestCase):
    def test_futures_option_routes_forward_the_documented_parameters(self):
        for route, (required, optional) in brapi_futopts.ROUTES.items():
            q = dict.fromkeys((required + " " + optional).split(), "test")
            with self.subTest(route=route), patch.object(brapi_options, "endpoint") as fetch:
                brapi_futopts.query(route, {**q, "refresh": "1", "unknown": "omit"})
                key = required.split()[0]
                fetch.assert_called_once_with(route, {**q, key: "TEST"}, "TEST", True,
                                              family="futures/options")

    def test_equity_positions_history_includes_expiry_and_strike(self):
        q = {"symbol": "petra30", "expirationDate": "2027-01-15", "strike": "30", "sortOrder": "asc"}
        with patch.object(brapi_options, "endpoint") as fetch:
            brapi_futopts.query("positions/history", q, future=False)
        fetch.assert_called_once_with("positions/history", {**q, "symbol": "PETRA30"}, "PETRA30", False,
                                      family="options")

    def test_position_dates_preserve_more_recent_chain_oi(self):
        chain = {"date": "2027-01-12", "series": [
            {"symbol": "PETRA30", "strike": 30, "oi_date": "2027-01-11", "open_interest": 80},
        ]}
        payload = {"source": "brapi", "positions": [
            {"symbol": "PETRA30", "strike": 30, "openInterest": 0, "openInterestDate": "2027-01-10"},
        ]}
        with patch.object(brapi_options, "endpoint", return_value=payload):
            brapi_options.enrich_positions(chain, "PETR4", "2027-01-15")
            self.assertEqual(chain["series"][0]["open_interest"], 80)
            payload["positions"][0]["openInterestDate"] = "2027-01-11"
            brapi_options.enrich_positions(chain, "PETR4", "2027-01-15")
            self.assertEqual(chain["series"][0]["open_interest"], 0)

    def test_short_futures_are_included_in_portfolio(self):
        with patch.object(brapifirst, "portfolio_tickers", return_value=[]), \
             patch.object(ledger, "positions", return_value={"positions": [{"ticker": "DOLM27", "qty": -2}]}), \
             patch.object(brapi_futopts, "query", return_value={"expirations": ["2027-06-01"]}), \
             patch.object(futures, "h_quotes", return_value={"quotes": [{"symbol": "DOLM27"}], "source": "brapi"}):
            out = futures.h_derivatives_portfolio({"scope": "portfolio"})
        self.assertEqual(out["futures"], [{"symbol": "DOLM27"}])
        self.assertEqual(out["expirations"], [{"underlying": "DOL", "expirations": ["2027-06-01"]}])
        self.assertEqual(out["unresolved"], [])

    def test_portfolio_does_not_expose_nonportfolio_queries(self):
        with self.assertRaises(ValueError):
            futures.h_derivatives_portfolio({"tickers": "PETR4"})


if __name__ == "__main__":
    unittest.main()
