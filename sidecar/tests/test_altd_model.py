"""ALTD model (altd_model.py, docs/altd.md sections 2 and 3): hand-computed cases for every function (pure, offline)."""

from _isolation import TMP as _TMP  # noqa: F401  (must stay the first import: pins temp state/data dirs)

import math
import random
import time
import unittest
from datetime import date, timedelta

from personalbb_worker import altd_model as m


def daily(start: str, end: str, value=1.0, skip=()) -> list[list]:
    """Daily points start..end (both included); value is a constant or a function of the date; days in skip are left
    out."""
    d, last, out = date.fromisoformat(start), date.fromisoformat(end), []
    while d <= last:
        if d.isoformat() not in skip:
            out.append([d.isoformat(), value(d) if callable(value) else value])
        d += timedelta(days=1)
    return out


def sundays(first: str, last: str, value=7.0) -> list[list]:
    d, end, out = date.fromisoformat(first), date.fromisoformat(last), []
    assert d.weekday() == 6
    while d <= end:
        out.append([d.isoformat(), value(d) if callable(value) else value])
        d += timedelta(days=7)
    return out


def weekday_pattern(d: date) -> float:
    """100 + 10 x weekday (Mon 0 .. Sun 6), 10 % higher in 2026: a day-of-week shape that only a 364-day lag cancels."""
    return (100.0 + 10.0 * d.weekday()) * (1.1 if d.year == 2026 else 1.0)


class SeriesModelTest(unittest.TestCase):
    def test_month_end(self):
        self.assertEqual(m.month_end("2026-02"), "2026-02-28")
        self.assertEqual(m.month_end("2024-02"), "2024-02-29")
        self.assertEqual(m.month_end("2026-12"), "2026-12-31")
        self.assertEqual(m.month_end("2026-04-15"), "2026-04-30")
        for bad in ("2026-13", "2026-2", "abc", "", None, "2026-02-31"):
            with self.assertRaises(ValueError, msg=bad):
                m.month_end(bad)

    def test_daily_expand_spreads_flows_and_repeats_levels(self):
        week = m.daily_expand([["2026-01-04", 7.0]], "W", "flow")           # Sunday: Mon 2025-12-29 .. Sun 2026-01-04
        self.assertEqual(week, {(date(2025, 12, 29) + timedelta(days=i)).isoformat(): 1.0 for i in range(7)})
        feb = m.daily_expand([["2026-02-28", 5.0]], "M", "level")
        self.assertEqual(len(feb), 28)
        self.assertEqual(set(feb.values()), {5.0})
        self.assertEqual(min(feb), "2026-02-01")
        q1 = m.daily_expand([["2026-03-31", 90.0]], "Q", "flow")             # 31 + 28 + 31 days
        self.assertEqual((len(q1), min(q1), max(q1), set(q1.values())), (90, "2026-01-01", "2026-03-31", {1.0}))
        p = m.daily_expand([["2026-01-10", 10.0, "2026-01-01"]], "P", "flow")
        self.assertEqual((len(p), min(p), set(p.values())), (10, "2026-01-01", {1.0}))

    def test_month_points_dated_inside_the_month_read_as_that_month(self):
        end = m.daily_expand([["2026-02-28", 28.0]], "M", "flow")
        self.assertEqual(m.daily_expand([["2026-02-01", 28.0]], "M", "flow"), end)    # FRED / SGS style
        self.assertEqual(m.daily_expand([["2026-02", 28.0]], "M", "flow"), end)
        self.assertEqual(m.daily_expand([["2026-02-15", 90.0]], "Q", "flow"),
                         m.daily_expand([["2026-03-31", 90.0]], "Q", "flow"))

    def test_missing_values_cover_nothing_and_overlaps_go_to_the_later_point(self):
        self.assertEqual(m.daily_expand([["2026-01-01", None], ["2026-01-02", 3.0], ["2026-01-03", float("nan")]],
                                        "D", "flow"), {"2026-01-02": 3.0})
        got = m.daily_expand([["2026-01-07", 7.0], ["2026-01-10", 14.0]], "W", "flow")   # Jan 1-7 and Jan 4-10
        self.assertEqual([got[f"2026-01-{d:02d}"] for d in range(1, 11)], [1.0] * 3 + [2.0] * 7)

    def test_bad_input(self):
        for args in (([["2026-01-01", 1.0]], "X", "flow"), ([["2026-01-01", 1.0]], "D", "volume"),
                     ([["2026-01-10", 1.0]], "P", "flow"), ([["2026-01-10", 1.0, "2026-01-11"]], "P", "flow"),
                     ([["2026-13-01", 1.0]], "D", "flow"), ([["2026-01-01"]], "D", "flow"),
                     ([["2026-01-01", "abc"]], "D", "flow"), ([["2026-01-01", 1.0, "0001-01-01"]], "P", "flow")):
            with self.assertRaises(ValueError, msg=repr(args)):
                m.daily_expand(*args)
        self.assertEqual(m.daily_expand([], "D", "flow"), {})


class PeriodValueTest(unittest.TestCase):
    def test_month_with_partial_coverage(self):
        pts = daily("2026-01-01", "2026-01-20")
        self.assertEqual(m.period_value(pts, "D", "flow", "2026-01-01", "2026-01-31"),
                         {"value": 20.0, "coverage": 20 / 31, "days": 20, "through": "2026-01-20"})  # never scaled up
        lvl = daily("2026-01-01", "2026-01-20", lambda d: float(d.day))
        out = m.period_value(lvl, "D", "level", "2026-01-01", "2026-01-31")
        self.assertAlmostEqual(out["value"], 10.5)                                      # mean of 1..20
        self.assertEqual((out["days"], out["through"]), (20, "2026-01-20"))

    def test_gap_and_empty_window(self):
        pts = daily("2026-01-01", "2026-01-10") + daily("2026-01-21", "2026-01-31")
        self.assertEqual(m.period_value(pts, "D", "flow", "2026-01-01", "2026-01-31"),
                         {"value": 21.0, "coverage": 21 / 31, "days": 21, "through": "2026-01-31"})
        self.assertEqual(m.period_value(pts, "D", "flow", "2026-01-12", "2026-01-18"),
                         {"value": None, "coverage": 0.0, "days": 0, "through": None})
        self.assertEqual(m.period_value([], "D", "flow", "2026-01-12", "2026-01-18")["value"], None)

    def test_weekly_flow_point_across_a_month_end(self):
        pts = [["2026-02-01", 7.0]]                                       # Mon 2026-01-26 .. Sun 2026-02-01
        jan = m.period_value(pts, "W", "flow", "2026-01-01", "2026-01-31")
        feb = m.period_value(pts, "W", "flow", "2026-02-01", "2026-02-28")
        self.assertEqual((jan["value"], jan["days"], jan["through"]), (6.0, 6, "2026-01-31"))
        self.assertEqual((feb["value"], feb["days"], feb["through"]), (1.0, 1, "2026-02-01"))
        self.assertAlmostEqual(jan["coverage"], 6 / 31)

    def test_bad_window(self):
        with self.assertRaises(ValueError):
            m.period_value([], "D", "flow", "2026-02-01", "2026-01-01")


