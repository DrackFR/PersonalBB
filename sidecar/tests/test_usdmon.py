"""USD (usdmon.py): % changes, realised vol, FX-flow aggregation, DDI cupom cambial maths and the handler on mocked
sources (no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import config, usdmon as U


class HelpersTest(unittest.TestCase):
    def test_pct_changes(self):
        pts = [("2025-12-31", 100.0), ("2026-10-01", 110.0), ("2026-10-24", 120.0), ("2026-10-31", 132.0)]
        p = U.pct_changes(pts)
        self.assertAlmostEqual(p["pYTD"], 32.0)
        self.assertAlmostEqual(p["p1W"], 10.0)
        self.assertAlmostEqual(p["p1M"], 20.0)
        self.assertIsNone(p["p1Y"])

    def test_realised_vol_matches_direct_stdev(self):
        rets = [0.01 * math.sin(i) for i in range(60)]
        pts, px = [], 5.0
        d = date(2026, 1, 1)
        pts.append((d.isoformat(), px))
        for i, r in enumerate(rets):
            px *= math.exp(r)
            pts.append(((d + timedelta(days=i + 1)).isoformat(), px))
        v = U.realised_vol(pts, 21)
        self.assertEqual(len(v), 60 - 21 + 1)
        last = rets[-21:]
        m = sum(last) / 21
        direct = math.sqrt(sum((x - m) ** 2 for x in last) / 20 * 252) * 100
        self.assertAlmostEqual(v[-1][1], direct, places=6)
        self.assertEqual(v[-1][0], pts[-1][0])

    def test_week_month_aggregation_and_rolling(self):
        self.assertEqual(U.friday_of("2026-10-26"), "2026-10-30")       # Monday → its Friday
        self.assertEqual(U.friday_of("2026-10-30"), "2026-10-30")
        self.assertIsNone(U.friday_of("2026-10-31"))                     # Saturday
        pts = [("2026-10-26", 1.0), ("2026-10-27", 2.0), ("2026-10-30", 3.0), ("2026-11-02", 4.0)]
        self.assertEqual(U.aggregate(pts, "W"), [("2026-10-30", 6.0, 3), ("2026-11-06", 4.0, 1)])
        self.assertEqual(U.aggregate(pts, "M"), [("2026-10", 6.0, 3), ("2026-11", 4.0, 1)])
        months = [(f"{2025 + (m - 1) // 12}-{(m - 1) % 12 + 1:02d}", 1.0, 20) for m in range(1, 15)]  # 2025-01 … 2026-02
        roll = U.rolling_sum(months)
        self.assertEqual(roll[0], ("2025-12", 12.0))
        self.assertEqual(roll[-1], ("2026-02", 12.0))
        self.assertEqual(U.rolling_sum(months[:5] + months[6:]), [])                       # a missing month: no sum

    def test_ddi_rate_and_clean(self):
        self.assertAlmostEqual(U.ddi_rate({"settle_rate": 0.0463}, 430), 4.63)
        # implied from PU (linear 360): 100000/94759.53 − 1 over 430 DC ≈ 4.63%
        self.assertAlmostEqual(U.ddi_rate({"settle": 94759.53}, 430), 4.63, places=2)
        self.assertIsNone(U.ddi_rate({}, 30))
        # the dollar up 1% since PTAX(D−1): the clean coupon is higher than the dirty one
        c = U.clean_coupon(-12.0, 32, 5.0, 5.05)
        self.assertAlmostEqual(c, ((1 - 0.12 * 32 / 360) * 1.01 - 1) * 360 / 32 * 100)
        self.assertGreater(c, -12.0)
        self.assertAlmostEqual(U.clean_coupon(5.0, 360, 5.0, 5.0), 5.0)

    def test_interp_linear(self):
        pts = [(30, 1.0), (90, 4.0)]
        self.assertAlmostEqual(U.interp_linear(pts, 60), 2.5)
        self.assertIsNone(U.interp_linear(pts, 10))
        self.assertIsNone(U.interp_linear(pts, 100))


def daily(start: date, n: int, f) -> list[dict]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append({"date": d.isoformat(), "value": f(len(out))})
        d += timedelta(days=1)
    return out


class HandlerTest(unittest.TestCase):
    def test_usdmon(self):
        start = date(2024, 1, 1)
        meta = {"ingested_at": "2026-10-31T00:00:00+00:00", "stale": False, "error": None}
        fred = lambda sid, years=5: {"obs": daily(start, 500, lambda i: 100 + i / 10), **meta}   # noqa: E731
        sgs = {"1": daily(start, 700, lambda i: 5.0 + (i % 7) / 100),
               "13967": daily(start, 700, lambda i: 10.0), "13970": daily(start, 700, lambda i: -4.0),
               "13961": daily(start, 700, lambda i: 6.0)}
        ses = sgs["1"][-1]["date"]
        prev = sgs["1"][-2]["date"]
        ts = {"contracts": [
            {"symbol": "DDIZ26", "expiry": (date.fromisoformat(ses) + timedelta(days=20)).isoformat(), "date": ses, "settle_rate": -0.1},
            {"symbol": "DDIF27", "expiry": (date.fromisoformat(ses) + timedelta(days=60)).isoformat(), "date": ses, "settle_rate": 0.02},
            {"symbol": "DDIF28", "expiry": (date.fromisoformat(ses) + timedelta(days=400)).isoformat(), "date": ses, "settle_rate": 0.05}],
            "source": "brapi Pro (futuros)", "ingested_at": "x", "stale": False, "errors": []}
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(U.fred, "series", side_effect=fred), \
                mock.patch.object(U.bcb, "series", side_effect=lambda c, years=5: {"obs": sgs[c], **meta}), \
                mock.patch.object(U.brapi_futures, "term_structure", return_value=ts), \
                mock.patch.object(U.brapi_futures, "previous_bar", return_value=None):
            r = U.h_usdmon({"years": "3"})
        self.assertEqual(r["errors"], {})
        self.assertEqual(r["broad"]["rows"][0]["id"], "DTWEXBGS")
        self.assertIsNotNone(r["ptax"]["vol_now"]["21"]["now"])
        f = r["flow"]
        self.assertEqual(f["last_date"], ses)
        self.assertAlmostEqual(f["sum12m"]["comercial"]["value"] + f["sum12m"]["financeiro"]["value"], f["sum12m"]["total"]["value"])
        c = r["cupom"]
        self.assertEqual(c["session"], ses)
        self.assertTrue(c["rows"][0]["short"])                  # < 30 DC flagged…
        self.assertIsNone(c["tenors"][0]["rate"])               # …and kept out of the 30 DC tenor (no extrapolation)
        self.assertAlmostEqual(c["tenors"][1]["rate"], 2.0 + (5.0 - 2.0) * 30 / 340)
        self.assertEqual(c["ptax_prev"], sgs["1"][-2]["value"])
        self.assertEqual(prev < ses, True)
        self.assertIsNotNone(c["tenors"][1]["clean"])

    def test_cupom_fixtures(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            self.assertFalse(U.cupom_block()["available"])

    def test_years_validation(self):
        with self.assertRaises(ValueError):
            U.h_usdmon({"years": "abc"})


if __name__ == "__main__":
    unittest.main()
