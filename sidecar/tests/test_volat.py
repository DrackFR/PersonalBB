"""VAT / VBAR: sessions on the exchange clock, volume-at-time averages and RVOL by hand, volume bars with session VWAP,
range fallback, fixtures mode and validation (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import datetime, timezone
from unittest import mock

from personalbb_worker import config, ibars, intraday, volat
from personalbb_worker.net import SourceError


def at(day, hh, mm):
    """Unix time of a Brasília wall-clock time."""
    return int(datetime(2026, 11, day, hh + 3, mm, tzinfo=timezone.utc).timestamp())


def bar(day, hh, mm, volume, close=10.0, open_=None):
    return {"time": at(day, hh, mm), "open": close if open_ is None else open_, "high": close, "low": close, "close": close,
            "volume": volume}


HISTORY = [
    bar(3, 10, 0, 100), bar(3, 10, 15, 50), bar(3, 10, 30, 70),
    bar(4, 10, 0, 300), bar(4, 10, 30, 90),                      # nothing traded at 10:15: counts as 0
    bar(5, 10, 0, 200), bar(5, 10, 15, 100),                     # today, up to 10:15
]


class SessionTest(unittest.TestCase):
    def test_sessions_and_stub_bar(self):
        stub = {"time": at(5, 10, 15) + 90, "open": 10, "high": 12, "low": 9, "close": 11, "volume": 5}
        s = volat.split_sessions("PETR4", HISTORY + [stub], 900)
        self.assertEqual([d for d, _ in s], ["2026-11-03", "2026-11-04", "2026-11-05"])
        last = s[-1][1][-1]
        self.assertEqual((len(s[-1][1]), last["volume"], last["close"], last["high"], last["low"]), (2, 105, 11, 12, 9))
        self.assertEqual(s[0][1][0]["minute"], 600)

    def test_volume_at_time(self):
        r = volat.volume_at_time(volat.split_sessions("PETR4", HISTORY, 900), 20)
        self.assertEqual((r["date"], r["sessions"], r["last_time"]), ("2026-11-05", 2, "10:15"))
        rows = {x["time"]: x for x in r["rows"]}
        self.assertEqual(rows["10:00"]["avg"], 200)                 # (100 + 300) / 2
        self.assertEqual(rows["10:15"]["avg"], 25)                  # (50 + 0) / 2
        self.assertEqual(rows["10:30"]["avg"], 80)
        self.assertEqual(rows["10:15"]["cum_today"], 300)
        self.assertEqual(rows["10:15"]["cum_avg"], 225)
        self.assertIsNone(rows["10:30"]["today"])
        self.assertIsNone(rows["10:30"]["cum_today"])
        self.assertEqual(rows["10:15"]["ratio"], 4)
        self.assertAlmostEqual(r["rvol"], 300 / 225)
        self.assertEqual(r["avg_day"], 305)
        self.assertAlmostEqual(r["projected"], 305 * 300 / 225)
        self.assertEqual(volat.volume_at_time(volat.split_sessions("PETR4", HISTORY, 900), 1)["sessions"], 1)

    def test_half_day_does_not_pull_the_average_down(self):
        half = [bar(3, 10, 0, 10), bar(3, 16, 0, 40), bar(4, 10, 0, 10), bar(5, 10, 0, 10), bar(5, 16, 0, 20)]
        r = volat.volume_at_time(volat.split_sessions("PETR4", half, 900), 5)
        late = next(x for x in r["rows"] if x["time"] == "16:00")
        self.assertEqual((late["avg"], late["samples"]), (40, 1))  # the half day of the 4th is not a zero

    def test_one_session_is_refused(self):
        with self.assertRaises(ValueError):
            volat.volume_at_time(volat.split_sessions("PETR4", [bar(3, 10, 0, 1)], 900), 20)

    def test_volume_bars(self):
        rows = [bar(3, 10, 0, 100, 10, 9), bar(3, 10, 5, 300, 8, 10), bar(4, 10, 0, 200, 12, 12)]
        r = volat.volume_bars(volat.split_sessions("PETR4", rows, 300))
        self.assertEqual([b["up"] for b in r["bars"]], [True, False, True])
        self.assertAlmostEqual(r["bars"][1]["vwap"], (10 * 100 + 8 * 300) / 400)
        self.assertAlmostEqual(r["bars"][2]["vwap"], 12)            # VWAP restarts each session
        self.assertEqual(r["mean"], 200)
        self.assertEqual(r["top"][0]["volume"], 300)
        self.assertAlmostEqual(r["top"][0]["multiple"], 1.5)
        first = r["days"][0]
        self.assertEqual((first["volume"], first["up_volume"], first["open"], first["close"]), (400, 100, 9, 8))
        self.assertAlmostEqual(first["change_pct"], (8 / 9 - 1) * 100)


class RouteTest(unittest.TestCase):
    def test_range_fallback_when_the_source_keeps_less(self):
        asked = []

        def load(sec, interval, range_, stored=False):
            asked.append(range_)
            if range_ == "3mo":
                raise ValueError("Yahoo only keeps 5m bars for the last 60 days")
            if range_ == "1mo":
                raise SourceError("Yahoo", "boom")
            return {"bars": HISTORY, "source": "x", "note": "n", "fetched_at": 0}

        with mock.patch.object(intraday, "bars", side_effect=load):
            d = volat.h_volat({"days": "40"}, "PETR4")
        self.assertEqual(asked, ["3mo", "1mo", "5d"])
        self.assertEqual((d["range"], d["sessions"], d["zone"], d["interval"]), ("5d", 2, "B3", "15m"))
        self.assertEqual(volat.ranges_for(3, "15m"), ["5d"])
        self.assertEqual(volat.ranges_for(60, "1m"), ["5d"])

    def test_no_volume_and_validation(self):
        silent = [{**b, "volume": None} for b in HISTORY]
        with mock.patch.object(intraday, "bars", return_value={"bars": silent, "source": "x", "note": None, "fetched_at": 0}):
            with self.assertRaises(LookupError):
                volat.h_volat({}, "PETR4")
        for q in ({"view": "x"}, {"interval": "4m"}, {"days": "0"}, {"days": "61"}, {"view": "vbar", "range": "1y"}):
            with self.assertRaises(ValueError, msg=q):
                volat.h_volat(q, "PETR4")

    def test_fixtures_mode(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            vat = volat.h_volat({"days": "10"}, "DEMO3")
            vbar = volat.h_volat({"view": "vbar", "range": "1d"}, "demo3")
            with self.assertRaises(LookupError):
                volat.h_volat({}, "PETR4")
        self.assertEqual(vat["sessions"], 10)
        self.assertGreater(vat["rvol"], 0)
        self.assertEqual(len(vbar["bars"]), 7 * 12)
        self.assertTrue(vbar["source"].startswith("FIXTURE"))
        self.assertEqual(ibars.zone_of("DEMO3"), "B3")


if __name__ == "__main__":
    unittest.main()