class AlignTest(unittest.TestCase):
    def test_98_day_quarter_of_a_53_week_year(self):
        pts = sundays("2025-06-01", "2025-12-28")                          # 7.0 a week = 1.0 a day
        periods = [{"label": "2025 Q4", "fy": 2025, "fq": 4, "start": "2025-06-30", "end": "2025-10-05"},  # 14 weeks
                   {"label": "2026 Q1", "fy": 2026, "fq": 1, "start": "2025-10-06", "end": "2026-01-04"}]  # 13 weeks
        out = m.align(pts, "W", "flow", periods)
        self.assertEqual(out[0], {"label": "2025 Q4", "start": "2025-06-30", "end": "2025-10-05", "value": 98.0,
                                  "coverage": 1.0, "through": "2025-10-05"})
        self.assertEqual(out[1], {"label": "2026 Q1", "start": "2025-10-06", "end": "2026-01-04", "value": 84.0,
                                  "coverage": 84 / 91, "through": "2025-12-28"})   # open quarter: 12 of 13 weeks

    def test_levels_are_day_weighted(self):
        pts = [["2026-01-31", 1.0], ["2026-02-28", 2.0]]
        out = m.align(pts, "M", "level", [{"label": "x", "start": "2026-01-01", "end": "2026-02-28"}])
        self.assertAlmostEqual(out[0]["value"], (31 * 1.0 + 28 * 2.0) / 59)              # not the plain mean 1.5
        self.assertEqual(out[0]["coverage"], 1.0)

    def test_bad_period(self):
        with self.assertRaises(ValueError):
            m.align([], "D", "flow", [{"label": "x", "end": "2026-01-31"}])
        self.assertEqual(m.align([], "D", "flow", []), [])


class YoyTest(unittest.TestCase):
    def test_by_index(self):
        out = m.yoy([100, 110, 121, None, 0, 5], 1)
        self.assertIsNone(out[0])
        self.assertAlmostEqual(out[1], 0.1)
        self.assertAlmostEqual(out[2], 0.1)
        self.assertEqual(out[3:], [None, None, None])                    # missing, missing base, zero base
        self.assertEqual(m.yoy([1.0, 2.0, 3.0, 4.0, 6.0], 4, "level")[4], 5.0)

    def test_rank_is_inverted(self):
        self.assertEqual(m.yoy([10, 8], 1, "rank"), [None, 0.25])          # rank 10 -> 8 is a gain in popularity
        self.assertAlmostEqual(m.yoy([8, 10], 1, "rank")[1], -0.2)

    def test_growth_passes_through(self):
        self.assertEqual(m.yoy([0.05, -0.02, None, float("nan")], 4, "growth"), [0.05, -0.02, None, None])

    def test_bad_input(self):
        for lag, kind in ((0, "flow"), (1.5, "flow"), ("x", "flow"), (1, "volume")):
            with self.assertRaises(ValueError):
                m.yoy([1, 2], lag, kind)
        self.assertEqual(m.yoy([1, 2], "1"), [None, 1.0])                  # a query-string lag


