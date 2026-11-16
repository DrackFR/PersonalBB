"""EEG: fiscal labels (Apple-style September year, 52/53-week ends), parsing of a Yahoo quoteSummary answer (trend
points dated from the fetch, empty duplicate periods dropped), daily snapshots merged into the points, the rolling
cut at the last release, the sector median, symbol mapping and the route end to end with Yahoo mocked."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date
from unittest import mock

from personalbb_worker import eeg, store


def _r(v):
    return {"raw": v, "fmt": str(v)}


def _trend(period, end, cur, ago7, ago30, ago60, ago90, rev=None):
    return {"period": period, "endDate": end,
            "epsTrend": {"current": _r(cur), "7daysAgo": _r(ago7), "30daysAgo": _r(ago30), "60daysAgo": _r(ago60),
                         "90daysAgo": _r(ago90), "epsTrendCurrency": "USD"},
            "earningsEstimate": {"avg": _r(cur), "low": _r(cur * 0.9), "high": _r(cur * 1.1), "numberOfAnalysts": _r(30)},
            "revenueEstimate": {"avg": _r(rev)} if rev else {}}


def _ts(iso):
    return _r((date.fromisoformat(iso) - date(1970, 1, 1)).days * 86400)


RES = {
    "defaultKeyStatistics": {"lastFiscalYearEnd": _ts("2026-09-26")},
    "price": {"longName": "Apple Inc.", "currency": "USD"},
    "earningsTrend": {"trend": [
        _trend("0q", "2026-12-31", 2.91, 2.92, 2.90, 2.90, 2.90, 1.5e11),
        _trend("+1q", "2027-03-31", 2.15, 2.15, 2.23, 2.23, 2.20),
        _trend("0y", "2027-09-30", 9.43, 9.36, 9.60, 9.59, 9.53),
        _trend("+1y", "2028-09-30", 10.6, 10.5, 10.8, 10.8, 10.7),
        {"period": "+1q", "endDate": "2027-03-31", "epsTrend": {"current": {}}, "revenueEstimate": {}},  # empty dup
    ]},
    "earnings": {"earningsChart": {"quarterly": [
        {"periodEndDate": _ts("2026-06-30"), "reportedDate": _ts("2026-07-30"), "actual": _r(1.6), "estimate": _r(1.5)},
        {"periodEndDate": _ts("2026-09-30"), "reportedDate": _ts("2026-10-30"), "actual": _r(1.9), "estimate": _r(2.0)},
    ]}},
}


class FiscalTest(unittest.TestCase):
    def test_september_year(self):
        self.assertEqual(eeg.fiscal_label("2026-12-31", "q", 9)["label"], "Q1 FY27")
        self.assertEqual(eeg.fiscal_label("2027-09-30", "y", 9)["label"], "FY27")
        self.assertEqual(eeg.fiscal_label("2026-09-30", "q", 9)["label"], "Q4 FY26")

    def test_calendar_year(self):
        self.assertEqual(eeg.fiscal_label("2026-12-31", "q", 12)["label"], "Q4 FY26")
        self.assertEqual(eeg.fiscal_label("2027-03-31", "q", 12)["label"], "Q1 FY27")
        self.assertEqual(eeg.fiscal_label("2026-12-31", "y", None)["label"], "FY26")

    def test_52_53_week_end(self):
        self.assertEqual(eeg.fye_month("2026-09-26"), 9)
        self.assertEqual(eeg.fye_month("2026-10-02"), 9)   # first week of October = a September year
        self.assertEqual(eeg.fye_month("2026-01-31"), 1)


class ParseTest(unittest.TestCase):
    def setUp(self):
        self.v = eeg.parse(RES, "2026-11-16T12:00:00Z")

    def test_periods_and_points(self):
        self.assertEqual([p["label"] for p in self.v["periods"]], ["Q1 FY27", "Q2 FY27", "FY27", "FY28"])
        pts = self.v["periods"][0]["eps"]["points"]
        self.assertEqual([p["date"] for p in pts], ["2026-08-18", "2026-09-17", "2026-10-17", "2026-11-09", "2026-11-16"])
        self.assertEqual(pts[-1]["value"], 2.91)
        self.assertEqual(self.v["periods"][0]["revenue"]["current"], 1.5e11)
        self.assertEqual(self.v["currency"], "USD")

    def test_actuals(self):
        a = self.v["actuals"]
        self.assertEqual([x["label"] for x in a], ["Q3 FY26", "Q4 FY26"])
        self.assertAlmostEqual(a[1]["surprise"], 1.9 / 2.0 - 1)
        self.assertEqual(a[1]["reported"], "2026-10-30")


class SnapshotRollingTest(unittest.TestCase):
    def setUp(self):
        store.kv_set("eeg:snap:TEST", "")

    def test_snapshot_merge_and_rolling_cut(self):
        v = eeg.parse(RES, "2026-11-16T12:00:00Z")
        old = {"v": 1, "days": {"2026-10-01": {"2026-09-30q": {"rel": "0q", "eps": 1.95, "revenue": None},
                                                "2026-12-31q": {"rel": "+1q", "eps": 2.80, "revenue": None}}}}
        store.kv_set("eeg:snap:TEST", __import__("json").dumps(old))
        snaps = eeg.save_snap("TEST", v)
        self.assertEqual(sorted(snaps["days"]), ["2026-10-01", "2026-11-16"])
        merged = eeg.merge_points(v["periods"][0]["eps"]["points"], snaps, "2026-12-31q", "eps")
        self.assertIn({"date": "2026-10-01", "value": 2.80, "kind": "snapshot"}, merged)
        roll, notes = eeg.rolling(v, snaps, "eps")
        q1 = roll["Q1"]
        # before the 2026-10-30 release Q1 was the September quarter (snapshot), trend points of today's 0q only after it
        self.assertEqual(q1[0], {"date": "2026-10-01", "value": 1.95, "kind": "snapshot", "key": "2026-09-30q", "label": "Q4 FY26"})
        self.assertTrue(all(p["date"] >= "2026-10-30" for p in q1[1:]))
        self.assertEqual(roll["Q2"][0]["value"], 2.80)
        self.assertEqual(notes, [])


class SymbolTest(unittest.TestCase):
    def test_mapping(self):
        self.assertEqual(eeg.yahoo_symbol("PETR4"), ("PETR4.SA", "PETR4", "B3"))
        self.assertEqual(eeg.yahoo_symbol("AAPL.US"), ("AAPL", "AAPL.US", "US"))
        self.assertEqual(eeg.yahoo_symbol("BRK.B.US")[0], "BRK-B")
        self.assertEqual(eeg.yahoo_symbol("SAP.DE")[0], "SAP.DE")
        with self.assertRaises(LookupError):
            eeg.yahoo_symbol("^N225.YF")


class SectorTest(unittest.TestCase):
    def test_median_of_peer_revisions(self):
        v = eeg.parse(RES, "2026-11-16T12:00:00Z")

        def peer(scale):
            r = {**RES, "earningsTrend": {"trend": [_trend("0y", "2027-09-30", 10 * scale, 10, 10, 10, 10)]}}
            return r, "2026-11-16T12:00:00Z", False
        answers = {"A": peer(1.10), "B": peer(1.00), "C": peer(0.90)}
        with mock.patch.object(eeg, "_peers", return_value=(["A", "B", "C"], {"group": "Tech", "method": "x"})), \
             mock.patch.object(eeg.yahoo, "summary_cached", side_effect=lambda s, m, f: answers[s]):
            s = eeg.sector(v, "AAPL.US", "US", False)
        self.assertEqual(s["used"], ["A", "B", "C"])
        self.assertAlmostEqual(s["series"][-1]["value"], 0.0)
        self.assertAlmostEqual(s["company"][-1]["value"], (9.43 / 9.53 - 1) * 100)


class RouteTest(unittest.TestCase):
    def test_view_end_to_end(self):
        with mock.patch.object(eeg.yahoo, "summary_cached", return_value=(RES, "2026-11-16T12:00:00Z", False)), \
             mock.patch.object(eeg, "prices", return_value=([{"date": "2026-11-13", "close": 270.0}], "test", None)):
            d = eeg.h_eeg({}, "AAPL.US")
        self.assertEqual(d["symbol"], "AAPL")
        self.assertEqual(len(d["periods"]), 4)
        self.assertIn("FY1", d["rolling"]["eps"])
        self.assertEqual(d["prices"][0]["close"], 270.0)
        self.assertNotIn("sector", d)

    def test_fixture(self):
        d = eeg.h_eeg({}, "DEMO3")
        self.assertEqual(len(d["periods"]), 4)


if __name__ == "__main__":
    unittest.main()
