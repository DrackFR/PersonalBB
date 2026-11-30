"""brapi Pro source + COMP comparables. Network is mocked; payloads mirror the
documented /api/quote/{tickers}?modules=... and /api/quote/list shapes."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from unittest import mock

from personalbb_worker import comps, config, fixtures, net, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import brapi, brapi_pro

B = 1e9


def setUpModule():
    # COMP fills empty brapi consensus from Yahoo (comps.yahoo_consensus): never over the network here.
    p = mock.patch("personalbb_worker.analyst.snapshot", side_effect=LookupError("sem rede nos testes"))
    p.start()
    unittest.addModuleCleanup(p.stop)


def quote_result(sym, price=10.0, mcap=10 * B, ks=None, fd=None, inc=None, bal=None, requested=None):
    r = {"symbol": sym, "shortName": sym, "longName": f"{sym} SA", "currency": "BRL",
         "regularMarketPrice": price, "marketCap": mcap,
         "defaultKeyStatistics": ks or {}, "financialData": fd or {},
         "incomeStatementHistory": inc or [], "balanceSheetHistory": bal or [],
         "summaryProfile": {"sectorDisp": "Energia"}}
    if requested:
        r["requestedSymbol"] = requested
    return r


def list_item(sym, mcap, sector="Energy Minerals", volume=1e6, typ="stock"):
    return {"stock": sym, "name": sym, "close": 10.0, "change": 0.1, "volume": volume, "market_cap": mcap,
            "logo": "", "sector": sector, "subsector": None, "type": typ, "subType": "stock"}


def clear_cache():
    conn = brapi_pro._db()
    conn.execute("DELETE FROM brapi_pro_quote")
    conn.execute("DELETE FROM brapi_pro_list")
    conn.commit()


class _Live(unittest.TestCase):
    """Live mode with a fake token; every test patches the network itself. These tests pin the v1 `modules=` path
    (brapi_pro.V2_FIRST off), which is the fallback once v2 fails; the v2-first path is test_brapi_stocks.py."""

    def setUp(self):
        self._p = [mock.patch.object(config, "MODE", "live"), mock.patch.object(config, "BRAPI_TOKEN", "tok-test"),
                   mock.patch.object(brapi_pro, "V2_FIRST", False)]
        for p in self._p:
            p.start()
        clear_cache()

    def tearDown(self):
        for p in self._p:
            p.stop()


class MetricsTest(unittest.TestCase):
    def rec(self, **kw):
        return {"ticker": kw.pop("sym", "AAAA3"), "data": quote_result(kw.pop("sym2", "AAAA3"), **kw),
                "source": "brapi Pro", "ingested_at": "2026-10-27T00:00:00+00:00"}

    def test_provided_values_win(self):
        r = comps.metrics(self.rec(ks={"enterpriseValue": 12 * B, "priceToBook": 1.5, "enterpriseToEbitda": 4.0,
                                       "enterpriseToRevenue": 1.2, "dividendYield": 0.07},
                                   fd={"returnOnEquity": 0.2, "grossMargins": 0.5, "ebitdaMargins": 0.3,
                                       "profitMargins": 0.1, "ebitda": 3 * B, "totalDebt": 4 * B, "totalCash": 2 * B}))
        self.assertEqual(r["ev"], 12 * B)
        self.assertEqual(r["pvp"], 1.5)
        self.assertEqual(r["ev_ebitda"], 4.0)
        self.assertEqual(r["dy"], 0.07)
        for k in ("ev", "pvp", "ev_ebitda", "ev_revenue", "dy", "roe", "gross_margin"):
            self.assertEqual(r["basis"][k], "provided", k)
        self.assertEqual(r["basis"]["net_debt_ebitda"], "computed")
        self.assertAlmostEqual(r["net_debt_ebitda"], 2 / 3)

    def test_computed_from_raw_fields(self):
        r = comps.metrics(self.rec(price=20.0, mcap=20 * B,
                                   fd={"totalRevenue": 40 * B, "ebitda": 8 * B, "grossProfits": 16 * B,
                                       "totalDebt": 10 * B, "totalCash": 4 * B},
                                   ks={"netIncomeToCommon": 2 * B},
                                   inc=[{"endDate": "2024-12-31", "ebit": 1 * B, "netIncome": 1 * B},
                                        {"endDate": "2025-12-31", "ebit": 5 * B, "cleanNopat": 3.3 * B,
                                         "netIncome": 2 * B}],
                                   bal=[{"endDate": "2025-12-31", "shareholdersEquity": 25 * B}]))
        self.assertAlmostEqual(r["ev"], 26 * B)                # 20 + 10 - 4
        self.assertAlmostEqual(r["pe"], 10.0)                  # 20 / 2
        self.assertAlmostEqual(r["pvp"], 0.8)                  # 20 / 25
        self.assertAlmostEqual(r["ev_ebitda"], 26 / 8)
        self.assertAlmostEqual(r["ev_revenue"], 26 / 40)
        self.assertAlmostEqual(r["roe"], 2 / 25)
        self.assertAlmostEqual(r["roic"], 3.3 / (25 + 6))     # latest annual cleanNopat / (PL + dív. líq.)
        self.assertAlmostEqual(r["gross_margin"], 0.4)
        self.assertAlmostEqual(r["ebitda_margin"], 0.2)
        self.assertAlmostEqual(r["net_margin"], 0.05)
        self.assertAlmostEqual(r["net_debt_ebitda"], 6 / 8)
        for k in ("ev", "pe", "pvp", "ev_ebitda", "roic", "roe"):
            self.assertEqual(r["basis"][k], "computed", k)

    def test_roic_falls_back_to_taxed_ebit(self):
        r = comps.metrics(self.rec(fd={"totalDebt": 0.0, "totalCash": 0.0},
                                   inc=[{"endDate": "2025-12-31", "ebit": 10 * B}],
                                   bal=[{"endDate": "2025-12-31", "shareholdersEquity": 66 * B}]))
        self.assertAlmostEqual(r["roic"], 10 * (1 - comps.TAX_RATE) / 66)

    def test_missing_is_null_never_zero(self):
        r = comps.metrics(self.rec(mcap=None, ks={}, fd={}))
        for k in ("market_cap", "ev", "pe", "pvp", "ev_ebitda", "ev_revenue", "dy", "roe", "roic",
                  "gross_margin", "net_debt_ebitda", "target_mean", "n_analysts", "target_upside"):
            self.assertIsNone(r[k], k)
            self.assertNotIn(k, r["basis"])
        self.assertIsNone(r["recommendation"])

    def test_negative_multiple_is_null(self):
        r = comps.metrics(self.rec(ks={"netIncomeToCommon": -1 * B}, fd={"ebitda": -2 * B, "totalDebt": 1 * B,
                                                                           "totalCash": 0.0}))
        self.assertIsNone(r["pe"])
        self.assertIsNone(r["ev_ebitda"])
        self.assertIsNone(r["net_debt_ebitda"])
        self.assertTrue(r["notes"])

    def test_third_party_analyst_fields(self):
        r = comps.metrics(self.rec(price=20.0, fd={"targetMeanPrice": 25.0, "numberOfAnalystOpinions": 7,
                                                   "recommendationKey": "buy"}))
        self.assertEqual(r["target_mean"], 25.0)
        self.assertEqual(r["n_analysts"], 7)
        self.assertEqual(r["recommendation"], "buy")
        self.assertAlmostEqual(r["target_upside"], 0.25)
        self.assertIn("target_mean", comps.THIRD_PARTY)


class StatsAndPeersTest(unittest.TestCase):
    def test_median_mean_premium(self):
        rows = [{"pe": 5.0, "roe": 0.1}, {"pe": 10.0, "roe": None}, {"pe": 15.0, "roe": 0.3}, {"pe": None, "roe": 0.2}]
        med, mean, cnt = comps._stats(rows)
        self.assertEqual(med["pe"], 10.0)
        self.assertEqual(mean["pe"], 10.0)
        self.assertEqual(cnt["pe"], 3)
        self.assertAlmostEqual(med["roe"], 0.2)
        self.assertIsNone(med["ev"])
        prem = comps.premium({"pe": 12.0, "roe": 0.1, "ev": 5.0}, med)
        self.assertAlmostEqual(prem["pe"], 0.2)
        self.assertAlmostEqual(prem["roe"], -0.5)
        self.assertIsNone(prem["ev"])  # median missing

    def test_select_peers_by_sector_and_mcap(self):
        stocks = [list_item("TGTA3", 100 * B),
                  list_item("TGTA4", 100 * B, volume=9e9),       # same company, other class
                  list_item("NEAR3", 90 * B), list_item("NEAR4", 90 * B, volume=5e6),  # keep most liquid class
                  list_item("NEAR3F", 90 * B, volume=9e9),       # fractional
                  list_item("MIDD3", 50 * B), list_item("FARR3", 1 * B), list_item("BIGG3", 400 * B),
                  list_item("OTHR3", 100 * B, sector="Finance"), list_item("NOMC3", None),
                  list_item("FUND11", 100 * B, typ="fund")]
        peers, info = comps.select_peers("TGTA3", stocks, n=3)
        self.assertEqual(peers, ["NEAR4", "MIDD3", "BIGG3"])
        self.assertEqual(info["sector"], "Energy Minerals")
        self.assertEqual(info["candidates"], 4)
        with self.assertRaises(LookupError):
            comps.select_peers("ZZZZ3", stocks)

    def test_parse_tickers(self):
        self.assertEqual(comps.parse_tickers("petr4, vale3 PETR4"), ["PETR4", "VALE3"])
        with self.assertRaises(ValueError):
            comps.parse_tickers("DROP;TABLE")


class BrapiProSourceTest(_Live):
    def test_no_token_error(self):
        with mock.patch.object(config, "BRAPI_TOKEN", ""), mock.patch.object(net, "get_json") as g:
            with self.assertRaises(brapi_pro.TokenMissing) as cm:
                brapi_pro.fundamentals(["PETR4"])
            self.assertEqual(str(cm.exception), "brapi Pro token ausente (defina BRAPI_TOKEN)")
            g.assert_not_called()

    def test_fixtures_mode_never_hits_network(self):
        with mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(net, "get_json") as g:
            res = brapi_pro.fundamentals(["PETR4"])
            self.assertEqual(res["missing"], ["PETR4"])
            with self.assertRaises(SourceError):
                brapi_pro.quote_list()
            g.assert_not_called()

    def test_batching_cache_ttl_and_provenance(self):
        tickers = [f"T{i:03d}3" for i in range(25)]
        calls = []

        def fake(url, source):
            self.assertNotIn("tok-test", source)
            batch = url.split("/quote/")[1].split("?")[0].split(",")
            calls.append(batch)
            return {"results": [quote_result(t) for t in batch if t != "T0053"]}  # brapi omits unknown tickers
        with mock.patch.object(net, "get_json", side_effect=fake), mock.patch.object(brapi_pro, "_now", return_value=1000.0):
            res = brapi_pro.fundamentals(tickers)
        self.assertEqual([len(c) for c in calls], [20, 5])
        self.assertEqual(res["missing"], ["T0053"])
        row = store.one("SELECT source, ingested_at FROM brapi_pro_quote WHERE ticker='T0013'")
        self.assertEqual(row["source"], "brapi Pro")
        self.assertTrue(row["ingested_at"])
        # within TTL: served from sqlite, no network
        with mock.patch.object(net, "get_json", side_effect=AssertionError("network")), \
                mock.patch.object(brapi_pro, "_now", return_value=1000.0 + brapi_pro.TTL - 1):
            res = brapi_pro.fundamentals(["T0013"])
        self.assertFalse(res["records"]["T0013"]["stale"])
        # past TTL: refetch; on failure serve the stale copy
        with mock.patch.object(net, "get_json", side_effect=SourceError("brapi Pro", "HTTP 500", 500)), \
                mock.patch.object(brapi_pro, "_now", return_value=1000.0 + brapi_pro.TTL + 1):
            res = brapi_pro.fundamentals(["T0013"])
        self.assertTrue(res["records"]["T0013"]["stale"])
        self.assertTrue(res["errors"])
        with mock.patch.object(net, "get_json", return_value={"results": [quote_result("T0013", price=99.0)]}) as g, \
                mock.patch.object(brapi_pro, "_now", return_value=1000.0 + brapi_pro.TTL + 1):
            res = brapi_pro.fundamentals(["T0013"])
        g.assert_called_once()
        self.assertEqual(res["records"]["T0013"]["data"]["regularMarketPrice"], 99.0)

    def test_requested_symbol_and_404(self):
        with mock.patch.object(net, "get_json", return_value={"results": [quote_result("NEW3", requested="OLD3")]}):
            self.assertIn("OLD3", brapi_pro.fundamentals(["OLD3"])["records"])
        with mock.patch.object(net, "get_json", side_effect=SourceError("brapi Pro", "HTTP 404", 404)):
            res = brapi_pro.fundamentals(["NONE3"])
        self.assertEqual(res["missing"], ["NONE3"])
        self.assertEqual(res["errors"], [])

    def test_unknown_module_rejected(self):
        with self.assertRaises(ValueError):
            brapi_pro.fundamentals(["PETR4"], "summaryProfile,bogus")

    def test_quote_list_paginates_and_caches(self):
        pages = [{"stocks": [list_item("AAAA3", B)], "hasNextPage": True},
                 {"stocks": [list_item("BBBB3", B)], "hasNextPage": False}]
        # the v1 list (/api/quote/list): pinned to the no-token path, where v2 is not tried; the v2 list (/api/v2/tickers,
        # tried first with a token) has its own pagination test in test_brapi_v2_stocks
        with mock.patch.object(config, "BRAPI_TOKEN", ""), mock.patch.object(net, "get_json", side_effect=pages) as g:
            lst = brapi_pro.quote_list()
            self.assertEqual([s["stock"] for s in lst["stocks"]], ["AAAA3", "BBBB3"])
            self.assertEqual(g.call_count, 2)
            brapi_pro.quote_list()
            self.assertEqual(g.call_count, 2)  # cached


class CompsEndToEndTest(_Live):
    def test_comps_sector_peers(self):
        stocks = [list_item("TGTA3", 100 * B), list_item("PEER3", 80 * B), list_item("PEES3", 120 * B),
                  list_item("FARX3", 2 * B)]
        fd = {"ebitda": 10 * B, "totalDebt": 20 * B, "totalCash": 5 * B, "totalRevenue": 50 * B}

        def fake(url, source):
            if "/quote/list" in url:
                return {"stocks": stocks, "hasNextPage": False}
            batch = url.split("/quote/")[1].split("?")[0].split(",")
            pe = {"TGTA3": 12.0, "PEER3": 8.0, "PEES3": 10.0}
            return {"results": [quote_result(t, ks={"trailingPE": pe.get(t)}, fd=fd) for t in batch if t != "FARX3"]}
        with mock.patch.object(net, "get_json", side_effect=fake):
            r = comps.h_comps({"n": "2"}, "tgta3")
        self.assertEqual([x["ticker"] for x in r["peers"]], ["PEES3", "PEER3"])
        self.assertEqual(r["selection"]["method"], "sector")
        self.assertEqual(r["median"]["pe"], 9.0)
        self.assertAlmostEqual(r["premium_vs_median"]["pe"], 12 / 9 - 1)
        self.assertEqual(r["source"], "brapi Pro")
        self.assertTrue(r["ingested_at"])

    def test_comps_explicit_peers_missing_and_no_token(self):
        def fake(url, source):
            if "/quote/list" in url:
                raise SourceError("brapi", "HTTP 500", 500)
            return {"results": [quote_result("TGTA3"), quote_result("PEER3")]}
        with mock.patch.object(net, "get_json", side_effect=fake):
            r = comps.comps("TGTA3", "PEER3,GONE3")
        self.assertEqual(r["selection"]["method"], "explicit")
        self.assertEqual(r["missing"], ["GONE3"])
        clear_cache()
        with mock.patch.object(config, "BRAPI_TOKEN", ""), \
                mock.patch.object(net, "get_json", side_effect=SourceError("brapi", "HTTP 500", 500)):
            with self.assertRaises(LookupError):
                comps.comps("TGTA3", "PEER3")

    def test_routes(self):
        pats = [p for p, _ in comps.ROUTES_GET]
        self.assertIn(r"^/api/comps/([A-Za-z0-9.]+)$", pats)
        self.assertIn(r"^/api/pro/([A-Za-z0-9.]+)$", pats)


class FixtureCompsTest(unittest.TestCase):
    def test_demo3_offline_and_deterministic(self):
        with mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(net, "get_json") as g:
            a = comps.h_comps({}, fixtures.TICKER)
            b = comps.h_comps({}, fixtures.TICKER)
            g.assert_not_called()
        self.assertEqual(a["rows"], b["rows"])
        self.assertEqual(a["source"], fixtures.SOURCE)
        self.assertTrue(a["fixture"])
        self.assertEqual(a["target"]["ticker"], "DEMO3")
        self.assertGreaterEqual(len(a["peers"]), 5)
        self.assertIsNotNone(a["median"]["pe"])
        neg = next(r for r in a["peers"] if r["ticker"] == "DEMC4")
        self.assertIsNone(neg["pe"])  # negative earnings -> null, not a negative multiple

    def test_fixtures_mode_other_ticker(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            with self.assertRaises(LookupError):
                comps.comps("PETR4")


class BrapiRangeTest(unittest.TestCase):
    def test_range_rules(self):
        with mock.patch.object(config, "BRAPI_TOKEN", ""):
            self.assertEqual(brapi.check_range(None), "3mo")
            with self.assertRaises(LookupError):
                brapi.check_range("max")
        with mock.patch.object(config, "BRAPI_TOKEN", "tok-test"):
            self.assertEqual(brapi.check_range("10Y"), "10y")
        with self.assertRaises(ValueError):
            brapi.check_range("20y")

    def test_quote_long_range_url(self):
        store.db().execute("DELETE FROM kv WHERE k LIKE 'brapi:ZZZZ3:%'")
        payload = {"results": [{"symbol": "ZZZZ3", "regularMarketPrice": 1.0, "usedRange": "max",
                                "historicalDataPrice": [{"date": 1700000000, "open": 1, "high": 1, "low": 1,
                                                         "close": 1.0, "volume": 5}]}]}
        with mock.patch.object(config, "BRAPI_TOKEN", "tok-test"), \
                mock.patch.object(brapi, "get_json", return_value=payload) as g:
            d = brapi.history("ZZZZ3")
        self.assertIn("range=max", g.call_args[0][0])
        self.assertEqual(d["range"], "max")
        self.assertEqual(d["bars"], 1)


class YahooConsensusTest(unittest.TestCase):
    def test_fills_only_what_brapi_left_empty(self):
        y = {"target_mean": 30.0, "target_high": 40.0, "target_low": 20.0, "target_upside": 0.5, "recommendation": "buy",
             "recommendation_mean": 2.0, "n_analysts": 9}
        rows = [{"ticker": "AAA3", "price": 20.0, "target_mean": None, "recommendation": None, "basis": {}},
                {"ticker": "BBB3", "price": 10.0, "target_mean": 12.0, "basis": {"target_mean": "provided"}}]
        errors = []
        with mock.patch("personalbb_worker.analyst.snapshot", return_value={}) as snap,              mock.patch("personalbb_worker.analyst.compact", return_value=y):
            comps.yahoo_consensus(rows, errors)
        snap.assert_called_once_with("AAA3")           # BBB3 already had a brapi target
        self.assertEqual(rows[0]["target_mean"], 30.0)
        self.assertEqual(rows[0]["basis"]["target_mean"], "yahoo")
        self.assertEqual(rows[1]["target_mean"], 12.0)
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