class YoyPointsTest(unittest.TestCase):
    def test_daily_is_weekday_aligned(self):
        pts = daily("2025-01-01", "2026-12-31", weekday_pattern)
        out = dict((d, g) for d, g in m.yoy_points(pts, "D", "flow", window_days=1))
        self.assertEqual(len(out), len(pts))
        self.assertIsNone(out["2025-06-01"])                               # no year before
        for d in ("2026-03-04", "2026-07-19", "2026-12-30"):
            self.assertAlmostEqual(out[d], 0.1, msg=d)                     # same weekday 364 days earlier
        week = dict((d, g) for d, g in m.yoy_points(pts, "D", "flow"))
        self.assertAlmostEqual(week["2026-03-04"], 0.1)

    def test_daily_needs_complete_flow_windows_and_half_level_windows(self):
        hole = "2025-03-05"                                                # = 2026-03-04 - 364 days
        pts = daily("2025-01-01", "2026-12-31", weekday_pattern, skip={hole})
        one = dict((d, g) for d, g in m.yoy_points(pts, "D", "flow", window_days=1))
        self.assertIsNone(one["2026-03-04"])
        self.assertAlmostEqual(one["2026-03-05"], 0.1)
        flow = dict((d, g) for d, g in m.yoy_points(pts, "D", "flow"))
        self.assertIsNone(flow["2026-03-06"])                              # prior window 2025-03-01..07 lacks a day
        self.assertAlmostEqual(flow["2026-03-11"], 0.1)                    # window clear of the hole again
        lvl = dict((d, g) for d, g in m.yoy_points(pts, "D", "level"))
        self.assertIsNotNone(lvl["2026-03-06"])                            # 6 of 7 days: enough for a mean
        sparse = daily("2025-03-01", "2025-03-07", 10.0, skip={"2025-03-01", "2025-03-03", "2025-03-05",
                                                               "2025-03-07"}) + daily("2026-02-28", "2026-03-06", 12.0)
        got = dict((d, g) for d, g in m.yoy_points(sparse, "D", "level"))
        self.assertIsNone(got["2026-03-06"])                               # prior window: 3 of 7 days
        sparse = [p for p in sparse if p[0] != "2026-02-28"] + [["2025-03-07", 10.0]]
        sparse.sort()
        got = dict((d, g) for d, g in m.yoy_points(sparse, "D", "level"))
        self.assertAlmostEqual(got["2026-03-06"], 0.2)                     # 4 of 7: at least half

    def test_weekly_monthly_quarterly(self):
        week = m.yoy_points([["2025-01-05", 100.0], ["2026-01-04", 120.0]], "W", "flow")
        self.assertEqual([r[0] for r in week], ["2025-01-05", "2026-01-04"])
        self.assertIsNone(week[0][1])
        self.assertAlmostEqual(week[1][1], 0.2)                            # the week's 7 days summed back
        rank = m.yoy_points([["2025-01-05", 10.0], ["2026-01-04", 8.0]], "W", "rank")
        self.assertEqual(rank[1][0], "2026-01-04")
        self.assertAlmostEqual(rank[1][1], 0.25)
        out = m.yoy_points([["2025-01-31", 100.0], ["2025-02-28", 50.0], ["2026-01-31", 110.0], ["2026-02-01", 60.0]],
                           "M", "flow")
        self.assertEqual([r[0] for r in out], ["2025-01-31", "2025-02-28", "2026-01-31", "2026-02-01"])  # dates kept
        self.assertEqual(out[:2], [["2025-01-31", None], ["2025-02-28", None]])
        self.assertAlmostEqual(out[2][1], 0.1)
        self.assertAlmostEqual(out[3][1], 0.2)
        q = m.yoy_points([["2025-03-31", 100.0], ["2025-06-30", 100.0], ["2025-09-30", 100.0], ["2025-12-31", 100.0],
                          ["2026-03-31", 105.0]], "Q", "level")
        self.assertEqual([r[1] is None for r in q], [True] * 4 + [False])
        self.assertAlmostEqual(q[4][1], 0.05)

    def test_weekly_points_dated_irregularly_meet_their_year_earlier_days(self):
        # All the Places store counts: one point per weekly run, dated by the run's finish, 0-2 days after the
        # Saturday it started, so a point dated exactly 364 days earlier is the exception; +5 % stores a year later
        rnd = random.Random(7)
        runs = [date(2024, 11, 30) + timedelta(weeks=k) for k in range(104)]
        pts = [[(d + timedelta(days=rnd.randint(0, 2))).isoformat(), 100.0 if k < 52 else 105.0]
               for k, d in enumerate(runs)]
        out = m.yoy_points(pts, "W", "stock")
        self.assertEqual([r[0] for r in out], [p[0] for p in pts])
        self.assertTrue(all(g is None for _, g in out[:52]))               # no year before
        for k in range(52, 103):            # (the last run's year-earlier days may reach into the +5 % year)
            self.assertAlmostEqual(out[k][1], 0.05, places=12, msg=pts[k][0])
        holey = pts[:10] + pts[12:]                                        # two base runs missing
        got = dict((dt, g) for dt, g in m.yoy_points(holey, "W", "stock"))
        self.assertEqual((got[pts[62][0]], got[pts[63][0]]), (None, None))  # under half of their days left
        self.assertAlmostEqual(got[pts[64][0]], 0.05, places=12)
        flow = m.yoy_points([["2025-01-05", 70.0], ["2025-01-14", 70.0], ["2026-01-12", 77.0]], "W", "flow")
        self.assertIsNone(flow[2][1])                                      # 2025-01-07 is not covered
        flow = m.yoy_points([["2025-01-05", 70.0], ["2025-01-13", 70.0], ["2026-01-12", 77.0]], "W", "flow")
        self.assertAlmostEqual(flow[2][1], 0.1)                            # 2025-01-07..13: the second week

    def test_explicit_periods(self):
        ly = ["2025-04-01", 91.0, "2025-01-01"]                            # 91 days at 1.0
        now = ["2026-03-31", 182.0, "2025-12-31"]                          # the same days 364 later, at 2.0
        out = m.yoy_points([ly, now], "P", "flow")
        self.assertEqual(out[0], ["2025-04-01", None, "2025-01-01"])
        self.assertEqual(out[1][0::2], ["2026-03-31", "2025-12-31"])
        self.assertAlmostEqual(out[1][1], 1.0)
        late = ["2026-04-07", 98.0, "2025-12-31"]                          # prior days run past the 2025 point
        self.assertIsNone(m.yoy_points([ly, late], "P", "flow")[1][1])

    def test_growth_passthrough(self):
        pts = [["2026-01-31", 0.05], ["2026-02-28", None]]
        self.assertEqual(m.yoy_points(pts, "M", "growth"), pts)
        self.assertEqual(m.yoy_points([["2026-01-10", 0.05, "2026-01-01"]], "P", "growth"),
                         [["2026-01-10", 0.05, "2026-01-01"]])


