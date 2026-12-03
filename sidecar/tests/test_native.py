"""Rust kernels (sidecar/native through native.py): exact parity with the Python reference, the switches that turn them
off, the native path really being taken, and the GIL being released while they run.

The parity tests need the extension (scripts/build-native.ps1) and are skipped without it — the Linux CI job runs
the pure-Python path, the Windows job builds the extension and runs these."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import math
import os
import random
import threading
import time
import unittest
from unittest import mock

from personalbb_worker import garch, native
from personalbb_worker import regimes as R

import test_native_regimes as TR  # shares the regime_sim series (module import: its test classes are not re-collected)

NAT = native.module()
BUILT = unittest.skipUnless(NAT is not None, f"native kernels not built ({native.status()['reason']})")


def garch_sim(n: int, omega: float, alpha: float, beta: float, seed: int, df: float | None = None) -> list[float]:
    """GARCH(1,1) returns; Student-t shocks (unit variance) when df is given."""
    rng = random.Random(seed)
    h, out = omega / (1 - alpha - beta), []
    for _ in range(n):
        z = rng.gauss(0, 1)
        if df:
            z = z / math.sqrt(sum(rng.gauss(0, 1) ** 2 for _ in range(int(df))) / df) * math.sqrt((df - 2) / df)
        r = math.sqrt(h) * z
        out.append(r)
        h = omega + alpha * r * r + beta * h
    return out


def regime_sim(T: int, seed: int, zeros_every: int = 0, spikes: tuple = ()) -> list[float]:
    """Three regimes (calm up, choppy, crash) with sticky switching; optional zero returns and spikes."""
    rng = random.Random(seed)
    mus, sds = (0.0008, 0.0, -0.004), (0.007, 0.014, 0.035)
    P = ((0.98, 0.015, 0.005), (0.02, 0.97, 0.01), (0.03, 0.07, 0.9))
    s, x = 0, []
    for t in range(T):
        x.append(0.0 if zeros_every and t % zeros_every == 0 else rng.gauss(mus[s], sds[s]))
        u, acc = rng.random(), 0.0
        for j, p in enumerate(P[s]):
            acc += p
            if u < acc:
                s = j
                break
    for i, v in spikes:
        x[i] = v
    return x


def same(a, b) -> bool:
    """Exact equality, NaN equal to NaN (nested lists/dicts/tuples)."""
    if isinstance(a, float) and isinstance(b, float):
        return a == b or (math.isnan(a) and math.isnan(b))
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(same(p, q) for p, q in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


def first_diff(a: dict, b: dict) -> str:
    return ", ".join(f"{k}: {a[k]!r:.80} != {b[k]!r:.80}" for k in a if not same(a[k], b.get(k)))


class LoaderTest(unittest.TestCase):
    def test_python_only_turns_the_kernels_off_and_nests(self):
        with native.python_only():
            self.assertIsNone(native.module())
            with native.python_only():
                self.assertIsNone(native.module())
            self.assertIsNone(native.module())
        self.assertIs(native.module(), NAT)

    def test_environment_switch(self):
        for off in ("0", "off", "false"):
            with mock.patch.dict(os.environ, {"PERSONALBB_NATIVE": off}):
                self.assertIsNone(native.module())
                st = native.status()
                self.assertTrue(st["disabled"])
                self.assertFalse(st["available"])
        with mock.patch.dict(os.environ, {"PERSONALBB_NATIVE": "1"}):  # on again: back to whatever the build allows
            self.assertEqual(native.module() is not None, native.status()["reason"] == "ok")
            self.assertFalse(native.status()["disabled"])

    def test_status_says_why(self):
        st = native.status()
        self.assertEqual(set(st), {"available", "disabled", "reason", "abi", "version", "file", "kernels"})
        self.assertEqual(st["available"], NAT is not None and not st["disabled"])
        if NAT is None:
            self.assertNotEqual(st["reason"], "ok")

    @BUILT
    def test_a_build_with_another_abi_is_refused(self):
        saved = native._loaded, native._mod, native._reason
        try:
            native._loaded, native._mod = False, None
            with mock.patch.object(native, "ABI_VERSION", native.ABI_VERSION + 1):
                self.assertIsNone(native.module())
                self.assertIn("stale build", native.status()["reason"])
        finally:
            native._loaded, native._mod, native._reason = saved

    def test_fits_work_without_the_kernels(self):
        with native.python_only():
            g = garch.fit(garch_sim(600, 0.02e-4, 0.08, 0.9, seed=3))
            h = R.fit(regime_sim(600, seed=3), 3)
        self.assertEqual(g["method"], "qmle")
        self.assertEqual(len(h["gamma"]), 600)


@BUILT
class GarchParityTest(unittest.TestCase):
    def test_nll_bit_identical(self):
        rng = random.Random(7)
        cases = [[], [0.0], [4.0], [rng.random() * 3 for _ in range(2520)],
                 [x * x for x in garch_sim(3000, 0.05, 0.1, 0.85, seed=1, df=4)],
                 [1e-12] * 50 + [1e6] + [0.5] * 50, [float("nan"), 1.0, 2.0]]
        params = [(0.05, 0.1, 0.85, 1.0), (1e-6, 0.03, 0.9699, 0.4), (0.0, 0.0, 0.0, 1.0),   # h → 0: the inf exit
                  (2.0, 0.5, 0.0, 1e-301), (0.01, 0.15, 0.84, 1e300), (1e-3, 0.06, 0.93, 2.5)]
        for e2 in cases:
            series = NAT.GarchSeries(e2)
            self.assertEqual(len(series), len(e2))
            for w, a, b, h0 in params:
                py, rs = garch.nll(w, a, b, e2, h0), series.nll(w, a, b, h0)
                self.assertTrue(same(py, rs), (len(e2), w, a, b, h0, py, rs))

    def test_fit_bit_identical(self):
        series = [garch_sim(120, 0.05e-4, 0.08, 0.9, seed=1), garch_sim(500, 0.02e-4, 0.05, 0.94, seed=2),
                  garch_sim(2520, 0.01e-4, 0.1, 0.88, seed=3), garch_sim(2520, 0.002e-4, 0.03, 0.9695, seed=4),
                  garch_sim(5000, 0.03e-4, 0.12, 0.85, seed=5, df=5), [x * 1e-3 for x in garch_sim(800, 1.0, 0.1, 0.8, 6)],
                  [0.0 if i % 9 == 0 else v for i, v in enumerate(garch_sim(1500, 0.02e-4, 0.07, 0.91, seed=7))],
                  regime_sim(2520, seed=8)]
        for rets in series:
            with native.python_only():
                py = garch.fit(rets)
            rs = garch.fit(rets)
            self.assertTrue(same(py, rs), f"n={len(rets)}: {first_diff(py, rs)}")

    def test_fit_uses_the_kernel(self):
        with mock.patch.object(NAT, "GarchSeries", wraps=NAT.GarchSeries) as spy:
            garch.fit(garch_sim(300, 0.02e-4, 0.08, 0.9, seed=9))
        spy.assert_called_once()


@BUILT
class HmmParityTest(unittest.TestCase):
    def series(self):
        yield "plain-2520", regime_sim(2520, seed=11)
        yield "zeros-and-spikes", regime_sim(1500, seed=12, zeros_every=7, spikes=((100, 0.35), (900, -0.5)))
        yield "short-80", regime_sim(80, seed=13)
        yield "long-5000", regime_sim(5000, seed=14)
        yield "garch-like", garch_sim(2000, 0.02e-4, 0.1, 0.88, seed=15)

    def test_kmeans_bit_identical(self):
        for name, x in self.series():
            for k in (2, 3, 4, 5):
                for window in (8, 20):
                    with native.python_only():
                        py = R.kmeans_init(x, k, window)
                    self.assertEqual(py, R.kmeans_init(x, k, window), (name, k, window))

    def test_fit_bit_identical(self):
        # The series that test_native_regimes (and its _long/_daily/_ties siblings) also fits are checked there with the
        # same R.fit(x, k) calls (window 20 is the default) and a stricter equality: computing the slow pure-Python
        # reference fits twice would only double the time. The guard below keeps that true.
        theirs = dict(TR.series())
        for name, x in self.series():
            if name in theirs and theirs[name] == x:
                self.assertTrue(all((k, 20) in TR.fit_grid(x) for k in (2, 3, 4, 5) if len(x) >= 10 * k), name)
                self.assertIn(name, [n for group in TR.FIT_SPLIT.values() for n in group])
                continue
            for k in (2, 3, 4, 5):
                if len(x) < 10 * k:
                    continue
                with native.python_only():
                    py = R.fit(x, k)
                rs = R.fit(x, k)
                self.assertTrue(same(py, rs), f"{name} k={k}: {first_diff(py, rs)}")

    def test_iteration_limits_and_zero_tolerance(self):
        x = regime_sim(1200, seed=21, zeros_every=11)
        for max_iter in (0, 1, 3, 30):
            with native.python_only():
                py = R.fit(x, 3, max_iter=max_iter, tol=0)
            rs = R.fit(x, 3, max_iter=max_iter, tol=0)
            self.assertTrue(same(py, rs), f"max_iter={max_iter}: {first_diff(py, rs)}")
            self.assertEqual(rs["iterations"], max_iter)

    def test_errors_match_python(self):
        x = regime_sim(200, seed=22)
        mask = [1] * len(x)
        A = [[0.9, 0.1], [0.1, 0.9]]
        with self.assertRaises(ZeroDivisionError):                    # a zero variance: 0.5 / v
            R._em(x, mask, [0.0, 0.01], [0.0, 1e-4], A, [0.5, 0.5], 1e-8, 5, 1e-5)
        with self.assertRaises(ZeroDivisionError):
            NAT.hmm_em(x, mask, [0.0, 0.01], [0.0, 1e-4], A, [0.5, 0.5], 1e-8, 5, 1e-5)
        with self.assertRaises(ValueError):                           # a negative variance: math.sqrt
            R._em(x, mask, [0.0, 0.01], [-1e-4, 1e-4], A, [0.5, 0.5], 1e-8, 5, 1e-5)
        with self.assertRaises(ValueError):
            NAT.hmm_em(x, mask, [0.0, 0.01], [-1e-4, 1e-4], A, [0.5, 0.5], 1e-8, 5, 1e-5)
        with self.assertRaises(ValueError):                           # shapes that disagree on K
            NAT.hmm_em(x, mask, [0.0], [1e-4, 1e-4], A, [0.5, 0.5], 1e-8, 5, 1e-5)

    def test_fit_uses_the_kernels(self):
        with mock.patch.object(NAT, "hmm_em", wraps=NAT.hmm_em) as em, \
                mock.patch.object(NAT, "hmm_kmeans", wraps=NAT.hmm_kmeans) as km:
            R.fit(regime_sim(400, seed=23), 3)
        em.assert_called_once()
        km.assert_called_once()


@BUILT
class ConcurrencyTest(unittest.TestCase):
    @staticmethod
    def longest_stall(call) -> tuple[float, float]:
        """(longest pause of this thread's loop while `call` runs on another thread, the call's duration). A call
        that holds the GIL stalls this thread for about its whole duration; one that releases it, for at most a few
        switch intervals (5 ms)."""
        started, done, took = threading.Event(), threading.Event(), [0.0]

        def run():
            started.set()
            t0 = time.perf_counter()
            call()
            took[0] = time.perf_counter() - t0
            done.set()

        th = threading.Thread(target=run)
        th.start()
        started.wait()
        last = time.perf_counter()
        worst = 0.0
        while not done.is_set():
            now = time.perf_counter()
            worst, last = max(worst, now - last), now
        th.join()
        return worst, took[0]

    def test_kernels_release_the_gil(self):
        x = regime_sim(40000, seed=31)
        mask = [1] * len(x)
        A = [[0.9 if i == j else 0.1 / 3 for j in range(4)] for i in range(4)]
        em = lambda: NAT.hmm_em(x, mask, [0.001, 0.0, -0.002, -0.01], [5e-5, 2e-4, 6e-4, 1e-3], A, [0.25] * 4,
                                1e-8, 15, 0.0)
        series = NAT.GarchSeries([v * v for v in x] * 50)
        nll = lambda: [series.nll(1e-6, 0.08, 0.9, 1e-4) for _ in range(8)]
        for name, call in (("hmm_em", em), ("GarchSeries.nll", nll)):
            stall, took = self.longest_stall(call)
            self.assertGreater(took, 0.05, f"{name}: too short to tell")
            self.assertLess(stall, took / 2, f"{name}: this thread stalled {stall:.3f} s of a {took:.3f} s call")

    def test_stall_probe_detects_a_call_that_holds_the_gil(self):
        big = [0.5] * 5_000_000  # list → Vec<f64> extraction runs with the GIL held
        stall, took = self.longest_stall(lambda: [NAT.GarchSeries(big) for _ in range(4)])
        self.assertGreater(took, 0.05)
        self.assertGreater(stall, took / 8)

    def test_parallel_fits_match_sequential(self):
        xs = [regime_sim(1500, seed=40 + i) for i in range(4)]
        want = [R.fit(x, 4) for x in xs]
        got = [None] * len(xs)

        def work(i):
            got[i] = R.fit(xs[i], 4)

        threads = [threading.Thread(target=work, args=(i,)) for i in range(len(xs))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        for w, g in zip(want, got):
            self.assertTrue(same(w, g))


@BUILT
class PyRandomParityTest(unittest.TestCase):
    """pyrand.rs is random.Random(int seed) draw for draw (the Monte Carlo kernels rely on it)."""

    def test_stream_equals_random_random(self):
        mixes = (["random"], ["gauss"], ["gauss", "random", "7", "2520", "1"], ["4294967296", "5000000000", "gauss"])
        for seed in (0, 1, 7, 20251110, 2 ** 32 - 1, 2 ** 32, 2 ** 40 + 5, -3, 2 ** 70 + 1):
            for kinds in mixes:
                rng = random.Random(seed)
                want = []
                for i in range(2000):
                    k = kinds[i % len(kinds)]
                    want.append(rng.random() if k == "random" else rng.gauss(0, 1) if k == "gauss"
                                else float(rng.randrange(int(k))))
                self.assertEqual(NAT._pyrandom_stream(seed, kinds, 2000), want, (seed, kinds))

    def test_empty_range_raises_like_python(self):
        with self.assertRaises(ValueError):
            NAT._pyrandom_stream(1, ["0"], 1)


if __name__ == "__main__":
    unittest.main()
