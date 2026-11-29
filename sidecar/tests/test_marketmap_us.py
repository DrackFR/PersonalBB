"""IMAP (marketmap_us): Wikipedia GICS table parsing, weights (float cap / price), the /api/mmap US payload,
stale fallbacks. No network: the scanner and the wiki fetch are mocked with answers shaped like the live ones
(2026-11-16)."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import time
import unittest
from unittest import mock

from personalbb_worker import marketmap, marketmap_us as U, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import tradingview_scanner as tvs, wikipedia_gics as W

ROWS_WIKI = "\n".join(
    f"|-\n|| {{{{{ex}Symbol|{sym}}}}}\n|| [[{link}]]\n|| {sec} \n|| {sub} \n|| [[Somewhere]] \n|| 2000-01-01 \n|| 0000000001\n|| 1900"
    for ex, sym, link, sec, sub in [
        ("Nasdaq", "AAPL", "Apple Inc.", "Information Technology", "Technology Hardware, Storage & Peripherals"),
        ("Nasdaq", "GOOGL", "Alphabet Inc. (Class A)", "Communication Services", "Interactive Media & Services"),
        ("Nasdaq", "GOOG", "Alphabet Inc. (Class C)", "Communication Services", "Interactive Media & Services"),
        ("Nyse", "BRK.B", "Berkshire Hathaway", "Financials", "Multi-Sector Holdings"),
        ("Nyse", "XOM", "ExxonMobil", "Energy", "Integrated Oil & Gas"),
    ] + [("Nyse", f"Z{i:03d}", f"Filler {i}|Filler", "Materials", "Chemicals") for i in range(400)])
WIKITEXT = ("Intro text.\n{| class=\"wikitable sortable\" id=\"constituents\"\n|-\n![[Ticker symbol|Symbol]]\n"
            "! Security !! [[Global Industry Classification Standard|GICS]] Sector !! GICS Sub-Industry !! Headquarters Location"
            " !! Date added !! [[Central Index Key|CIK]] !! Founded\n" + ROWS_WIKI + "\n|}\n\n== Changes ==\n{| class=\"wikitable\"\n|-\n! x\n|}")
WIKI = {"parse": {"title": W.PAGE, "wikitext": WIKITEXT}}


def tv_row(tk, close, chg, flt, sector="Electronic Technology", industry="Semiconductors", cap=None):
    return {"symbol": f"NASDAQ:{tk}", "name": tk, "description": f"{tk} Inc.", "close": close, "change": chg,
            "float_shares_outstanding": flt, "total_shares_outstanding": flt, "market_cap_basic": cap,
            "sector": sector, "industry": industry, "update_mode": "delayed_streaming_900"}


TV_ROWS = [tv_row("AAPL", 200.0, 1.0, 10.0), tv_row("GOOGL", 100.0, -2.0, 6.0, cap=9e9), tv_row("GOOG", 100.0, -2.0, 4.0, cap=9e9),
           tv_row("BRK.B", 500.0, 0.5, 2.0), tv_row("XOM", 100.0, None, 1.0), tv_row("NEWCO", 50.0, 3.0, 2.0, sector="Finance", industry="Regional Banks")]


class WikiParseTest(unittest.TestCase):
    def test_parse(self):
        m = W.parse(WIKI)
        self.assertEqual(len(m), 405)
        self.assertEqual(m["AAPL"], {"name": "Apple Inc.", "sector": "Information Technology", "sub": "Technology Hardware, Storage & Peripherals"})
        self.assertEqual(m["BRK.B"]["sector"], "Financials")
        self.assertEqual(m["Z001"]["name"], "Filler")  # piped link keeps its label

    def test_shape_changes_raise(self):
        with self.assertRaises(SourceError):
            W.parse({"parse": {"wikitext": "no table here"}})
        with self.assertRaises(SourceError):
            W.parse({})
        short = {"parse": {"wikitext": WIKITEXT.split("|-\n|| {{NyseSymbol|Z010}}")[0] + "\n|}"}}
        with self.assertRaises(SourceError):  # far fewer rows than an S&P 500 table
            W.parse(short)


class WeightsTest(unittest.TestCase):
    def test_cap_weights_per_share_class(self):
        ms, fb = U.members_of(TV_ROWS, W.parse(WIKI), "cap")
        w = {m["ticker"]: m["weight"] for m in ms}
        tot = 200 * 10 + 100 * 6 + 100 * 4 + 500 * 2 + 100 * 1 + 50 * 2
        self.assertAlmostEqual(w["AAPL"], 2000 / tot)
        self.assertAlmostEqual(w["GOOGL"] + w["GOOG"], 1000 / tot)  # not the company cap twice
        self.assertAlmostEqual(sum(w.values()), 1.0)
        self.assertEqual(fb, ["NEWCO"])
        new = next(m for m in ms if m["ticker"] == "NEWCO")
        self.assertEqual((new["sector"], new["sub"]), ("Financials", "Regional Banks"))
        self.assertIsNone(next(m for m in ms if m["ticker"] == "XOM")["ret"])

    def test_price_weights(self):
        ms, _ = U.members_of(TV_ROWS[:2], W.parse(WIKI), "price")
        self.assertEqual([round(m["weight"], 4) for m in ms], [round(200 / 300, 4), round(100 / 300, 4)])


class PayloadTest(unittest.TestCase):
    def setUp(self):
        for k in ("mmap:us:SPX", "mmap:us:DJIA", "mmap:gics"):
            store.kv_set(k, "null")

    def _scan(self, market, cols, filters, **kw):
        if "tickers" in kw["symbols"]:
            return 1, [{"symbol": "SP:SPX", "name": "SPX", "description": "S&P 500", "close": 7000.0, "change": 1.25, "update_mode": "x"}]
        self.assertEqual(kw["symbols"], {"symbolset": ["SYML:SP;SPX"]})
        return len(TV_ROWS), TV_ROWS

    def test_route(self):
        with mock.patch.object(tvs, "scan", side_effect=self._scan), mock.patch.object(W, "fetch", return_value=W.parse(WIKI)):
            d = marketmap.h_mmap({"index": "sp500"})
        self.assertEqual((d["market"], d["index"], d["index_name"]), ("us", "SPX", "S&P 500"))
        self.assertAlmostEqual(d["index_ret"], 0.0125)
        names = [g["name_en"] for g in d["groups"]]
        self.assertEqual(names[0], "Information Technology")
        self.assertIn("Communication Services", names)
        self.assertEqual(d["total"]["n"], 6)
        self.assertEqual(d["total"]["n_quoted"], 5)
        self.assertEqual(d["missing"], ["XOM"])
        self.assertEqual(d["gics_fallback"], ["NEWCO"])
        self.assertEqual(d["errors"], [])
        json.dumps(d)

    def test_failed_refresh_serves_stale_copy(self):
        with mock.patch.object(tvs, "scan", side_effect=self._scan), mock.patch.object(W, "fetch", return_value=W.parse(WIKI)):
            U.by_index("SPX")
        snap = json.loads(store.kv_get("mmap:us:SPX"))
        snap["epoch"] = time.time() - 3600
        store.kv_set("mmap:us:SPX", json.dumps(snap))
        with mock.patch.object(tvs, "scan", side_effect=SourceError(tvs.SOURCE, "HTTP 503")):
            d = U.by_index("SPX")
        self.assertEqual(len(d["stale_quotes"]), 6)
        self.assertTrue(d["errors"])
        self.assertTrue(all(m["stale"] for g in d["groups"] for m in g["members"]))

    def test_no_copy_raises(self):
        with mock.patch.object(tvs, "scan", side_effect=SourceError(tvs.SOURCE, "HTTP 503")):
            with self.assertRaises(SourceError):
                U.by_index("DJIA")

    def test_wiki_down_falls_back_to_tradingview_sectors(self):
        with mock.patch.object(tvs, "scan", side_effect=self._scan), \
             mock.patch.object(W, "fetch", side_effect=SourceError(W.SOURCE, "HTTP 500")):
            d = U.by_index("SPX")
        self.assertEqual(len(d["gics_fallback"]), 6)
        self.assertTrue(d["errors"])
        self.assertEqual({g["name_en"] for g in d["groups"]}, {"Information Technology", "Financials"})

    def test_body_carries_symbols(self):
        b = tvs.body(["name"], [], None, True, 10, "america", False, {"symbolset": ["SYML:DJ;DJI"]})
        self.assertEqual(b["symbols"], {"symbolset": ["SYML:DJ;DJI"]})
        self.assertNotIn("symbols", tvs.body(["name"], [], None, True, 10, "america", False))


def intl_row(sym, close, chg, mcap_usd, flt, tot, sector, industry, currency="EUR", country="Germany"):
    return {"symbol": sym, "name": sym.split(":")[1], "description": f"{sym} SE", "close": close, "change": chg,
            "float_shares_outstanding": flt, "total_shares_outstanding": tot, "market_cap_basic": mcap_usd,
            "sector": sector, "industry": industry, "update_mode": "delayed_streaming_900", "currency": currency, "country": country}


INTL_ROWS = [
    intl_row("XETR:SAP", 200.0, 1.0, 300e9, 80.0, 100.0, "Technology Services", "Packaged Software"),
    intl_row("XETR:VNA", 30.0, -1.0, 25e9, 100.0, 100.0, "Finance", "Real Estate Investment Trusts"),
    intl_row("XETR:ALV", 300.0, 0.5, 100e9, 100.0, 100.0, "Finance", "Multi-Line Insurance"),
    intl_row("EURONEXT:ASML", 700.0, 2.0, 100e9, None, None, "Electronic Technology", "Semiconductors", country="Netherlands"),
    intl_row("XETR:XYZ", 10.0, 0.0, 5e9, 10.0, 10.0, "Miscellaneous", "Miscellaneous"),
]


class WorldIndexTest(unittest.TestCase):
    def setUp(self):
        for c in U.INDEXES:
            store.kv_set(f"mmap:us:{c}", "null")
        self.calls = []

    def _scan(self, market, cols, filters, **kw):
        self.calls.append((market, kw))
        if "tickers" in kw["symbols"]:
            return 1, [{"symbol": "XETR:DAX", "name": "DAX", "description": "DAX", "close": 25000.0, "change": 0.9, "update_mode": "x"}]
        return len(INTL_ROWS), INTL_ROWS

    def test_aliases_and_specs(self):
        self.assertEqual([U.canonical(x) for x in ("ftse", "^N225", "cac40", "nasdaq100", "dax", "KOSPI", "^AXJO", "x")],
                         ["UKX", "NI225", "PX1", "NDX", "DAX", "KOSPI200", "XJO", None])
        for c, s in U.INDEXES.items():
            self.assertIn(s["region"], ("us", "eu", "apac"), c)
            self.assertIn(s["weighting"], U.WEIGHT_NOTES, c)
            self.assertTrue(s["market"] == "global" or s["market"] in tvs.MARKETS, c)
            self.assertEqual(U.ALIASES[c], c)

    def test_usdcap_weights_and_tv_classification(self):
        ms, fb = U.members_of(INTL_ROWS, {}, "usdcap", "germany", "tv")
        w = {m["ticker"]: m["weight"] for m in ms}
        tot = 300e9 * 0.8 + 25e9 + 100e9 + 100e9 + 5e9  # ASML without share counts keeps its full cap
        self.assertAlmostEqual(w["SAP"], 240e9 / tot)
        self.assertAlmostEqual(w["ASML"], 100e9 / tot)
        self.assertEqual(fb, [])  # classified by TradingView throughout: nothing reported as a fallback
        sec = {m["ticker"]: m["sector"] for m in ms}
        self.assertEqual((sec["SAP"], sec["VNA"], sec["ALV"], sec["XYZ"]), ("Information Technology", "Real Estate", "Financials", ""))
        ids = {m["ticker"]: m["id"] for m in ms}
        self.assertEqual((ids["SAP"], ids["ASML"]), ("SAP.DE", "ASML.AS"))

    def test_dax_payload(self):
        with mock.patch.object(tvs, "scan", side_effect=self._scan), mock.patch.object(W, "fetch", side_effect=AssertionError("no wiki for DAX")):
            d = marketmap.h_mmap({"index": "dax"})
        self.assertEqual((d["market"], d["region"], d["index"], d["classification"], d["weighting"]), ("world", "eu", "DAX", "tv", "usdcap"))
        self.assertAlmostEqual(d["index_ret"], 0.009)
        self.assertEqual(d["gics_fallback"], [])
        self.assertIn("na", [g["id"] for g in d["groups"]])
        members, quote = self.calls
        self.assertEqual(members[0], "germany")
        self.assertEqual(members[1]["symbols"], {"symbolset": ["SYML:XETR;DAX"]})
        self.assertTrue(members[1]["usd"])
        self.assertEqual((quote[0], quote[1]["markets"], quote[1]["symbols"]), ("global", [], {"tickers": ["XETR:DAX"]}))
        self.assertEqual(len(d["indexes"]), len(U.INDEXES))
        json.dumps(d)

    def test_euro_stoxx_scans_the_extra_markets(self):
        with mock.patch.object(tvs, "scan", side_effect=self._scan):
            U.by_index("SX5E")
        market, kw = self.calls[0]
        self.assertEqual(market, "global")
        self.assertTrue({"belgium", "finland", "germany", "france"} <= set(kw["markets"]))

    def test_body_markets_override(self):
        self.assertNotIn("markets", tvs.body(["name"], [], None, True, 5, "global", False, {"tickers": ["TVC:SX5E"]}, []))
        self.assertEqual(tvs.body(["name"], [], None, True, 5, "global", False, None, ["uk"])["markets"], ["uk"])
        self.assertEqual(tvs.body(["name"], [], None, True, 5, "germany")["markets"], ["germany"])


if __name__ == "__main__":
    unittest.main()
