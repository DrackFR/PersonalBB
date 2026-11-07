"""Perpetuals as securities (<SYM>.PERP): Polymarket Perps parsing, venue resolution, prices into price_bar, the live
block of DES and the PERP listing (no network: get_json and the Hyperliquid snapshot are mocked; the shapes match one
live call each on 2026-11-07)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from unittest import mock

from personalbb_worker import markets, perps, store
from personalbb_worker.sources import hyperliquid as hl
from personalbb_worker.sources import pmperps as pm

INSTR = [{"instrument_id": 97, "instrument_type": "perpetual", "category": "pre_ipo", "symbol": "ANT-USD", "display_symbol": "ANT-USD",
          "base_asset": "ANT", "quote_asset": "pUSD", "funding_interval": "1h", "max_leverage": 10, "price_decimals": 1,
          "ui_live_time": 1793291690273, "close_only": False},
         {"instrument_id": 1, "category": "index", "symbol": "SP500-USD", "display_symbol": "USA500-USD", "base_asset": "SP500",
          "quote_asset": "pUSD", "funding_interval": "1h", "max_leverage": 50},
         {"category": "equity", "symbol": "NOID-USD"}, "junk"]
TICKERS = [{"instrument_id": 97, "symbol": "ANT-USD", "index_price": "1575.2", "mark_price": "1576.7", "last_price": "1576.5",
            "mid_price": "1576.7", "open_interest": "267.07196", "long_count": 174, "short_count": 91, "funding_rate": "0.00002192",
            "next_funding": 1794088800000, "timestamp": 1794087235184}]
MARKETS = {"markets": [{"instrument_id": 97, "symbol": "ANT-USD", "mark_price": "1576.7", "open_price": "1587.7", "volume": "2721129.43"}]}
KLINES = {"data": [[1793318400000, "1806.9", "1914.2", "1664.9", "1719.7", "3689.06431", 5904],
                   [1793232000000, "1806.4", "1826.9", "1788.4", "1809.2", "941.35309", 1450],
                   [1793404800000, "1719", "1801.8", "1702.4", "0", "1", 1], "junk"]}
HL_ROWS = [{"coin": "io:ANTH", "dex": "io", "symbol": "ANTH", "mark": 1574.7, "oracle": 1574.8, "prev": 1596.6, "mid": 1574.7,
            "funding_1h": 0.0000125, "premium": 0, "oi": 100.0, "oi_usd": 157470.0, "vol_usd": 26261579.0, "delisted": False,
            "max_leverage": 10, "only_isolated": False},
           {"coin": "vntl:ANTHROPIC", "dex": "vntl", "symbol": "ANTHROPIC", "mark": 1619.3, "oracle": 1619.3, "prev": 1619.3, "mid": None,
            "funding_1h": 0, "premium": 0, "oi": 0, "oi_usd": 0, "vol_usd": 0, "delisted": True, "max_leverage": 3, "only_isolated": True},
           {"coin": "BTC", "dex": "", "symbol": "BTC", "mark": 75634.0, "oracle": 75655.0, "prev": 75820.0, "mid": 75634.0,
            "funding_1h": 0.0000125, "premium": 0, "oi": 1.0, "oi_usd": 75634.0, "vol_usd": 1e9, "delisted": False,
            "max_leverage": 40, "only_isolated": False}]


def fake_get(url, source, timeout=30, headers=None):
    if "/info/instruments" in url:
        return INSTR
    if "/info/tickers" in url:
        return TICKERS
    if "/info/markets" in url:
        return MARKETS
    if "/info/klines" in url:
        return KLINES
    raise AssertionError(url)


def _clear():
    conn = store.db()
    conn.execute("DELETE FROM kv WHERE k LIKE 'pmp:%' OR k LIKE 'perp:%'")
    conn.execute("DELETE FROM price_bar WHERE ticker LIKE '%.PERP'")
    conn.commit()


class PerpsTest(unittest.TestCase):
    def setUp(self):
        _clear()
        self.p = [mock.patch.object(pm, "get_json", side_effect=fake_get),
                  mock.patch.object(hl, "all_markets", return_value=(HL_ROWS, {}, {})),
                  mock.patch.object(hl, "perp_dexs", return_value=["", "io", "vntl"]),
                  mock.patch.object(hl, "markets", side_effect=lambda dex: {"rows": [r for r in HL_ROWS if r["dex"] == dex],
                                                                             "ingested_at": "2026-11-07T18:00:00", "stale": False})]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()

    def test_instruments_skip_malformed(self):
        self.assertEqual([i["symbol"] for i in pm.instruments()], ["ANT-USD", "SP500-USD"])
        self.assertEqual(pm.find("USA500")["symbol"], "SP500-USD")  # display symbol works too

    def test_klines_sorted_and_skip_bad_bars(self):
        rows = pm.klines(97, "1d", 0, 1)
        self.assertEqual([r[0] for r in rows], [1793232000000, 1793318400000])
        self.assertAlmostEqual(rows[0][4], 1809.2)
        with self.assertRaises(ValueError):
            pm.klines(97, "2d", 0)

    def test_resolution_order_and_explicit_venues(self):
        self.assertEqual(perps.resolve("ANT")["venue"], "PM")                 # Polymarket first
        self.assertEqual(perps.resolve("ANTH")["coin"], "io:ANTH")            # else a live Hyperliquid market
        self.assertEqual(perps.resolve("IO-ANTH")["coin"], "io:ANTH")         # DEX prefix
        self.assertEqual(perps.resolve("HL-BTC")["coin"], "BTC")              # main DEX
        with self.assertRaises(LookupError):
            perps.resolve("ANTHROPIC")                                        # delisted on vntl: not offered
        with self.assertRaises(LookupError):
            perps.resolve("PM-ANTH")

    def test_route_security_and_quote(self):
        r = markets.route("ant.perp")
        self.assertEqual((r.market, r.id), ("PERP", "ANT.PERP"))
        v = markets.security_view(r)
        s = v["security"]
        self.assertEqual((s["class"], s["category"], s["underlying"], s["currency"]), ("PERP", "pre_ipo", "Anthropic", "USD"))
        self.assertAlmostEqual(v["quote"]["price"], 1576.7)                   # the mark now, not the daily close
        self.assertAlmostEqual(v["quote"]["change_pct"], (1576.7 / 1587.7 - 1) * 100)
        self.assertAlmostEqual(v["perp"]["oracle"], 1575.2)
        self.assertAlmostEqual(v["perp"]["oi_usd"], 267.07196 * 1576.7)

    def test_prices_store_daily_bars(self):
        p = markets.prices(markets.route("ANT.PERP"))
        self.assertEqual([b["date"] for b in p["bars"]], ["2026-10-29", "2026-10-30"])
        self.assertEqual(p["sources"], ["Polymarket Perps"])
        self.assertEqual(p["errors"], [])

    def test_listing_both_venues_and_filter(self):
        d = perps.listing()
        ids = [r["id"] for r in d["rows"]]
        self.assertIn("ANT.PERP", ids)
        self.assertIn("IO-ANTH.PERP", ids)
        self.assertIn("HL-BTC.PERP", ids)
        self.assertNotIn("VNTL-ANTHROPIC.PERP", ids)                          # delisted
        ant = next(r for r in d["rows"] if r["id"] == "ANT.PERP")
        self.assertEqual((ant["venue"], ant["symbol"], ant["name"]), ("Polymarket", "ANT-USD", "Anthropic"))
        self.assertEqual([r["id"] for r in perps.listing(category="pre_ipo")["rows"]], ["IO-ANTH.PERP", "ANT.PERP"])  # by 24 h volume

    def test_fin_refuses(self):
        with self.assertRaises(LookupError):
            markets.fin(markets.route("ANT.PERP"), {})


if __name__ == "__main__":
    unittest.main()