class ResampleTest(unittest.TestCase):
    def test_days_to_weeks_ending_sunday(self):
        pts = daily("2026-01-05", "2026-01-18")                            # Monday .. Sunday, two full weeks
        self.assertEqual(m.resample(pts, "D", "flow", "W"), [["2026-01-11", 7.0], ["2026-01-18", 7.0]])

    def test_min_coverage(self):
        pts = daily("2026-01-06", "2026-01-18")                            # the first week lacks its Monday
        self.assertEqual(m.resample(pts, "D", "flow", "W"), [["2026-01-18", 7.0]])           # 6/7 < 0.9
        self.assertEqual(m.resample(pts, "D", "flow", "W", min_coverage=0.8),
                         [["2026-01-11", 6.0], ["2026-01-18", 7.0]])                         # summed, not scaled up
        self.assertEqual(m.resample(daily("2026-01-01", "2026-02-26"), "D", "flow", "M"),
                         [["2026-01-31", 31.0], ["2026-02-28", 26.0]])                       # 26/28 >= 0.9
        self.assertEqual(m.resample(daily("2026-01-01", "2026-02-25"), "D", "flow", "M"),
                         [["2026-01-31", 31.0]])                                             # 25/28 < 0.9
        self.assertEqual(m.resample(daily("2026-04-01", "2026-04-27"), "D", "flow", "M"),
                         [["2026-04-30", 27.0]])                                             # exactly 0.9
        lvl = m.resample(daily("2026-01-01", "2026-01-31", lambda d: float(d.day)), "D", "level", "M")
        self.assertEqual(lvl, [["2026-01-31", 16.0]])

    def test_weeks_to_months_split_at_the_month_end(self):
        pts = sundays("2026-01-04", "2026-01-25") + [["2026-02-01", 14.0]]
        # January: Jan 1-4 of the first week (4.0), three full weeks (21.0), Jan 26-31 of the last week (6 x 2.0)
        self.assertEqual(m.resample(pts, "W", "flow", "M"), [["2026-01-31", 37.0]])

    def test_months_to_quarters(self):
        flows = [["2026-01-31", 31.0], ["2026-02-28", 28.0], ["2026-03-31", 31.0]]
        self.assertEqual(m.resample(flows, "M", "flow", "Q"), [["2026-03-31", 90.0]])
        levels = [["2026-01-31", 1.0], ["2026-02-28", 2.0], ["2026-03-31", 3.0]]
        out = m.resample(levels, "M", "level", "Q")
        self.assertEqual(out[0][0], "2026-03-31")
        self.assertAlmostEqual(out[0][1], (31 * 1 + 28 * 2 + 31 * 3) / 90)       # = 2.0, day-weighted
        self.assertEqual(m.resample(flows[:2], "M", "flow", "Q"), [])             # 59/90 days only

    def test_explicit_periods_and_identity(self):
        self.assertEqual(m.resample([["2026-02-14", 45.0, "2026-01-01"]], "P", "flow", "M"), [["2026-01-31", 31.0]])
        pts = [["2026-01-31", 1.0], ["2026-02-28", None]]
        same = m.resample(pts, "M", "flow", "M")
        self.assertEqual(same, pts)
        self.assertIsNot(same[0], pts[0])

    def test_bad_targets(self):
        for f, t in (("Q", "M"), ("W", "D"), ("M", "W"), ("D", "P"), ("P", "D")):
            with self.assertRaises(ValueError, msg=f"{f}->{t}"):
                m.resample([], f, "flow", t)
        with self.assertRaises(ValueError):
            m.resample([], "D", "flow", "W", min_coverage=1.5)


class RebaseTest(unittest.TestCase):
    def test_first_usable_value_is_the_base(self):
        pts = [["2026-01-31", None], ["2026-02-28", 0.0], ["2026-03-31", 50.0], ["2026-04-30", 75.0],
               ["2026-05-31", None]]
        self.assertEqual([v for _, v in m.rebase(pts)], [None, 0.0, 100.0, 150.0, None])
        self.assertEqual(m.rebase([["2026-01-10", 10.0, "2026-01-01"], ["2026-01-20", 5.0, "2026-01-11"]], 1.0),
                         [["2026-01-10", 1.0, "2026-01-01"], ["2026-01-20", 0.5, "2026-01-11"]])
        self.assertEqual(m.rebase([["2026-01-31", None]]), [["2026-01-31", None]])
        self.assertEqual(m.rebase([]), [])


class StatsTest(unittest.TestCase):
    def test_ols_and_pearson_by_hand(self):
        fit = m.ols([1, 2, 3], [1, 2, 2])
        self.assertEqual(set(fit), {"a", "b", "r2", "n", "se"})
        self.assertAlmostEqual(fit["a"], 2 / 3)
        self.assertAlmostEqual(fit["b"], 0.5)
        self.assertAlmostEqual(fit["r2"], 0.75)
        self.assertAlmostEqual(fit["se"], math.sqrt(1 / 6))                # residuals -1/6, 1/3, -1/6; n - 2 = 1
        self.assertEqual(fit["n"], 3)
        self.assertAlmostEqual(m.pearson([1, 2, 3], [1, 2, 2]), math.sqrt(3) / 2)
        self.assertEqual(m.ols([1, None, 2, 3], [1, 5, 2, 2]), fit)          # incomplete pairs are skipped
        line = m.ols([1, 2, 3, 4], [3, 5, 7, 9])
        self.assertAlmostEqual(line["a"], 1.0)
        self.assertAlmostEqual(line["b"], 2.0)
        self.assertAlmostEqual(line["r2"], 1.0)
        self.assertAlmostEqual(line["se"], 0.0)
        self.assertAlmostEqual(m.pearson([1, 2, 3], [3, 2, 1]), -1.0)

    def test_degenerate_inputs(self):
        self.assertIsNone(m.ols([1, 2], [1, 2]))                           # below 3 pairs
        self.assertIsNone(m.ols([0.1, 0.1, 0.1], [1, 2, 3]))               # constant x
        flat = m.ols([1, 2, 3], [0.1, 0.1, 0.1])
        self.assertIsNone(flat["r2"])
        self.assertAlmostEqual(flat["b"], 0.0)
        self.assertAlmostEqual(flat["a"], 0.1)
        self.assertIsNone(m.pearson([1, 2], [1, 2]))
        self.assertIsNone(m.pearson([1, 2, 3], [5, 5, 5]))
        with self.assertRaises(ValueError):
            m.pearson([1, 2, 3], [1, 2])

    def test_kpi_stats_by_hand(self):
        reported = [0.10, 0.12, 0.12, 0.08, None, 0.05]
        est = [0.09, 0.11, 0.13, 0.15, 0.06, 0.07]
        out = m.kpi_stats(reported, est)
        self.assertEqual(set(out), {"n", "corr", "r2", "mae", "rmse", "bias", "direction_hit", "n_direction"})
        self.assertEqual(out["n"], 5)
        self.assertAlmostEqual(out["bias"], 0.016)                         # errors -.01 -.01 +.01 +.07 +.02
        self.assertAlmostEqual(out["mae"], 0.024)
        self.assertAlmostEqual(out["rmse"], math.sqrt(0.00112))
        self.assertAlmostEqual(out["r2"], 2 / 11)                          # Sxy .0016, Sxx .00352, Syy .004
        self.assertAlmostEqual(out["corr"], math.sqrt(2 / 11))
        # steps: up/up hit, flat reported (tie), down/up miss, then 0.08->0.05 vs 0.15->0.07 across the gap: hit
        self.assertEqual(out["n_direction"], 3)
        self.assertAlmostEqual(out["direction_hit"], 2 / 3)

    def test_kpi_stats_estimate_ties_and_consensus(self):
        tie = m.kpi_stats([0.1, 0.2, 0.3], [0.1, 0.1, 0.2])                # a flat estimate step is a tie too
        self.assertEqual((tie["n_direction"], tie["direction_hit"]), (1, 1.0))
        reported = [0.10, 0.12, 0.12, 0.08, None, 0.05]
        est = [0.09, 0.11, 0.13, 0.15, 0.06, 0.07]
        cons = [0.085, None, 0.125, 0.10, 0.06, 0.05]
        out = m.kpi_stats(reported, est, cons)
        # all three at indices 0, 2, 3, 5: beat called and beat (hit), miss, miss; index 5 reported == consensus: tie
        self.assertEqual(out["consensus_n"], 4)
        self.assertAlmostEqual(out["consensus_hit"], 1 / 3)
        self.assertAlmostEqual(out["consensus_mae"], (0.015 + 0.005 + 0.02 + 0.0) / 4)
        self.assertEqual(out["n"], 5)                                      # the estimate statistics are unchanged

    def test_kpi_stats_missing_is_none_not_zero(self):
        out = m.kpi_stats([None, 0.1], [0.1, None], [0.1, 0.1])
        self.assertEqual(out, {"n": 0, "corr": None, "r2": None, "mae": None, "rmse": None, "bias": None,
                               "direction_hit": None, "n_direction": 0, "consensus_n": 0, "consensus_hit": None,
                               "consensus_mae": None, "est_mae_cons": None})
        two = m.kpi_stats([0.1, 0.2], [0.1, 0.3])
        self.assertIsNone(two["corr"])                                     # 2 pairs: no correlation
        self.assertEqual((two["n"], two["direction_hit"]), (2, 1.0))
        with self.assertRaises(ValueError):
            m.kpi_stats([0.1], [0.1, 0.2])


