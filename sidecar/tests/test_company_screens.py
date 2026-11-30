"""Single-security screens on the brapi v2 data (round "screens: company"): COMP's optional v2 columns and
same-activity peers, the stored as-traded bars route for CHART's "Sem ajuste", and brapi's ranked news as chart
events. Network mocked (shapes of the live answers of 2026-11-29, trimmed)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from unittest import mock

from personalbb_worker import ai_exposure, brapifirst, brapitickers as BT, chartfields, comps, config, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import brapi, brapi_news, brapi_pro, brapi_stocks as bs

B = 1e9


def list_item(sym, mcap, sector="Energy Minerals", volume=1e6, typ="stock"):
    return {"stock": sym, "name": sym, "close": 10.0, "volume": volume, "market_cap": mcap, "sector": sector,
            "subsector": None, "type": typ}


def record(sym, ks=None, fd=None):
    data = {"symbol": sym, "longName": f"{sym} SA", "regularMarketPrice": 10.0, "marketCap": 10 * B,
            "defaultKeyStatistics": ks or {}, "financialData": fd or {}, "incomeStatementHistory": [],
            "balanceSheetHistory": []}
    return {"ticker": sym, "data": data, "source": "brapi v2", "ingested_at": "2026-11-29T00:00:00+00:00", "stale": False}


REVENUE = {"results": [{"requestedSymbol": "TGTA3", "symbol": "TGTA3", "issuerCode": "TGTA", "years": [
    {"fiscalYear": 2024, "activities": [{"activity": "oil_gas.upstream", "activityLabel": "E&P", "share": 0.8}]},
    {"fiscalYear": 2025, "activities": [{"activity": "oil_gas.refining", "activityLabel": "Refino", "share": 0.55},
                                        {"activity": "oil_gas.upstream", "activityLabel": "E&P", "share": 0.39}]}]}],
    "missing": [], "errors": [], "source": bs.SOURCE, "ingested_at": "2026-11-29T00:00:00+00:00", "stale": False}
COMPARE = {"data": {"activity": {"code": "oil_gas.refining"}, "issuers": [
    {"issuerCode": "TGTA", "name": "Target"}, {"issuerCode": "REFA", "name": "Refinaria A"},
    {"issuerCode": "REFB", "name": "Refinaria B"}, {"issuerCode": "F1AN", "name": "BDR sem ação"}]},
    "source": bs.SOURCE, "ingested_at": "2026-11-29T00:00:00+00:00", "stale": False}
STOCKS = [list_item("TGTA3", 100 * B), list_item("REFA3", 90 * B, volume=5e5), list_item("REFA4", 90 * B, volume=9e6),
          list_item("REFB3", 10 * B), list_item("OTHR3", 101 * B), list_item("REFB3F", 10 * B)]


class CompsOptionalAndActivityTest(unittest.TestCase):
    def setUp(self):
        self._p = [mock.patch.object(config, "MODE", "live"), mock.patch.object(config, "BRAPI_TOKEN", "tok-test"),
                   mock.patch("personalbb_worker.analyst.snapshot", side_effect=LookupError("sem rede"))]
        for p in self._p:
            p.start()

    def tearDown(self):
        for p in self._p:
            p.stop()

    def test_optional_columns_come_from_v2_fields_and_stay_out_of_shared_registries(self):
        r = comps.metrics(record("AAAA3", ks={"beta": 1.3, "pegRatio": 0.4},
                                 fd={"debtToEquity": 0.72, "currentRatio": 1.1, "revenueGrowth": -0.05, "earningsGrowth": 0.2}))
        self.assertEqual((r["beta"], r["peg"], r["debt_to_equity"], r["current_ratio"]), (1.3, 0.4, 0.72, 1.1))
        self.assertEqual((r["revenue_growth"], r["earnings_growth"]), (-0.05, 0.2))
        self.assertEqual(r["basis"]["beta"], "provided")
        self.assertIsNone(comps.metrics(record("BBBB3"))["beta"])  # missing = null, never 0
        keys = {k for k, *_ in comps.METRICS}
        self.assertFalse(comps.OPTIONAL & keys)  # W / FLDS / compfree list METRICS only
        self.assertIn("beta", comps.STAT_KEYS)

    def _fund(self, tickers, force=False):
        return {"records": {t: record(t, ks={"trailingPE": 10.0}) for t in tickers}, "missing": [], "errors": [],
                "source": "brapi v2"}

    def test_activity_peers_map_issuer_roots_to_the_most_liquid_b3_class(self):
        with mock.patch.object(brapi_pro, "quote_list", return_value={"stocks": STOCKS, "source": "brapi", "ingested_at": None}), \
                mock.patch.object(bs, "revenue_sources", return_value=REVENUE), \
                mock.patch.object(bs, "revenue_compare", return_value=COMPARE) as cmp, \
                mock.patch.object(brapi_pro, "fundamentals", side_effect=self._fund):
            r = comps.h_comps({"peers_by": "activity", "n": "5"}, "TGTA3")
        cmp.assert_called_once()
        self.assertEqual(cmp.call_args.args[0], "oil_gas.refining")  # largest share of the newest year
        self.assertEqual([p["ticker"] for p in r["peers"]], ["REFA4", "REFB3"])  # liquid class; no target, no fractional
        sel = r["selection"]
        self.assertEqual((sel["method"], sel["activity"], sel["issuers"], sel["candidates"]), ("activity", "oil_gas.refining", 4, 2))
        self.assertTrue(any(m["key"] == "beta" and m["optional"] for m in r["metrics"]))
        self.assertFalse(next(m for m in r["metrics"] if m["key"] == "pe")["optional"])

    def test_activity_failure_falls_back_to_sector_and_says_why(self):
        with mock.patch.object(brapi_pro, "quote_list", return_value={"stocks": STOCKS, "source": "brapi", "ingested_at": None}), \
                mock.patch.object(bs, "revenue_sources", side_effect=SourceError(bs.SOURCE, "HTTP 403")), \
                mock.patch.object(brapi_pro, "fundamentals", side_effect=self._fund):
            r = comps.h_comps({"peers_by": "activity", "n": "2"}, "TGTA3")
        self.assertEqual(r["selection"]["method"], "sector")
        self.assertIn("403", r["selection"]["activity_error"])
        with self.assertRaises(ValueError):
            comps.h_comps({"peers_by": "x"}, "TGTA3")


class RawBarsRouteTest(unittest.TestCase):
    def setUp(self):
        conn = store.db()
        conn.execute(brapi.RAW_SCHEMA)
        conn.execute("DELETE FROM brapi_bar_raw WHERE ticker IN ('RAWB3', 'NONE3')")
        conn.executemany("INSERT INTO brapi_bar_raw VALUES (?,?,?,?,?,?,?,?)", [
            ("RAWB3", "2026-11-26", 30.0, 31.0, 29.5, 30.5, "brapi", "2026-11-28T00:00:00+00:00"),
            ("RAWB3", "2026-11-27", 30.5, 32.0, 30.0, 31.8, "brapi", "2026-11-29T00:00:00+00:00"),
            ("RAWB3", "2026-11-25", None, None, None, None, "brapi", "2026-11-28T00:00:00+00:00")])
        conn.commit()

    def test_as_traded_bars_from_the_store_without_network(self):
        with mock.patch("personalbb_worker.net.get_json", side_effect=AssertionError("no network")):
            r = BT.h_raw_bars({}, "rawb3")
            later = BT.h_raw_bars({"start": "2026-11-27"}, "RAWB3")
            none = BT.h_raw_bars({}, "NONE3")
        self.assertEqual([b["date"] for b in r["bars"]], ["2026-11-26", "2026-11-27"])  # null close left out
        self.assertEqual(r["bars"][1], {"date": "2026-11-27", "open": 30.5, "high": 32.0, "low": 30.0, "close": 31.8})
        self.assertEqual((r["first"], r["last"], r["ingested_at"]), ("2026-11-26", "2026-11-27", "2026-11-29T00:00:00+00:00"))
        self.assertEqual(later["count"], 1)
        self.assertEqual(none["bars"], [])
        self.assertTrue(none["note"])
        with self.assertRaises(ValueError):
            BT.h_raw_bars({}, "AAPL")
        with self.assertRaises(ValueError):
            BT.h_raw_bars({"start": "ontem"}, "RAWB3")

    def test_route_is_mounted_and_public(self):
        pats = [p for p, _ in BT.ROUTES_GET]
        self.assertIn(r"^/api/brapi/stocks/raw-bars/([A-Za-z0-9]+)$", pats)
        self.assertEqual(ai_exposure.ROUTES["brapitickers"][r"^/api/brapi/stocks/raw-bars/([A-Za-z0-9]+)$"], ai_exposure.PUBLIC)


NEWS = {"results": [
    {"id": "a", "title": "Dividendos extraordinários", "url": "https://x/a", "publishedAt": "2026-11-20T10:00:00.000Z",
     "importance": 4, "eventType": "dividends", "sentiment": {"label": "positive", "score": 0.6},
     "sources": [{"name": "Valor"}]},
    {"id": "b", "title": "Recomendação", "url": "https://x/b", "publishedAt": "2026-11-21T10:00:00.000Z",
     "importance": 3, "eventType": "analyst", "sentiment": {"label": "mixed"}, "sources": []}]}


class ChartNewsEventsTest(unittest.TestCase):
    def setUp(self):
        store.db().execute("DELETE FROM kv WHERE k LIKE 'chart:bnews:%'")
        store.db().commit()

    def test_brapi_stories_become_news_markers_with_importance(self):
        with mock.patch.object(brapifirst, "brapi_ready", return_value=None), \
                mock.patch.object(brapi_news, "request", return_value=NEWS) as req:
            evs, notes = chartfields.brapi_news_events("PETR4", "2026-11-01", "2026-11-29", 3)
            again, _ = chartfields.brapi_news_events("PETR4", "2026-11-01", "2026-11-29", 3)
        self.assertEqual(req.call_count, 1)  # cached (monthly quota)
        params = req.call_args.args[1]
        self.assertEqual((params["tickers"], params["minImportance"], params["from"]), ("PETR4", 3, "2026-11-01"))
        self.assertEqual(len(evs), 2)
        a = next(e for e in evs if e["link"] == "https://x/a")
        self.assertEqual((a["type"], a["date"], a["publisher"], a["alert"]), ("news", "2026-11-20", "Valor", True))
        self.assertEqual(a["detail"]["importance"], 4)
        self.assertEqual(a["detail"]["event_type"], "dividends")
        self.assertFalse(next(e for e in evs if e["link"] == "https://x/b")["alert"])
        self.assertEqual(len(again), 2)
        self.assertTrue(notes)

    def test_not_ready_or_failing_brapi_adds_nothing(self):
        with mock.patch.object(brapifirst, "brapi_ready", return_value="sem token"), \
                mock.patch.object(brapi_news, "request", side_effect=AssertionError("no call")):
            self.assertEqual(chartfields.brapi_news_events("PETR4", "2026-11-01", "2026-11-29"), ([], []))
        with mock.patch.object(brapifirst, "brapi_ready", return_value=None), \
                mock.patch.object(brapi_news, "request", side_effect=SourceError("brapi", "HTTP 500")):
            evs, notes = chartfields.brapi_news_events("VALE3", "2026-11-01", "2026-11-29")
        self.assertEqual(evs, [])
        self.assertIn("500", notes[0])

    def test_min_importance_parameter(self):
        self.assertEqual(chartfields._importance({}), chartfields.NEWS_MIN_IMPORTANCE)
        self.assertEqual(chartfields._importance({"minImportance": "9"}), 5)
        with self.assertRaises(ValueError):
            chartfields._importance({"minImportance": "alta"})


if __name__ == "__main__":
    unittest.main()
