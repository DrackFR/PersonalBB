"""Rust kernels of dcfmc.py (sidecar/native/src/dcfmc.rs): exact parity with the Python reference — the per-draw
valuation (Base.value), the whole Monte Carlo loop (same random.Random stream, same accepted values in the same order,
same rejection counts), the distribution summary, whole simulate() outputs, the fallback to Python, and the native
path really being taken.

Skipped when the extension is not built (scripts/build-native.ps1)."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import math
import random
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import dcfmc, native
from test_dcfmc import calc_out, varied_base
from test_dcf import toy_base
from test_native_dcf import NAT, BUILT, Spy, outcome, same

SD_KEYS = ("growth", "margin", "capex", "wacc", "g")


def sds_of(**kw) -> dict:
    out = dcfmc.estimate_sds([])
    for k, v in kw.items():
        out[k] = {"sd": v, "source": "user", "n_hist": 0}
    return out


def outs():
    """A spread of calc outputs: Gordon / exit, mid-year or not, stubs, LTM-like dates, 5–10 years, a few bases."""
    yield calc_out()
    yield calc_out(varied_base())
    yield calc_out(A={"wacc": "12", "g": "4", "base": "fy", "tv": "exit", "exit": "8"})
    yield calc_out(A={"wacc": "9", "g": "2.5", "base": "fy", "mid": "0", "years": "7", "scenario": "bull"},
                   today=date(2026, 6, 30))
    yield calc_out(varied_base(), A={"wacc": "11", "g": "3", "base": "fy", "years": "10"}, today=date(2027, 2, 1))
    yield calc_out(A={"wacc": "4.2", "g": "3", "base": "fy"})            # many wacc_le_g rejections
    b = toy_base()
    b["balance"].update(net_debt=300, minorities=0, nonop=None)
    yield calc_out(b, A={"wacc": "10", "g": "3", "base": "fy", "margin": "1"}, px=12)


@BUILT
class ValueParityTest(unittest.TestCase):
    def test_random_perturbations(self):
        rng = random.Random(51)
        reasons = set()
        for out in outs():
            b = dcfmc.Base(out)
            for _ in range(400):
                args = (rng.gauss(0, rng.choice([3.0, 30.0, 120.0])), rng.gauss(0, rng.choice([2.0, 25.0])),
                        math.exp(rng.gauss(0, rng.choice([0.25, 2.0]))), rng.gauss(0, rng.choice([1.0, 8.0])),
                        rng.gauss(0, rng.choice([0.5, 4.0])))
                spy = Spy(NAT)
                with mock.patch.object(native, "module", return_value=spy):
                    got = b.value(*args)
                with native.python_only():
                    ref = b.value(*args)
                self.assertTrue(same(got, ref), (args, got, ref))
                self.assertEqual(spy.ok["dcfmc_value"], 1)
                reasons.add(ref[1])
        self.assertTrue({None, "wacc_nonpositive", "wacc_le_g", "revenue_nonpositive"} <= reasons, reasons)

    def test_edge_inputs(self):
        b = dcfmc.Base(calc_out())
        for args in ((0.0, 0.0, 1.0, 0.0, 0.0), (0, 0, 1, 0, 0), (math.nan, 0.0, 1.0, 0.0, 0.0), (0.0, 0.0, math.inf, 0.0, 0.0),
                     (0.0, 0.0, 1.0, math.inf, 0.0), (0.0, 0.0, 1.0, -7.0, 0.0), (0.0, -1e300, 1.0, 0.0, 0.0),
                     (-100.0, 0.0, 1.0, 0.0, 0.0), (0.0, 0.0, 0.0, 0.0, 0.0), (0.0, 0.0, 1.0, 1e30, 0.0), (0.0, 0.0, 1.0, 1e65, 0.0),
                     (0.0, 0.0, 1.0, 1e300, 0.0)):
            with native.python_only():
                ref = outcome(b.value, *args)
            got = outcome(b.value, *args)
            self.assertTrue(same(got, ref), (args, got, ref))
        b.price, b.shares = None, 0   # attributes are read at call time
        self.assertTrue(same(b.value(), b._value()))


@BUILT
class DrawsParityTest(unittest.TestCase):
    def check(self, out, n, seed, sds, expect_native=True):
        b = dcfmc.Base(out)
        use_g = b.method == "gordon"
        spy = Spy(NAT)
        with mock.patch.object(native, "module", return_value=spy):
            got = outcome(dcfmc._draws, b, n, seed, sds, use_g)
        with native.python_only():
            ref = outcome(dcfmc._draws_ref, b, n, seed, sds, use_g)
        self.assertTrue(same(got, ref), (n, seed))
        self.assertEqual(spy.ok["dcfmc_simulate"], 1 if expect_native else 0)
        return got[0]

    def test_seeds_sizes_and_sigmas(self):
        for out in outs():
            for seed in (0, 1, 7, 2 ** 31 - 1, -5, 2 ** 64 + 3, 2 ** 127 - 1, -(2 ** 127 - 1)):
                self.check(out, 300, seed, dcfmc.estimate_sds(out["history"]))
            for n in (0, 1, 2, 2000):
                self.check(out, n, 7, sds_of())
            self.check(out, 500, 3, sds_of(growth=0.0, margin=0.0, capex=0.0, wacc=0.0, g=0.0))
            self.check(out, 500, 3, sds_of(growth=30.0, margin=30.0, capex=2.0, wacc=10.0, g=5.0))
        vals, rej = self.check(calc_out(A={"wacc": "4.2", "g": "3", "base": "fy"}), 1000, 9, sds_of(wacc=3.0))
        self.assertGreater(rej["wacc_le_g"], 0)
        self.assertGreater(rej["wacc_nonpositive"], 0)

    def test_outside_the_kernel(self):
        out = calc_out()
        # seeds beyond i128, a bool seed: the Python loop (same answer, no kernel call)
        self.check(out, 50, 2 ** 130, sds_of(), expect_native=False)
        self.check(out, 50, True, sds_of(), expect_native=False)
        # exp overflow of the capex factor: Python raises OverflowError; the kernel hands over to Python
        b = dcfmc.Base(out)
        spy = Spy(NAT)
        with mock.patch.object(native, "module", return_value=spy):
            got = outcome(dcfmc._draws, b, 50, 1, sds_of(capex=1e6), True)
        with native.python_only():
            ref = outcome(dcfmc._draws_ref, b, 50, 1, sds_of(capex=1e6), True)
        self.assertEqual(got, ref)
        self.assertEqual(ref[1][0], OverflowError)
        self.assertEqual(spy.fallback["dcfmc_simulate"], 1)


@BUILT
class SummaryParityTest(unittest.TestCase):
    def test_random(self):
        rng = random.Random(61)
        lists = [[1.0, 1.0], [-3.0, 2.0], [0.0, -0.0, 0.0], [5.0] * 50, [1.0, 2.0, 3.0, 4.0, 5.0]]
        for _ in range(300):
            m = rng.choice([2, 3, 10, 101, 2000])
            lists.append([rng.gauss(rng.uniform(-5, 50), rng.uniform(0, 30)) for _ in range(m)])
            lists.append([rng.choice([1.0, 2.0, -1.0, 0.0]) for _ in range(m)])
        for xs in lists:
            xs = sorted(xs)
            for price in (None, 10.0, 0.5, 1e6, 3):
                spy = Spy(NAT)
                with mock.patch.object(native, "module", return_value=spy):
                    got = dcfmc._summary(xs, price)
                with native.python_only():
                    ref = dcfmc._summary_ref(xs, price)
                self.assertTrue(same(got, ref), (xs[:5], price))
                self.assertEqual(spy.ok["dcfmc_summary"], 1)

    def test_percentile(self):
        rng = random.Random(62)
        for _ in range(500):
            xs = sorted(rng.uniform(-100, 100) for _ in range(rng.randint(1, 60)))
            p = rng.choice([0, 1, 5, 50, 99, 100, rng.uniform(0, 100)])
            self.assertTrue(same(NAT.dcfmc_percentile(xs, p), dcfmc.percentile(xs, p)), (xs, p))
        self.assertIsNone(NAT.dcfmc_percentile([], 50))


@BUILT
class SimulateParityTest(unittest.TestCase):
    """Whole simulate() outputs (draws, stats, percentiles, histogram, tornado, warnings), native vs Python only."""

    def test_outputs(self):
        for out in outs():
            for n, seed, sd in ((2000, 7, None), (300, 1, {"wacc": 3.0}), (100, 5, {k: 0.0 for k in SD_KEYS}),
                                (400, 2 ** 40, {"growth": 25.0, "capex": 2.0})):
                spy = Spy(NAT)
                with mock.patch.object(native, "module", return_value=spy):
                    got = dcfmc.simulate(out, n, seed, sd)
                with native.python_only():
                    ref = dcfmc.simulate(out, n, seed, sd)
                self.assertTrue(same(got, ref), (n, seed, sd))
                self.assertEqual(spy.ok["dcfmc_simulate"], 1)
                self.assertGreater(spy.ok["dcfmc_value"], 1)    # parity check + tornado


if __name__ == "__main__":
    unittest.main()
