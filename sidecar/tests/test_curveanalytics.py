"""CURVE BR analytics: fixed-vertex history, regime / move rules, Nelson–Siegel, key-rate split, fixture route.

No network: synthetic bars and session B's fixture DI1 contracts (fixtures mode)."""

from _isolation import TMP as _TMP  # noqa: F401

import time
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, curveanalytics as C, futures
from personalbb_worker.calendar_br import business_days


class VertexTest(unittest.TestCase):
    def test_du_index_matches_calendar(self):
        idx = C.DuIndex(date(2025, 12, 20), date(2031, 1, 10))
        for a, b in [(date(2025, 12, 22), date(2026, 1, 2)), (date(2026, 2, 13), date(2026, 3, 2)), (date(2026, 10, 30), date(2031, 1, 2))]:
            self.assertEqual(idx.du(a, b), business_days(a, b))
        self.assertEqual(idx.du(date(2026, 3, 2), date(2026, 3, 2)), 0)

    def test_interpolation_bracketing_and_gap(self):
        pts = [(40, 0.14), (80, 0.142), (126, 0.143), (240, 0.145), (260, 0.146)]
        r = C.vertex_rates(pts)
        self.assertAlmostEqual(r[0], futures.interp_flat_forward([(40, 0.14), (80, 0.142)], 63))
        self.assertEqual(r[1], 0.143)                       # exact vertex
        self.assertIsNotNone(r[2])                          # 252 between 240 and 260
        self.assertTrue(all(x is None for x in r[3:]))      # nothing beyond 260: no extrapolation
        self.assertIsNone(C.vertex_rates([(100, 0.14), (130, 0.14)])[0])  # 63 below the first contract
        # 504 between 300 and 700: gap 400 > max(66, 0.35·504) -> blank
        self.assertIsNone(C.vertex_rates([(300, 0.14), (700, 0.15)])[3])
        self.assertIsNotNone(C.vertex_rates([(450, 0.14), (620, 0.15)])[3])

    def test_factors(self):
        rates = [13.0, 13.5, 14.0, 14.5, 15.0, 15.2, 15.1]
        f = C.factors(rates)
        self.assertAlmostEqual(f["level"], (14.0 + 14.5 + 15.2) / 3)
        self.assertAlmostEqual(f["slope"], 120.0)
        self.assertAlmostEqual(f["slope10"], 110.0)
        self.assertAlmostEqual(f["curvature"], (2 * 14.5 - 14.0 - 15.2) * 100)
        self.assertIsNone(C.factors([None] * 7)["level"])


class RuleTest(unittest.TestCase):
    def test_moves(self):
        c = lambda d1, d5, dc=None, thr=2: C.classify_move(d1, d5, dc, thr)["code"]
        self.assertEqual(c(0.5, 1.0), "stable")
        self.assertEqual(c(10, 11), "parallel_up")
        self.assertEqual(c(-10, -9), "parallel_down")
        self.assertEqual(c(2, 10), "bear_steepening")
        self.assertEqual(c(-10, -2), "bull_steepening")
        self.assertEqual(c(10, 2), "bear_flattening")
        self.assertEqual(c(-2, -10), "bull_flattening")
        self.assertEqual(c(-5, 5), "twist_steepening")
        self.assertEqual(c(5, -5), "twist_flattening")
        m = C.classify_move(10, 11, 6, 2)
        self.assertEqual(m["belly"]["code"], "belly_up")
        self.assertNotIn("belly", C.classify_move(10, 11, 1, 2))

    def test_labels_and_percentile(self):
        self.assertEqual(C.curve_label(60, 0)["code"], "steep")
        self.assertEqual(C.curve_label(-30, None)["code"], "inverted")
        self.assertEqual(C.curve_label(10, -40)["shape"]["code"], "valley")
        self.assertEqual(C.curve_label(10, 40)["shape"]["code"], "hump")
        self.assertIsNone(C.curve_label(None, 0))
        self.assertEqual(C.percentile([1, 2, 3, 4], 3), 75.0)
        self.assertIsNone(C.percentile([], 1))

    def test_key_weights(self):
        self.assertEqual(C.key_weights(10), [[0, 1.0]])
        self.assertEqual(C.key_weights(3000), [[6, 1.0]])
        self.assertEqual(C.key_weights(252), [[2, 1.0]])
        w = C.key_weights(378)
        self.assertEqual([i for i, _ in w], [2, 3])
        self.assertAlmostEqual(sum(x for _, x in w), 1.0)
        self.assertAlmostEqual(w[0][1], 0.5)