def relation(n: int = 24):
    """raw y/y between 0.2 and 0.4; reported = 0.02 + 0.8 * raw + 0.002 noise; the last quarter is not reported yet."""
    raw = [0.30 + 0.1 * math.sin(0.9 * i) for i in range(n)]
    reported = [0.02 + 0.8 * x + (0.002 if i % 2 else -0.002) for i, x in enumerate(raw)]
    reported[-1] = None
    return reported, raw


class AdjustTest(unittest.TestCase):
    def test_none(self):
        reported, raw = relation()
        out = m.adjust(reported, raw, "none")
        self.assertEqual(out, {"adj": raw, "method": ["none"] * len(raw), "params": [None] * len(raw)})

    def test_bias_uses_the_last_window_earlier_pairs(self):
        reported, raw = relation()
        out = m.adjust(reported, raw, "bias")
        self.assertEqual(out["method"][:4], ["none"] * 4)                  # fewer than min_n earlier pairs
        self.assertEqual(out["adj"][:4], raw[:4])
        diffs = [reported[i] - raw[i] for i in range(len(raw) - 1)]        # the last quarter is not reported
        self.assertEqual(out["method"][4], "bias")
        self.assertEqual(out["params"][4]["n"], 4)
        self.assertAlmostEqual(out["params"][4]["bias"], sum(diffs[:4]) / 4)
        self.assertAlmostEqual(out["adj"][10], raw[10] + sum(diffs[2:10]) / 8)
        self.assertEqual(out["params"][10]["n"], 8)
        self.assertEqual(set(out["method"][4:]), {"bias"})

    def test_ols_beats_bias_beats_raw_on_a_known_relation(self):
        reported, raw = relation()
        ols, bias = m.adjust(reported, raw, "ols"), m.adjust(reported, raw, "bias")
        self.assertEqual(ols["method"], ["none"] * 4 + ["bias"] * 4 + ["ols"] * 16)   # fallbacks, then the fit
        p = ols["params"][8]
        self.assertEqual(set(p), {"a", "b", "r2", "n"})
        ref = m.ols(raw[:8], reported[:8])                                 # the fit uses exactly the earlier pairs
        for key in ("a", "b", "r2"):
            self.assertAlmostEqual(p[key], ref[key], places=9)
        self.assertEqual(p["n"], 8)
        last = ols["params"][23]
        self.assertEqual(last["n"], 23)                                    # index 23 has no reported value itself
        self.assertAlmostEqual(last["a"], 0.02, delta=0.01)
        self.assertAlmostEqual(last["b"], 0.8, delta=0.05)

        def mae(est):
            return sum(abs(est[i] - reported[i]) for i in range(8, 23)) / 15
        self.assertLess(mae(ols["adj"]), mae(bias["adj"]))
        self.assertLess(mae(bias["adj"]), mae(raw))
        self.assertLess(mae(ols["adj"]), 0.005)
        self.assertEqual(m.adjust(reported, raw, "auto"), ols)             # b > 0 and a high R²: auto picks ols

    def test_auto_rejects_a_bad_fit(self):
        _, raw = relation()
        inverse = [0.05 - 0.8 * x + (0.002 if i % 2 else -0.002) for i, x in enumerate(raw)]
        auto = m.adjust(inverse, raw, "auto")
        self.assertEqual(set(auto["method"][8:]), {"bias"})                # b < 0
        self.assertEqual(set(m.adjust(inverse, raw, "ols")["method"][8:]), {"ols"})
        noise = [0.05 + 0.01 * math.cos(2.3 * i) for i in range(len(raw))]
        auto = m.adjust(noise, raw, "auto")
        for i in range(8, len(raw)):                                       # the rule, checked at every index
            fit = m.ols(raw[:i], noise[:i])
            good = fit["b"] > 0 and fit["r2"] >= 0.3
            self.assertEqual(auto["method"][i], "ols" if good else "bias", msg=i)
        flat = m.adjust([0.05] * len(raw), raw, "auto")
        self.assertEqual(set(flat["method"][8:]), {"bias"})                # constant reported: no R²
        self.assertEqual(m.adjust([0.05] * len(raw), raw, "ols")["params"][12]["a"], 0.05)

    def test_no_look_ahead(self):
        reported, raw = relation()
        base = m.adjust(reported, raw, "auto")
        changed = list(reported)
        changed[15] = 9.9
        out = m.adjust(changed, raw, "auto")
        self.assertEqual(out["adj"][:16], base["adj"][:16])                # estimates up to 15 never saw it
        self.assertEqual(out["params"][:16], base["params"][:16])
        self.assertNotEqual(out["adj"][16], base["adj"][16])
        raw2 = list(raw)
        raw2[20] = 0.9
        self.assertEqual(m.adjust(reported, raw2, "auto")["adj"][:20], base["adj"][:20])

    def test_missing_values_and_fallbacks(self):
        reported, raw = relation(12)
        raw[5], reported[2] = None, None
        out = m.adjust(reported, raw, "ols")
        self.assertEqual((out["adj"][5], out["method"][5], out["params"][5]), (None, "none", None))
        # pairs before index 6: 0, 1, 3, 4 -> bias with n=4; index 10: 8 earlier pairs (0, 1, 3, 4, 6..9) -> ols
        self.assertEqual((out["method"][6], out["params"][6]["n"]), ("bias", 4))
        self.assertEqual(out["method"][9], "bias")                        # 7 earlier pairs
        self.assertEqual((out["method"][10], out["params"][10]["n"]), ("ols", 8))
        self.assertEqual(out["params"][11]["n"], 9)
        strict = m.adjust(reported, raw, "ols", min_n=5)
        self.assertEqual(strict["method"][6], "none")                     # fewer than min_n pairs: raw
        self.assertEqual(strict["adj"][6], raw[6])
        win = m.adjust(reported, raw, "bias", window=2)
        self.assertEqual(win["params"][9]["n"], 2)
        for bad in ((reported[:-1], raw), (reported, raw, "magic"), (reported, raw, "bias", 0),
                    (reported, raw, "bias", 4, 0)):
            with self.assertRaises(ValueError):
                m.adjust(*bad)


