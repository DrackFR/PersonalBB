import _isolation  # noqa: F401  (first import: pins state/data dirs to a temp folder)

import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import chartpat as cp

PCT5 = ("pct", 5.0)


def path(points, spread=0.003, start=date(2024, 1, 1), volume=None, tail=0):
    """Daily bars (weekdays) following straight segments through (bar index, price) waypoints; high/low = close ±
    spread, open = previous close. volume(i) -> volume of bar i (default 1e6). `tail` repeats the last price."""
    pts = list(points)
    if tail:
        pts.append((pts[-1][0] + tail, pts[-1][1]))
    closes = []
    for (i0, p0), (i1, p1) in zip(pts, pts[1:]):
        for k in range(i0, i1):
            closes.append(p0 + (p1 - p0) * (k - i0) / (i1 - i0))
    closes.append(pts[-1][1])
    bars, d, prev = [], start, closes[0]
    for i, c in enumerate(closes):
        while d.weekday() >= 5:
            d += timedelta(days=1)
        bars.append({"date": d.isoformat(), "open": prev, "high": max(prev, c) * (1 + spread),
                     "low": min(prev, c) * (1 - spread), "close": c,
                     "volume": volume(i) if volume else 1e6, "source": "TEST"})
        prev = c
        d += timedelta(days=1)
    return bars


def mirror(points, axis=180.0):
    return [(i, axis - p) for i, p in points]


def of_type(res, typ):
    return [p for p in res["patterns"] if p["type"] == typ]


def idx_of(bars, day):
    return next(i for i, b in enumerate(bars) if b["date"] == day)


# Waypoints, each built to contain one pattern (5 % zigzag unless said otherwise)
HS = [(0, 70), (20, 100), (30, 90), (45, 110), (60, 90), (75, 100), (95, 75), (110, 65)]
HS_FAIL = [(0, 70), (20, 100), (30, 90), (45, 110), (60, 90), (75, 100), (86, 87), (96, 97), (110, 97)]
HS_NEAR = [(0, 70), (20, 100), (30, 90), (45, 110), (60, 90), (75, 108), (95, 75), (110, 65)]  # head barely above RS
DT = [(0, 70), (25, 100), (40, 90), (55, 100.5), (80, 75), (90, 75)]
DT_NEAR = [(0, 70), (25, 100), (40, 90), (55, 106), (80, 75), (90, 75)]  # peaks 6 % apart
TT = [(0, 70), (20, 100), (30, 90), (40, 101), (50, 90), (60, 100), (80, 75), (90, 75)]
ASC = [(0, 85), (10, 100), (20, 88), (30, 100), (40, 92), (50, 100), (58, 95), (68, 112), (80, 115)]
SYM = [(0, 80), (12, 110), (24, 86), (36, 104), (48, 90), (58, 99), (66, 93), (80, 115), (90, 115)]
RECT = [(0, 80), (10, 100), (20, 90), (30, 100), (40, 90), (50, 100), (60, 90), (75, 78), (85, 75)]
RW = [(0, 80), (10, 100), (20, 90), (30, 106), (40, 98), (50, 110), (60, 105), (75, 92), (85, 90)]
BULL_FLAG = [(0, 80), (20, 80), (28, 92), (31, 89.5), (34, 91), (37, 88.5), (40, 90), (43, 88), (50, 100), (60, 106)]
BULL_PENNANT = [(0, 80), (20, 80), (28, 92), (30, 88.5), (32, 91), (34, 89.2), (36, 90.4), (38, 89.6), (40, 90.2),
                (46, 100), (56, 106)]
FLAG_NEAR = [(0, 80), (20, 80), (28, 84.8), (31, 83.5), (34, 84.2), (37, 83.2), (40, 83.8), (43, 83), (50, 90)]  # 6 % pole


def cup_points(v_shape=False):
    pts = [(0, 80), (10, 100)]
    for i in range(11, 91):
        x = (i - 50) / 40
        pts.append((i, 75 + 25 * (abs(x) if v_shape else x * x)))
    pts += [(96, 95), (101, 99), (120, 130), (130, 130)]
    return pts


