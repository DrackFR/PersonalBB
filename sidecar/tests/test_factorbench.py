"""BENCH (factorbench.py): ranks, Spearman IC, quantile buckets, turnover, costs, summaries and the overfitting block —
offline, on hand-made cross-sections (no loader, no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import random
import unittest
from unittest import mock

from personalbb_worker import apidoc, app, factorbench as B, factors, native


def months(n, start="2015-01"):
    out, m = [], start
    for _ in range(n):
        out.append(m)
        m = factors.month_add(m, 1)
    return out


def synth(M=72, N=40, strength=0.5, seed=7):
    """sig[m][i] and rets[h][m][i]: the next-month return = strength × standardised signal + noise; the signal of a
    name drifts slowly (persistent ranks)."""
    rnd = random.Random(seed)
    base = [rnd.gauss(0, 1) for _ in range(N)]
    sig, r1 = [], []
    for _ in range(M):
        base = [0.9 * b + 0.44 * rnd.gauss(0, 1) for b in base]
        sig.append(list(base))
        r1.append([0.01 * (strength * b + rnd.gauss(0, 1)) for b in base])
    rets = [r1] + [[[(1 + x) ** h - 1 if x is not None else None for x in row] for row in r1] for h in B.HORIZONS[1:]]
    return sig, rets


class Kernels(unittest.TestCase):
    def test_ranks_average_ties(self):
        self.assertEqual(B.ranks([10.0, 30.0, 20.0, 30.0]), [1.0, 3.5, 2.0, 3.5])
        self.assertEqual(B.ranks([]), [])
        self.assertEqual(B.ranks([5.0, 5.0, 5.0]), [2.0, 2.0, 2.0])

    def test_spearman(self):
        self.assertAlmostEqual(B.spearman([1.0, 2.0, 3.0, 4.0], [10.0, 20.0, 40.0, 80.0]), 1.0)
        self.assertAlmostEqual(B.spearman([1.0, 2.0, 3.0, 4.0], [4.0, 3.0, 2.0, 1.0]), -1.0)
        self.assertAlmostEqual(B.spearman([1.0, 2.0, 3.0, 4.0, 5.0], [2.0, 1.0, 4.0, 3.0, 5.0]), 0.8)
        self.assertIsNone(B.spearman([1.0, 2.0], [2.0, 1.0]))              # fewer than 3 points
        self.assertIsNone(B.spearman([1.0, 1.0, 1.0], [1.0, 2.0, 3.0]))    # no variation: undefined, never 0

    def test_buckets_equal_counts_and_missing(self):
        sig = [0.5, None, 0.1, 0.9, 0.3, 0.7, 0.2]
        self.assertEqual(B.buckets(sig, 3), [1, None, 0, 2, 1, 2, 0])
        self.assertEqual(B.buckets([1.0, 1.0, 1.0, 1.0], 2), [0, 0, 1, 1])  # ties cut by position, deterministically
        self.assertEqual(B.buckets([None, None], 5), [None, None])

    def test_factor_stats_on_a_known_cross_section(self):
        N = 20
        sig = [[float(i) for i in range(N)], [float(i) for i in range(N)], [float(N - i) for i in range(N)]]
        up = [0.01 * i for i in range(N)]
        rets = [[up, up, up]] + [[up, up, up]] * (len(B.HORIZONS) - 1)
        st = B.factor_stats(sig, rets, 5, min_names=20)
        self.assertEqual([round(x, 12) for x in st["ic"][0]], [1.0, 1.0, -1.0])
        self.assertEqual(st["n"], [20, 20, 20])
        self.assertAlmostEqual(st["qret"][0][0], 0.015)        # names 0..3
        self.assertAlmostEqual(st["qret"][0][4], 0.175)        # names 16..19
        self.assertEqual((st["turn_top"][0], st["turn_top"][1], st["turn_top"][2]), (None, 0.0, 1.0))   # ranks flipped: all new
        self.assertEqual(st["turn_bot"][2], 1.0)
        self.assertAlmostEqual(st["rank_ac"][1], 1.0)
        self.assertAlmostEqual(st["rank_ac"][2], -1.0)

    def test_thin_months_give_nothing_and_reset_the_turnover(self):
        sig, rets = synth(M=6, N=30)
        sig[2] = [None] * 30
        for h in range(len(rets)):
            rets[h][4] = [None] * 30
        st = B.factor_stats(sig, rets, 5, min_names=20)
        self.assertEqual((st["qret"][2], st["ic"][0][2], st["n"][2]), (None, None, 0))
        self.assertIsNone(st["turn_top"][3])                   # the month after a gap has no previous bucket
        self.assertIsNone(st["rank_ac"][3])
        self.assertIsNone(st["qret"][4])
        self.assertIsNotNone(st["qret"][5])

    def test_horizon_ic_uses_the_names_with_that_return(self):
        sig, rets = synth(M=3, N=30)
        rets[1][0] = [None] * 30                                # no 3-month return at month 0
        rets[2][1] = [x if i < 10 else None for i, x in enumerate(rets[2][1])]   # only 10 names: below min_names
        st = B.factor_stats(sig, rets, 5, min_names=20)
        self.assertIsNotNone(st["ic"][0][0])
        self.assertIsNone(st["ic"][1][0])
        self.assertIsNone(st["ic"][2][1])

    def test_kernel_matches_the_reference_with_and_without_the_extension(self):
        sig, rets = synth(M=40, N=35)
        sig[5][3] = None
        rets[0][9][4] = None
        ref = B.factor_stats(sig, rets, 5, 20)
        self.assertEqual(B._kernel(sig, rets, 5, 20), ref)
        with native.python_only():
            self.assertEqual(B._kernel(sig, rets, 5, 20), ref)


class Summaries(unittest.TestCase):
    def test_a_real_signal_shows_up_and_a_random_one_does_not(self):
        hold = months(72)
        sig, rets = synth(strength=0.6)
        good = B.summarise("MOM", hold, B.factor_stats(sig, rets, 5), 5, 20)
        self.assertGreater(good["ic"]["mean"], 0.1)
        self.assertGreater(good["ic"]["t"], 4)
        self.assertGreater(good["ic"]["hit"], 0.7)
        self.assertGreater(good["monotonic"], 0.8)
        self.assertGreater(good["gross"]["sharpe"], 1)
        self.assertLess(good["net"]["ann"], good["gross"]["ann"])            # costs always cost
        self.assertTrue(0 < good["turn_top"] < 1)
        self.assertGreater(good["rank_ac"], 0.5)
        self.assertEqual(len(good["series"]["curve"]), 72)
        self.assertEqual([d["h"] for d in good["decay"]], list(B.HORIZONS))
        self.assertIsNone(good["decay"][1].get("t"))                         # overlapping horizons carry no t
        sig0, rets0 = synth(strength=0.0, seed=11)
        none = B.summarise("REV", hold, B.factor_stats(sig0, rets0, 5), 5, 20)
        self.assertLess(abs(none["ic"]["t"]), 3)

    def test_cost_arithmetic(self):
        hold = months(3)
        st = {"ic": [[0.1, 0.1, 0.1]] * len(B.HORIZONS), "n": [30, 30, 30], "qret": [[0.0, 0.02], [0.0, 0.02], [0.0, 0.02]],
              "turn_top": [None, 0.5, 0.0], "turn_bot": [None, 0.25, 0.0], "rank_ac": [None, 0.9, 0.9]}
        r = B.summarise("X", hold, st, 2, 100)                                # 100 bps = 1% per unit traded
        self.assertEqual(r["series"]["ls"], [0.02, 0.02, 0.02])
        self.assertAlmostEqual(r["series"]["net"][0], 0.02 - 0.01 * 2.0)      # first month builds both legs
        self.assertAlmostEqual(r["series"]["net"][1], 0.02 - 0.01 * 0.75)
        self.assertAlmostEqual(r["series"]["net"][2], 0.02)
        self.assertIsNone(r["monotonic"])                                     # two buckets: no monotonicity
        self.assertAlmostEqual(r["qmeans"][1], 0.24)

    def test_perf_and_curve(self):
        p = B.perf([0.10, -0.50, 0.10])
        self.assertAlmostEqual(p["max_dd"], -0.5)
        self.assertAlmostEqual(p["total"], 1.1 * 0.5 * 1.1 - 1)
        self.assertEqual(B.perf([])["sharpe"], None)
        self.assertEqual(B.curve([0.1, None, 0.1])[1], None)
        self.assertAlmostEqual(B.curve([0.1, None, 0.1])[2], 1.21)

    def test_overfitting_block(self):
        hold = months(96)
        rows = []
        for k, (sid, strength) in enumerate((("A", 0.6), ("B", 0.0), ("C", 0.0), ("D", 0.1))):
            sig, rets = synth(M=96, strength=strength, seed=20 + k)
            rows.append(B.summarise(sid, hold, B.factor_stats(sig, rets, 5), 5, 0))
        of = B.overfitting(rows)
        self.assertEqual(of["trials"], 4)
        a = of["per_signal"]["A"]
        self.assertGreater(a["psr"], 0.95)
        self.assertLess(a["dsr"], a["psr"])                                   # deflating for 4 trials never raises it
        self.assertGreater(a["sr0"], 0)
        self.assertTrue(0 <= of["pbo"]["pbo"] <= 1)
        self.assertEqual(of["pbo"]["signals"], ["A", "B", "C", "D"])
        short = B.overfitting([{**rows[0], "months": 10}])
        self.assertEqual((short["trials"], short["pbo"]), (0, None))


def fake_inputs(M=40, N=30, seed=3):
    """load_inputs' shape, by hand: month points with a persistent 'vol' and prices that follow it."""
    rnd = random.Random(seed)
    ms = months(M + 13, "2018-01")
    tickers = [f"T{i:02d}3" for i in range(N)]
    points, fund = {}, {}
    for i, t in enumerate(tickers):
        tr, pts, fd = 100.0, {}, {}
        q = rnd.gauss(0, 1)
        for m in ms:
            tr *= 1 + 0.01 * (0.5 * q + rnd.gauss(0, 1))
            pts[m] = {"tr": tr, "close": tr / 2, "date": f"{m}-28", "n": 250, "vol": 0.2 + 0.01 * i}
            fd[m] = {"mcap": 1e9 * (i + 1), "bp": 0.5 + 0.05 * q, "ep": 0.08 + 0.01 * q}
        points[t], fund[t] = pts, fd
    use = ms[12:]
    return {"months": use, "month_end": {m: f"{m}-28" for m in ms}, "points": points, "fund": fund, "members": {m: set(tickers) for m in use},
            "ends": None, "mcap": {}, "close_now": {}, "universe": N, "fund_stats": {}, "errors": [], "notes": [], "cvm_notes": []}


