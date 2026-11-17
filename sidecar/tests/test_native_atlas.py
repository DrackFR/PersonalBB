"""atlas Rust kernel (sidecar/native/src/atlas.rs, the twin of nefin.ols): exact parity with nefin.ols on random and
edge inputs (False where nefin.ols returns None, None where the kernel declines), atlas.regress end to end with and
without the extension, and the native path being taken. Skipped when the extension is not built."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import math
import random
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import atlas, native, nefin

NAT = native.module()
BUILT = unittest.skipUnless(NAT is not None and hasattr(NAT, "atlas_ols"),
                            f"atlas kernel not built ({native.status()['reason']})")


def same(a, b) -> bool:
    """Exact equality, NaN equal to NaN, same types and dict key order (nested)."""
    if isinstance(a, float) and isinstance(b, float):
        return a == b and math.copysign(1, a) == math.copysign(1, b) or (math.isnan(a) and math.isnan(b))
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return type(a) is type(b) and len(a) == len(b) and all(same(p, q) for p, q in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return list(a) == list(b) and all(same(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


def design(rng, n, k, scale=0.01):
    X = [[1.0] + [rng.gauss(0, scale * (j + 1)) for j in range(k - 1)] for _ in range(n)]
    beta = [rng.gauss(0, 1) for _ in range(k)]
    y = [sum(b * x for b, x in zip(beta, r)) + rng.gauss(0, scale) for r in X]
    return y, X


def via_kernel(y, X):
    out = NAT.atlas_ols(y, X)
    return "declined" if out is None else (None if out is False else out)


@BUILT
class Ols(unittest.TestCase):
    def test_random_designs(self):
        rng = random.Random(21)
        for n in (6, 7, 9, 40, 130, 520, 2519):
            for k in (1, 2, 4, 6):
                if n <= k:
                    continue
                y, X = design(rng, n, k, scale=rng.choice((1e-4, 0.01, 2.0)))
                got = via_kernel(y, X)
                self.assertNotEqual(got, "declined", (n, k))
                self.assertTrue(same(got, nefin.ols(y, X)), (n, k))

    def test_singular_short_and_odd(self):
        rng = random.Random(22)
        y, X = design(rng, 60, 4)
        collinear = [r[:3] + [2 * r[1]] for r in X]
        constant = [[1.0, 0.5, r[2]] for r in X]
        zero_y = [0.0] * 60
        for yy, XX in ((y, collinear), (y, constant), (zero_y, X), (y[:5], X[:5]), (y[:6], X[:6]),
                       ([0.0] * 60, [[1.0, 0.0] for _ in range(60)])):
            self.assertTrue(same(via_kernel(yy, XX), nefin.ols(yy, XX)))
        self.assertIsNone(via_kernel(y[:4], X[:4]))
        self.assertIs(NAT.atlas_ols(y[:4], X[:4]), False)

    def test_declines(self):
        rng = random.Random(23)
        y, X = design(rng, 50, 3)
        for yy, XX in (([1] + y[1:], X), (y, [[1, 0.1, 0.2]] + X[1:]), (y[:-1], X), (y, X[:-1]),
                       ([float("nan")] + y[1:], X), (y, [r[:2] for r in X[:2]] + X[2:]), (y, [[] for _ in X]),
                       ([1e200] + y[1:], X), (y, [[1.0, 1e200, 0.1]] + X[1:]), ("ab", X), (y, None)):
            self.assertIsNone(NAT.atlas_ols(yy, XX))

    def test_tuples(self):
        rng = random.Random(24)
        y, X = design(rng, 80, 3)
        self.assertTrue(same(via_kernel(tuple(y), tuple(tuple(r) for r in X)), nefin.ols(tuple(y), [tuple(r) for r in X])))


def _levels(rng, days, keep):
    out = {}
    for k in keep:
        x, lv = 100.0, {}
        for d in days:
            x = x + rng.gauss(0, 0.05) if k == "DI" else x * (1 + rng.gauss(0, 0.01))
            lv[d] = x
        out[k] = lv
    return out


@BUILT
class Regress(unittest.TestCase):
    def setUp(self):
        rng = random.Random(25)
        self.days, d = [], date(2021, 1, 4)
        while len(self.days) < 800:
            if d.weekday() < 5:
                self.days.append(d.isoformat())
            d += timedelta(days=1)
        self.keep = ["IBOV", "USD", "DI", "BRENT", "SPX"]
        self.levels = _levels(rng, self.days, self.keep)
        x, self.y = 30.0, {}
        for dd in self.days:
            x *= 1 + rng.gauss(0.0003, 0.02)
            self.y[dd] = x

    def test_regress_same_with_and_without_the_extension(self):
        for freq in ("D", "W"):
            nat = atlas.regress(self.y, self.levels, self.keep, freq, self.days[0])
            with native.python_only():
                ref = atlas.regress(self.y, self.levels, self.keep, freq, self.days[0])
            self.assertTrue(nat["ok"])
            self.assertTrue(same(nat, ref), freq)

    def test_native_path_is_taken(self):
        with mock.patch.object(nefin, "ols", side_effect=AssertionError("python path")):
            self.assertTrue(atlas.regress(self.y, self.levels, self.keep, "D", self.days[0])["ok"])


if __name__ == "__main__":
    unittest.main()
