"""brapi v2 tickers, resolve / renames / coverage, dictionary, stocks routes with full parameters, the LEDGER ticker
check and the old-code resolution in the price path and the search. Network mocked; payloads are the live public
answers of 2026-11-29 (trimmed)."""

from _isolation import TMP as _TMP  # noqa: F401

import copy
import urllib.parse
from unittest import mock
import unittest

from personalbb_worker import ai_exposure, app, brapifirst, brapitickers as BT, config, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import brapi, brapi_pro

RESOLVE = {"VVAR3": {"requestedSymbol": "VVAR3", "symbol": "BHIA3", "changed": True, "status": "renamed",
                     "effectiveDate": "2021-08-16"},
           "PETR4": {"requestedSymbol": "PETR4", "symbol": "PETR4", "changed": False, "status": "active",
                     "effectiveDate": None},
           "XXXX3": {"requestedSymbol": "XXXX3", "symbol": "XXXX3", "changed": False, "status": "unknown",
                     "effectiveDate": None},
           "BRFS3": {"requestedSymbol": "BRFS3", "symbol": "MBRF3", "changed": True, "status": "renamed",
                     "effectiveDate": "2025-09-23", "conversionRatio": 0.8521},
           "OLDC3": {"requestedSymbol": "OLDC3", "symbol": "NEWC3", "changed": True, "status": "renamed",
                     "effectiveDate": "2025-09-23", "conversionRatio": 0.8521},
           "OLDZ4": {"requestedSymbol": "OLDZ4", "symbol": "OLDZ4", "changed": False, "status": "active",
                     "effectiveDate": None}}
AVAIL = {"ticker": True, "quote": True, "historical": True, "stockDividends": True, "fiiDividends": False,
         "profile": True, "statistics": True, "financialStatements": True, "fiiIndicators": False, "fiiReports": False,
         "fiiPortfolio": False, "fiiProperties": False, "fundReports": False, "fundPortfolio": False}
COVERAGE = {"VVAR3": {"requestedSymbol": "VVAR3", "symbol": "BHIA3", "changed": True, "status": "renamed",
                      "assetType": "stock", "subType": "stock", "availableData": AVAIL, "recommendedEndpoints": {}},
            "PETR4": {"requestedSymbol": "PETR4", "symbol": "PETR4", "changed": False, "status": "available",
                      "assetType": "stock", "subType": "stock", "availableData": AVAIL,
                      "recommendedEndpoints": {"quote": "/api/v2/stocks/quote?symbols=PETR4"}},
            "XXXX3": {"requestedSymbol": "XXXX3", "symbol": "XXXX3", "changed": False, "status": "unknown",
                      "assetType": None, "subType": None, "availableData": {k: False for k in AVAIL},
                      "recommendedEndpoints": {}},
            "OLDZ4": {"requestedSymbol": "OLDZ4", "symbol": "OLDZ4", "changed": False, "status": "available",
                      "assetType": "stock", "subType": "stock",
                      "availableData": {**AVAIL, "quote": False, "historical": False}, "recommendedEndpoints": {}}}
DICT = {"fields": [
    {"key": "symbol", "label": "Símbolo", "description": "Código de negociação", "calculation": None,
     "endpoints": ["/api/quote/{tickers}", "/api/v2/stocks/quote"], "category": "quote", "type": "string", "unit": None},
    {"key": "equity", "label": "Patrimônio Líquido", "description": "PL do fundo", "calculation": None,
     "endpoints": ["/api/v2/fii/indicators"], "category": "fii", "type": "number", "unit": "BRL"},
    {"key": "priceToNav", "label": "P/VP", "description": "Preço sobre valor patrimonial", "calculation": "price / navPerShare",
     "endpoints": ["/api/v2/fii/indicators"], "category": "fii", "type": "number", "unit": "ratio"}]}