class Pivots(unittest.TestCase):
    def test_zigzag_pct_alternates_and_confirms_later(self):
        bars = path(HS)
        s = cp.Series.from_bars(bars)
        P, tent = cp.pivots(s, PCT5)
        kinds = [p["kind"] for p in P]
        self.assertEqual(kinds[:6], ["L", "H", "L", "H", "L", "H"])
        self.assertTrue(all(a != b for a, b in zip(kinds, kinds[1:])))
        self.assertTrue(all(p["conf_i"] > p["i"] for p in P))
        self.assertAlmostEqual(P[3]["price"], 110 * 1.003, places=6)  # the head, on the bar's high
        self.assertEqual(P[3]["date"], bars[45]["date"])
        self.assertIsNotNone(tent)

    def test_atr_mode_and_threshold(self):
        bars = path(HS, spread=0.01)
        s = cp.Series.from_bars(bars)
        P, _ = cp.pivots(s, ("atr", 2.5))
        self.assertGreaterEqual(len(P), 5)
        # a huge threshold finds nothing past the first swing
        P2, _ = cp.pivots(s, ("pct", 30.0))
        self.assertLess(len(P2), len(P))

    def test_parse_params(self):
        self.assertEqual(cp.parse_swing("5"), ("pct", 5.0))
        self.assertEqual(cp.parse_swing("pct:4"), ("pct", 4.0))
        self.assertEqual(cp.parse_swing("atr:2"), ("atr", 2.0))
        self.assertEqual(cp.parse_swing("3atr"), ("atr", 3.0))
        self.assertEqual(cp.parse_swing(""), cp.SWING_DEFAULT)
        with self.assertRaises(cp.PatternError):
            cp.parse_swing("50")
        with self.assertRaises(cp.PatternError):
            cp.parse_swing("abc")
        self.assertEqual(cp.parse_types("HS,dt"), ["head_shoulders", "double_top"])
        self.assertEqual(cp.parse_types("TRIANGLES"), ["asc_triangle", "desc_triangle", "sym_triangle"])
        self.assertEqual(cp.parse_types(""), list(cp.TYPES))
        with self.assertRaises(cp.PatternError):
            cp.parse_types("ZZZ")


