"""Rust kernels of dcf.py (sidecar/native/src/dcf.rs): exact parity with the Python reference — the FCFF and RIM
sensitivity grids and reverse-DCF solves (routed), the engine building blocks (exported, parity-tested), whole
evaluations, the fallback to Python wherever Python raises, and the native path really being taken.

Skipped when the extension is not built (scripts/build-native.ps1)."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import collections
import math
import random
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import dcf, native
from test_dcf import toy_base

NAT = native.module()
BUILT = unittest.skipUnless(NAT is not None, f"native kernels not built ({native.status()['reason']})")


def same(a, b) -> bool:
    """Exact equality: same types (int vs float, list vs tuple), floats to the bit (NaN equal to NaN, -0.0 not 0.0),
    dicts with the same keys in the same order."""
    if type(a) is not type(b):
        return False
    if isinstance(a, float):
        return (math.isnan(a) and math.isnan(b)) or (a == b and math.copysign(1.0, a) == math.copysign(1.0, b))
    if isinstance(a, dict):
        return list(a) == list(b) and all(same(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


class Spy:
    """Stands in for the extension: forwards every call and counts the ones that returned a result."""

    def __init__(self, mod):
        self.mod, self.ok, self.fallback = mod, collections.Counter(), collections.Counter()

    def __getattr__(self, name):
        f = getattr(self.mod, name)

        def call(*a, **k):
            r = f(*a, **k)
            (self.fallback if r is None or r == (False, None) else self.ok)[name] += 1
            return r
        return call


def outcome(f, *a, **k):
    """(result, None) or (None, (exception type, message))."""
    try:
        return f(*a, **k), None
    except Exception as e:  # noqa: BLE001 — the point is to compare whatever is raised
        return None, (type(e), str(e))


def both(test, native_fn, ref_fn, *a, spy_name=None, expect_native=True):
    """Runs the dispatcher with the (spied) extension and the reference in Python only; asserts the same result or
    the same exception, and (expect_native) that the kernel answered."""
    spy = Spy(NAT)
    with mock.patch.object(native, "module", return_value=spy):
        got = outcome(native_fn, *a)
    with native.python_only():
        ref = outcome(ref_fn, *a)
    test.assertTrue(same(got[0], ref[0]) and got[1] == ref[1], f"{native_fn.__name__}{a!r}:\n{got}\n!=\n{ref}")
    if spy_name and expect_native:
        test.assertGreater(spy.ok[spy_name], 0, f"{spy_name} did not answer")
    return got, spy


def rand_drivers(rng, n, wild=False):
    lims = {"growth": (-20, 40), "margin": (-10, 40), "da": (0, 10), "capex": (0, 15), "nwc": (-5, 20), "tax": (0, 40)}
    d = {k: [rng.uniform(*lims[k]) for _ in range(n)] for k in dcf.DRIVERS}
    if wild and n:
        k = rng.choice(dcf.DRIVERS)
        i = rng.randrange(n)
        d[k][i] = rng.choice([-100.0, -150.0, 0.0, -0.0, 1e6, -1e6, 250.0])
    return d


def rand_ctx(rng, n):
    if rng.random() < 0.5:
        timing = dcf.whole_years(n, rng.choice([1.0, rng.random(), 0.0, 0.5]))
    else:
        base_end = date(2024, 12, 31) + timedelta(days=rng.randint(-800, 800))
        timing, _ = dcf.date_timing(base_end, n, base_end + timedelta(days=rng.randint(-100, 4000)))
    return {"rev0": rng.choice([1000.0, rng.uniform(1, 1e10), 5000, 1]), "nwc0": rng.choice([None, 0.0, 120.5, -50.0, 80]),
            "timing": timing, "net_debt": rng.choice([None, 0.0, 300.0, -250.5, rng.uniform(-1e9, 1e9), 40]),
            "minorities": rng.choice([None, 0.0, -0.0, 10.0, 7]), "nonop": rng.choice([None, 0.0, 5.0, 3]),
            "shares": rng.choice([None, 0.0, 100.0, rng.uniform(1, 1e9), 250]),
            "price": rng.choice([None, 0.0, 10.0, rng.uniform(0.1, 500), 12]), "mid": rng.random() < 0.6}


@BUILT
class FcffKernelTest(unittest.TestCase):
    def test_sensitivity_random(self):
        rng = random.Random(11)
        answered = 0
        for _ in range(400):
            n = rng.randint(1, 10)
            ctx, d = rand_ctx(rng, n), rand_drivers(rng, n, wild=rng.random() < 0.2)
            W, G = rng.uniform(-5, 25), rng.uniform(-5, 10)
            X = rng.choice([None, rng.uniform(0.5, 20), 8.0])
            ws, gs = dcf._grid_steps(W, rng.choice([1.0, 0.25, 3.0])), dcf._grid_steps(G, rng.choice([0.5, 2.0]))
            xs = [x for x in dcf._grid_steps(X, rng.choice([1.0, 0.5])) if x > 0] if X is not None else []
            _, spy = both(self, dcf._fcff_sensitivity, dcf._fcff_sensitivity_ref, ctx, n, d, ws, gs, xs, G, X)
            answered += spy.ok["dcf_fcff_sensitivity"]
        self.assertGreater(answered, 380)

    def test_solve_random(self):
        rng = random.Random(12)
        roots = answered = 0
        for _ in range(250):
            n = rng.randint(1, 10)
            ctx, d = rand_ctx(rng, n), rand_drivers(rng, n)
            ctx["shares"], ctx["price"] = rng.choice([100.0, 37, rng.uniform(1, 1e6)]), 1.0
            W, G = rng.uniform(6, 20), rng.uniform(0, 5)
            X, method = rng.choice([None, 8.0, rng.uniform(1, 20)]), rng.choice(["gordon", "exit"])
            if method == "exit" and X is None:
                X = 6.0
            with native.python_only():
                ps = dcf._fcff_run(ctx, n, d, W, G, X, method)["per_share"]
            price = ps * rng.uniform(0.3, 1.7) if ps and ps > 0 else rng.choice([10.0, 3])
            ctx["price"] = price
            key, lo, hi, steps = rng.choice([("growth", -30.0, 60.0, 90), ("margin", -30.0, 80.0, 110), ("tax", -5.0, 50.0, 7)])
            got, spy = both(self, dcf._fcff_solve, dcf._fcff_solve_ref, ctx, n, d, W, G, X, method, price, key, lo, hi, steps)
            roots += got[0] is not None
            answered += spy.ok["dcf_fcff_solve"]
        self.assertGreater(roots, 60)
        self.assertGreater(answered, 240)

    def test_fallback_where_python_raises_or_goes_complex(self):
        rng = random.Random(13)
        n = 5
        d = rand_drivers(rng, n)
        for mid in (True, False):
            ctx = {**rand_ctx(rng, n), "mid": mid, "timing": dcf.whole_years(n, 0.5), "net_debt": 1.0, "shares": 2.0}
            for W in (-100.0, -101.0, -150.0, -99.0):     # 1 + w = 0 (ZeroDivisionError), < 0 (complex / real)
                ws, gs = dcf._grid_steps(W, 1.0), dcf._grid_steps(-150.0, 0.5)
                got, spy = both(self, dcf._fcff_sensitivity, dcf._fcff_sensitivity_ref, ctx, n, d, ws, gs, [8.0], -150.0, 8.0,
                                spy_name="dcf_fcff_sensitivity", expect_native=False)
                self.assertEqual(spy.fallback["dcf_fcff_sensitivity"], 1)
            # overflow of (1 + wacc) ** -t
            got, spy = both(self, dcf._fcff_sensitivity, dcf._fcff_sensitivity_ref, ctx, n, d, [-99.9999999], [-1e9], [8.0],
                            -1e9, 8.0)
        # n = 0: rows[-1] raises IndexError in Python
        ctx = rand_ctx(rng, 0)
        got, spy = both(self, dcf._fcff_sensitivity, dcf._fcff_sensitivity_ref, ctx, 0, rand_drivers(rng, 0), [10.0], [3.0],
                        [8.0], 3.0, 8.0)
        self.assertIsNotNone(got[1])
        self.assertEqual(spy.fallback["dcf_fcff_sensitivity"], 1)
        # a driver path shorter than n
        d = rand_drivers(rng, 5)
        d["tax"] = d["tax"][:3]
        got, _ = both(self, dcf._fcff_sensitivity, dcf._fcff_sensitivity_ref, rand_ctx(rng, 5), 5, d, [10.0], [3.0], [], 3.0, None)
        self.assertEqual(got[1][0], IndexError)

    def test_nan_and_inf_inputs(self):
        rng = random.Random(14)
        for bad in (math.nan, math.inf, -math.inf):
            n = 4
            d = rand_drivers(rng, n)
            d[rng.choice(dcf.DRIVERS)][rng.randrange(n)] = bad
            ctx = rand_ctx(rng, n)
            ctx["net_debt"] = rng.choice([bad, 10.0])
            both(self, dcf._fcff_sensitivity, dcf._fcff_sensitivity_ref, ctx, n, d, dcf._grid_steps(9.0, 1.0),
                 dcf._grid_steps(3.0, 0.5), [6.0, 8.0], 3.0, 8.0)
            both(self, dcf._fcff_sensitivity, dcf._fcff_sensitivity_ref, ctx, n, d, [bad, 9.0], [3.0, bad], [bad], bad, bad)


@BUILT
class RimKernelTest(unittest.TestCase):
    def rand(self, rng, n):
        d = {"roe": [rng.uniform(-10, 35) for _ in range(n)], "payout": [rng.uniform(-20, 130) for _ in range(n)]}
        if rng.random() < 0.15:
            d["payout"][rng.randrange(n)] = rng.choice([math.nan, -0.0, 0.0, 100.0, 1e9])
        bv0 = rng.choice([800.0, rng.uniform(1, 1e10), 1000, -50.0])
        return d, bv0, rng.choice([None, 0.0, 100.0, 7, rng.uniform(1, 1e9)]), rng.choice([None, 10.0, 0.0])

    def test_sensitivity_random(self):
        rng = random.Random(21)
        for _ in range(400):
            n = rng.randint(1, 10)
            d, bv0, shares, price = self.rand(rng, n)
            K, G = rng.uniform(-3, 25), rng.uniform(-5, 10)
            ks, gs, rs = dcf._grid_steps(K, rng.choice([1.0, 4.0])), dcf._grid_steps(G, 0.5), dcf._grid_steps(0.0, 2.0)
            both(self, dcf._rim_sensitivity, dcf._rim_sensitivity_ref, bv0, shares, price, d, ks, gs, rs, G,
                 spy_name="dcf_rim_sensitivity")

    def test_solve_random(self):
        rng = random.Random(22)
        roots = 0
        for _ in range(250):
            n = rng.randint(1, 10)
            d, bv0, _, _ = self.rand(rng, n)
            shares = rng.choice([100.0, 3, rng.uniform(1, 1e6)])
            K, G = rng.uniform(8, 20), rng.uniform(0, 6)
            with native.python_only():
                ps = dcf._rim_run(bv0, shares, 1.0, d, K, G)["per_share"]
            price = ps * rng.uniform(0.3, 1.7) if ps and ps > 0 else 10.0
            got, _ = both(self, dcf._rim_solve, dcf._rim_solve_ref, bv0, shares, price, d, K, G, n, -10.0, 60.0, 70,
                          spy_name="dcf_rim_solve")
            roots += got[0] is not None
        self.assertGreater(roots, 100)

    def test_fallback(self):
        d = {"roe": [12.0] * 5, "payout": [40.0] * 5}
        for K in (-100.0, -101.0, -250.0):       # 1 + ke = 0: ZeroDivisionError; < 0 with integer exponents: real
            both(self, dcf._rim_sensitivity, dcf._rim_sensitivity_ref, 800.0, 100.0, 10.0, d, dcf._grid_steps(K, 1.0),
                 [-400.0], [0.0, 2.0], -400.0)
        both(self, dcf._rim_sensitivity, dcf._rim_sensitivity_ref, 800.0, 100.0, 10.0, {"roe": [], "payout": []},
             [10.0], [3.0], [0.0], 3.0)
        got, _ = both(self, dcf._rim_sensitivity, dcf._rim_sensitivity_ref, 800.0, 100.0, 10.0,
                      {"roe": [12.0] * 5, "payout": [40.0] * 3}, [10.0], [3.0], [0.0], 3.0)
        self.assertEqual(got[1][0], IndexError)


@BUILT
class BuildingBlocksTest(unittest.TestCase):
    def test_pow(self):
        rng = random.Random(31)
        vals = [0.0, -0.0, 1.0, -1.0, 0.5, -0.5, 2.0, -2.0, 1e308, -1e308, 1e-308, 5e-324, math.inf, -math.inf, math.nan,
                3.0, -3.0, 0.3, 1e3, -1e3, 0.9999999999999999, 1.0000000000000002]
        pairs = [(a, b) for a in vals for b in vals] + [(rng.uniform(-3, 3), rng.uniform(-40, 40)) for _ in range(3000)]
        for a, b in pairs:
            try:
                ref = a ** b
            except (ZeroDivisionError, OverflowError):
                ref = None
            got = NAT._dcf_pow(a, b)
            if isinstance(ref, complex):
                self.assertIsNone(got, (a, b))
            elif got is None:   # allowed only where Python raises or for a subnormal result (C library ERANGE)
                self.assertTrue(ref is None or (ref != 0 and abs(ref) < 2.2250738585072014e-308), (a, b, ref))
            else:
                self.assertTrue(same(got, ref), (a, b, got, ref))

    def test_fade_whole_years_gordon_bridge_ddm(self):
        rng = random.Random(32)
        for _ in range(500):
            a, b, n = rng.uniform(-50, 50), rng.uniform(-50, 50), rng.randint(-1, 12)
            self.assertTrue(same(NAT.dcf_fade(a, b, n), dcf.fade(a, b, n)))
            f = rng.choice([1.0, rng.random(), 0.0])
            self.assertTrue(same([tuple(t) for t in NAT.dcf_whole_years(n, f)], dcf.whole_years(n, f)))
            cf, r, g = rng.uniform(-100, 100), rng.uniform(-0.1, 0.3), rng.choice([rng.uniform(-0.1, 0.3), 0.05])
            self.assertTrue(same(NAT.dcf_gordon(cf, r, g), dcf.gordon(cf, r, g)))
            args = [rng.choice([None, 0.0, -0.0, rng.uniform(-1e6, 1e6), math.nan]) for _ in range(6)]
            self.assertTrue(same(NAT.dcf_bridge(*args), dcf.bridge(*args)), args)
            args = [rng.uniform(-1e3, 1e3), rng.uniform(-0.5, 0.5), rng.uniform(0, 1), rng.uniform(-0.1, 0.3), rng.uniform(-0.1, 0.3)]
            self.assertTrue(same(NAT.dcf_ddm_gordon(*args), dcf.ddm_gordon(*args)))

    def test_date_timing(self):
        rng = random.Random(33)
        days = [date(2024, 2, 29), date(2023, 2, 28), date(2020, 12, 31), date(9990, 6, 30), date(1, 1, 1), date(2025, 3, 1)]
        for _ in range(600):
            base = rng.choice(days) if rng.random() < 0.3 else date(2000, 1, 1) + timedelta(days=rng.randint(0, 12000))
            val = base + timedelta(days=rng.randint(0 if base.year < 10 else -1000, 5000)) if base.year < 9000 else base
            n = rng.randint(0, 12)
            try:
                ref = dcf.date_timing(base, n, val)
            except ValueError:
                ref = None
            got = NAT.dcf_date_timing(base.toordinal(), n, val.toordinal())
            if ref is None:
                self.assertIsNone(got)
            else:
                self.assertTrue(same([tuple(t) for t in got[0]], ref[0]), (base, n, val))
                self.assertEqual([date.fromordinal(o) for o in got[1]], ref[1])

    def test_project_discount_fcff_value(self):
        rng = random.Random(34)
        for _ in range(500):
            n = rng.randint(0, 10)
            drv = {k: [v / 100 for v in vs] for k, vs in rand_drivers(rng, n, wild=rng.random() < 0.2).items()}
            rev0, nwc0 = rng.uniform(1, 1e9), rng.choice([None, rng.uniform(-1e6, 1e6), 0.0])
            ref = outcome(dcf.project, rev0, nwc0, drv, n)
            got = NAT.dcf_project(rev0, nwc0, [drv[k] for k in dcf.DRIVERS], n)
            self.assertTrue(same(got, ref[0]) if ref[1] is None else got is None)
            rows = ref[0] or [{"fcff": rng.uniform(-100, 100), "ebitda": rng.uniform(-50, 200)} for _ in range(rng.randint(0, 3))]
            timing = dcf.whole_years(len(rows) + rng.randint(-1, 1), rng.choice([1.0, 0.25]))
            w, g, mid = rng.choice([rng.uniform(-0.05, 0.3), -1.0, -1.5]), rng.uniform(-0.05, 0.3), rng.random() < 0.5
            x, meth = rng.choice([None, rng.uniform(1, 20)]), rng.choice(["gordon", "exit"])
            fc, eb = [r["fcff"] for r in rows], [r["ebitda"] for r in rows]
            r1 = [dict(r) for r in rows]
            ref = outcome(dcf.discount, r1, w, timing, mid)
            got = NAT.dcf_discount(fc, w, timing, mid)
            if ref[1] is not None or isinstance(ref[0], complex):
                self.assertIsNone(got)
            else:
                self.assertTrue(same(got[0], ref[0]))
                self.assertTrue(same([tuple(t) for t in got[1]], [(r["frac"], r["t"], r["df"], r["pv"]) for r in r1 if "pv" in r]))
            ref = outcome(dcf.fcff_value, [dict(r) for r in rows], w, g, x, timing, mid, meth)
            got = NAT.dcf_fcff_value(fc, eb, w, g, x, timing, mid, meth)
            if ref[1] is not None or any(isinstance(v, complex) for v in ref[0].values()):
                self.assertIsNone(got)
            else:
                self.assertTrue(same(got, ref[0]), (got, ref))

    def test_rim(self):
        rng = random.Random(35)
        for _ in range(500):
            n = rng.randint(0, 10)
            roe, pay = [rng.uniform(-0.1, 0.4) for _ in range(n)], [rng.uniform(0, 1) for _ in range(n + rng.choice([0, 0, -1]))]
            ke, g = rng.choice([rng.uniform(-0.05, 0.3), -1.0, -2.0]), rng.uniform(-0.05, 0.3)
            rt, pt = rng.choice([None, 0.15]), rng.choice([None, 0.4])
            bv0 = rng.uniform(-1e3, 1e9)
            ref = outcome(dcf.rim, bv0, roe, pay, ke, g, rt, pt)
            got = NAT.dcf_rim(bv0, roe, pay, ke, g, rt, pt)
            self.assertTrue(same(got, ref[0]) if ref[1] is None else got is None, (got, ref))


def rand_assumptions(rng, financial: bool) -> dict:
    if financial:
        A = {"ke": str(rng.choice([rng.uniform(8, 20), 13])), "g": str(rng.uniform(0, 7))}
        if rng.random() < 0.4:
            A["roe"] = f"{rng.uniform(5, 30):.3f}:{rng.uniform(5, 25):.3f}"
        if rng.random() < 0.4:
            A["payout"] = str(rng.choice([rng.uniform(-10, 120), 50]))
    else:
        A = {"wacc": str(rng.uniform(5, 20)), "g": str(rng.uniform(-2, 7)), "tv": rng.choice(["gordon", "exit"]),
             "mid": rng.choice(["1", "0"]), "base": rng.choice(["fy", "ltm"])}
        if rng.random() < 0.5:
            A["exit"] = str(rng.uniform(1, 20))
        if rng.random() < 0.4:
            A["growth"] = f"{rng.uniform(-5, 25):.2f}:{rng.uniform(0, 8):.2f}"
        if rng.random() < 0.3:
            A["margin"] = str(rng.uniform(-5, 40))
        if rng.random() < 0.3:
            A["grid_x"] = str(rng.choice([0.5, 3.0, 7.0]))
    A["years"] = str(rng.randint(5, 10))
    A["scenario"] = rng.choice(["bear", "base", "bull"])
    if rng.random() < 0.3:
        A["grid_w"], A["grid_g"] = str(rng.choice([0.5, 1.0, 2.5])), str(rng.choice([0.25, 0.5, 1.5]))
    if rng.random() < 0.3:
        A["bear_growth" if not financial else "bear_roe"] = str(rng.uniform(-8, 0))
    return A


@BUILT
class EvaluateParityTest(unittest.TestCase):
    """Whole dcf.evaluate outputs, native vs Python only (only computed_at, a timestamp, differs)."""

    def check(self, base, A, px, today):
        a = dcf.parse_assumptions(A)
        spy = Spy(NAT)
        with mock.patch.object(native, "module", return_value=spy):
            got = outcome(dcf.evaluate, base, a, None, px, today)
        with native.python_only():
            ref = outcome(dcf.evaluate, base, a, None, px, today)
        if got[1] is not None or ref[1] is not None:
            self.assertEqual(got[1], ref[1], A)
            return spy
        for r in (got[0], ref[0]):
            r.pop("computed_at")
        self.assertTrue(same(got[0], ref[0]), A)
        return spy

    def test_fcff_random(self):
        rng = random.Random(41)
        sens = solves = 0
        for _ in range(120):
            b = toy_base(shares=rng.choice([100.0, None, 250.0]))
            if rng.random() < 0.5:
                b["ltm"] = {**b["annual"][-1], "label": "LTM 3T26", "kind": "LTM", "end": "2026-09-30",
                            "revenue": b["annual"][-1]["revenue"] * 1.04}
            px = rng.choice([None, {"price": rng.uniform(1, 60), "source": "toy", "date": "2026-01-02"}])
            today = date(2025, 6, 1) + timedelta(days=rng.randint(0, 1100))
            spy = self.check(b, rand_assumptions(rng, False), px, today)
            sens += spy.ok["dcf_fcff_sensitivity"]
            solves += spy.ok["dcf_fcff_solve"]
        self.assertGreater(sens, 100)
        self.assertGreater(solves, 60)

    def test_rim_random(self):
        rng = random.Random(42)
        sens = solves = 0
        for _ in range(120):
            b = toy_base(financial=True, shares=rng.choice([100.0, None, 40.0]))
            px = rng.choice([None, {"price": rng.uniform(1, 60), "source": "toy"}])
            spy = self.check(b, rand_assumptions(rng, True), px, date(2025, 12, 31) + timedelta(days=rng.randint(0, 600)))
            sens += spy.ok["dcf_rim_sensitivity"]
            solves += spy.ok["dcf_rim_solve"]
        self.assertGreater(sens, 100)
        self.assertGreater(solves, 40)

    def test_int_valued_inputs(self):
        """Ints where the base or the WACC module may give them: same output (the first operation on each is a
        float operation in both paths)."""
        b = toy_base()
        b["balance"].update(net_debt=300, minorities=10, nonop=0)
        b["shares"] = {"shares": 100, "source": "toy"}
        for A in ({"wacc": "10", "g": "3", "base": "fy"}, {"wacc": "9", "g": "2", "tv": "exit", "exit": "7", "base": "fy"}):
            self.check(b, A, {"price": 12, "source": "toy"}, date(2026, 3, 1))
        fb = toy_base(financial=True)
        fb["balance"]["equity"] = 1200
        self.check(fb, {"ke": "12", "g": "3"}, {"price": 9, "source": "toy"}, date(2026, 3, 1))

    def test_exceptions_match(self):
        b = toy_base()
        for w in ("-98", "-99.5", "-101"):     # the grids reach 1 + WACC = 0 / < 0: Python raises; so must we
            self.check(b, {"wacc": w, "g": "-150", "base": "fy", "tv": "exit", "exit": "8"}, {"price": 10.0, "source": "toy"},
                       date(2026, 3, 1))


if __name__ == "__main__":
    unittest.main()
