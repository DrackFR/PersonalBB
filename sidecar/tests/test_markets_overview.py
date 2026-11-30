"""WEI returns from history and MOST liquidity filter / rankings (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date
from unittest import mock

from personalbb_worker import movers, worldmarkets


class WorldReturnsTest(unittest.TestCase):
    def test_returns_from_last_close_before_each_start(self):
        h = [("2025-12-30", 100.0), ("2025-12-31", 110.0), ("2026-09-26", 120.0), ("2026-10-27", 125.0)]
        r = worldmarkets.returns(h, 132.0, date(2026, 10, 28))
        self.assertAlmostEqual(r["rytd"], 132 / 110 - 1)   # last close of the previous year
        self.assertAlmostEqual(r["r1m"], 132 / 120 - 1)    # last close on/before 2026-09-27
        self.assertIsNone(r["r1y"])                        # history starts after 2025-10-28

    def test_no_price_no_returns(self):
        self.assertEqual(worldmarkets.returns([], None, date(2026, 10, 28)), {"r1m": None, "rytd": None, "r1y": None})

    def test_without_token_only_free_symbols(self):
        with mock.patch.object(worldmarkets.config, "BRAPI_TOKEN", ""), \
                mock.patch.object(worldmarkets, "quotes", return_value={"^BVSP": {"last": 1.0, "pct": 0.01}}) as q, \
                mock.patch.object(worldmarkets, "history", return_value=[]):
            d = worldmarkets.h_wei({})
        self.assertEqual(sorted(q.call_args[0][0]), ["BTC-USD", "^BVSP"])
        self.assertTrue(d["limited"])


class MoversTest(unittest.TestCase):
    rows = [
        {"ticker": "AAAA3", "close": 10.0, "change_pct": 0.05, "volume": 1_000_000, "market_cap": 1e9},
        {"ticker": "BBBB3", "close": 10.0, "change_pct": -0.08, "volume": 2_000_000, "market_cap": 2e9},
        {"ticker": "CCCC3", "close": 10.0, "change_pct": 0.30, "volume": 3, "market_cap": 1e9},       # illiquid
        {"ticker": "DDDD3F", "close": 10.0, "change_pct": 0.40, "volume": 9_000_000, "market_cap": 1e9},  # fractional lot
        {"ticker": "EEEE3", "close": 10.0, "change_pct": 0.10, "volume": 1_000_000, "market_cap": 1e7},   # tiny company
        {"ticker": "FFFF3", "close": 10.0, "change_pct": None, "volume": 1_000_000, "market_cap": 1e9},   # no trade
    ]

    def test_liquidity_filter(self):
        self.assertEqual([r["ticker"] for r in movers.liquid(self.rows, "stock")], ["AAAA3", "BBBB3"])

    def test_rankings(self):
        r = movers.rank(movers.liquid(self.rows, "stock"))
        self.assertEqual([x["ticker"] for x in r["gainers"]], ["AAAA3"])
        self.assertEqual([x["ticker"] for x in r["losers"]], ["BBBB3"])
        self.assertEqual([x["ticker"] for x in r["active"]], ["BBBB3", "AAAA3"])  # by traded value

    def test_universe_pages_and_cache(self):
        pages = [{"stocks": [{"stock": "AAAA3", "close": 1, "change": 2.5, "volume": 1, "market_cap": 1, "sector": "X"}], "hasNextPage": True},
                 {"stocks": [{"stock": "BBBB3", "close": 1, "change": -1.0, "volume": 1, "market_cap": 1}], "hasNextPage": False}]
        movers.store.db().execute("DELETE FROM kv WHERE k LIKE 'movers:%'")
        # the v1 list, pinned to the no-token path whatever test key the machine holds (v2: test_brapi_v2_stocks)
        with mock.patch.object(movers.config, "BRAPI_TOKEN", None), mock.patch.object(movers, "get_json", side_effect=pages) as g:
            u = movers.universe("stock")
            movers.universe("stock")
        self.assertEqual(g.call_count, 2)  # two pages, then cached
        self.assertEqual([x["ticker"] for x in u], ["AAAA3", "BBBB3"])
        self.assertAlmostEqual(u[0]["change_pct"], 0.025)


if __name__ == "__main__":
    unittest.main()
