"""CFTC positioning screen (cotscreen.py): COT index / percentile by hand, weekly change and gaps, class mapping per
report, nulls (never zeros) for missing data, the release calendar and the cache refresh rule — no network."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from personalbb_worker import cotscreen as W
from personalbb_worker import kvcache
from personalbb_worker.net import SourceError


def weekly(n: int, start: str = "2025-01-07") -> list[str]:
    d0 = date.fromisoformat(start)
    return [(d0 + timedelta(days=7 * i)).isoformat() for i in range(n)]


def entry(dates, nets_by_stem, oi):
    return {"d": dates, "oi": oi, "net": nets_by_stem}


def passthrough(key, ttl, fetch):
    return fetch(), "2026-11-07T00:00:00Z", False


class IndexPercentileTest(unittest.TestCase):
    def test_hand_computed(self):
        vals = [10, 20, 30, 40, 50]
        self.assertAlmostEqual(W.cot_index(vals, 40), 75.0)        # (40 − 10) / (50 − 10)
        self.assertAlmostEqual(W.percentile(vals, 40), 70.0)       # mid-rank: (3 below + ½ × 1 equal) / 5
        self.assertAlmostEqual(W.percentile(vals, 10), 10.0)       # the minimum: ½ / 5
        self.assertAlmostEqual(W.percentile(vals, 50), 90.0)       # the maximum: 4.5 / 5 — symmetric with the minimum
        self.assertAlmostEqual(W.cot_index(vals, 10), 0.0)
        self.assertAlmostEqual(W.cot_index(vals, 50), 100.0)
        self.assertIsNone(W.cot_index([5, 5, 5], 5))               # no variation → null, not 0 or 50
        self.assertIsNone(W.percentile([5, 5, 5], 5))              # ... and no percentile either (was 100 → "high")
        self.assertAlmostEqual(W.percentile([3, 1, 2, 2], 2), 50.0)  # ties share their rank: (1 + ½ × 2) / 4
        self.assertAlmostEqual(W.quantile([0, 10, 20, 30, 40], 0.15), 6.0)

    def test_class_stats_window(self):
        ds = weekly(60)
        nets = [i * 10 for i in range(59)] + [300]
        oi = [1000] * 60
        s = W.class_stats(ds, nets, oi, 1)
        # 1Y window: reports dated after latest − 365 days → i = 7..59 (53 weeks): 70..580 and the current 300
        self.assertEqual(s["n"], 53)
        self.assertEqual(s["net"], 300)
        self.assertAlmostEqual(s["net_pct_oi"], 30.0)
        self.assertEqual(s["chg_net"], 300 - 580)
        self.assertAlmostEqual(s["chg_pct_oi"], -28.0)
        self.assertAlmostEqual(s["chg_share_pp"], 30.0 - 58.0)
        self.assertAlmostEqual(s["index"], 100 * (300 - 70) / (580 - 70))
        # 70..290 below (23 values), 300 twice (i = 30 and the current week): (23 + ½ × 2) / 53
        self.assertAlmostEqual(s["pctile"], 100 * 24 / 53)
        self.assertEqual((s["min"], s["max"]), (70, 580))
        self.assertFalse(s["partial"])
        self.assertEqual(s["missing"], [])

    def test_pct_oi_basis(self):
        ds = weekly(40)
        nets = [100] * 39 + [100]
        oi = [1000] * 39 + [500]                                   # same net, OI halves → share doubles
        s = W.class_stats(ds, nets, oi, 1, basis="pct_oi")
        self.assertAlmostEqual(s["pctile"], 100 * 39.5 / 40)       # the window's only maximum
        self.assertAlmostEqual(s["index"], 100.0)
        s2 = W.class_stats(ds, nets, oi, 1, basis="net")
        self.assertIsNone(s2["index"])                             # flat in contracts
        self.assertIsNone(s2["pctile"])
        self.assertIn("index", s2["missing"])
        self.assertIn("pctile", s2["missing"])
        self.assertIn("flat", [n["code"] for n in s2["notes"]])
        self.assertTrue(s2["partial"])

    def test_flat_window_is_never_extreme(self):
        # a class holding nothing for years: net 0 every week → no percentile, no index, no extreme flag
        s = W.class_stats(weekly(160), [0] * 160, [1000] * 160, 3)
        self.assertIsNone(s["pctile"])
        self.assertIsNone(s["index"])
        self.assertIsNone(W.flag(s["pctile"], 15, 85))
        pct, idx, part = W.rolling(weekly(160), [0] * 160, 3)
        self.assertTrue(all(x is None for x in pct + idx))
        self.assertFalse(any(part))

    def test_mid_rank_is_symmetric(self):
        # n distinct values: the minimum and maximum sit at the same distance from 0 and 100, so ≤ 15 and ≥ 85
        # catch the same number of weeks (with the old ≤ rank, 157 weeks gave 23 low against 24 high)
        vals = list(range(157))
        low = sum(1 for x in vals if W.percentile(vals, x) <= 15)
        high = sum(1 for x in vals if W.percentile(vals, x) >= 85)
        self.assertEqual(low, high)
        self.assertAlmostEqual(W.percentile(vals, 0) + W.percentile(vals, 156), 100.0)

    def test_extreme_flags(self):
        self.assertEqual(W.flag(90, 15, 85), "high")
        self.assertEqual(W.flag(85, 15, 85), "high")
        self.assertEqual(W.flag(15, 15, 85), "low")
        self.assertIsNone(W.flag(50, 15, 85))
        self.assertIsNone(W.flag(None, 15, 85))
        self.assertEqual(W.flag(12, 10, 90), None)


class GapsAndMissingTest(unittest.TestCase):
    def test_gap_before_latest_gives_null_change(self):
        ds = weekly(40)
        del ds[-2]                                                  # the week before the latest is missing
        nets = list(range(39))
        s = W.class_stats(ds, nets, [1000] * 39, 1)
        self.assertIsNone(s["chg_net"])
        self.assertIsNone(s["chg_pct_oi"])
        self.assertIn("chg_net", s["missing"])
        self.assertTrue(s["partial"])
        self.assertEqual([n["code"] for n in s["notes"] if n["code"] == "gap"], ["gap"])
        self.assertIsNotNone(s["pctile"])                           # the window statistics still compute

    def test_missing_previous_net(self):
        ds = weekly(30)
        nets = list(range(30))
        nets[-2] = None
        s = W.class_stats(ds, nets, [1000] * 30, 1)
        self.assertIsNone(s["chg_net"])
        self.assertIn("prev_missing", [n["code"] for n in s["notes"]])

    def test_missing_latest_net_is_null_not_zero(self):
        s = W.class_stats(weekly(30), list(range(29)) + [None], [1000] * 30, 1)
        for k in ("net", "net_pct_oi", "chg_net", "index", "pctile"):
            self.assertIsNone(s[k], k)
        self.assertTrue(s["partial"])

    def test_no_reports(self):
        s = W.class_stats([], [], [], 3)
        self.assertIsNone(s["net"])
        self.assertIsNone(s["pctile"])
        self.assertEqual(s["notes"][0]["code"], "no_data")

    def test_zero_oi(self):
        s = W.class_stats(weekly(30), list(range(30)), [1000] * 29 + [0], 1)
        self.assertIsNone(s["net_pct_oi"])
        self.assertIn("net_pct_oi", s["missing"])
        self.assertEqual(s["net"], 29)

    def test_short_and_partial_window(self):
        s = W.class_stats(weekly(20), list(range(20)), [1000] * 20, 1)
        self.assertIsNone(s["pctile"])
        self.assertIn("short", [n["code"] for n in s["notes"]])
        s = W.class_stats(weekly(30), list(range(30)), [1000] * 30, 1)  # 30 of ~52 weeks
        self.assertIsNotNone(s["pctile"])
        self.assertTrue(s["partial"])
        self.assertIn("window_partial", [n["code"] for n in s["notes"]])

    def test_rolling(self):
        ds = weekly(60)
        xs = list(range(60))
        pct, idx, part = W.rolling(ds, xs, 1)
        # same rule as class_stats: null below MIN_OBS (26) weeks, partial below 90 % of ~52 (46.8) weeks
        self.assertTrue(all(p is None for p in pct[:W.MIN_OBS - 1]))
        self.assertIsNotNone(pct[W.MIN_OBS - 1])
        self.assertEqual(part[:W.MIN_OBS - 1], [False] * (W.MIN_OBS - 1))
        self.assertTrue(all(part[W.MIN_OBS - 1:46]))                # 26..46 weeks: computed, partial
        self.assertFalse(any(part[46:]))                            # 47 weeks and more: full
        self.assertEqual(pct[-1], round(100 * 52.5 / 53, 2))        # a rising series sits at its window's maximum
        self.assertEqual(idx[-1], 100.0)
        xs[-1] = None
        pct, _, _ = W.rolling(ds, xs, 1)
        self.assertIsNone(pct[-1])

    def test_rolling_matches_latest_stats(self):
        # the chart / table / CSV value of the latest week is the header's value, partial window included
        for n in (30, 60, 200):
            ds, xs = weekly(n), [((i * 37) % 23) - 11 for i in range(n)]
            for years in (1, 3):
                pct, idx, part = W.rolling(ds, xs, years)
                s = W.class_stats(ds, xs, [1000] * n, years)
                self.assertEqual(pct[-1], None if s["pctile"] is None else round(s["pctile"], 2), (n, years))
                self.assertEqual(idx[-1], None if s["index"] is None else round(s["index"], 2), (n, years))
                self.assertEqual(part[-1], "window_partial" in [x["code"] for x in s["notes"]], (n, years))


class CompactTest(unittest.TestCase):
    def test_rows_to_columns(self):
        rows = [
            {"report_date_as_yyyy_mm_dd": "2026-11-03T00:00:00.000", "cftc_contract_market_code": "102741",
             "open_interest_all": "1000", "noncomm_positions_long_all": "600", "noncomm_positions_short_all": "200",
             "comm_positions_long_all": "100", "comm_positions_short_all": "500",
             "nonrept_positions_long_all": "50", "nonrept_positions_short_all": None},
            {"report_date_as_yyyy_mm_dd": "2026-10-27T00:00:00.000", "cftc_contract_market_code": "102741",
             "open_interest_all": "900", "noncomm_positions_long_all": "500", "noncomm_positions_short_all": "250",
             "comm_positions_long_all": "150", "comm_positions_short_all": "400",
             "nonrept_positions_long_all": "60", "nonrept_positions_short_all": "40"},
        ]
        c = W.compact("L", rows)["102741"]
        self.assertEqual(c["d"], ["2026-10-27", "2026-11-03"])
        self.assertEqual(c["oi"], [900, 1000])
        self.assertEqual(c["net"]["noncomm"], [250, 400])
        self.assertEqual(c["net"]["comm"], [-250, -400])
        self.assertEqual(c["net"]["nonrept"], [20, None])          # missing short → None, never 0


class MappingTest(unittest.TestCase):
    def test_groups_per_report(self):
        self.assertEqual(W.resolve("SPEC", "com")[:2], ("D", "m_money"))
        self.assertEqual(W.resolve("SPEC", "fin")[:2], ("T", "lev_money"))
        self.assertEqual(W.resolve("HEDGE", "com")[:2], ("D", "prod_merc"))
        self.assertEqual(W.resolve("HEDGE", "fin")[:2], ("T", "dealer"))
        self.assertEqual(W.resolve("AM", "fin")[:2], ("T", "asset_mgr"))
        rep, stem, why = W.resolve("AM", "com")
        self.assertIsNone(rep)
        self.assertEqual(why["code"], "no_class")

    def test_explicit_classes(self):
        for kind in ("com", "fin"):
            self.assertEqual(W.resolve("NONCOMM", kind)[:2], ("L", "noncomm"))
            self.assertEqual(W.resolve("COMM", kind)[:2], ("L", "comm"))
        self.assertEqual(W.resolve("MM", "fin")[2]["code"], "no_report")
        self.assertEqual(W.resolve("LEV", "com")[2]["code"], "no_report")
        self.assertEqual(W.resolve("OTHER", "com")[:2], ("D", "other_rept"))
        self.assertEqual(W.resolve("OTHER", "fin")[:2], ("T", "other_rept"))

    def test_mapping_table(self):
        m = {r["group"]: r for r in W.mapping()}
        self.assertEqual(m["SPEC"]["L"]["stem"], "noncomm")
        self.assertEqual(m["SPEC"]["D"]["stem"], "m_money")
        self.assertIsNone(m["AM"]["D"])
        self.assertIsNone(m["AM"]["L"])
        self.assertEqual(m["HEDGE"]["T"]["en"], "Dealer/intermediary")

    def test_universe(self):
        codes = [u[1] for u in W.UNIVERSE]
        self.assertEqual(len(codes), len(set(codes)))
        self.assertEqual(len(W.BY_ID), len(W.UNIVERSE))
        for u in W.UNIVERSE:
            self.assertRegex(u[1], r"^[A-Z0-9]{6}$")
            self.assertIn(u[2], ("com", "fin"))
            self.assertIn(u[3], W.SECTOR_NAME)


class CalendarTest(unittest.TestCase):
    def test_federal_holidays(self):
        h = W.federal_holidays(2026)
        self.assertIn(date(2026, 10, 12), h)   # Columbus Day
        self.assertIn(date(2026, 11, 11), h)   # Veterans Day (Wednesday)
        self.assertIn(date(2026, 11, 26), h)   # Thanksgiving
        self.assertIn(date(2026, 7, 3), h)     # July 4 on a Saturday → Friday
        self.assertIn(date(2021, 12, 31), W.federal_holidays(2021))  # New Year 2022 on a Saturday

    def test_release_dates(self):
        self.assertEqual(W.release_date(date(2026, 11, 3)), date(2026, 11, 6))    # plain week: Friday
        self.assertEqual(W.release_date(date(2026, 11, 10)), date(2026, 11, 16))  # Veterans Day week: Monday
        self.assertEqual(W.release_date(date(2026, 11, 24)), date(2026, 11, 30))  # Thanksgiving week
        self.assertEqual(W.release_date(date(2026, 1, 13)), date(2026, 1, 16))
        self.assertEqual(W.release_date(date(2026, 1, 20)), date(2026, 1, 23))    # MLK Monday Jan 19: Friday
        self.assertEqual(W.release_date(date(2026, 2, 17)), date(2026, 2, 20))    # Presidents' Day: Friday
        self.assertEqual(W.release_date(date(2026, 5, 26)), date(2026, 5, 29))    # Memorial Day: Friday
        self.assertEqual(W.release_date(date(2026, 9, 8)), date(2026, 9, 11))     # Labor Day: Friday
        self.assertEqual(W.release_date(date(2026, 10, 13)), date(2026, 10, 16))  # Columbus Day: Friday
        self.assertEqual(W.release_date(date(2025, 12, 30)), date(2026, 1, 5))    # New Year's Day on Thursday
        self.assertEqual(W.release_date(date(2026, 6, 16)), date(2026, 6, 22))    # Juneteenth on Friday
        self.assertEqual(W.release_date(date(2026, 6, 30)), date(2026, 7, 6))     # July 4 observed Friday Jul 3
        self.assertEqual(W.release_date(date(2026, 12, 22)), date(2026, 12, 28))  # Christmas on Friday
        # a holiday Tuesday dates the report on the Monday: the release stays that week's Friday
        self.assertEqual(W.release_date(date(2023, 7, 3)), date(2023, 7, 7))

    def test_release_schedule_2026(self):
        # the CFTC's published 2026 release schedule (cftc.gov, Commitments of Traders → Release Schedule);
        # the delayed dates are Jan 05, Jun 22, Jul 06, Nov 16, Nov 30 and Dec 28
        published = {1: (5, 9, 16, 23, 30), 2: (6, 13, 20, 27), 3: (6, 13, 20, 27), 4: (3, 10, 17, 24),
                     5: (1, 8, 15, 22, 29), 6: (5, 12, 22, 26), 7: (6, 10, 17, 24, 31), 8: (7, 14, 21, 28),
                     9: (4, 11, 18, 25), 10: (2, 9, 16, 23, 30), 11: (6, 16, 20, 30), 12: (4, 11, 18, 28)}
        expected = [date(2026, m, d) for m, ds in published.items() for d in ds]
        tuesdays = [date(2025, 12, 30) + timedelta(days=7 * i) for i in range(len(expected))]
        self.assertEqual([W.release_date(t) for t in tuesdays], expected)

    def test_due(self):
        utc = timezone.utc
        self.assertEqual(W.due_as_of(datetime(2026, 11, 10, 12, tzinfo=utc)), date(2026, 11, 3))
        self.assertEqual(W.due_as_of(datetime(2026, 11, 6, 20, 0, tzinfo=utc)), date(2026, 10, 27))  # 15:00 ET
        self.assertEqual(W.due_as_of(datetime(2026, 11, 6, 20, 31, tzinfo=utc)), date(2026, 11, 3))  # 15:31 ET
        self.assertEqual(W.due_as_of(datetime(2026, 11, 13, 21, tzinfo=utc)), date(2026, 11, 3))     # holiday week
        self.assertEqual(W.due_as_of(datetime(2026, 11, 16, 21, tzinfo=utc)), date(2026, 11, 10))

    def test_freshness(self):
        now = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
        f = W.freshness("2026-11-03", now)
        self.assertFalse(f["stale"])
        self.assertEqual(f["released"], "2026-11-06")
        self.assertEqual(f["weeks_behind"], 0)
        self.assertEqual(f["next_as_of"], "2026-11-10")
        self.assertEqual(f["next_release"], "2026-11-16")
        f = W.freshness("2026-10-20", now)
        self.assertTrue(f["stale"])
        self.assertEqual(f["weeks_behind"], 2)
        # just after the release time the grace keeps the previous week fresh
        f = W.freshness("2026-10-27", datetime(2026, 11, 6, 21, tzinfo=timezone.utc))
        self.assertFalse(f["stale"])
        self.assertTrue(W.freshness(None, now)["stale"])

    def test_freshness_monday_holiday_week(self):
        # MLK week: the Jan 20 report comes out Friday Jan 23, so on Sunday Jan 25 the Jan 13 data is a week late
        f = W.freshness("2026-01-13", datetime(2026, 1, 25, 15, tzinfo=timezone.utc))
        self.assertTrue(f["stale"])
        self.assertEqual(f["weeks_behind"], 1)
        self.assertEqual(f["next_as_of"], "2026-01-27")
        self.assertEqual(f["next_release"], "2026-01-30")
        f = W.freshness("2026-01-20", datetime(2026, 1, 25, 15, tzinfo=timezone.utc))
        self.assertFalse(f["stale"])
        self.assertEqual(f["released"], "2026-01-23")
        self.assertFalse(f["holiday_week"])
        self.assertEqual(W.due_as_of(datetime(2026, 1, 23, 21, tzinfo=timezone.utc)), date(2026, 1, 20))  # 16:00 ET

    def test_monday_as_of_is_current(self):
        # July 4 2023 was a Tuesday: the report is dated Monday Jul 3 and is that week's report, not a week late
        f = W.freshness("2023-07-03", datetime(2023, 7, 11, 12, tzinfo=timezone.utc))
        self.assertFalse(f["stale"])
        self.assertEqual(f["weeks_behind"], 0)


class LoadRefreshTest(unittest.TestCase):
    def test_retry_only_when_a_report_is_due(self):
        now = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)   # due: 2026-11-03
        calls = []

        def fake(data):
            def cached(key, ttl, fetch):
                calls.append(ttl)
                return data, "x", False
            return cached

        with mock.patch.object(W, "cached", fake({"last": "2026-11-03"})):
            W.load("L", ("102741",), 5, "k", now)
        self.assertEqual(calls, [W.MAX_TTL])
        calls.clear()
        with mock.patch.object(W, "cached", fake({"last": "2026-10-27"})):
            W.load("L", ("102741",), 5, "k", now)
        self.assertEqual(calls, [W.MAX_TTL, W.RETRY_TTL])
        calls.clear()
        with mock.patch.object(W, "cached", fake({"last": "2026-08-25"})):   # an outage: slower retries
            W.load("L", ("102741",), 5, "k", now)
        self.assertEqual(calls, [W.MAX_TTL, W.LONG_LATE_TTL])
        calls.clear()
        with mock.patch.object(W, "cached", fake({"last": None})):           # nothing cached for these codes
            W.load("L", ("102741",), 5, "k", now)
        self.assertEqual(calls, [W.MAX_TTL, W.RETRY_TTL])

    def test_monday_dated_report_is_not_retried(self):
        # a holiday Tuesday dates the report on the Monday (2023-07-03): that is the due week, no hourly re-fetch
        calls = []

        def cached(key, ttl, fetch):
            calls.append(ttl)
            return {"last": "2023-07-03"}, "x", False
        with mock.patch.object(W, "cached", cached):
            W.load("L", ("102741",), 5, "k", datetime(2023, 7, 11, 12, tzinfo=timezone.utc))
        self.assertEqual(calls, [W.MAX_TTL])

    def test_non_json_body_serves_the_old_copy(self):
        def bad(ds, **params):
            raise json.JSONDecodeError("Expecting value", "<html>maintenance</html>", 0)
        with mock.patch.object(W.cftc, "_query", bad):
            with self.assertRaises(SourceError):
                W._fetch("L", ("102741",), 5)
        with mock.patch.object(W.cftc, "_query", lambda ds, **params: (_ for _ in ()).throw(UnicodeDecodeError(
                "utf-8", b"\xff", 0, 1, "invalid start byte"))):
            with self.assertRaises(SourceError):
                W._fetch("L", ("102741",), 5)
        # through the kv cache: an expired copy is served marked stale instead of failing the report
        key = "cftc:screen:test:nonjson"
        good = {"years": 5, "codes": {}, "names": {}, "last": "2026-11-03", "requested": ["102741"]}
        kvcache.cached(key, 3600, lambda: good)
        with mock.patch.object(W.cftc, "_query", bad):
            data, _, stale = kvcache.cached(key, 0, lambda: W._fetch("L", ("102741",), 5))
        self.assertTrue(stale)
        self.assertEqual(data["last"], "2026-11-03")

    def test_fetch_refuses_odd_codes(self):
        with self.assertRaises(LookupError):
            W._fetch("L", ("102741') OR (1=1",), 5)

    def test_fetch_batches_one_query(self):
        seen = []

        def q(ds, **params):
            seen.append((ds, params))
            return []
        with mock.patch.object(W.cftc, "_query", q):
            out = W._fetch("D", ("088691", "067651"), 5)
        self.assertEqual(len(seen), 1)
        self.assertIn("cftc_contract_market_code in('088691','067651')", seen[0][1]["$where"])
        self.assertEqual(out["codes"], {})
        self.assertIsNone(out["last"])


def synthetic_datasets(n=160, last="2026-11-03"):
    """BRL (fin) and gold (com) with data; every other universe contract absent."""
    d0 = date.fromisoformat(last) - timedelta(days=7 * (n - 1))
    ds = [(d0 + timedelta(days=7 * i)).isoformat() for i in range(n)]
    up = list(range(n))
    down = [-x for x in up]
    oi = [10_000] * n
    L = {"last": last, "names": {"102741": "BRAZILIAN REAL - CHICAGO MERCANTILE EXCHANGE"},
         "codes": {"102741": entry(ds, {"noncomm": up, "comm": down, "nonrept": [0] * n}, oi),
                   "088691": entry(ds, {"noncomm": down, "comm": up, "nonrept": [0] * n}, oi)}}
    D = {"last": last, "names": {}, "codes": {"088691": entry(ds, {"prod_merc": up, "swap": up, "m_money": [50] * n,
                                                                 "other_rept": up}, oi)}}
    T = {"last": last, "names": {}, "codes": {"102741": entry(ds, {"dealer": down, "asset_mgr": up, "lev_money": up,
                                                                 "other_rept": up}, oi)}}
    return {"L": L, "D": D, "T": T}


class ScreenTest(unittest.TestCase):
    def setUp(self):
        self.data = synthetic_datasets()
        self.now = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)

    def run_screen(self, q, fail=()):
        def fetch(rep, codes, years):
            if rep in fail:
                raise SourceError("CFTC", "HTTP 503")
            return self.data[rep]
        with mock.patch.object(W, "cached", passthrough), mock.patch.object(W, "_fetch", fetch):
            return W.screen(q, self.now)

    def test_ranking(self):
        out = self.run_screen({"cls": "SPEC", "window": "3Y"})
        rows = {r["id"]: r for r in out["rows"]}
        self.assertEqual(len(out["rows"]), len(W.UNIVERSE))
        brl, gold = rows["BRL"], rows["GOLD"]
        self.assertEqual((brl["report"], gold["report"]), ("T", "D"))
        self.assertAlmostEqual(brl["pctile"], 100 * 156.5 / 157)  # leveraged funds at a 3Y high (157 weeks)
        self.assertEqual(brl["extreme"], "high")
        self.assertIsNone(gold["index"])                          # flat managed money → no index,
        self.assertIsNone(gold["pctile"])                         # no percentile
        self.assertIsNone(gold["extreme"])                        # and never flagged as an extreme
        self.assertEqual(out["rows"][0]["id"], "BRL")             # most extreme first
        self.assertEqual(brl["compare"]["HEDGE"]["extreme"], "low")
        self.assertIsNone(gold["compare"]["AM"])                  # no asset managers in the disaggregated report
        self.assertEqual(brl["cftc_name"], "BRAZILIAN REAL - CHICAGO MERCANTILE EXCHANGE")
        self.assertEqual(len(brl["spark"]), W.SPARK_WEEKS)
        # contracts without data: null, not zero
        wti = rows["WTI"]
        for k in ("net", "net_pct_oi", "chg_net", "pctile", "index"):
            self.assertIsNone(wti[k], k)
        self.assertEqual(wti["spark"], [])
        self.assertTrue(wti["partial"])
        self.assertEqual(out["summary"]["with_data"], 2)
        self.assertEqual((out["summary"]["high"], out["summary"]["low"]), (1, 0))  # BRL only, not the flat gold
        self.assertFalse(out["report"]["stale"])
        self.assertEqual(out["report"]["as_of"], "2026-11-03")
        self.assertEqual(out["report"]["released"], "2026-11-06")
        self.assertEqual(out["source"], "CFTC")
        self.assertTrue(out["method"]["pt"] and out["method"]["en"])

    def test_report_failure_isolated(self):
        out = self.run_screen({"cls": "SPEC"}, fail=("T",))
        rows = {r["id"]: r for r in out["rows"]}
        self.assertIsNone(rows["BRL"]["pctile"])
        self.assertEqual(rows["BRL"]["notes"][0]["code"], "report_error")
        self.assertIsNotNone(rows["GOLD"]["net"])
        self.assertEqual(out["errors"][0]["report"], "T")
        with self.assertRaises(SourceError):
            self.run_screen({"cls": "SPEC"}, fail=("L", "D", "T"))

    def test_legacy_class_for_all(self):
        out = self.run_screen({"cls": "NONCOMM", "window": "1Y", "lo": "10", "hi": "90", "rank": "index"})
        rows = {r["id"]: r for r in out["rows"]}
        self.assertEqual(rows["GOLD"]["report"], "L")
        self.assertEqual(rows["GOLD"]["extreme"], "low")
        self.assertEqual(out["params"]["lo"], 10.0)
        self.assertEqual(out["params"]["rank"], "index")

    def test_params(self):
        for bad in ({"window": "2Y"}, {"cls": "XYZ"}, {"lo": "60"}, {"hi": "40"}, {"rank": "foo"}, {"basis": "x"},
                    {"lo": "abc"}):
            with self.assertRaises(ValueError, msg=str(bad)):
                W._params(bad)
        p = W._params({})
        self.assertEqual((p["window"], p["cls"], p["lo"], p["hi"]), ("3Y", "SPEC", 15.0, 85.0))


class ContractTest(unittest.TestCase):
    def test_detail(self):
        data = synthetic_datasets(n=300)

        def fetch(rep, codes, years):
            self.assertEqual(codes, ("102741",))
            return data[rep]
        latest = {"code": "102741", "reports": {}}
        with mock.patch.object(W, "cached", passthrough), mock.patch.object(W, "_fetch", fetch), \
                mock.patch.object(W.cftc, "report", lambda code: latest):
            out = W.h_contract({"cls": "AM", "window": "3Y"}, "brl")
        self.assertEqual(out["code"], "102741")
        self.assertEqual(set(out["reports"]), {"L", "T"})          # a financial: no disaggregated query
        self.assertEqual(out["selected"], {"report": "T", "stem": "asset_mgr", "reason": None})
        t = out["reports"]["T"]["classes"]["asset_mgr"]
        self.assertEqual(len(t["rolling_pctile"]), 300)
        self.assertEqual(t["rolling_pctile"][-1], round(100 * 156.5 / 157, 2))
        self.assertAlmostEqual(t["rolling_pctile"][-1], t["stats"]["pctile"], places=2)
        self.assertIsNone(t["rolling_pctile"][0])
        self.assertEqual(len(t["rolling_partial"]), 300)
        self.assertTrue(t["rolling_partial"][W.MIN_OBS - 1])       # 26 weeks of a 3Y window: shown, partial
        self.assertFalse(t["rolling_partial"][-1])
        self.assertEqual(out["groups"]["SPEC"]["stem"], "lev_money")
        self.assertIs(out["latest"], latest)

    def test_unknown_code(self):
        with mock.patch.object(W, "cached", passthrough), \
                mock.patch.object(W, "_fetch", lambda rep, codes, years: {"last": None, "codes": {}, "names": {}}):
            with self.assertRaises(LookupError):
                W.contract("999999", {})
        with self.assertRaises(LookupError):
            W.contract("x", {})


if __name__ == "__main__":
    unittest.main()
