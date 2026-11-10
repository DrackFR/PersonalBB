"""GEQS: TradingView scanner request/answer, filter rows, symbol mapping to PersonalBB ids, saved screens.
No network: SCAN_PAYLOAD has the shape of scanner.tradingview.com/<market>/scan answers (values from 2026-11-09)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from unittest import mock

from personalbb_worker import config, geqs as G, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import tradingview_scanner as tvs, yahoo

COLS = ["name", "description", "exchange", "country", "currency", "close", "market_cap_basic", "Recommend.All"]
SCAN_PAYLOAD = {"totalCount": 22920, "data": [
    {"s": "NASDAQ:AAPL", "d": ["AAPL", "Apple Inc.", "NASDAQ", "United States", "USD", 350.69, 5096290706868.641, 0.512]},
    {"s": "XETR:SAP", "d": ["SAP", "SAP SE", "XETR", "Germany", "EUR", 211.65, 246063050812, 0.4]},
    {"s": "TSE:7203", "d": ["7203", "Toyota Motor Corp.", "TSE", "Japan", "JPY", 3491, 249303359883.89, 0.558]},
    {"s": "EURONEXT:ASML", "d": ["ASML", "ASML Holding", "EURONEXT", "Netherlands", "EUR", 900.0, 3.5e11, -0.6]},
]}


class SymbolTest(unittest.TestCase):
    def test_to_id(self):
        cases = {
            "BMFBOVESPA:PETR4": "PETR4", "BMFBOVESPA:TAEE11": "TAEE11", "NASDAQ:AAPL": "AAPL.US", "NYSE:BRK.B": "BRK-B.US",
            "XETR:SAP": "SAP.DE", "TSE:7203": "7203.T", "LSE:HSBA": "HSBA.L", "LSE:BT.A": "BT-A.L", "HKEX:700": "0700.HK",
            "BMV:AMX/B": "AMXB.MX", "BMV:WALMEX*": "WALMEX.MX", "OMXCOP:NOVO_B": "NOVO-B.CO", "TSX:RY": "RY.TO",
            "KRX:005930": "005930.KS", "NSE:RELIANCE": "RELIANCE.NS", "SSE:601398": "601398.SS", "ASX:BHP": "BHP.AX",
            "SIX:NOVN": "NOVN.SW", "TWSE:2330": "2330.TW", "BCBA:YPFD": "YPFD.BA",
        }
        for tv_sym, want in cases.items():
            self.assertEqual(G.to_id(tv_sym), want, tv_sym)
        self.assertEqual(G.to_id("EURONEXT:ASML", "netherlands"), "ASML.AS")
        self.assertEqual(G.to_id("EURONEXT:ABI", "global", "Belgium"), "ABI.BR")
        self.assertEqual(G.to_id("EURONEXT:MC"), "MC.PA")
        self.assertIsNone(G.to_id("LSX:865985"))  # Lang & Schwarz: no Yahoo suffix
        self.assertIsNone(G.to_id("BMFBOVESPA:XYZ"))
        self.assertIsNone(G.to_id("garbage"))

    def test_suffixes_open_on_the_command_line(self):
        self.assertLessEqual(set(G.EXCHANGE_SUFFIX.values()) | set(G.EURONEXT.values()), set(yahoo.SUFFIXES))
        for sym in ("XETR:SAP", "TSE:7203", "LSE:HSBA", "HKEX:700", "OMXCOP:NOVO_B"):
            self.assertTrue(yahoo.is_symbol(G.to_id(sym)), sym)

    def test_rating(self):
        self.assertEqual([G.rating_label(x) for x in (-0.8, -0.3, 0.0, 0.3, 0.8, None)],
                         ["Venda forte", "Venda", "Neutro", "Compra", "Compra forte", None])


class FilterTest(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual(G.number("10B"), 1e10)
        self.assertEqual(G.number("2,5 tri"), 2.5e12)
        self.assertEqual(G.number("15%"), 15.0)
        self.assertEqual(G.number("1e9"), 1e9)
        self.assertRaises(ValueError, G.number, "abc")
        self.assertRaises(ValueError, G.number, True)

    def test_filter_rows(self):
        self.assertEqual(G.tv_filter("pe", "between", "0;15"), {"left": "price_earnings_ttm", "operation": "in_range", "right": [0.0, 15.0]})
        self.assertEqual(G.tv_filter("mkt_cap", ">", "10B"), {"left": "market_cap_basic", "operation": "greater", "right": 1e10})
        self.assertEqual(G.tv_filter("sector", "in", "Finance, Utilities")["right"], ["Finance", "Utilities"])
        self.assertEqual(G.tv_filter("name", "match", "bank")["operation"], "match")
        self.assertRaises(ValueError, G.tv_filter, "nope", ">", 1)
        self.assertRaises(ValueError, G.tv_filter, "sector", ">", 1)  # text field, numeric operator
        self.assertRaises(ValueError, G.tv_filter, "pe", "match", "x")
        self.assertRaises(ValueError, G.tv_filter, "pe", "between", "5")

    def test_build(self):
        market, keys, filters, sort, desc, limit = G.build({"market": "america", "columns": ["pe", "bogus"], "sort": "roe",
                                                             "filters": [{"field": "rsi", "op": "<", "value": 30},
                                                                         {"field": "pb", "op": "<", "value": ""}]})
        self.assertEqual((market, sort, desc, limit), ("america", "return_on_equity", True, 100))
        self.assertEqual(keys[:5], list(G.ID_COLUMNS))
        self.assertIn("rsi", keys)  # filtered fields are shown
        self.assertIn("roe", keys)  # and the sort field
        self.assertNotIn("bogus", keys)
        self.assertEqual(filters[0], {"left": "is_primary", "operation": "equal", "right": True})
        self.assertEqual(filters[1]["right"], ["stock"])
        self.assertEqual(filters[2]["left"], "subtype")  # US preferreds out
        self.assertEqual(filters[3], {"left": "RSI", "operation": "less", "right": 30.0})
        self.assertEqual(len(filters), 4)  # the empty pb row is ignored
        _, _, f2, _, _, _ = G.build({"market": "brazil", "include_dr": True})
        self.assertEqual(f2[1]["right"], ["stock", "dr"])
        self.assertFalse(any(f["left"] == "subtype" for f in f2))
        self.assertRaises(ValueError, G.build, {"market": "mars"})
        self.assertRaises(ValueError, G.build, {"sort": "nope"})

    def test_presets_are_valid(self):
        meta = G.h_meta({})
        self.assertEqual({p["id"] for p in meta["presets"]}, {"value", "quality", "momentum", "dividend", "oversold", "large"})
        for p in meta["presets"]:
            G.build({"market": "global", **p})
        self.assertIn("uso pessoal", meta["licence"])


class ScanTest(unittest.TestCase):
    def setUp(self):
        store.db().execute("DELETE FROM kv WHERE k LIKE 'geqs:%'")
        store.db().commit()

    def test_parse(self):
        total, rows = tvs.parse(SCAN_PAYLOAD, COLS)
        self.assertEqual(total, 22920)
        self.assertEqual(rows[0]["symbol"], "NASDAQ:AAPL")
        self.assertEqual(rows[1]["market_cap_basic"], 246063050812)
        self.assertRaises(SourceError, tvs.parse, {"error": "x"}, COLS)
        self.assertRaises(SourceError, tvs.parse, {"data": [{"s": "A:B", "d": [1]}]}, COLS)

    def test_body(self):
        b = tvs.body(["name"], [], "market_cap_basic", True, 50, "global")
        self.assertEqual(b["markets"], list(tvs.GLOBAL_MARKETS))
        self.assertEqual(b["price_conversion"], {"to_currency": "usd"})
        self.assertEqual((b["sort"], b["range"]), ({"sortBy": "market_cap_basic", "sortOrder": "desc"}, [0, 50]))
        self.assertEqual(tvs.body(["name"], [], None, True, 5, "japan")["markets"], ["japan"])

    def test_h_scan(self):
        def fake_post(url, body, source, **kw):
            self.assertEqual(url, "https://scanner.tradingview.com/global/scan")
            self.assertEqual(kw["headers"]["Origin"], "https://www.tradingview.com")
            self.assertTrue(kw["idempotent"])
            d = {c: i for i, c in enumerate(body["columns"])}
            rows = []
            for item in SCAN_PAYLOAD["data"]:
                src = dict(zip(COLS, item["d"]))
                rows.append({"s": item["s"], "d": [src.get(c) for c in d]})
            return {"totalCount": 4, "data": rows}

        with mock.patch.object(config, "MODE", "live"), mock.patch.object(tvs, "post_json", side_effect=fake_post) as p:
            r = G.h_scan({"market": "global", "columns": ["close", "mkt_cap", "pe", "rating"]})
            G.h_scan({"market": "global", "columns": ["close", "mkt_cap", "pe", "rating"]})
        self.assertEqual(p.call_count, 1)  # cached for five minutes
        self.assertEqual([x["id"] for x in r["rows"]], ["AAPL.US", "SAP.DE", "7203.T", "ASML.AS"])
        self.assertEqual(r["rows"][0]["tv"], "NASDAQ:AAPL")
        self.assertEqual(r["rows"][3]["rating_label"], "Venda forte")
        self.assertEqual(r["empty_fields"], ["pe"])  # never filled: reported as a possible renamed column
        self.assertEqual(r["total"], 4)
        self.assertFalse(r["fixture"])

    def test_errors(self):
        err = SourceError(tvs.SOURCE, "HTTP 400", 400)
        err.detail = "Unknown field \"foo\""
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(tvs, "post_json", side_effect=err):
            with self.assertRaises(SourceError) as cm:
                G.h_scan({"market": "japan"})
        self.assertIn("endpoint pode ter mudado", str(cm.exception))
        self.assertIn("Unknown field", str(cm.exception))
        blank = {"totalCount": 1, "data": [{"s": "TSE:7203", "d": [None] * 20}]}
        with mock.patch.object(config, "MODE", "live"), \
                mock.patch.object(tvs, "post_json", side_effect=lambda url, body, source, **kw: {**blank, "data": [{"s": "TSE:7203", "d": [None] * len(body["columns"])}]}):
            self.assertRaises(SourceError, G.h_scan, {"market": "korea"})

    def test_fixture_mode(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            r = G.h_scan({"market": "america"})
        self.assertTrue(r["fixture"])
        self.assertEqual(r["rows"][1]["id"], "SAP.DE")


class SavedTest(unittest.TestCase):
    def setUp(self):
        store.kv_set(G.SAVED_KEY, "[]")

    def test_save_replace_delete(self):
        G.h_save({"name": "Bancos BR", "screen": {"market": "brazil", "filters": [{"field": "sector", "op": "=", "value": "Finance"}]}})
        r = G.h_save({"name": "Bancos BR", "screen": {"market": "brazil", "sort": "div_yield", "junk": 1}})
        self.assertEqual(len(r["screens"]), 1)
        self.assertEqual(r["screens"][0]["screen"], {"market": "brazil", "sort": "div_yield"})
        self.assertEqual(G.h_saved({})["screens"][0]["name"], "Bancos BR")
        self.assertRaises(ValueError, G.h_save, {"name": "", "screen": {}})
        self.assertRaises(ValueError, G.h_save, {"name": "x", "screen": {"market": "mars"}})
        self.assertEqual(G.h_delete({"name": "Bancos BR"})["screens"], [])


if __name__ == "__main__":
    unittest.main()
