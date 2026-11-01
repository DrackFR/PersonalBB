"""REGM Gaussian HMM (offline, simulated series): parameter recovery, labelling, scaling stability, timing."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import math
import random
import time
import unittest
from datetime import date, timedelta

from personalbb_worker import regimes as R


def simulate(T, mus, sds, P, seed=11):
    rng = random.Random(seed)
    s, x, st = 0, [], []
    for _ in range(T):
        x.append(rng.gauss(mus[s], sds[s]))
        st.append(s)
        u, acc = rng.random(), 0.0
        for j, p in enumerate(P[s]):
            acc += p
            if u < acc:
                s = j
                break
    return x, st


def prices(x, p0=100.0):
    d0 = date(2010, 1, 4)
    dates, closes, p = [d0.isoformat()], [p0], p0
    for i, r in enumerate(x):
        p *= math.exp(r)
        dates.append((d0 + timedelta(days=i + 1)).isoformat())
        closes.append(p)
    return dates, closes


class RegimesTest(unittest.TestCase):
    def test_recovers_two_separated_regimes(self):
        x, st = simulate(3000, [0.001, -0.003], [0.008, 0.03], [[0.98, 0.02], [0.05, 0.95]])
        f = R.fit(x, 2)
        lo = min(range(2), key=lambda j: f["vars"][j])
        hi = 1 - lo
        self.assertAlmostEqual(math.sqrt(f["vars"][lo]), 0.008, delta=0.001)
        self.assertAlmostEqual(math.sqrt(f["vars"][hi]), 0.03, delta=0.003)
        self.assertAlmostEqual(f["means"][lo], 0.001, delta=0.0006)
        self.assertAlmostEqual(f["A"][lo][lo], 0.98, delta=0.015)
        self.assertAlmostEqual(f["A"][hi][hi], 0.95, delta=0.03)
        self.assertTrue(f["converged"])
        path = R.viterbi(x, f["means"], f["vars"], f["A"], f["pi"])
        hit = sum(1 for p, s in zip(path, st) if (p == lo) == (s == 0)) / len(st)
        self.assertGreater(hit, 0.93)
        for g in f["gamma"][::97]:
            self.assertAlmostEqual(sum(g), 1.0, places=9)

    def test_scaling_stable_on_5000_points_and_fast(self):
        x, _ = simulate(5000, [0.0008, 0.0, -0.001, -0.006], [0.007, 0.012, 0.02, 0.045],
                        [[0.97, 0.02, 0.008, 0.002], [0.02, 0.96, 0.015, 0.005], [0.01, 0.02, 0.95, 0.02], [0.01, 0.02, 0.07, 0.9]], seed=5)
        t0 = time.perf_counter()
        dates, closes = prices(x)
        d = R.analyse(dates, closes, 4, "D")
        dt = time.perf_counter() - t0
        self.assertTrue(math.isfinite(d["ll"]) and math.isfinite(d["bic"]))
        self.assertEqual(d["n"], 5000)
        self.assertEqual(len(d["path"]), 5000)
        self.assertLessEqual(d["iterations"], R.MAX_ITER)
        for row in d["transition"]:
            self.assertAlmostEqual(sum(row), 1.0, places=9)
        self.assertAlmostEqual(sum(d["current"]["probs"]), 1.0, places=9)
        self.assertAlmostEqual(sum(s["share"] for s in d["states"]), 1.0, places=9)
        self.assertEqual(sum(s["periods"] for s in d["segments"]), 5000)
        self.assertEqual(d["segments"][-1]["to"], dates[-1])
        self.assertLess(dt, 10.0, f"5,000-point K=4 fit took {dt:.2f}s")  # ~1 s on a laptop; generous for CI

    def test_outlier_does_not_take_a_state(self):
        # one unadjusted 4:1 split (ln 0.25 ≈ -1.39) must not get a state of its own
        x, _ = simulate(5000, [0.0008, 0.0, -0.001, -0.006], [0.007, 0.012, 0.02, 0.045],
                        [[0.97, 0.02, 0.008, 0.002], [0.02, 0.96, 0.015, 0.005], [0.01, 0.02, 0.95, 0.02], [0.01, 0.02, 0.07, 0.9]], seed=5)
        x[2500] = -1.5
        dates, closes = prices(x)
        d = R.analyse(dates, closes, 4, "D")
        T = d["n"]
        for s in d["states"]:
            self.assertGreater(s["share_prob"] * T, 0.01 * T, s)
            self.assertLess(abs(s["mu"]), 0.05, s)
        # segment price returns still use the unclipped path
        seg = next(sg for sg in d["segments"] if sg["from"] <= dates[2501] <= sg["to"])
        i0, i1 = dates.index(seg["from"]) - 1, dates.index(seg["to"])
        self.assertAlmostEqual(seg["return"], closes[i1] / closes[i0] - 1)

    def test_zero_returns_are_missing_not_a_state(self):
        for seed in (1, 2, 3):
            rng = random.Random(seed)
            x = [0.0 if rng.random() < 0.15 else rng.gauss(0.0003, 0.02) for _ in range(2500)]
            d = R.analyse(*prices(x), 4, "D")
            for s in d["states"]:
                self.assertGreater(s["sigma"], 0.2 * 0.02, s)   # no near-floor σ state soaking up the zero days
                if s["segments"]:
                    self.assertGreater(s["avg_segment_days"], 1.6, s)
            self.assertTrue(all(isinstance(s["active"], bool) for s in d["states"]))

    def test_ll_never_decreases_much(self):
        x, _ = simulate(1500, [0.001, -0.002, 0.0], [0.01, 0.025, 0.015], [[0.95, 0.03, 0.02], [0.05, 0.9, 0.05], [0.03, 0.03, 0.94]], seed=3)
        lls = [R.fit(x, 3, max_iter=n, tol=0)["ll"] for n in (1, 3, 10, 30)]
        for a, b in zip(lls, lls[1:]):
            self.assertGreaterEqual(b, a - 1e-6)

    def test_labels(self):
        # K=4: highest vol with a negative mean is Crash; then Alta (top mean), Baixa (lowest), Lateral
        self.assertEqual(R.label_states([0.001, 0.0002, -0.0005, -0.004], [0.01, 0.008, 0.015, 0.04]),
                         ["alta", "lateral", "baixa", "crash"])
        # most volatile state rallies: no crash, two laterals numbered by mean
        self.assertEqual(R.label_states([0.003, 0.0002, -0.0005, 0.0001], [0.04, 0.008, 0.015, 0.01]),
                         ["alta", "lateral1", "baixa", "lateral2"])
        self.assertEqual(R.label_states([-0.002, 0.001], [0.03, 0.01]), ["baixa", "alta"])  # K=2: no crash rule
        self.assertEqual(R.label_states([0.001, -0.001, -0.003], [0.01, 0.012, 0.05]), ["alta", "baixa", "crash"])

    def test_payload_order_and_segments(self):
        x, _ = simulate(1200, [0.001, -0.003], [0.008, 0.03], [[0.98, 0.02], [0.05, 0.95]], seed=8)
        dates, closes = prices(x)
        d = R.analyse(dates, closes, 2, "W")
        self.assertEqual([s["key"] for s in d["states"]], ["alta", "baixa"])
        self.assertEqual(d["days_per_period"], 5)
        s0 = d["states"][0]
        self.assertAlmostEqual(s0["duration_days"], 5 * s0["duration_periods"])
        seg = d["segments"][0]
        i0, i1 = dates.index(seg["from"]) - 1, dates.index(seg["to"])
        self.assertAlmostEqual(seg["return"], closes[i1] / closes[i0] - 1)
        for s in d["states"]:
            self.assertEqual(sum(b["n"] for b in s["dur_hist"]), s["segments"])

    def test_edge_cases(self):
        with self.assertRaises(ValueError):
            R.fit([0.01, -0.01] * 5, 4)          # too short
        with self.assertRaises(ValueError):
            R.fit([0.0] * 500, 2)                # no variation
        with self.assertRaises(ValueError):
            R.h_regm({"k": "9"}, "PETR4")         # k out of range (validated before any fetch)
        with self.assertRaises(ValueError):
            R.h_regm({"freq": "M"}, "PETR4")


if __name__ == "__main__":
    unittest.main()