class NelsonSiegelTest(unittest.TestCase):
    def test_recovers_parameters(self):
        beta, tau = [15.0, -1.5, 3.0], 1.8
        pts = [(t / 12, C.ns_value(t / 12, beta, tau)) for t in range(1, 121, 3)]
        fit = C.ns_fit(pts)
        self.assertLess(fit["rmse_bp"], 0.05)
        for a, b in zip(fit["beta"], beta):
            self.assertAlmostEqual(a, b, places=2)
        self.assertAlmostEqual(fit["tau"], tau, delta=0.02)

    def test_too_few_points(self):
        self.assertIsNone(C.ns_fit([(1, 14.0), (2, 14.5)]))

    def test_tau_bounded_on_near_linear_curve(self):
        dus = [21, 42, 63, 126, 252, 378, 504, 756, 1008, 1260, 1512, 1764, 2016, 2520]
        pts = [(d / 252, 14.0 + 0.5 * (d - 21) / (2520 - 21)) for d in dus]
        fit = C.ns_fit(pts)
        self.assertLessEqual(fit["tau"], 0.5 * 10.0 + 1e-9)    # half the longest maturity, refinement clamped
        self.assertLess(fit["beta"][0], 16.0)                  # was 17.5% (τ 15.6) for a 14.0–14.5% curve
        self.assertGreater(fit["beta"][1], -2.0)
        self.assertLessEqual(C.ns_fit(pts, tau_max=3.0)["tau"], 3.0 + 1e-9)

    def test_solve(self):
        x = C._solve([[2, 1, 0], [1, 3, 1], [0, 1, 4]], [3, 5, 5])
        for a, b in zip(x, [1, 1, 1]):
            self.assertAlmostEqual(a, b)
        self.assertIsNone(C._solve([[1, 2], [2, 4]], [1, 2]))


class HistoryTest(unittest.TestCase):
    def _bars(self, day: str, shift: float):
        out = []
        for sym in ("DI1F27", "DI1J27", "DI1N27", "DI1Q27", "DI1V27", "DI1X27", "DI1F28", "DI1J28", "DI1F29", "DI1F30", "DI1F31", "DI1F32", "DI1F36", "DI1F37"):
            du = business_days(date.fromisoformat(day), futures.expiry_for(sym))
            out.append({"symbol": sym, "date": day, "settle_rate": 0.14 + du / 252 * 0.002 + shift, "close": None})
        return out

    def test_build_history_and_regime(self):
        bars = self._bars("2026-10-28", 0.0) + self._bars("2026-10-29", 0.0001) + self._bars("2026-10-30", 0.0002)
        bars.append({"symbol": "DI1F38", "date": "2026-10-30", "settle_rate": None, "close": None})  # no rate: ignored
        hist = C.build_history(bars)
        self.assertEqual([h["date"] for h in hist], ["2026-10-28", "2026-10-29", "2026-10-30"])
        self.assertIsNotNone(hist[-1]["rates"][0])         # 63 DU between F27 (~42 DU) and J27 (~104 DU): gap ≤ 66
        self.assertIsNotNone(hist[-1]["rates"][6])         # 10A between F36 and F37
        reg = C.regime(hist)
        self.assertEqual(reg["moves"]["1D"]["vs"], "2026-10-29")
        self.assertEqual(reg["moves"]["1D"]["class"]["code"], "stable")   # +1 bp everywhere < 2 bp threshold
        self.assertAlmostEqual(reg["moves"]["1D"]["d"][2], 1.0, delta=0.05)  # +1 bp shift (DU rolled one day)
        self.assertIsNone(reg["moves"]["1S"]["vs"])        # nothing stored on/before 10-23 (5 sessions back)
        self.assertEqual(reg["label"]["code"], "steep")

    def test_one_day_move_needs_previous_session(self):
        bars = self._bars("2026-10-22", 0.0) + self._bars("2026-10-30", 0.001)
        reg = C.regime(C.build_history(bars))
        self.assertIsNone(reg["moves"]["1D"]["vs"])        # 10-29 missing: no multi-session move shown as 1D
        self.assertEqual(reg["moves"]["1S"]["vs"], "2026-10-22")          # target 10-23 (5 sessions back): latest on/before
        self.assertEqual(reg["moves"]["1S"]["class"]["code"], "parallel_up")

    def test_cache_sees_bars_replaced_in_place(self):
        bars = self._bars("2026-10-29", 0.0) + self._bars("2026-10-30", 0.0)
        h1 = C.history(bars)
        moved = self._bars("2026-10-29", 0.0) + self._bars("2026-10-30", 0.001)   # same count, same last date
        h2 = C.history(moved)
        self.assertAlmostEqual(h2[-1]["rates"][2] - h1[-1]["rates"][2], 0.1, delta=1e-6)
        self.assertEqual(C.history(moved), h2)

    def test_empty(self):
        self.assertEqual(C.build_history([]), [])
        self.assertIsNone(C.regime([])["now"])


