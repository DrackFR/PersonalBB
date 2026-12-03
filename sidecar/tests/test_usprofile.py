"""usprofile: ticker mapping, Yahoo quoteSummary + Wikipedia GICS profile, soft errors, names() batching and cache.
Offline: Yahoo and Wikipedia answers are stubbed."""

from _isolation import TMP as _TMP  # noqa: F401  (must stay the first import)

import unittest
from unittest import mock

from personalbb_worker import kvcache, marketmap_us, store, usprofile
from personalbb_worker.net import SourceError
from personalbb_worker.sources import yahoo

QS = {
    "price": {"longName": "NVIDIA Corporation", "shortName": "NVIDIA Corporation", "currency": "USD",
              "exchangeName": "NasdaqGS", "marketCap": {"raw": 4500000000000, "fmt": "4.5T"}},
    "assetProfile": {"sector": "Technology", "industry": "Semiconductors", "country": "United States",
                     "fullTimeEmployees": 36000, "website": "https://www.nvidia.com",
                     "longBusinessSummary": "x" * 900},
    "summaryDetail": {"marketCap": {"raw": 4400000000000}, "currency": "USD"},
}
GICS = {"NVDA": {"name": "Nvidia", "sector": "Information Technology", "sub": "Semiconductors"},
        "BRK.B": {"name": "Berkshire Hathaway", "sector": "Financials", "sub": "Multi-Sector Holdings"}}


def _clear():
    store.kv_set("mmap:gics", "null")
    for r in store.rows("SELECT k FROM kv WHERE k LIKE 'usprofile:%' OR k LIKE 'yf:qs:%'"):
        store.kv_set(r["k"], "null")


class Mapping(unittest.TestCase):
    def test_us_suffix(self):
        self.assertEqual(usprofile.symbol_of("NVDA.US"), "NVDA")
        self.assertEqual(usprofile.symbol_of(" nvda.us "), "NVDA")

    def test_share_classes(self):
        self.assertEqual(usprofile.symbol_of("BRK-B.US"), "BRK-B")
        self.assertEqual(usprofile.symbol_of("BRK.B.US"), "BRK-B")
        self.assertEqual(usprofile.symbol_of("BF.B", us=True), "BF-B")

    def test_bare_needs_us_flag(self):
        with self.assertRaises(ValueError):
            usprofile.symbol_of("NVDA")
        self.assertEqual(usprofile.symbol_of("NVDA", us=True), "NVDA")

    def test_b3_and_malformed_rejected(self):
        for t in ("PETR4", "PETR4.SA", "VALE3.SA", "SAP.DE", "^GSPC", "", None, "AB CD.US", "TOOLONGSYMBOLX.US", ".US"):
            with self.subTest(t=t), self.assertRaises(ValueError):
                usprofile.symbol_of(t)
        with self.assertRaises(ValueError):
            usprofile.symbol_of("PETR4", us=True)  # a bare B3 shape stays B3
        with self.assertRaises(ValueError):
            usprofile.symbol_of("PETR4.SA", us=True)

    def test_profile_raises_for_b3(self):
        with self.assertRaises(ValueError):
            usprofile.profile("PETR4.SA")


