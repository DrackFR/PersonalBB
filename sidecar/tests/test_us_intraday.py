"""US intraday from Tiingo IEX: chunking under the 10k-bar cap, session ranges, incremental refresh."""

from _isolation import TMP as _TMP  # noqa: F401

import time
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from personalbb_worker import store
from personalbb_worker.sources import tiingo


def _bar(ts: datetime, px: float = 10.0) -> dict:
    return {"time": int(ts.timestamp()), "open": px, "high": px, "low": px, "close": px, "volume": 1.0}


class ChunksTest(unittest.TestCase):
    def test_one_minute_three_months_splits_under_cap(self):
        c = tiingo.chunks(date(2026, 7, 1), date(2026, 9, 30), "1m")
        self.assertEqual(c[0][0], date(2026, 7, 1))
        self.assertEqual(c[-1][1], date(2026, 9, 30))
        for (s, e), (s2, _) in zip(c, c[1:]):
            self.assertEqual(s2, e + timedelta(days=1))  # contiguous, no overlap
        for s, e in c:  # even if every calendar day were a session, a chunk stays under the cap
            self.assertLessEqual(((e - s).days + 1) * 390, tiingo.IEX_CAP)

    def test_coarse_interval_is_one_chunk_and_empty_range(self):
        self.assertEqual(len(tiingo.chunks(date(2026, 7, 1), date(2026, 9, 30), "1h")), 1)
        self.assertEqual(tiingo.chunks(date(2026, 9, 30), date(2026, 9, 29), "5m"), [])


class IntradayTest(unittest.TestCase):
    def setUp(self):
        store.db().execute("DELETE FROM kv WHERE k LIKE 'tiingo:iex:%'")
        store.db().commit()

    def test_iso_timestamps(self):
        self.assertEqual(tiingo._iso_epoch("2026-10-29T13:30:00.000Z"),
                         int(datetime(2026, 10, 29, 13, 30, tzinfo=timezone.utc).timestamp()))

    def test_one_day_means_last_session(self):
        # Friday and Thursday sessions only (e.g. it is the weekend): 1D shows Friday.
        fri = datetime.now(timezone.utc).replace(hour=14, minute=0, second=0, microsecond=0) - timedelta(days=2)
        thu = fri - timedelta(days=1)
        bars = [_bar(thu), _bar(thu + timedelta(minutes=5)), _bar(fri), _bar(fri + timedelta(minutes=5))]
        with mock.patch.object(tiingo, "_iex", return_value=bars) as m:
            out = tiingo.intraday("AAPL", "5m", 86400)
        self.assertEqual([b["time"] for b in out], [b["time"] for b in bars[2:]])
        self.assertEqual(m.call_count, 1)  # sessions ranges need no history chunks

    def test_month_fetches_history_once_then_only_recent(self):
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        old, new = _bar(now - timedelta(days=10)), _bar(now - timedelta(hours=1), 11.0)
        calls = []

        def fake(ticker, freq, start, end=None):
            calls.append((start, end))
            return [old] if end else [new]

        with mock.patch.object(tiingo, "_iex", side_effect=fake):
            first = tiingo.intraday("AAPL", "1h", 31 * 86400)
            n = len(calls)
            again = tiingo.intraday("AAPL", "1h", 31 * 86400)
        self.assertEqual([b["close"] for b in first], [10.0, 11.0])
        self.assertEqual(first, again)
        self.assertEqual(len(calls) - n, 1)  # second call: only the recent window, history from cache
        self.assertIsNone(calls[-1][1])

    def test_window_cut_and_overlap_merge(self):
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        too_old, edge, live = _bar(now - timedelta(days=40)), _bar(now - timedelta(days=2), 1.0), _bar(now - timedelta(minutes=30))
        newer_edge = {**edge, "close": 2.0}
        with mock.patch.object(tiingo, "_iex", side_effect=lambda t, f, s, e=None: [too_old, edge] if e else [newer_edge, live]):
            out = tiingo.intraday("MSFT", "15m", 31 * 86400)
        self.assertEqual([b["time"] for b in out], [edge["time"], live["time"]])
        self.assertEqual(out[0]["close"], 2.0)  # the recent fetch wins on overlap

    def test_bars_routes_us_to_tiingo_with_longer_ttl(self):
        from personalbb_worker import intraday
        store.db().execute("DELETE FROM kv WHERE k LIKE 'intraday:%'")
        store.db().commit()
        live = [_bar(datetime.now(timezone.utc) - timedelta(minutes=16))]
        with mock.patch.object(tiingo, "intraday", return_value=live) as m:
            out = intraday.bars("AAPL.US", "5m", "1d")
            with mock.patch.object(intraday.time, "time", return_value=time.time() + intraday.TTL + 5):
                intraday.bars("AAPL.US", "5m", "1d")  # past the generic 45 s, inside US_TTL: still cached
        m.assert_called_once_with("AAPL", "5m", 86400)
        self.assertEqual((out["source"], out["bars"]), ("Tiingo IEX", live))
        self.assertIn("IEX", out["note"])

    def test_bad_interval(self):
        with self.assertRaises(ValueError):
            tiingo.intraday("AAPL", "3m", 86400)


if __name__ == "__main__":
    unittest.main()
