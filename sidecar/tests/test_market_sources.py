"""Kraken, Yahoo Finance and Polygon adapters: payload parsing, pair mapping, exchange-local dates, dividends and
splits, error payloads, SERIES aliases and the Polygon rate window. No network: payloads are trimmed real answers
recorded 2026-11-09."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from personalbb_worker import config, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import kraken, polygon, yahoo


def _clear(prefix: str) -> None:
    store.db().execute("DELETE FROM kv WHERE k LIKE ?", (prefix + "%",))
    store.db().commit()


# ------------------------------------------------------------------ Kraken

ASSET_PAIRS = {"error": [], "result": {
    "XXBTZUSD": {"altname": "XBTUSD", "wsname": "XBT/USD", "base": "XXBT", "quote": "ZUSD", "status": "online"},
    "XXBTZEUR": {"altname": "XBTEUR", "wsname": "XBT/EUR", "base": "XXBT", "quote": "ZEUR", "status": "online"},
    "XETHZEUR": {"altname": "ETHEUR", "wsname": "ETH/EUR", "base": "XETH", "quote": "ZEUR", "status": "online"},
    "XDGUSD": {"altname": "XDGUSD", "wsname": "XDG/USD", "base": "XXDG", "quote": "ZUSD", "status": "online"},
    "XBTUSDT": {"altname": "XBTUSDT", "wsname": "XBT/USDT", "base": "XXBT", "quote": "USDT", "status": "online"},
    "SOLUSD": {"altname": "SOLUSD", "wsname": "SOL/USD", "base": "SOL", "quote": "ZUSD", "status": "online"},
    "XXBTZUSD.d": {"altname": "XBTUSD.d", "base": "XXBT", "quote": "ZUSD"},
}}
OHLC = {"error": [], "result": {"XXBTZUSD": [
    [1762041600, "110018.0", "111058.9", "109428.7", "110589.6", "110469.2", "1606.34489563", 27557],
    [1762128000, "110589.6", "110699.6", "105200.2", "106538.3", "107272.0", "3041.49432533", 63833],
    [1762214400, "106538.3", "107258.7", "98900.0", "101537.3", "102229.3", "4042.67872336", 107509],
], "last": 1762214400}}
TICKER = {"error": [], "result": {"XXBTZUSD": {
    "a": ["74827.90000", "2", "2.000"], "b": ["74827.80000", "1", "1.000"], "c": ["74827.90000", "0.00095817"],
    "v": ["2654.21460747", "3711.84287811"], "p": ["74728.26471", "74711.07424"], "t": [166137, 207145],
    "l": ["73601.80000", "73444.30000"], "h": ["75500.00000", "75807.60000"], "o": "74742.40000"}}}


class KrakenTest(unittest.TestCase):
    def setUp(self):
        _clear("kraken:")

    def test_pair_mapping(self):
        with mock.patch.object(kraken, "get_json", return_value=ASSET_PAIRS) as g:
            self.assertEqual(kraken.kraken_pair("BTC-USD"), "XBTUSD")
            self.assertEqual(kraken.kraken_pair("eth-eur"), "ETHEUR")
            self.assertEqual(kraken.kraken_pair("DOGE-USD"), "XDGUSD")
            self.assertEqual(kraken.kraken_pair("BTC-USDT"), "XBTUSDT")
            with self.assertRaises(SourceError):
                kraken.kraken_pair("BTC-BRL")
            self.assertEqual(g.call_count, 1)  # AssetPairs cached
        self.assertNotIn("BTC-USD.d", kraken.index_pairs(ASSET_PAIRS["result"]))

    def test_pair_fallback_without_asset_pairs(self):
        with mock.patch.object(kraken, "get_json", side_effect=SourceError("Kraken", "network error")):
            self.assertEqual(kraken.kraken_pair("DOGE-EUR"), "XDGEUR")

    def test_candles_shape_and_since(self):
        def fake(url, source, **kw):
            return ASSET_PAIRS if "AssetPairs" in url else OHLC
        with mock.patch.object(kraken, "get_json", side_effect=fake) as g:
            rows = kraken.candles("BTC-USD", datetime(2025, 11, 3, tzinfo=timezone.utc))
            url = g.call_args_list[-1].args[0]
        self.assertIn("pair=XBTUSD", url)
        self.assertIn("interval=1440", url)
        self.assertEqual(rows[0], ("2025-11-03", 110589.6, 110699.6, 105200.2, 106538.3, 3041.49432533))
        self.assertEqual([r[0] for r in rows], ["2025-11-03", "2025-11-04"])  # 11-02 is before since

    def test_error_payload(self):
        with self.assertRaises(SourceError) as cm:
            kraken.parse_ohlc({"error": ["EQuery:Unknown asset pair"]})
        self.assertIn("Unknown asset pair", str(cm.exception))
        with self.assertRaises(SourceError):
            kraken.parse_ohlc({"error": [], "result": {"last": 1}})

    def test_ticker(self):
        t = kraken.parse_ticker(TICKER, "btc-usd")
        self.assertEqual((t["pair"], t["price"], t["bid"], t["ask"]), ("BTC-USD", 74827.9, 74827.8, 74827.9))
        self.assertAlmostEqual(t["high24"], 75807.6)
        self.assertAlmostEqual(t["change_pct"], (74827.9 / 74742.4 - 1) * 100)


# ------------------------------------------------------------------ Yahoo

def _chart(meta, ts, q, adj=None, events=None):
    res = {"meta": meta, "timestamp": ts, "indicators": {"quote": [q]}}
    if adj is not None:
        res["indicators"]["adjclose"] = [{"adjclose": adj}]
    if events:
        res["events"] = events
    return {"chart": {"result": [res], "error": None}}


AAPL_META = {"currency": "USD", "symbol": "AAPL", "exchangeName": "NMS", "fullExchangeName": "NasdaqGS",
             "instrumentType": "EQUITY", "gmtoffset": -18000, "exchangeTimezoneName": "America/New_York",
             "regularMarketTime": 1794255135, "regularMarketPrice": 351.52, "longName": "Apple Inc.",
             "shortName": "Apple Inc.", "chartPreviousClose": 109.665}
# 2020-08-05..07 (dividend 0.205 ex 08-07); 2020-08-26..31 (4:1 split on 08-31)
AAPL_DIV = _chart(AAPL_META, [1596634200, 1596720600, 1596807000],
                  {"open": [109.37750244140625, 110.40499877929688, 113.20500183105469],
                   "high": [110.39250183105469, 114.4124984741211, 113.67500305175781],
                   "low": [108.89749908447266, 109.79750061035156, 110.2925033569336],
                   "close": [110.0625, 113.90249633789062, 111.11250305175781],
                   "volume": [121776800, 202428800, 198045600]},
                  adj=[106.9, 110.6, 108.1],
                  events={"dividends": {"1596807000": {"amount": 0.205, "date": 1596807000}}})
AAPL_SPLIT = _chart(AAPL_META, [1598448600, 1598535000, 1598621400, 1598880600],
                    {"open": [126.18, 127.14, 126.01, 127.58], "high": [126.99, 127.49, 126.44, 131.0],
                     "low": [125.08, 123.83, 124.58, 126.0], "close": [126.52, 125.01, 124.81, 129.04],
                     "volume": [163022400, 155552400, 187630000, 225702700]},
                    events={"splits": {"1598880600": {"date": 1598880600, "numerator": 4.0, "denominator": 1.0,
                                                      "splitRatio": "4:1"}}})
# EURUSD=X: midnight London bars, 23:00 UTC in summer while meta.gmtoffset is today's (GMT) 0
FX = _chart({"currency": "USD", "symbol": "EURUSD=X", "gmtoffset": 0, "exchangeTimezoneName": "Europe/London",
             "instrumentType": "CURRENCY", "shortName": "EUR/USD"},
            [1750028400, 1750114800, 1750201200], {"close": [1.155, 1.157, None], "open": [1.15, 1.155, 1.16],
                                                   "high": [1.16] * 3, "low": [1.15] * 3, "volume": [0, 0, 0]})
# ES=F: midnight New York (04:00 UTC in summer), gmtoffset -18000 (EST)
FUT = _chart({"currency": "USD", "symbol": "ES=F", "gmtoffset": -18000, "instrumentType": "FUTURE"},
             [1750046400], {"close": [6050.25], "open": [6000.0], "high": [6060.0], "low": [5990.0], "volume": [1]})
N225 = _chart({"currency": "JPY", "symbol": "^N225", "gmtoffset": 32400, "instrumentType": "INDEX",
               "longName": "Nikkei 225"}, [1750032000], {"close": [38536.74], "open": [38000.0], "high": [38600.0],
                                                          "low": [37900.0], "volume": [0]})


class YahooParseTest(unittest.TestCase):
    def test_dividends_and_adjclose(self):
        p = yahoo.parse_chart(AAPL_DIV, "AAPL")
        self.assertEqual([b[0] for b in p["bars"]], ["2020-08-05", "2020-08-06", "2020-08-07"])
        self.assertEqual(p["bars"][0][4], 110.0625)
        self.assertEqual(p["bars"][0][6], 106.9)  # adj_close
        self.assertEqual(p["dividends"], [("2020-08-07", 0.205)])
        self.assertEqual(p["meta"]["currency"], "USD")
        self.assertEqual(p["meta"]["name"], "Apple Inc.")
        self.assertEqual(p["meta"]["instrument_type"], "EQUITY")

    def test_splits_and_missing_adjclose(self):
        p = yahoo.parse_chart(AAPL_SPLIT, "AAPL")
        self.assertEqual(p["splits"], [("2020-08-31", 4.0)])
        self.assertEqual(p["bars"][-1][6], 129.04)  # no adjclose array -> close

    def test_gmtoffset_dates(self):
        fx = yahoo.parse_chart(FX, "EURUSD=X")
        self.assertEqual([b[0] for b in fx["bars"]], ["2025-06-16", "2025-06-17"])  # None close dropped
        self.assertEqual(yahoo.parse_chart(FUT, "ES=F")["bars"][0][0], "2025-06-16")
        self.assertEqual(yahoo.parse_chart(N225, "^N225")["bars"][0][0], "2025-06-16")
        # SAP.DE opens 09:00 Berlin = 07:00 UTC (summer), gmtoffset 3600 -> same day
        self.assertEqual(yahoo._local_date(1750057200, 3600), "2025-06-16")

    def test_duplicate_live_bar_keeps_last(self):
        d = _chart({"gmtoffset": -10800, "symbol": "PETR4.SA"}, [1762520400, 1762545000],
                   {"close": [31.0, 31.4], "open": [30.0, 30.0], "high": [32.0, 32.0], "low": [29.0, 29.0],
                    "volume": [1, 2]})
        bars = yahoo.parse_chart(d, "PETR4.SA")["bars"]
        self.assertEqual(len(bars), 1)
        self.assertEqual(bars[0][4], 31.4)

    def test_null_live_bar_filled_from_meta(self):
        # ^N225 on 2026-11-09 during the session: today's row is all null, the meta has the price
        d = _chart({"gmtoffset": 32400, "symbol": "^N225", "regularMarketTime": 1794206703, "regularMarketPrice": 58775.5,
                    "regularMarketDayHigh": 58900.0, "regularMarketDayLow": 57500.0, "regularMarketVolume": 1000},
                   [1793923200, 1794182400], {"close": [57434.76953125, None], "open": [60374.35, None],
                                              "high": [60374.35, None], "low": [56745.8, None], "volume": [3, None]})
        bars = yahoo.parse_chart(d, "^N225")["bars"]
        self.assertEqual([b[0] for b in bars], ["2026-11-06", "2026-11-09"])
        self.assertEqual(bars[-1], ("2026-11-09", None, 58900.0, 57500.0, 58775.5, 1000.0, 58775.5))
        # a null row that is not the meta's session (a holiday) stays out
        d["chart"]["result"][0]["meta"]["regularMarketTime"] = 1793923200
        self.assertEqual(len(yahoo.parse_chart(d, "^N225")["bars"]), 1)

    def test_error_payload(self):
        with self.assertRaises(SourceError) as cm:
            yahoo.parse_chart({"chart": {"result": None, "error": {"code": "Not Found",
                                                                  "description": "No data found, symbol may be delisted"}}}, "NOPE")
        self.assertIn("delisted", str(cm.exception))

    def test_http_errors(self):
        e429 = SourceError("Yahoo Finance", "HTTP 429", 429)
        with mock.patch.object(yahoo, "get_json", side_effect=e429):
            with self.assertRaises(SourceError) as cm:
                yahoo._get("/v8/finance/chart/AAPL", {}, "AAPL")
        self.assertEqual(cm.exception.status, 429)
        self.assertIn("429", str(cm.exception))
        with mock.patch.object(yahoo, "get_json", side_effect=SourceError("Yahoo Finance", "HTTP 404", 404)):
            with self.assertRaises(SourceError) as cm:
                yahoo._get("/v8/finance/chart/NOPE", {}, "NOPE")
        self.assertIn("não encontrado", str(cm.exception))

    def test_browser_user_agent(self):
        with mock.patch.object(yahoo, "get_json", return_value=AAPL_DIV) as g:
            yahoo._get("/v8/finance/chart/AAPL", {"range": "5d"}, "AAPL")
        self.assertIn("Mozilla", g.call_args.kwargs["headers"]["User-Agent"])

    def test_aliases(self):
        self.assertEqual(yahoo.unescape("IDX_N225"), "^N225")
        self.assertEqual(yahoo.unescape("eurusd_x"), "EURUSD=X")
        self.assertEqual(yahoo.unescape("ES_F"), "ES=F")
        self.assertEqual(yahoo.unescape("^N225"), "^N225")
        self.assertEqual(yahoo.unescape("SAP.DE"), "SAP.DE")
        self.assertEqual(yahoo.unescape("BRK-B"), "BRK-B")
        for s in ("^N225", "EURUSD=X", "ES=F", "SAP.DE", "7203.T"):
            self.assertEqual(yahoo.unescape(yahoo.escape(s)), s)
            self.assertRegex(yahoo.escape(s), r"^[A-Za-z0-9_.\-]+$")

    def test_search(self):
        d = {"quotes": [{"exchange": "SAO", "shortname": "PETROBRAS   PN      N2", "quoteType": "EQUITY",
                         "symbol": "PETR4.SA", "longname": "Petróleo Brasileiro S.A. - Petrobras", "exchDisp": "São Paulo"},
                        {"index": "news"}]}
        _clear("yf:search:")
        with mock.patch.object(yahoo, "get_json", return_value=d):
            out = yahoo.search("petrobras")
        self.assertEqual(out, [{"symbol": "PETR4.SA", "shortname": "PETROBRAS   PN      N2",
                                "longname": "Petróleo Brasileiro S.A. - Petrobras", "exchange": "SAO",
                                "exchange_name": "São Paulo", "quoteType": "EQUITY"}])
        with mock.patch.object(yahoo, "get_json", side_effect=SourceError("Yahoo Finance", "HTTP 401", 401)):
            self.assertEqual(yahoo.search("crumbneeded"), [])
        self.assertEqual(yahoo.search("  "), [])


class YahooCacheTest(unittest.TestCase):
    def setUp(self):
        _clear("yf:")

    def test_history_merges_recent_and_filters(self):
        def fake(url, source, **kw):
            return AAPL_SPLIT if "range=5d" in url else AAPL_DIV
        with mock.patch.object(yahoo, "get_json", side_effect=fake) as g:
            h = yahoo.history("aapl", date(2020, 8, 6))
            yahoo.history("AAPL", date(2020, 8, 6))
            self.assertEqual(g.call_count, 2)  # one window + one recent, both cached
            first = g.call_args_list[0].args[0]
        self.assertIn("period1=1577836800", first)  # 2020-01-01 floor
        self.assertIn("events=div%2Csplits", first)
        self.assertEqual([b[0] for b in h["bars"]], ["2020-08-06", "2020-08-07", "2020-08-26", "2020-08-27",
                                                     "2020-08-28", "2020-08-31"])
        self.assertEqual(h["dividends"], [("2020-08-07", 0.205)])
        self.assertEqual(h["splits"], [("2020-08-31", 4.0)])
        self.assertEqual(h["source"], yahoo.LABEL)
        self.assertFalse(h["stale"])

    def test_quote_from_meta(self):
        with mock.patch.object(yahoo, "get_json", return_value=AAPL_SPLIT):
            q = yahoo.quote("AAPL")
        self.assertEqual(q["price"], 351.52)
        self.assertEqual(q["currency"], "USD")
        self.assertEqual(q["prev_close"], 129.04)  # last session before the meta's date
        self.assertAlmostEqual(q["change_pct"], (351.52 / 129.04 - 1) * 100)

    def test_series_alias_and_contract(self):
        with mock.patch.object(yahoo, "get_json", return_value=N225) as g, \
                mock.patch.object(yahoo, "date", wraps=date) as d:
            d.today.return_value = date(2025, 6, 20)
            s = yahoo.series("idx_n225", 1)
            self.assertIn("/chart/%5EN225?", g.call_args.args[0])
        self.assertEqual(s["id"], "YF:IDX_N225")
        self.assertEqual(s["symbol"], "^N225")
        self.assertEqual((s["label"], s["unit"], s["freq"]), ("Nikkei 225", "JPY", "D"))
        self.assertEqual(s["obs"], [{"date": "2025-06-16", "value": 38536.74}])
        self.assertIsNone(s["error"])
        for k in ("source", "url", "ingested_at", "stale"):
            self.assertIn(k, s)

    def test_series_error_without_cache(self):
        with mock.patch.object(yahoo, "get_json", side_effect=SourceError("Yahoo Finance", "HTTP 404", 404)):
            s = yahoo.series("NOPE123", 1)
        self.assertEqual(s["obs"], [])
        self.assertTrue(s["stale"])
        self.assertIn("não encontrado", s["error"])

    def test_unadjust_to_as_traded(self):
        h = {"bars": [("2020-08-28", 126.01, 126.44, 124.58, 124.81, 187630000.0, 122.0),
                      ("2020-08-31", 127.58, 131.0, 126.0, 129.04, 225702700.0, 126.5)],
             "dividends": [("2020-08-07", 0.205)], "splits": [["2020-08-31", 4.0]]}
        raw = yahoo.unadjust(h)
        self.assertAlmostEqual(raw["bars"][0][4], 499.24)  # AAPL's as-traded close before the 4:1 split
        self.assertAlmostEqual(raw["bars"][0][5], 46907500.0)
        self.assertEqual(raw["bars"][0][6], 122.0)  # adj_close untouched
        self.assertEqual(raw["bars"][1][1:5], (127.58, 131.0, 126.0, 129.04))
        self.assertAlmostEqual(raw["dividends"][0][1], 0.82)


# ------------------------------------------------------------------ Polygon

AGGS = {"ticker": "AAPL", "queryCount": 2, "resultsCount": 2, "adjusted": False, "status": "OK", "request_id": "x",
        "results": [{"v": 82488700.0, "vw": 186.4, "o": 187.15, "c": 185.64, "h": 188.44, "l": 183.885,
                     "t": 1704171600000, "n": 1008871},
                    {"v": 58414460.0, "vw": 184.3, "o": 184.22, "c": 184.25, "h": 185.88, "l": 183.43,
                     "t": 1704258000000, "n": 656853}]}
DIVS = {"results": [{"cash_amount": 0.24, "currency": "USD", "declaration_date": "2024-02-01",
                     "dividend_type": "CD", "ex_dividend_date": "2024-02-09", "frequency": 4,
                     "pay_date": "2024-02-15", "record_date": "2024-02-12", "ticker": "AAPL"}],
        "status": "OK", "next_url": "https://api.massive.com/v3/reference/dividends?cursor=abc"}
DIVS2 = {"results": [{"cash_amount": 0.24, "currency": "USD", "dividend_type": "CD", "ex_dividend_date": "2023-11-10",
                      "frequency": 4, "pay_date": "2023-11-16", "ticker": "AAPL"}], "status": "OK"}
SPLITS = {"results": [{"execution_date": "2020-08-31", "split_from": 1, "split_to": 4, "ticker": "AAPL"},
                      {"execution_date": "2014-06-09", "split_from": 1, "split_to": 7, "ticker": "AAPL"}],
          "status": "OK"}


class PolygonTest(unittest.TestCase):
    def setUp(self):
        _clear("polygon:")
        polygon._calls.clear()

    def test_requires_key(self):
        with mock.patch.object(config, "POLYGON_API_KEY", ""):
            with self.assertRaises(SourceError) as cm:
                polygon.daily("AAPL", date(2024, 1, 1))
        self.assertIn("POLYGON_API_KEY", str(cm.exception))

    def test_daily_parse_and_key_in_header_only(self):
        with mock.patch.object(config, "POLYGON_API_KEY", "secretkey123"), \
                mock.patch.object(polygon, "get_json", return_value=AGGS) as g:
            rows = polygon.daily("aapl", date(2024, 1, 1))
            polygon.daily("AAPL", date(2024, 1, 1))
        self.assertEqual(g.call_count, 1)
        url, headers = g.call_args.args[0], g.call_args.kwargs["headers"]
        self.assertNotIn("secretkey123", url)
        self.assertEqual(headers["Authorization"], "Bearer secretkey123")
        self.assertTrue(url.startswith("https://api.massive.com/v2/aggs/ticker/AAPL/range/1/day/2024-01-01/"))
        self.assertIn("adjusted=false", url)
        self.assertIn("limit=50000", url)
        self.assertEqual(rows, [("2024-01-02", 187.15, 188.44, 183.885, 185.64, 82488700.0),
                                ("2024-01-03", 184.22, 185.88, 183.43, 184.25, 58414460.0)])

    def test_network_failure_moves_to_other_host(self):
        calls = []

        def fake(url, source, **kw):
            calls.append(url)
            if "massive" in url:
                raise SourceError("Polygon", "network error: timed out")
            return AGGS
        with mock.patch.object(config, "POLYGON_API_KEY", "k"), mock.patch.object(polygon, "get_json", side_effect=fake):
            rows = polygon.daily("AAPL", date(2024, 1, 1))
        self.assertEqual(len(rows), 2)
        self.assertTrue(calls[1].startswith("https://api.polygon.io/"))

    def test_error_payloads(self):
        err = SourceError("Polygon", "HTTP 401", 401)
        err.detail = "Unknown API Key"
        with mock.patch.object(config, "POLYGON_API_KEY", "bad"), mock.patch.object(polygon, "get_json", side_effect=err):
            with self.assertRaises(SourceError) as cm:
                polygon.splits("AAPL")
        self.assertIn("Unknown API Key", str(cm.exception))
        with mock.patch.object(config, "POLYGON_API_KEY", "k"), \
                mock.patch.object(polygon, "get_json", return_value={"status": "ERROR", "error": "plan does not include"}):
            with self.assertRaises(SourceError):
                polygon.dividends("MSFT")

    def test_dividends_paged_and_splits(self):
        with mock.patch.object(config, "POLYGON_API_KEY", "k"), \
                mock.patch.object(polygon, "get_json", side_effect=[DIVS, DIVS2, SPLITS]) as g:
            divs = polygon.dividends("AAPL")
            sp = polygon.splits("AAPL")
        self.assertEqual(g.call_args_list[1].args[0], DIVS["next_url"])
        self.assertEqual([d["ex_date"] for d in divs], ["2024-02-09", "2023-11-10"])
        self.assertEqual(divs[0]["amount"], 0.24)
        self.assertEqual(divs[0]["pay_date"], "2024-02-15")
        self.assertEqual(sp, [("2014-06-09", 7.0), ("2020-08-31", 4.0)])

    def test_rate_window_fails_fast(self):
        polygon._calls[:] = [polygon.time.monotonic()] * polygon.RPM
        with mock.patch.object(config, "POLYGON_API_KEY", "k"), mock.patch.object(polygon, "get_json") as g:
            with self.assertRaises(SourceError) as cm:
                polygon.daily("AAPL", date.today() - timedelta(days=5))
        g.assert_not_called()
        self.assertIn("req", str(cm.exception))
        self.assertGreater(cm.exception.retry_after, 50)


class YahooNoSuffixTest(unittest.TestCase):
    """Yahoo symbols open with no '.YF' typed: router, search results, search chips, and the UI's suffix list."""

    def test_is_symbol(self):
        for s in ("SAP.DE", "7203.T", "HSBA.L", "0700.HK", "IDX_N225", "EURUSD=X", "ES=F", "ES_F", "BRK-B.TO"):
            self.assertTrue(yahoo.is_symbol(s), s)
        for s in ("PETR4.SA", "TAEE11.SA", "PETR4", "AAPL", "BRK.B", "^BVSP", "^N225", "OIL.CMD", "CDI.IDX", "USDBRL.FX", "BTC-USD", "SAP DE", ""):
            self.assertFalse(yahoo.is_symbol(s), s)
        self.assertEqual(yahoo.b3_of("petr4.sa"), "PETR4")
        self.assertEqual(yahoo.exchange_of("SAP.DE"), "Xetra")
        self.assertEqual(yahoo.exchange_of("IDX_N225"), "Índice")

    def test_route(self):
        from personalbb_worker import markets
        for typed, sid, sym in (("SAP.DE", "SAP.DE.YF", "SAP.DE"), ("^N225.YF", "IDX_N225.YF", "^N225"),
                                ("eurusd=x", "EURUSD_X.YF", "EURUSD=X"), ("SAP.DE.YF", "SAP.DE.YF", "SAP.DE")):
            r = markets.route(typed)
            self.assertEqual((r.market, r.id, r.symbol), ("YF", sid, sym), typed)
        self.assertIsNone(markets.route("PETR4.SA"))  # B3 shapes stay on the Brazilian path
        self.assertIsNone(markets.route("^BVSP"))  # bare ^ indices stay on brapi
        self.assertEqual(markets.route("OIL.CMD").market, "CMDTY")

    def test_search_hits_as_typed(self):
        from personalbb_worker import markets
        hits = [{"symbol": "SAP.DE", "shortname": "SAP SE"}, {"symbol": "PETR4.SA", "shortname": "Petrobras"},
                {"symbol": "TM", "shortname": "Toyota ADR"}, {"symbol": "^N225", "shortname": "Nikkei"},
                {"symbol": "XYZ.QQ", "shortname": "odd", "exchange_name": "Somewhere"}]
        with mock.patch.object(yahoo, "search", return_value=hits), mock.patch.object(markets.edgar, "search", return_value=[]):
            got = {h["ticker"]: h for h in markets.search("toyota")}
        self.assertIn("SAP.DE", got)
        self.assertEqual(got["SAP.DE"]["market"], "Xetra")
        self.assertIn("PETR4", got)
        self.assertIn("TM.US", got)
        self.assertIn("IDX_N225.YF", got)  # bare ^ would open brapi: the hit names Yahoo explicitly
        self.assertIn("XYZ.QQ.YF", got)  # unknown suffix: explicit id

    def test_search_chips(self):
        from personalbb_worker import searchdesc
        d = searchdesc.describe("SAP.DE", "SAP SE", "EQ")
        self.assertEqual((d["market"], d["kind"]), ("Xetra", "Ação"))
        self.assertEqual(searchdesc.describe("IDX_N225.YF", "Nikkei 225")["kind"], "Índice")
        self.assertEqual(searchdesc.describe("EURUSD_X.YF", "EUR/USD")["kind"], "Câmbio")
        self.assertEqual(searchdesc.describe("CSPX.L", "iShares Core S&P 500 UCITS ETF")["kind"], "ETF")
        self.assertEqual(searchdesc.describe("PETR4", "Petrobras")["market"], "B3")  # unchanged

    def test_ui_suffix_list_matches(self):
        import re
        from pathlib import Path
        ts = Path(__file__).resolve().parents[2] / "apps" / "desktop" / "src" / "command.ts"
        block = re.search(r"YAHOO_SUFFIXES = new Set\(\[(.*?)\]\)", ts.read_text("utf-8"), re.S).group(1)
        self.assertEqual(set(re.findall(r'"([A-Z]+)"', block)), set(yahoo.SUFFIXES))


if __name__ == "__main__":
    unittest.main()