class BackfillTest(unittest.TestCase):
    def test_failures_are_skipped_next_time(self):
        plan = [f"DI1F{y}" for y in range(27, 37)]
        calls, got = [], set()

        def hist(sym):
            calls.append(sym)
            if sym in ("DI1F27", "DI1F28"):
                raise LookupError("404")
            got.add(sym)
            return []
        with mock.patch.object(C, "backfill_plan", lambda listed, today: plan),                 mock.patch.object(C, "_fetched", lambda s: s in got),                 mock.patch.object(C.brapi_futures, "history", hist):
            r1 = C.backfill([], date(2026, 10, 30), limit=3)
            self.assertEqual(calls, ["DI1F27", "DI1F28", "DI1F29"])
            self.assertEqual(len(r1["errors"]), 2)
            self.assertEqual(C.pending_backfill([], date(2026, 10, 30)), 7)
            calls.clear()
            C.backfill([], date(2026, 10, 30), limit=3)
            self.assertEqual(calls, ["DI1F30", "DI1F31", "DI1F32"])   # moved past the failing contracts
            self.assertFalse(C._failed_recently("DI1F27", now=time.time() + C.FAIL_TTL_404 + 1))


class FixtureRouteTest(unittest.TestCase):
    def setUp(self):
        self._p = mock.patch.object(config, "MODE", "fixtures")
        self._p.start()

    def tearDown(self):
        self._p.stop()

    def test_analytics(self):
        t = time.time()
        d = C.h_analytics({})
        # Guards against a network wait in fixtures mode (net timeouts are 30 s and up), not CPU speed: ~4 s here,
        # ~12 s on the slower Windows CI runner.
        self.assertLess(time.time() - t, 25)
        self.assertTrue(d["fixture"])
        self.assertEqual(len(d["vertices"]), 7)
        reg = d["regime"]
        self.assertGreater(len(reg["history"]), 100)
        self.assertIsNotNone(reg["now"]["slope"])
        self.assertIsNotNone(reg["label"])
        c = d["contracts"][0]
        self.assertAlmostEqual(c["pu"], 100000 / (1 + c["rate"] / 100) ** (c["du"] / 252))
        self.assertAlmostEqual(c["dv01"], futures.dv01(c["rate"] / 100, c["du"]))
        self.assertIsNone(c["d_pu"])                       # fixtures: no previous settlement
        m = d["model"]
        self.assertLess(m["rmse_bp"], 5)                   # fixture curve is a smooth exponential shape
        self.assertEqual(len(m["points"]), len(d["contracts"]))
        kr = d["key_rates"]
        self.assertAlmostEqual(kr[2]["dv01_1mm"], 1e6 * 1 / (1 + kr[2]["rate"] / 100) * 1e-4)
        self.assertEqual(d["backfill"]["pending"], 0)


if __name__ == "__main__":
    unittest.main()
