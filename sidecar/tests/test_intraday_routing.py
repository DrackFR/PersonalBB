"""Intraday routing: non-US Yahoo ids (PPT.AX, SAP.DE) never reach Tiingo (US-only, HTTP 404); US falls back to
Yahoo when Tiingo fails; Yahoo's intraday chart payload is parsed into bars."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from unittest import mock

from personalbb_worker import intraday, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import tiingo, yahoo


def _payload(ts, closes, vols=None):
    n = len(ts)
    return {"chart": {"result": [{"meta": {"symbol": "PPT.AX"}, "timestamp": ts, "indicators": {"quote": [{
        "open": closes, "high": closes, "low": closes, "close": closes, "volume": vols or [100] * n}]}}], "error": None}}


class YahooIntradayParseTest(unittest.TestCase):
    def test_bars_sorted_and_gaps_dropped(self):
        out = yahoo.parse_intraday(_payload([1700000600, 1700000000, 1700000300], [17.6, 17.5, None]), "PPT.AX")
        self.assertEqual([b["time"] for b in out], [1700000000, 1700000600])
        self.assertEqual(out[0]["close"], 17.5)
        self.assertEqual(out[1]["volume"], 100.0)

    def test_chart_error_raises(self):
        with self.assertRaises(SourceError):
            yahoo.parse_intraday({"chart": {"result": None, "error": {"description": "No data found"}}}, "X.AX")

    def test_interval_and_range_mapping(self):
        with mock.patch.object(yahoo, "_get", return_value=_payload([1700000000], [1.0])) as g:
            yahoo.intraday("PPT.AX", "1h", 31 * 86400)
        params = g.call_args[0][1]
        self.assertEqual((params["interval"], params["range"]), ("60m", "1mo"))

    def test_one_minute_beyond_a_week_is_refused_clearly(self):
        with mock.patch.object(yahoo, "_get") as g, self.assertRaises(ValueError):
            yahoo.intraday("PPT.AX", "1m", 31 * 86400)
        g.assert_not_called()


class RoutingTest(unittest.TestCase):
    def setUp(self):
        store.db().execute("DELETE FROM kv WHERE k LIKE 'intraday:%'")
        store.db().commit()

    def test_asx_goes_to_yahoo_not_tiingo(self):
        bars = [{"time": 1700000000, "open": 1, "high": 1, "low": 1, "close": 1, "volume": 5}]
        with mock.patch.object(tiingo, "intraday", side_effect=AssertionError("Tiingo called")), \
             mock.patch.object(yahoo, "intraday", return_value=bars) as y:
            out = intraday.bars("PPT.AX", "1h", "1mo")
        y.assert_called_once_with("PPT.AX", "1h", intraday.RANGES["1mo"])
        self.assertEqual(out["source"], yahoo.LABEL)
        self.assertEqual(out["bars"], bars)

    def test_explicit_yf_id_goes_to_yahoo(self):
        with mock.patch.object(tiingo, "intraday", side_effect=AssertionError("Tiingo called")), \
             mock.patch.object(yahoo, "intraday", return_value=[]) as y:
            intraday.bars("SAP.DE.YF", "5m", "1d")
        self.assertEqual(y.call_args[0][0], "SAP.DE")

    def test_us_uses_tiingo_then_yahoo_on_failure(self):
        bars = [{"time": 1700000000, "open": 1, "high": 1, "low": 1, "close": 1, "volume": 5}]
        with mock.patch.object(tiingo, "intraday", return_value=bars), mock.patch.object(yahoo, "intraday") as y:
            self.assertEqual(intraday.bars("NVDA.US", "1m", "1d")["source"], "Tiingo IEX")
        y.assert_not_called()
        store.db().execute("DELETE FROM kv WHERE k LIKE 'intraday:%'")
        store.db().commit()
        with mock.patch.object(tiingo, "intraday", side_effect=SourceError("Tiingo", "HTTP 404", 404)), \
             mock.patch.object(yahoo, "intraday", return_value=bars) as y:
            out = intraday.bars("BRK.B.US", "1m", "1d")
        self.assertEqual(y.call_args[0][0], "BRK-B")  # Yahoo spells class shares with a dash
        self.assertEqual(out["source"], yahoo.LABEL)
        self.assertIn("Tiingo", out["note"])

    def test_b3_without_a_token_is_yahoo_delayed(self):
        bars = [{"time": 1700000000, "open": 1, "high": 1, "low": 1, "close": 1, "volume": 5}]
        with mock.patch.object(intraday.config, "BRAPI_TOKEN", ""), mock.patch.object(yahoo, "intraday", return_value=bars) as y:
            out = intraday.bars("PETR4", "1m", "1d")
        self.assertEqual(y.call_args[0][0], "PETR4.SA")
        self.assertEqual((out["source"], len(out["bars"])), (yahoo.LABEL, 1))
        self.assertIn("delayed", out["note"])

    def test_b3_with_a_failing_brapi_says_so(self):
        bars = [{"time": 1700000000, "open": 1, "high": 1, "low": 1, "close": 1, "volume": 5}]
        with mock.patch.object(intraday.config, "BRAPI_TOKEN", "x"), mock.patch.object(intraday, "_brapi", side_effect=SourceError("brapi", "HTTP 402", 402)),              mock.patch.object(yahoo, "intraday", return_value=bars):
            self.assertIn("402", intraday.bars("VALE3", "5m", "1d")["note"])

    def test_macro_ids_map_to_their_market_and_rates_refuse(self):
        bars = [{"time": 1700000000, "open": 1, "high": 1, "low": 1, "close": 1, "volume": 5}]
        with mock.patch.object(yahoo, "intraday", return_value=bars) as y:
            for sec, sym in (("IBOV.IDX", "^BVSP"), ("USDBRL.FX", "BRL=X"), ("BRENT.CMD", "BZ=F"), ("GOLD.CMD", "GC=F")):
                self.assertEqual(intraday.bars(sec, "5m", "1d")["source"], yahoo.LABEL)
                self.assertEqual(y.call_args[0][0], sym)
        with self.assertRaises(LookupError):
            intraday.bars("IPCA.IDX", "5m", "1d")

    def test_extended_session_is_asked_to_yahoo_only_for_the_us(self):
        with mock.patch.object(yahoo, "_get", return_value=_payload([1700000000], [1.0])) as g:
            intraday.bars("AAPL.US", "5m", "1dx")
        self.assertEqual(g.call_args[0][1]["includePrePost"], "true")


if __name__ == "__main__":
    unittest.main()
