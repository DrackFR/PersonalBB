"""W custom columns: catalogue and per-ticker extras merged from the B3 list and COMP metrics (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from unittest import mock

from personalbb_worker import monitorfields


class MonitorFieldsTest(unittest.TestCase):
    def test_catalogue_has_price_and_fundamental_columns_once(self):
        keys = [f["key"] for f in monitorfields.catalogue()]
        self.assertEqual(len(keys), len(set(keys)))
        for k in ("last", "open", "high", "low", "prev", "time", "high52", "low52", "rvol", "avg_volume20", "r1d", "spark", "sector", "market_cap", "pe", "pvp", "dy", "roe", "ev_ebitda"):
            self.assertIn(k, keys)

    def test_extras_only_for_b3_and_only_requested(self):
        lst = [{"ticker": "PETR4", "sector": "Energy", "subsector": "Oil", "market_cap": 7e11, "volume": 10, "close": 50.0}]
        rec = {"PETR4": {"ticker": "PETR4", "data": {}}}
        with mock.patch.object(monitorfields.movers, "universe", side_effect=[lst, [], []]), \
                mock.patch.object(monitorfields.comps.brapi_pro, "fundamentals", return_value={"records": rec, "missing": [], "errors": []}), \
                mock.patch.object(monitorfields.comps, "metrics", return_value={"pe": 5.0, "dy": 0.07, "roe": 0.2}):
            out = monitorfields.extras(["PETR4", "AAPL.US"], ["pe", "sector", "traded", "last"])
        self.assertEqual(set(out), {"PETR4"})
        self.assertEqual(out["PETR4"], {"pe": 5.0, "sector": "Energy", "traded": 500.0})

    def test_nothing_requested_no_calls(self):
        with mock.patch.object(monitorfields.movers, "universe") as u:
            self.assertEqual(monitorfields.extras(["PETR4"], ["last", "r1d"]), {})
        u.assert_not_called()

    def test_consensus_from_yahoo_for_any_market(self):
        rows = {"AAPL.US": {"ticker": "AAPL.US", "target_mean": 330.0, "forward_pe": 31.2, "buy_pct": 0.6},
                "MSFT.US": {"ticker": "MSFT.US", "error": "no data"}}
        with mock.patch("personalbb_worker.analyst.batch", return_value=rows) as b:
            out = monitorfields.extras(["AAPL.US", "MSFT.US", "BTC.CRYPTO"], ["target_mean", "forward_pe", "last"])
        b.assert_called_once_with(["AAPL.US", "MSFT.US"])  # crypto is never asked
        self.assertEqual(out["AAPL.US"], {"target_mean": 330.0, "forward_pe": 31.2})
        self.assertNotIn("MSFT.US", out)
        with mock.patch("personalbb_worker.analyst.batch", return_value={"NVDA.US": {"ticker": "NVDA.US", "recommendation": "strong_buy"}}) as b, \
                mock.patch.object(monitorfields.movers, "universe", return_value=[]), \
                mock.patch.object(monitorfields.comps.brapi_pro, "fundamentals", side_effect=RuntimeError("no token")):
            out = monitorfields.extras(["NVDA"], ["recommendation"])  # a bare US ticker is asked as NVDA.US
        b.assert_called_once_with(["NVDA.US"])
        self.assertEqual(out["NVDA"], {"recommendation": "strong_buy"})
        keys = {f["key"] for f in monitorfields.catalogue()}
        self.assertTrue({"forward_pe", "eps_fy1", "eps_rev_30d", "buy_pct"} <= keys)


if __name__ == "__main__":
    unittest.main()
