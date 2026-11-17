"""factorbench Rust kernel (sidecar/native/src/factorbench.rs): exact parity of factorbench_stats with the Python
reference factor_stats on random and edge inputs, declines (None) outside the twinned domain, and the native path
being taken through factorbench._kernel. Skipped when the extension is not built."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import math
import random
import unittest
from unittest import mock

from personalbb_worker import factorbench as B
from personalbb_worker import native

NAT = native.module()
BUILT = unittest.skipUnless(NAT is not None and hasattr(NAT, "factorbench_stats"),
                            f"factorbench kernel not built ({native.status()['reason']})")


def same(a, b) -> bool:
    """Exact equality, NaN equal to NaN, same types and dict key order (nested)."""
    if isinstance(a, float) and isinstance(b, float):
        return a == b and math.copysign(1, a) == math.copysign(1, b) or (math.isnan(a) and math.isnan(b))
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return type(a) is type(b) and len(a) == len(b) and all(same(p, q) for p, q in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return list(a) == list(b) and all(same(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


def synth(rng, M, N, H=4, miss=0.1, ties=False, strength=0.3):
    sig, rets = [], [[] for _ in range(H)]
    for _ in range(M):
        s = [None if rng.random() < miss else (float(rng.randrange(5)) if ties else rng.gauss(0, 1)) for _ in range(N)]
        sig.append(s)
        for h in range(H):
            rets[h].append([None if rng.random() < miss else (strength * (v or 0.0) * 0.01 + rng.gauss(0, 0.05 * (h + 1)))
                            for v in s])
    return sig, rets


@BUILT
class Stats(unittest.TestCase):
    def test_random_inputs(self):
        rng = random.Random(31)
        for M, N, H, q, mn, miss, ties in ((40, 35, 4, 5, 20, 0.1, False), (24, 150, 4, 10, 20, 0.05, False),
                                           (30, 60, 2, 3, 10, 0.4, False), (20, 40, 1, 5, 5, 0.2, True),
                                           (15, 25, 3, 1, 3, 0.0, True), (12, 30, 4, 7, 0, 0.6, False),
                                           (10, 22, 4, 5, 20, 0.0, False), (5, 4, 2, 10, 1, 0.0, False)):
            sig, rets = synth(rng, M, N, H, miss, ties)
            ref = B.factor_stats(sig, rets, q, mn)
            got = NAT.factorbench_stats(sig, rets, q, mn)
            self.assertIsNotNone(got, (M, N, q))
            self.assertTrue(same(got, ref), (M, N, H, q, mn))

    def test_edges(self):
        rng = random.Random(32)
        sig, rets = synth(rng, 8, 30, 2, 0.0)
        sig[2] = [0.0 if i % 2 else -0.0 for i in range(30)]          # all tied (−0.0 == 0.0): IC None, one bucket
        rets[1][4] = [1.0] * 30                                        # constant returns: IC None
        sig[6] = [None] * 30                                           # empty month resets turnover
        ref = B.factor_stats(sig, rets, 5, 20)
        self.assertTrue(same(NAT.factorbench_stats(sig, rets, 5, 20), ref))
        self.assertTrue(same(NAT.factorbench_stats(tuple(sig), rets, 5, 20), B.factor_stats(tuple(sig), rets, 5, 20)))
        self.assertTrue(same(NAT.factorbench_stats([], [[]], 5, 20), B.factor_stats([], [[]], 5, 20)))

    def test_declines(self):
        rng = random.Random(33)
        sig, rets = synth(rng, 6, 25, 2, 0.0)
        bad_int = [r[:] for r in sig]
        bad_int[1][3] = 1
        bad_nan = [r[:] for r in sig]
        bad_nan[0][0] = float("nan")
        bad_ret = [[r[:] for r in h] for h in rets]
        bad_ret[1][2][5] = True
        for s, r, q, mn in ((bad_int, rets, 5, 5), (bad_nan, rets, 5, 5), (sig, bad_ret, 5, 5), (sig, [], 5, 5),
                            (sig, rets, 0, 5), (sig, rets, 5.0, 5), (sig, rets, 5, 5.0), (sig, rets, True, 5),
                            (sig, [rets[0][:-1]], 5, 5), (sig[:-1] + [sig[-1][:-1]], rets, 5, 5),
                            (sig, [[row + [0.1] for row in rets[0]]], 5, 5), ("x", rets, 5, 5)):
            self.assertIsNone(NAT.factorbench_stats(s, r, q, mn))
        # the kernel's declines still give Python's answer through _kernel
        self.assertEqual(B._kernel(bad_int, rets, 5, 5), B.factor_stats(bad_int, rets, 5, 5))

    def test_native_path_is_taken(self):
        rng = random.Random(34)
        sig, rets = synth(rng, 30, 40)
        with mock.patch.object(B, "factor_stats", side_effect=AssertionError("python path")):
            out = B._kernel(sig, rets, 5, 20)
        self.assertEqual(len(out["ic"]), 4)


if __name__ == "__main__":
    unittest.main()
