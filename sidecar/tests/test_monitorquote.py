"""Quote fields of W rows: day range, previous close, 52 weeks and the quote's time (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import monitorquote


def bars(days, end="2026-11-24", src="brapi"):
    last = date.fromisoformat(end)
    return [{"date": (last - timedelta(days=days - 1 - i)).isoformat(), "open": 10.0, "high": 12.0 + i / 1000, "low": 9.0, "close": 11.0,
             "source": src, "ingested_at": "2026-11-24T20:00:00+00:00"} for i in range(days)]


class MonitorQuoteTest(unittest.TestCase):
    def row(self, bs, sec, cached=None, tm=None):
        with mock.patch("personalbb_worker.sources.brapi.cached_quote", return_value=(cached, 0) if cached else None), \
                mock.patch("personalbb_worker.quotes._brapi_time", return_value=tm) as bt:
            return monitorquote.extra({"security": sec}, bs), bt

    def test_day_range_and_year(self):
        bs = bars(800)
        r, bt = self.row(bs, {"ticker": "PETR4", "mic": "BVMF"}, tm="2026-11-24T21:31:30Z")
        self.assertEqual((r["open"], r["high"], r["low"], r["prev"]), (10.0, bs[-1]["high"], 9.0, 11.0))
        self.assertEqual((r["high52"], r["low52"]), (bs[-1]["high"], 9.0))
        self.assertEqual(r["time"], "2026-11-24T21:31:30Z")
        bt.assert_called_once_with("PETR4", "2026-11-24")

    def test_short_history_uses_the_quote_or_nothing(self):
        bs = bars(60)
        r, _ = self.row(bs, {"ticker": "PETR4", "mic": "BVMF"}, cached={"high52": 59.79, "low52": 29.53})
        self.assertEqual((r["high52"], r["low52"]), (59.79, 29.53))
        r, _ = self.row(bs, {"ticker": "PETR4", "mic": "BVMF"})
        self.assertEqual((r["high52"], r["low52"]), (None, None))  # three months are not 52 weeks

    def test_single_value_series_and_other_markets(self):
        flat = [{"date": f"2026-11-{d}", "open": 5.8, "high": 5.8, "low": 5.8, "close": 5.8, "source": "BCB SGS 1"} for d in (23, 24)]
        r, bt = self.row(flat, {"ticker": "USDBRL.FX", "market": "FX"})
        self.assertEqual((r["open"], r["high"], r["low"], r["prev"], r["time"]), (None, None, None, 5.8, None))
        bt.assert_not_called()
        live = bars(3, src="Coinbase")
        r, _ = self.row(live, {"ticker": "BTC-USD.CRYPTO", "market": "CRYPTO"})
        self.assertEqual(r["time"], live[-1]["ingested_at"])
        r, bt = self.row(bars(3, src="brapi ^BVSP"), {"ticker": "IBOV.IDX", "market": "INDEX"}, tm="2026-11-24T21:00:00Z")
        bt.assert_called_once_with("^BVSP", "2026-11-24")
        self.assertEqual(monitorquote.extra({}, []), {})


if __name__ == "__main__":
    unittest.main()