class Run(unittest.TestCase):
    def test_matrices_and_signal_orientation(self):
        x = fake_inputs()
        form, tickers, sig, rets = B.matrices(x, B.SIGNAL_IDS)
        self.assertEqual((len(form), len(tickers), len(rets)), (len(x["months"]) - 1, 30, len(B.HORIZONS)))
        self.assertEqual(sig["LOWVOL"][0][0], -0.2)                           # low volatility ranks high
        self.assertEqual(sig["SIZE"][0][0], -1e9)                             # small ranks high
        self.assertIsNotNone(sig["MOM"][0][0])                                # 12 months of points before the window
        self.assertIsNone(rets[3][-1][0])                                     # no 12-month return near the end
        self.assertIsNotNone(rets[0][-1][0])
        p = x["points"][tickers[0]]
        m = form[0]
        self.assertAlmostEqual(rets[1][0][0], p[factors.month_add(m, 3)]["tr"] / p[m]["tr"] - 1)
        x["members"][form[0]] = set(tickers[:5])                              # not a member that month: no signal, no return
        _, _, sig2, rets2 = B.matrices(x, ["MOM"])
        self.assertIsNone(sig2["MOM"][0][10])
        self.assertIsNone(rets2[0][0][10])
        with self.assertRaises(ValueError):
            B.signal_values("NOPE", p, {"bp": 1}, m, None, None)

    def test_run_and_route(self):
        x = fake_inputs()
        out = B.run(100, 3, "TODAY", 5, 20, inputs=x)
        self.assertEqual({r["id"] for r in out["signals"]}, set(B.SIGNAL_IDS))
        ts = [abs(r["ic"]["t"]) for r in out["signals"] if r["ic"]["t"] is not None]
        self.assertEqual(ts, sorted(ts, reverse=True))                        # strongest evidence first
        self.assertTrue(any("survivorship" in n for n in out["notes"]))
        self.assertEqual(out["overfit"]["trials"], len([r for r in out["signals"] if r["overfit"]]))
        self.assertTrue(all(math.isfinite(r["gross"]["sharpe"]) for r in out["signals"] if r["gross"]["sharpe"] is not None))
        with mock.patch.object(B, "run", return_value={"signals": []}) as run:
            first = B.h_bench({"n": "60", "window": "5y", "mode": "today", "quantiles": "3", "cost": "0"})
            again = B.h_bench({"n": "60", "window": "5y", "mode": "today", "quantiles": "3", "cost": "0"})
        run.assert_called_once_with(60, 5, "TODAY", 3, 0.0)
        self.assertEqual((first["cached"], again["cached"]), (False, True))
        for bad in ({"window": "2Y"}, {"mode": "X"}, {"quantiles": "4"}, {"cost": "x"}, {"cost": "500"}):
            with self.assertRaises(ValueError):
                B.h_bench(bad)

    def test_routes_are_documented(self):
        self.assertEqual(apidoc.audit([B]), [])
        if "factorbench" in app.ROUTE_MODULES:
            self.assertIn(r"^/api/bench$", [p for p, _ in app.ROUTES_GET])


if __name__ == "__main__":
    unittest.main()
