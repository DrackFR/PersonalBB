"""analyst: recommendation trend by month, broker rating changes, the snapshot shape (targets, upside, FY1 EPS
revision, forward P/E), the compact list row, a batch where one name fails, and the fixture."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date
from unittest import mock

from personalbb_worker import analyst
from personalbb_worker.net import SourceError


def _r(v):
    return {"raw": v, "fmt": str(v)}


def _ts(iso):
    return _r((date.fromisoformat(iso) - date(1970, 1, 1)).days * 86400)


def _trend(period, end, cur, ago30):
    return {"period": period, "endDate": end,
            "epsTrend": {"current": _r(cur), "7daysAgo": _r(cur), "30daysAgo": _r(ago30), "60daysAgo": _r(ago30), "90daysAgo": _r(ago30)},
            "earningsEstimate": {"avg": _r(cur), "numberOfAnalysts": _r(30)}, "revenueEstimate": {"avg": _r(4e11)}}


RES = {
    "defaultKeyStatistics": {"lastFiscalYearEnd": _ts("2026-09-26")},
    "price": {"longName": "Apple Inc.", "currency": "USD"},
    "earningsTrend": {"trend": [_trend("0q", "2026-12-31", 2.9, 2.8), _trend("0y", "2027-09-30", 9.45, 9.0),
                                _trend("+1y", "2028-09-30", 10.5, 10.4)]},
    "financialData": {"currentPrice": _r(300.0), "targetMeanPrice": _r(330.0), "targetMedianPrice": _r(325.0),
                      "targetLowPrice": _r(250.0), "targetHighPrice": _r(400.0), "numberOfAnalystOpinions": _r(40),
                      "recommendationMean": _r(2.1), "recommendationKey": "buy"},
    "recommendationTrend": {"trend": [
        {"period": "0m", "strongBuy": 8, "buy": 16, "hold": 13, "sell": 2, "strongSell": 1},
        {"period": "-1m", "strongBuy": 7, "buy": 16, "hold": 14, "sell": 2, "strongSell": 1},
        {"period": "-2m", "strongBuy": 0, "buy": 0, "hold": 0, "sell": 0, "strongSell": 0},  # empty month: dropped
    ]},
    "upgradeDowngradeHistory": {"history": [
        {"epochGradeDate": _ts("2026-10-01")["raw"], "firm": "Old Firm", "fromGrade": "Buy", "toGrade": "Hold", "action": "down"},
        {"epochGradeDate": _ts("2026-11-03")["raw"], "firm": "New Firm", "fromGrade": "", "toGrade": "Buy", "action": "init",
         "currentPriceTarget": 350, "priorPriceTarget": 0, "priceTargetAction": "Raises"},
    ]},
}
TODAY = date(2026, 11, 16)


class SnapshotTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(analyst, "_today", return_value=TODAY)
        p.start()
        self.addCleanup(p.stop)

    def test_trend_months(self):
        tr = analyst.trend(RES)
        self.assertEqual([r["month"] for r in tr], ["2026-11", "2026-10"])
        self.assertEqual(tr[0]["total"], 40)

    def test_actions_newest_first(self):
        a = analyst.actions(RES)
        self.assertEqual([x["firm"] for x in a], ["New Firm", "Old Firm"])
        self.assertIsNone(a[0]["from"])
        self.assertEqual(a[0]["target"], 350)

    def test_build(self):
        s = analyst.build(RES, "2026-11-16T12:00:00Z", "AAPL.US", "AAPL", "US")
        self.assertEqual((s["rec"]["buy"], s["rec"]["hold"], s["rec"]["sell"]), (24, 13, 3))
        self.assertAlmostEqual(s["rec"]["buy_pct"], 24 / 40)
        self.assertAlmostEqual(s["target"]["upside"], 0.10)
        fy1 = s["periods"]["fy1"]
        self.assertEqual(fy1["label"], "FY27")
        self.assertAlmostEqual(fy1["eps_rev_30d"], 9.45 / 9.0 - 1)
        self.assertIsNone(s["periods"]["q2"])
        self.assertIsNotNone(s["forward_pe"])
        row = analyst.compact(s)
        self.assertEqual(row["recommendation"], "buy")
        self.assertEqual(row["eps_fy1"], 9.45)

    def test_no_forward_pe_across_currencies(self):
        res = {**RES, "price": {"longName": "Vale", "currency": "BRL"},
               "earningsTrend": {"trend": [{**t, "epsTrend": {**t["epsTrend"], "epsTrendCurrency": "USD"}}
                                           for t in RES["earningsTrend"]["trend"]]}}
        s = analyst.build(res, "2026-11-16T12:00:00Z", "VALE3", "VALE3.SA", "B3")
        self.assertIsNone(s["forward_pe"])
        self.assertEqual(s["periods"]["fy1"]["currency"], "USD")

    def test_batch_keeps_going(self):
        def fake(sym, modules, force=False):
            if sym == "MSFT":
                raise SourceError("Yahoo Finance", "HTTP 500")
            return RES, "2026-11-16T12:00:00Z", False
        with mock.patch.object(analyst.yahoo, "summary_cached", side_effect=fake):
            d = analyst.h_analyst_batch({"tickers": "AAPL.US, MSFT.US,aapl.us"})
        self.assertEqual(list(d["rows"]), ["AAPL.US", "MSFT.US"])
        self.assertIn("error", d["rows"]["MSFT.US"])
        self.assertEqual(d["rows"]["AAPL.US"]["target_mean"], 330.0)

    def test_fixture(self):
        s = analyst.h_analyst({}, "DEMO3")
        self.assertEqual(s["rec"]["key"], "buy")
        self.assertTrue(s["trend"])
        self.assertTrue(s["actions"])


if __name__ == "__main__":
    unittest.main()