class Fake:
    def __init__(self, fail=None):
        self.calls, self.fail = [], fail or {}

    def __call__(self, url, source, *a, **k):
        u = urllib.parse.urlsplit(url)
        q = dict(urllib.parse.parse_qsl(u.query))
        q.pop("token", None)
        path = u.path.replace("/api/", "", 1)
        self.calls.append((path, q))
        if path in self.fail:
            raise self.fail[path]
        syms = (q.get("symbols") or "").split(",")
        if path == "v2/tickers/resolve":
            return {"results": [RESOLVE.get(s) or {"requestedSymbol": s, "symbol": s, "changed": False, "status": "unknown",
                                                   "effectiveDate": None} for s in syms]}
        if path == "v2/tickers/coverage":
            return {"results": [COVERAGE[s] for s in syms if s in COVERAGE]}
        if path == "v2/tickers/renames":
            return {"results": [{"oldSymbol": "VVAR3", "newSymbol": "BHIA3", "canonicalSymbol": "BHIA3",
                                 "effectiveDate": "2021-08-16"}], "count": 1}
        if path == "v2/dictionary":
            return copy.deepcopy(DICT)
        if path == "v2/tickers":
            return {"results": [{"symbol": "PETR4", "name": "PETROBRAS", "assetType": "stock", "subType": "stock",
                                 "sector": "Energy Minerals", "subsector": None, "isActive": True, "logoUrl": "u",
                                 "quote": {"lastPrice": 30.0, "changePercent": 1.0, "volume": 1, "marketCap": 2}}],
                    "indexes": [{"symbol": "^BVSP", "name": "IBOVESPA"}], "facets": {"sectors": ["Energy Minerals"]},
                    "pagination": {"page": 1, "limit": 20, "totalItems": 1, "totalPages": 1, "hasNextPage": False}}
        if path == "quote/list":
            return {"stocks": [{"stock": "PETR4", "name": "PETROBRAS", "close": 30.0, "change": 1.0, "volume": 1,
                                "market_cap": 2, "sector": "Energy Minerals", "subsector": None, "type": "stock",
                                "subType": "stock", "logo": "u"}], "currentPage": 1, "totalPages": 1,
                    "itemsPerPage": 20, "totalCount": 1, "hasNextPage": False}
        if path.startswith("v2/stocks/"):
            kind = path.rsplit("/", 1)[1]
            data = {"quote": {"regularMarketPrice": 30.0},
                    "historical": {"usedRange": "5d", "historicalDataPrice": [{"date": 1795748400, "close": 30.0}]},
                    "dividends": {"cashDividends": [], "stockDividends": [], "subscriptions": []}}[kind]
            return {"results": [{"requestedSymbol": s, "symbol": s, "changed": False, "data": data} for s in syms]}
        if path.startswith("quote/"):
            return {"results": [{"symbol": "PETR4", "regularMarketPrice": 29.0, "usedRange": "5d", "historicalDataPrice": [
                {"date": 1795748400, "close": 29.0}, {"date": 1795662000, "close": 28.0}],
                "dividendsData": {"cashDividends": [{"paymentDate": "2026-01-02T03:00:00.000Z", "rate": 1.0},
                                                    {"paymentDate": "2024-01-02T03:00:00.000Z", "rate": 2.0}],
                                  "stockDividends": [], "subscriptions": []}}]}
        raise AssertionError(f"unexpected {path}")

    def paths(self):
        return [p for p, _ in self.calls]


def clear():
    BT._db().execute("DELETE FROM brapi_ticker_cache")
    BT._db().commit()


class _Live(unittest.TestCase):
    def setUp(self):
        clear()
        self.net = Fake()
        self._p = [mock.patch.object(config, "MODE", "live"), mock.patch.object(config, "BRAPI_TOKEN", "tok-test"),
                   mock.patch.object(brapi_pro.net, "get_json", self.net), mock.patch.object(brapi, "get_json", self.net)]
        for p in self._p:
            p.start()

    def tearDown(self):
        for p in self._p:
            p.stop()