class Patterns(unittest.TestCase):
    def test_head_and_shoulders(self):
        bars = path(HS)
        res = cp.analyze(bars, PCT5)
        hs = of_type(res, "head_shoulders")
        self.assertEqual(len(hs), 1)
        p = hs[0]
        self.assertEqual(p["state"], "confirmed")
        self.assertEqual(p["bias"], "bearish")
        self.assertEqual(p["direction"], "down")
        roles = {x["role"]: x for x in p["points"]}
        self.assertEqual(roles["head"]["date"], bars[45]["date"])
        self.assertEqual(roles["left_shoulder"]["date"], bars[20]["date"])
        self.assertEqual(roles["right_shoulder"]["date"], bars[75]["date"])
        neck = next(ln for ln in p["lines"] if ln["role"] == "neckline")
        n1, n2 = neck["p1"]["price"], neck["p2"]["price"]
        self.assertAlmostEqual(n1, 90 * 0.997, places=4)
        self.assertAlmostEqual(n2, 90 * 0.997, places=4)
        # target = neckline at the breakout − (head − neckline under the head)
        height = roles["head"]["price"] - n1
        self.assertAlmostEqual(p["height"], height, places=4)
        self.assertAlmostEqual(p["target"], p["breakout"]["level"] - height, places=4)
        self.assertAlmostEqual(p["invalidation"], roles["right_shoulder"]["price"], places=4)
        self.assertLess(p["breakout"]["close"], p["breakout"]["level"] * (1 - cp.BREAK_PCT))
        self.assertIsNotNone(p["target_hit"])
        self.assertTrue(0 < p["quality"] <= 1)
        self.assertEqual(set(p["quality_parts"]), {"symmetry", "fit", "touches", "volume"})
        st = res["stats"]["head_shoulders"]
        self.assertEqual((st["confirmed"], st["hit"], st["decided"], st["hit_rate"]), (1, 1, 1, 1.0))
        self.assertTrue(st["in_sample"])

    def test_head_and_shoulders_near_miss(self):
        self.assertEqual(of_type(cp.analyze(path(HS_NEAR), PCT5), "head_shoulders"), [])

    def test_inverse_head_and_shoulders(self):
        res = cp.analyze(path(mirror(HS)), PCT5)
        ihs = of_type(res, "inv_head_shoulders")
        self.assertEqual(len(ihs), 1)
        p = ihs[0]
        self.assertEqual((p["state"], p["bias"], p["direction"]), ("confirmed", "bullish", "up"))
        roles = {x["role"]: x["price"] for x in p["points"]}
        self.assertLess(roles["head"], roles["left_shoulder"])  # prices back in their own sign
        neck = next(ln for ln in p["lines"] if ln["role"] == "neckline")["p1"]["price"]
        self.assertAlmostEqual(p["target"], p["breakout"]["level"] + (neck - roles["head"]), places=4)
        self.assertEqual(of_type(res, "head_shoulders"), [])

    def test_double_top_and_bottom(self):
        res = cp.analyze(path(DT), PCT5)
        dt = of_type(res, "double_top")
        self.assertEqual(len(dt), 1)
        p = dt[0]
        r = {x["role"]: x["price"] for x in p["points"]}
        height = (r["peak_1"] + r["peak_2"]) / 2 - r["trough"]
        self.assertAlmostEqual(p["target"], r["trough"] - height, places=4)
        self.assertAlmostEqual(p["invalidation"], max(r["peak_1"], r["peak_2"]), places=4)
        self.assertEqual(p["state"], "confirmed")
        db = of_type(cp.analyze(path(mirror(DT)), PCT5), "double_bottom")
        self.assertEqual(len(db), 1)
        self.assertEqual(db[0]["direction"], "up")

    def test_double_top_near_miss(self):
        self.assertEqual(of_type(cp.analyze(path(DT_NEAR), PCT5), "double_top"), [])

    def test_triple_top_wins_over_double(self):
        res = cp.analyze(path(TT), PCT5)
        tt = of_type(res, "triple_top")
        self.assertEqual(len(tt), 1)
        r = {x["role"]: x["price"] for x in tt[0]["points"]}
        support = min(r["trough_1"], r["trough_2"])
        mean = (r["peak_1"] + r["peak_2"] + r["peak_3"]) / 3
        self.assertAlmostEqual(tt[0]["target"], support - (mean - support), places=4)
        # the last two peaks are not reported again as a double top ending on the same pivot
        self.assertFalse([p for p in of_type(res, "double_top") if p["end"] == tt[0]["end"]])
        self.assertEqual(len(of_type(cp.analyze(path(mirror(TT)), PCT5), "triple_bottom")), 1)

    def test_ascending_triangle(self):
        res = cp.analyze(path(ASC), PCT5)
        at = [p for p in of_type(res, "asc_triangle") if p["breakout"]]  # (an earlier 4-pivot one expires)
        self.assertEqual(len(at), 1, [p["type"] for p in res["patterns"]])
        p = at[0]
        self.assertEqual((p["state"], p["direction"]), ("confirmed", "up"))
        up = next(ln for ln in p["lines"] if ln["role"] == "upper")
        lo = next(ln for ln in p["lines"] if ln["role"] == "lower")
        self.assertAlmostEqual(up["p1"]["price"], up["p2"]["price"], places=4)  # flat top
        self.assertLess(lo["p1"]["price"], lo["p2"]["price"])  # rising lows
        self.assertAlmostEqual(p["target"], p["breakout"]["level"] + p["height"], places=4)

    def test_descending_triangle_is_the_mirror(self):
        res = cp.analyze(path(mirror(ASC, 200)), PCT5)
        dt = [p for p in of_type(res, "desc_triangle") if p["breakout"]]
        self.assertEqual(len(dt), 1, [p["type"] for p in res["patterns"]])
        self.assertEqual(dt[0]["direction"], "down")
        self.assertAlmostEqual(dt[0]["target"], dt[0]["breakout"]["level"] - dt[0]["height"], places=4)

    def test_symmetrical_triangle(self):
        res = cp.analyze(path(SYM), PCT5)
        st = of_type(res, "sym_triangle")
        self.assertEqual(len(st), 1, [p["type"] for p in res["patterns"]])
        self.assertEqual(st[0]["direction"], "up")
        self.assertEqual(st[0]["bias"], "bullish")  # neutral until it breaks, then the side it broke
        self.assertAlmostEqual(st[0]["target"], st[0]["breakout"]["level"] + st[0]["height"], places=4)
        # before the breakout (the window ending one pivot earlier): forming, both targets, no single one
        bars = path(SYM)
        early = of_type(cp.analyze(bars, PCT5, asof=bars[62]["date"]), "sym_triangle")
        self.assertTrue(early, [p["type"] for p in cp.analyze(bars, PCT5, asof=bars[62]["date"])["patterns"]])
        self.assertEqual(early[0]["state"], "forming")
        self.assertIsNone(early[0]["target"])
        self.assertIsNone(early[0]["invalidation"])
        self.assertEqual(set(early[0]["targets"]), {"up", "down"})
        self.assertGreater(early[0]["targets"]["up"], early[0]["targets"]["down"])

    @staticmethod
    def _day_before(bars, day):
        return bars[idx_of(bars, day) - 1]["date"]

    def test_rectangle(self):
        res = cp.analyze(path(RECT), PCT5)
        rc = of_type(res, "rectangle")
        self.assertGreaterEqual(len(rc), 1, [p["type"] for p in res["patterns"]])
        p = rc[0]
        self.assertEqual(p["direction"], "down")
        self.assertAlmostEqual(p["target"], p["breakout"]["level"] - p["height"], places=4)

    def test_rising_and_falling_wedge(self):
        sw = ("pct", 4.0)
        rw = of_type(cp.analyze(path(RW), sw), "rising_wedge")
        self.assertEqual(len(rw), 1)
        p = rw[0]
        lo = next(ln for ln in p["lines"] if ln["role"] == "lower")
        self.assertEqual(p["direction"], "down")
        # target = the lower line at the wedge's start
        self.assertAlmostEqual(p["target"], lo["draw"][0]["value"], places=4)
        fw = of_type(cp.analyze(path(mirror(RW, 200)), sw), "falling_wedge")
        self.assertEqual(len(fw), 1)
        self.assertEqual(fw[0]["direction"], "up")

    def test_bull_flag_and_bear_flag(self):
        bars = path(BULL_FLAG)
        res = cp.analyze(bars, PCT5)
        bf = of_type(res, "bull_flag")
        self.assertEqual(len(bf), 1, [(p["type"], p["state"]) for p in res["patterns"]])
        p = bf[0]
        r = {x["role"]: x["price"] for x in p["points"]}
        pole = r["pole_top"] - r["pole_start"]
        self.assertAlmostEqual(p["target"], p["breakout"]["level"] + pole, places=4)
        self.assertAlmostEqual(p["invalidation"], r["pole_top"] - cp.FLAG_MAX_RETRACE * pole, places=4)
        self.assertEqual(p["state"], "confirmed")
        self.assertIsNotNone(p["target_hit"])
        bear = of_type(cp.analyze(path(mirror(BULL_FLAG)), PCT5), "bear_flag")
        self.assertEqual(len(bear), 1)
        self.assertEqual(bear[0]["direction"], "down")

    def test_bull_pennant(self):
        res = cp.analyze(path(BULL_PENNANT), PCT5)
        bp = of_type(res, "bull_pennant")
        self.assertEqual(len(bp), 1, [(p["type"], p["state"]) for p in res["patterns"]])
        self.assertEqual(bp[0]["state"], "confirmed")

    def test_flag_near_miss_small_pole(self):
        res = cp.analyze(path(FLAG_NEAR), PCT5)
        self.assertEqual([p for p in res["patterns"] if p["type"] in ("bull_flag", "bull_pennant")], [])

    def test_cup_and_handle(self):
        bars = path(cup_points())
        res = cp.analyze(bars, PCT5)
        cup = of_type(res, "cup_handle")
        self.assertEqual(len(cup), 1, [p["type"] for p in res["patterns"]])
        p = cup[0]
        r = {x["role"]: x["price"] for x in p["points"]}
        depth = min(r["left_rim"], r["right_rim"]) - r["bottom"]
        self.assertAlmostEqual(p["target"], r["right_rim"] + depth, places=4)
        self.assertAlmostEqual(p["invalidation"], r["handle_low"], places=4)
        self.assertEqual(p["state"], "confirmed")
        self.assertIsNotNone(p["target_hit"])

    def test_v_shape_is_not_a_cup(self):
        self.assertEqual(of_type(cp.analyze(path(cup_points(v_shape=True)), PCT5), "cup_handle"), [])

    def test_types_filter_and_volume_quality(self):
        flat = cp.analyze(path(HS), PCT5, types="HS")
        self.assertTrue(flat["patterns"])
        self.assertTrue(all(p["type"] == "head_shoulders" for p in flat["patterns"]))
        p0 = flat["patterns"][0]
        self.assertEqual(p0["quality_parts"]["volume"], round((1 - 0.5) / 1.5, 4))  # breakout volume = its mean
        k = idx_of(path(HS), p0["breakout"]["date"])
        spiked = cp.analyze(path(HS, volume=lambda i: 5e6 if i == k else 1e6), PCT5, types="HS")["patterns"][0]
        self.assertEqual(spiked["quality_parts"]["volume"], 1.0)
        self.assertGreater(spiked["quality"], p0["quality"])
        # without volume the part is left out and the weights renormalised
        novol = [dict(b, volume=None) for b in path(HS)]
        pn = cp.analyze(novol, PCT5, types="HS")["patterns"][0]
        self.assertIsNone(pn["quality_parts"]["volume"])
        self.assertTrue(0 < pn["quality"] <= 1)

    def test_atr_swing_end_to_end(self):
        res = cp.analyze(path(HS, spread=0.008), ("atr", 2.0))
        self.assertEqual(res["swing"], "atr:2")
        self.assertTrue(of_type(res, "head_shoulders"))