class QtdTest(unittest.TestCase):
    PTS = daily("2025-01-01", "2026-11-30", weekday_pattern)

    def test_partial_quarter_with_the_364_day_lag(self):
        out = m.qtd(self.PTS, "D", "flow", "2026-10-01", "2026-12-31", "2026-11-15")
        self.assertEqual(set(out), {"value", "ly", "qtd_yoy", "coverage", "through", "cumulative"})
        self.assertEqual(out["through"], "2026-11-15")
        self.assertEqual(out["coverage"], 46 / 92)
        cur = [weekday_pattern(date(2026, 10, 1) + timedelta(days=i)) for i in range(46)]
        ly = [weekday_pattern(date(2025, 10, 2) + timedelta(days=i)) for i in range(46)]   # Oct 1 2026 - 364 days
        self.assertAlmostEqual(out["value"], sum(cur), places=6)
        self.assertAlmostEqual(out["ly"], sum(ly), places=6)
        self.assertAlmostEqual(out["qtd_yoy"], 0.1)
        cum = out["cumulative"]
        self.assertEqual((cum["dates"][0], cum["dates"][-1], len(cum["dates"]), len(cum["yoy"])),
                         ("2026-10-01", "2026-11-15", 46, 46))
        for g in cum["yoy"]:
            self.assertAlmostEqual(g, 0.1)
        cal = m.qtd(self.PTS, "D", "flow", "2026-10-01", "2026-12-31", "2026-11-15", lag_days=365)
        self.assertAlmostEqual(cal["cumulative"]["yoy"][0], 1.1 * 130 / 120 - 1)   # Thursday vs Wednesday

    def test_through_follows_the_data_and_asof(self):
        pts = [p for p in self.PTS if p[0] <= "2026-11-10"]
        out = m.qtd(pts, "D", "flow", "2026-10-01", "2026-12-31", "2026-11-15")
        self.assertEqual((out["through"], out["coverage"]), ("2026-11-10", 41 / 92))
        before = m.qtd(self.PTS, "D", "flow", "2026-10-01", "2026-12-31", "2026-09-30")
        self.assertEqual(before, {"value": None, "ly": None, "qtd_yoy": None, "coverage": 0.0, "through": None,
                                  "cumulative": {"dates": [], "yoy": []}})

    def test_points_ending_after_asof_are_not_known_yet(self):
        pts = [["2025-10-31", 100.0], ["2025-11-30", 100.0], ["2026-10-31", 110.0], ["2026-11-30", 120.0]]
        mid = m.qtd(pts, "M", "flow", "2026-10-01", "2026-12-31", "2026-11-20", lag_days=365)
        self.assertEqual(mid["through"], "2026-10-31")
        self.assertAlmostEqual(mid["value"], 110.0)                       # 110 / 31 a day, summed back (float)
        self.assertAlmostEqual(mid["qtd_yoy"], 0.1)
        end = m.qtd(pts, "M", "flow", "2026-10-01", "2026-12-31", "2026-11-30", lag_days=365)
        self.assertEqual(end["through"], "2026-11-30")
        self.assertAlmostEqual(end["value"], 230.0)
        self.assertAlmostEqual(end["qtd_yoy"], 230 / 200 - 1)

    def test_incomplete_last_year_gives_no_ratio(self):
        pts = [p for p in self.PTS if p[0] != "2025-10-20"]
        out = m.qtd(pts, "D", "flow", "2026-10-01", "2026-12-31", "2026-11-15")
        self.assertIsNone(out["qtd_yoy"])
        self.assertIsNotNone(out["ly"])                                    # the raw values are still reported
        cum = dict(zip(out["cumulative"]["dates"], out["cumulative"]["yoy"]))
        self.assertAlmostEqual(cum["2026-10-18"], 0.1)                     # 2026-10-19 - 364 = 2025-10-20
        self.assertIsNone(cum["2026-10-19"])

    def test_rank_level_and_growth_kinds(self):
        ranks = daily("2025-01-01", "2025-12-31", 10.0) + daily("2026-01-01", "2026-11-30", 8.0)
        out = m.qtd(ranks, "D", "rank", "2026-10-01", "2026-12-31", "2026-11-15")
        self.assertAlmostEqual(out["qtd_yoy"], 0.25)                       # rank 10 -> 8 is positive growth
        self.assertEqual((out["value"], out["ly"]), (8.0, 10.0))
        holes = {(date(2025, 10, 2) + timedelta(days=i)).isoformat() for i in range(0, 46, 3)}   # 16 of 46 gone
        lvl = m.qtd([p for p in ranks if p[0] not in holes], "D", "level", "2026-10-01", "2026-12-31", "2026-11-15")
        self.assertAlmostEqual(lvl["qtd_yoy"], -0.2)                       # level: a mean of the present days
        growth = daily("2026-01-01", "2026-11-30", 0.05)
        g = m.qtd(growth, "D", "growth", "2026-10-01", "2026-12-31", "2026-11-15")
        self.assertAlmostEqual(g["qtd_yoy"], 0.05)                         # already growth: never re-differenced
        self.assertIsNone(g["ly"])

    def test_bad_input(self):
        with self.assertRaises(ValueError):
            m.qtd([], "D", "flow", "2026-12-31", "2026-10-01", "2026-11-15")
        with self.assertRaises(ValueError):
            m.qtd([], "D", "flow", "2026-10-01", "2026-12-31", "2026-11-15", lag_days=0)


