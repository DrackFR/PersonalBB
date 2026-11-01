"""RRG, CORM, ANOM and DRAW (offline: synthetic series and injected price functions)."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import math
import random
import unittest
from datetime import date, timedelta

from personalbb_worker import anomalies as A
from personalbb_worker import corrmap as C
from personalbb_worker import drawsignal as D
from personalbb_worker import rrg as R


def bdays(n: int, start=date(2018, 1, 1)) -> list[str]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def walk(rets: list[float], p0=100.0) -> list[float]:
    out, p = [p0], p0
    for r in rets:
        p *= math.exp(r)
        out.append(p)
    return out


class CorrMapTest(unittest.TestCase):
    def test_parse_tickers(self):
        self.assertEqual(C.parse_tickers("petr4, VALE3 itub4;PETR4  ^BVSP bad!"), ["PETR4", "VALE3", "ITUB4", "^BVSP"])

    def test_distance(self):
        self.assertAlmostEqual(C.distance(1.0), 0.0)
        self.assertAlmostEqual(C.distance(-1.0), 1.0)
        self.assertAlmostEqual(C.distance(None), math.sqrt(0.5))

    def test_cluster_groups_blocks(self):
        # two blocks {0, 2} and {1, 3}: high ρ inside, ~0 across
        m = [[1, .1, .9, 0], [.1, 1, 0, .8], [.9, 0, 1, .05], [0, .8, .05, 1]]
        for method in C.METHODS:
            cl = C.cluster(m, method)
            o = cl["order"]
            self.assertEqual(sorted(o), [0, 1, 2, 3])
            self.assertEqual(abs(o.index(0) - o.index(2)), 1, method)
            self.assertEqual(abs(o.index(1) - o.index(3)), 1, method)
            self.assertEqual(len(cl["merges"]), 3)
            self.assertEqual(cl["merges"][0][:2], [0, 2])            # the closest pair merges first
            self.assertAlmostEqual(cl["merges"][0][2], C.distance(.9))
            self.assertEqual(cl["merges"][-1][3], 4)
            hs = [x[2] for x in cl["merges"]]
            self.assertEqual(hs, sorted(hs))                           # monotone for these linkages

    def test_linkage_heights_differ(self):
        m = [[1, .9, .2], [.9, 1, .6], [.2, .6, 1]]
        top = {k: C.cluster(m, k)["merges"][-1][2] for k in C.METHODS}
        self.assertAlmostEqual(top["single"], C.distance(.6))
        self.assertAlmostEqual(top["complete"], C.distance(.2))
        self.assertAlmostEqual(top["average"], (C.distance(.6) + C.distance(.2)) / 2)

    def test_analyse_and_missing(self):
        ds = bdays(300)
        rng = random.Random(3)
        base = [rng.gauss(0, .01) for _ in ds[1:]]
        a = walk(base)
        b = walk([x + rng.gauss(0, .002) for x in base])
        c = walk([rng.gauss(0, .01) for _ in ds[1:]])
        series = {"A": dict(zip(ds, a)), "B": dict(zip(ds, b)), "C": dict(zip(ds, c)), "D": {ds[0]: 1.0, ds[1]: 1.1}}
        out = C.analyse(series, "D", ds[0])
        self.assertIsNone(out["matrix"][0][3])                       # < 8 common returns: no ρ
        self.assertEqual(abs(out["order"].index(0) - out["order"].index(1)), 1)
        self.assertEqual({out["summary"]["max"]["a"], out["summary"]["max"]["b"]}, {"A", "B"})

    def test_load_closes_isolates_errors(self):
        def fn(t):
            if t == "BAD":
                raise LookupError("nope")
            return {"2024-01-02": 1.0}, "src"
        ok, err, src = C.load_closes(["X", "BAD"], fn)
        self.assertEqual(list(ok), ["X"])
        self.assertIn("BAD", err)
        self.assertEqual(src, {"X": "src"})


class RrgTest(unittest.TestCase):
    def setUp(self):
        self.ds = bdays(700)
        rng = random.Random(5)
        self.bench = dict(zip(self.ds, walk([rng.gauss(0, .01) for _ in self.ds[1:]])))

    def test_constant_ratio_has_no_points(self):
        sec = {d: 2 * v for d, v in self.bench.items()}             # RS constant: sd 0 → undefined
        self.assertEqual(R.rrg_series(sec, self.bench), [])

    def test_outperformer_leads(self):
        # steady outperformance that accelerates at the end → RS-Ratio and RS-Momentum above 100
        sec = {}
        for i, d in enumerate(self.ds):
            drift = 0.0002 * i + (0.00002 * (i - 600) ** 2 if i > 600 else 0)
            sec[d] = self.bench[d] * math.exp(drift)
        pts = R.rrg_series(sec, self.bench, "W", 14)
        self.assertTrue(pts)
        s = R.summarise(pts, sec, self.bench, 8)
        self.assertGreater(s["ratio"], 100)
        self.assertGreater(s["momentum"], 100)
        self.assertEqual(s["quadrant"], "leading")
        self.assertEqual(len(s["tail"]), 9)
        self.assertGreater(s["rel_13w"], 0)

    def test_quadrants(self):
        self.assertEqual(R.quadrant(101, 101), "leading")
        self.assertEqual(R.quadrant(101, 99), "weakening")
        self.assertEqual(R.quadrant(99, 99), "lagging")
        self.assertEqual(R.quadrant(99, 101), "improving")

    def test_zscore(self):
        z = R._zscore([1, 2, 3, 4, 5, None, 7], 3)
        self.assertEqual(z[:2], [None, None])
        self.assertAlmostEqual(z[2], 101.0)                           # (3 − 2) / sd(1,2,3) = 1
        self.assertIsNone(z[5])
        self.assertIsNone(z[6])                                       # the window holds a None

    def test_compute_short_history_error(self):
        sec = {d: self.bench[d] * 1.01 for d in self.ds[:40]}
        out = R.compute({"X": sec}, self.bench, "W", 14, 8)
        self.assertIn("error", out["X"])


class AnomTest(unittest.TestCase):
    def bars(self, n=120, last_ret=0.0, last_vol=1e6, open_gap=0.0, seed=7, sd=0.01):
        rng = random.Random(seed)
        ds = bdays(n)
        closes = walk([rng.gauss(0, sd) for _ in range(n - 2)] + [last_ret])
        out = []
        for i, (d, c) in enumerate(zip(ds, closes)):
            o = closes[i - 1] * (1 + open_gap) if i == n - 1 else c
            out.append({"date": d, "open": o, "close": c, "volume": last_vol if i == n - 1 else 1e6})
        return out

    def test_quiet_day(self):
        m = A.metrics(self.bars())
        self.assertAlmostEqual(m["relvol"], m["traded"] / m["adtv20"])
        self.assertLess(abs(m["z"]), 1e-9)
        self.assertEqual(A.flag(m, A.DEFAULTS)["flags"], [])

    def test_big_move_volume_gap(self):
        m = A.metrics(self.bars(last_ret=-0.08, last_vol=5e6, open_gap=-0.05))
        self.assertLess(m["z"], -5)
        self.assertGreater(m["relvol"], 4)
        self.assertAlmostEqual(m["gap"], -0.05, places=9)
        f = A.flag(m, A.DEFAULTS)
        self.assertEqual(set(f["flags"]), {"z_down", "volume", "gap_down", "vol_jump"})

    def test_ex_dividend_not_a_gap(self):
        b = self.bars()
        # 2 % dividend: every bar before the last is adjusted down; the open drops with the raw close
        for x in b[:-1]:
            x["adj_close"] = x["close"] * 0.98
        b[-1]["open"] = b[-2]["close"] * 0.98
        b[-1]["close"] = b[-1]["open"]
        m = A.metrics(b)
        self.assertAlmostEqual(m["gap"], 0.0, places=9)
        self.assertAlmostEqual(m["ret"], 0.0, places=9)

    def test_short_history(self):
        with self.assertRaises(ValueError):
            A.metrics(self.bars(n=30))

    def test_rank_and_stale(self):
        def prices(t):
            if t == "ERR":
                raise LookupError("x")
            b = self.bars(last_ret=0.09 if t == "BIG" else 0.0, seed=sum(map(ord, t)))
            if t == "OLD":
                b = b[:-3]
            return {"security": {"ticker": t}, "bars": b, "sources": ["test"]}
        rows = A.scan(["BIG", "Q1", "Q2", "Q3", "Q4", "OLD", "ERR"], prices)
        out = A.rank(rows, A.DEFAULTS)
        self.assertEqual(out["rows"][0]["ticker"], "BIG")
        self.assertIn("z_up", out["rows"][0]["flags"])
        self.assertEqual([r["ticker"] for r in out["stale"]], ["OLD"])
        self.assertEqual([r["ticker"] for r in out["errors"]], ["ERR"])

    def test_threshold_validation(self):
        with self.assertRaises(ValueError):
            A._thr({"z": "-1"})
        self.assertEqual(A._thr({"z": "3"})["z"], 3.0)


class DrawTest(unittest.TestCase):
    def test_expanding_pct(self):
        p = D.expanding_pct([3, 1, None, 2, 5], 2)
        self.assertEqual(p[0], None)
        self.assertAlmostEqual(p[1], 50.0)                            # 1 among {1, 3}
        self.assertIsNone(p[2])
        self.assertAlmostEqual(p[3], 200 / 3)                         # 2 among {1, 2, 3}
        self.assertAlmostEqual(p[4], 100.0)

    def test_forward_dd(self):
        f = D.forward_dd([100, 90, 95, 80, 120], 2)
        self.assertAlmostEqual(f[0], -0.10)
        self.assertAlmostEqual(f[1], 80 / 90 - 1)
        self.assertAlmostEqual(f[2], 80 / 95 - 1)
        self.assertEqual(f[3:], [None, None])

    def test_curve_score_and_level(self):
        self.assertEqual(D.curve_score(80), 0.0)
        self.assertEqual(D.curve_score(0), 50.0)
        self.assertEqual(D.curve_score(-75), 100.0)
        self.assertIsNone(D.curve_score(None))
        self.assertEqual(D.level(80)["key"], "high")
        self.assertEqual(D.level(39.9)["key"], "low")
        self.assertIsNone(D.level(None))

    def test_asof_strict(self):
        on = D.asof([("2024-01-02", 1.0), ("2024-01-04", 2.0)], strict=True)
        self.assertIsNone(on("2024-01-02"))
        self.assertEqual(on("2024-01-04"), 1.0)
        self.assertEqual(on("2024-01-05"), 2.0)

    def test_evaluate_perfect_signal(self):
        scores = [90 if i % 10 < 3 else 10 for i in range(200)]
        fdd = [-0.2 if s == 90 else -0.01 for s in scores]
        ev = D.evaluate(scores, fdd, 0.10, 5)
        self.assertAlmostEqual(ev["base_rate"], 0.3)
        t70 = next(x for x in ev["thresholds"] if x["threshold"] == 70)
        self.assertEqual(t70["hit_rate"], 1.0)
        self.assertAlmostEqual(t70["lift"], 1 / 0.3)
        self.assertEqual(t70["coverage"], 1.0)
        e70 = next(x for x in ev["episodes"] if x["threshold"] == 70)
        self.assertEqual(e70["episodes"], 20)                          # runs 10 apart > horizon 5
        self.assertEqual(ev["buckets"][-1]["hit_rate"], 1.0)

    def test_build_offline(self):
        n = 700
        ds = bdays(n)
        rng = random.Random(9)
        cs = walk([rng.gauss(0.0003, 0.012) for _ in range(n - 1)])
        garch = {"dates": ds[1:], "vol": [20 + 10 * math.sin(i / 40) for i in range(n - 1)], "now": 25.0,
                 "as_of": ds[-1], "percentile": 60.0, "source": "test"}
        hmm = ([0.2] * (n - 1), {"current": "alta"})
        credit = ([(d, 3 + (i % 50) / 25) for i, d in enumerate(ds[300:])], {"source": "t", "first": ds[300]})
        curve = ([(d, -40.0) for d in ds[-30:]], {"source": "t", "first": ds[-30], "n": 30})
        out = D.build("X", ds, cs, garch, hmm, credit, curve, horizon=20, dd=5.0)
        self.assertEqual([c["key"] for c in out["components"]], ["vol", "hmm", "momentum", "credit", "curve"])
        self.assertTrue(all(c["available"] for c in out["components"]))
        self.assertEqual(out["components"][-1]["score"], 90.0)
        self.assertEqual(len(out["history"]), n)
        last = out["history"][-1]
        self.assertIsNone(last[3])                                     # no forward window at the end
        self.assertEqual(last[4], 5)
        self.assertAlmostEqual(out["score"], sum(out["components_history"][k][-1] for k in out["used_now"]) / 5, places=1)
        self.assertGreater(out["eval"]["n"], 0)
        # missing sources are reported, not invented
        out2 = D.build("X", ds, cs, "falhou", "falhou", "sem chave", None)
        keys = {c["key"]: c for c in out2["components"]}
        self.assertFalse(keys["vol"]["available"])
        self.assertEqual(keys["credit"]["error"], "sem chave")
        self.assertNotIn("curve", keys)
        self.assertEqual(out2["used_now"], ["momentum"])


if __name__ == "__main__":
    unittest.main()
