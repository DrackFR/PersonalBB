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


if __name__ == "__main__":
    unittest.main()