class States(unittest.TestCase):
    def test_forming_confirmed_failed(self):
        bars = path(HS_FAIL)
        full = of_type(cp.analyze(bars, PCT5), "head_shoulders")
        self.assertEqual(len(full), 1)
        p = full[0]
        self.assertEqual((p["state"], p["reason"]), ("failed", "back_inside"))
        kb = idx_of(bars, p["breakout"]["date"])
        kf = idx_of(bars, p["state_date"])
        self.assertGreater(kf, kb)
        det = idx_of(bars, p["detected"])
        # as of detection: forming, no breakout, a provisional target and the invalidation level
        f = of_type(cp.analyze(bars, PCT5, asof=bars[det]["date"]), "head_shoulders")[0]
        self.assertEqual(f["state"], "forming")
        self.assertIsNone(f["breakout"])
        self.assertIsNotNone(f["target"])
        # as of the breakout: confirmed
        c = of_type(cp.analyze(bars, PCT5, asof=bars[kb]["date"]), "head_shoulders")[0]
        self.assertEqual((c["state"], c["breakout"]["date"]), ("confirmed", bars[kb]["date"]))
        # one bar before the failure: still confirmed; on it: failed
        self.assertEqual(of_type(cp.analyze(bars, PCT5, asof=bars[kf - 1]["date"]), "head_shoulders")[0]["state"], "confirmed")
        self.assertEqual(of_type(cp.analyze(bars, PCT5, asof=bars[kf]["date"]), "head_shoulders")[0]["state"], "failed")
        st = cp.analyze(bars, PCT5)["stats"]["head_shoulders"]
        self.assertEqual(st["hit"], 0)

    def test_invalidation_before_breakout(self):
        pts = [(0, 70), (20, 100), (30, 90), (45, 110), (60, 90), (75, 100), (80, 94), (92, 104), (100, 104)]
        hs = of_type(cp.analyze(path(pts), PCT5), "head_shoulders")
        self.assertEqual(len(hs), 1)
        self.assertEqual((hs[0]["state"], hs[0]["reason"]), ("failed", "invalidated"))
        self.assertIsNone(hs[0]["breakout"])

    def test_expiry(self):
        pts = [(0, 70), (20, 100), (30, 90), (45, 110), (60, 90), (75, 100), (80, 94.5), (85, 94), (230, 94.6)]
        hs = of_type(cp.analyze(path(pts), PCT5), "head_shoulders")
        self.assertEqual(len(hs), 1)
        self.assertEqual((hs[0]["state"], hs[0]["reason"]), ("failed", "expired"))