class ResolveCoverageTest(_Live):
    def test_resolve_and_cache(self):
        out = BT.h_resolve({"symbols": "vvar3,PETR4,BRFS3"})
        by = {i["ticker"]: i for i in out["items"]}
        self.assertEqual((by["VVAR3"]["current"], by["VVAR3"]["status"]), ("BHIA3", "renamed"))
        self.assertFalse(by["PETR4"]["changed"])
        self.assertEqual(by["BRFS3"]["conversion_ratio"], 0.8521)
        self.assertEqual(out["scope"], "tickers")
        BT.h_resolve({"symbols": "PETR4"})
        self.assertEqual(self.net.paths(), ["v2/tickers/resolve"])  # second call from the cache

    def test_batches_of_twenty_and_stale_copy(self):
        syms = [f"AB{i:02d}3" for i in range(25)]
        BT.resolve(syms)
        self.assertEqual([len(q["symbols"].split(",")) for _, q in self.net.calls], [20, 5])
        BT._db().execute("INSERT OR REPLACE INTO brapi_ticker_cache VALUES ('resolve','PETR4',?,0,'brapi (tickers)','old')",
                         ('{"requestedSymbol": "PETR4", "symbol": "PETR4", "status": "active"}',))
        BT._db().commit()
        self.net.fail["v2/tickers/resolve"] = SourceError("brapi", "HTTP 500", 500)
        out = BT.resolve(["PETR4"])
        self.assertTrue(out["stale"])
        self.assertEqual(out["items"][0]["current"], "PETR4")
        with self.assertRaises(SourceError):
            BT.resolve(["NEVR3"])  # nothing cached and brapi down

    def test_coverage(self):
        out = BT.h_coverage({"tickers": "PETR4,XXXX3"})
        by = {i["ticker"]: i for i in out["items"]}
        self.assertTrue(by["PETR4"]["available"]["quote"])
        self.assertEqual(by["XXXX3"]["status"], "unknown")

    def test_input_is_checked(self):
        with self.assertRaises(ValueError):
            BT.h_resolve({"symbols": ",".join(f"AB{i:02d}3" for i in range(21))})
        with self.assertRaises(ValueError):
            BT.h_resolve({})
        with self.assertRaises(ValueError):
            BT.h_stocks_historical({"symbols": "PETR4", "range": "20y"})
        with self.assertRaises(ValueError):
            BT.h_stocks_dividends({"symbols": "PETR4", "startDate": "01/02/2024"})

    def test_renames(self):
        out = BT.h_renames({"symbols": "VVAR3", "startDate": "2020-01-01"})
        self.assertEqual(out["items"][0]["current"], "BHIA3")
        self.assertEqual(self.net.calls[0][1], {"symbols": "VVAR3", "startDate": "2020-01-01"})
        BT.h_renames({"search": "BHIA"})
        self.assertEqual(self.net.calls[1][1], {"search": "BHIA"})

    def test_fixtures_mode_never_fetches(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            with self.assertRaises(SourceError):
                BT.dictionary()
            with self.assertRaises(SourceError):
                BT.resolve(["PETR4"])
            self.assertIsNone(BT.lookup("VVAR3"))
        self.assertEqual(self.net.calls, [])


class DictionaryTest(_Live):
    def test_filters_like_brapi(self):
        d = BT.h_dictionary({"search": "PATRIMÔN"})  # case and accents folded
        self.assertEqual([f["key"] for f in d["fields"]], ["equity", "priceToNav"])
        d = BT.h_dictionary({"category": "fii", "search": "valor patrimonial"})
        self.assertEqual([f["key"] for f in d["fields"]], ["priceToNav"])
        self.assertEqual(d["total"], 3)
        self.assertEqual({c["key"]: c["n"] for c in d["categories"]}, {"fii": 2, "quote": 1})
        d = BT.h_dictionary({"search": "/api/v2/stocks/quote"})  # endpoints are searched too
        self.assertEqual([f["key"] for f in d["fields"]], ["symbol"])
        self.assertEqual(self.net.paths(), ["v2/dictionary"])  # one fetch, filtered here


class ListAndStocksTest(_Live):
    def test_ticker_list_full_parameters_and_fallback(self):
        out = BT.h_tickers({"search": "PETR", "sortBy": "marketcap", "type": "STOCK", "limit": "20"})
        self.assertEqual(self.net.calls[0], ("v2/tickers", {"search": "PETR", "sortBy": "marketCap", "type": "stock", "limit": "20"}))
        self.assertEqual(out["rows"][0]["stock"], "PETR4")
        self.assertEqual(out["source_used"], "brapi")
        clear()
        self.net.fail["v2/tickers"] = SourceError("brapi", "HTTP 500", 500)
        out2 = BT.h_tickers({"search": "PETR", "sortBy": "marketCap", "type": "stock", "limit": "20"})
        self.assertEqual(self.net.calls[-1], ("quote/list", {"search": "PETR", "sortBy": "market_cap_basic", "type": "stock", "limit": "20"}))
        self.assertEqual(out2["rows"], out["rows"])
        self.assertEqual(out2["source_used"], "fallback")
        with self.assertRaises(ValueError):
            BT.h_tickers({"subType": "nope"})

    def test_stocks_routes_v2_then_v1(self):
        h = BT.h_stocks_historical({"symbols": "PETR4", "range": "5d", "interval": "1d", "includeRaw": "1", "sortOrder": "asc"})
        self.assertEqual(self.net.calls[0], ("v2/stocks/historical", {"symbols": "PETR4", "range": "5d", "interval": "1d",
                                                                     "includeRaw": "true", "sortOrder": "asc"}))
        self.assertEqual(h["results"][0]["data"]["historicalDataPrice"][0]["day"], "2026-11-27")
        self.assertEqual(h["brapi_api"], "v2")
        self.net.fail["v2/stocks/dividends"] = SourceError("brapi", "HTTP 500", 500)
        d = BT.h_stocks_dividends({"symbols": "PETR4", "startDate": "2025-01-01", "sortBy": "paymentDate"})
        self.assertEqual(d["brapi_api"], "v1")
        self.assertEqual([x["rate"] for x in d["results"][0]["data"]["cashDividends"]], [1.0])  # filtered by paymentDate
        q = BT.h_stocks_quote({"symbols": "PETR4"})
        self.assertEqual(q["results"][0]["data"]["regularMarketPrice"], 30.0)


class CheckTest(_Live):
    def test_portfolio_check_is_a_notice_only(self):
        held = ["VVAR3", "PETR4", "XXXX3", "OLDZ4", "AAPL.US"]
        before = store.one("SELECT count(*) AS n FROM ledger_txn")["n"]
        with mock.patch.object(brapifirst, "portfolio_tickers", return_value=held):
            out = BT.h_check({})
        self.assertEqual(out["scope"], "portfolio")
        self.assertEqual(out["skipped"], ["AAPL.US"])
        by = {i["ticker"]: i for i in out["items"]}
        self.assertEqual(by["VVAR3"]["status"], "renamed")
        self.assertEqual(by["VVAR3"]["current"], "BHIA3")
        self.assertIn("LEDGER não foi alterado", by["VVAR3"]["notice"]["pt"])
        self.assertEqual(by["PETR4"]["status"], "ok")
        self.assertEqual(by["XXXX3"]["status"], "unknown")
        self.assertEqual(by["OLDZ4"]["status"], "uncovered")
        self.assertEqual(out["summary"], {"n": 4, "ok": 1, "renamed": 1, "unknown": 1, "uncovered": 1, "unchecked": 0})
        self.assertTrue(out["ledger_unchanged"])
        self.assertEqual(store.one("SELECT count(*) AS n FROM ledger_txn")["n"], before)

    def test_empty_portfolio(self):
        with mock.patch.object(brapifirst, "portfolio_tickers", return_value=[]):
            out = BT.h_check({})
        self.assertEqual(out["items"], [])
        self.assertIn("carteira vazia", out["note"])


class OldCodeTest(_Live):
    def setUp(self):
        super().setUp()
        for t in ("VVAR3", "BRFS3", "BHIA3", "OLDC3"):
            store.db().execute("DELETE FROM price_bar WHERE ticker=?", (t,))
        store.db().commit()

    def test_redirect_only_plain_renames_without_own_bars(self):
        r = BT.redirect("VVAR3")
        self.assertTrue(r["followed"])
        self.assertEqual(r["current"], "BHIA3")
        c = BT.redirect("BRFS3")
        self.assertFalse(c["followed"])  # a conversion keeps its own history
        self.assertIn("histórico", c["note"])
        self.assertIsNone(BT.redirect("PETR4"))
        store.db().execute("INSERT INTO price_bar(ticker, date, close, source, ingested_at) VALUES ('VVAR3','2020-01-02',10,'cotahist','t')")
        store.db().commit()
        self.assertIsNone(BT.redirect("VVAR3"))  # imported bars under the old code win
        with mock.patch.object(config, "BRAPI_TOKEN", None):
            self.assertIsNone(BT.lookup("BRFS3"))  # implicit lookups only with a token, as the v2 price path

    def test_prices_of_an_old_code_say_where_they_come_from(self):
        def fake_h_prices(q, t):
            bars = [{"date": "2026-11-27", "close": 9.0, "source": "brapi", "ingested_at": "x"}] if t == "BHIA3" else []
            return {"security": {**app.resolve(t)}, "bars": bars, "sources": ["brapi"] if bars else []}
        with mock.patch.object(app, "_h_prices", side_effect=fake_h_prices):
            out = app.h_prices({}, "VVAR3")
            conv = app.h_prices({}, "OLDC3")
            plain = app.h_prices({}, "PETR4")
        self.assertEqual(out["resolved_from"], "VVAR3")
        self.assertEqual(out["bars"][0]["close"], 9.0)
        self.assertEqual(out["resolution"]["current"], "BHIA3")
        self.assertNotIn("resolved_from", conv)
        self.assertFalse(conv["resolution"]["followed"])
        self.assertEqual(conv["bars"], [])
        self.assertNotIn("resolution", plain)

    def test_search_offers_the_current_code(self):
        with mock.patch.object(app.markets, "search", return_value=[]):
            items = app.h_search({"q": "vvar3"})["items"]
        self.assertEqual(items[0]["ticker"], "BHIA3")
        self.assertEqual(items[0]["resolved_from"], "VVAR3")


class ExposureTest(unittest.TestCase):
    def test_typed_tickers_public_portfolio_personal(self):
        for path in ("/api/brapi/tickers/resolve", "/api/brapi/tickers/coverage", "/api/brapi/stocks/historical"):
            pat = next(p for p in ai_exposure.PUBLIC_WHEN if __import__("re").match(p, path))
            self.assertTrue(ai_exposure.PUBLIC_WHEN[pat]({"symbols": "PETR4"}, ()))
            self.assertFalse(ai_exposure.PUBLIC_WHEN[pat]({"scope": "portfolio"}, ()))
            self.assertFalse(ai_exposure.PUBLIC_WHEN[pat]({"tickers": "PORT"}, ()))
        chk = ai_exposure.PUBLIC_WHEN[r"^/api/brapi/tickers/check$"]
        self.assertFalse(chk({}, ()))  # no tickers = the LEDGER
        self.assertTrue(chk({"tickers": "PETR4"}, ()))
        self.assertEqual(ai_exposure.TABLES["brapi_ticker_cache"], ai_exposure.PERSONAL)


if __name__ == "__main__":
    unittest.main()
