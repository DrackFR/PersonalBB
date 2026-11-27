"""DG-5 tests (offline, fixtures only): canaries + SOURCES surfacing, GDELT DOC 2.0, Deribit, Wikimedia Pageviews."""

from _isolation import TMP as _TMP  # noqa: F401  (must stay the first import: pins temp state/data dirs)

import json
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import (
    ai_exposure,
    app,
    attention,
    canaries,
    config,
    connectors,
    deribit_api,
    gdelt_api,
    net,
    sources_inventory as si,
    volsurface,
)
from personalbb_worker.net import SourceError
from personalbb_worker.sources import deribit, gdelt, wikimedia


# ------------------------------------------------------------------ Fixtures

FX_YAHOO_QS = {
    "earningsTrend": {"trend": [{"period": "0q", "earningsEstimate": {"avg": {"raw": 1.52}}}]},
    "earnings": {"earningsChart": {"quarterly": [{"date": "3Q2026", "actual": {"raw": 1.48}, "estimate": {"raw": 1.42}}]}},
    "defaultKeyStatistics": {"forwardPE": {"raw": 28.4}},
    "price": {"symbol": "AAPL", "regularMarketPrice": {"raw": 225.0}},
    "calendarEvents": {"earnings": {"earningsDate": [{"raw": 1798761600}]}},
    "financialData": {"currentPrice": {"raw": 225.0}, "targetMeanPrice": {"raw": 245.0}},
    "recommendationTrend": {"trend": [{"period": "0m", "strongBuy": 12, "buy": 20, "hold": 8, "sell": 1, "strongSell": 0}]},
    "summaryDetail": {"trailingPE": {"raw": 32.1}},
    "upgradeDowngradeHistory": {"history": [{"epochGradeDate": 1795000000, "firm": "Demo", "toGrade": "Buy", "action": "main"}]},
}

FX_GDELT_VOL = {
    "timeline": [{
        "series": "Volume Intensity",
        "data": [
            {"date": f"202611{d:02d}T000000Z", "value": 0.05 + (0.01 if d % 3 == 0 else 0.0) + (0.45 if d >= 22 else 0.0)}
            for d in range(1, 26)
        ],
    }],
}

FX_GDELT_TONE = {
    "timeline": [{
        "series": "Average Tone",
        "data": [
            {"date": f"202611{d:02d}T000000Z", "value": -0.5 + (1.2 if d >= 22 else 0.0)}
            for d in range(1, 26)
        ],
    }],
}

FX_GDELT_ARTLIST = {
    "articles": [
        {
            "url": "https://example.com/news/petrobras-1",
            "title": "Petrobras reports quarterly production increase",
            "seendate": "20261125T143000Z",
            "domain": "example.com",
            "language": "English",
            "sourcecountry": "Brazil",
            "tone": 1.42,
            "body": "SHOULD NEVER BE KEPT",
        },
        {
            "url": "https://example.com/news/petrobras-1",  # duplicate URL dropped
            "title": "Duplicate",
            "seendate": "20261125T143000Z",
        },
    ],
}

FX_DERIBIT_OPTS = [
    {"instrument_name": "BTC-25DEC26-85000-P", "underlying_price": 92000.0, "mark_iv": 58.2,
     "bid_price": 0.021, "ask_price": 0.023, "mark_price": 0.022, "last": 0.022, "open_interest": 320.0, "volume": 12.0, "volume_usd": 1104000.0},
    {"instrument_name": "BTC-25DEC26-90000-P", "underlying_price": 92000.0, "mark_iv": 55.0,
     "bid_price": 0.038, "ask_price": 0.040, "mark_price": 0.039, "last": 0.039, "open_interest": 410.0, "volume": 25.0, "volume_usd": 2300000.0},
    {"instrument_name": "BTC-25DEC26-95000-C", "underlying_price": 92000.0, "mark_iv": 54.0,
     "bid_price": 0.035, "ask_price": 0.037, "mark_price": 0.036, "last": 0.036, "open_interest": 500.0, "volume": 30.0, "volume_usd": 2760000.0},
    {"instrument_name": "BTC-25DEC26-105000-C", "underlying_price": 92000.0, "mark_iv": 57.5,
     "bid_price": 0.014, "ask_price": 0.016, "mark_price": 0.015, "last": 0.015, "open_interest": 280.0, "volume": 10.0, "volume_usd": 920000.0},
    {"instrument_name": "BTC-26MAR27-90000-P", "underlying_price": 94500.0, "mark_iv": 60.0,
     "bid_price": 0.075, "ask_price": 0.079, "mark_price": 0.077, "last": 0.077, "open_interest": 210.0, "volume": 5.0, "volume_usd": 472500.0},
    {"instrument_name": "BTC-26MAR27-100000-C", "underlying_price": 94500.0, "mark_iv": 59.0,
     "bid_price": 0.068, "ask_price": 0.072, "mark_price": 0.070, "last": 0.070, "open_interest": 290.0, "volume": 8.0, "volume_usd": 756000.0},
]

