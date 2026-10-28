"""W custom columns: catalogue and per-ticker extras merged from the B3 list and COMP metrics (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from unittest import mock

from personalbb_worker import monitorfields


class MonitorFieldsTest(unittest.TestCase):
    def test_catalogue_has_price_and_fundamental_columns_once(self):
        keys = [f["key"] for f in monitorfields.catalogue()]
        self.assertEqual(len(keys), len(set(keys)))
        for k in ("last", "r1d", "spark", "sector", "market_cap", "pe", "pvp", "dy", "roe", "ev_ebitda"):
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


if __name__ == "__main__":
    unittest.main()
