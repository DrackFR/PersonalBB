"""overfit Rust kernels (sidecar/native/src/overfit.rs) and pyrand.rs sample_range: exact parity with the Python
reference on random and edge inputs, the same exceptions (the kernel declines and Python raises), and the native
path being taken. Skipped when the extension is not built."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import math
import random
import unittest
from unittest import mock

from personalbb_worker import native
from personalbb_worker import overfit as O

NAT = native.module()
BUILT = unittest.skipUnless(NAT is not None and hasattr(NAT, "overfit_pbo_cscv"),
                            f"overfit kernels not built ({native.status()['reason']})")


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


def matrix(rng, t, n, drift=0.0, vol=0.01):
    return [[rng.gauss(drift + 0.0002 * j, vol * (1 + j % 3)) for j in range(n)] for _ in range(t)]


@BUILT
class SampleTwin(unittest.TestCase):
    def test_sample_range_matches_random_sample(self):
        for seed in (0, 1, -7, 20260917, 2**40 + 3, -(2**70)):
            for n, k in ((2, 1), (4, 2), (10, 5), (16, 8), (20, 10), (32, 16), (30, 0), (6, 6), (100, 20),
                         (200, 7), (90, 30), (25, 12)):
                rng = random.Random(seed)
                ref = [rng.sample(range(n), k) for _ in range(40)]
                self.assertEqual(NAT._pyrandom_samples(seed, n, k, 40), ref, (seed, n, k))


@BUILT
class Moments(unittest.TestCase):
    def test_random_series(self):
        rng = random.Random(3)
        for n in (3, 4, 5, 10, 31, 252, 2520):
            for vol in (1e-6, 0.01, 3.0):
                xs = [rng.gauss(0.0004, vol) for _ in range(n)]
                nat, ref = both(O.moments, xs)
                self.assertTrue(same(nat, ref), (n, vol))
                self.assertEqual(nat[0], "ok")

    def test_edges_and_errors(self):
        cases = [
            [1, 2, 3, 4, 5], (0.01, -0.02, 0.03, 0.0), [0, 0.01, -0.01, 0.02],
            [0.0, -0.0, 0.0, 1e-300], [5.0] * 10, [0.01, 0.01], [0.1, float("nan"), 0.2], [0.1, float("inf"), 0.2],
            [True, 0.1, 0.2, 0.3], [0.1, "x", 0.2], "abc", None, [1e100, -1e100, 3e100, 2e100], [1e200, -1e200, 1.0],
            [2**60, 1.0, 2.0], [1e-160, -1e-160, 2e-160], [1.0, 1.0 + 2**-52, 1.0, 1.0],
        ]
        for xs in cases:
            nat, ref = both(O.moments, xs)
            self.assertTrue(same(nat, ref), (xs, nat, ref))

    def test_psr_family_and_analyse(self):
        rng = random.Random(9)
        r = [rng.gauss(0.0005, 0.01) for _ in range(800)]
        for f, args in ((O.psr, (r, 0.0, 252)), (O.min_track_record, (r, 0.0, 0.95, 252)),
                        (O.deflated_sharpe, (r, 50)), (O.deflated_sharpe, (r, 10, 0.002, 12))):
            nat, ref = both(f, *args)
            self.assertTrue(same(nat, ref), f.__name__)
        body = {"returns": r, "n_trials": 20, "trial_sharpes": [rng.gauss(0.5, 0.3) for _ in range(20)],
                "matrix": matrix(rng, 400, 12), "n_blocks": 10}
        nat, ref = both(O.analyse, body)
        self.assertTrue(same(nat, ref))

    def test_native_path_is_taken(self):
        rng = random.Random(1)
        with mock.patch.object(O, "_moments_py", side_effect=AssertionError("python path")):
            O.moments([rng.gauss(0, 0.01) for _ in range(50)])


@BUILT
class Pbo(unittest.TestCase):
    def test_random_matrices(self):
        rng = random.Random(11)
        for t, n, s, mc in ((64, 2, 2, 5000), (200, 5, 10, 5000), (300, 20, 12, 5000), (400, 7, 16, 300),
                            (1000, 60, 16, 5000), (130, 3, 32, 5000), (520, 40, 8, 2), (90, 4, 4, 3)):
            m = matrix(rng, t, n, drift=rng.choice((0.0, 0.001)))
            for seed in (O.PBO_SEED, 5, -3):
                nat, ref = both(O.pbo_cscv, m, s, mc, seed)
                self.assertEqual(nat[0], "ok", (t, n, s))
                self.assertTrue(same(nat, ref), (t, n, s, mc, seed))

    def test_ties_degenerate_and_ints(self):
        rng = random.Random(12)
        base = matrix(rng, 160, 3)
        dup = [r + r[:2] for r in base]                       # duplicated columns: OOS rank ties
        zeros = [[0.0 if i % 40 else 0.01 * (j + 1), r[1], r[2]] for i, r in enumerate(base) for j in (0,)]
        ints = [[rng.randrange(-3, 4) for _ in range(4)] for _ in range(80)]
        tup = tuple(tuple(r) for r in base)
        neg0 = [[-0.0 if i % 2 else 0.0, r[1]] + ([1.0] if i == 3 else [0.5]) for i, r in enumerate(base)]
        for m, s in ((dup, 8), (zeros, 4), (ints, 4), (tup, 8), (neg0, 4)):
            nat, ref = both(O.pbo_cscv, m, s)
            self.assertTrue(same(nat, ref), (nat, ref))

    def test_errors_decline_to_python(self):
        rng = random.Random(13)
        good = matrix(rng, 80, 3)
        cases = [
            ([], 4), ("x", 4), (good, 3), (good, 34), (good, 4.0), (good, True), ([r[:1] for r in good], 4),
            (good[:10], 4), (good + [good[0][:2]], 4), ([r + [0.5] for r in good], 4),
            ([r[:2] + [float("nan")] for r in good], 4), ([[True] + r[1:] for r in good], 4),
            ([[1e200, r[1], r[2]] if i == 5 else r for i, r in enumerate(good)], 4), ([[]] + good, 4),
        ]
        for m, s in cases:
            nat, ref = both(O.pbo_cscv, m, s)
            self.assertTrue(same(nat, ref), (s, nat, ref))
        for mc, seed in ((1, 5), (2.5, 5), (10, 2.0), (10, 2**200), (10**30, 5)):
            nat, ref = both(O.pbo_cscv, good, 16 if len(good) >= 64 else 4, mc, seed)
            self.assertTrue(same(nat, ref), (mc, seed, nat, ref))

    def test_native_path_is_taken(self):
        rng = random.Random(14)
        with mock.patch.object(O, "_pbo_cscv_py", side_effect=AssertionError("python path")):
            out = O.pbo_cscv(matrix(rng, 400, 30), 16)
        self.assertTrue(out["sampled"])


if __name__ == "__main__":
    unittest.main()