FX_DERIBIT_FUTS = [
    {"instrument_name": "BTC-PERPETUAL", "mark_price": 91850.0, "estimated_delivery_price": 91800.0,
     "bid_price": 91845.0, "ask_price": 91855.0, "open_interest": 900000000.0, "volume_usd": 450000000.0, "funding_8h": 0.00012},
    {"instrument_name": "BTC-25DEC26", "mark_price": 92500.0, "estimated_delivery_price": 91800.0,
     "bid_price": 92490.0, "ask_price": 92510.0, "open_interest": 320000000.0, "volume_usd": 120000000.0},
    {"instrument_name": "BTC-26MAR27", "mark_price": 94500.0, "estimated_delivery_price": 91800.0,
     "bid_price": 94480.0, "ask_price": 94520.0, "open_interest": 180000000.0, "volume_usd": 65000000.0},
]

FX_DERIBIT_DVOL = {
    "data": [
        [1794787200000 + i * 86400 * 1000, 51.0 + i * 0.2, 53.0 + i * 0.2, 50.0 + i * 0.2, 52.0 + i * 0.2]
        for i in range(12)
    ],
}

FX_DERIBIT_HV = [[1795564800000, 46.5], [1795651200000, 47.2]]

FX_WIKI_PV = {
    "items": [
        {"project": "en.wikipedia", "article": "Apple_Inc.", "granularity": "daily",
         "timestamp": f"202611{d:02d}00", "access": "all-access", "agent": "user",
         "views": 4000 + (d % 4) * 100 + (9000 if d >= 22 else 0)}
        for d in range(1, 26)
    ],
}

FX_SP500_WIKI = {
    "parse": {
        "wikitext": (
            '{| class="wikitable sortable" id="constituents"\n'
            '|-\n! Symbol !! Security !! GICS Sector !! GICS Sub-Industry\n'
            '|-\n| {{NyseSymbol|MMM}} || [[3M]] || Industrials || Industrial Conglomerates\n'
            '|-\n| {{NasdaqSymbol|AAPL}} || [[Apple Inc.|Apple]] || Information Technology || Tech Hardware\n'
            '|-\n| {{NasdaqSymbol|NVDA}} || [[Nvidia]] || Information Technology || Semiconductors\n'
            '|}\n'
        ),
    },
}


# ------------------------------------------------------------------ 1. Canaries + SOURCES panel surfacing

