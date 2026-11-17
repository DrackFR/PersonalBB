"""COT batch quotes: id parsing, rows from bars (single-value series have no range), memo, default sections (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from types import SimpleNamespace
from unittest import mock

from personalbb_worker import quotes


def bar(d, c, o=None, h=None, l=None, src="test"):
    return {"date": d, "open": o, "high": h, "low": l, "close": c, "source": src, "ingested_at": "2026-10-30T18:00:00"}


class ParseIdsTest(unittest.TestCase):
    def test_upper_dedup_invalid_and_cap(self):
        self.assertEqual(quotes.parse_ids(" bova11, USDBRL.FX  btc-usd.crypto,BOVA11,../x,"),
                         ["BOVA11", "USDBRL.FX", "BTC-USD.CRYPTO"])
        self.assertEqual(quotes.parse_ids(None), [])
        self.assertEqual(len(quotes.parse_ids(",".join(f"T{i}" for i in range(100)))), quotes.MAX_IDS)
        self.assertEqual(quotes.parse_ids("USDBRL=X ^BVSP"), ["USDBRL=X", "^BVSP"])


class RowTest(unittest.TestCase):
    SEC = {"ticker": "BOVA11", "name": "iShares Ibovespa", "currency": "BRL", "class": "ETF"}

    def test_ohlc_row(self):
        r = quotes.row_from_bars("BOVA11", self.SEC, [bar("2026-10-29", 100.0, 99, 101, 98), bar("2026-10-30", 102.0, 100, 103, 99.5)])
        self.assertEqual((r["last"], r["prev"], r["high"], r["low"], r["date"]), (102.0, 100.0, 103, 99.5, "2026-10-30"))
        self.assertAlmostEqual(r["chg"], 2.0)
        self.assertAlmostEqual(r["pct"], 0.02)
        self.assertTrue(r["link"])
        self.assertNotIn("error", r)

    def test_single_value_series_has_no_range(self):
        r = quotes.row_from_bars("USDBRL.FX", {"ticker": "USDBRL.FX"},
                                 [bar("2026-10-29", 5.0, 5.0, 5.0, 5.0), bar("2026-10-30", 5.1, 5.1, 5.1, 5.1)])
        self.assertIsNone(r["high"])
        self.assertIsNone(r["low"])
        self.assertAlmostEqual(r["pct"], 0.02)

    def test_one_bar_and_none_closes(self):
        r = quotes.row_from_bars("X", {}, [bar("2026-10-28", None), bar("2026-10-30", 7.0, 7, 8, 6)])
        self.assertEqual(r["last"], 7.0)
        self.assertIsNone(r["chg"])
        self.assertIsNone(r["pct"])

    def test_no_bars_is_error_not_zero(self):
        r = quotes.row_from_bars("X", {}, [], ["brapi: 404"])
        self.assertEqual(r["error"], "brapi: 404")
        self.assertNotIn("last", r)
        self.assertEqual(quotes.row_from_bars("X", {}, [])["error"], "sem preços / no prices")


class BatchTest(unittest.TestCase):
    def setUp(self):
        quotes._memo.clear()

    def test_default_sections_and_memo(self):
        calls = []

        def fake(sid):
            calls.append(sid)
            return {"id": sid, "last": 1.0}

        with mock.patch.object(quotes, "_fetch_row", side_effect=fake):
            d = quotes.h_quotes({})
            self.assertEqual(d["sections"], quotes.SECTIONS)
            self.assertEqual([r["id"] for r in d["rows"]], [i for s in quotes.SECTIONS for i in s["ids"]])
            n = len(calls)
            d2 = quotes.h_quotes({"ids": "BOVA11,NEW3"})
            self.assertIsNone(d2["sections"])
            self.assertEqual(calls[n:], ["NEW3"])  # BOVA11 served from the memo

    def test_defaults_without_fetch(self):
        with mock.patch.object(quotes, "_fetch_row", side_effect=AssertionError("no fetch")):
            d = quotes.h_quotes({"defaults": "1"})
        self.assertEqual(d["sections"], quotes.SECTIONS)
        self.assertEqual(d["rows"], [])

    def test_live_only_without_token(self):
        with mock.patch.object(quotes, "config", SimpleNamespace(BRAPI_TOKEN=None)):
            r = quotes._live_row("DXY")
        self.assertIn("error", r)
        self.assertFalse(r["link"])
        self.assertNotIn("last", r)

    def test_route_registered_shape(self):
        import re
        pat, fn = quotes.ROUTES_GET[0]
        self.assertTrue(re.match(pat, "/api/quotes"))
        self.assertIs(fn, quotes.h_quotes)


if __name__ == "__main__":
    unittest.main()
