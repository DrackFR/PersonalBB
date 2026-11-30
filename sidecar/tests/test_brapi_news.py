import _isolation  # noqa: F401

import unittest
from unittest.mock import patch

from personalbb_worker import ai_exposure, app, brapifirst, events, gdelt_api
from personalbb_worker.sources import brapi_news


class BrapiNewsTest(unittest.TestCase):
    def test_market_and_company_filters(self):
        with patch.object(brapi_news, "_get", return_value={"results": [], "nextCursor": "next"}) as get:
            self.assertEqual(brapi_news.news({"sentiment": "neutral", "cursor": "p"})["nextCursor"], "next")
            get.assert_called_once_with("v2/news/market", {"sentiment": "neutral", "cursor": "p", "limit": 60}, "brapi")
            brapi_news.news({"ticker": "PETR4", "includeArticle": "true"})
            get.assert_called_with("v2/news", {"limit": 60, "includeArticle": "true", "tickers": "PETR4"}, "brapi")

    def test_portfolio_news_batching_and_importance(self):
        holdings = [f"TST{i}" for i in range(21)]
        stories = [{"results": [{"id": str(i), "title": str(i), "importance": i,
                                 "publishedAt": "2026-11-01T12:00:00Z"}]} for i in (1, 5)]
        with patch.object(brapifirst, "portfolio_tickers", return_value=holdings), \
             patch.object(brapi_news, "_get", side_effect=stories) as get:
            groups = brapi_news.news({"scope": "portfolio"})["groups"]
        self.assertEqual([g["brapi_id"] for g in groups], ["5", "1"])
        self.assertEqual(get.call_args_list[1].args[1]["tickers"], holdings[-1])

    def test_news_fallback(self):
        with patch.object(brapifirst, "brapi_ready", return_value="offline"), \
             patch.object(app, "_legacy_news", return_value={"groups": []}):
            self.assertEqual(app.h_news({})["brapi_error"], "offline")

    def test_screener_filters_portfolio_before_pagination(self):
        with patch.object(brapifirst, "portfolio_tickers", return_value=["VALE3"]), \
             patch.object(brapi_news, "_get", side_effect=[
                 {"results": [{"symbol": "PETR4"}], "pagination": {"hasMore": True}},
                 {"results": [{"symbol": "VALE3"}], "pagination": {"hasMore": False}},
             ]) as get:
            out = brapi_news.screen({"scope": "portfolio", "returnOnEquityMin": "0.15"})
        self.assertEqual(out["results"], [{"symbol": "VALE3"}])
        self.assertEqual(get.call_args.args[1]["returnOnEquityMin"], "0.15")

    def test_earnings_forwards_documented_parameters(self):
        with patch.object(brapifirst, "brapi_ready", return_value=None), \
             patch.object(brapi_news, "_get", return_value={"results": [], "pagination": {"hasMore": False}}) as get:
            out = events.h_ern({"symbols": "VALE3", "cnpjs": "123", "from": "2026-11-01", "to": "2026-12-01",
                                "types": "quarterly", "status": "published", "dateStatus": "confirmed"})
        self.assertEqual(out["source_used"], "brapi")
        self.assertEqual(get.call_args.args[1]["cnpjs"], "123")
        self.assertEqual(get.call_args.args[1]["dateStatus"], "confirmed")

    def test_gdelt_does_not_resolve_holdings_from_public_route(self):
        with patch.object(brapifirst, "brapi_ready", return_value=None), \
             patch.object(brapi_news, "_get", return_value={"results": [
                 {"id": "one", "title": "Results", "publishedAt": "2026-11-01T12:00:00Z"}
             ]}) as get, patch.object(brapifirst, "portfolio_tickers") as holdings:
            self.assertEqual(gdelt_api.h_articles({"ticker": "PETR4", "scope": "portfolio"})["source_used"], "brapi")
        holdings.assert_not_called()
        self.assertEqual(get.call_args.args[1]["tickers"], "PETR4")

    def test_portfolio_scope_is_personal(self):
        public = ai_exposure.PUBLIC_WHEN
        for route in (r"^/api/news$", r"^/api/ern$", r"^/api/stocks/screener$"):
            self.assertTrue(public[route]({}, ()))
            self.assertFalse(public[route]({"scope": "portfolio"}, ()))
            self.assertFalse(public[route]({"tickers": "PORT"}, ()))
