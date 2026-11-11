"""Rust twins of risk.py (sidecar/native/src/risk.rs): exact parity with the Python reference (floats to the last bit,
NaN equal to NaN, same types, same exceptions), the declined inputs falling back to Python, and the native path really
being taken. Skipped when the extension is not built (Linux CI)."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import math
import random
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import native
from personalbb_worker import risk

NAT = native.module()
BUILT = unittest.skipUnless(NAT is not None and hasattr(NAT, "risk_cov_matrix"),
                            f"risk kernels not built ({native.status()['reason']})")
INF, NAN = math.inf, math.nan


def same(a, b) -> bool:
    """Exact equality, NaN equal to NaN, same types (nested lists/dicts/tuples)."""
    if isinstance(a, float) and isinstance(b, float):
        return (a == b and math.copysign(1, a) == math.copysign(1, b)) or (math.isnan(a) and math.isnan(b))
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return type(a) is type(b) and len(a) == len(b) and all(same(p, q) for p, q in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return list(a) == list(b) and all(same(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


def outcome(fn, *args):
    try:
        return ("ok", fn(*args))
    except Exception as e:  # noqa: BLE001
        return ("err", type(e))


def py(fn, *args):
    with native.python_only():
        return outcome(fn, *args)


def bdays(start: date, n: int, skip=()) -> list[str]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5 and d.isoformat() not in skip:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def col(rng, n, kind="gauss"):
    if kind == "const":
        return [0.01] * n
    if kind == "zeros":
        return [0.0] * n
    if kind == "signed0":
        return [rng.choice((0.0, -0.0)) for _ in range(n)]
    if kind == "ties":
        return [rng.choice((-0.02, -0.01, 0.0, -0.0, 0.01)) for _ in range(n)]
    if kind == "big":
        return [rng.gauss(0, 1e150) for _ in range(n)]
    return [rng.gauss(0.0003, rng.choice((0.005, 0.02, 0.05))) for _ in range(n)]


KINDS = ("gauss", "gauss", "const", "zeros", "signed0", "ties", "big")


@BUILT
class KernelParityTest(unittest.TestCase):
    """Each exported kernel against its Python reference on random and edge inputs."""

    def check(self, kernel, ref, *args, declined_ok=False):
        got = kernel(*args)
        want = py(ref, *args)
        if got is None:   # declined: required where Python raises, otherwise only where the test allows it
            self.assertTrue(declined_ok or want[0] == "err", f"{kernel.__name__} declined {args!r:.200}")
            return want
        self.assertEqual(want[0], "ok", f"{kernel.__name__} answered where Python raises {want[1]}")
        self.assertTrue(same(got, want[1]), f"{kernel.__name__}: {got!r:.300} != {want[1]!r:.300}")
        return want

    def test_tail_k(self):
        for n in (0, 1, 2, 19, 20, 21, 99, 100, 101, 252, 2520, 10**6):
            for conf in (0.5, 0.9, 0.95, 0.975, 0.99, 0.999, 0.9999, 0.95 + 1e-12, 0.0, 1.0):
                self.assertEqual(NAT.risk_tail_k(n, conf), risk.tail_k(n, conf), (n, conf))
        self.assertIsNone(NAT.risk_tail_k(10, NAN))
        self.assertIsNone(NAT.risk_tail_k(10, 1))  # an int conf: declined

    def test_hist_var_es(self):
        rng = random.Random(1)
        for trial in range(300):
            n = rng.choice((1, 2, 3, 19, 20, 21, 100, 251, 2520))
            r = col(rng, n, rng.choice(KINDS))
            if trial % 7 == 0:
                r[rng.randrange(n)] = rng.choice((INF, -INF))
            for conf in (0.5, 0.95, 0.99, 0.999):
                self.check(NAT.risk_hist_var_es, risk.hist_var_es, r, conf)
                self.assertTrue(same(risk.hist_var_es(r, conf), py(risk.hist_var_es, r, conf)[1]))
        # declined: NaN (sorted), ints, empty (IndexError), tuples; the public function still answers like Python
        for r, conf in (([0.1, NAN, -0.2], 0.95), ([1, -2, 3] * 10, 0.95), ([], 0.95), ((0.1, 0.2), 0.95),
                        ([0.1] * 10, -3.0), ([True, 0.1], 0.5)):
            self.assertIsNone(NAT.risk_hist_var_es(r, conf))
            self.assertTrue(same(outcome(risk.hist_var_es, r, conf), py(risk.hist_var_es, r, conf)))

    def test_cov_matrix_and_corr(self):
        rng = random.Random(2)
        for trial in range(120):
            k, n = rng.choice((1, 2, 3, 5, 20)), rng.choice((2, 3, 20, 260, 1000))
            cols = [col(rng, n, rng.choice(KINDS)) for _ in range(k)]
            if trial % 9 == 0:
                cols[0][rng.randrange(n)] = rng.choice((INF, NAN, -INF))
            self.check(NAT.risk_cov_matrix, risk._cov_matrix, cols)
            self.check(NAT.risk_corr, risk._corr_py, cols)
            self.assertTrue(same(risk.cov_matrix(cols), py(risk.cov_matrix, cols)[1]))
        # ragged columns: zip truncates, the mean still divides by len(cols[0])
        ragged = [[0.1, 0.2, 0.4], [0.3, -0.1], [0.5, 0.25, 0.125, 1.0]]
        self.check(NAT.risk_cov_matrix, risk._cov_matrix, ragged)
        # tiny and subnormal variances (σ products near the underflow threshold)
        for e in (1e-150, 1e-160, 1e-161, 3e-162, 1e-170):
            self.check(NAT.risk_corr, risk._corr_py, [[e, -e, 3 * e], [2 * e, e, -e]])
        for bad in ([], [[0.1]], [[]], [[1, 2, 3], [0.1, 0.2, 0.3]], [(0.1, 0.2, 0.3)]):
            self.assertIsNone(NAT.risk_cov_matrix(bad))
            self.assertTrue(same(outcome(risk.cov_matrix, bad), py(risk.cov_matrix, bad)), bad)

    def test_euler(self):
        rng = random.Random(3)
        for trial in range(200):
            k = rng.choice((1, 2, 3, 7, 20))
            cols = [col(rng, 50, rng.choice(KINDS)) for _ in range(k)]
            cov = risk._cov_matrix(cols)
            w = [rng.random() for _ in range(k)]
            if trial % 5 == 0:
                w = [0.0] * k
            if trial % 11 == 0:
                cov[0][0] = -abs(cov[0][0]) - 1.0   # negative quadratic form: max(0.0, ·)
            self.check(NAT.risk_euler, risk._euler, w, cov)
        self.check(NAT.risk_euler, risk._euler, [0.5, 0.5], [[NAN, 0.0], [0.0, 0.1]])
        self.check(NAT.risk_euler, risk._euler, [], [])
        self.assertIsNone(NAT.risk_euler([0.5, 0.5], [[0.1]]))       # IndexError in Python
        self.assertEqual(outcome(risk.euler, [0.5, 0.5], [[0.1]]), py(risk.euler, [0.5, 0.5], [[0.1]]))
        self.assertIsNone(NAT.risk_euler([1, 0.5], [[0.1, 0.0], [0.0, 0.1]]))

    def test_tail_contrib(self):
        rng = random.Random(4)
        for trial in range(200):
            k, n = rng.choice((1, 2, 5, 20)), rng.choice((1, 2, 20, 260))
            cols = [col(rng, n, rng.choice(KINDS)) for _ in range(k)]
            w = [rng.random() for _ in range(k)]
            port = [sum(wi * c[t] for wi, c in zip(w, cols)) for t in range(n)]
            if trial % 4 == 0:
                port = [rng.choice((-0.01, 0.0, -0.0, 0.01)) for _ in range(n)]   # ties: stable sort
            for conf in (0.5, 0.95, 0.99):
                self.check(NAT.risk_tail_contrib, risk.tail_contrib, w, cols, port, conf)
        self.check(NAT.risk_tail_contrib, risk.tail_contrib, [0.5], [[]], [], 0.95)   # empty tail: ±0.0
        self.assertIsNone(NAT.risk_tail_contrib([1.0], [[0.1]], [0.1, NAN], 0.5))
        self.assertIsNone(NAT.risk_tail_contrib([1.0], [[0.1]], [0.1, 0.2, -0.3], 0.1))  # IndexError on c[t]

    def test_span_sigma_n_since_sample_z(self):
        rng = random.Random(5)
        own = bdays(date(2020, 1, 1), 300)
        by = {d: rng.uniform(0.005, 0.03) for d in own}
        for _ in range(300):
            a, b = sorted(rng.sample(own, 2)) if rng.random() < 0.8 else rng.sample(own, 2)
            a = rng.choice((a, a + "x", "2019-12-31", "2099-01-01"))
            self.check(NAT.risk_span_sigma, risk.span_sigma, own, by, a, b)
        self.check(NAT.risk_span_sigma, risk.span_sigma, [], {}, "2020-01-01", "2020-02-01")
        self.assertIsNone(NAT.risk_span_sigma(own[:3], {own[0]: 1e200, own[1]: 0.1, own[2]: 0.1}, "2000", "2099"))
        self.assertIsNone(NAT.risk_span_sigma(own[:2], {own[0]: 1, own[1]: 0.1}, "2000", "2099"))
        for since in ("", "2020-03-01", "2020-06-30", "2099"):
            self.assertEqual(NAT.risk_n_since(by, since), sum(1 for d in by if d >= since))
        self.assertIsNone(NAT.risk_n_since({1: 0.1}, ""))
        for trial in range(100):
            n = rng.choice((1, 2, 3, 50, 260))
            c = col(rng, n, rng.choice(KINDS))
            self.check(NAT.risk_sample_z, risk._sample_z_py, c, n)
        self.assertIsNone(NAT.risk_sample_z([], 0))
        self.assertIsNone(NAT.risk_sample_z([1e200, -1e200], 2))   # OverflowError of x ** 2

    def series(self, rng, k, n, gaps=True, junk=False):
        days = bdays(date(2019, 1, 1), n)
        out = {}
        for j in range(k):
            p, s = 10.0 + j, {}
            for d in days:
                p *= 1 + rng.gauss(0, 0.02)
                if gaps and rng.random() < 0.03:
                    continue
                s[d] = p
            if junk:
                s[days[3]] = 0.0          # falsy close: never a common date
                s[days[5]] = None
            if rng.random() < 0.3:        # insertion order not sorted
                s = dict(sorted(s.items(), key=lambda kv: rng.random()))
            out[f"T{j}"] = s
        return days, out

    def test_common_dates_align(self):
        rng = random.Random(6)
        for trial in range(60):
            k, n = rng.choice((1, 2, 5, 21)), rng.choice((10, 60, 400))
            days, s = self.series(rng, k, n, gaps=trial % 2 == 0, junk=trial % 3 == 0)
            for since in ("", days[0], days[n // 2], days[-1], "2099"):
                self.check(NAT.risk_common_dates, risk._common_dates, s, since)
                self.check(NAT.risk_align, risk._align, s, since)
                self.assertTrue(same(risk.align(s, since), py(risk.align, s, since)[1]))
        self.check(NAT.risk_common_dates, risk._common_dates, {}, "")
        self.check(NAT.risk_align, risk._align, {}, "")
        for bad in ({"A": {"2020-01-02": 1, "2020-01-03": 2.0}}, {"A": {5: 1.0}}, {"A": [1.0]}):
            self.assertIsNone(NAT.risk_align(bad, ""))
            self.assertTrue(same(outcome(risk.align, bad, ""), py(risk.align, bad, "")))
        self.assertTrue(same(outcome(risk.align, {"A": {"2020-01-02": 1.0}}, None),
                             py(risk.align, {"A": {"2020-01-02": 1.0}}, None)))

    def test_analyse_core(self):
        rng = random.Random(7)
        for trial in range(60):
            k, n = rng.choice((1, 2, 5, 20)), rng.choice((20, 21, 260, 1000))
            cols = [col(rng, n, rng.choice(KINDS[:6])) for _ in range(k)]
            w = [rng.random() for _ in range(k)]
            s = sum(w)
            w = [x / s for x in w]
            for conf in (0.95, 0.975, 0.99):
                confs = sorted({*risk.CONFS, conf})
                self.check(NAT.risk_analyse_core, risk._analyse_core_py, cols, w, n, confs, conf)
        cols = [[0.1, NAN] * 10, [0.2] * 20]
        self.assertIsNone(NAT.risk_analyse_core(cols, [0.5, 0.5], 20, [0.95, 0.99], 0.95))
        self.assertTrue(same(risk._analyse_core(cols, [0.5, 0.5], 20, [0.95, 0.99], 0.95),
                             py(risk._analyse_core, cols, [0.5, 0.5], 20, [0.95, 0.99], 0.95)[1]))

    def test_garch_core(self):
        rng = random.Random(8)
        for trial in range(60):
            k, n = rng.choice((1, 2, 5, 20)), rng.choice((2, 20, 260, 1000))
            zc = [col(rng, n, rng.choice(KINDS[:6])) for _ in range(k)]
            cols = [col(rng, n, rng.choice(KINDS[:6])) for _ in range(k)]
            s_next = [rng.choice((0.0, 0.01, rng.uniform(0.001, 0.05))) for _ in range(k)]
            w = [rng.random() for _ in range(k)]
            self.check(NAT.risk_garch_core, risk._garch_core_py, w, s_next, zc, cols, n, list(risk.CONFS))
        self.assertIsNone(NAT.risk_garch_core([1.0], [0.01], [[0.1]], [[0.1]], 1, [0.95]))   # n − 1 == 0

    def test_garch_z(self):
        rng = random.Random(9)
        cal = bdays(date(2021, 1, 1), 400)
        for trial in range(80):
            own = sorted(rng.sample(cal, rng.choice((0, 1, 50, 390))))
            common = sorted(rng.sample(cal, rng.choice((1, 2, 30, 300))))
            prev, dates = common[:-1], common[1:]
            by = {d: rng.choice((0.0, rng.uniform(0.005, 0.03))) for d in own}
            c = col(rng, len(dates), rng.choice(KINDS[:6]))
            g = {"mu": rng.gauss(0, 1e-3)}
            last = rng.choice((0.0, 0.012))
            spans = NAT.RiskSpans(prev, dates)
            got = spans.z(own, by, c, g, last)
            self.assertTrue(same(got, py(risk._garch_z, own, by, prev, dates, c, g, last)[1]))
        # "mu" read only when needed: all-zero σ and last == 0 never read it (Python neither)
        spans = NAT.RiskSpans(["2021-01-04"], ["2021-01-05"])
        self.assertEqual(spans.z(["2021-01-05"], {"2021-01-05": 0.0}, [0.01], {}, 0.0), [0.0])
        self.assertIsNone(spans.z(["2021-01-05"], {"2021-01-05": 0.02}, [0.01], {}, 0.0))     # KeyError → Python
        self.assertIsNone(spans.z(["2021-01-05"], {"2021-01-05": 0.02}, [0.01], {"mu": 0}, 0.0))  # int mu
        self.assertIsNone(NAT.RiskSpans([1], ["a"]).z([], {}, [], {"mu": 0.0}, 0.0))


@BUILT
class EndToEndTest(unittest.TestCase):
    """analyse() and garch_var() with the kernels equal the pure-Python run, and really use the kernels."""

    def fixture(self, k=6, n=700, seed=11):
        rng = random.Random(seed)
        hol = {d.isoformat() for d in (date(2023, 4, 7), date(2023, 11, 15), date(2024, 2, 12))}
        br = bdays(date(2022, 1, 3), n, skip=hol)
        us = bdays(date(2022, 1, 3), n)
        closes = {}
        for j in range(k):
            days = us if j % 3 == 2 else br
            p, s = 20.0 + j, {}
            for d in days:
                p *= 1 + rng.gauss(0.0002, 0.012 + 0.004 * j)
                s[d] = p
            closes[f"T{j}3"] = s
        bench = {d: 1000.0 * (1 + 0.0002 * i) * (1 + 0.01 * math.sin(i)) for i, d in enumerate(br)}
        holdings = [{"ticker": t, "qty": 10 * (j + 1), "currency": "USD" if j == 1 else "BRL"} for j, t in enumerate(closes)]
        holdings.append({"ticker": "NOPX3", "qty": 5, "currency": "BRL"})
        closes["SHRT3"] = dict(list(closes["T03"].items())[-30:])
        holdings.append({"ticker": "SHRT3", "qty": 5, "currency": "BRL"})
        return br, closes, bench, holdings

    def sigmas(self, seed):
        def fn(t, c):
            rng = random.Random(f"{seed}{t}")
            if t.endswith("53"):
                raise ValueError("histórico curto")
            ds = sorted(c)
            return {"by_date": {d: rng.uniform(0.005, 0.03) for d in ds[1:]}, "next": rng.uniform(0.005, 0.03),
                    "mu": rng.gauss(0, 5e-4), "persistence": 0.95, "method": "qmle", "n": len(ds)}
        return fn

    def test_analyse_and_garch_var(self):
        for seed in (11, 12):
            br, closes, bench, holdings = self.fixture(seed=seed)
            for conf, horizon, since in ((0.95, 1, br[-260]), (0.99, 10, ""), (0.975, 5, br[100])):
                for b in (bench, None):
                    with mock.patch.object(risk, "_analyse_core_py", side_effect=AssertionError("python path")):
                        res = risk.analyse(holdings, closes, b, conf, horizon, since)
                    ref = py(risk.analyse, holdings, closes, b, conf, horizon, since)[1]
                    self.assertTrue(same(res, ref), (conf, horizon, since))
                    with mock.patch.object(risk, "_garch_z", side_effect=AssertionError("python path")), \
                            mock.patch.object(risk, "_garch_core_py", side_effect=AssertionError("python path")):
                        g = risk.garch_var(res, closes, since, sigmas_fn=self.sigmas(seed))
                    gref = py(risk.garch_var, ref, closes, since, self.sigmas(seed))[1]
                    self.assertTrue(same(g, gref))
                    self.assertTrue(any(f["ticker"] == "T53" for f in g["fallback"]) or len(closes) < 7)

    def test_garch_var_constant_sigma(self):
        br, closes, bench, holdings = self.fixture(k=3)
        since = br[-260]
        res = risk.analyse(holdings, closes, bench, 0.95, 1, since)
        flat = lambda t, c: {"by_date": {}, "next": 0.01, "mu": 0.0, "persistence": 0.9, "method": "qmle", "n": 0}
        self.assertTrue(same(risk.garch_var(res, closes, since, sigmas_fn=flat),
                             py(risk.garch_var, res, closes, since, flat)[1]))


if __name__ == "__main__":
    unittest.main()
