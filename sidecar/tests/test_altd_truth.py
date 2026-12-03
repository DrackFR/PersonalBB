"""ALTD truth (WP2): fiscal rules on real quarter ends (WING, SBUX, WMT, calendar; nearest-weekday year ends of
Cheesecake Factory and Home Depot, a changed calendar, rules typed by the user), XBRL quarters (Q4 = FY - 9M, the
WING FY2023 duplicate start, the 16-week quarters of Costco and Kroger), fiscal periods with 8-K report dates,
reported KPIs (cached per accession, manual rows win, also when dated a few days off the fiscal end), history-free
model calls, point-in-time consensus, TradingView period mapping, capture (same-day release, a failed write, the
user's own mappings kept out of the public caches, vendor periods of 12/12/12/16 and 16/12/12/12 calendars matched by
position) and manual entries (a failed write leaves no transaction open). Mocked sources, no network."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import sqlite3
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from personalbb_worker import ai_exposure, altd_entities, config, store
from personalbb_worker import altd_truth as T
from personalbb_worker.sources import edgar, kpi8k, tradingview_scanner, yahoo

TODAY = date(2026, 12, 3)

# real quarter ends from the SEC companyfacts of each company
WING_ENDS = ["2019-06-29", "2019-09-28", "2019-12-28", "2020-03-28", "2020-06-27", "2020-09-26", "2020-12-26",
             "2021-03-27", "2021-06-26", "2021-09-25", "2021-12-25", "2022-03-26", "2022-06-25", "2022-09-24",
             "2022-12-31", "2023-04-01", "2023-07-01", "2023-09-30", "2023-12-30", "2024-03-30", "2024-06-29",
             "2024-09-28", "2024-12-28", "2025-03-29", "2025-06-28", "2025-09-27", "2025-12-27", "2026-03-28",
             "2026-06-27", "2026-09-26"]
SBUX_ENDS = ["2019-06-30", "2019-09-29", "2019-12-29", "2020-03-29", "2020-06-28", "2020-09-27", "2020-12-27",
             "2021-03-28", "2021-06-27", "2021-10-03", "2022-01-02", "2022-04-03", "2022-07-03", "2022-10-02",
             "2023-01-01", "2023-04-02", "2023-07-02", "2023-10-01", "2023-12-31", "2024-03-31", "2024-06-30",
             "2024-09-29", "2024-12-29", "2025-03-30", "2025-06-29", "2025-09-28", "2025-12-28", "2026-03-29",
             "2026-06-28", "2026-09-27"]
WMT_ENDS = [f"{y}-{md}" for y in range(2022, 2027) for md in ("01-31", "04-30", "07-31", "10-31")]
NFLX_ENDS = [f"{y}-{md}" for y in range(2021, 2027) for md in ("03-31", "06-30", "09-30", "12-31")][:-1]
WING_FYS = [("2019-12-29", "2020-12-26"), ("2020-12-27", "2021-12-25"), ("2021-12-26", "2022-12-31"),
            ("2023-01-01", "2023-12-30"), ("2023-12-31", "2024-12-28"), ("2024-12-29", "2025-12-27")]


def plus(s: str, n: int) -> str:
    return (date.fromisoformat(s) + timedelta(days=n)).isoformat()


def fact(start, end, val, form, fy, fp, filed, n):
    return {"start": start, "end": end, "val": val, "form": form, "fy": fy, "fp": fp, "filed": filed,
            "accn": f"0000000002-{end[2:4]}-{n:06d}"}


def wing_gaap():
    """WING-like revenue facts on the real fiscal calendar: 10-Q quarters and nine months, 10-K years (no Q4 fact),
    the FY2023 duplicate with a start four days early, one restated quarter."""
    facts, values, n = [], {}, 0
    for s, e in WING_FYS + [("2025-12-28", None)]:
        qe = [x for x in WING_ENDS if s < x and (e is None or x <= e)]
        fy = int((e or "2026-12-26")[:4])
        starts = [s] + [plus(x, 1) for x in qe[:-1]]
        qv = []
        for k, (qs, q) in enumerate(zip(starts, qe)):
            n += 1
            v = 100_000_000.0 + 1_000_000.0 * n
            values[q] = v
            qv.append(v)
            if k < 3:
                facts.append(fact(qs, q, v, "10-Q", fy, f"Q{k + 1}", plus(q, 40), n))
        if len(qv) >= 3:
            facts.append(fact(s, qe[2], sum(qv[:3]), "10-Q", fy, "Q3", plus(qe[2], 40), 500 + n))
        if e:
            facts.append(fact(s, e, sum(qv), "10-K", fy, "FY", plus(e, 55), 900 + n))
    facts.append(fact("2022-12-27", "2023-12-30", 1.0, "10-K", 2023, "FY", "2024-02-20", 999))  # the trap
    first = values["2025-03-29"]
    values["2025-03-29"] = first + 500_000.0  # restated in the next year's 10-Q
    facts.append(fact("2024-12-29", "2025-03-29", values["2025-03-29"], "10-Q", 2026, "Q1", "2026-05-07", 998))
    return {"Revenues": {"units": {"USD": facts}}}, values, first


def wing_releases():
    return [{"accession": f"0000000001-{q[2:4]}-{i:06d}", "form": "8-K", "release": plus(q, 30), "time": "16:05",
             "timing": "amc"} for i, q in enumerate(WING_ENDS)]


# real fiscal years (start, end, fiscal year): Costco, Sunday nearest August 31, quarters of 12/12/12/16 weeks;
# Kroger, Saturday nearest January 31, 16/12/12/12; Home Depot, Sunday nearest January 31, 13 weeks each (2024 open)
COST_FYS = [("2019-09-02", "2020-08-30", 2020), ("2020-08-31", "2021-08-29", 2021), ("2021-08-30", "2022-08-28", 2022),
            ("2022-08-29", "2023-09-03", 2023), ("2023-09-04", "2024-09-01", 2024), ("2024-09-02", "2025-08-31", 2025),
            ("2025-09-01", "2026-08-30", 2026)]
KR_FYS = [("2020-02-02", "2021-01-30", 2020), ("2021-01-31", "2022-01-29", 2021), ("2022-01-30", "2023-01-28", 2022),
          ("2023-01-29", "2024-02-03", 2023), ("2024-02-04", "2025-02-01", 2024), ("2025-02-02", "2026-01-31", 2025)]
HD_FYS = [("2018-01-29", "2019-02-03", 2018), ("2019-02-04", "2020-02-02", 2019), ("2020-02-03", "2021-01-31", 2020),
          ("2021-02-01", "2022-01-30", 2021), ("2022-01-31", "2023-01-29", 2022), ("2023-01-30", "2024-01-28", 2023),
          ("2024-01-29", None, 2024)]


def weekly_gaap(years, weeks):
    """Revenue facts of a 52/53-week calendar with `weeks` per quarter: per fiscal year the 10-Q quarters Q1-Q3 (from
    Q2 on with the year to date) and the 10-K year, no Q4 fact (year - nine months); end None = the year in progress.
    Revenue = 1e8 a day."""
    facts, n = [], 0

    def add(start, end, form, fy, fp, lag):
        nonlocal n
        n += 1
        days = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
        facts.append(fact(start, end, 1e8 * days, form, fy, fp, plus(end, lag), n))

    for start, end, fy in years:
        q_start = start
        for k, w in enumerate(weeks[:3]):
            q_end = plus(q_start, 7 * w - 1)
            add(q_start, q_end, "10-Q", fy, f"Q{k + 1}", 35)
            if k:
                add(start, q_end, "10-Q", fy, f"Q{k + 1}", 35)
            q_start = plus(q_end, 1)
        if end:
            add(start, end, "10-K", fy, "FY", 40)
    return {"Revenues": {"units": {"USD": facts}}}


def vendor_company(years, weeks, today: date):
    """A 52/53-week company as SEC shows it on `today` (the re-review's v7_tv_gap.py): revenue facts filed 25 days
    after each quarter end (10-Q, with the year to date) and 50 days after the year end (10-K), item 2.02 releases 18
    days after every quarter end. -> (gaap, releases, every quarter end of `years`)."""
    facts, n, qends = [], 0, []

    def add(start, end, form, fy, fp, lag):
        nonlocal n
        if date.fromisoformat(end) + timedelta(days=lag) <= today:
            n += 1
            days = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
            facts.append(fact(start, end, 1e8 * days, form, fy, fp, plus(end, lag), n))

    for start, end, fy in years:
        q_start = start
        for k, w in enumerate(weeks[:3]):
            q_end = plus(q_start, 7 * w - 1)
            add(q_start, q_end, "10-Q", fy, f"Q{k + 1}", 25)
            if k:
                add(start, q_end, "10-Q", fy, f"Q{k + 1}", 25)
            qends.append(q_end)
            q_start = plus(q_end, 1)
        add(start, end, "10-K", fy, "FY", 50)
        qends.append(end)
    rels = [{"accession": f"0000000005-{q[2:4]}-{i:06d}", "form": "8-K", "release": plus(q, 18), "time": "16:15",
             "timing": "amc"} for i, q in enumerate(qends) if date.fromisoformat(plus(q, 18)) <= today]
    return {"Revenues": {"units": {"USD": facts}}}, rels, qends


def month_end_of(day: str) -> str:
    """The month end a vendor labels a quarter with (SBUX's quarter ending 2026-12-27 is 2026-12-31)."""
    d = date.fromisoformat(day)
    return T._month_end(d.year, d.month).isoformat()


class _Env(unittest.TestCase):
    """A WING-like company behind mocked SEC calls, today = 2026-12-03."""

    def setUp(self):
        T.reset_cache()
        conn = T._db()
        conn.execute("DELETE FROM altd_kpi")
        conn.execute("DELETE FROM altd_consensus")
        conn.execute("DELETE FROM kv WHERE k LIKE 'altd:kpi8k:%'")
        conn.commit()
        self.gaap, self.values, self.first = wing_gaap()
        self.release_calls = []
        patches = [
            mock.patch.object(T, "_today", return_value=TODAY),
            mock.patch.object(edgar, "lookup", return_value={"ticker": "WING", "cik": 1636222, "name": "Wingstop"}),
            mock.patch.object(edgar, "companyfacts",
                              return_value=({"facts": {"us-gaap": self.gaap}}, {"fetched_at": "2026-12-03T10:00:00+00:00"})),
            mock.patch.object(kpi8k, "releases", return_value=wing_releases()),
            mock.patch.object(kpi8k, "release_kpis", side_effect=self.fake_release),
            mock.patch("personalbb_worker.net.get_bytes", side_effect=AssertionError("no network in tests")),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(T.reset_cache)

    def fake_release(self, symbol, cik, accession):
        self.release_calls.append(accession)
        k = int(accession[-6:])
        return {"accession": accession, "doc_url": f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession}.htm",
                "extractor": "wing/1", "fixture": False, "note": None,
                "rows": [{"kpi": "sss_dom", "value": round(0.001 * k, 4), "unit": "pct", "extractor": "wing/1",
                          "sentence": f"Domestic same store sales increased {0.1 * k:.1f}%", "how": "prose"},
                         {"kpi": "units", "value": 2000.0 + 10 * k, "unit": "count", "extractor": "wing/1",
                          "sentence": "there were N Wingstop restaurants system-wide", "how": "prose"}]}


class FiscalHelpers(unittest.TestCase):
    def test_fiscal_quarters(self):
        q = T.fiscal_quarters(["2026-06-27", "2026-03-28", "2026-09-26"])
        self.assertEqual(q[0], {"start": "2025-12-28", "end": "2026-03-28", "days": 91, "approx_start": True})
        self.assertEqual(q[2], {"start": "2026-06-28", "end": "2026-09-26", "days": 91})

    def test_label(self):
        self.assertEqual(T.fiscal_label(2026, 3), "2026 Q3")
        with self.assertRaises(ValueError):
            T.fiscal_label(2026, 5)

    def test_infer_wing(self):
        rule = T.infer_fiscal_rule(WING_ENDS)
        self.assertEqual(rule, {"type": "last_weekday", "weekday": 5, "months": [3, 6, 9, 12], "weeks": [13, 13, 13, 13]})
        fy = ["2022-12-31", "2023-12-30", "2024-12-28", "2025-12-27"]
        self.assertEqual(T.infer_fiscal_rule(WING_ENDS[-16:], fy), rule)

    def test_infer_sbux(self):
        rule = T.infer_fiscal_rule(SBUX_ENDS)
        self.assertEqual(rule, {"type": "nearest_weekday", "weekday": 6, "months": [12, 3, 6, 9], "anchor_day": 30,
                                "weeks": [13, 13, 13, 13]})
        fy = ["2023-10-01", "2024-09-29", "2025-09-28", "2026-09-27"]
        self.assertEqual(T.infer_fiscal_rule(SBUX_ENDS[-16:], fy), rule)

    def test_infer_month_end_and_calendar(self):
        self.assertEqual(T.infer_fiscal_rule(WMT_ENDS), {"type": "month_end", "months": [1, 4, 7, 10]})
        self.assertEqual(T.infer_fiscal_rule(WMT_ENDS, ["2025-01-31", "2026-01-31"]),
                         {"type": "month_end", "months": [4, 7, 10, 1]})
        self.assertEqual(T.infer_fiscal_rule(NFLX_ENDS), {"type": "calendar"})
        self.assertEqual(T.infer_fiscal_rule(["2026-03-31", "2026-06-30"]), {"type": "calendar"})
        self.assertEqual(T.infer_fiscal_rule(["2026-03-17", "2026-06-11"]), {"type": "approx", "days": 91})
        with self.assertRaises(ValueError):
            T.infer_fiscal_rule([])

    def test_project_reproduces_known_ends(self):
        wing = T.infer_fiscal_rule(WING_ENDS)
        self.assertEqual(T.project_ends("2019-06-29", wing, len(WING_ENDS) - 1), WING_ENDS[1:])  # 53-week 2022 too
        self.assertEqual(T.project_ends("2026-09-26", wing, 5),
                         ["2026-12-26", "2027-03-27", "2027-06-26", "2027-09-25", "2027-12-25"])
        sbux = T.infer_fiscal_rule(SBUX_ENDS)
        self.assertEqual(T.project_ends("2019-06-30", sbux, len(SBUX_ENDS) - 1), SBUX_ENDS[1:])  # 53-week FY2021
        self.assertEqual(T.project_ends("2026-09-27", sbux, 4), ["2026-12-27", "2027-03-28", "2027-06-27", "2027-10-03"])
        wmt = {"type": "month_end", "months": [4, 7, 10, 1]}
        self.assertEqual(T.project_ends("2022-01-31", wmt, len(WMT_ENDS) - 1), WMT_ENDS[1:])
        self.assertEqual(T.project_ends("2026-10-31", wmt, 3), ["2027-01-31", "2027-04-30", "2027-07-31"])
        self.assertEqual(T.project_ends("2026-09-30", {"type": "calendar"}, 2), ["2026-12-31", "2027-03-31"])
        self.assertEqual(T.project_ends("2026-09-26", {"type": "approx", "days": 91}, 1), ["2026-12-26"])

    def test_rule_validation(self):
        for bad in ({"type": "weekly"}, {"type": "month_end", "months": [1, 2, 3, 4]},
                    {"type": "last_weekday", "weekday": 9, "months": [3, 6, 9, 12]},
                    {"type": "nearest_weekday", "weekday": 6, "months": [12, 3, 6, 9]},
                    {"type": "last_weekday", "weekday": 5, "months": [3, 6, 9, 12], "weeks": [13, 13, 13]}):
            with self.assertRaises(ValueError):
                T.project_ends("2026-09-26", bad, 1)

    def test_rule_validation_types(self):
        """Text, floats, bools or gaps in a rule typed by the user are a ValueError (the mapping's 400), never a
        TypeError of the date arithmetic (a 500)."""
        lw = {"type": "last_weekday", "weekday": 5, "months": [3, 6, 9, 12]}
        nw = {"type": "nearest_weekday", "weekday": 6, "months": [12, 3, 6, 9], "anchor_day": 30}
        for bad in ({**lw, "weeks": ["13", "13", "13", "13"]}, {**lw, "weeks": [13, 13, 13, None]},
                    {**lw, "weeks": [13.0, 13, 13, 13]}, {**lw, "weeks": [True, 13, 13, 25]},
                    {**lw, "weekday": "5"}, {**lw, "weekday": 5.0}, {**lw, "weekday": True},
                    {**lw, "months": [3, 6, 9, "12"]}, {**lw, "months": [3.0, 6, 9, 12]},
                    {**nw, "anchor_day": "30"}, {**nw, "anchor_day": 30.5}, {**nw, "anchor_day": None},
                    {"type": "approx", "days": "91"}, {"type": "approx", "days": [91]}, {"type": "approx", "days": 0},
                    {"type": "approx", "days": 365}):
            with self.assertRaises(ValueError, msg=str(bad)):
                T.project_ends("2026-09-26", bad, 2)
        with self.assertRaisesRegex(ValueError, "mapping.fiscal: .*weeks"):
            altd_entities.clean_mapping({"fiscal": {**lw, "weeks": ["13", "13", "13", "13"]}})
        self.assertEqual(T.project_ends("2026-09-26", {**lw, "weeks": [13, 13, 13, 13]}, 1), ["2026-12-26"])
        self.assertEqual(T.project_ends("2026-09-26", {"type": "approx", "days": 84}, 1), ["2026-12-19"])

    def test_rule_months_in_fiscal_order(self):
        """months = four distinct months 3 apart in fiscal order, for every rule type that has them: a repeated month
        ([3, 3, 3, 3] made month_end quarters a year apart) or a shuffled list is a ValueError, also through the
        mapping's clean_mapping (400)."""
        nw = {"type": "nearest_weekday", "weekday": 6, "anchor_day": 30}
        for bad in ({"type": "month_end", "months": [3, 3, 3, 3]},
                    {"type": "last_weekday", "weekday": 5, "months": [12, 12, 12, 12]},
                    {**nw, "months": [9, 9, 9, 9]}, {"type": "month_end", "months": [6, 3, 12, 9]},
                    {"type": "month_end", "months": [3, 6, 9, 3]}, {"type": "month_end", "months": [3, 9, 6, 12]}):
            with self.assertRaisesRegex(ValueError, "fiscal order", msg=str(bad)):
                T.project_ends("2026-12-31", bad, 3)
        with self.assertRaisesRegex(ValueError, "mapping.fiscal: .*fiscal order"):
            altd_entities.clean_mapping({"fiscal": {"type": "month_end", "months": [3, 3, 3, 3]}})
        self.assertEqual(T.project_ends("2026-12-31", {"type": "month_end", "months": [3, 6, 9, 12]}, 3),
                         ["2027-03-31", "2027-06-30", "2027-09-30"])
        for good in ([4, 7, 10, 1], [12, 3, 6, 9], [1, 4, 7, 10], [11, 2, 5, 8]):  # WMT, SBUX, inferred lists
            self.assertEqual(T._check_rule({"type": "month_end", "months": good})["months"], good)
        self.assertEqual(T.project_ends("2026-09-27", {**nw, "months": [12, 3, 6, 9]}, 1), ["2026-12-27"])
        self.assertEqual(T.infer_fiscal_rule(WMT_ENDS), {"type": "month_end", "months": [1, 4, 7, 10]})

    def test_nearest_month_end_anchor(self):
        """Tuesday nearest December 31 (Cheesecake Factory): the four recent year ends fit January 2 too, which would
        end 2026 a week late (2027-01-05, a false 53rd week)."""
        recent = [date(2023, 1, 3), date(2024, 1, 2), date(2024, 12, 31), date(2025, 12, 30)]
        self.assertEqual(T._fit_year_end(recent, 1),
                         {"type": "nearest_weekday", "weekday": 1, "months": [3, 6, 9, 12], "anchor_day": 31})
        fys = ["2019-12-31", "2020-12-29", "2021-12-28", "2023-01-03", "2024-01-02", "2024-12-31", "2025-12-30"]
        ends = sorted([plus(p, 91 * k) for p in fys for k in (1, 2, 3)] + fys[1:])
        rule = T.infer_fiscal_rule(ends[-16:], fys)
        self.assertEqual(rule, {"type": "nearest_weekday", "weekday": 1, "months": [3, 6, 9, 12], "anchor_day": 31,
                                "weeks": [13, 13, 13, 13]})
        self.assertEqual(T.project_ends("2026-09-29", rule, 2), ["2026-12-29", "2027-03-30"])

    def test_calendar_change(self):
        """Year end moved from the Sunday nearest September 30 to the last Sunday of December: the year ends since the
        change set the rule, the older ones are left out."""
        fys = ["2017-10-01", "2018-09-30", "2019-09-29", "2020-12-27", "2021-12-26", "2022-12-25", "2023-12-31",
               "2024-12-29", "2025-12-28"]
        ends = sorted([plus(p, 91 * k) for p in fys[3:] for k in (1, 2, 3)] + fys[4:])
        rule = T.infer_fiscal_rule(ends[-16:], fys)
        self.assertEqual(rule, {"type": "last_weekday", "weekday": 6, "months": [3, 6, 9, 12], "weeks": [13, 13, 13, 13]})
        self.assertEqual(T.project_ends("2026-09-27", rule, 1), ["2026-12-27"])


class XbrlQuarters(unittest.TestCase):
    def test_q4_derived_and_fy2023_trap(self):
        gaap, values, first = wing_gaap()
        xq = T.xbrl_quarters(gaap)
        by_end = {q["end"]: q for q in xq["quarters"]}
        self.assertEqual([q["end"] for q in xq["quarters"]], WING_ENDS[3:])
        q4 = by_end["2023-12-30"]
        self.assertTrue(q4["derived_q4"])
        self.assertEqual((q4["start"], q4["value"]), ("2023-10-01", values["2023-12-30"]))
        self.assertEqual(by_end["2023-04-01"]["start"], "2023-01-01")
        self.assertIn(("2023-01-01", "2023-12-30"), [(y["start"], y["end"]) for y in xq["years"]])
        q22 = by_end["2022-12-31"]
        self.assertEqual((q22["start"], q22["value"], q22["derived_q4"]), ("2022-09-25", values["2022-12-31"], True))
        r = by_end["2025-03-29"]
        self.assertEqual((r["value"], r["first_value"], r["first_filed"]), (values["2025-03-29"], first, "2025-05-08"))

    def test_concept_priority_and_labels(self):
        gaap = {"SalesRevenueNet": {"units": {"USD": [fact("2025-02-01", "2025-04-30", 5.0, "10-Q", 2026, "Q1", "2025-06-01", 1)]}},
                "Revenues": {"units": {"USD": [fact("2025-02-01", "2025-04-30", 7.0, "10-Q", 2026, "Q1", "2025-06-01", 2),
                                               fact("2025-05-01", "2025-07-31", 8.0, "10-Q", 2026, "Q2", "2025-09-01", 3),
                                               fact("2025-02-01", "2025-10-31", 24.0, "10-Q", 2026, "Q3", "2025-12-01", 4),
                                               fact("2025-08-01", "2025-10-31", 9.0, "10-Q", 2026, "Q3", "2025-12-01", 5),
                                               fact("2025-02-01", "2026-01-31", 34.0, "10-K", 2026, "FY", "2026-03-15", 6),
                                               fact("2026-02-01", "2026-04-30", 11.0, "10-Q", 2027, "Q1", "2026-06-01", 7)]}}}
        xq = T.xbrl_quarters(gaap)
        self.assertEqual([q["value"] for q in xq["quarters"]], [7.0, 8.0, 9.0, 10.0, 11.0])
        self.assertEqual(xq["quarters"][3]["start"], "2025-11-01")
        lab = T._label_us(xq["quarters"], xq["years"], edgar.fiscal_index(gaap))
        self.assertEqual([(q["fy"], q["fq"]) for q in lab], [(2026, 1), (2026, 2), (2026, 3), (2026, 4), (2027, 1)])


class WeeklyCalendars(unittest.TestCase):
    """52/53-week calendars with 16-week quarters and year ends nearest a month's last day, end to end."""

    def use(self, ticker, gaap, today):
        """Mocked SEC answers for one company (no 8-K releases), today = `today`."""
        T.reset_cache()
        self.addCleanup(T.reset_cache)
        for p in (mock.patch.object(T, "_today", return_value=today),
                  mock.patch.object(edgar, "lookup", return_value={"ticker": ticker, "cik": 1, "name": ticker}),
                  mock.patch.object(edgar, "companyfacts", return_value=({"facts": {"us-gaap": gaap}}, {})),
                  mock.patch.object(kpi8k, "releases", return_value=[]),
                  mock.patch("personalbb_worker.net.get_bytes", side_effect=AssertionError("no network in tests"))):
            p.start()
            self.addCleanup(p.stop)

    def test_costco_16_week_q4(self):
        gaap = weekly_gaap(COST_FYS, [12, 12, 12, 16])
        q4 = [(q["start"], q["end"]) for q in T.xbrl_quarters(gaap)["quarters"] if q["derived_q4"]]
        self.assertEqual(q4, [("2020-05-11", "2020-08-30"), ("2021-05-10", "2021-08-29"), ("2022-05-09", "2022-08-28"),
                              ("2023-05-08", "2023-09-03"), ("2024-05-13", "2024-09-01"), ("2025-05-12", "2025-08-31"),
                              ("2026-05-11", "2026-08-30")])
        self.use("COST", gaap, TODAY)
        fp = T.fiscal_periods("COST.US")
        self.assertEqual(fp["rule"], {"type": "nearest_weekday", "weekday": 6, "months": [11, 2, 5, 8],
                                      "anchor_day": 31, "weeks": [12, 12, 12, 16]})
        by_label = {p["label"]: p for p in fp["periods"]}
        self.assertEqual({k: by_label["2026 Q4"][k] for k in ("start", "end", "days", "derived_q4", "weeks53")},
                         {"start": "2026-05-11", "end": "2026-08-30", "days": 112, "derived_q4": True, "weeks53": False})
        self.assertEqual((by_label["2023 Q4"]["days"], by_label["2023 Q4"]["weeks53"]), (119, True))
        # the 17-week 2023 Q4 is one week longer than its rule's 16, not "a 14-week quarter"
        note = next(n for n in fp["notes"] if "weeks53" in n["en"])
        self.assertEqual(note, {"pt": "Ano fiscal de 52/53 semanas: um trimestre com uma semana a mais (ano de 53 "
                                      "semanas) é marcado weeks53.",
                                "en": "52/53-week fiscal year: a quarter one week longer (53-week year) is marked "
                                      "weeks53."})
        last = fp["periods"][-1]
        self.assertEqual((last["label"], last["start"], last["end"], last["reported"]),
                         ("2027 Q1", "2026-08-31", "2026-11-22", False))
        self.assertEqual((fp["open"]["label"], fp["open"]["start"], fp["open"]["end"]), ("2027 Q2", "2026-11-23", "2027-02-14"))
        self.assertEqual((fp["next"]["label"], fp["next"]["start"], fp["next"]["end"]), ("2027 Q3", "2027-02-15", "2027-05-09"))
        rev = T.reported("COST.US", "revenue", years=2)
        self.assertEqual([r["label"] for r in rev["rows"]],
                         ["2025 Q2", "2025 Q3", "2025 Q4", "2026 Q1", "2026 Q2", "2026 Q3", "2026 Q4"])

    def test_kroger_16_week_q1(self):
        xq = T.xbrl_quarters(weekly_gaap(KR_FYS, [16, 12, 12, 12]))
        self.assertEqual(len(xq["quarters"]), 24)
        self.assertEqual([(q["start"], q["end"]) for q in xq["quarters"][:4]],
                         [("2020-02-02", "2020-05-23"), ("2020-05-24", "2020-08-15"), ("2020-08-16", "2020-11-07"),
                          ("2020-11-08", "2021-01-30")])
        rule = T.infer_fiscal_rule([q["end"] for q in xq["quarters"]][-16:], [y["end"] for y in xq["years"]])
        self.assertEqual(rule, {"type": "nearest_weekday", "weekday": 5, "months": [4, 7, 10, 1], "anchor_day": 31,
                                "weeks": [16, 12, 12, 12]})
        self.assertEqual(T.project_ends("2026-01-31", rule, 4), ["2026-05-23", "2026-08-15", "2026-11-07", "2027-01-30"])

    def test_home_depot_every_year_end(self):
        """Sunday nearest January 31: the four year ends inside the last 16 quarters (2021 to 2024) all fall on the
        month's last Sunday; the older ones (2019-02-03, 2020-02-02) show the rule, so the 53-week fiscal 2024 ends on
        2025-02-02, not 2025-01-26."""
        self.use("HD", weekly_gaap(HD_FYS, [13, 13, 13, 13]), date(2024, 12, 3))
        fp = T.fiscal_periods("HD.US")
        self.assertEqual(fp["rule"], {"type": "nearest_weekday", "weekday": 6, "months": [4, 7, 10, 1],
                                      "anchor_day": 31, "weeks": [13, 13, 13, 13]})
        self.assertEqual({k: fp["open"][k] for k in ("label", "start", "end", "days", "weeks53")},
                         {"label": "2024 Q4", "start": "2024-10-28", "end": "2025-02-02", "days": 98, "weeks53": True})
        self.assertEqual((fp["next"]["label"], fp["next"]["start"], fp["next"]["end"]), ("2025 Q1", "2025-02-03", "2025-05-04"))


class FiscalPeriods(_Env):
    def test_wing_like_calendar(self):
        fp = T.fiscal_periods("wing.us")
        self.assertEqual((fp["sec"], fp["currency"], fp["source"], fp["fixture"]), ("WING.US", "USD", "SEC EDGAR XBRL", False))
        self.assertEqual(fp["rule"]["type"], "last_weekday")
        self.assertEqual(len(fp["periods"]), 24)
        last = fp["periods"][-1]
        self.assertEqual({k: last[k] for k in ("label", "start", "end", "days", "reported", "report_date", "report_time")},
                         {"label": "2026 Q3", "start": "2026-06-28", "end": "2026-09-26", "days": 91, "reported": True,
                          "report_date": "2026-10-26", "report_time": "amc"})
        self.assertEqual({k: fp["open"][k] for k in ("label", "start", "end", "reported", "report_date")},
                         {"label": "2026 Q4", "start": "2026-09-27", "end": "2026-12-26", "reported": False,
                          "report_date": None})
        self.assertEqual((fp["next"]["label"], fp["next"]["start"], fp["next"]["end"]), ("2027 Q1", "2026-12-27", "2027-03-27"))
        by_label = {p["label"]: p for p in fp["periods"]}
        self.assertTrue(by_label["2022 Q4"]["weeks53"])
        self.assertEqual(by_label["2022 Q4"]["days"], 98)
        self.assertFalse(by_label["2023 Q4"]["weeks53"])
        self.assertTrue(by_label["2023 Q4"]["derived_q4"])
        self.assertEqual((by_label["2023 Q4"]["start"], by_label["2023 Q1"]["start"]), ("2023-10-01", "2023-01-01"))
        self.assertEqual(set(fp["periods"][0]), {"label", "fy", "fq", "start", "end", "days", "reported", "report_date",
                                                 "report_time", "derived_q4", "weeks53"})
        self.assertEqual(T.fiscal_periods("WING.US", years=2)["periods"][0]["label"], "2024 Q4")

    def test_entity_rule_and_bad_input(self):
        rule = {"type": "last_weekday", "weekday": 5, "months": [3, 6, 9, 12]}
        self.assertEqual(T.fiscal_periods("WING.US", rule=rule)["open"]["end"], "2026-12-26")
        with self.assertRaises(ValueError):
            T.fiscal_periods("WING.US", years=0)
        with self.assertRaises(ValueError):
            T.fiscal_periods("bad id!")
        with self.assertRaises(LookupError):
            T.fiscal_periods("SAP.DE")

    def test_unknown_cik(self):
        with mock.patch.object(edgar, "lookup", return_value=None):
            with self.assertRaises(LookupError):
                T.fiscal_periods("NOPE.US")


class Reported(_Env):
    def test_revenue_rows(self):
        r = T.reported("WING.US", "revenue", years=2)
        self.assertEqual(r["kpi"]["id"], "revenue")
        self.assertEqual((r["kpi"]["unit"], r["kpi"]["source"]), ("usd", "xbrl"))
        rows = {x["period_end"]: x for x in r["rows"]}
        self.assertEqual(min(rows), "2024-12-28")
        q3 = rows["2026-09-26"]
        self.assertEqual(q3["label"], "2026 Q3")
        self.assertAlmostEqual(q3["yoy"], self.values["2026-09-26"] / self.values["2025-09-27"] - 1)
        self.assertEqual((q3["source"], q3["manual"]), ("xbrl", False))
        self.assertTrue(q3["doc_url"].endswith("-index.htm"))
        q1 = rows["2025-03-29"]
        self.assertEqual((q1["value"], q1["first_value"]), (self.values["2025-03-29"], self.first))
        self.assertTrue(rows["2025-12-27"]["derived"])
        self.assertEqual(self.release_calls, [])

    def test_8k_kpis_cached_per_accession_and_manual_wins(self):
        r = T.reported("WING.US", "sss_dom", years=2)
        self.assertEqual(len(self.release_calls), 8)
        rows = {x["period_end"]: x for x in r["rows"]}
        self.assertEqual(len(rows), 8)
        q3 = rows["2026-09-26"]
        self.assertEqual((q3["source"], q3["manual"], q3["extractor"]), ("8k", False, "wing/1"))
        self.assertEqual(q3["yoy"], q3["value"])  # a growth KPI is already y/y
        self.assertTrue(q3["accession"].startswith("0000000001-26-"))
        units = T.reported("WING.US", "units", years=2)  # stored from the same releases: no new request
        self.assertEqual(len(self.release_calls), 8)
        u = {x["period_end"]: x for x in units["rows"]}
        self.assertAlmostEqual(u["2026-09-26"]["yoy"], u["2026-09-26"]["value"] / u["2025-09-27"]["value"] - 1)
        T.reported("WING.US", "sss_dom", years=2)
        self.assertEqual(len(self.release_calls), 8)
        T.record_manual("WING.US", "kpi", "sss_dom", "2026-09-26", -0.054, note="from the call")
        rows = {x["period_end"]: x for x in T.reported("WING.US", "sss_dom", years=2)["rows"]}
        self.assertEqual((rows["2026-09-26"]["value"], rows["2026-09-26"]["manual"], rows["2026-09-26"]["source"],
                          rows["2026-09-26"]["sentence"]), (-0.054, True, "manual", "from the call"))
        self.assertFalse(rows["2026-06-27"]["manual"])

    def test_manual_off_date_takes_its_quarter(self):
        """A manual value dated a few days off the fiscal end (a comp week ending on another day) replaces that
        quarter's extracted value under the quarter's end; of two for one quarter the last saved wins, whatever their
        dates; deleting by the quarter's end removes both."""
        n = len(T.reported("WING.US", "sss_dom", years=2)["rows"])
        with mock.patch.object(T, "now_iso", return_value="2026-12-03T11:00:00+00:00"):
            T.record_manual("WING.US", "kpi", "sss_dom", "2026-09-26", -0.05)
        with mock.patch.object(T, "now_iso", return_value="2026-12-03T12:00:00+00:00"):
            T.record_manual("WING.US", "kpi", "sss_dom", "2026-09-24", -0.054, note="13 weeks ended Sep 24")
        rows = T.reported("WING.US", "sss_dom", years=2)["rows"]
        self.assertEqual(len(rows), n)
        self.assertEqual([(r["period_end"], r["value"], r["manual"], r["sentence"]) for r in rows if r["label"] == "2026 Q3"],
                         [("2026-09-26", -0.054, True, "13 weeks ended Sep 24")])
        d = T.record_manual("WING.US", "kpi", "sss_dom", "2026-09-26", None, delete=True)
        self.assertEqual((d["deleted"], d["rows"]), (2, []))
        q3 = [r for r in T.reported("WING.US", "sss_dom", years=2)["rows"] if r["label"] == "2026 Q3"]
        self.assertEqual([(r["source"], r["manual"]) for r in q3], [("8k", False)])

    def test_fetch_cap_and_pending_note(self):
        with mock.patch.object(T, "MAX_FETCH", 3):
            r = T.reported("WING.US", "sss_dom", years=2)
            self.assertEqual(len(self.release_calls), 3)
            self.assertTrue(any("5 8-K" in n["en"] for n in r["notes"]))
            self.assertEqual(sorted(x["period_end"] for x in r["rows"]), ["2026-03-28", "2026-06-27", "2026-09-26"])

    def test_unknown_kpi(self):
        with self.assertRaises(ValueError):
            T.reported("WING.US", "traffic")

    def test_kpis_for(self):
        self.assertEqual([k["id"] for k in T.kpis_for("WING.US")], ["revenue", "sws_growth", "sss_dom", "units"])
        T.record_manual("WING.US", "kpi", "comps_us", "2026-09-26", 0.01)
        ks = T.kpis_for("WING.US")
        self.assertEqual((ks[-1]["id"], ks[-1]["source"], ks[-1]["kind"], ks[-1]["unit"]), ("comps_us", "manual", "growth", "pct"))
        self.assertEqual(ks[0]["label"], ["Receita", "Revenue"])
        self.assertIn("comps", [k["id"] for k in T.kpis_for("NFLX.US")])
        store.kv_set("altd:kpi8k:NFLX.US", json.dumps({"v": 1, "acc": {"a": {"ext": "generic/1", "n": 0}}}))
        self.assertNotIn("comps", [k["id"] for k in T.kpis_for("NFLX.US")])
        self.assertEqual([k["id"] for k in T.kpis_for("PETR4")], ["revenue"])


class HistoryFree(_Env):
    """A model call without the user's permission (ai_exposure.model_call(False)) neither reads nor writes what follows
    the user's history: the 8-K read marks, table altd_kpi, the manual rows."""

    def test_kpis_as_for_a_ticker_never_opened(self):
        store.kv_set("altd:kpi8k:NFLX.US", json.dumps({"v": 1, "acc": {"a": {"ext": "generic/1", "n": 0}}}))
        T.record_manual("WING.US", "kpi", "comps_us", "2026-09-26", 0.01)
        with ai_exposure.model_call(False):
            self.assertIn("comps", [k["id"] for k in T.kpis_for("NFLX.US")])
            self.assertEqual([k["id"] for k in T.kpis_for("WING.US")], ["revenue", "sws_growth", "sss_dom", "units"])
        with ai_exposure.model_call(True):  # allowed: the user's own view
            self.assertNotIn("comps", [k["id"] for k in T.kpis_for("NFLX.US")])
            self.assertEqual(T.kpis_for("WING.US")[-1]["id"], "comps_us")

    def test_reported_reads_releases_without_keeping_them(self):
        T.record_manual("WING.US", "kpi", "sss_dom", "2026-06-27", 0.05)
        with ai_exposure.model_call(False):
            r = T.reported("WING.US", "sss_dom", years=2)
            units = T.reported("WING.US", "units", years=2)  # the same releases, kept in memory: no new request
        self.assertEqual(len(self.release_calls), 8)
        rows = {x["period_end"]: x for x in r["rows"]}
        self.assertEqual(len(rows), 8)
        self.assertEqual((rows["2026-06-27"]["value"], rows["2026-06-27"]["manual"], rows["2026-06-27"]["source"]),
                         (0.028, False, "8k"))  # the public value, not a gap where the user typed one
        self.assertEqual(len(units["rows"]), 8)
        self.assertIsNone(store.kv_get("altd:kpi8k:WING.US"))
        self.assertEqual(T._db().execute("SELECT COUNT(*) FROM altd_kpi WHERE source='8k'").fetchone()[0], 0)
        mine = {x["period_end"]: x for x in T.reported("WING.US", "sss_dom", years=2)["rows"]}  # the user's own read
        self.assertEqual((mine["2026-06-27"]["value"], mine["2026-06-27"]["manual"]), (0.05, True))
        self.assertIsNotNone(store.kv_get("altd:kpi8k:WING.US"))

    def test_fetch_cap_reads_the_newest(self):
        with mock.patch.object(T, "MAX_FETCH", 3), ai_exposure.model_call(False):
            r = T.reported("WING.US", "sss_dom", years=2)
            again = T.reported("WING.US", "sss_dom", years=2)
        self.assertEqual(len(self.release_calls), 3)
        self.assertEqual(sorted(x["period_end"] for x in r["rows"]), ["2026-03-28", "2026-06-27", "2026-09-26"])
        self.assertTrue(any("5 older 8-K" in n["en"] for n in r["notes"]))
        self.assertEqual(again["rows"], r["rows"])  # every call the same answer, whatever was read before

    def test_consensus_leaves_manual_out(self):
        conn = T._db()
        conn.execute("INSERT INTO altd_consensus (sec, kpi, period_end, source, as_of, value, n, low, high, origin) "
                     "VALUES ('WING.US', 'revenue', '2026-12-26', 'tradingview', '2026-12-02', 201.0, NULL, NULL, NULL, "
                     "'capture')")
        conn.commit()
        T.record_manual("WING.US", "consensus", "revenue", "2026-12-26", 195.0)
        mine = T.consensus("WING.US")["current"]
        self.assertEqual((mine["value"], mine["manual"]), (195.0, True))
        with ai_exposure.model_call(False):
            c = T.consensus("WING.US")
        self.assertEqual((c["current"]["value"], c["current"]["manual"], c["vendor"]), (201.0, False, "tradingview"))
        self.assertFalse([r for r in c["rows"] if r["manual"]])


def snap(period_end, as_of, value, source="tradingview", origin="capture", n=None):
    return {"period_end": period_end, "as_of": as_of, "value": value, "source": source, "origin": origin, "n": n,
            "low": None, "high": None}


class Consensus(_Env):
    def test_point_in_time(self):
        rows = [snap("2026-09-30", "2026-10-20", 190.0), snap("2026-09-26", "2026-10-25", 191.0),
                snap("2026-09-26", "2026-10-26", 199.0),                       # on the report day: too late
                snap("2026-09-26", "2026-10-24", 180.0, "yahoo"),               # other vendor: never mixed in
                snap("2026-06-27", "2026-12-01", 170.0, origin="tv_history"),
                snap("2026-03-28", "2026-04-01", 160.0), snap("2026-03-28", "2026-11-01", 150.0, "manual", "manual"),
                snap("2026-12-31", "2026-12-01", 200.0), snap("2026-12-26", "2026-12-02", 201.0),
                snap("2026-12-26", "2026-12-02", 205.0, "yahoo")]
        conn = T._db()
        for r in rows:
            conn.execute("INSERT INTO altd_consensus (sec, kpi, period_end, source, as_of, value, n, low, high, origin) "
                         "VALUES ('WING.US', 'revenue', ?, ?, ?, ?, ?, NULL, NULL, ?)",
                         (r["period_end"], r["source"], r["as_of"], r["value"], r["n"], r["origin"]))
        conn.commit()
        c = T.consensus("WING.US")
        self.assertEqual(c["vendor"], "tradingview")
        got = {r["label"]: (r["value"], r["as_of"], r["origin"], r["manual"]) for r in c["rows"]}
        self.assertEqual(got["2026 Q3"], (191.0, "2026-10-25", "capture", False))
        self.assertEqual(got["2026 Q2"], (170.0, "2026-12-01", "tv_history", False))
        self.assertEqual(got["2026 Q1"], (150.0, "2026-11-01", "manual", True))
        self.assertEqual(c["current"]["value"], 201.0)
        self.assertEqual(c["current"]["period_end"], "2026-12-26")
        self.assertTrue(c["notes"])

    def test_pick_without_report_date(self):
        periods = [{"end": "2026-09-26", "label": "a", "report_date": None, "reported": True},
                   {"end": "2026-12-26", "label": "b", "report_date": None, "reported": False}]
        res = T.pick_consensus(periods, [snap("2026-09-26", "2026-09-26", 1.0), snap("2026-09-26", "2026-10-02", 2.0),
                                         snap("2026-12-26", "2026-12-01", 3.0)], "2026-12-26")
        self.assertEqual([r["value"] for r in res["rows"]], [1.0, 3.0])
        self.assertEqual(res["current"]["value"], 3.0)

    def test_kpi_consensus_is_manual_only(self):
        T.record_manual("WING.US", "consensus", "sss_dom", "2026-12-26", -0.03)
        c = T.consensus("WING.US", "sss_dom")
        self.assertEqual([(r["value"], r["manual"]) for r in c["rows"]], [(-0.03, True)])
        self.assertEqual(c["current"]["value"], -0.03)


# TradingView revenues_fq_h for WING (scanner answer of 2026-12-03, abridged)
TV_WING = [
    {"Actual": 175694000, "Estimate": 177561454, "FiscalPeriod": "2025-Q4", "IsReported": True, "Type": 21},
    {"Actual": 183700000, "Estimate": 187821629, "FiscalPeriod": "2026-Q1", "IsReported": True, "Type": 21},
    {"Actual": 185564000, "Estimate": 190249879, "FiscalPeriod": "2026-Q2", "IsReported": True, "Type": 21},
    {"Actual": 185131000, "Estimate": 192889862, "FiscalPeriod": "2026-Q3", "IsReported": True, "Type": 21},
    {"Actual": None, "Estimate": 191911281, "FiscalPeriod": "2026-Q4", "IsReported": False, "Type": 10},
    {"Actual": None, "Estimate": 209138812, "FiscalPeriod": "2027-Q1", "IsReported": False, "Type": 10},
]
WING_SEC = {"2025-12-27": 175694000.0, "2026-03-28": 183725000.0, "2026-06-27": 185564000.0, "2026-09-26": 185131000.0}
EPOCH_2026_09_30 = 1790726400


class TradingViewMap(unittest.TestCase):
    def test_wing_mapping(self):
        ends = WING_ENDS + ["2026-12-26", "2027-03-27"]
        res = T.tv_map(TV_WING, EPOCH_2026_09_30, ends, WING_SEC)
        self.assertTrue(res["ok"])
        self.assertEqual((res["shift"], res["checked"], res["matched"]), (0, 4, 4))
        got = {r["label"]: r["period_end"] for r in res["rows"]}
        self.assertEqual(got, {"2025-Q4": "2025-12-27", "2026-Q1": "2026-03-28", "2026-Q2": "2026-06-27",
                               "2026-Q3": "2026-09-26", "2026-Q4": "2026-12-26", "2027-Q1": "2027-03-27"})

    def test_wmt_labels_never_used(self):
        hist = [{"Actual": 1.0, "Estimate": 1.1, "FiscalPeriod": "2026-Q3", "IsReported": True},
                {"Actual": None, "Estimate": 1.2, "FiscalPeriod": "2026-Q4", "IsReported": False}]
        res = T.tv_map(hist, "2026-10-31", ["2026-07-31", "2026-10-31", "2027-01-31"])
        self.assertEqual([r["period_end"] for r in res["rows"]], ["2026-10-31", "2027-01-31"])

    def test_shift_and_mismatch(self):
        ends = WING_ENDS + ["2026-12-26"]
        res = T.tv_map(TV_WING, "2026-06-30", ends, WING_SEC)  # anchor one quarter early
        self.assertTrue(res["ok"])
        self.assertEqual(res["shift"], 1)
        self.assertEqual({r["label"]: r["period_end"] for r in res["rows"]}["2026-Q3"], "2026-09-26")
        bad = {k: v * 2 for k, v in WING_SEC.items()}
        self.assertFalse(T.tv_map(TV_WING, EPOCH_2026_09_30, ends, bad)["ok"])
        self.assertFalse(T.tv_map([], EPOCH_2026_09_30, ends)["ok"])

    def test_by_position_on_long_quarter_calendars(self):
        """12/12/12/16 (Costco) and 16/12/12/12 (Kroger, CAVA) quarters end up to 35 days off TradingView's 3-month
        grid: every row is the quarter k places from the anchor's (labelled with a month end up to 31 days after its
        fiscal end). A quarter missing from the SEC list leaves only its own row unmatched, never shifts the others."""
        for rule, last in (({"type": "nearest_weekday", "weekday": 6, "months": [11, 2, 5, 8], "anchor_day": 31,
                             "weeks": [12, 12, 12, 16]}, "2024-09-01"),
                           ({"type": "nearest_weekday", "weekday": 5, "months": [4, 7, 10, 1], "anchor_day": 31,
                             "weeks": [16, 12, 12, 12]}, "2024-02-03")):
            ends = T.project_ends(last, rule, 12)
            hist = [{"FiscalPeriod": f"{2020 + j // 4}-Q{j % 4 + 1}", "IsReported": j <= 8, "Estimate": 100.0 + j}
                    for j in range(11)]
            want = [(h["FiscalPeriod"], e) for h, e in zip(hist, ends)]
            with self.subTest(weeks=rule["weeks"]):
                res = T.tv_map(hist, month_end_of(ends[8]), ends)
                self.assertTrue(res["ok"])
                self.assertEqual([(r["label"], r["period_end"]) for r in res["rows"]], want)
                res = T.tv_map(hist, month_end_of(ends[8]), ends[:4] + ends[5:])
                self.assertEqual([(r["label"], r["period_end"]) for r in res["rows"]], want[:4] + want[5:])

    def test_anchor_quarter_missing(self):
        """The anchor's own quarter missing from the list: each row goes to the fiscal end within MATCH_DAYS of
        TradingView's grid, as before (13-week calendars)."""
        ends = [e for e in WING_ENDS + ["2026-12-26", "2027-03-27"] if e != "2026-09-26"]
        res = T.tv_map(TV_WING, EPOCH_2026_09_30, ends, WING_SEC)
        self.assertEqual((res["ok"], res["shift"], res["checked"]), (True, 0, 3))
        self.assertEqual({r["label"]: r["period_end"] for r in res["rows"]},
                         {"2025-Q4": "2025-12-27", "2026-Q1": "2026-03-28", "2026-Q2": "2026-06-27",
                          "2026-Q4": "2026-12-26", "2027-Q1": "2027-03-27"})


def yahoo_answer(day):
    def ts(s):
        return int(datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp())
    trend = [{"period": rel, "endDate": end, "epsTrend": {"current": {"raw": 0.9}},
              "earningsEstimate": {"avg": {"raw": 0.9}},
              "revenueEstimate": {"avg": {"raw": avg}, "low": {"raw": avg * 0.97}, "high": {"raw": avg * 1.03},
                                  "numberOfAnalysts": {"raw": 21}}}
             for rel, end, avg in (("0q", "2026-12-31", 192000000.0), ("+1q", "2027-03-31", 208000000.0),
                                   ("0y", "2026-12-31", 746000000.0))]
    return ({"earningsTrend": {"trend": trend}, "defaultKeyStatistics": {"lastFiscalYearEnd": {"raw": ts("2025-12-27")}},
             "price": {"currency": "USD", "shortName": "Wingstop"}}, f"{day}T10:00:00+00:00", False)


class Capture(_Env):
    def setUp(self):
        super().setUp()
        tv_hist = [dict(r) for r in TV_WING]
        for r in tv_hist:  # the synthetic company's own revenue as TradingView's actuals
            if r["IsReported"]:
                r["Actual"] = None
        tv_hist[3]["Actual"] = self.values["2026-09-26"]
        tv_hist[2]["Actual"] = self.values["2026-06-27"]
        self.scan = mock.patch.object(tradingview_scanner, "scan", return_value=(1, [
            {"symbol": "NASDAQ:WING", "revenues_fq_h": tv_hist, "fiscal_period_end_fq": EPOCH_2026_09_30}])).start()
        self.addCleanup(mock.patch.stopall)
        self.yf = mock.patch.object(yahoo, "summary_cached", side_effect=lambda *a, **k: yahoo_answer("2026-12-03")).start()
        mock.patch("personalbb_worker.eeg.save_snap", return_value={}).start()

    def rows(self):
        return [dict(r) for r in T._db().execute(
            "SELECT * FROM altd_consensus WHERE sec='WING.US' ORDER BY source, origin, period_end, as_of")]

    def test_capture_once_per_day(self):
        res = T.capture_consensus(["WING.US", "WING.US"])
        self.assertEqual(res["date"], "2026-12-03")
        self.assertEqual(res["captured"], [{"sec": "WING.US", "yahoo": 2, "tradingview": 2, "history": 4}])
        self.assertEqual(res["errors"], [])
        rows = self.rows()
        self.assertEqual(len(rows), 8)
        ya = [(r["period_end"], r["as_of"], r["n"], r["origin"]) for r in rows if r["source"] == "yahoo"]
        self.assertEqual(ya, [("2026-12-26", "2026-12-03", 21, "capture"), ("2027-03-27", "2026-12-03", 21, "capture")])
        hist = [r["period_end"] for r in rows if r["origin"] == "tv_history"]
        self.assertEqual(hist, ["2025-12-27", "2026-03-28", "2026-06-27", "2026-09-26"])
        T.capture_consensus(["WING.US"])  # same day: replaced, history kept once
        self.assertEqual(len(self.rows()), 8)
        args = self.scan.call_args
        self.assertEqual(args.args[0], "america")
        self.assertIn("NASDAQ:WING", args.kwargs["symbols"]["tickers"])
        c = T.consensus("WING.US")
        self.assertEqual(c["vendor"], "tradingview")
        self.assertEqual(c["current"]["value"], 191911281.0)

    def test_never_back_dated(self):
        with mock.patch.object(T, "_today", return_value=date(2026, 12, 4)):
            T.reset_cache()
            res = T.capture_consensus(["WING.US"])
        self.assertTrue(any(e["source"] == "yahoo" for e in res["errors"]))
        self.assertEqual(self.yf.call_count, 2)  # cached answer, then a forced refresh: both from the day before
        self.assertFalse([r for r in self.rows() if r["source"] == "yahoo"])
        self.assertEqual({r["as_of"] for r in self.rows() if r["origin"] == "capture"}, {"2026-12-04"})

    def test_same_day_release(self):
        """The morning pass stored WING's 2026 Q3 estimate under today's date; WING reports after the close and the
        evening pass sees the quarter reported: its history row waits for the next day instead of failing the pass
        (and the securities after it)."""
        day = "2026-10-26"  # the 2026 Q3 release
        gaap = {"Revenues": {"units": {"USD": [f for f in self.gaap["Revenues"]["units"]["USD"] if f["filed"] <= day]}}}

        def tv(reported):
            hist = [dict(r, Actual=None) for r in TV_WING]
            hist[1]["Actual"], hist[2]["Actual"] = self.values["2026-03-28"], self.values["2026-06-27"]
            hist[3]["IsReported"] = reported  # 2026-Q3
            return 1, [{"symbol": "NASDAQ:WING", "revenues_fq_h": hist,
                        "fiscal_period_end_fq": EPOCH_2026_09_30 if reported else "2026-06-30"}]

        def run(today, reported):
            T.reset_cache()
            self.scan.return_value = tv(reported)
            self.yf.side_effect = lambda *a, **k: yahoo_answer(today)
            rels = [r for r in wing_releases() if reported or r["release"] < day]
            with mock.patch.object(T, "_today", return_value=date.fromisoformat(today)), \
                    mock.patch.object(edgar, "companyfacts", return_value=({"facts": {"us-gaap": gaap}}, {})), \
                    mock.patch.object(kpi8k, "releases", return_value=rels):
                return T.capture_consensus(["WING.US", "SBUX.US"])

        self.assertEqual(run(day, False)["captured"][0], {"sec": "WING.US", "yahoo": 2, "tradingview": 3, "history": 3})
        evening = run(day, True)
        self.assertEqual(evening["errors"], [])
        self.assertEqual(evening["captured"], [{"sec": "WING.US", "yahoo": 2, "tradingview": 2, "history": 0},
                                               {"sec": "SBUX.US", "yahoo": 2, "tradingview": 0, "history": 0}])
        self.assertEqual(run("2026-10-27", True)["captured"][0]["history"], 1)
        self.assertEqual([(r["as_of"], r["origin"]) for r in self.rows() if r["period_end"] == "2026-09-26"],
                         [("2026-10-26", "capture"), ("2026-10-27", "tv_history")])

    def test_failed_write_rolled_back(self):
        """A statement failing in one security's write rolls its rows back and is that security's error; the next one
        is still captured and no transaction is left open (it would keep every other writer waiting)."""
        row = {"revenues_fq_h": TV_WING, "fiscal_period_end_fq": EPOCH_2026_09_30}
        self.scan.return_value = (2, [{"symbol": "NASDAQ:WING", **row}, {"symbol": "NASDAQ:SBUX", **row}])
        good = {"ok": True, "rows": [{"period_end": "2026-09-26", "value": 1.0, "reported": True},
                                     {"period_end": "2026-12-26", "value": 2.0, "reported": False}]}
        bad = {"ok": True, "rows": [good["rows"][0], {"period_end": "2026-12-26", "value": object(), "reported": False}]}
        with mock.patch.object(T, "tv_map", side_effect=[bad, good]):
            res = T.capture_consensus(["WING.US", "SBUX.US"])
        self.assertEqual([(e["sec"], e["source"]) for e in res["errors"]], [("WING.US", "tradingview")])
        self.assertEqual([(c["sec"], c["tradingview"], c["history"]) for c in res["captured"]],
                         [("WING.US", 0, 0), ("SBUX.US", 1, 1)])
        self.assertEqual([r["source"] for r in self.rows()], ["yahoo", "yahoo"])  # the history row went back too
        self.assertFalse(T._db().in_transaction)

    def test_user_mapping_asked_directly(self):
        """A ticker outside the curated file (the user's own mapping) is asked from Yahoo directly, never through the
        public caches yf:qs: / eeg:snap:; curated tickers still are."""
        snaps = mock.patch("personalbb_worker.eeg.save_snap", return_value={}).start()
        direct = mock.patch.object(yahoo, "quote_summary",
                                   side_effect=lambda sym, mods: yahoo_answer("2026-12-03")[0]).start()
        res = T.capture_consensus(["WING.US", "ZZZZ.US"])
        self.assertEqual(res["errors"], [])
        self.assertEqual(res["captured"], [{"sec": "WING.US", "yahoo": 2, "tradingview": 2, "history": 4},
                                           {"sec": "ZZZZ.US", "yahoo": 2, "tradingview": 0, "history": 0}])
        self.assertEqual([c.args[0] for c in self.yf.call_args_list], ["WING"])
        self.assertEqual([c.args[0] for c in snaps.call_args_list], ["WING"])
        self.assertEqual([c.args[0] for c in direct.call_args_list], ["ZZZZ"])

    def test_yahoo_one_row_per_quarter(self):
        """Yahoo's endDate names a quarter by its month: a row for a quarter already reported (Yahoo a step behind) is
        skipped, and two rows naming one quarter (eeg.parse already drops a repeated endDate; here 2026-12-26 and
        2026-12-31) store it once, the first (0q), never one over the other."""
        def answer(rows):
            trend = [{"period": rel, "endDate": end, "earningsEstimate": {"avg": {"raw": 0.9}},
                      "epsTrend": {"current": {"raw": 0.9}},
                      "revenueEstimate": {"avg": {"raw": avg}, "low": {"raw": avg}, "high": {"raw": avg},
                                          "numberOfAnalysts": {"raw": 21}}} for rel, end, avg in rows]
            return ({"earningsTrend": {"trend": trend}, "defaultKeyStatistics": {}, "price": {"currency": "USD"}},
                    "2026-12-03T10:00:00+00:00", False)

        def yahoo_rows():
            return [(r["period_end"], r["value"]) for r in self.rows() if r["source"] == "yahoo"]
        self.yf.side_effect = lambda *a, **k: answer([("0q", "2026-09-30", 1.0), ("+1q", "2026-12-31", 2.0)])
        self.assertEqual(T.capture_consensus(["WING.US"])["captured"][0]["yahoo"], 1)
        self.assertEqual(yahoo_rows(), [("2026-12-26", 2.0)])
        self.yf.side_effect = lambda *a, **k: answer([("0q", "2026-12-26", 3.0), ("+1q", "2026-12-31", 4.0)])
        self.assertEqual(T.capture_consensus(["WING.US"])["captured"][0]["yahoo"], 1)
        self.assertEqual(yahoo_rows(), [("2026-12-26", 3.0)])


class UserMappedCapture(_Env):
    """The capture universe holds the user's own mappings: with the real caches, a ticker outside the curated file
    leaves no kv entry the assistant may read without the personal opt-in."""

    def setUp(self):
        super().setUp()
        for p in (mock.patch.object(tradingview_scanner, "scan", return_value=(0, [])),
                  mock.patch.object(yahoo, "quote_summary", side_effect=lambda sym, mods: yahoo_answer("2026-12-03")[0])):
            p.start()
            self.addCleanup(p.stop)
        conn = T._db()
        conn.execute("DELETE FROM kv WHERE k LIKE 'yf:qs:ZZZZ:%' OR k = 'eeg:snap:ZZZZ'")
        conn.commit()

    def test_no_public_cache_entry(self):
        res = T.capture_consensus(["ZZZZ.US"])
        self.assertEqual((res["errors"], res["captured"]),
                         ([], [{"sec": "ZZZZ.US", "yahoo": 2, "tradingview": 0, "history": 0}]))
        self.assertEqual(T._db().execute("SELECT COUNT(*) FROM altd_consensus WHERE sec='ZZZZ.US'").fetchone()[0], 2)
        public = [r["k"] for r in T._db().execute("SELECT k, v FROM kv WHERE k LIKE '%ZZZZ%'")
                  if ai_exposure.kv_allowed(r["k"], False, r["v"])]
        self.assertEqual(public, [])


# fiscal years of the re-review's v7_tv_gap.py: Costco (Sunday nearest Aug 31) and Domino's 12/12/12/16, CAVA
# 16/12/12/12, Wingstop 13 x 4 (the control)
V_COST = [("2020-08-31", "2021-08-29", 2021), ("2021-08-30", "2022-08-28", 2022), ("2022-08-29", "2023-09-03", 2023),
          ("2023-09-04", "2024-09-01", 2024), ("2024-09-02", "2025-08-31", 2025), ("2025-09-01", "2026-08-30", 2026),
          ("2026-08-31", "2027-08-29", 2027)]
V_DPZ = [("2021-01-04", "2022-01-02", 2021), ("2022-01-03", "2023-01-01", 2022), ("2023-01-02", "2023-12-31", 2023),
         ("2024-01-01", "2024-12-29", 2024), ("2024-12-30", "2025-12-28", 2025), ("2025-12-29", "2027-01-03", 2026)]
V_CAVA = [("2022-12-26", "2023-12-31", 2023), ("2024-01-01", "2024-12-29", 2024), ("2024-12-30", "2025-12-28", 2025),
          ("2025-12-29", "2026-12-27", 2026)]
V_WING = [("2021-12-26", "2022-12-31", 2022), ("2023-01-01", "2023-12-30", 2023), ("2023-12-31", "2024-12-28", 2024),
          ("2024-12-29", "2025-12-27", 2025), ("2025-12-28", "2026-12-26", 2026)]


class VendorPeriods(unittest.TestCase):
    """Both vendors label quarters with month ends, and quarters of 12/12/12/16 or 16/12/12/12 weeks end up to 35
    days off a 3-month grid. capture_consensus matches them by position in the SEC quarter list: TradingView's 8
    reported quarters (tv_history) and both quarters not reported yet, Yahoo's 0q and +1q, so consensus() has the
    open quarter; a 13-week company (WING) gets what it got before. SEC, TradingView and Yahoo mocked."""

    def setUp(self):
        T.reset_cache()
        self.addCleanup(T.reset_cache)
        conn = T._db()
        conn.execute("DELETE FROM altd_consensus")
        conn.commit()

    def check(self, ticker, years, weeks, today, open_q, next_q):
        gaap, rels, qends = vendor_company(years, weeks, today)
        day, sec = today.isoformat(), f"{ticker}.US"
        reported = [q for q in qends if plus(q, 18) <= day]
        unrep = [q for q in qends if plus(q, 18) > day][:3]
        hist = [{"FiscalPeriod": f"{2000 + j // 4}-Q{j % 4 + 1}", "IsReported": q in reported, "Estimate": 1e9 + j,
                 "Actual": None, "Type": 21} for j, q in enumerate(reported[-8:] + unrep)]
        anchor = int(datetime.fromisoformat(month_end_of(reported[-1])).replace(tzinfo=timezone.utc).timestamp())
        trend = [{"period": rel, "endDate": month_end_of(q), "earningsEstimate": {"avg": {"raw": 1.0}},
                  "epsTrend": {"current": {"raw": 1.0}},
                  "revenueEstimate": {"avg": {"raw": avg}, "low": {"raw": avg * 0.97}, "high": {"raw": avg * 1.03},
                                      "numberOfAnalysts": {"raw": 20}}}
                 for rel, q, avg in (("0q", unrep[0], 2e9), ("+1q", unrep[1], 3e9))]
        answer = ({"earningsTrend": {"trend": trend}, "defaultKeyStatistics": {}, "price": {"currency": "USD"}},
                  f"{day}T10:00:00+00:00", False)
        tv_row = {"symbol": f"NASDAQ:{ticker}", "revenues_fq_h": hist, "fiscal_period_end_fq": anchor}
        with mock.patch.object(T, "_today", return_value=today), \
                mock.patch.object(edgar, "lookup", return_value={"ticker": ticker, "cik": 77, "name": ticker}), \
                mock.patch.object(edgar, "companyfacts", return_value=({"facts": {"us-gaap": gaap}}, {})), \
                mock.patch.object(kpi8k, "releases", return_value=rels), \
                mock.patch.object(tradingview_scanner, "scan", return_value=(1, [tv_row])), \
                mock.patch.object(yahoo, "summary_cached", return_value=answer), \
                mock.patch("personalbb_worker.eeg.save_snap", return_value={}), \
                mock.patch("personalbb_worker.net.get_bytes", side_effect=AssertionError("no network in tests")):
            fp = T.fiscal_periods(sec)
            cap = T.capture_consensus([sec])
            con = T.consensus(sec)
        self.assertEqual(((fp["open"]["label"], fp["open"]["end"]), (fp["next"]["label"], fp["next"]["end"])),
                         (open_q, next_q))
        self.assertEqual((unrep[0], unrep[1]), (open_q[1], next_q[1]))
        self.assertEqual(cap["errors"], [])
        self.assertEqual(cap["captured"], [{"sec": sec, "yahoo": 2, "tradingview": 2, "history": 8}])
        rows = [(r["source"], r["origin"], r["period_end"]) for r in T._db().execute(
            "SELECT * FROM altd_consensus WHERE sec=? ORDER BY source, origin, period_end", (sec,))]
        self.assertEqual(rows, [("tradingview", "capture", unrep[0]), ("tradingview", "capture", unrep[1])]
                         + [("tradingview", "tv_history", q) for q in reported[-8:]]
                         + [("yahoo", "capture", unrep[0]), ("yahoo", "capture", unrep[1])])
        cur = con["current"]
        self.assertEqual((cur["label"], cur["period_end"], cur["source"], cur["origin"], cur["as_of"]),
                         (open_q[0], open_q[1], "tradingview", "capture", day))

    def test_costco_12_12_12_16(self):
        # Q2 / Q3 end 12-22 days before TradingView's / Yahoo's month end: 2027-02-14 is labelled 2027-02-28
        self.check("COST", V_COST, [12, 12, 12, 16], date(2027, 1, 10), ("2027 Q2", "2027-02-14"),
                   ("2027 Q3", "2027-05-09"))

    def test_dominos_12_12_12_16(self):
        self.check("DPZ", V_DPZ, [12, 12, 12, 16], date(2026, 5, 1), ("2026 Q2", "2026-06-14"),
                   ("2026 Q3", "2026-09-06"))

    def test_cava_16_12_12_12(self):
        # the 16-week Q1 breaks the 3-month step: 2025-12-28 is 34 days from the grid's 2026-01-31
        self.check("CAVA", V_CAVA, [16, 12, 12, 12], date(2026, 9, 1), ("2026 Q3", "2026-10-04"),
                   ("2026 Q4", "2026-12-27"))

    def test_wingstop_13_week_control(self):
        self.check("WING", V_WING, [13, 13, 13, 13], date(2026, 5, 1), ("2026 Q2", "2026-06-27"),
                   ("2026 Q3", "2026-09-26"))


class Manual(_Env):
    def test_validation(self):
        bad = [dict(kind="other"), dict(kpi="traffic"), dict(period_end="2026-9-26"), dict(period_end="soon"),
               dict(value="abc"), dict(value=float("nan")), dict(value=5.4), dict(unit="usd"),
               dict(period_end="2027-03-27")]
        for b in bad:
            args = {"sec": "WING.US", "kind": "kpi", "kpi": "sss_dom", "period_end": "2026-09-26", "value": -0.054, **b}
            with self.assertRaises(ValueError, msg=str(b)):
                T.record_manual(**args)
        with self.assertRaises(ValueError):
            T.record_manual("WING.US", "kpi", "units", "2026-09-26", -3)
        with self.assertRaises(LookupError):  # neither a .US share nor a B3 code: refused like reported()
            T.record_manual("AAPL", "kpi", "units", "2026-09-26", 3)

    def test_write_replace_delete(self):
        r = T.record_manual("WING.US", "kpi", "units", "2026-09-26", 3331, note="press release")
        self.assertEqual([(x["period_end"], x["value"], x["unit"], x["note"], x["manual"]) for x in r["rows"]],
                         [("2026-09-26", 3331.0, "count", "press release", True)])
        r = T.record_manual("WING.US", "kpi", "units", "2026-09-26", 3332)
        self.assertEqual([x["value"] for x in r["rows"]], [3332.0])
        c = T.record_manual("WING.US", "consensus", "revenue", "2026-12-26", 192000000, unit="usd", note="dropped")
        self.assertEqual([(x["period_end"], x["value"], x["as_of"]) for x in c["rows"]],
                         [("2026-12-26", 192000000.0, "2026-12-03")])
        d = T.record_manual("WING.US", "kpi", "units", "2026-09-26", None, delete=True)
        self.assertEqual((d["deleted"], d["rows"]), (1, []))
        d = T.record_manual("WING.US", "consensus", "revenue", "2026-12-26", None, delete=True)
        self.assertEqual((d["ok"], d["deleted"]), (True, 1))


class FailedWrites(_Env):
    """A write that fails part-way is rolled back: the request thread's pooled connection is never left inside the
    transaction, where it would read a frozen snapshot (missing what other threads commit) and fail every later write
    with "database is locked" (SQLITE_BUSY_SNAPSHOT) until something happened to commit."""

    def test_8k_store_rolled_back(self):
        conn = T._db()
        res = {"accession": "0000000001-26-000001", "extractor": "wing/1",
               "rows": [{"kpi": "units", "value": 3300.0, "unit": "count"},
                        {"kpi": "sss_dom", "value": object(), "unit": "pct"}]}  # a value SQLite cannot bind
        with self.assertRaises(sqlite3.Error):
            T._store_8k("WING.US", "2026-09-26", res)
        self.assertFalse(conn.in_transaction)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM altd_kpi").fetchone()[0], 0)  # the first row went back

    def test_locked_database(self):
        """Another connection holds the write lock past this thread's busy timeout (a VACUUM of a large database, in
        the re-review's scenario): each save fails, and afterwards this thread sees what others committed and
        writes again at once."""
        conn = T._db()
        timeout = int(conn.execute("PRAGMA busy_timeout").fetchone()[0])
        self.addCleanup(conn.execute, f"PRAGMA busy_timeout = {timeout}")
        conn.execute("PRAGMA busy_timeout = 50")
        T.record_manual("WING.US", "kpi", "units", "2026-06-27", 3300)
        other = store.connect()
        self.addCleanup(other.close)
        other.execute("BEGIN IMMEDIATE")
        try:
            for name, call in (("kpi", lambda: T.record_manual("WING.US", "kpi", "units", "2026-09-26", 3331)),
                               ("consensus", lambda: T.record_manual("WING.US", "consensus", "revenue", "2026-12-26",
                                                                     2e8)),
                               ("delete", lambda: T.record_manual("WING.US", "kpi", "units", "2026-06-27", None,
                                                                  delete=True)),
                               ("8-K", lambda: T._store_8k("WING.US", "2026-09-26",
                                                           {"rows": [{"kpi": "units", "value": 1.0}]}))):
                with self.subTest(name):
                    with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                        call()
                    self.assertFalse(conn.in_transaction)
            other.execute("INSERT INTO altd_kpi (sec, kpi, period_end, value, unit, source, first_seen, updated_at) "
                          "VALUES ('WING.US', 'units', '2026-03-28', 3200, 'count', 'manual', 'x', 'x')")
        finally:
            other.commit()
        rows = T.record_manual("WING.US", "kpi", "units", "2026-09-26", 3331)["rows"]
        self.assertEqual([(r["period_end"], r["value"]) for r in rows],
                         [("2026-03-28", 3200.0), ("2026-06-27", 3300.0), ("2026-09-26", 3331.0)])

    def test_ensure_8k_locked_marks_rolled_back(self):
        """Writing the 8-K read marks in _ensure_8k goes through _tx: if the database is locked (every release raised
        LookupError, so the marks are the only write), the transaction is rolled back, the thread sees subsequent
        commits from other connections, and the next write succeeds without SQLITE_BUSY_SNAPSHOT."""
        conn = T._db()
        timeout = int(conn.execute("PRAGMA busy_timeout").fetchone()[0])
        self.addCleanup(conn.execute, f"PRAGMA busy_timeout = {timeout}")
        conn.execute("PRAGMA busy_timeout = 50")
        T.record_manual("WING.US", "kpi", "units", "2026-06-27", 3300)
        m = {"symbol": "WING", "cik": 1}
        quarters = [{"end": "2026-09-26", "release": {"accession": "0000000001-26-000001"}}]
        other = store.connect()
        self.addCleanup(other.close)
        other.execute("BEGIN IMMEDIATE")
        try:
            with mock.patch.object(kpi8k, "extractor_id", return_value="vf/1"), \
                    mock.patch.object(kpi8k, "release_kpis", side_effect=LookupError("no EX-99.1")):
                with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                    T._ensure_8k("WING.US", m, quarters)
            self.assertFalse(conn.in_transaction)
            other.execute("INSERT INTO altd_kpi (sec, kpi, period_end, value, unit, source, first_seen, updated_at) "
                          "VALUES ('WING.US', 'units', '2026-03-28', 3200, 'count', 'manual', 'x', 'x')")
        finally:
            other.commit()
        self.assertEqual([r["period_end"] for r in T._manual_rows("WING.US", "kpi", "units")],
                         ["2026-03-28", "2026-06-27"])
        rows = T.record_manual("WING.US", "kpi", "units", "2026-09-26", 3331)["rows"]
        self.assertEqual([r["period_end"] for r in rows], ["2026-03-28", "2026-06-27", "2026-09-26"])
        # unlocked: _ensure_8k writes the same kv row store.kv_get reads
        with mock.patch.object(kpi8k, "extractor_id", return_value="vf/1"), \
                mock.patch.object(kpi8k, "release_kpis", side_effect=LookupError("no EX-99.1")):
            T._ensure_8k("WING.US", m, quarters)
        mark = json.loads(store.kv_get(T.KV_8K + "WING.US") or "null")
        self.assertEqual(mark["acc"]["0000000001-26-000001"]["ext"], "vf/1")

    def test_tx_ends_stale_open_transaction(self):
        """If a failed write elsewhere (e.g. a bare store.kv_set) left an open transaction on this thread's pooled
        connection, _tx ends it on entry so the next write sees commits from other connections instead of failing with
        SQLITE_BUSY_SNAPSHOT."""
        conn = T._db()
        timeout = int(conn.execute("PRAGMA busy_timeout").fetchone()[0])
        self.addCleanup(conn.execute, f"PRAGMA busy_timeout = {timeout}")
        conn.execute("PRAGMA busy_timeout = 50")
        T.record_manual("WING.US", "kpi", "units", "2026-06-27", 3300)
        other = store.connect()
        self.addCleanup(other.close)
        other.execute("BEGIN IMMEDIATE")
        try:
            # store.kv_set rolls back on lock failure and never leaves a dangling transaction
            with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                store.kv_set("altd:vf_stale_tx", "1")
            self.assertFalse(conn.in_transaction)
            # simulate a bare execute elsewhere that left an open transaction on the pooled connection
            with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES (?, ?)", ("altd:vf_stale_tx", "1"))
        finally:
            other.commit()
        self.assertTrue(conn.in_transaction)
        # a read inside the left-open transaction pins a snapshot before another connection commits
        self.assertEqual([r["period_end"] for r in T._manual_rows("WING.US", "kpi", "units")], ["2026-06-27"])
        other.execute("INSERT INTO altd_kpi (sec, kpi, period_end, value, unit, source, first_seen, updated_at) "
                      "VALUES ('WING.US', 'units', '2026-03-28', 3200, 'count', 'manual', 'x', 'x')")
        other.commit()
        rows = T.record_manual("WING.US", "kpi", "units", "2026-09-26", 3331)["rows"]
        self.assertFalse(conn.in_transaction)
        self.assertEqual([r["period_end"] for r in rows], ["2026-03-28", "2026-06-27", "2026-09-26"])


class Fixtures(unittest.TestCase):
    def setUp(self):
        T.reset_cache()
        for p in (mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(T, "_today", return_value=TODAY),
                  mock.patch("personalbb_worker.net.get_bytes", side_effect=AssertionError("no network"))):
            p.start()
            self.addCleanup(p.stop)

    def test_synthetic_and_deterministic(self):
        fp = T.fiscal_periods("XYZ.US")
        self.assertTrue(fp["fixture"])
        self.assertEqual(len(fp["periods"]), 24)
        self.assertEqual((fp["open"]["label"], fp["next"]["label"]), ("2026 Q4", "2027 Q1"))
        self.assertEqual(fp["periods"][-1]["report_date"], "2026-10-28")
        a = T.reported("XYZ.US", "revenue")
        self.assertTrue(a["fixture"])
        self.assertEqual(a, T.reported("XYZ.US", "revenue"))
        g = T.reported("XYZ.US", "comps", years=2)
        self.assertEqual(len(g["rows"]), 8)
        self.assertTrue(all(r["yoy"] == r["value"] for r in g["rows"]))
        c = T.consensus("XYZ.US")
        self.assertTrue(c["fixture"] and c["rows"] and c["current"])
        cap = T.capture_consensus(["XYZ.US"])
        self.assertEqual((cap["fixture"], cap["captured"]), (True, []))
        self.assertEqual(T.reported("DEMO3", "revenue")["kpi"]["unit"], "brl")


if __name__ == "__main__":
    unittest.main()
