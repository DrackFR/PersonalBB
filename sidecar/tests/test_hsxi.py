"""HSE / SGIP / ISGP: intraday alignment by bar bucket, price spread by hand, hsx's math on the aligned bars, fixtures
mode and parameter validation (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import datetime, timezone
from unittest import mock

from personalbb_worker import config, hsx, hsxi, ibars, intraday

T0 = int(datetime(2026, 11, 3, 13, 0, tzinfo=timezone.utc).timestamp())  # 10:00 in Brasília


def bars(closes, start=T0, step=300, jitter=0):
    return [{"time": start + i * step + jitter, "open": c, "high": c, "low": c, "close": c, "volume": 100} for i, c in enumerate(closes)]


def fake(series):
    def load(sec, interval, range_, stored=False):
        return {"bars": series[sec], "source": f"src-{sec}", "note": None, "fetched_at": 0.0}
    return load


class AlignTest(unittest.TestCase):
    def run_route(self, series, q=None):
        with mock.patch.object(intraday, "bars", side_effect=fake(series)):
            return hsxi.h_hsxi(q or {}, "AAAA3", "BBBB3")

    def test_price_spread_on_common_bars(self):
        a = bars([10, 11, 12, 13])
        b = bars([5, 5, 6], start=T0 + 300, jitter=7)  # starts one bar later, stamps 7 s off the grid
        d = self.run_route({"AAAA3": a, "BBBB3": b})
        self.assertEqual(d["n"], 3)
        self.assertEqual(d["times"], [T0 + 300, T0 + 600, T0 + 900])
        self.assertEqual(d["spread"], [6, 7, 7])
        self.assertEqual(d["ratio"], [11 / 5, 12 / 5, 13 / 6])
        self.assertEqual(d["dropped"], {"a_only": 1, "b_only": 0, "total": 1})
        self.assertEqual(d["sessions"], [0])
        self.assertEqual(d["today_change"], 1)
        self.assertEqual(d["today"], "2026-11-03")
        self.assertEqual(d["stats"], hsx.summary([6, 7, 7]))
        self.assertEqual(d["sources"], ["src-AAAA3", "src-BBBB3"])

    def test_session_starts_and_norm_uses_hsx(self):
        a = bars([10, 11]) + bars([12, 9], start=T0 + 86400)
        b = bars([20, 20]) + bars([22, 18], start=T0 + 86400)
        d = self.run_route({"AAAA3": a, "BBBB3": b}, {"mode": "norm"})
        self.assertEqual(d["sessions"], [0, 2])
        self.assertEqual(d["spread"], hsx.norm_spread([10, 11, 12, 9], [20, 20, 22, 18])["spread"])
        self.assertAlmostEqual(d["today_change"], d["spread"][-1] - d["spread"][2])

    def test_stat_mode_half_life_in_minutes(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            d = hsxi.h_hsxi({"mode": "stat", "interval": "15m", "range": "5d", "window": "40", "hedge": "tls"}, "DEMO3", "DEMO4")
        self.assertEqual(d["n"], 5 * 28)
        self.assertEqual(d["hedge"], "tls")
        self.assertEqual(d["window"], 40)
        self.assertEqual(len(d["z"]), d["n"])
        self.assertEqual(len(d["sessions"]), 5)
        self.assertTrue(d["sources"][0].startswith("FIXTURE"))
        if d["half_life"]:
            self.assertAlmostEqual(d["half_life_min"], d["half_life"] * 15)

    def test_fixtures_modes_and_unknown_ticker(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            for mode in hsxi.MODES:
                d = hsxi.h_hsxi({"mode": mode}, "demo3", "demo4")
                self.assertGreater(d["n"], 100, mode)
            with self.assertRaises(LookupError):
                hsxi.h_hsxi({}, "PETR4", "DEMO3")
        self.assertEqual(ibars.fixture_bars("DEMO3", "5m", "1d"), ibars.fixture_bars("DEMO3", "5m", "1d"))

    def test_validation(self):
        for q in ({"mode": "x"}, {"interval": "3m"}, {"range": "2y"}, {"window": "5"}, {"hedge": "lad"}):
            with self.assertRaises(ValueError, msg=q):
                hsxi.params(q)
        with self.assertRaises(ValueError):
            hsxi.h_hsxi({}, "PETR4", "petr4")
        with self.assertRaises(LookupError):
            self.run_route({"AAAA3": bars([1, 2]), "BBBB3": []})
        with self.assertRaises(ValueError):
            self.run_route({"AAAA3": bars([1, 2]), "BBBB3": bars([1, 2], start=T0 + 86400)})

    def test_zones(self):
        self.assertEqual(ibars.zone_of("PETR4"), "B3")
        self.assertEqual(ibars.zone_of("AAPL.US"), "US")
        self.assertEqual(ibars.zone_of("BTC-USD.CRYPTO"), "UTC")
        self.assertEqual(ibars.local("AAPL.US", T0).hour, 8)   # November: New York is UTC−5
        self.assertEqual(ibars.local("PETR4", T0).hour, 10)


if __name__ == "__main__":
    unittest.main()