class CanariesTest(unittest.TestCase):
    def test_fragile_canaries_pass_and_fail_offline(self):
        # Yahoo quoteSummary
        self.assertIn("AAPL", canaries.validate_yahoo_qs(FX_YAHOO_QS))
        bad_qs = {k: v for k, v in FX_YAHOO_QS.items() if k != "financialData"}
        with self.assertRaises(AssertionError):
            canaries.validate_yahoo_qs(bad_qs)

        # Yahoo chart
        self.assertIn("2 barras", canaries.validate_yahoo_chart([{"date": "2026-11-24", "close": 220.0}, {"date": "2026-11-25", "close": 225.0}]))
        with self.assertRaises(AssertionError):
            canaries.validate_yahoo_chart([])

        # ForexFactory
        self.assertIn("1 eventos", canaries.validate_forexfactory([{"id": "ff:1", "date": "2026-11-25", "country": "US", "title": "CPI", "impact": "High"}]))
        with self.assertRaises(AssertionError):
            canaries.validate_forexfactory([{"id": "ff:1", "date": "2026-11-25"}])

        # TradingView calendar + scanner
        self.assertIn("1 eventos", canaries.validate_tradingview_cal([{"id": "tv:1", "at": "2026-11-25T13:30:00Z", "date": "2026-11-25", "country": "US", "title": "GDP"}]))
        with self.assertRaises(AssertionError):
            canaries.validate_tradingview_cal([])
        self.assertIn("NASDAQ:AAPL", canaries.validate_tradingview_scan(100, [{"symbol": "NASDAQ:AAPL", "close": 225.0, "market_cap_basic": 3.4e12}]))
        with self.assertRaises(AssertionError):
            canaries.validate_tradingview_scan(100, [{"symbol": "NASDAQ:AAPL", "close": None, "market_cap_basic": 1}])

        # ICE futures
        self.assertIn("2 meses", canaries.validate_ice_futures([{"month": "2027-01", "last": 74.2}, {"month": "2027-02", "last": 73.9}]))
        with self.assertRaises(AssertionError):
            canaries.validate_ice_futures([{"month": "2027-01", "last": 0}])

        # Sovereign ratings
        fake_tbl = {f"C{i}": {"rating": "AA"} for i in range(25)}
        self.assertIn("25", canaries.validate_sovereign_ratings({"SP": fake_tbl, "FITCH": fake_tbl, "MOODYS": fake_tbl}))
        with self.assertRaises(AssertionError):
            canaries.validate_sovereign_ratings({"SP": fake_tbl, "FITCH": {}, "MOODYS": fake_tbl})

        # ETF options
        self.assertIn("1 vencimentos", canaries.validate_etf_options({"spot": 100.5, "expiries": {"2026-12-18": [[100.0, "call", 1.2, 1.4, 50]]}, "source": "Nasdaq"}))
        with self.assertRaises(AssertionError):
            canaries.validate_etf_options({"spot": 0, "expiries": {}})

        # FX feeds
        self.assertIn("standard", canaries.validate_fxfeeds([{"profile": "standard", "bid": 1.0810, "ask": 1.0812}]))
        with self.assertRaises(AssertionError):
            canaries.validate_fxfeeds([{"profile": "standard", "bid": 1.09, "ask": 1.08}])  # crossed!

        # News RSS & world_news
        self.assertIn("1 itens", canaries.validate_news_rss([{"title": "Copom mantém Selic", "url": "https://example.com/1"}]))
        with self.assertRaises(AssertionError):
            canaries.validate_news_rss([])
        self.assertIn("1 itens", canaries.validate_world_news([{"title": "Fed minutes", "url": "https://example.com/2"}]))
        with self.assertRaises(AssertionError):
            canaries.validate_world_news([{"title": "", "url": ""}])

        # Cboe & FINRA
        self.assertIn("1 pregões", canaries.validate_cboe_vx([{"date": "2026-11-25", "settle": 16.5}]))
        with self.assertRaises(AssertionError):
            canaries.validate_cboe_vx([])
        self.assertIn("1 quinzenas", canaries.validate_finra([{"date": "2026-11-15", "short_qty": 120000000}]))
        with self.assertRaises(AssertionError):
            canaries.validate_finra([{"date": "2026-11-15", "short_qty": 0}])

    def test_extra_keyless_and_dg5_canaries_offline(self):
        self.assertIn("25 debêntures", canaries.validate_anbima([{"code": f"DEB{i}", "pu": 1000.0} for i in range(25)]))
        self.assertIn("120 emissões", canaries.validate_snd([{"code": f"S{i}", "issuer": "X"} for i in range(120)]))
        self.assertIn("1 semanas", canaries.validate_cftc([{"date": "2026-11-18"}]))
        self.assertIn("1 eventos", canaries.validate_kalshi([{"title": "Fed cut"}]))
        self.assertIn("1 eventos", canaries.validate_polymarket([{"title": "Fed cut"}]))
        self.assertIn("1 instrumentos", canaries.validate_pmperps([{"symbol": "ANT"}]))
        self.assertIn("BTC", canaries.validate_hyperliquid([{"coin": "BTC", "mark": 92000.0}]))
        self.assertIn("1 aeronaves", canaries.validate_adsblol([{"hex": "abc123"}]))
        self.assertIn("410 constituintes", canaries.validate_wikipedia_gics({f"T{i}": {"sector": "IT", "sub": "Soft"} for i in range(410)}))
        self.assertIn("1 reuniões", canaries.validate_bcb_site([{"date": "2026-12-16"}]))
        self.assertIn("TP10", canaries.validate_nyfed([{"date": f"2026-01-{i%28+1:02d}", "tp10": 0.45} for i in range(110)]))
        self.assertIn("110 dias", canaries.validate_nefin([{"date": "2026-11-25"} for _ in range(110)]))
        self.assertIn("2 vértices", canaries.validate_jgb_boe({"tenors": [("2Y", 2), ("10Y", 10)], "rows": {"2026-11-25": [0.5, 1.0]}}))
        self.assertIn("1 títulos", canaries.validate_tesouro_transparente({"NTN-B": []}))
        self.assertIn("1 meses", canaries.validate_ibge_sidra([{"V": "Valor"}, {"D3C": "202610", "V": "7000.1"}]))
        self.assertIn("12 observações", canaries.validate_owid([{"v": i} for i in range(12)]))
        self.assertIn("25 países", canaries.validate_imfweo({f"C{i}": {} for i in range(25)}))
        self.assertIn("35 países", canaries.validate_damodaran({"rows": [{} for _ in range(35)]}))
        self.assertIn("55 meses", canaries.validate_gscpi([{"date": "2026-10", "value": 0.12} for _ in range(55)]))
        self.assertIn("60 constituintes", canaries.validate_ishares_ca([{"ticker": f"T{i}"} for i in range(60)]))
        self.assertIn("bid 92000", canaries.validate_bidask({"bid": 92000.0, "ask": 92005.0, "source": "Coinbase"}))
        # New DG-5 canaries
        self.assertIn("25 dias", canaries.validate_gdelt_timeline(gdelt.parse_timeline(FX_GDELT_VOL)))
        self.assertIn("DVOL", canaries.validate_deribit(deribit.parse_dvol(FX_DERIBIT_DVOL), deribit.parse_future_book(FX_DERIBIT_FUTS), deribit.parse_option_book(FX_DERIBIT_OPTS)))
        self.assertIn("25 dias", canaries.validate_wikimedia(wikimedia.parse_pageviews(FX_WIKI_PV)))

    def test_failed_canary_surfaces_in_sources_panel_even_same_second(self):
        # Simulate HTTP 200 (last_ok set) immediately followed by a canary schema mismatch in the same second!
        net.STATS.pop("ForexFactory", None)
        net._stat("ForexFactory", True)
        with mock.patch("personalbb_worker.sources.forexfactory.week", return_value=[]):
            res = connectors.test("forexfactory")
        self.assertFalse(res["ok"])
        self.assertIn("sem eventos", res["message"])
        st = next(c for c in connectors.status() if c["id"] == "forexfactory")
        self.assertEqual(st["state"], "error")
        self.assertTrue(st["stats"]["last_failed"])
        self.assertIn("sem eventos", st["stats"]["last_error"])

    def test_canary_count_substantially_increased(self):
        covered = sum(1 for e in si.INVENTORY.values() if e.get("canary"))
        self.assertGreaterEqual(covered, 55, f"expected >= 55 sources with canaries, got {covered}")


