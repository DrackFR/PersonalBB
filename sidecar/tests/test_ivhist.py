"""HIVG: Cboe CSV parsing, realised vol, percentile/rank, ATM IV and constant maturity, stored B3 points (no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import ivhist

VIX_CSV = """DATE,OPEN,HIGH,LOW,CLOSE
01/02/1990,17.240000,17.240000,17.240000,17.240000
10/24/2026,18.000000,18.500000,17.400000,18.100000
10/27/2026,18.430000,18.550000,17.430000,17.520000
"""
VVIX_CSV = """DATE,VVIX
03/06/2006,71.730000
10/27/2026,99.450000
"""


class PureTest(unittest.TestCase):
    def test_parse_cboe(self):
        pts = ivhist.parse_cboe(VIX_CSV)
        self.assertEqual(pts[0], ("1990-01-02", 17.24))
        self.assertEqual(pts[-1], ("2026-10-27", 17.52))
        self.assertEqual(ivhist.parse_cboe(VVIX_CSV)[-1], ("2026-10-27", 99.45))

    def test_realised_constant_moves(self):
        # alternating +1% / -1% log moves: sample stdev of the window known in closed form
        closes, p = [], 100.0
        for i in range(30):
            closes.append(((date(2026, 1, 1) + timedelta(days=i)).isoformat(), p))
            p *= math.exp(0.01 if i % 2 == 0 else -0.01)
        rv = ivhist.realised(closes, 20)
        last = rv[closes[-1][0]]
        w = [0.01 if i % 2 == 0 else -0.01 for i in range(9, 29)]
        m = sum(w) / 20
        expect = math.sqrt(sum((x - m) ** 2 for x in w) / 19 * 252)
        self.assertAlmostEqual(last, expect, places=10)
        self.assertEqual(len(rv), 30 - 20)
        fwd = ivhist.forward_realised(closes, 5)
        self.assertIn(closes[0][0], fwd)
        self.assertNotIn(closes[-1][0], fwd)

    def test_percentile_rank(self):
        vals = [0.1, 0.2, 0.3, 0.4]
        self.assertEqual(ivhist.percentile(vals, 0.3), 0.75)
        self.assertAlmostEqual(ivhist.rank(vals, 0.3), 2 / 3)
        self.assertIsNone(ivhist.rank([0.2, 0.2], 0.2))

    def test_atm_iv_interpolates(self):
        rows = [{"strike": 60, "call": {"iv": 0.30}, "put": {"iv": 0.34}},
                {"strike": 64, "call": {"iv": 0.28}, "put": None},
                {"strike": 70, "call": None, "put": None}]
        a = ivhist.atm_iv(rows, 63.0)
        self.assertAlmostEqual(a["iv"], 0.32 + (0.28 - 0.32) * 3 / 4)
        self.assertEqual(a["strikes"], [60, 64])
        self.assertFalse(a["extrapolated"])
        self.assertIsNone(ivhist.atm_iv(rows, 90.0))  # nothing within 5% of spot

    def test_constant_maturity(self):
        iv = ivhist.constant_maturity(0.30, 16, 0.28, 36)
        w = 0.30 ** 2 * 16 + (0.28 ** 2 * 36 - 0.30 ** 2 * 16) * (21 - 16) / 20
        self.assertAlmostEqual(iv, math.sqrt(w / 21))
        self.assertEqual(ivhist.constant_maturity(0.30, 25, 0.28, 45), 0.30)  # both beyond: nearer expiry
        self.assertEqual(ivhist.constant_maturity(None, None, 0.28, 30), 0.28)

    def test_view_stats(self):
        today = date.today()
        iv = [((today - timedelta(days=40 - i)).isoformat(), 0.2 + 0.005 * i) for i in range(41)]
        closes = [((today - timedelta(days=80 - i)).isoformat(), 100 * (1.01 if i % 2 else 0.99) ** (i % 3)) for i in range(81)]
        v = ivhist.view(iv, closes, "1Y", 21)
        s = v["stats"]
        self.assertAlmostEqual(s["iv"], 0.4)
        self.assertEqual(s["percentile"], 1.0)
        self.assertEqual(s["rank"], 1.0)
        self.assertIsNotNone(s["rv"])
        self.assertAlmostEqual(s["chg_1m"], 0.4 - (0.2 + 0.005 * 10), places=9)
        self.assertEqual(len(v["dates"]), 41)


class StoreTest(unittest.TestCase):
    def test_points_and_watch(self):
        ivhist._save({"underlying": "TEST3", "trade_date": "2026-10-27", "spot": 10.0, "iv_front": 0.31, "exp_front": "2026-11-19",
                      "du_front": 16, "iv_next": 0.29, "exp_next": "2026-12-18", "du_next": 36,
                      "iv_cm": 0.30, "method": "snapshot", "source": "test", "ingested_at": "2026-10-28T00:00:00+00:00"})
        pts = ivhist.b3_points("TEST3")
        self.assertEqual(len(pts), 1)
        self.assertEqual(pts[0]["iv_cm"], 0.30)
        ivhist.watch("TEST3")
        self.assertIn("TEST3", ivhist.watched())
        self.assertIn("PETR4", ivhist.watched())

    def test_watch_zero_reads_without_watching(self):
        """GD's IV tile asks with watch=0: a B3 name is read, never added to the daily-snapshot list; HIVG still adds it."""
        no_net = [mock.patch.object(ivhist.config, "MODE", "live"),
                  mock.patch.object(ivhist, "_closes", return_value=([], None, None)),
                  mock.patch.object(ivhist, "cboe_series", side_effect=LookupError("offline"))]
        for p in no_net:
            p.start()
            self.addCleanup(p.stop)
        out = ivhist.h_hivg({"watch": "0"}, "ZZPEEK3")
        self.assertEqual(out["kind"], "b3")
        self.assertNotIn("ZZPEEK3", ivhist.watched())
        ivhist.h_hivg({}, "ZZPEEK3")
        self.assertIn("ZZPEEK3", ivhist.watched())

    def test_monthly_after_respects_min_du(self):
        e = ivhist._monthly_after(date(2026, 11, 16))  # Nov expiry 2026-11-19 is < 5 DU away
        self.assertEqual(e[0], date(2026, 12, 18))
        self.assertEqual(len(e), 2)


if __name__ == "__main__":
    unittest.main()
