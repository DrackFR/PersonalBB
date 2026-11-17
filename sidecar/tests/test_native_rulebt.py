"""Rust kernels of rulebt (sidecar/native/src/rulebt.rs): exact parity with the Python references on random and edge
inputs (results to the last bit, None positions, int / float types, exception types), the fallback for arguments the
kernels do not cover, and the native path really being taken by run().

Skipped when the extension (or its rulebt kernels) is not built."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import copy
import math
import random
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import garch, native, regimes
from personalbb_worker import rulebt as R

NAT = native.module()
HAVE = NAT is not None and hasattr(NAT, "rulebt_simulate")
BUILT = unittest.skipUnless(HAVE, f"rulebt kernels not built ({native.status()['reason']})")
NAN, INF = float("nan"), float("inf")
_PATCHES = []


def _python_only(fn):
    def call(*a, **kw):
        with native.python_only():
            return fn(*a, **kw)
    return call


def setUpModule():
    """A build with the rulebt feature alone lacks the kernels of the modules rulebt calls (backtest.metrics,
    regimes.fit, garch.fit), whose wiring then fails: run those in pure Python here (their parity is their tests')."""
    if not HAVE:
        return
    rng = random.Random(0)
    x = [rng.gauss(0, 0.01) for _ in range(150)]
    probes = [(R, "_base_metrics", lambda: R._base_metrics([1.0, 1.1, 1.2], ["2020-01-01", "2021-01-04", "2022-01-03"],
                                                           [1.0, 1.0, 1.0])),
              (regimes, "fit", lambda: regimes.fit(x, 2)), (regimes, "label_states", lambda: regimes.label_states([0.0, 1.0], [1.0, 1.0])),
              (garch, "fit", lambda: garch.fit(x))]
    for mod, name, probe in probes:
        try:
            probe()
        except AttributeError:
            p = mock.patch.object(mod, name, _python_only(getattr(mod, name)))
            p.start()
            _PATCHES.append(p)


def tearDownModule():
    while _PATCHES:
        _PATCHES.pop().stop()


def same(a, b) -> bool:
    """Exact equality, NaN equal to NaN, types included (nested lists/dicts/tuples)."""
    if isinstance(a, float) and isinstance(b, float):
        return a == b or (math.isnan(a) and math.isnan(b))
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return type(a) is type(b) and len(a) == len(b) and all(same(p, q) for p, q in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return list(a) == list(b) and all(same(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


def outcome(fn, *args, **kw):
    try:
        return "ok", fn(*copy.deepcopy(args), **copy.deepcopy(kw))
    except Exception as e:  # the exception type must match
        return "raised", type(e)


def synth(n=600, seed=3, mu=0.0003, sd=0.015, d0=date(2015, 1, 5), gap=0.004):
    rng = random.Random(seed)
    ds, c, o, p, d = [], [], [], 100.0, d0
    while len(ds) < n:
        if d.weekday() < 5:
            g, i = rng.gauss(0, gap), rng.gauss(mu, sd)
            o.append(p * math.exp(g))
            p *= math.exp(g + i)
            c.append(p)
            ds.append(d.isoformat())
        d += timedelta(days=1)
    return ds, c, o


def cdi_index(n, rate=0.0004):
    idx = [1.0]
    for _ in range(n - 1):
        idx.append(idx[-1] * (1 + rate))
    return idx


class Parity(unittest.TestCase):
    def check(self, fn, *args, **kw):
        got = outcome(fn, *args, **kw)
        with native.python_only():
            ref = outcome(fn, *args, **kw)
        self.assertTrue(same(got, ref), f"{fn.__name__}: native {str(got)[:300]} != python {str(ref)[:300]}")
        return got


@BUILT
class IndicatorTest(Parity):
    def test_sma(self):
        rng = random.Random(1)
        xs = [[], [1.5], [2.0] * 50, [rng.gauss(0, 1) for _ in range(300)], [rng.uniform(1, 1e6) for _ in range(400)],
              [0.1] * 30, [1.0, NAN, 2.0, 3.0, 4.0], [1.0, INF, 2.0, 3.0], [1e308, 1e308, -1e308, 5.0], [-1.0, -2.0, -3.5]]
        for x in xs:
            for n in (1, 2, 3, 7, 20, len(x), len(x) + 1, 0, -1, -5, 10 ** 15):
                self.check(R.sma, x, n)
        self.check(R.sma, [1, 2, 3, 4], 2)          # ints: Python path
        self.check(R.sma, [1.0, 2.0], 2.0)           # float window: Python path
        self.check(R.sma, [1.0, 2.0, None], 2)       # TypeError either way

    def test_log_returns(self):
        rng = random.Random(2)
        for c in ([], [5.0], [rng.uniform(1, 200) for _ in range(500)], [1.0, 0.0, 2.0], [1.0, -2.0], [0.0, 1.0],
                  [1.0, NAN, 2.0], [1.0, INF, 3.0], [1e-300, 1e300], [3, 4.0]):
            self.check(R.log_returns, c)

    def test_ewma_sigma(self):
        rng = random.Random(3)
        r = [None] + [rng.gauss(0, 0.01) for _ in range(800)]
        gaps = [None if i % 17 == 0 else v for i, v in enumerate(r)]
        for x in (r, gaps, [], [None] * 30, [0.01, -0.01] * 50, [1e200] * 40, [NAN] + r[1:60], [INF] * 30):
            for lam, seed in ((0.94, 20), (0.5, 1), (0.99, 0), (1.5, 5), (0.94, -3), (0.0, 20), (1.0, 20)):
                self.check(R.ewma_sigma, x, lam, seed)
        self.check(R.ewma_sigma, [None, 1, 2] * 10, 0.94, 2)   # ints: Python path
        self.check(R.ewma_sigma, r, 1, 20)                    # int lambda: Python path

    def test_refit_points(self):
        ds, _, _ = synth(1500)
        for first in (0, 1, 499, 500, 1499, 1500, 2000, -1, -5):
            self.check(R.refit_points, ds, first)
        self.check(R.refit_points, [], 0)
        self.check(R.refit_points, ["2020", "2020x", "202", "ação-1", "ação-2", "açãx"], 0)
        self.check(R.refit_points, ["2020-01-01", 5], 0)

    def test_garch_paths(self):
        rng = random.Random(4)
        r = [None] + [rng.gauss(0, 0.012) for _ in range(900)]
        segs = [(500, 700, 1, 0.0003, 2e-6, 0.08, 0.9, 1.4e-4), (700, 901, 200, -0.0001, 1e-6, 0.1, 0.85, 2e-4)]
        self.check(R._garch_paths, r, segs)
        self.check(R._garch_paths, r, [(1, 901, 1, 0.0, 1e-6, 0.05, 0.94, 1e-4)])
        self.check(R._garch_paths, r, [(1, 50, 1, 0.0, -1e-3, 0.05, 0.5, 1e-4)])          # h < 0 → σ 0
        self.check(R._garch_paths, r, [(1, 10, 1, 0.0, 1e-6, 0.05, 0.94, NAN)])
        self.check(R._garch_paths, r, [(0, 10, 0, 0.0, 1e-6, 0.05, 0.94, 1e-4)])          # r[0] is None: TypeError
        self.check(R._garch_paths, [None, 1e200, 0.1], [(1, 3, 1, 0.0, 1e-6, 0.05, 0.94, 1e-4)])  # ** 2 overflows
        self.check(R._garch_paths, r, [(1, 950, 1, 0.0, 1e-6, 0.05, 0.94, 1e-4)])         # IndexError
        self.check(R._garch_paths, r, [(1, 20, 1, 0, 0, 0, 1, 1)])                        # int parameters
        self.check(R._garch_paths, [None, 1, 2], [(1, 3, 1, 0.0, 1e-6, 0.05, 0.94, 1e-4)])


@BUILT
class HmmFilterTest(Parity):
    @staticmethod
    def params(rng, k):
        means = [rng.gauss(0, 0.002) for _ in range(k)]
        vars_ = [rng.uniform(2e-5, 6e-4) for _ in range(k)]
        A = []
        for _ in range(k):
            row = [rng.uniform(0.01, 1) for _ in range(k)]
            row[len(A)] += k * 5
            s = sum(row)
            A.append([v / s for v in row])
        pi = [rng.uniform(0.1, 1) for _ in range(k)]
        s = sum(pi)
        return {"means": means, "vars": vars_, "A": A, "pi": [v / s for v in pi]}

    def test_clip_bounds(self):
        rng = random.Random(5)
        for x in ([], [0.0] * 10, [0.01] * 9, [0.01] * 6 + [0.02, 0.03, -0.5], [rng.gauss(0, 0.01) for _ in range(2520)],
                  [0.0 if i % 5 == 0 else rng.gauss(0, 0.01) for i in range(700)], [1e300] * 3 + [-1e300],
                  [1e308, -1e308, 1e308], [0.01, NAN, 0.02], [0.01, INF, 0.02], [0.5], [-0.25, 0.25]):
            self.check(R._clip_bounds, x)

    def test_forward_kernel_matches_python(self):
        rng = random.Random(6)
        xs = [0.0 if i % 23 == 0 else rng.gauss(0, 0.015) for i in range(1500)] + [0.4, -0.6, 1e-320]
        for k in (1, 2, 3, 4, 5):
            f = self.params(rng, k)
            for bounds in (None, R._clip_bounds_py(xs), (-0.01, 0.01)):
                for alpha0 in (None, f["pi"]):
                    got = NAT.rulebt_forward(xs, f["means"], f["vars"], f["A"], f["pi"], bounds, alpha0)
                    self.assertTrue(same(got, R._forward(xs, f, bounds, alpha0)), (k, bounds, alpha0))

    def test_filtered_states(self):
        rng = random.Random(7)
        xs = [0.0 if i % 31 == 0 else rng.gauss(0, 0.015) for i in range(1200)]
        for k in (2, 3, 4, 5):
            f = self.params(rng, k)
            b = R._clip_bounds_py(xs)
            for skip in (0, 1, 500, 1199, 1200, 5000, -10):
                self.check(R._filtered_states, xs, f, b, k, skip)
            self.check(R._filtered_states, xs, f, None, k, 0)
            self.check(R._filtered_states, xs[:50], f, b, k + 1, 0)    # IndexError
            self.check(R._filtered_states, xs[:50], f, b, 0, 0)        # max() of an empty range
            self.check(R._filtered_states, [], f, b, k, 0)
        f = self.params(rng, 3)
        ties = {"means": [0.0, 0.0, 0.0], "vars": [1e-4] * 3, "A": [[1 / 3] * 3] * 3, "pi": [1 / 3] * 3}
        self.check(R._filtered_states, xs[:100], ties, None, 3, 0)
        for bad in ({"vars": [1e-4, 0.0, 1e-4]}, {"vars": [1e-4, -1e-4, 1e-4]}, {"vars": [1e-4, -0.0, 1e-4]},
                    {"means": [0.0, NAN, 0.0]}, {"vars": [1e-4, INF, 1e-4]}, {"vars": [5e-324, 1e-4, 1e-4]}):
            self.check(R._filtered_states, xs[:100], f | bad, None, 3, 0)
        self.check(R._filtered_states, [1e200, 0.01], f, None, 3, 0)              # (x - m) ** 2 overflows
        self.check(R._filtered_states, [1e200, 0.01], f, (-0.1, 0.1), 3, 0)       # clipped first
        self.check(R._filtered_states, [NAN, 0.01, INF, -INF], f, None, 3, 0)
        self.check(R._filtered_states, xs[:40], f | {"A": [[1, 0, 0], [0, 1, 0], [0, 0, 1]]}, None, 3, 0)  # ints


@BUILT
class SignalTest(Parity):
    def test_directions(self):
        ds, c, _ = synth(900, seed=8)
        idx = cdi_index(900, 0.0005)
        reg = [None] * 300 + [random.Random(9).choice(["alta", "lateral", "lateral2", "baixa", "crash"]) for _ in range(600)]
        rule_sets = [{}, {"ma": (20, 100)}, {"ma": (100, 20)}, {"pma": 50}, {"mom": 6}, {"mom": 6, "momref": "CDI"},
                     {"ma": (10, 200), "pma": 150, "mom": 3}, {"ma": (2, 3), "mom": 12, "momref": "CDI"},
                     {"ma": None, "pma": 0, "mom": 0}, {"ma": (5, 5)}, {"ma": (1, 900)}, {"pma": 901}, {"mom": 50}]
        for rules in rule_sets:
            for cdi in (None, idx):
                for regime in (None, reg):
                    self.check(R.directions, c, rules, cdi, regime)
        self.check(R.directions, [1.0] * 3, {}, None, None)
        self.check(R.directions, [], {"ma": (2, 3)}, None, None)
        self.check(R.directions, c, {"ma": (0, 5)}, None, None)             # ZeroDivisionError
        self.check(R.directions, c, {"pma": -3}, None, None)                # IndexError
        self.check(R.directions, c, {"mom": -1}, None, None)                # IndexError
        self.check(R.directions, c, {"mom": 1, "momref": "CDI"}, idx[:100], None)   # IndexError
        self.check(R.directions, [1.0, 0.0] * 40, {"mom": 1}, None, None)  # ZeroDivisionError
        self.check(R.directions, c, {}, None, reg[:500])                    # IndexError
        self.check(R.directions, c, {"ma": (2, 3, 4)}, None, None)          # ValueError (unpack)
        self.check(R.directions, c, {"pma": 5.0}, None, None)               # Python path
        self.check(R.directions, [1, 2, 3] * 30, {"pma": 5}, None, None)    # ints: Python path
        self.check(R.directions, [1.0, NAN, INF, 2.0] * 30, {"ma": (2, 5), "mom": 1}, None, None)

    def test_targets(self):
        rng = random.Random(10)
        d = [None] * 20 + [rng.choice([1, -1, 0]) for _ in range(500)]
        sig = [None] * 25 + [rng.choice([rng.uniform(0.05, 0.6), 0.0, -0.1, NAN, INF]) for _ in range(495)]
        for side in ("LONG", "LS"):
            for vt in (None, 0.15, 0.4, 15):
                for cap in (1.0, 2.5, 0.1, NAN):
                    for sigma in (sig, None, [], sig[:300]):
                        self.check(R.targets, d, sigma, side, vt, cap)
        self.check(R.targets, d, sig, "LS", 0.15, 2)                 # int cap: Python path (int targets)
        self.check(R.targets, d, sig, "LS", None, 2)
        self.check(R.targets, [1.0, -1.0, 0.5, -0.0, None], sig[25:30], "LONG", 0.2, 1.0)
        self.check(R.targets, [True, 1], sig[25:27], "LS", 0.2, 1.0)  # bool: Python path
        self.check(R.targets, d, sig, None, 0.15, 1.0)               # side not a str: Python path


@BUILT
class SimulateTest(Parity):
    def cases(self):
        rng = random.Random(11)
        ds, c, o = synth(700, seed=12)
        o2 = [None if i % 13 == 0 else (0.0 if i % 29 == 0 else v) for i, v in enumerate(o)]
        cash = [0.0] + [0.0004] * 699
        want = [None] * 40 + [rng.choice([1.0, -1.0, 0.0, 0.5, 2.0, -1.5, 1e-13, None]) for _ in range(660)]
        smooth = [None] * 40 + [0.5 + 0.2 * math.sin(i / 9) for i in range(660)]
        return ds, c, o, o2, cash, want, smooth

    def test_simulate(self):
        ds, c, o, o2, cash, want, smooth = self.cases()
        for opens in (o, o2):
            for w in (want, smooth, [1.0] * 700, [0.0] * 700, [-1.0] * 700):
                for mode in ("OPEN", "CLOSE"):
                    for kw in ({}, {"cost_bps": 0, "slip_bps": 0}, {"cost_bps": 10.0, "slip_bps": 2.5, "borrow": 2.52},
                               {"band": 0.1}, {"band": 0, "borrow": 3}):
                        for start in (0, 39, 300, 698, 699, 700):
                            self.check(R.simulate, ds, c, opens, cash, w, start, mode, **kw)

    def test_simulate_edges(self):
        ds, c, o, o2, cash, want, smooth = self.cases()
        crash = c[:300] + [x * 0.01 for x in c[300:]]
        self.check(R.simulate, ds, crash, o, cash, [3.0] * 700, 10, "OPEN")       # ruin with leverage
        self.check(R.simulate, ds, crash, o, cash, [-3.0] * 700, 10, "CLOSE")
        jump = c[:300] + [x * 200 for x in c[300:]]
        self.check(R.simulate, ds, jump, None, cash, [-2.0] * 700, 10, "CLOSE")   # short ruin; o unused at the close
        z = list(c)
        z[400] = 0.0
        self.check(R.simulate, ds, z, o, cash, smooth, 10, "OPEN")               # ZeroDivisionError
        self.check(R.simulate, ds, c[:500], o, cash, smooth, 10, "OPEN")         # IndexError
        self.check(R.simulate, ds, c, o[:500], cash, smooth, 10, "CLOSE")        # o unused at the close
        self.check(R.simulate, ds, c, o, cash, smooth, -5, "OPEN")               # negative start (Python indexing)
        self.check(R.simulate, ds[:1], c, o, cash, smooth, 0, "OPEN")
        self.check(R.simulate, [], [], [], [], [], 0, "OPEN")
        self.check(R.simulate, ds, c, o, cash, [NAN if v is not None else None for v in smooth], 10, "OPEN")
        self.check(R.simulate, ds, c, o, cash, [1] * 700, 10, "OPEN")            # int targets: Python path
        self.check(R.simulate, ds, c, o, cash, smooth, 10.0, "OPEN")             # TypeError either way
        self.check(R.simulate, ds, c, o, cash, smooth, 10, "NOW")                # anything but OPEN = at the close
        ints = [int(x) for x in c]
        self.check(R.simulate, ds, ints, o, cash, smooth, 10, "CLOSE")           # int prices: Python path


@BUILT
class MetricsTest(Parity):
    def test_perf_and_sortino(self):
        rng = random.Random(13)
        ds, c, _ = synth(800, seed=14)
        v = [x / c[0] for x in c]
        rf = cdi_index(800)
        self.check(R.perf, v, ds, rf)
        self.check(R.perf, v, ds, [1.0] * 800)
        for vals, idx in ((v, rf), ([1.0] * 10, [1.0] * 10), ([1.0], [1.0]), ([], []), (v[:50], rf[:30]),
                          ([1.0, 0.0, 2.0, 0.0, 1.0], [1.0] * 5), ([1.0, 1.1, 1.2], [1.0, 0.0, 1.0]),
                          ([1.0, 1e300, 1e-300, 2.0], [1.0] * 4), ([1.0, NAN, 2.0], [1.0] * 3),
                          ([rng.uniform(0.5, 2) for _ in range(500)], rf[:500]), ([1, 2, 3], [1.0] * 3)):
            self.check(R._sortino, vals, idx)

    def test_trade_stats(self):
        ds, c, o = synth(600, seed=15)
        want = [None] * 30 + [1.0 if (i // 40) % 2 else -0.5 for i in range(570)]
        s = R._simulate(ds, c, o, [0.0] * 600, want, 30, "OPEN", band=0.0)
        for held in (s["held"], [], [0.0] * 5, [1e-10, -1e-10, 2e-9, -3.0, NAN, INF]):
            self.check(R.trade_stats, s["trades"], held, 2.2, s)
            self.check(R.trade_stats, [], held, 0.0, s)
        self.check(R.trade_stats, s["trades"], [1, 0, -1], 2.2, s)


@BUILT
class MonteCarloTest(Parity):
    def test_monte_carlo(self):
        rng = random.Random(16)
        rets = [rng.gauss(0.0004, 0.01) for _ in range(2520)]
        for args in ((rets, 3650, 500), (rets, 3650, 100, 5, 1), (rets[:30], 40, 100, 126), (rets, 3650, 100, 21, 0),
                     ([0.001] * 500, 730, 100), ([0.0] * 300, 400, 100), ([-1.0] + rets[:200], 300, 100),
                     (rets[:100], 0, 100), (rets[:100], -5, 100), ([5.0] * 400, 30, 100), ([], 365, 100)):
            self.check(R.monte_carlo, *args)
        self.check(R.monte_carlo, rets[:200], 365, 100, 21, 7, 0.1)
        self.check(R.monte_carlo, rets[:200], 365, 0)            # ZeroDivisionError in the means
        self.check(R.monte_carlo, rets[:200], 365, 100, 21, 7.0)  # float seed: Python path
        self.check(R.monte_carlo, [0, 1] * 50, 365, 100)          # ints: Python path

    def test_paths_kernel(self):
        rng = random.Random(17)
        rets = [rng.gauss(0.0005, 0.012) for _ in range(1000)]
        for years in (2.7, 0.5, 1e-300, 0.0, -1.0, INF):
            for seed in (7, 0, -7, 2 ** 40):
                self.check(_paths, rets, years, 50, 21, seed)
        self.check(_paths, [1e10] * 50, 0.01, 10, 21, 7)                    # ** (1 / years) overflows
        with self.assertRaises(ValueError):
            NAT.rulebt_mc_paths(rets, 2.0, 10, 0, 7)                         # Python never ends here

    def test_quantile_and_hist(self):
        rng = random.Random(18)
        xs = [rng.gauss(0, 1) for _ in range(500)]
        for data in (xs, [1.0], [2.0] * 9, [0.0, -0.0, 0.0, -0.0], [1.0, INF, -INF, 3.0], [3.0, 1.0]):
            for q in (0.0, 0.05, 0.5, 0.95, 1.0, -0.5, 1.7):
                self.assertTrue(same(outcome(NAT.rulebt_quantile, data, q), outcome(R.quantile, data, q)), (data[:3], q))
        for data, q in (([], 0.5), (xs, NAN), (xs, INF)):
            self.assertTrue(same(outcome(NAT.rulebt_quantile, data, q), outcome(R.quantile, data, q)), (data[:3], q))
        self.assertIsNone(NAT.rulebt_quantile([1.0, NAN, 2.0], 0.5))       # NaN in a sort: not twinned
        for data in (xs, [1.0], [3.0] * 40, [1e12, 1e12 + 1e-4], [NAN, 1.0, 2.0], [1.0, NAN, 2.0], [1.0, INF], [], [-1e300, 1e300]):
            for bins in (24, 1, 0, -2, 3):
                self.check(R._hist, data, bins)


def _paths(rets, years, n, block, seed):
    k = None if native.module() is None else NAT.rulebt_mc_paths
    return k(rets, years, n, block, seed) if k is not None else R._mc_paths(rets, years, n, block, seed)


@BUILT
class EngineTest(Parity):
    def cfg(self, **kw):
        base = dict(rules={"ma": (20, 100), "pma": None, "mom": None, "momref": "0", "regm": False, "k": 4}, vt=None,
                    vol="EWMA", cap=1.0, band=0.0, side="LONG", exec="OPEN", cost=5.0, slip=5.0, borrow=0.0,
                    fit="EXPANDING", split_date=None, split_pct=0.7, wf=True, mc=200, block=21,
                    window_start="2016-01-01", cash="CDI")
        return base | kw

    def run_both(self, n, cfg, seed=3):
        ds, c, o = synth(n, seed=seed)
        R._bad_opens(c, o)
        cash = [0.0] + [0.0004] * (n - 1)
        idx = cdi_index(n)
        got = outcome(R.run, ds, c, o, cash, idx, cfg)
        with native.python_only():
            ref = outcome(R.run, ds, c, o, cash, idx, cfg)
        for x in (got, ref):
            if x[0] == "ok":
                x[1].pop("elapsed_ms")
        self.assertTrue(same(got, ref), str(cfg)[:200])
        return got

    def test_run_configs(self):
        rules = self.cfg()["rules"]
        for kw in ({}, {"vt": 0.15, "band": 0.1}, {"side": "LS", "borrow": 2.0, "exec": "CLOSE"},
                   {"rules": rules | {"ma": None, "pma": 100, "mom": 6, "momref": "CDI"}, "vt": 0.2, "cap": 2.0},
                   {"rules": rules | {"ma": (50, 200), "mom": 3}, "side": "LS", "split_date": "2018-06-01"},
                   {"rules": rules | {"ma": None}, "wf": True, "mc": 0}, {"cost": 0.0, "slip": 0.0, "mc": 100, "block": 5}):
            self.run_both(1500, self.cfg(**kw))

    def test_walk_forward_trials(self):
        """walk_forward.trials (every grid configuration as a trial for overfit.py) is the same on both paths."""
        rules = self.cfg()["rules"]
        got = self.run_both(1500, self.cfg(rules=rules | {"mom": 6}, mc=0))
        tr = got[1]["walk_forward"]["trials"]
        self.assertEqual(tr["n"], 36)
        self.assertEqual(len(tr["params"]), 36)
        self.assertEqual(len(tr["sharpe_ann"]), 36)
        self.assertEqual(tr["n_obs"], tr["pbo"]["n_rows"])
        self.assertEqual(tr["pbo"]["n_configs"], 36)
        self.assertTrue(0 <= tr["pbo"]["value"] <= 1)

    def test_run_short_history_raises_alike(self):
        self.run_both(300, self.cfg(rules=self.cfg()["rules"] | {"ma": (50, 250)}))

    def test_hmm_and_garch(self):
        # regimes.fit / garch.fit run in Python here when their kernels are not in this build: keep the sample small
        ds, c, _ = synth(760, seed=19)
        r = R.log_returns(c)
        for mode in ("EXPANDING", "FULL"):
            self.check(R.hmm_states, r, 2, mode, 600, ds)
            self.check(R.garch_sigma, r, mode, 600, ds)

    def test_kernels_answer_typical_inputs(self):
        """None would mean a silent Python fallback, which would make the parity checks above Python vs Python."""
        ds, c, o = synth(800)
        r = R._log_returns(c)
        f = HmmFilterTest.params(random.Random(1), 3)
        want = R._targets(R._directions(c, {"ma": (20, 100)}, None, None), None, "LONG", None, 1.0)
        calls = {
            "sma": (c, 20), "log_returns": (c,), "ewma_sigma": (r, 0.94, 20), "refit_points": (ds, 500),
            "garch_paths": (r, [(500, 800, 1, 0.0, 1e-6, 0.05, 0.94, 1e-4)]), "clip_bounds": (r[1:], 10.0),
            "forward": (r[1:], f["means"], f["vars"], f["A"], f["pi"], None),
            "forward_states": (r[1:], f["means"], f["vars"], f["A"], f["pi"], (-0.1, 0.1), 3, 0),
            "directions": (c, (20, 100, 50, 6, True), cdi_index(800), ["alta"] * 800, R.LONG_KEYS),
            "targets": ([1, -1, None, 0], [0.2, 0.1, 0.3, None], "LS", 0.15, 1.0),
            "simulate": (c, o, [0.0] * 800, want, 100, 800, "OPEN", 5.0, 5.0, 0.0, 0.0),
            "sortino": (c, cdi_index(800)), "held_stats": ([0.5, -0.2, 0.0],), "quantile": (c, 0.3),
            "hist": (c, 24), "mc_paths": (r[1:], 3.0, 20, 21, 7),
            "wf_runs": (c, o, [0.0] * 800, None, [(20, 100, None, None, False)], None, R.LONG_KEYS, None, "LONG",
                        None, 1.0, 100, 800, "OPEN", 5.0, 5.0, 0.0, 0.0),
        }
        for name, args in calls.items():
            self.assertIsNotNone(getattr(NAT, "rulebt_" + name)(*args), name)
        runs = NAT.rulebt_wf_runs(*calls["wf_runs"])
        self.assertIsNotNone(runs.select([0.0] * 699, [(300, 699)], 0.001))

    def test_native_path_is_taken(self):
        ds, c, o = synth(1500)
        cash = [0.0] + [0.0004] * 1499
        idx = cdi_index(1500)
        refs = ["_sma", "_log_returns", "_ewma_sigma", "_directions", "_targets", "_simulate", "_sortino", "_held_stats",
                "_mc_paths", "_hist_py", "_wf_runs", "_wf_select", "_wf_trials"]
        boom = {name: mock.patch.object(R, name, side_effect=AssertionError(name)) for name in refs}
        for p in boom.values():
            p.start()
        try:
            out = R.run(ds, c, o, cash, idx, self.cfg(vt=0.15, band=0.1, mc=100))
            self.assertTrue(out["walk_forward"]["years"])
            r = R.log_returns(c[:760])
            with mock.patch.object(R, "_filtered_states_py", side_effect=AssertionError("hmm")), \
                    mock.patch.object(R, "_clip_bounds_py", side_effect=AssertionError("clip")), \
                    mock.patch.object(R, "_garch_paths", side_effect=AssertionError("garch")):
                R.hmm_states(r, 2, "EXPANDING", 600, ds[:760])
                R.garch_sigma(r, "EXPANDING", 600, ds[:760])
        finally:
            for p in boom.values():
                p.stop()


if __name__ == "__main__":
    unittest.main()