# ------------------------------------------------------------------ 2. GDELT DOC 2.0

class GdeltTest(unittest.TestCase):
    def test_parsers_and_no_full_text_policy(self):
        vol = gdelt.parse_timeline(FX_GDELT_VOL)
        tone = gdelt.parse_timeline(FX_GDELT_TONE)
        self.assertEqual(len(vol), 25)
        self.assertEqual(vol[0]["date"], "2026-11-01")
        summary = gdelt.summarize_vol_tone(vol, tone)
        self.assertTrue(summary["signal"])
        self.assertGreater(summary["vol_z"], 2.0)
        self.assertGreater(summary["tone_delta"], 0)

        arts = gdelt.parse_artlist(FX_GDELT_ARTLIST)
        self.assertEqual(len(arts), 1, "duplicate URLs deduplicated")
        a = arts[0]
        self.assertEqual(a["title"], "Petrobras reports quarterly production increase")
        self.assertEqual(a["url"], "https://example.com/news/petrobras-1")
        self.assertNotIn("body", a, "licensing: never keep full text")
        self.assertNotIn("content", a)

    def test_non_json_error_raises_source_error(self):
        with mock.patch("personalbb_worker.net.get_bytes", return_value=b"Please limit requests to one every 5 seconds"):
            with self.assertRaises(SourceError) as ctx:
                gdelt._fetch_json({"query": "x"})
            self.assertEqual(ctx.exception.status, 429)

    def test_query_builder_and_routes_and_ask_policy(self):
        self.assertIn("sourcecountry:BR", gdelt.build_query("Petrobras", country="BR"))
        self.assertIn("theme:ECON_INFLATION", gdelt.build_query(None, theme="inflation"))
        self.assertEqual(gdelt.resolve_ticker_query("PETR4"), "Petrobras")

        with mock.patch.object(config, "MODE", "live"), \
             mock.patch("personalbb_worker.sources.gdelt._fetch_json", side_effect=[FX_GDELT_VOL, FX_GDELT_TONE]):
            tl = gdelt_api.h_timeline({"ticker": "PETR4", "timespan": "3m", "refresh": "1"})
            self.assertEqual(tl["n_days"], 25)
            self.assertTrue(tl["signal"])

        with mock.patch.object(config, "MODE", "live"), \
             mock.patch("personalbb_worker.sources.gdelt._fetch_json", return_value=FX_GDELT_ARTLIST):
            news_res = app.h_news({"region": "GLOBAL", "q": "Petrobras"})
            self.assertEqual(len(news_res["items"]), 1)
            self.assertEqual(news_res["meta"]["source"], "GDELT")
            self.assertNotIn("body", news_res["items"][0])

        # ASK exposure policy: timeline/articles/themes public; signals with tickers= personal; refresh=1 side-effect
        self.assertIsNone(ai_exposure.route_reason(r"^/api/gdelt/timeline$", {"ticker": "PETR4"}, False))
        self.assertIsNone(ai_exposure.route_reason(r"^/api/gdelt/articles$", {"q": "oil"}, False))
        self.assertIsNone(ai_exposure.route_reason(r"^/api/gdelt/signals$", {}, False))
        self.assertIsNotNone(ai_exposure.route_reason(r"^/api/gdelt/signals$", {"tickers": "PETR4,VALE3"}, False))
        self.assertIsNone(ai_exposure.route_reason(r"^/api/gdelt/signals$", {"tickers": "PETR4,VALE3"}, True))
        self.assertIsNotNone(ai_exposure.route_reason(r"^/api/gdelt/timeline$", {"ticker": "PETR4", "refresh": "1"}, True))