def month_ends(first: str, last: str, value) -> list[list]:
    """Monthly points first..last ("YYYY-MM"), dated on the month's last day; value is a function of the month."""
    y, mo = int(first[:4]), int(first[5:7])
    out = []
    while f"{y}-{mo:02d}" <= last:
        out.append([m.month_end(f"{y}-{mo:02d}"), value(mo)])
        y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
    return out


class SameDaysYoyTest(unittest.TestCase):
    def test_partly_covered_quarter_against_the_same_days(self):
        # a monthly flow panel with a seasonal September and zero growth; September 2026 not published yet
        season = {7: 100.0, 8: 100.0, 9: 130.0}
        pts = month_ends("2024-01", "2026-08", lambda mo: season.get(mo, 100.0))
        lag = 365                                                          # 2026-07-01 back to 2025-07-01
        out = m.same_days_yoy(pts, "M", "flow", "2026-07-01", "2026-09-30", lag)
        self.assertEqual((out["days"], out["through"]), (62, "2026-08-31"))
        self.assertAlmostEqual(out["coverage"], 62 / 92)
        self.assertAlmostEqual(out["value"], 200.0)                        # July + August 2026
        self.assertAlmostEqual(out["ly"], 200.0)                           # July + August 2025, not September
        self.assertAlmostEqual(out["yoy"], 0.0)
        qtd = m.qtd(pts, "M", "flow", "2026-07-01", "2026-09-30", "2026-09-30", lag_days=lag)
        self.assertAlmostEqual(out["yoy"], qtd["qtd_yoy"])                 # the open quarter's answer
        full = m.same_days_yoy(pts, "M", "flow", "2025-07-01", "2025-09-30", 365)
        self.assertEqual((full["days"], full["coverage"]), (92, 1.0))

    def test_only_days_covered_in_both_years_count(self):
        pts = daily("2025-01-01", "2025-03-31", 10.0, skip={"2025-02-02", "2025-02-03"}) + \
            daily("2026-01-01", "2026-03-20", 11.0)
        out = m.same_days_yoy(pts, "D", "flow", "2026-01-01", "2026-03-31")   # 364 days back: 2025-01-02 on
        # 2026-01-01..03-20 is 79 days; two of them (2026-02-01, 02-02) meet the 2025 gap
        self.assertEqual((out["days"], out["through"]), (77, "2026-03-20"))
        self.assertAlmostEqual(out["value"], 77 * 11.0)
        self.assertAlmostEqual(out["ly"], 77 * 10.0)
        self.assertAlmostEqual(out["yoy"], 0.1)
        self.assertAlmostEqual(out["coverage"], 77 / 90)

    def test_kinds(self):
        ranks = daily("2025-01-01", "2025-12-31", 10.0) + daily("2026-01-01", "2026-02-15", 8.0)
        r = m.same_days_yoy(ranks, "D", "rank", "2026-01-01", "2026-03-31")
        self.assertEqual((r["value"], r["ly"]), (8.0, 10.0))
        self.assertAlmostEqual(r["yoy"], 0.25)                             # a better rank is positive growth
        lvl = m.same_days_yoy(ranks, "D", "level", "2026-01-01", "2026-03-31")
        self.assertAlmostEqual(lvl["yoy"], -0.2)                           # level: a mean of the days counted
        growth = daily("2026-01-01", "2026-02-15", 0.05)
        g = m.same_days_yoy(growth, "D", "growth", "2026-01-01", "2026-03-31")
        self.assertEqual((g["days"], g["ly"]), (46, None))                 # already growth: no year-earlier side
        self.assertAlmostEqual(g["yoy"], 0.05)
        none = m.same_days_yoy(daily("2026-01-01", "2026-01-31"), "D", "flow", "2026-01-01", "2026-03-31")
        self.assertEqual(none, {"value": None, "ly": None, "yoy": None, "coverage": 0.0, "days": 0,
                                "through": None})
        self.assertEqual(m.same_days_yoy([], "D", "flow", "2026-01-01", "2026-03-31")["days"], 0)

    def test_bad_input(self):
        for args in (([], "D", "flow", "2026-03-31", "2026-01-01"), ([], "D", "volume", "2026-01-01", "2026-03-31"),
                     ([], "D", "flow", "2026-01-01", "2026-03-31", 0)):
            with self.assertRaises(ValueError, msg=repr(args)):
                m.same_days_yoy(*args)


