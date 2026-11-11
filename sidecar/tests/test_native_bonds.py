"""bonds Rust kernels (sidecar/native/src/bonds.rs): exact parity of price() / yield_from_price() / _dus with the
Python reference (simple and STN methods: the STN Decimal arithmetic stays Python, its DU counts and the float
flows/scenarios go through the kernels), the same exceptions, the complex-result fallback, and the native path being
taken. Skipped when the extension is not built."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import math
import random
import unittest
from datetime import date, datetime, timedelta
from unittest import mock

from personalbb_worker import bonds as B
from personalbb_worker import native

NAT = native.module()
BUILT = unittest.skipUnless(NAT is not None and hasattr(NAT, "bonds_pv") and hasattr(NAT, "bonds_dus"),
                            f"bonds kernels not built ({native.status()['reason']})")


def same(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return (a == b and math.copysign(1, a) == math.copysign(1, b)) or (math.isnan(a) and math.isnan(b))
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return type(a) is type(b) and len(a) == len(b) and all(same(p, q) for p, q in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return list(a) == list(b) and all(same(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


def outcome(f, *args, **kw):
    try:
        return ("ok", f(*args, **kw))
    except Exception as e:  # noqa: BLE001
        return ("err", type(e), str(e))


def both(f, *args, **kw):
    B._dus.cache_clear()
    nat = outcome(f, *args, **kw)
    B._dus.cache_clear()
    with native.python_only():
        ref = outcome(f, *args, **kw)
    return nat, ref


MATS = {"LTN": (date(2027, 1, 1), date(2032, 1, 1)), "NTN-F": (date(2029, 1, 1), date(2035, 1, 1)),
        "NTN-B": (date(2030, 8, 15), date(2060, 8, 15)), "NTN-B-P": (date(2035, 5, 15),), "LFT": (date(2031, 3, 1),)}


@BUILT
class BondsParity(unittest.TestCase):
    def check(self, f, *args, **kw):
        nat, ref = both(f, *args, **kw)
        self.assertTrue(same(nat, ref), f"{args} {kw}\nnative {nat!r:.400}\npython {ref!r:.400}")
        return nat

    def test_price_random(self):
        rng = random.Random(4)
        for kind, mats in MATS.items():
            for mat in mats:
                for _ in range(6):
                    settle = date(2026, 1, 2) + timedelta(days=rng.randrange(0, 900))
                    rate = rng.choice([rng.uniform(-0.02, 0.25), 0.0, 0, 1, 0.1])
                    vna = rng.choice([None, 4500.123456, 15000.0])
                    for method in ("simple", "stn"):
                        self.check(B.price, kind, mat, rate, settle, vna, method=method)

    def test_price_edges(self):
        s = date(2026, 6, 1)
        for kind, rate in (("LTN", -1.0), ("NTN-B", -1.0), ("LTN", -1.5), ("NTN-F", -2.0), ("NTN-B", 1e6),
                           ("LTN", 1e100), ("NTN-B", 1e100),
                           ("LTN", float("nan")), ("LTN", float("inf")), ("NTN-F", 300.0), ("LTN", True),
                           ("NTN-F", 2 ** 60)):
            for method in ("simple", "stn"):
                self.check(B.price, kind, date(2030, 1, 1), rate, s, 4000.0, method=method)
        self.check(B.price, "NTN-F", date(2026, 1, 1), 0.1, s)   # matured: no coupon left
        self.check(B.price, "LTN", s, 0.1, s)                     # du = 0
        self.check(B.price, "XYZ", s, 0.1, s)
        dt = datetime(2026, 6, 1, 15)                              # datetimes keep the Python path
        self.check(B.price, "NTN-B", date(2035, 5, 15), 0.07, dt, 4400.0)

    def test_yield_from_price(self):
        rng = random.Random(5)
        for kind, mats in MATS.items():
            for mat in mats:
                for _ in range(4):
                    settle = date(2026, 1, 2) + timedelta(days=rng.randrange(0, 900))
                    target = rng.choice([rng.uniform(50, 1100), 100, 0.0, float("nan"), float("inf"), -5.0])
                    for method in ("simple", "stn"):
                        self.check(B.yield_from_price, kind, mat, target, settle, method=method)

    def test_dus(self):
        rng = random.Random(6)
        for _ in range(200):
            settle = date.fromordinal(rng.randint(date(1990, 1, 1).toordinal(), date(2080, 1, 1).toordinal()))
            ds = tuple(sorted(settle + timedelta(days=rng.randrange(-30, 20000)) for _ in range(rng.randrange(0, 40))))
            if rng.random() < 0.3:
                ds = ds[::-1] + ds[:3]  # not ascending: the running count repeats
            self.assertEqual(NAT.bonds_dus(settle.toordinal(), [d.toordinal() for d in ds]),
                             list(B._dus_py(settle, ds)))

    def test_native_path_is_taken(self):
        kw = dict(kind="NTN-B", maturity=date(2045, 5, 15), settle=date(2026, 6, 1))
        with native.python_only():
            want = B.price(rate=0.07, vna=4400.0, **kw), B.yield_from_price(target=95.0, **kw)
        B._dus.cache_clear()
        with mock.patch.object(B, "_pv_py", side_effect=AssertionError("python path")), \
                mock.patch.object(B, "_dus_py", side_effect=AssertionError("python path")), \
                mock.patch.object(B, "_bisect_py", side_effect=AssertionError("python path")):
            got = B.price(rate=0.07, vna=4400.0, **kw), B.yield_from_price(target=95.0, **kw)
        self.assertTrue(same(got, want))


if __name__ == "__main__":
    unittest.main()
