"""techind's Rust twins (sidecar/native/src/techind.rs): exact parity with the Python reference on random and edge
series, the fallback to Python for inputs the kernels do not take (ints, odd periods, unequal lengths…), the same
exceptions, and the native path really being taken.

Skipped when the extension is not built, or built without the techind kernels."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import math
import random
import threading
import time
import unittest
from unittest import mock

from personalbb_worker import native
from personalbb_worker import techind as T

NAT = native.module()
BUILT = unittest.skipUnless(NAT is not None and hasattr(NAT, "techind_sma"),
                            f"techind kernels not built ({native.status()['reason']})")

NAN, INF = float("nan"), float("inf")


def same(a, b) -> bool:
    """Exact equality: same types (int vs float), floats to the bit (the sign of 0 included, NaN equal to NaN), same
    None positions, same dict key order."""
    if type(a) is not type(b):
        return False
    if isinstance(a, float):
        if math.isnan(a):
            return math.isnan(b)
        return a == b and math.copysign(1.0, a) == math.copysign(1.0, b)
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(same(p, q) for p, q in zip(a, b))
    if isinstance(a, dict):
        return list(a) == list(b) and all(same(a[k], b[k]) for k in a)
    return a == b


def where(a, b) -> str:
    """The first difference, for the failure message."""
    if isinstance(a, dict) and isinstance(b, dict):
        for k in a:
            if not same(a[k], b.get(k)):
                return f"[{k!r}]" + where(a[k], b.get(k))
        return f" keys {list(a)} != {list(b)}"
    if isinstance(a, list) and isinstance(b, list):
        for i, (p, q) in enumerate(zip(a, b)):
            if not same(p, q):
                return f"[{i}] {p!r} != {q!r}"
        return f" len {len(a)} != {len(b)}"
    return f" {a!r} != {b!r}"


def outcome(fn, *args):
    try:
        return ("ok", fn(*args))
    except Exception as e:  # the exception type is part of the contract
        return ("err", type(e))


# ------------------------------------------------------------------ inputs

def walk(n: int, seed: int, start: float = 100.0, vol: float = 0.02, holes: float = 0.0, specials: float = 0.0,
         flat: float = 0.0) -> list:
    """A random-walk close; `holes` = share of None, `specials` = share of NaN / ±inf / bools, `flat` = share of bars
    repeating the previous value (flat RSI / KAMA windows, zero ranges)."""
    rng = random.Random(seed)
    x, out = start, []
    for _ in range(n):
        u = rng.random()
        if u < flat:
            pass
        else:
            x = x * math.exp(rng.gauss(0, vol))
        r = rng.random()
        if r < holes:
            out.append(None)
        elif r < holes + specials:
            out.append(rng.choice([NAN, INF, -INF, True, False]))
        else:
            out.append(x)
    return out


def bars(n: int, seed: int, **kw) -> dict:
    """high / low / close / volume around a walk; the gaps and specials of each column are independent."""
    rng = random.Random(seed + 1000)
    c = walk(n, seed, **kw)
    h, lo, v = [], [], []
    for x in c:
        base = x if isinstance(x, float) and math.isfinite(x) else 100.0
        h.append(base * (1 + abs(rng.gauss(0, 0.01))) if rng.random() > 0.9 * kw.get("flat", 0) else base)
        lo.append(base * (1 - abs(rng.gauss(0, 0.01))) if rng.random() > 0.9 * kw.get("flat", 0) else base)
        v.append(rng.choice([0.0, 1.0, 250.0]) if rng.random() < 0.1 else rng.random() * 1e6)
    holes, specials = kw.get("holes", 0.0), kw.get("specials", 0.0)
    for col in (h, lo, v):
        for i in range(n):
            r = rng.random()
            if r < holes:
                col[i] = None
            elif r < holes + specials:
                col[i] = rng.choice([NAN, INF, -INF, True])
    return {"high": h, "low": lo, "close": c, "volume": v}


def cases():
    """(name, bars) for the parity runs: random walks of several lengths with and without gaps, and edge series."""
    yield "empty", {"high": [], "low": [], "close": [], "volume": []}
    yield "one", {"high": [10.5], "low": [9.5], "close": [10.0], "volume": [100.0]}
    yield "two", {"high": [10.5, 11.0], "low": [9.5, 10.0], "close": [10.0, 10.5], "volume": [100.0, 0.0]}
    flat = [7.25] * 40
    yield "constant", {"high": flat, "low": flat, "close": flat, "volume": [5.0] * 40}
    z = [0.0] * 30
    yield "zeros", {"high": z, "low": z, "close": z, "volume": z}
    yield "signed-zeros", {"high": [0.0, -0.0] * 15, "low": [-0.0, 0.0] * 15, "close": [-0.0] * 30,
                           "volume": [0.0, -0.0, 1.0] * 10}
    neg = walk(120, 3, start=-50.0)
    yield "negative", {"high": [x + 1.0 for x in neg], "low": [x - 1.0 for x in neg], "close": neg,
                       "volume": [-1.0, 2.0, 3.0] * 40}
    yield "tiny", {k: [x * 1e-300 for x in v] for k, v in bars(80, 4).items()}
    yield "huge", {k: [x * 1e300 for x in v] for k, v in bars(80, 5).items()}  # overflows to inf / OverflowError
    yield "steps", {"high": [1.0, 2.0, 3.0, 3.0, 3.0, 2.0, 2.0, 2.0, 2.0, 5.0] * 6,
                    "low": [0.5, 1.5, 2.5, 3.0, 3.0, 1.5, 2.0, 2.0, 1.0, 4.0] * 6,
                    "close": [1.0, 2.0, 3.0, 3.0, 3.0, 2.0, 2.0, 2.0, 2.0, 5.0] * 6,
                    "volume": [0.0, 1.0, 0.0, 0.0, 3.0, 1.0, 0.0, 0.0, 0.0, 9.0] * 6}
    yield "no-volume", dict(bars(60, 6), volume=None)
    yield "empty-volume", dict(bars(10, 7), volume=[])
    yield "zero-volume", dict(bars(50, 8), volume=[0.0] * 50)
    for i, n in enumerate((60, 300)):
        yield f"walk-{n}", bars(n, 10 + i)
        yield f"holes-{n}", bars(n, 20 + i, holes=0.05)
        yield f"specials-{n}", bars(n, 30 + i, holes=0.03, specials=0.05)
        yield f"flat-{n}", bars(n, 40 + i, flat=0.3)
    yield "long-flat-holes", bars(700, 50, holes=0.01, flat=0.5, vol=0.001)


N = (1, 2, 3, 5, 14, 20, 50, 400)

# public name -> (bars, params) -> argument tuples
CALLS = {
    "sma": lambda b: [(b["close"], n) for n in N] + [(b["volume"] or [], n) for n in (1, 5)],
    "ema": lambda b: [(b["close"], n) for n in N],
    "wilder": lambda b: [(b["close"], n) for n in N],
    "stdev": lambda b: [(b["close"], n) for n in N] + [(b["volume"] or [], 3)],
    "bollinger": lambda b: [(b["close"], n, k) for n in (1, 2, 5, 20) for k in (2, 2.0, 0.5, -1.5, 0.0, 10)],
    "rsi": lambda b: [(b["close"], n) for n in N],
    "macd": lambda b: [(b["close"], *p) for p in ((12, 26, 9), (1, 1, 1), (3, 2, 5), (5, 35, 3))],
    "true_range": lambda b: [(b["high"], b["low"], b["close"])],
    "atr": lambda b: [(b["high"], b["low"], b["close"], n) for n in (1, 3, 14)],
    "rolling_max": lambda b: [(b[c], n) for c in ("close", "high") for n in N],
    "rolling_min": lambda b: [(b[c], n) for c in ("close", "low") for n in N],
    "vol_avg_prev": lambda b: [(b["volume"] or [], n) for n in (1, 2, 20)],
    "vol_ratio": lambda b: [(b["volume"] or [], n) for n in (1, 2, 20)],
    "vol_zscore": lambda b: [(b["volume"] or [], n) for n in (1, 2, 20)] + [(b["close"], 3)],
    "typical_price": lambda b: [(b["high"], b["low"], b["close"])],
    "keltner": lambda b: [(b["high"], b["low"], b["close"], *p)
                          for p in ((20, 10, 2), (1, 1, 1.5), (3, 5, 0.1), (5, 2, 10), (2, 3, -1.0))],
    "donchian": lambda b: [(b["high"], b["low"], n) for n in (1, 2, 20)],
    "supertrend": lambda b: [(b["high"], b["low"], b["close"], *p) for p in ((10, 3), (1, 1), (3, 0.5), (7, 20))],
    "psar": lambda b: [(b["high"], b["low"], *p)
                       for p in ((0.02, 0.2), (0.3, 0.05), (0.001, 1), (0.5, 0.5), (1, 1), (0.02, 1), (0.2, 0.02))],
    "cci": lambda b: [(b["high"], b["low"], b["close"], *p) for p in ((20, 0.015), (2, 1), (3, 0.001), (5, 0.0))],
    "williams_r": lambda b: [(b["high"], b["low"], b["close"], n) for n in (1, 2, 14)],
    "mfi": lambda b: [(b["high"], b["low"], b["close"], b["volume"], n) for n in (1, 2, 14)],
    "cmf": lambda b: [(b["high"], b["low"], b["close"], b["volume"], n) for n in (1, 2, 20)],
    "acc_dist": lambda b: [(b["high"], b["low"], b["close"], b["volume"])],
    "chaikin_osc": lambda b: [(b["high"], b["low"], b["close"], b["volume"], *p) for p in ((3, 10), (1, 2), (5, 5))],
    "aroon": lambda b: [(b["high"], b["low"], n) for n in (1, 2, 25)],
    "vortex": lambda b: [(b["high"], b["low"], b["close"], n) for n in (1, 2, 14)],
    "roc": lambda b: [(b["close"], n) for n in N],
    "trix": lambda b: [(b["close"], *p) for p in ((15, 9), (1, 1), (3, 2))],
    "kst": lambda b: [(b["close"], *p) for p in ((10, 15, 20, 30, 10, 10, 10, 15, 9), (1,) * 9,
                                                  (2, 3, 4, 5, 2, 2, 3, 3, 4))],
    "stoch_rsi": lambda b: [(b["close"], *p) for p in ((14, 14, 3, 3), (2, 2, 1, 1), (3, 5, 2, 4))],
    "kama": lambda b: [(b["close"], *p) for p in ((10, 2, 30), (2, 2, 30), (1, 1, 2), (5, 3, 10))],
    "ppo": lambda b: [(b["close"], *p) for p in ((12, 26, 9), (2, 3, 2), (1, 1, 1))],
}


def pivot_calls(b):
    c = b["close"]
    keysets = [None, [i // 3 for i in range(len(c))], [i // 5 for i in range(len(c))],
               [f"2026-{1 + (i // 21) % 12:02d}" for i in range(len(c))], tuple(i // 2 for i in range(len(c)))]
    prevs = [None, {"high": 31.5, "low": 28.25, "close": 30}, {"high": 31.5, "low": 28.25, "close": 30.0},
             {"high": 9.0, "low": NAN, "close": 8.0}, {}, {"high": True, "low": 1.0, "close": 1.0}]
    for keys in keysets:
        for fib in (False, True):
            for prev in prevs:
                for fc in (False, True):
                    yield (b["high"], b["low"], c, keys, fib, prev, fc)


@BUILT
class ParityTest(unittest.TestCase):
    """Native == Python, exactly, on every case; and the kernel took each float case itself."""

    def check(self, name, args):
        fn = getattr(T, name)
        with native.python_only():
            py = outcome(fn, *args)
        rs = outcome(fn, *args)
        self.assertEqual(py[0], rs[0], f"{name}: {py} vs {rs}")
        if py[0] == "err":
            self.assertIs(py[1], rs[1], name)
        else:
            self.assertTrue(same(py[1], rs[1]), f"{name}: {where(py[1], rs[1])}")
        return py

    def test_every_function_on_every_case(self):
        checked = taken = 0
        for cname, b in cases():
            for name, make in CALLS.items():
                for args in make(b):
                    with self.subTest(case=cname, fn=name, params=[a for a in args if not isinstance(a, list)]):
                        py = self.check(name, args)
                        # floats / None / bools only: the kernel itself answered (or raised Python's error)
                        k = outcome(getattr(NAT, "techind_" + name), *args)
                        if k[0] == "ok":
                            self.assertIsNotNone(k[1], f"{cname} {name}: handed back to Python")
                        else:
                            self.assertIs(k[1], py[1])
                        taken += k[0] == "err" or k[1] is not None
                        checked += 1
        self.assertGreater(checked, 3000)
        self.assertEqual(taken, checked)

    def test_pivots(self):
        checked = 0
        for cname, b in cases():
            for args in pivot_calls(b):
                with self.subTest(case=cname, keys=type(args[3]).__name__, fib=args[4], prev=args[5], fc=args[6]):
                    self.check("pivots", args)
                    ref = T._pivot_ref(args[5])
                    self.assertIsNotNone(NAT.techind_pivots(*args[:5], ref, args[6]), f"{cname}: bailed")
                    checked += 1
        self.assertGreater(checked, 1000)

    def test_run_study_every_study(self):
        for cname, b in cases():
            n = len(b["close"])
            for s in T.STUDIES:
                if not s["py"]:
                    continue
                for params in (None, {p["key"]: p["min"] for p in s["params"]},
                               {p["key"]: p["max"] for p in s["params"]}):
                    for extra in ({}, {"keys": [i // 5 for i in range(n)], "first_complete": True},
                                  {"prev": {"high": 120.0, "low": 80.0, "close": 100.0}}):
                        with self.subTest(case=cname, study=s["id"], params=params, extra=list(extra)):
                            with native.python_only():
                                py = outcome(T.run_study, s["id"], b, params, *self.study_extra(extra))
                            rs = outcome(T.run_study, s["id"], b, params, *self.study_extra(extra))
                            self.assertEqual(py[0], rs[0])
                            self.assertTrue(same(py[1], rs[1]), where(py[1], rs[1]))

    @staticmethod
    def study_extra(extra):
        return extra.get("keys"), extra.get("prev"), extra.get("first_complete", False)

    def test_rsi_keeps_the_int_outputs(self):
        out = T.rsi([1.0, 2.0, 3.0, 4.0, 5.0, 6.0], 3)
        self.assertEqual(out[3:], [100, 100, 100])
        self.assertTrue(all(type(x) is int for x in out[3:]))
        out = T.rsi([5.0] * 5, 3)
        self.assertEqual([type(x) for x in out[3:]], [int, int])
        self.assertEqual(out[3:], [50, 50])
        st = T.supertrend([10.0, 12.0, 13.0, 11.0], [8.0, 10.0, 11.0, 8.0], [9.0, 11.5, 12.0, 8.5], 1, 1)
        self.assertEqual(st["trend"], [-1, 1, 1, -1])
        self.assertTrue(all(type(x) is int for x in st["trend"]))
        self.assertTrue(all(type(x) is int for x in T.psar([10.0, 11.0, 12.0], [9.0, 9.5, 10.5])["trend"][1:]))

    def test_the_public_functions_call_the_kernels(self):
        b = bars(100, 99)
        for name, make in CALLS.items():
            args = make(b)[0]
            kernel = getattr(NAT, "techind_" + name)
            with mock.patch.object(NAT, "techind_" + name, wraps=kernel) as spy:
                getattr(T, name)(*args)
            spy.assert_called_once()
        with mock.patch.object(NAT, "techind_pivots", wraps=NAT.techind_pivots) as spy:
            T.pivots(b["high"], b["low"], b["close"], [i // 5 for i in range(100)])
        spy.assert_called_once()
        with mock.patch.object(NAT, "techind_keltner", wraps=NAT.techind_keltner) as spy, \
                mock.patch.object(NAT, "techind_ema", wraps=NAT.techind_ema) as inner:
            T.run_study("KC", b)
        spy.assert_called_once()
        inner.assert_not_called()  # one FFI call per study: the composites call the Rust basics


@BUILT
class FallbackTest(unittest.TestCase):
    """Inputs the kernels do not take: the kernel says None, the public function runs Python and gives exactly what
    the Python code gives (types included), errors included."""

    def agree(self, name, *args):
        fn = getattr(T, name)
        with native.python_only():
            py = outcome(fn, *args)
        rs = outcome(fn, *args)
        self.assertEqual(py[0], rs[0], (name, py, rs))
        if py[0] == "ok":
            self.assertTrue(same(py[1], rs[1]), (name, where(py[1], rs[1])))
        else:
            self.assertIs(py[1], rs[1])
        return rs

    def test_ints_stay_on_python_with_their_types(self):
        self.assertIsNone(NAT.techind_rolling_max([1, 3, 2, 5], 2))
        out = self.agree("rolling_max", [1, 3, 2, 5], 2)[1]
        self.assertEqual(out, [None, 3, 3, 5])
        self.assertTrue(all(type(x) is int for x in out[1:]))
        self.assertIsNone(NAT.techind_true_range([10, 12], [8, 11], [9, 11.5]))
        self.assertEqual([type(x) for x in self.agree("true_range", [10, 12], [8, 11], [9, 11.5])[1]], [int, int])
        self.assertIsNone(NAT.techind_sma([1.0, 2, 3.0], 2))  # one int is enough
        for name, args in (("sma", ([1, 2, 3, 4, 5], 3)), ("rsi", ([1, 2, 3, 4, 5, 6], 3)),
                           ("psar", ([10, 11, 12, 11.5, 11], [9, 9.5, 10.5, 9, 10])),
                           ("donchian", ([3, 5, 4, 6], [1, 2, 1, 3], 2)),
                           ("pivots", ([10, 12, 11, 13, 14, 15], [8, 9, 9, 10, 12, 13], [9, 11, 10, 12, 13, 14],
                                       [0, 0, 1, 1, 2, 2])),
                           ("mfi", ([10.0, 11.0, 10.5], [10.0, 11.0, 10.5], [10.0, 11.0, 10.5], [100, 200, 300], 1))):
            self.agree(name, *args)

    def test_float_subclasses_and_other_containers(self):
        class F(float):
            pass
        self.assertIsNone(NAT.techind_sma([F(1.0), 2.0], 1))
        self.agree("sma", [F(1.0), 2.0, 3.0], 2)
        self.assertIsNone(NAT.techind_sma(iter([1.0, 2.0]), 1))
        self.assertIsNotNone(NAT.techind_sma((1.0, 2.0, None), 1))  # a tuple is taken
        self.agree("sma", (1.0, 2.0, None, 4.0), 2)

        class L(list):
            pass
        self.assertIsNone(NAT.techind_sma(L([1.0, 2.0]), 1))
        self.agree("ema", L([1.0, 2.0, 3.0]), 2)

    def test_odd_periods_and_parameters(self):
        v = [1.0, 2.0, 3.0, 4.0]
        for n in (0, -1, 2.0, True, 2 ** 40, None):
            self.assertIsNone(NAT.techind_sma(v, n), n)
            for name in ("sma", "ema", "wilder", "stdev", "rsi", "rolling_max", "rolling_min", "roc", "vol_ratio"):
                self.agree(name, v, n)
        self.assertIsNone(NAT.techind_bollinger(v, 2, "2"))
        self.assertIsNone(NAT.techind_bollinger(v, 2, 2 ** 40))
        self.assertIsNone(NAT.techind_psar(v, v, True, 0.2))
        self.agree("bollinger", v, 2, 2 ** 40)
        self.agree("kama", v, 2, 0, 30)
        self.agree("stoch_rsi", v, 2, 2, 0, 1)

    def test_unequal_lengths(self):
        a, b = [1.0, 2.0, 3.0], [1.0, 2.0]
        self.assertIsNone(NAT.techind_true_range(a, b, a))
        self.agree("true_range", a, b, a)   # IndexError in Python
        self.agree("true_range", a, a, b)   # Python ignores the tail of high / low
        self.agree("donchian", a, b, 2)
        self.agree("psar", a, b)
        self.agree("mfi", a, a, a, b, 1)
        self.agree("cmf", a, a, a, [0.0, 0.0], 1)  # no positive volume: Nones without indexing
        self.agree("pivots", a, a, a, [0, 1])
        self.agree("pivots", a, a, a, [0, 1, 1, 2])

    def test_pivot_arguments(self):
        h = [10.0, 12.0, 11.0, 13.0]
        self.assertIsNone(NAT.techind_pivots(h, h, h, None, 1, None, False))  # fib not a bool
        self.agree("pivots", h, h, h, None, 1)
        self.agree("pivots", h, h, h, None, False, None, 1)
        self.agree("pivots", h, h, h, None, False, {"high": 2 ** 40, "low": 1.0, "close": 3.0})
        self.agree("pivots", h, h, h, range(4))
        self.agree("pivots", h, h, h, [0, 0, 1, 1], True, {"high": 9, "low": 7, "close": 8})


@BUILT
class GoldenTest(unittest.TestCase):
    """The TypeScript golden vectors through the kernels: the fixture's inputs hold JSON ints (they stay on the Python
    path, test_techind), so here every value is made a float first — then the native results equal Python's on the
    same floats exactly and the TypeScript vectors to the fixture's tolerance."""

    def test_golden_cases_natively(self):
        import json

        from test_techind import GOLDEN, _run

        golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
        tol, checked = golden["tolerance"], 0
        for name, s in golden["series"].items():
            b = {k: [None if x is None else float(x) for x in v] for k, v in s["inputs"].items()}
            self.assertIsNotNone(NAT.techind_true_range(b["high"], b["low"], b["close"]), name)  # taken natively
            for case in s["cases"]:
                with native.python_only():
                    py = _run(case["fn"], case["args"], b)
                rs = _run(case["fn"], case["args"], b)
                self.assertTrue(same(py, rs), f"{name} {case['fn']}{case['args']}: {where(py, rs)}")
                for key, want in case["out"].items():
                    for i, (g, w) in enumerate(zip(rs[key], want)):
                        at = f"{name} {case['fn']}{case['args']}.{key}[{i}]"
                        if w is None:
                            self.assertIsNone(g, at)
                        else:
                            self.assertLessEqual(abs(g - w), tol * max(1.0, abs(w)), f"{at}: {g} != {w}")
                        checked += 1
        self.assertGreater(checked, 10_000)