class InflectionsTest(unittest.TestCase):
    def sine(self, n=48):
        dates = [f"{2022 + i // 12}-{i % 12 + 1:02d}" for i in range(n)]
        return dates, [math.sin(2 * math.pi * i / 12) for i in range(n)]

    def test_sine_wave(self):
        dates, vals = self.sine()
        out = m.inflections(dates, vals)
        self.assertEqual(set(out), {"smooth", "markers", "state", "slope", "z"})
        self.assertEqual(out["smooth"][:2], [None, None])
        self.assertAlmostEqual(out["smooth"][2], sum(vals[:3]) / 3)
        # trailing mean of 3 = sin(30 deg x (i - 1)) x (1 + 2 cos 30 deg) / 3: peaks at i = 4 + 12k, troughs at 10 + 12k
        amp = (1 + 2 * math.cos(math.pi / 6)) / 3
        idx = [4, 10, 16, 22, 28, 34, 40, 46]
        self.assertEqual([(mk["date"], mk["type"]) for mk in out["markers"]],
                         [(dates[i], "peak" if n % 2 == 0 else "trough") for n, i in enumerate(idx)])
        self.assertAlmostEqual(out["markers"][0]["value"], amp)
        self.assertAlmostEqual(out["markers"][1]["value"], -amp)
        self.assertAlmostEqual(out["slope"], amp * (math.sin(math.radians(300)) + 1))   # rising out of the trough
        self.assertEqual(out["state"], "accelerating")
        self.assertAlmostEqual(out["z"], -0.5 / math.sqrt(6 / 11))        # last 12 values: a full period, mean 0

    def test_trailing_smoothing_has_no_look_ahead(self):
        dates, vals = self.sine()
        base = m.inflections(dates, vals)["smooth"]
        vals[30] = 50.0
        changed = m.inflections(dates, vals)["smooth"]
        self.assertEqual(changed[:30], base[:30])
        self.assertNotEqual(changed[30], base[30])

    def test_swing_filter_drops_small_wiggles_and_plateaus_turn_at_their_first_day(self):
        vals = [0, 1, 2, 3, 4, 5, 4.9, 5.1, 6, 7, 6, 5, 4, 3, 2, 1]
        out = m.inflections([str(i) for i in range(len(vals))], vals, smooth=1)
        self.assertEqual([(mk["date"], mk["type"], mk["value"]) for mk in out["markers"]], [("9", "peak", 7.0)])
        self.assertEqual(out["state"], "decelerating")
        every = m.inflections([str(i) for i in range(len(vals))], vals, smooth=1, k=0)
        self.assertEqual([mk["date"] for mk in every["markers"]], ["5", "6", "9"])
        flat = m.inflections([str(i) for i in range(9)], [0, 1, 2, 2, 2, 1, 0, 1, 2], smooth=1)
        self.assertEqual([(mk["date"], mk["type"]) for mk in flat["markers"]], [("2", "peak"), ("6", "trough")])

    def test_dead_band_and_short_series(self):
        out = m.inflections([str(i) for i in range(9)], [0, 1, 0, 1, 0, 1, 0, 1, 1.001], smooth=1)
        self.assertAlmostEqual(out["slope"], 0.001)
        self.assertEqual(out["state"], "stable")                           # |slope| < 0.1 x sd of the slopes
        self.assertEqual(m.inflections([], []), {"smooth": [], "markers": [], "state": "stable", "slope": None,
                                                 "z": None})
        one = m.inflections(["a", "b", "c"], [0.1, 0.2, 0.3])
        self.assertEqual((one["slope"], one["state"], one["markers"]), (None, "stable", []))
        two = m.inflections(["a", "b"], [0.1, 0.3], smooth=1)
        self.assertEqual(two["state"], "accelerating")

    def test_z_needs_the_last_value_and_12_before_it(self):
        dates, vals = self.sine(13)
        self.assertIsNotNone(m.inflections(dates, vals)["z"])
        vals[5] = None
        self.assertIsNone(m.inflections(dates, vals)["z"])
        self.assertIsNone(m.inflections(dates, [0.1] * 12 + [0.2])["z"])   # constant history
        self.assertIsNone(m.inflections(dates, [0.1] * 12 + [None])["z"])

    def test_bad_input(self):
        for args in ((["a"], [1, 2]), (["a"], [1], 0), (["a"], [1], 3, -1)):
            with self.assertRaises(ValueError):
                m.inflections(*args)


class ChainCompositeTest(unittest.TestCase):
    def test_chain_growth(self):
        self.assertAlmostEqual(m.chain_growth(0.1, 0.2), 0.32)
        self.assertAlmostEqual(m.chain_growth([0.1, 0.2]), 0.32)
        self.assertAlmostEqual(m.chain_growth(-0.05), -0.05)
        self.assertIsNone(m.chain_growth(0.1, None))
        self.assertIsNone(m.chain_growth())

    def test_composite_reweights_available_parts(self):
        self.assertAlmostEqual(m.composite([(0.1, 1), (None, 1), (0.3, 3)]), 0.25)   # (0.1 + 0.9) / 4
        self.assertAlmostEqual(m.composite([(0.1, 0.5), (None, 0.5)]), 0.1)
        self.assertAlmostEqual(m.composite([(0.1, 0), (0.3, 2)]), 0.3)
        self.assertIsNone(m.composite([(None, 1), (0.2, 0)]))
        self.assertIsNone(m.composite([]))
        for bad in ([(0.1, -1)], [(0.1, None)], [(0.1,)]):
            with self.assertRaises(ValueError):
                m.composite(bad)


class PerformanceTest(unittest.TestCase):
    def test_ten_years_of_daily_data(self):
        pts = daily("2016-01-01", "2025-12-31", weekday_pattern)
        vals = [v for _, v in pts]
        quarters = [{"label": f"{y} Q{q}", "start": f"{y}-{3 * q - 2:02d}-01",
                     "end": m.month_end(f"{y}-{3 * q:02d}")} for y in range(2016, 2026) for q in range(1, 5)]
        calls = {
            "daily_expand": lambda: m.daily_expand(pts, "D", "flow"),
            "period_value": lambda: m.period_value(pts, "D", "flow", "2016-01-01", "2025-12-31"),
            "align": lambda: m.align(pts, "D", "flow", quarters),
            "yoy_points": lambda: m.yoy_points(pts, "D", "flow", 28),
            "resample_w": lambda: m.resample(pts, "D", "flow", "W"),
            "resample_q": lambda: m.resample(pts, "D", "level", "Q"),
            "qtd": lambda: m.qtd(pts, "D", "flow", "2025-10-01", "2025-12-31", "2025-12-31"),
            "inflections": lambda: m.inflections([p[0] for p in pts], vals, smooth=7),
            "kpi_stats": lambda: m.kpi_stats(vals, vals[::-1], vals),
            "adjust": lambda: m.adjust(vals, vals[::-1], "auto"),
            "rebase": lambda: m.rebase(pts),
        }
        for name, call in calls.items():
            t0 = time.perf_counter()
            call()
            self.assertLess(time.perf_counter() - t0, 1.0, name)


if __name__ == "__main__":
    unittest.main()