class NoLookAhead(unittest.TestCase):
    def test_asof_equals_truncation_whatever_comes_after(self):
        for pts in (HS, ASC, BULL_FLAG, cup_points(), SYM):
            bars = path(pts)
            for cut in range(30, len(bars), 7):
                day = bars[cut]["date"]
                a = cp.analyze(bars, PCT5, asof=day)
                b = cp.analyze(bars[:cut + 1], PCT5)
                # garbage after the as-of date (a crash, then a spike) never changes the as-of answer
                junk = [dict(x, close=x["close"] * m, high=x["high"] * m, low=x["low"] * m)
                        for x, m in zip(bars[cut + 1:], [0.5, 2.0] * len(bars))]
                c = cp.analyze(bars[:cut + 1] + junk, PCT5, asof=day)
                self.assertEqual(a, b, (pts[0], cut))
                self.assertEqual(a, c, (pts[0], cut))

    def test_pivots_used_only_after_confirmation(self):
        bars = path(HS)
        res = cp.analyze(bars, PCT5)
        for p in res["patterns"]:
            self.assertLessEqual(p["detected"], p["state_date"])
            for q in res["pivots"]:
                self.assertLess(q["date"], q["confirmed"])
        # before the right shoulder is confirmed there is no head and shoulders yet
        piv = cp.analyze(bars, PCT5)["pivots"]
        rs = next(q for q in piv if q["date"] == bars[75]["date"])
        before = bars[idx_of(bars, rs["confirmed"]) - 1]["date"]
        self.assertEqual(of_type(cp.analyze(bars, PCT5, asof=before), "head_shoulders"), [])


