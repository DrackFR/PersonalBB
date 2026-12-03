"""Rust kernels of regimes.py (sidecar/native/src/regimes.rs): exact parity with the Python reference (native vs
native.python_only()), the Python fallback for inputs the kernels hand back (ints, NaN in a sort, odd shapes), the
same exceptions, and the native path really being taken. Skipped when the extension is not built."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import math
import random
import threading
import time
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from personalbb_worker import native
from personalbb_worker import regimes as R

NAT = native.module()
BUILT = unittest.skipUnless(NAT is not None, f"native kernels not built ({native.status()['reason']})")
NAN, INF = float("nan"), float("inf")


def regime_sim(T: int, seed: int, zeros_every: int = 0, spikes: tuple = ()) -> list[float]:
    """Three regimes (calm up, choppy, crash) with sticky switching (as in test_native)."""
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
    """Exact equality, NaN equal to NaN, zero signs and types compared (nested lists/dicts/tuples)."""
    if isinstance(a, float) and isinstance(b, float):
        return a == b and math.copysign(1, a) == math.copysign(1, b) or (math.isnan(a) and math.isnan(b))
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return type(a) is type(b) and len(a) == len(b) and all(same(p, q) for p, q in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


def outcome(fn, *args, **kw):
    try:
        return "ok", fn(*args, **kw)
    except Exception as e:  # noqa: BLE001 - the type is what is compared
        return "err", type(e)


def series():
    yield "plain-2520", regime_sim(2520, seed=11)
    yield "zeros-and-spikes", regime_sim(1500, seed=12, zeros_every=7, spikes=((100, 0.35), (900, -0.5)))
    yield "short-80", regime_sim(80, seed=13)
    yield "long-5000", regime_sim(5000, seed=14)
    yield "weekly-520", regime_sim(520, seed=15)
    yield "heavy-zeros", regime_sim(600, seed=16, zeros_every=2)
    yield "ties", [round(v, 3) for v in regime_sim(800, seed=17)]


def fit_grid(x: list) -> list[tuple[int, int]]:
    """(k, window) pairs the fit parity checks on a series."""
    return [(k, window) for k in (2, 3, 4, 5) for window in ((20,) if len(x) > 1000 or k != 3 else (8, 20))
            if len(x) >= 10 * k]


def analyse_grid(x: list) -> list[tuple[int, str]]:
    """(k, freq) pairs the analyse parity checks on a series."""
    return [(k, freq) for k in ((4,) if len(x) > 2000 else (2, 3, 5)) if len(x) >= 10 * k
            for freq in (("D", "W") if k == 3 else ("D",))]


# The bit-identical fit/analyse parity runs the pure-Python reference on every series: the long series take most of the
# time. xdist (--dist loadfile) runs one module per worker, so the series are spread over this module and three
# siblings that only hold those checks. SplitTest checks that every series is checked once, by an existing module.
FIT_SPLIT = {"test_native_regimes": ("short-80", "weekly-520", "heavy-zeros"),
             "test_native_regimes_long": ("long-5000",),
             "test_native_regimes_daily": ("plain-2520",),
             "test_native_regimes_ties": ("zeros-and-spikes", "ties")}
ANALYSE_SPLIT = {"test_native_regimes": ("short-80", "weekly-520", "heavy-zeros"),
                 "test_native_regimes_daily": ("plain-2520", "long-5000"),
                 "test_native_regimes_ties": ("zeros-and-spikes", "ties")}


@BUILT
class ParityCase(unittest.TestCase):
    def assert_parity(self, fn, *args, label="", **kw):
        with native.python_only():
            py = outcome(fn, *args, **kw)
        rs = outcome(fn, *args, **kw)
        self.assertEqual(py[0], rs[0], f"{label}: {py} vs {rs}")
        if py[0] == "ok":
            self.assertTrue(same(py[1], rs[1]), f"{label}: {str(py[1])[:200]} != {str(rs[1])[:200]}")
        else:
            self.assertIs(py[1], rs[1], label)
        return rs

    def check_fit(self, names):
        """fit: native == Python reference, bit for bit, on the named series over fit_grid."""
        names = set(names)
        for name, x in series():
            if name in names:
                for k, window in fit_grid(x):
                    self.assert_parity(R.fit, x, k, window=window, label=f"{name} k={k} w={window}")

    def check_analyse(self, names):
        """analyse (minus elapsed_ms): native == Python reference on the named series over analyse_grid."""
        names = set(names)
        for name, x in series():
            if name in names:
                ds, cs = price_path(x)
                for k, freq in analyse_grid(x):
                    with native.python_only():
                        py = strip(R.analyse(ds, cs, k, freq))
                    rs = strip(R.analyse(ds, cs, k, freq))
                    self.assertTrue(same(py, rs), f"{name} k={k} {freq}: " +
                                    ", ".join(key for key in py if not same(py[key], rs.get(key))))


class PrepareTest(ParityCase):
    def cases(self):
        yield from series()
        rng = random.Random(21)
        yield "empty", []
        yield "all-zero", [0.0] * 50
        yield "neg-zero", [-0.0, 0.0, 0.01, -0.02] * 10
        yield "one", [0.01]
        yield "two", [0.01, -0.03]
        yield "constant", [0.002] * 60                        # MAD 0, sd 0: unclipped
        yield "mad-zero", [0.002] * 60 + [0.5, -0.4]           # MAD 0: sd fallback
        yield "inf", [INF, 0.01, -0.02, 0.0, -INF] * 9
        yield "all-inf", [INF] * 9 + [0.01]
        yield "nan", [0.01, NAN, -0.02] * 10
        yield "ints", [0, 1, 2, -3] * 10
        yield "int-zero", [0] + regime_sim(50, seed=22)
        yield "bool", [True] + regime_sim(50, seed=23)
        yield "tuple", tuple(regime_sim(50, seed=24))
        yield "huge", [1e200, -1e200, 3e199] * 10
        yield "big-spread", [rng.gauss(0, 1) * 10 ** rng.randint(-8, 8) for _ in range(300)]

    def test_prepare(self):
        for name, x in self.cases():
            self.assert_parity(R.prepare, x, label=name)

    def test_prepare_kernel_and_observed_variance(self):
        for name, x in self.cases():
            got = NAT.regimes_prepare(x, R.CLIP_MADS)
            if got is None:
                continue
            xf, mask, n_obs, tv = got
            with native.python_only():
                self.assertTrue(same((xf, mask), R._prepare(x)), name)
                self.assertEqual(n_obs, sum(mask))
                py = outcome(R._observed_var, xf, mask, n_obs)
            if tv is None:
                self.assertTrue(n_obs == 0 or py[0] == "err", name)
            else:
                self.assertTrue(same(py, ("ok", tv)), (name, py, tv))
        self.assertIsNone(NAT.regimes_prepare([0.1, NAN], 10.0))
        self.assertIsNone(NAT.regimes_prepare([1, 2], 10.0))


class StartTest(ParityCase):
    def test_kmeans_start_and_init(self):
        extra = [("constant", [0.001] * 60), ("one", [0.01]), ("ints", [1, 2, 3] * 20), ("nan", [0.01, NAN] * 30),
                 ("huge", [1e200, -1e200] * 30), ("big", [1e160, -1e160] * 30)]
        for name, x in list(series()) + extra:
            for k in ((4,) if len(x) > 2000 else (1, 2, 3, 4, 5, 9, 0, -1)):
                for window in ((20,) if k < 1 else (1, 8, 20, 500, 0)):
                    self.assert_parity(R.kmeans_init, x, k, window, label=f"{name} k={k} w={window}")
                    if k >= 1 and window >= 1:
                        with native.python_only():
                            py = outcome(R._kmeans_start, x, k, window)
                        rs = outcome(NAT.regimes_kmeans_start, x, k, window)
                        if rs != ("ok", None):
                            self.assertTrue(same(py, rs), f"{name} k={k} w={window}")

    def test_rolling(self):
        for name, x in list(series()) + [("empty", []), ("one", [0.5]), ("inf", [INF, 1.0, 2.0])]:
            for w in (1, 2, 8, 20, 10000):
                with native.python_only():
                    py = R._rolling(x, w)
                self.assertTrue(same(py, NAT.regimes_rolling(x, w)), (name, w))
        self.assertIsNone(NAT.regimes_rolling([0.1], 0))
        self.assertIsNone(NAT.regimes_rolling([1], 3))

    def test_init_params(self):
        rng = random.Random(31)
        for name, x in series():
            for k in (1, 2, 3, 4, 5):
                labs = [R.kmeans_init(x, k), [rng.randrange(k) for _ in x], [0] * len(x), [k - 1] + [0] * (len(x) - 1)]
                for lab in labs:
                    for floor in (1e-8, 1e-14, 1.0):
                        self.assert_parity(R._init_params, x, k, lab, floor, label=f"{name} k={k}")
        odd = [([0.1, 0.2, 0.3], 2, [0, 2, 1], 1e-8), ([0.1, 0.2, 0.3], 2, [0, 1], 1e-8),
               ([0.1, 0.2], 2, [0, -1], 1e-8), ([], 2, [], 1e-8), ([0.1, 0.2], 0, [0, 0], 1e-8),
               ([1, 2, 3], 2, [0, 1, 1], 1e-8), ([0.1, 0.2, 0.3], 2, [0, 1, 1], 0), ([1e200, -1e200], 1, [0, 0], 1e-8),
               ([0.1, 0.2, 0.3], 2, [False, True, True], 1e-8)]
        for args in odd:
            self.assert_parity(R._init_params, *args, label=str(args))


class FitTest(ParityCase):
    def test_fit_bit_identical(self):
        self.check_fit(FIT_SPLIT["test_native_regimes"])  # the other series: test_native_regimes_*.py

    def test_fit_errors_and_fallbacks(self):
        x = regime_sim(400, seed=41)
        cases = {"few": x[:25], "few-nonzero": [0.0] * 380 + x[:20], "constant": [0.01] * 400,
                 "nan": x[:200] + [NAN] + x[200:], "inf": [INF] + x, "ints": [1, -1, 2, -2] * 100,
                 "int-zero": [0] + x, "none": [None] + x, "huge": [1e200, -1e200] * 200, "k1": x}
        for name, xs in cases.items():
            self.assert_parity(R.fit, xs, 1 if name == "k1" else 3, label=name)
        for max_iter in (0, 1, 3):
            self.assert_parity(R.fit, x, 3, max_iter=max_iter, tol=0, label=f"max_iter={max_iter}")

    def test_fit_takes_the_kernels(self):
        spies = {n: mock.patch.object(NAT, n, wraps=getattr(NAT, n)) for n in
                 ("regimes_prepare", "regimes_kmeans_start", "regimes_init_params", "hmm_kmeans", "hmm_em")}
        with mock.patch.object(R, "_prepare", side_effect=AssertionError), \
                mock.patch.object(R, "_kmeans_start", side_effect=AssertionError), \
                mock.patch.object(R, "_observed_var", side_effect=AssertionError):
            started = {n: p.start() for n, p in spies.items()}
            try:
                R.fit(regime_sim(400, seed=42), 3)
            finally:
                for p in spies.values():
                    p.stop()
        for n, spy in started.items():
            spy.assert_called_once()


class ViterbiTest(ParityCase):
    def test_viterbi(self):
        for name, x in series():
            for k in (2, 4):
                f = R.fit(x, k)
                args = (f["x_fit"], f["means"], f["vars"], f["A"], f["pi"])
                self.assert_parity(R.viterbi, *args, f["mask"], label=name)
                self.assert_parity(R.viterbi, *args, label=name + " no mask")
                self.assert_parity(R.viterbi, *args, None, label=name + " mask None")
        x = regime_sim(300, seed=51)
        A = [[0.9, 0.1, 0.0], [0.0, 1.0, 0.0], [0.3, 0.3, 0.4]]
        base = (x, [0.001, 0.0, -0.01], [1e-4, 4e-4, 1e-3], A, [1.0, 0.0, 0.0])
        mask = [0 if i % 5 == 0 else 1 for i in range(len(x))]
        odd = [base, base + (mask,), (x[:1],) + base[1:], ([0.0] * 10,) + base[1:] + ([0] * 10,),
               (x, [0.0], [1e-4], [[1.0]], [1.0]),
               (x, base[1], [1e-4, 0.0, 1e-3], A, base[4]), (x, base[1], [1e-4, -1.0, 1e-3], A, base[4]),
               (x, base[1], [1e-4, NAN, 1e-3], A, base[4]), (x, [0.0, NAN, 0.0], base[2], A, base[4]),
               ([1e200] + x,) + base[1:], ([INF] + x,) + base[1:], ([NAN] + x,) + base[1:],
               ([],) + base[1:], (x, [], [], [], []), (x, base[1], base[2][:2], A, base[4]),
               (x, base[1], base[2], A[:2], base[4]), (x, base[1], base[2], A, base[4][:2]),
               base + (mask[:10],), base + ([True] * len(x),), ([1, 2, 3],) + base[1:], (x, [0, 0, 0]) + base[2:],
               (x, base[1], base[2], [[1, 0, 0], [0, 1, 0], [0, 0, 1]], base[4])]
        for args in odd:
            self.assert_parity(R.viterbi, *args, label=str(args)[:80])

    def test_viterbi_kernel_is_used(self):
        f = R.fit(regime_sim(300, seed=52), 3)
        with mock.patch.object(NAT, "regimes_viterbi", wraps=NAT.regimes_viterbi) as spy:
            R.viterbi(f["x_fit"], f["means"], f["vars"], f["A"], f["pi"], f["mask"])
        spy.assert_called_once()
        self.assertIsNotNone(NAT.regimes_viterbi(f["x_fit"], f["means"], f["vars"], f["A"], f["pi"], f["mask"]))


def price_path(x: list[float], start=date(2014, 1, 2)):
    cs = [30.0]
    for r in x:
        cs.append(cs[-1] * math.exp(r))
    return [(start + timedelta(days=int(i * 1.45))).isoformat() for i in range(len(cs))], cs


def strip(d: dict) -> dict:
    return {k: v for k, v in d.items() if k != "elapsed_ms"}


class AnalyseTest(ParityCase):
    def test_analyse_bit_identical(self):
        self.check_analyse(ANALYSE_SPLIT["test_native_regimes"])  # the other series: test_native_regimes_*.py

    def test_summary(self):
        rng = random.Random(61)
        for T in (1, 2, 50):
            for k in (1, 2, 4):
                path = [rng.randrange(k) for _ in range(T)]
                gamma = [[rng.random() for _ in range(k)] for _ in range(T)]
                order = list(range(k))
                rng.shuffle(order)
                with native.python_only():
                    py = R._summary(path, order, gamma)
                self.assertTrue(same(py, NAT.regimes_summary(path, order, gamma)), (T, k))
        for args in (([0, 1], [0, 0], [[0.5, 0.5]] * 2), ([0, 2], [0, 1], [[0.5, 0.5]] * 2), ([], [0], []),
                     ([0, 1], [1, 0], [[0.5, 0.5]]), ([0, 1], [1, 0], [[0.5, 0.5], [1, 0.0]]),
                     ([True, 0], [1, 0], [[0.5, 0.5]] * 2), ([0, 1], [1, 0], [[0.5], [0.5]])):
            self.assertIsNone(NAT.regimes_summary(*args), args)

    def test_segments_and_dur_hist_numbers(self):
        rng = random.Random(62)
        for T in (0, 1, 2, 300):
            path = [rng.choice((0, 0, 0, 1, 2)) for _ in range(T)]
            ds, cs = price_path([rng.gauss(0, 0.01) for _ in range(T)])
            with native.python_only():
                py = R.segments(path, ds, cs)
            rs = NAT.regimes_segments(path, cs)
            self.assertEqual([(s["from"], s["to"], s["state"], s["periods"], s["return"]) for s in py],
                             [(ds[a + 1], ds[b], st, n, r) for a, b, st, n, r in rs])
        with self.assertRaises(ZeroDivisionError):
            NAT.regimes_segments([0, 1], [0.0, 1.0, 2.0])
        self.assertIsNone(NAT.regimes_segments([0, 1], [1.0, 2.0]))
        lengths = [rng.randint(1, 300) for _ in range(200)]
        for ls in (lengths, [], [0, -5, 1, 127, 126, 64, 63]):
            self.assertEqual([d["n"] for d in R.dur_hist(ls)], NAT.regimes_dur_hist(ls, R.DUR_BINS))

    def test_analyse_takes_the_kernels(self):
        ds, cs = price_path(regime_sim(500, seed=63))
        with mock.patch.object(R, "_summary", side_effect=AssertionError), \
                mock.patch.object(NAT, "regimes_viterbi", wraps=NAT.regimes_viterbi) as vit:
            R.analyse(ds, cs, 3)
        vit.assert_called_once()


class SplitTest(unittest.TestCase):
    def test_every_series_is_checked_once_by_an_existing_module(self):
        names = sorted(name for name, _ in series())
        for split in (FIT_SPLIT, ANALYSE_SPLIT):
            self.assertEqual(sorted(n for group in split.values() for n in group), names)
            for module in split:
                self.assertTrue(Path(__file__).with_name(module + ".py").is_file(), module)


@BUILT
class GilTest(unittest.TestCase):
    def test_viterbi_releases_the_gil(self):
        x = regime_sim(400000, seed=71)
        K = 5
        A = [[0.9 if i == j else 0.025 for j in range(K)] for i in range(K)]
        args = (x, [0.001, 0.0, -0.002, -0.01, 0.003], [5e-5, 2e-4, 6e-4, 1e-3, 1e-4], A, [0.2] * K)
        done, took = threading.Event(), [0.0]
        conv = [0.0]

        def run():
            t0 = time.perf_counter()
            NAT.regimes_viterbi(*args)
            took[0] = time.perf_counter() - t0
            done.set()

        t0 = time.perf_counter()
        NAT.regimes_rolling(x, 2)          # list conversions alone (GIL held), to subtract
        conv[0] = time.perf_counter() - t0
        th = threading.Thread(target=run)
        th.start()
        last, worst = time.perf_counter(), 0.0
        while not done.is_set():
            now = time.perf_counter()
            worst, last = max(worst, now - last), now
        th.join()
        self.assertGreater(took[0], 0.02)
        self.assertLess(worst, max(took[0] / 2, conv[0] * 3))


if __name__ == "__main__":
    unittest.main()