class Profile(unittest.TestCase):
    def setUp(self):
        _clear()

    def _run(self, qs=None, qs_exc=None, gics=GICS, gics_err=None, quote=None, quote_exc=None):
        with mock.patch.object(yahoo, "summary_cached", side_effect=qs_exc) as sc, \
             mock.patch.object(marketmap_us, "_gics", return_value=(gics, gics_err, False)), \
             mock.patch.object(yahoo, "quote", return_value=quote, side_effect=quote_exc):
            if qs_exc is None:
                sc.return_value = (qs, "2026-12-03T10:00:00+00:00", False)
            return usprofile.profile("NVDA.US"), sc

    def test_full_answer(self):
        p, sc = self._run(QS)
        sc.assert_called_once_with("NVDA", usprofile.MODULES)
        self.assertEqual((p["ticker"], p["symbol"]), ("NVDA.US", "NVDA"))
        self.assertEqual(p["name"], "NVIDIA Corporation")
        self.assertEqual((p["sector"], p["industry"]), ("Technology", "Semiconductors"))
        self.assertEqual((p["gics_sector"], p["gics_sub_industry"]), ("Information Technology", "Semiconductors"))
        self.assertEqual((p["country"], p["currency"], p["exchange"]), ("United States", "USD", "NasdaqGS"))
        self.assertEqual(p["market_cap"], 4500000000000)  # price.marketCap wins over summaryDetail
        self.assertEqual((p["employees"], p["website"]), (36000, "https://www.nvidia.com"))
        self.assertEqual(len(p["description"]), usprofile.DESCRIPTION_CHARS)
        self.assertEqual(p["errors"], {})
        self.assertEqual(p["asof"], "2026-12-03T10:00:00+00:00")
        self.assertEqual(p["sources"]["name"], yahoo.LABEL)
        self.assertEqual(p["sources"]["gics_sector"], usprofile.LABEL_GICS)

    def test_partial_answer_is_none_not_invented(self):
        qs = {"price": {"shortName": "DBV Technologies", "currency": "USD"}, "assetProfile": {}, "summaryDetail": {}}
        p, _ = self._run(qs, gics={})
        self.assertEqual(p["name"], "DBV Technologies")
        self.assertEqual(p["short_name"], "DBV Technologies")
        for f in ("sector", "industry", "gics_sector", "gics_sub_industry", "country", "market_cap", "employees",
                  "website", "description", "exchange"):
            self.assertIsNone(p[f], f)
        self.assertNotIn("sector", p["sources"])
        self.assertEqual(p["errors"], {})

    def test_market_cap_falls_back_to_summary_detail(self):
        qs = {"price": {"longName": "X Inc", "currency": "USD", "marketCap": {}},
              "summaryDetail": {"marketCap": {"raw": 123.0}}}
        p, _ = self._run(qs, gics={})
        self.assertEqual(p["market_cap"], 123.0)

    def test_wikipedia_hit_and_miss(self):
        p, _ = self._run(QS)
        self.assertEqual(p["gics_sub_industry"], "Semiconductors")
        p, _ = self._run(QS, gics={"AAPL": {"name": "Apple", "sector": "Information Technology", "sub": "x"}})
        self.assertIsNone(p["gics_sector"])
        self.assertIsNone(p["gics_sub_industry"])
        self.assertEqual(p["sector"], "Technology")  # Yahoo's own sector is still there

    def test_share_class_found_with_wikipedia_dot(self):
        with mock.patch.object(yahoo, "summary_cached", return_value=({"price": {"longName": "Berkshire Hathaway Inc."}}, "t", False)), \
             mock.patch.object(marketmap_us, "_gics", return_value=(GICS, None, False)):
            p = usprofile.profile("BRK-B.US")
        self.assertEqual(p["symbol"], "BRK-B")
        self.assertEqual(p["gics_sector"], "Financials")

    def test_wikipedia_failure_goes_to_errors(self):
        with mock.patch.object(yahoo, "summary_cached", return_value=(QS, "t", False)), \
             mock.patch.object(marketmap_us, "_gics", side_effect=SourceError("Wikipedia", "fora do ar")):
            p = usprofile.profile("NVDA.US")
        self.assertIn("wikipedia", p["errors"])
        self.assertIsNone(p["gics_sector"])
        self.assertEqual(p["name"], "NVIDIA Corporation")

    def test_stale_wikipedia_copy_is_used_and_error_reported(self):
        p, _ = self._run(QS, gics_err="Wikipedia fora do ar")
        self.assertEqual(p["gics_sector"], "Information Technology")
        self.assertEqual(p["errors"], {"wikipedia": "Wikipedia fora do ar"})

    def test_yahoo_failure_falls_back_to_chart_meta(self):
        p, _ = self._run(qs_exc=SourceError("Yahoo Finance", "HTTP 429"),
                         quote={"name": "NVIDIA Corporation", "currency": "USD", "exchange": "NMS",
                                "ingested_at": "2026-12-03T09:00:00+00:00"})
        self.assertIn("yahoo", p["errors"])
        self.assertEqual(p["name"], "NVIDIA Corporation")
        self.assertEqual(p["sources"]["name"], usprofile.LABEL_YAHOO_CHART)
        self.assertIsNone(p["sector"])
        self.assertIsNone(p["market_cap"])
        self.assertEqual(p["gics_sector"], "Information Technology")  # Wikipedia is independent
        self.assertEqual(p["asof"], "2026-12-03T09:00:00+00:00")

    def test_chart_meta_name_equal_to_symbol_is_not_a_name(self):
        p, _ = self._run(qs_exc=LookupError("NVDA: sem dados"), quote={"name": "NVDA", "currency": "USD"}, gics={})
        self.assertIsNone(p["name"])
        self.assertEqual(p["errors"]["yahoo"], "NVDA: sem dados")

    def test_everything_down_never_raises(self):
        p, _ = self._run(qs_exc=SourceError("Yahoo Finance", "offline"), quote_exc=SourceError("Yahoo Finance", "offline"),
                         gics_err="offline", gics={})
        self.assertEqual(set(p["errors"]), {"yahoo", "yahoo_chart", "wikipedia"})
        self.assertIsNone(p["name"])
        self.assertTrue(p["asof"])

    def test_contract_keys(self):
        p, _ = self._run(QS)
        self.assertEqual(set(p), {"ticker", "symbol", "name", "short_name", "sector", "industry", "gics_sector",
                                  "gics_sub_industry", "country", "currency", "exchange", "market_cap", "employees",
                                  "website", "description", "sources", "asof", "errors"})