@BUILT
class GilTest(unittest.TestCase):
    def test_kernels_release_the_gil(self):
        """A compute-bound call (rolling extremes over a long window) leaves this thread running: its longest pause
        stays well under the call's duration (a call holding the GIL stalls it for about all of it)."""
        x = walk(20000, 77)
        done, took = threading.Event(), [0.0]

        def run():
            t0 = time.perf_counter()
            for _ in range(3):
                NAT.techind_rolling_min(x, 4000)
            took[0] = time.perf_counter() - t0
            done.set()

        th = threading.Thread(target=run)
        th.start()
        last, worst = time.perf_counter(), 0.0
        while not done.is_set():
            now = time.perf_counter()
            worst, last = max(worst, now - last), now
        th.join()
        self.assertGreater(took[0], 0.05, "too short to tell")
        self.assertLess(worst, took[0] / 2, f"stalled {worst:.3f} s of a {took[0]:.3f} s call")


@BUILT
class ErrorsTest(unittest.TestCase):
    def test_overflowing_square_raises_overflow_error(self):
        v = [1e200, -1e200, 3.0]
        with self.assertRaises(OverflowError):
            NAT.techind_stdev(v, 2)
        for name, args in (("stdev", (v, 2)), ("bollinger", (v, 2, 2.0)), ("vol_zscore", (v, 2))):
            with native.python_only():
                self.assertRaises(OverflowError, getattr(T, name), *args)
            self.assertRaises(OverflowError, getattr(T, name), *args)
        self.assertEqual(T.stdev([1e150, -1e150], 2)[1], 1e150)  # (1e150) ** 2 does not overflow

    def test_cci_zero_constant(self):
        x = [1.0, 2.0, 3.0, 4.0]
        with self.assertRaises(ZeroDivisionError):
            NAT.techind_cci(x, x, x, 3, 0.0)
        with native.python_only():
            self.assertRaises(ZeroDivisionError, T.cci, x, x, x, 3, 0.0)
        self.assertEqual(T.cci([5.0] * 4, [5.0] * 4, [5.0] * 4, 3, 0.0), [None] * 4)  # no deviation: no division


if __name__ == "__main__":
    unittest.main()