class Dedupe(unittest.TestCase):
    def test_overlapping_same_type_reduced_to_the_best(self):
        rows = [
            {"type": "asc_triangle", "quality": 0.6, "detected": "2024-03-01", "_span": (10, 60)},
            {"type": "asc_triangle", "quality": 0.8, "detected": "2024-03-05", "_span": (20, 62)},
            {"type": "asc_triangle", "quality": 0.5, "detected": "2024-06-01", "_span": (100, 140)},
            {"type": "rectangle", "quality": 0.4, "detected": "2024-03-01", "_span": (10, 60)},
        ]
        kept = cp._dedupe(rows)
        self.assertEqual(sorted((r["type"], r["quality"]) for r in kept),
                         [("asc_triangle", 0.5), ("asc_triangle", 0.8), ("rectangle", 0.4)])


def _payload(bars):
    return lambda t: {"security": {"ticker": t, "name": f"{t} SA"}, "bars": bars, "sources": ["TEST"]}


class Routes(unittest.TestCase):
    def test_one_security(self):
        bars = path(HS, tail=5)
        out = cp.one("TEST3", period="MAX", swing="pct:5", prices_fn=_payload(bars))
        self.assertEqual(out["ticker"], "TEST3")
        self.assertEqual(len(out["bars"]), len(bars))
        self.assertTrue(of_type(out, "head_shoulders"))
        self.assertIn("rules", out)
        self.assertEqual(out["rules"]["BREAK_PCT"], cp.BREAK_PCT)
        # period trims the window: 6M of a ~5-month series keeps everything, an as-of date cuts it
        cut = cp.one("TEST3", period="2Y", swing="pct:5", asof=bars[50]["date"], prices_fn=_payload(bars))
        self.assertEqual(cut["last"], bars[50]["date"])

    def test_fixtures_mode(self):
        from personalbb_worker import config
        with mock.patch.object(config, "MODE", "fixtures"):
            out = cp.h_one({"period": "1Y", "swing": "pct:5"}, "demo3")
        self.assertEqual(out["ticker"], "DEMO3")
        self.assertTrue(out["bars"])
        self.assertIn("FIXTURE", out["source"])
        self.assertIsInstance(out["patterns"], list)

    def test_route_table_order(self):
        import re
        pats = [p for p, _ in cp.ROUTES_GET]
        hit = lambda path: next(h for p, h in cp.ROUTES_GET if re.match(p, path))  # noqa: E731
        self.assertIs(hit("/api/chartpat/scan"), cp.h_scan)
        self.assertIs(hit("/api/chartpat/types"), cp.h_types)
        self.assertIs(hit("/api/chartpat/PETR4"), cp.h_one)
        self.assertIs(hit("/api/chartpat/AAPL.US"), cp.h_one)
        self.assertEqual(len(pats), 3)
        self.assertEqual({t["type"] for t in cp.h_types({})["types"]}, set(cp.TYPES))

    def test_bad_params(self):
        with self.assertRaises(cp.PatternError):
            cp._period("7Y")
        with self.assertRaises(cp.PatternError):
            cp._asof("2024-13-40")
        with self.assertRaises(cp.PatternError):
            cp.universe_code("NOPE")
        with self.assertRaises(cp.PatternError):
            cp.start_scan("IBOV", state="maybe")