class Names(unittest.TestCase):
    def setUp(self):
        _clear()

    def test_batch_dedupes_and_maps_back_to_caller_spelling(self):
        calls = []

        def quote(sym):
            calls.append(sym)
            return {"name": {"NVDA": "NVIDIA Corporation", "BRK-B": "Berkshire Hathaway Inc."}[sym]}
        with mock.patch.object(yahoo, "quote", side_effect=quote):
            out = usprofile.names(["NVDA.US", "nvda.us", "BRK.B.US", "BRK-B.US", "PETR4.SA", "PETR4", "", None])
        self.assertEqual(out["NVDA.US"], "NVIDIA Corporation")
        self.assertEqual(out["nvda.us"], "NVIDIA Corporation")
        self.assertEqual(out["BRK.B.US"], "Berkshire Hathaway Inc.")
        self.assertEqual(out["BRK-B.US"], "Berkshire Hathaway Inc.")
        for bad in ("PETR4.SA", "PETR4", "", None):
            self.assertIsNone(out[bad])
        self.assertEqual(sorted(calls), ["BRK-B", "NVDA"])

    def test_second_call_is_served_from_cache(self):
        with mock.patch.object(yahoo, "quote", return_value={"name": "NVIDIA Corporation"}) as q:
            usprofile.names(["NVDA.US"])
            usprofile.names(["NVDA.US"])
        self.assertEqual(q.call_count, 1)
        self.assertIsNotNone(store.kv_get("usprofile:name:NVDA"))

    def test_soft_per_ticker_and_failures_not_cached(self):
        def quote(sym):
            if sym == "BAD":
                raise SourceError("Yahoo Finance", "HTTP 404")
            if sym == "ODD":
                raise RuntimeError("boom")
            if sym == "SAME":
                return {"name": "SAME"}  # the chart meta echoes the symbol when it has no name
            return {"name": "Delta Air Lines, Inc."}
        with mock.patch.object(yahoo, "quote", side_effect=quote):
            out = usprofile.names(["DAL.US", "BAD.US", "ODD.US", "SAME.US"])
        self.assertEqual(out, {"DAL.US": "Delta Air Lines, Inc.", "BAD.US": None, "ODD.US": None, "SAME.US": None})
        self.assertIsNone(store.kv_get("usprofile:name:BAD"))
        self.assertIsNone(store.kv_get("usprofile:name:SAME"))
        with mock.patch.object(yahoo, "quote", return_value={"name": "Recovered Inc."}):
            self.assertEqual(usprofile.names(["BAD.US"])["BAD.US"], "Recovered Inc.")  # a failure is retried

    def test_ttl_is_a_day(self):
        self.assertEqual(usprofile.NAME_TTL, 24 * 3600)
        seen = {}
        real = kvcache.cached

        def spy(key, ttl, fetch):
            seen[key] = ttl
            return real(key, ttl, fetch)
        with mock.patch.object(yahoo, "quote", return_value={"name": "Ulta Beauty, Inc."}), \
             mock.patch.object(kvcache, "cached", side_effect=spy):
            usprofile.names(["ULTA.US"])
        self.assertEqual(seen["usprofile:name:ULTA"], usprofile.NAME_TTL)

    def test_empty_input(self):
        self.assertEqual(usprofile.names([]), {})
        self.assertEqual(usprofile.names(None), {})

    def test_bare_with_us_flag(self):
        with mock.patch.object(yahoo, "quote", return_value={"name": "Meta Platforms, Inc."}):
            self.assertEqual(usprofile.names(["META"], us=True), {"META": "Meta Platforms, Inc."})
            self.assertEqual(usprofile.names(["META"]), {"META": None})


if __name__ == "__main__":
    unittest.main()
