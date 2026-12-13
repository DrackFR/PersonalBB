"""EE: next announcement from calendarEvents, analyst coverage, trailing / forward 12M P/E on the provider basis,
filed actuals matched to Yahoo's quarters (52/53-week ends), point-in-time estimates from EEG snapshots (never one
taken on or after the report date), the annual rows, the comps scorecard and the route end to end with Yahoo mocked."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date
from unittest import mock

from personalbb_worker import ee, eeg


def _r(v):
    return {"raw": v, "fmt": str(v)}


def _ts(iso):
    return _r((date.fromisoformat(iso) - date(1970, 1, 1)).days * 86400)


def _trend(period, end, cur, rev=None, year_ago=None, growth=None):
    return {"period": period, "endDate": end, "growth": _r(growth) if growth is not None else {},
            "epsTrend": {"current": _r(cur), "7daysAgo": _r(cur), "30daysAgo": _r(cur), "60daysAgo": _r(cur),
                         "90daysAgo": _r(cur), "epsTrendCurrency": "USD"},
            "earningsEstimate": {"avg": _r(cur), "numberOfAnalysts": _r(30),
                                 **({"yearAgoEps": _r(year_ago)} if year_ago is not None else {})},
            "revenueEstimate": {"avg": _r(rev)} if rev else {}}


QS = [("2025-12-31", "2026-01-29", 2.40, 2.35), ("2026-03-31", "2026-04-30", 1.65, 1.62),
      ("2026-06-30", "2026-07-30", 1.57, 1.43), ("2026-09-30", "2026-10-30", 2.10, 1.986)]

RES = {
    "defaultKeyStatistics": {"lastFiscalYearEnd": _ts("2026-09-26")},
    "price": {"longName": "Apple Inc.", "currency": "USD"},
    "earningsTrend": {"trend": [
        _trend("0q", "2026-12-31", 2.90, 1.4e11),
        _trend("+1q", "2027-03-31", 1.90),
        _trend("0y", "2027-09-30", 9.45, year_ago=7.46),
        _trend("+1y", "2028-09-30", 10.50),
        {"period": "+5y", "endDate": None, "growth": _r(0.11)},
    ]},
    "earnings": {
        "earningsChart": {"quarterly": [{"periodEndDate": _ts(e), "reportedDate": _ts(r), "actual": _r(a), "estimate": _r(x)}
                                        for e, r, a, x in QS]},
        "financialsChart": {"quarterly": [{"date": f"{i}Q", "revenue": _r(1e11 + i), "earnings": _r(2e10 + i)} for i in range(4)]},
    },
    "calendarEvents": {"earnings": {"earningsDate": [_ts("2027-01-28")], "isEarningsDateEstimate": True}},
    "financialData": {"currentPrice": _r(349.51), "targetMeanPrice": _r(333.28), "numberOfAnalystOpinions": _r(43)},
    "recommendationTrend": {"trend": [{"period": "0m", "strongBuy": 8, "buy": 16, "hold": 13, "sell": 4, "strongSell": 2},
                                      {"period": "-1m", "strongBuy": 1, "buy": 1, "hold": 1, "sell": 1, "strongSell": 1}]},
}
TODAY = date(2026, 11, 16)


class PiecesTest(unittest.TestCase):
    def test_next_announcement(self):
        n = ee.next_announcement(RES, TODAY)
        self.assertEqual(n["date"], "2027-01-28")
        self.assertTrue(n["estimated"])
        self.assertIsNone(ee.next_announcement(RES, date(2027, 2, 1)))  # only past dates left

    def test_coverage_this_month(self):
        c = ee.coverage(RES)
        self.assertEqual((c["buy"], c["hold"], c["sell"]), (24, 13, 6))
        self.assertEqual(c["target_mean"], 333.28)

    def test_valuation(self):
        v = eeg.parse(RES, "2026-11-16T12:00:00Z")
        val = ee.valuation(v, 349.51, RES, TODAY)
        self.assertAlmostEqual(val["trailing_eps"], 2.40 + 1.65 + 1.57 + 2.10)
        self.assertAlmostEqual(val["trailing_pe"], 349.51 / 7.72)
        w = val["forward_weight"]  # ~10.5 months of FY27 left
        self.assertTrue(0.8 < w < 0.9)
        self.assertAlmostEqual(val["forward_pe"], 349.51 / (w * 9.45 + (1 - w) * 10.50))
        self.assertEqual(val["ltg"], 0.11)


class ActualsTest(unittest.TestCase):
    def setUp(self):
        self.v = eeg.parse(RES, "2026-11-16T12:00:00Z")

    def test_filed_match_and_point_in_time(self):
        filed = {"revenue": {"2026-09-27": 102.466e9}, "eps_gaap": {"2026-09-27": 1.85}, "ebitda": {}}
        snaps = {"v": 1, "days": {
            "2026-10-20": {"2026-09-30q": {"rel": "0q", "eps": 1.98, "revenue": 1.02e11}},
            "2026-10-30": {"2026-09-30q": {"rel": "0q", "eps": 1.99, "revenue": 1.03e11}},  # the report day: not used
        }}
        a = ee.enrich_actuals(self.v, snaps, filed, ee.yahoo_financials(RES))
        last = a[-1]
        self.assertEqual(last["label"], "Q4 FY26")
        self.assertEqual(last["filed"]["revenue"], 102.466e9)        # SEC, 3 days off the month end
        self.assertEqual(last["filed_source"]["revenue"], "filed")
        self.assertEqual(last["filed"]["eps_gaap"], 1.85)
        self.assertEqual(last["filed"]["net_income"], 2e10 + 3)      # no filing: Yahoo's figure stands in
        self.assertEqual(last["filed_source"]["net_income"], "yahoo")
        self.assertIsNone(last["filed"]["ebitda"])
        self.assertEqual(last["revenue_estimate"], 1.02e11)
        self.assertEqual(last["revenue_estimate_as_of"], "2026-10-20")
        self.assertAlmostEqual(last["surprise"], 2.10 / 1.986 - 1)
        self.assertIsNone(a[0]["revenue_estimate"])                  # no snapshot before that report

    def test_annual(self):
        rows = ee.annual(self.v, {"v": 1, "days": {}}, {"eps_gaap_annual": {"2025-09-27": 6.08, "2026-09-26": 7.3}})
        by = {r["label"]: r for r in rows}
        self.assertEqual(by["FY26"]["actual"], 7.46)
        self.assertEqual(by["FY26"]["eps_gaap"], 7.3)
        self.assertEqual(by["FY27"]["estimate"], 9.45)
        self.assertEqual(by["FY25"]["eps_gaap"], 6.08)

    def test_annual_filed_figures(self):
        rows = ee.annual(self.v, {"v": 1, "days": {}}, {"net_income_annual": {"2025-09-27": 112e9}, "operating_profit_annual": {"2025-09-27": 133e9},
                                                        "ebitda_annual": {"2025-09-27": 145e9}})
        row = next(r for r in rows if r["label"] == "FY25")
        self.assertEqual((row["net_income"], row["operating_profit"], row["ebitda"]), (112e9, 133e9, 145e9))


class CompsTest(unittest.TestCase):
    def test_rank_against_peers(self):
        def fake(sym, modules, force=False):
            if sym == "AAPL":
                return RES, "2026-11-16T12:00:00Z", False
            a = {"MSFT": (1.1, 1.0), "DELL": (1.0, 1.0), "HPQ": (0.9, 1.0)}[sym]
            return {"earnings": {"earningsChart": {"quarterly": [
                {"periodEndDate": _ts("2026-09-30"), "reportedDate": _ts("2026-10-25"), "actual": _r(a[0]), "estimate": _r(a[1])}]}}}, \
                "2026-11-16T12:00:00Z", False
        with mock.patch.object(ee.yahoo, "summary_cached", side_effect=fake), \
             mock.patch.object(ee.eeg, "_peers", return_value=(["MSFT", "DELL", "HPQ"], {"group": "Tech", "method": "gics_sub"})):
            c = ee.comps("AAPL.US")
        self.assertEqual(c["n"], 4)
        self.assertEqual(c["rank"], 2)       # MSFT +10% beat AAPL's +5.7%
        self.assertEqual(c["beat"], 2)
        self.assertAlmostEqual(c["median"], 0.0)
        self.assertEqual(sorted(c["peers"][0]), ["end", "growth", "label", "name", "surprise", "symbol"])


class RouteTest(unittest.TestCase):
    def test_view_end_to_end(self):
        with mock.patch.object(ee.yahoo, "summary_cached", return_value=(RES, "2026-11-16T12:00:00Z", False)), \
             mock.patch.object(ee.eeg, "prices", return_value=([{"date": "2026-11-13", "close": 349.0}], "test", None)), \
             mock.patch.object(ee, "filed", return_value=({}, None)), \
             mock.patch.object(ee, "_today", return_value=TODAY):
            d = ee.h_ee({}, "AAPL.US")
            ee.filed.assert_not_called()                 # the filings come in a second pass
            self.assertEqual(d["filed"], "pending")
            self.assertEqual(ee.h_ee({"filed": "1"}, "AAPL.US")["filed"], "done")
            ee.filed.assert_called_once()
        self.assertEqual(d["symbol"], "AAPL")
        self.assertEqual(d["next"]["date"], "2027-01-28")
        self.assertEqual(d["prior"], "2026-10-30")
        self.assertEqual(d["past_surprise"], {"beat": 4, "n": 4})
        self.assertEqual(d["coverage"]["price"], 349.51)
        self.assertEqual(len(d["periods"]), 4)

    def test_fixture(self):
        d = ee.h_ee({}, "DEMO3")
        self.assertTrue(d["fixture"])
        self.assertEqual(len(d["actuals"]), 4)
        self.assertIsNotNone(d["next"])


if __name__ == "__main__":
    unittest.main()