class Scan(unittest.TestCase):
    def setUp(self):
        cp._jobs.clear()

    def test_scan_job_with_prices_mocked(self):
        calls = []
        hs, flat = path(HS, tail=2), path([(0, 50), (120, 50.5)])

        def prices(t):
            calls.append(t)
            if t == "CCC3":
                raise RuntimeError("provider down")
            return _payload(hs if t == "AAA3" else flat)(t)

        uni = {"code": "IBOV", "name": "Ibovespa", "tickers": ["AAA3", "BBB3", "CCC3"], "requested": 3,
               "truncated": False, "portfolio_date": "2024-06-01", "source": "TEST"}
        with mock.patch.object(cp, "scan_universe", return_value=uni):
            job = cp.start_scan("IBOV", days=250, swing="pct:5", period="MAX", prices_fn=prices, wait=True)
            self.assertEqual(job["status"], "done")
            self.assertEqual(job["progress"], {"done": 3, "total": 3})
            self.assertEqual([r["ticker"] for r in job["rows"]], ["AAA3", "BBB3", "CCC3"])
            top = job["rows"][0]["pattern"]
            self.assertIsNotNone(top)
            self.assertIn(top["type"], cp.TYPES)
            self.assertIsNone(job["rows"][1]["pattern"])
            self.assertIn("error", job["rows"][2])
            self.assertEqual(job["counts"], {"with_pattern": 1, "errors": 1, "scanned": 3})
            self.assertTrue(job["rows"][0]["hit_rate"]["in_sample"])
            n = len(calls)
            again = cp.start_scan("IBOV", days=250, swing="pct:5", period="MAX", prices_fn=prices, wait=True)
            self.assertEqual(len(calls), n)  # a finished scan is served again, not re-run
            self.assertEqual(again["started_at"], job["started_at"])
            cp.start_scan("IBOV", days=250, swing="pct:5", period="MAX", prices_fn=prices, refresh=True, wait=True)
            self.assertEqual(len(calls), 2 * n)
            # the state filter: only confirmed patterns within the window
            only = cp.start_scan("IBOV", days=250, state="forming", swing="pct:5", period="MAX", prices_fn=prices, wait=True)
            for r in only["rows"]:
                if r.get("pattern"):
                    self.assertEqual(r["pattern"]["state"], "forming")
            # days=1: the H&S broke out long before the last bar
            recent = cp.start_scan("IBOV", days=1, swing="pct:5", period="MAX", prices_fn=prices, wait=True)
            self.assertEqual(recent["counts"]["with_pattern"], 0)

    def test_scan_reports_progress_while_running(self):
        import threading
        gate = threading.Event()

        def prices(t):
            gate.wait(5)
            return _payload(path(HS))(t)

        uni = {"code": "IBOV", "name": "Ibovespa", "tickers": ["AAA3"], "requested": 1, "truncated": False,
               "portfolio_date": None, "source": "TEST"}
        with mock.patch.object(cp, "scan_universe", return_value=uni):
            job = cp.start_scan("IBOV", swing="pct:5", prices_fn=prices)
            self.assertEqual(job["status"], "running")
            self.assertEqual(job["progress"]["done"], 0)
            gate.set()
            done = cp.start_scan("IBOV", swing="pct:5", prices_fn=prices, wait=True)
            self.assertEqual(done["status"], "done")

    def test_scan_universe_fixtures_and_unknown(self):
        from personalbb_worker import config
        with mock.patch.object(config, "MODE", "fixtures"):
            u = cp.scan_universe(cp.universe_code("ibov"))
            self.assertEqual(u["tickers"], ["DEMO3"])
        self.assertEqual(cp.universe_code("SP500"), "SPX")
        self.assertEqual(cp.universe_code("ibov"), "IBOV")

    def test_scan_error_is_reported(self):
        with mock.patch.object(cp, "scan_universe", side_effect=LookupError("sem membros / no members")):
            job = cp.start_scan("IBOV", swing="pct:5", wait=True)
        self.assertEqual(job["status"], "error")
        self.assertIn("no members", job["error"]["en"])


if __name__ == "__main__":
    unittest.main()
