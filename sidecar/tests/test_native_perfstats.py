"""perfstats Rust kernels (sidecar/native/src/perfstats.rs): exact parity with the Python reference on random and
edge inputs, the same exceptions, the fallback to Python outside the twinned domain, and the native path being
taken. Skipped when the extension is not built."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import math
import random
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import native
from personalbb_worker import perfstats as P

NAT = native.module()
BUILT = unittest.skipUnless(NAT is not None and hasattr(NAT, "perfstats_summary"),
                            f"perfstats kernels not built ({native.status()['reason']})")


def same(a, b) -> bool:
    """Exact equality, NaN equal to NaN, same types and dict key order (nested)."""
    if isinstance(a, float) and isinstance(b, float):
        return a == b and math.copysign(1, a) == math.copysign(1, b) or (math.isnan(a) and math.isnan(b))
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return type(a) is type(b) and len(a) == len(b) and all(same(p, q) for p, q in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return list(a) == list(b) and all(same(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


def outcome(f, *args):
    try:
        return ("ok", f(*args))
    except Exception as e:  # noqa: BLE001 - the exception itself is what is compared
        return ("err", type(e), str(e))


def both(f, *args):
    nat = outcome(f, *args)
    with native.python_only():
        ref = outcome(f, *args)
    return nat, ref


def dates_from(n, start=date(2019, 12, 20), step=1):
    return [(start + timedelta(days=i * step)).isoformat() for i in range(n)]


def walk(rng, n, vol=0.01, start=100.0):
    v, x = [], start
    for _ in range(n):
        v.append(x)
        x *= 1 + rng.gauss(0.0003, vol)
    return v


def cases(seed=7):
    """(dates, values, rf, bench) tuples: random walks of many sizes plus edge shapes."""
    rng = random.Random(seed)
    out = []
    for n in (2, 3, 4, 5, 6, 10, 23, 64, 260, 800):
        for k in range(3):
            v = walk(rng, n, vol=(0.002, 0.01, 0.05)[k])
            d = dates_from(n, step=(1, 1, 3)[k])
            rf = [1.0 * (1.0003 ** i) for i in range(n)] if k != 1 else None
            b = walk(rng, n) if k != 2 else None
            if b and n > 4:
                for i in rng.sample(range(n), max(1, n // 7)):
                    b[i] = None
                b[rng.randrange(n)] = 0
            out.append((d, v, rf, b))
    d7 = dates_from(7)
    out += [
        (d7, [100, 110, 99, 88, 121, 120, 132], None, None),           # ints (the existing test's curve)
        (d7, [100, 101, 99, 102, 104, 103, 105], None, [100, 101, 99, 102, 104, 103, 105]),
        (d7, [5.0] * 7, None, [5.0] * 7),                                # constant
        (d7, [1.0, 0.0, 2.0, 0.0, 3.0, 1.5, 1.0], None, None),          # zeros inside
        (d7, [1.0, -1.0, 2.0, -3.0, 3.0, 1.5, 1.0], None, None),        # negative values
        (d7, [-1.0, -2.0, -0.5, -0.25, -3.0, -1.0, -2.0], None, None),  # all negative
        (d7, [1.0, -1.0, 2.0, 0.5, 3.0, 1.5, -0.2], None, None),        # negative last value
        (d7, [1.0, 2.0, float("nan"), 3.0, 1.0, 2.0, 2.5], None, None),
        (d7, [1.0, 2.0, float("inf"), 3.0, 1.0, 2.0, 2.5], None, None),
        (d7, [float("inf"), 1.0, float("inf"), 3.0, float("nan"), 2.0, 2.5], None, None),
        (d7, [1.0, 1e-300, 1e300, 1.0, 2.0, 3.0, 4.0], None, None),      # inf returns
        (d7, [1.0, 1e200, 1.0, 2.0, 3.0, 4.0, 5.0], None, None),         # (v - m) ** 2 overflows: OverflowError
        (d7, [1.0, 1.0 + 2 ** -40, 1.0, 1.0, 1.0, 1.0, 1e-200], None, None),
        (dates_from(3), [1.0, 1e3, 1e9], None, None),                   # cagr power overflows
        (d7, [-1.0, 2.0, 1.0, 3.0, 2.0, 1.0, 1.0], None, None),          # negative ** fraction: complex, fallback
        (d7, [1.0, 1.0 + 1e-170, 1.0, 1.0 + 1e-170, 1.0, 1.0, 1.0], None, None),
        (d7, [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0], [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], None),  # rf zeros
        (d7, [1.0, 2.0, 1.0, 2.0, 1.0, 2.0, 1.0], [1, 1, 1, 1, 1, 1, 1], [0, 0, 1.0, 2.0, 0, 0, None]),
        (d7, [1.0, True, 2.0, 3.0, 4.0, 5.0, 6.0], None, None),           # bool: fallback
        (d7, [1.0, 2 ** 60, 2.0, 3.0, 4.0, 5.0, 6.0], None, None),        # big int: fallback
        (d7[::-1], [1.0, 2.0, 1.5, 2.0, 1.0, 2.0, 3.0], None, None),     # descending dates
        (dates_from(2), [1.0, 1.0], None, None),
        (dates_from(2), [2.0, 1.0], None, [1.0, 2.0]),
        (["2024-01-31", "2024-02-29", "2024-02-01", "2025-01-01", "2024-03-15"], [1.0, 1.1, 1.2, 0.9, 1.3], None, None),
        (["2024-01-01", "2024-1-02", "2024-01-03"], [1.0, 1.1, 1.2], None, None),           # not strict: fallback
        (["2024-01-01", "2024-02-30", "2024-03-01"], [1.0, 1.1, 1.2], None, None),          # invalid date
        (["2024-01-01T00:00", "2024-01-02T00:00", "2024-01-03"], [1.0, 1.1, 1.2], None, None),
        (dates_from(5), [1.0, 1.1, 1.2], None, None),                                      # length mismatch
        (dates_from(3), (1.0, 1.1, 1.2), None, None),                                      # tuple
    ]
    return out


@BUILT
class SummaryParity(unittest.TestCase):
    def check(self, *args):
        nat, ref = both(P.summary, *args)
        self.assertTrue(same(nat, ref), f"{args!r:.300}\nnative {nat!r:.400}\npython {ref!r:.400}")

    def test_random_and_edge_curves(self):
        for d, v, rf, b in cases():
            for periods in (252, 12, 365.0, 0):
                self.check(d, v, rf, b, periods)

    def test_bad_periods_and_short(self):
        d, v = dates_from(6), [1.0, 1.2, 0.9, 1.1, 1.3, 1.25]
        for periods in (-1, None, "252", True, 2 ** 60, float("nan"), float("inf")):
            self.check(d, v, None, None, periods)
        self.check(["2024-01-01"], [1.0], None, None, 252)
        self.check(dates_from(3), [0.0, 1.0, 2.0], None, None, 252)

    def test_more_than_1000_drawdowns(self):
        n = 4000
        v = [100.0 + (i % 3 == 1) * -1.0 + i * 0.001 for i in range(n)]
        self.check(dates_from(n), v, None, None, 252)

    def test_native_path_is_taken(self):
        d, v, rf, b = cases()[10]
        with mock.patch.object(P, "_summary_py", side_effect=AssertionError("python path")):
            P.summary(d, v, rf, b)


@BUILT
class DrawdownsMonthlyParity(unittest.TestCase):
    def test_drawdowns(self):
        for d, v, _, _ in cases(11):
            for top in (5, 0, 1, 1000, -1, -3, 2 ** 70, -(2 ** 70)):
                nat, ref = both(P.drawdowns, d, v, top)
                self.assertTrue(same(nat, ref), f"{v!r:.200} top={top}\n{nat!r:.300}\n{ref!r:.300}")
        nat, ref = both(P.drawdowns, dates_from(3), [0, -1, 2], 5)  # peak 0: ZeroDivisionError
        self.assertEqual(nat, ref)
        self.assertEqual(nat[0], "err")
        for args in (([], [], 5), (dates_from(1), [3.0], 5), (dates_from(3), [1.0, 2.0, 1.0], 2.5)):
            nat, ref = both(P.drawdowns, *args)
            self.assertTrue(same(nat, ref), args)

    def test_monthly(self):
        for d, v, _, _ in cases(13):
            nat, ref = both(P.monthly, d, v)
            self.assertTrue(same(nat, ref), f"{d[:3]} {v!r:.200}\n{nat!r:.300}\n{ref!r:.300}")
        rng = random.Random(5)
        d = dates_from(900)
        rng.shuffle(d)
        v = walk(rng, 900)
        v[0] = 0.0
        nat, ref = both(P.monthly, d, v)
        self.assertTrue(same(nat, ref))
        self.assertTrue(same(both(P.monthly, [], []), (("ok", []), ("ok", []))))

    def test_native_paths_are_taken(self):
        d, v, _, _ = cases()[12]
        with mock.patch.object(P, "_drawdowns_py", side_effect=AssertionError("python path")), \
                mock.patch.object(P, "_monthly_py", side_effect=AssertionError("python path")):
            P.drawdowns(d, v)
            P.monthly(d, v)


@BUILT
class RollingParity(unittest.TestCase):
    def test_random_and_edge(self):
        for d, v, _, b in cases(17):
            n = len(v)
            for window in sorted({1, 2, 3, 5, 20, 126, max(1, n - 1), n, n + 5}):
                for periods in (252, 12.0):
                    nat, ref = both(P.rolling, d, v, window, b, periods)
                    self.assertTrue(same(nat, ref), f"{v!r:.200} w={window}\n{nat!r:.300}\n{ref!r:.300}")

    def test_bench_shapes_and_bad_args(self):
        rng = random.Random(3)
        v = walk(rng, 300)
        d = list(range(300))  # rolling never parses its dates
        b = walk(rng, 300)
        for i in range(0, 300, 9):
            b[i] = None
        b[50] = 0
        for args in ((d, v, 60, b), (d, v, 60, [None] * 300), (d, v, 60, b[:-1]), (d, v, 60, []),
                     (d, v, 0, b), (d, v, -5, b), (d, v, 2.0, b), (d, v, 60, b, -1), (d, v, 60, b, None),
                     (d[:-1], v, 60, b), (d, [1.0, 1e200, 1.0, 1e-200, 3.0], 3, None),
                     (d, [1.0, 1.0 + 1e-170] * 150, 4, [1.0, 1.0 + 1e-170] * 150)):
            nat, ref = both(P.rolling, *args)
            self.assertTrue(same(nat, ref), f"{args!r:.200}\n{nat!r:.300}\n{ref!r:.300}")

    def test_native_path_is_taken(self):
        rng = random.Random(1)
        v = walk(rng, 200)
        with mock.patch.object(P, "_rolling_py", side_effect=AssertionError("python path")):
            P.rolling(dates_from(200), v, 60, v)


if __name__ == "__main__":
    unittest.main()
