"""TECH: indicator readings per frame, weekly bars, close-only series and the fixtures route (offline)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)
import json
import re
import unittest
from unittest import mock

from personalbb_worker import config, techsummary as t
from personalbb_worker.net import SourceError


def bars(closes, spread=1.0):
    return [{"close": c, "high": c + spread, "low": c - spread} for c in closes]


class Panel(unittest.TestCase):
    def test_a_steady_rise_reads_as_trend_up_and_overbought(self):
        p = t.panel(bars([100 + i for i in range(260)]))
        v = p["values"]
        for key in ("sma20", "sma50", "sma200", "ema9", "ema21", "adx", "supertrend"):
            self.assertEqual(v[key]["signal"], "buy", key)
        for key in ("rsi", "stoch", "cci", "willr"):
            self.assertEqual(v[key]["signal"], "sell", key)
        self.assertEqual(v["atr"]["signal"], None)
        self.assertGreater(v["atr"]["value"], 0)
        self.assertEqual(p["groups"]["osc"]["sell"], 4)

    def test_short_history_leaves_the_long_indicators_out(self):
        v = t.panel(bars([10, 11, 12] * 8))["values"]
        self.assertIsNone(v["sma200"]["value"])
        self.assertIsNone(v["macd"]["signal"])
        self.assertIsNotNone(v["sma20"]["value"])

    def test_close_only_series_has_no_range_indicators(self):
        v = t.panel([{"close": 10 + i % 5, "high": None, "low": None} for i in range(60)])["values"]
        for key in ("stoch", "adx", "cci", "willr", "atr", "supertrend"):
            self.assertIsNone(v[key]["value"], key)
        self.assertIsNotNone(v["rsi"]["value"])

    def test_stochastic_without_range_is_none(self):
        self.assertIsNone(t.stochastic([1] * 20, [1] * 20, [1] * 20))
        self.assertEqual(t.stochastic(list(range(2, 22)), list(range(0, 20)), list(range(2, 22))), 100)

    def test_weekly_bars(self):
        daily = [{"date": "2026-12-04", "close": 5, "high": 6, "low": 4}, {"date": "2026-12-07", "close": 7, "high": 9, "low": 6},
                 {"date": "2026-12-08", "close": 8, "high": 8, "low": 5}]
        self.assertEqual(t.weekly(daily)[1], {"date": "2026-12-08", "close": 8, "high": 9, "low": 5})


class Route(unittest.TestCase):
    def test_fixtures(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            d = t.h_tech({}, "petr4")
        self.assertEqual([f["key"] for f in d["frames"]], ["15m", "1h", "D", "W"])
        self.assertTrue(all(f["last"] is not None for f in d["frames"]))
        json.dumps(d)
        self.assertTrue(re.match(t.ROUTES_GET[0][0], "/api/techsummary/PETR4"))

    def test_a_failing_intraday_frame_keeps_the_daily_ones(self):
        with mock.patch.object(t, "_intraday", side_effect=SourceError("x", "sem intradiário")), \
                mock.patch.object(t, "_daily", return_value=(t._synthetic(60, 1), [])):
            d = t.h_tech({}, "CDI.IDX")
        self.assertIn("sem intradiário", d["frames"][0]["reason"])
        self.assertIsNotNone(d["frames"][2]["last"])
        with mock.patch.object(t, "_intraday", side_effect=LookupError("nada")), mock.patch.object(t, "_daily", return_value=([], [])):
            with self.assertRaises(LookupError):
                t.h_tech({}, "ZZZ")


if __name__ == "__main__":
    unittest.main()
