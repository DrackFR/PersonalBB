"""Rust kernels of garch.py (sidecar/native/src/garch.rs): exact parity with the Python reference (native vs
native.python_only()), the Python fallback for inputs the kernels hand back (ints, NaN in a sort), the same
exceptions, and the native path really being taken. Skipped when the extension is not built."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import math
import random
import threading
import time
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import garch, native

NAT = native.module()
BUILT = unittest.skipUnless(NAT is not None, f"native kernels not built ({native.status()['reason']})")
NAN, INF = float("nan"), float("inf")


def garch_sim(n: int, omega: float, alpha: float, beta: float, seed: int, df: float | None = None) -> list[float]:
    """GARCH(1,1) returns; Student-t shocks (unit variance) when df is given (as in test_native)."""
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


def same(a, b) -> bool:
    """Exact equality, NaN equal to NaN, same types (nested lists/dicts/tuples)."""
    if isinstance(a, float) and isinstance(b, float):
        return a == b and math.copysign(1, a) == math.copysign(1, b) or (math.isnan(a) and math.isnan(b))
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return type(a) is type(b) and len(a) == len(b) and all(same(p, q) for p, q in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


def outcome(fn, *args):
    """("ok", result) or ("err", exception type)."""
    try:
        return "ok", fn(*args)
    except Exception as e:  # noqa: BLE001 - the type is what is compared
        return "err", type(e)


@BUILT
class ParityCase(unittest.TestCase):
    def assert_parity(self, fn, *args, label=""):
        with native.python_only():
            py = outcome(fn, *args)
        rs = outcome(fn, *args)
        self.assertEqual(py[0], rs[0], f"{label}: {py} vs {rs}")
        if py[0] == "ok":
            self.assertTrue(same(py[1], rs[1]), f"{label}: {str(py[1])[:200]} != {str(rs[1])[:200]}")
        else:
            self.assertIs(py[1], rs[1], label)
        return rs


def series_cases():
    yield "sim-120", garch_sim(120, 0.05e-4, 0.08, 0.9, seed=1)
    yield "sim-500", garch_sim(500, 0.02e-4, 0.05, 0.94, seed=2)
    yield "sim-2520", garch_sim(2520, 0.01e-4, 0.1, 0.88, seed=3)
    yield "near-integrated", garch_sim(2520, 0.002e-4, 0.03, 0.9695, seed=4)
    yield "student-t", garch_sim(3000, 0.03e-4, 0.12, 0.85, seed=5, df=5)
    yield "iid", [random.Random(6).gauss(0, 0.01) for _ in range(400)]
    yield "zeros", [0.0 if i % 9 == 0 else v for i, v in enumerate(garch_sim(1500, 0.02e-4, 0.07, 0.91, seed=7))]
    yield "tiny-scale", [x * 1e-6 for x in garch_sim(300, 0.02e-4, 0.07, 0.91, seed=8)]
    yield "huge-scale", [x * 1e6 for x in garch_sim(300, 0.02e-4, 0.07, 0.91, seed=9)]
    yield "one-spike", [0.001] * 200 + [0.5] + [-0.001] * 200
    yield "two-values", [0.01, -0.01] * 100
    yield "negative-drift", [v - 0.01 for v in garch_sim(400, 0.02e-4, 0.07, 0.91, seed=10)]


class GarchFitTest(ParityCase):
    def test_fit_bit_identical(self):
        for name, rets in series_cases():
            self.assert_parity(garch.fit, rets, label=name)

    def test_fit_errors_and_non_finite_inputs(self):
        base = garch_sim(300, 0.02e-4, 0.07, 0.91, seed=11)
        cases = {"short": base[:119], "constant": [0.0] * 500, "nan": base[:150] + [NAN] + base[150:],
                 "inf": base[:150] + [INF] + base[150:], "-inf": [-INF] + base, "ints": [1, -1] * 100,
                 "bools": [True, False] * 100, "mixed-int": [0] + base, "tuple": tuple(base)}
        for name, rets in cases.items():
            self.assert_parity(garch.fit, rets, label=name)

    def test_search_kernel_matches_python_search(self):
        rng = random.Random(12)
        for n in (1, 5, 120, 1000):
            e2 = [rng.random() * 4 for _ in range(n)]
            var = sum(e2) / n
            for v in (var, var * 3, 1e-6, 1e6):
                with native.python_only():
                    py = garch._search(e2, v)
                rs = NAT.GarchSeries(e2).fit(v)
                self.assertTrue(same(py, rs), (n, v, py, rs))

    def test_nan_in_a_sort_falls_back_to_python(self):
        e2 = [1.0, NAN, 2.0] * 50
        self.assertIsNone(NAT.GarchSeries(e2).fit(1.0))
        self.assertIsNone(NAT.GarchSeries([1.0] * 50).fit(NAN))
        self.assert_parity(garch.fit, [NAN] * 200, label="all-nan")

    def test_fit_takes_the_native_search(self):
        with mock.patch.object(garch, "_search", side_effect=AssertionError("python search ran")):
            garch.fit(garch_sim(300, 0.02e-4, 0.08, 0.9, seed=13))
        with mock.patch.object(NAT, "GarchSeries", wraps=NAT.GarchSeries) as spy:
            garch.fit(garch_sim(300, 0.02e-4, 0.08, 0.9, seed=14))
        spy.assert_called_once()


class GarchFilterTest(ParityCase):
    def test_filter_next(self):
        rng = random.Random(21)
        rets = [rng.gauss(0, 0.02) for _ in range(2520)]
        params = [(0.0004, 2e-6, 0.08, 0.9, 1e-4), (0.0, 0.0, 0.0, 0.0, 0.0), (-0.01, 1e-5, 0.2, 0.79, 4e-4),
                  (NAN, 1e-6, 0.1, 0.8, 1e-4), (0.0, INF, 0.1, 0.8, 1e-4), (0.0, 1e-6, 0.1, 0.8, NAN)]
        lists = [rets, [], [0.01], [NAN, 0.01], [INF, -INF], [1e200, 0.0], [-1.3e154, 1.4e154],
                 [1, 2, 3], [0.01, 2], [True, 0.5]]
        for r in lists:
            for p in params:
                self.assert_parity(garch.filter_next, r, *p, label=f"{r[:3]} {p}")
        self.assert_parity(garch.filter_next, rets, 0, 1e-6, 0.1, 0.8, 1e-4, label="int mu")
        self.assert_parity(garch.filter_next, rets, 0.0, 1e-6, 0.1, 0.8, 1, label="int h0")

    def test_filter_next_routes_to_the_kernel(self):
        with mock.patch.object(NAT, "garch_filter_next", wraps=NAT.garch_filter_next) as spy:
            garch.filter_next([0.01, -0.02], 0.0, 1e-6, 0.1, 0.8, 1e-4)
        spy.assert_called_once()
        self.assertIsNotNone(NAT.garch_filter_next([0.01, -0.02], 0.0, 1e-6, 0.1, 0.8, 1e-4))
        self.assertIsNone(NAT.garch_filter_next([1, 2], 0.0, 1e-6, 0.1, 0.8, 1e-4))

    def test_realised(self):
        rng = random.Random(22)
        rets = [rng.gauss(0, 0.015) for _ in range(800)]
        for window in (2, 3, 5, 21, 63, 799, 800, 801, 1, 0, -1, 21.0, True):
            for r in (rets, [], [0.01] * 30, [0.0] * 30, [1e-12, -1e-12] * 20, [NAN] + rets[:40], [INF] + rets[:40],
                      [1e200] * 30, [1, 2, 3] * 10):
                self.assert_parity(garch.realised, r, window, label=f"w={window!r} {r[:2]}")
        self.assertIsNotNone(NAT.garch_realised(rets, 21))
        self.assertIsNone(NAT.garch_realised(rets, 1))

    def test_histogram(self):
        rng = random.Random(23)
        xs = [rng.gauss(20, 5) for _ in range(2520)]
        lo, hi = min(xs), max(xs)
        for bins in (1, 2, 30, 40, 0, -1, 3.0):
            for args in ((xs, lo, hi), (xs, lo + 3, hi - 3), (xs, 5.0, 5.0), (xs, hi, lo), ([], 0.0, 1.0),
                         ([NAN], 0.0, 1.0), ([INF], 0.0, 1.0), ([-INF], 0.0, 1.0), ([1.0], NAN, 2.0),
                         ([1, 2, 3], 0.0, 4.0), ([0.5, 1.5], 0, 2), ([-0.0, 0.0, 1e300], -1e300, 1e300)):
                self.assert_parity(garch.histogram, *args, bins, label=f"bins={bins!r} {str(args)[:60]}")


class GarchSmallTest(ParityCase):
    def test_quantile(self):
        for xs in ([1.5], [1.0, 2.0], [0.1, 0.4, 0.9, 7.0, 7.5], sorted(random.Random(31).random() for _ in range(99)),
                   [-INF, 0.0, INF], [NAN, 1.0]):
            for q in (0.0, 0.5, 0.85, 1.0, 0.123, -0.25, -0.5, -1.0, -2.0, 1.5, 3.0, NAN, INF, -INF, 1e300):
                py = outcome(garch.quantile, xs, q)
                rs = outcome(NAT.garch_quantile, xs, q)
                self.assertEqual(py[0], rs[0], (xs, q, py, rs))
                self.assertTrue(same(py[1], rs[1]) if py[0] == "ok" else py[1] is rs[1], (xs, q, py, rs))
        with self.assertRaises(ValueError):
            NAT.garch_quantile([], 0.5)

    def test_half_life_state_of_forecast(self):
        for p in (0.5, 0.98, 0.9999, 1.0, 0.0, -0.1, 1.2, 1e-300, NAN, INF):
            self.assertTrue(same(garch.half_life(p), NAT.garch_half_life(p)), p)
        for x in (1.0, 2.0, 3.0, 3.1, NAN, -INF, INF):
            self.assertEqual(garch.state_of(x, 2.0, 3.0), NAT.garch_state_of(x, 2.0, 3.0))
        for h1, w, p in ((1e-4, 2e-6, 0.97), (1e-4, 2e-6, 1.0), (1e-4, 2e-6, 1.3), (0.0, 0.0, 0.5),
                         (-1e-4, 1e-6, 0.9), (1e-4, 1e-6, 0.0), (1e-4, 1e-6, -0.5), (1e-4, 1e-6, -1e20), (NAN, 1e-6, 0.9),
                         (INF, 1e-6, 0.9), (1e-4, 1e-6, NAN)):
            for horizon in (0, 1, 30):
                py = outcome(garch.forecast, h1, w, p, horizon)
                rs = outcome(NAT.garch_forecast, h1, w, p, horizon)
                self.assertEqual(py[0], rs[0], (h1, w, p, py, rs))
                if py[0] == "ok":
                    rows = [(d["k"], d["vol"], d["avg"]) for d in py[1]]
                    self.assertTrue(same(rows, rs[1]), (h1, w, p))
                else:
                    self.assertIs(py[1], rs[1])


def price_path(n: int, seed: int, start=date(2012, 1, 2)):
    rets = garch_sim(n, 0.02e-4, 0.08, 0.9, seed=seed)
    cs = [50.0]
    for r in rets:
        cs.append(cs[-1] * math.exp(r))
    ds = [(start + timedelta(days=int(i * 1.45))).isoformat() for i in range(n + 1)]
    return ds, cs


class GarchAnalyseTest(ParityCase):
    def test_analyse_bit_identical(self):
        for n, seed in ((121, 41), (600, 42), (2520, 43), (5000, 44)):
            ds, cs = price_path(n, seed)
            self.assert_parity(garch.analyse, ds, cs, label=f"n={n}")
        ds, cs = price_path(800, 45)
        gaps = [None if i % 50 == 7 else (0.0 if i % 61 == 3 else c) for i, c in enumerate(cs)]
        self.assert_parity(garch.analyse, ds, gaps, label="gaps")
        self.assert_parity(garch.analyse, ds, [round(c, 1) for c in cs], label="flat steps")
        self.assert_parity(garch.analyse, ds[:100], cs[:100], label="short")
        self.assert_parity(garch.analyse, ds, [100.0] * len(cs), label="constant")
        self.assert_parity(garch.analyse, ds, [int(c * 100) for c in cs], label="int closes")
        odd = ["2019-ab" if i % 2 else "ãé9" + d for i, d in enumerate(ds)]
        self.assert_parity(garch.analyse, odd, cs, label="non-ISO dates")

    def test_analyse_core_direct(self):
        ds, cs = price_path(1000, 46)
        rets = [math.log(b / a) for a, b in zip(cs, cs[1:])]
        p = garch.fit(rets)
        base = (rets, ds[1:], p["mu"], p["omega"], p["alpha"], p["beta"], p["sample_var"], p["persistence"])
        variants = [base, base[:7] + (1.0,), base[:7] + (1.5,), base[:3] + (-1.0,) + base[4:],
                    base[:6] + (NAN,) + base[7:], (rets[:1],) + (ds[1:2],) + base[2:]]
        for args in variants:
            with native.python_only():
                py = outcome(garch._analyse_core, *args)
            rs = outcome(NAT.garch_analyse_core, *args)
            if rs == ("ok", None):           # handed back: a NaN in the vol series
                self.assertTrue(any(math.isnan(v) for v in py[1][0][0]) if py[0] == "ok" else True)
                continue
            self.assertEqual(py[0], rs[0], (args[2:], py, rs))
            self.assertTrue(same(py[1], rs[1]) if py[0] == "ok" else py[1] is rs[1], args[2:])
        self.assertIsNone(NAT.garch_analyse_core(*((rets[:-1],) + base[1:])))        # lengths differ
        self.assertIsNone(NAT.garch_analyse_core(*((rets, [1] * len(rets)) + base[2:])))  # non-str dates

    def test_vol_state(self):
        ds, cs = price_path(2520, 47)
        g = garch.analyse(ds, cs)
        rng = random.Random(48)
        cases = [g["vol"], g["vol"][:2], [5.0, 5.0], [5.0] * 100, [1.0, 2.0, 3.0], [3.0, 2.0, 1.0] * 30,
                 [rng.choice((10.0, 20.0, 30.0)) for _ in range(500)], [NAN] + g["vol"][:50],
                 [1, 2, 3, 4], [0.5, 2], [INF, -INF, 0.0, 1.0], g["vol"][:1]]
        for vol in cases:
            self.assert_parity(garch.vol_state, g["dates"][:len(vol)], vol, label=str(vol[:4]))

    def test_analyse_and_vol_state_take_the_kernels(self):
        ds, cs = price_path(400, 49)
        with mock.patch.object(garch, "_analyse_core", side_effect=AssertionError("python core ran")), \
                mock.patch.object(garch, "_vol_state_core", side_effect=AssertionError("python core ran")), \
                mock.patch.object(garch, "_search", side_effect=AssertionError("python search ran")):
            g = garch.analyse(ds, cs)
            garch.vol_state(g["dates"], g["vol"])


@BUILT
class GarchGilTest(unittest.TestCase):
    def test_fit_releases_the_gil(self):
        e2 = [x * x * 1e4 for x in garch_sim(20000, 0.02e-4, 0.08, 0.9, seed=51)] * 5
        series = NAT.GarchSeries(e2)
        var = sum(e2) / len(e2)
        done = threading.Event()
        took = [0.0]

        def run():
            t0 = time.perf_counter()
            series.fit(var)
            took[0] = time.perf_counter() - t0
            done.set()

        th = threading.Thread(target=run)
        th.start()
        last, worst = time.perf_counter(), 0.0
        while not done.is_set():
            now = time.perf_counter()
            worst, last = max(worst, now - last), now
        th.join()
        self.assertGreater(took[0], 0.05)
        self.assertLess(worst, took[0] / 2)


if __name__ == "__main__":
    unittest.main()