# ------------------------------------------------------------------ 3. Deribit

class DeribitTest(unittest.TestCase):
    def test_parsers_analytics_and_ivs_integration(self):
        opts = deribit.parse_option_book(FX_DERIBIT_OPTS)
        futs = deribit.parse_future_book(FX_DERIBIT_FUTS)
        dvol = deribit.parse_dvol(FX_DERIBIT_DVOL)
        hv = deribit.parse_hv(FX_DERIBIT_HV)
        self.assertEqual(len(opts), 6)
        self.assertEqual(opts[0]["expiry"], "2026-12-25")
        self.assertAlmostEqual(opts[0]["mark_iv"], 0.582, places=4)
        self.assertEqual(len(futs), 3)
        self.assertTrue(futs[0]["is_perp"])
        self.assertEqual(len(dvol), 12)
        self.assertEqual(len(hv), 2)

        td = date(2026, 11, 26)
        spot, fcurve = deribit_api.build_futures_curve(futs, td)
        self.assertEqual(spot, 91800.0)
        self.assertTrue(any(f["basis_ann"] is not None and f["basis_ann"] > 0 for f in fcurve if not f["is_perp"]))

        an = deribit_api.build_option_analytics(opts, spot, td)
        self.assertEqual(len(an["term"]), 2)
        self.assertIsNotNone(an["term"][0]["atm_iv_pct"])
        self.assertIsNotNone(an["max_pain"])
        self.assertGreater(an["oi_total"], 0)

        # IVS crypto integration via volsurface.surface("BTC.CRYPTO")
        with mock.patch("personalbb_worker.sources.deribit.option_book", return_value=(opts, "2026-11-26T20:00:00Z", False)), \
             mock.patch("personalbb_worker.sources.deribit.future_book", return_value=(futs, "2026-11-26T20:00:00Z", False)), \
             mock.patch("personalbb_worker.deribit_api._today", return_value=td):
            surf = volsurface.surface("BTC.CRYPTO", {})
            self.assertEqual(surf["underlying"], "BTC-USD.CRYPTO")
            self.assertEqual(surf["source"], "Deribit")
            self.assertEqual(len(surf["expiries"]), 2)
            self.assertGreater(surf["n_points"], 0)

    def test_routes_and_ask_policy(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            ov = deribit_api.h_overview({"days": "30"}, "BTC")
            self.assertEqual(ov["currency"], "BTC")
            self.assertTrue(ov["dvol_series"])
            ch = deribit_api.h_chain({}, "ETH")
            self.assertEqual(ch["currency"], "ETH")
        self.assertIsNone(ai_exposure.route_reason(r"^/api/deribit/overview/([A-Za-z0-9.\-]+)$", {}, False, ("BTC",)))
        self.assertIsNone(ai_exposure.route_reason(r"^/api/deribit/ivs/([A-Za-z0-9.\-]+)$", {}, False, ("ETH",)))
        self.assertIsNotNone(ai_exposure.route_reason(r"^/api/deribit/overview/([A-Za-z0-9.\-]+)$", {"refresh": "1"}, True, ("BTC",)))


# ------------------------------------------------------------------ 4. Wikimedia Pageviews

class WikimediaTest(unittest.TestCase):
    def test_user_agent_has_no_personal_data(self):
        ua = wikimedia.USER_AGENT
        self.assertIn("PersonalBB", ua)
        self.assertNotIn("@", ua)
        self.assertNotIn("Users", ua)

    def test_explicit_mapping_and_sp500_parser(self):
        art, src = wikimedia.resolve_article("PETR4", project="en.wikipedia", allow_sp500_fetch=False)
        self.assertEqual((art, src), ("Petrobras", "curated"))
        art_pt, src_pt = wikimedia.resolve_article("B3SA3", project="pt.wikipedia", allow_sp500_fetch=False)
        self.assertEqual((art_pt, src_pt), ("B3_(bolsa_de_valores)", "curated"))
        sp = wikimedia.parse_sp500_articles(FX_SP500_WIKI)
        self.assertEqual(sp["MMM"], "3M")
        self.assertEqual(sp["AAPL"], "Apple_Inc.")
        with self.assertRaises(LookupError):
            wikimedia.resolve_article("ZZZUNKNOWN99", project="en.wikipedia", allow_sp500_fetch=False)

    def test_pageviews_analytics_routes_and_ask_policy(self):
        rows = wikimedia.parse_pageviews(FX_WIKI_PV)
        self.assertEqual(len(rows), 25)
        st = wikimedia.compute_attention(rows)
        self.assertTrue(st["spike"])
        self.assertGreater(st["z_7d"], 2.0)

        with mock.patch.object(config, "MODE", "live"), \
             mock.patch("personalbb_worker.net.get_json", return_value=FX_WIKI_PV):
            res = attention.h_attn_ticker({"days": "30", "prices": "0", "refresh": "1"}, "AAPL.US")
            self.assertEqual(res["article"], "Apple_Inc.")
            self.assertTrue(res["spike"])

        # ASK exposure: single ticker public; rank without tickers public; rank with tickers personal; refresh=1 refused
        self.assertIsNone(ai_exposure.route_reason(r"^/api/attn/([A-Za-z0-9._^=\-]+)$", {}, False, ("PETR4",)))
        self.assertIsNone(ai_exposure.route_reason(r"^/api/attn/rank$", {}, False))
        self.assertIsNotNone(ai_exposure.route_reason(r"^/api/attn/rank$", {"tickers": "PETR4,VALE3"}, False))
        self.assertIsNone(ai_exposure.route_reason(r"^/api/attn/rank$", {"tickers": "PETR4,VALE3"}, True))
        self.assertIsNotNone(ai_exposure.route_reason(r"^/api/attn/([A-Za-z0-9._^=\-]+)$", {"refresh": "1"}, True, ("PETR4",)))


if __name__ == "__main__":
    unittest.main()
