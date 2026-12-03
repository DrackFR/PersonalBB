"""ATS: FINRA OTC Transparency weekly summary parsing, kv cache and the assembled view (no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import unittest
from unittest import mock

from personalbb_worker import ats, config, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import finra_ats


def _row(week, kind, shares, trades, mpid=None, name=None, tier="T1"):
    return {"weekStartDate": week, "summaryTypeCode": kind, "totalWeeklyShareQuantity": shares,
            "totalWeeklyTradeCount": trades, "totalNotionalSum": shares * 200.0, "issueSymbolIdentifier": "AAPL",
            "issueName": "Apple Inc. Common Stock", "tierIdentifier": tier, "tierDescription": "NMS Tier 1",
            "MPID": mpid, "marketParticipantName": name, "lastUpdateDate": "2026-11-24",
            "initialPublishedDate": "2026-11-24"}


ROWS = [  # API order is arbitrary (no server-side sort)
    _row("2026-11-02", "ATS_W_SMBL", 30_000_000, 400_000),
    _row("2026-11-09", "ATS_W_SMBL_FIRM", 4_000_000, 50_000, "UBSA", "UBS ATS"),
    _row("2026-11-09", "ATS_W_SMBL", 25_000_000, 350_000),
    _row("2026-11-09", "OTC_W_SMBL", 49_121_636.5, 1_100_000),
    _row("2026-11-09", "ATS_W_SMBL_FIRM", 9_000_000, 120_000, "INCR", "INTELLIGENT CROSS LLC"),
    _row("2026-11-09", "OTC_W_SMBL_FIRM", 20_000_000, 10, "CDRG", "CITADEL"),  # per-firm non-ATS: ignored
    _row("2026-11-02", "ATS_W_SMBL_FIRM", 7_000_000, 90_000, "INCR", "INTELLIGENT CROSS LLC"),
    {"weekStartDate": None, "summaryTypeCode": "ATS_W_SMBL"},
    "junk",
]


class ParseTest(unittest.TestCase):
    def test_weeks_newest_first_with_ranked_venues(self):
        w = finra_ats.parse(ROWS)
        self.assertEqual([x["week"] for x in w], ["2026-11-09", "2026-11-02"])
        a = w[0]
        self.assertEqual(a["ats"], 25_000_000)
        self.assertIsInstance(a["ats"], int)
        self.assertEqual(a["ats_trades"], 350_000)
        self.assertAlmostEqual(a["otc"], 49_121_636.5)
        self.assertEqual(a["name"], "Apple Inc. Common Stock")
        self.assertEqual(a["tier"], "T1")
        self.assertEqual([v["mpid"] for v in a["venues"]], ["INCR", "UBSA"])
        self.assertEqual(a["venues"][0], {"mpid": "INCR", "name": "INTELLIGENT CROSS LLC", "shares": 9_000_000, "trades": 120_000})
        self.assertIsNone(w[1]["otc"])  # no OTC row published for that week

    def test_ats_total_falls_back_to_the_venues(self):
        w = finra_ats.parse([_row("2026-11-09", "ATS_W_SMBL_FIRM", 4, 1, "A", "a"),
                             _row("2026-11-09", "ATS_W_SMBL_FIRM", 6, 2, "B", "b")])
        self.assertEqual((w[0]["ats"], w[0]["ats_trades"]), (10, 3))

    def test_empty(self):
        self.assertEqual(finra_ats.parse(None), [])
        self.assertEqual(finra_ats.parse([]), [])


class WeeklyTest(unittest.TestCase):
    def setUp(self):
        store.kv_set("finra:ats:AAPL", "null")

    def test_fetch_cache_slice_and_stale(self):
        with mock.patch.object(config, "MODE", "live"), \
                mock.patch.object(finra_ats, "post_json", return_value=ROWS) as post:
            d = finra_ats.weekly("aapl", 1)
            self.assertEqual(post.call_count, 1)
            body = post.call_args[0][1]
            self.assertEqual(body["compareFilters"][0]["fieldValue"], "AAPL")
            self.assertEqual(body["domainFilters"][0]["values"], list(finra_ats.TYPES))
            self.assertEqual(len(d["weeks"]), 1)
            self.assertEqual(d["source"], "FINRA OTC Transparency")
            self.assertFalse(d["stale"])
            d2 = finra_ats.weekly("AAPL", 8)  # served from the kv cache, sliced longer
            self.assertEqual(post.call_count, 1)
            self.assertEqual(len(d2["weeks"]), 2)
        with mock.patch.object(config, "MODE", "live"), \
                mock.patch.object(finra_ats, "post_json", side_effect=SourceError("FINRA", "boom")):
            d3 = finra_ats.weekly("AAPL", 8, force=True)
            self.assertTrue(d3["stale"])
            self.assertIn("boom", d3["error"])
        self.assertTrue(json.loads(store.kv_get("finra:ats:AAPL"))["data"]["weeks"])

    def test_fixtures_mode_refuses(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            with self.assertRaises(LookupError):
                finra_ats.weekly("AAPL")


class RouteTest(unittest.TestCase):
    DATA = {"symbol": "AAPL", "name": "Apple Inc. Common Stock", "weeks": finra_ats.parse(ROWS),
            "source": finra_ats.SOURCE, "ingested_at": "2026-12-02T00:00:00+00:00", "stale": False, "error": None}
    BARS = {"bars": [{"date": d, "volume": v} for d, v in [
        ("2026-11-09", 50e6), ("2026-11-10", 50e6), ("2026-11-11", 50e6), ("2026-11-12", 50e6), ("2026-11-13", 50e6),
        ("2026-11-03", 40e6), ("2026-11-04", None)]], "errors": ["Tiingo: sem chave"]}

    def test_shares_of_consolidated_volume(self):
        with mock.patch.object(finra_ats, "weekly", return_value=self.DATA) as wk, \
                mock.patch.object(ats.markets, "prices", return_value=self.BARS):
            d = ats.h_ats({"weeks": "40", "refresh": "1"}, "aapl.us")
        wk.assert_called_once_with("AAPL", 26, True)
        self.assertEqual(d["ticker"], "AAPL.US")
        a = d["latest"]
        self.assertEqual(a["week"], "2026-11-09")
        self.assertEqual(a["volume"], 250e6)
        self.assertAlmostEqual(a["ats_share"], 0.1)
        self.assertAlmostEqual(a["otc_share"], 49_121_636.5 / 250e6)
        self.assertAlmostEqual(a["venues"][0]["share"], 9e6 / 250e6)
        old = d["weeks"][1]  # a bar without volume -> unknown week volume
        self.assertIsNone(old["volume"])
        self.assertIsNone(old["ats_share"])
        self.assertIsNone(old["venues"][0]["share"])
        self.assertEqual(d["errors"], ["Tiingo: sem chave"])
        self.assertEqual(len(d["notes"]), 1)

    def test_bars_failure_keeps_the_finra_numbers(self):
        with mock.patch.object(finra_ats, "weekly", return_value=self.DATA), \
                mock.patch.object(ats.markets, "prices", side_effect=SourceError("Yahoo", "down")):
            d = ats.h_ats({}, "AAPL.US")
        self.assertEqual(d["latest"]["ats"], 25_000_000)
        self.assertIsNone(d["latest"]["ats_share"])
        self.assertTrue(d["errors"])

    def test_week_volume_holiday_week(self):
        self.assertEqual(ats.week_volume({"2026-11-23": 1.0, "2026-11-24": 2.0, "2026-11-25": 3.0, "2026-11-27": 4.0,
                                          "2026-11-30": 99.0}, "2026-11-23"), 10.0)  # Thanksgiving week
        self.assertIsNone(ats.week_volume({}, "2026-11-23"))

    def test_non_us_refused(self):
        with mock.patch.object(finra_ats, "weekly") as wk:
            for t in ("PETR4", "BTC-USD.CRYPTO", "SAP.DE.YF"):
                with self.subTest(t=t), self.assertRaisesRegex(LookupError, "US stocks only"):
                    ats.h_ats({}, t)
            wk.assert_not_called()

    def test_bad_weeks(self):
        with self.assertRaises(ValueError):
            ats.h_ats({"weeks": "x"}, "AAPL.US")

    def test_route_pattern(self):
        import re
        pat, fn = ats.ROUTES_GET[0]
        self.assertIs(fn, ats.h_ats)
        self.assertEqual(re.match(pat, "/api/ats/BRK.B.US").group(1), "BRK.B.US")


if __name__ == "__main__":
    unittest.main()
