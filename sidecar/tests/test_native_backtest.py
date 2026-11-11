"""Rust twins of backtest.py (sidecar/native/src/backtest.rs): exact parity with the Python reference (floats to the
last bit, NaN equal to NaN, same types — the int 0 of an empty sum included —, same objects where Python returns
them, same exceptions), the declined inputs falling back to Python, the set iteration order of trade() and of the
turnover, and the native path really being taken. Skipped when the extension is not built (Linux CI)."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import math
import random
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import backtest as B
from personalbb_worker import native, quantdata

NAT = native.module()
BUILT = unittest.skipUnless(NAT is not None and hasattr(NAT, "backtest_simulate"),
                            f"backtest kernels not built ({native.status()['reason']})")
NAN, INF = math.nan, math.inf


def same(a, b) -> bool:
    """Exact equality, NaN equal to NaN, signed zeros, same types (nested lists/dicts/tuples)."""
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


def bdays(start: date, n: int, step=1) -> list[str]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=step)
    return out


@BUILT
class KernelParityTest(unittest.TestCase):

    def check(self, kernel, ref, *args, declined_ok=False):
        got = kernel(*args)
        want = py(ref, *args)
        if got is None:   # declined: required where Python raises, otherwise only where the test allows it
            self.assertTrue(declined_ok or want[0] == "err", f"{kernel.__name__} declined {args!r:.200}")
            return want
        self.assertEqual(want[0], "ok", f"{kernel.__name__} answered where Python raises {want[1]}")
        self.assertTrue(same(got, want[1]), f"{kernel.__name__}: {got!r:.300} != {want[1]!r:.300}")
        return want

    def test_period_key_and_schedule(self):
        rng = random.Random(1)
        for d in ("2024-11-05", "2024-01-01", "2024-12-31", "2024-00-15", "2024-13-01", "2024", "2024-1", "", "x",
                  "2024-1x-01"):
            for rebal in ("M", "Q", "A", "W", ""):
                got = NAT.backtest_period_key(d, rebal)
                if got is not None:
                    self.assertEqual(got, B.period_key(d, rebal), (d, rebal))
        self.assertIsNone(NAT.backtest_period_key("2024-1x-01", "Q"))       # int("1x") → ValueError: Python's
        self.assertIsNone(NAT.backtest_period_key("2024-05-01é", "M"))      # non-ASCII: declined
        for trial in range(150):
            n = rng.choice((0, 1, 2, 3, 30, 300, 2600))
            dates = bdays(date(2012, 1, 2) + timedelta(days=rng.randrange(400)), n, step=rng.choice((1, 1, 3, 9)))
            for rebal in ("M", "Q", "A"):
                i0 = rng.choice((0, 1, n // 2, max(n - 1, 0), n, n + 5))
                self.check(NAT.backtest_schedule, B._schedule, dates, i0, rebal)
                self.assertTrue(same(B.schedule(dates, i0, rebal), py(B.schedule, dates, i0, rebal)[1]))
        self.assertIsNone(NAT.backtest_schedule(["2024-01-01"] * 3, -2, "M"))
        for args in ((["2024-01-31", "2024-1x-01", "2024-02-01"], 0, "Q"), ([1, 2, 3], 0, "M"),
                     (["2024-01-01"] * 4, True, "M"), (["2024-01-01"] * 4, 0, None)):
            self.assertTrue(same(outcome(B.schedule, *args), py(B.schedule, *args)), args)

    def test_on_calendar(self):
        rng = random.Random(2)
        cal = bdays(date(2018, 1, 1), 800)
        for trial in range(150):
            obs = sorted(rng.sample(cal, rng.choice((0, 1, 5, 400, 800))))
            if trial % 5 == 0:
                obs = [rng.choice(("2017-12-29", "2030-01-01"))] + obs   # out of order: the while loop stops early
            vals = [rng.choice((rng.random(), None, 0, 3, "x", NAN)) for _ in obs]
            dates = cal[rng.randrange(100):]
            got = NAT.backtest_on_calendar(dates, obs, vals)
            want = py(B._on_calendar, dates, obs, vals)[1]
            self.assertTrue(same(got, want))
            self.assertTrue(all(a is b for a, b in zip(got, want)))           # the same objects
        self.assertIsNone(NAT.backtest_on_calendar(cal[:5], cal[:5], [1.0, 2.0]))   # IndexError in Python
        self.assertTrue(same(outcome(B.on_calendar, cal[:5], cal[:5], [1.0]), py(B.on_calendar, cal[:5], cal[:5], [1.0])))
        self.assertIsNone(NAT.backtest_on_calendar(cal[:5], [1, 2], [1.0, 2.0]))

    def test_trade_follows_python_set_order(self):
        rng = random.Random(3)
        names = [f"T{k:03d}" for k in range(60)]
        for trial in range(300):
            cur = {t: rng.uniform(0, 5e4) for t in rng.sample(names, rng.choice((0, 1, 5, 20, 40)))}
            tgt = {t: rng.random() / 10 for t in rng.sample(names, rng.choice((0, 1, 5, 20, 40)))}
            value = sum(cur.values()) + rng.choice((0.0, 1e4, 1e5))
            for bps in (0.0, 5.0, 37.5, 500.0, 10):
                self.check(NAT.backtest_trade, B.trade, value, cur, tgt, bps)
        self.assertEqual(NAT.backtest_trade(100.0, {}, {}, 5.0), (100.0, 0))          # the int 0 of an empty sum
        self.assertIs(type(NAT.backtest_trade(100.0, {}, {}, 5.0)[1]), int)
        self.assertIsNone(NAT.backtest_trade(100, {}, {"A": 1.0}, 5.0))

    def test_sample_var_window_yearly(self):
        rng = random.Random(4)
        for trial in range(200):
            n = rng.choice((2, 3, 60, 250))
            c = [rng.gauss(0, rng.choice((1e-3, 0.02, 1e100))) for _ in range(n)]
            if trial % 6 == 0:
                c = [0.01] * n
            self.check(NAT.backtest_sample_var, B._sample_var_py, c)
            self.assertTrue(same(B._sample_var(c), py(B._sample_var, c)[1]))
        for bad in ([], [0.1], [1, 2, 3], [1e200, -1e200]):
            self.assertIsNone(NAT.backtest_sample_var(bad))
            self.assertTrue(same(outcome(B._sample_var, bad), py(B._sample_var, bad)))
        cal = bdays(date(2019, 1, 1), 700)
        vals = [rng.random() for _ in cal]
        for trial in range(100):
            a, b = rng.choice(cal + ["2000", "2099"]), rng.choice(cal + ["2000", "2099"])
            self.check(NAT.backtest_window, B._window, cal, vals[:rng.choice((700, 300))], b, a)
        for trial in range(100):
            start = date(2015, 1, 1) + timedelta(days=rng.randrange(800))
            dates = bdays(start, rng.choice((1, 2, 30, 300, 2520)), step=rng.choice((1, 2)))
            series = {"port": [rng.uniform(0.5, 2) for _ in dates],
                      "cdi": [rng.choice((rng.uniform(0.5, 2), 0.0, None)) for _ in dates]}
            if trial % 3:
                series["bench"] = [1.0 + i * 1e-4 for i in range(len(dates))]
            self.check(NAT.backtest_yearly, B._yearly, dates, series)
        self.check(NAT.backtest_yearly, B._yearly, [], {"port": []})
        for args in ((["2020-01-02", "2021-01-04"], {"port": [1.0, None]}), (["2020-01-02"], {"port": [1]}),
                     (["2020-01-02"], {"year": [1.0]}), (["2020-01-02", "2021-01-04"], {"port": [1.0]}),
                     (["20x0-01-02"], {"p": [1.0]})):
            self.assertIsNone(NAT.backtest_yearly(*args), args)
            self.assertTrue(same(outcome(B.yearly, *args), py(B.yearly, *args)), args)

    def test_metrics(self):
        rng = random.Random(5)
        for trial in range(200):
            n = rng.choice((1, 2, 3, 4, 50, 300, 2520))
            dates = bdays(date(2016, 3, 1), n, step=rng.choice((1, 1, 2)))
            v, x = [], 100.0
            for _ in range(n):
                x *= 1 + rng.gauss(0.0004, rng.choice((0.0, 0.01, 0.05)))
                v.append(x)
            if trial % 7 == 0 and n > 3:
                v[2] = 0.0                       # a zero value: that return is skipped
            if trial % 11 == 0:
                v = [100.0] * n                  # flat: vol 0, Sharpe None
            rf = [1.0 + 0.0003 * i for i in range(rng.choice((n, max(n - 5, 1))))]
            got = B.metrics(v, dates, rf)
            self.assertTrue(same(got, py(B.metrics, v, dates, rf)[1]))
            days = (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days
            self.assertIsNotNone(NAT.backtest_metrics(v, rf, days) if v[0] and v[-1] else 1)
        cases = [([100.0, 90.0, 120.0], ["2020-01-01", "2020-06-01", "2021-06-01"], [1.0, 1.0, 1.0]),
                 ([-100.0, -90.0, 120.0], ["2020-01-01", "2020-06-01", "2021-06-01"], [1.0, 1.0, 1.0]),   # complex CAGR
                 ([0.0, 90.0], ["2020-01-01", "2021-06-01"], [1.0, 1.0]),
                 ([100.0, 90.0], ["2020-01-01", "2021-06-01"], [0.0, 1.0]),
                 ([], [], []), ([100.0], ["2020-01-01"], [1.0]), ([100.0, NAN, 50.0], ["2020-01-01"] * 2 + ["2022-01-01"], [1.0] * 3),
                 ([100.0, INF, 50.0], ["2020-01-01", "2020-06-01", "2022-01-01"], [1.0] * 3),
                 ([100, 110, 120], ["2020-01-01", "2020-06-01", "2022-01-01"], [1.0] * 3),
                 ([100.0, 110.0], ["2020-01-01", "bad"], [1.0, 1.0]),
                 ([1e-300, 1.0, 2.0, 1e300], ["2000-01-01", "2001-01-01", "2002-01-01", "2003-01-01"], [1.0] * 4)]
        for args in cases:
            self.assertTrue(same(outcome(B.metrics, *args), py(B.metrics, *args)), args)


def sim_inputs(rng, n=600, k=8, int_capital=False):
    dates = bdays(date(2015, 1, 5), n)
    px = {}
    for j in range(k):
        p, s = 10.0 + j, []
        start = rng.choice((0, 0, n // 4, n // 2))
        for i in range(n):
            p *= 1 + rng.gauss(0.0004, 0.02)
            s.append(None if i < start else p)
        px[f"A{j:02d}3"] = s
    sched = sorted(rng.sample(range(n), min(n, rng.choice((1, 3, 20, 60)))))
    targets = {}
    for i in sched:
        names = rng.sample(list(px), rng.randrange(0, k + 1))
        kind = rng.random()
        if kind < 0.2:
            w = {t: 1 / max(len(names), 1) for t in names}
        elif kind < 0.4:
            w = {t: rng.random() for t in names}                     # sums > 1: renormalised
        elif kind < 0.5:
            w = {t: rng.choice((0.0, -0.1, NAN, 0.3)) for t in names}  # ≤ 0 and NaN are skipped
        else:
            w = {t: rng.random() / (2 * k) for t in names}           # sums < 1: cash
        targets[i] = w
    if rng.random() < 0.3:
        targets = dict(sorted(targets.items(), key=lambda kv: -kv[0]))  # insertion order ≠ range order
    capital = rng.choice((100_000, 1000)) if int_capital else rng.choice((100_000.0, 1.0, 0.5))
    bps = rng.choice((0.0, 5.0, 30.0, 10))
    return dates, px, targets, bps, capital


@BUILT
class SimulateTest(unittest.TestCase):

    def test_random_portfolios(self):
        rng = random.Random(6)
        for trial in range(120):
            args = sim_inputs(rng, n=rng.choice((30, 300, 900)), k=rng.choice((1, 3, 8, 25)), int_capital=trial % 4 == 0)
            got = NAT.backtest_simulate(*args)
            want = py(B._simulate, *args)
            self.assertEqual(want[0], "ok")
            self.assertIsNotNone(got, args[2])
            self.assertTrue(same(got, want[1]), trial)
            self.assertTrue(all(a is b for a, b in zip(got["dates"], want[1]["dates"])))

    def test_public_function_takes_the_native_path(self):
        args = sim_inputs(random.Random(7))
        with mock.patch.object(B, "_simulate", side_effect=AssertionError("python path")):
            got = B.simulate(*args)
        self.assertTrue(same(got, py(B.simulate, *args)[1]))

    def test_edges(self):
        dates = ["2024-01-30", "2024-01-31", "2024-02-01", "2024-02-02"]
        px = {"A": [10.0, 20.0, 20.0, 20.0], "B": [5.0, 5.0, 5.0, 5.0], "C": [None, None, 1.0, 1.0]}
        cases = [
            {0: {"A": 0.5, "B": 0.5}, 1: {"A": 0.5, "B": 0.5}},
            {0: {}, 2: {}},                                    # nothing to trade: traded is the int 0
            {0: {"A": 1.0}, 1: {}, 2: {"C": 1.0}},
            {0: {"C": 1.0}, 3: {"C": 0.5, "A": 0.5}},          # C has no price on day 0: left out
            {2: {"A": 2.0, "B": 2.0}},                         # renormalised
            {0: {"A": 1.0}, 9: {"B": 1.0}},                    # a rebalance past the calendar is never visited
            {5: {"A": 1.0}},                                   # first past the end: empty run
            {0: {"A": 1.0, "_cash": 0.5}},
            {0: {"A": 1}},                                     # an int weight: declined, Python keeps the int
            {0: {"A": True}},
            {0: {"Z": 1.0}},                                   # KeyError in Python
            {-1: {"A": 1.0}},                                  # negative index wraps around in Python
            {},                                                # min() of nothing
            {0: {"A": 1.0}, True: {"B": 1.0}},
        ]
        for targets in cases:
            for capital in (100.0, 100, 0.0, 0):
                for bps in (0, 10.0):
                    got = NAT.backtest_simulate(dates, px, targets, bps, capital)
                    want = py(B._simulate, dates, px, targets, bps, capital)
                    if got is not None:
                        self.assertEqual(want[0], "ok", (targets, capital))
                        self.assertTrue(same(got, want[1]), (targets, capital, bps))
                    self.assertTrue(same(outcome(B.simulate, dates, px, targets, bps, capital), want), targets)
        got = NAT.backtest_simulate(dates, px, {0: {}, 2: {}}, 5.0, 100.0)
        self.assertIs(type(got["log"][0]["traded"]), int)
        # a held asset whose price disappears: TypeError in Python → declined
        holes = {"A": [10.0, None, 20.0, 20.0]}
        self.assertIsNone(NAT.backtest_simulate(dates, holes, {0: {"A": 1.0}}, 0.0, 100.0))
        self.assertEqual(outcome(B.simulate, dates, holes, {0: {"A": 1.0}}, 0.0, 100.0)[0], "err")
        # short price column: IndexError somewhere in Python → declined
        self.assertIsNone(NAT.backtest_simulate(dates, {"A": [1.0, 1.0]}, {0: {"A": 1.0}}, 0.0, 100.0))

    def test_spy_on_trade_keeps_the_python_loop(self):
        args = sim_inputs(random.Random(8), n=60, k=3)
        calls = []
        real = B.trade
        with mock.patch.object(B, "trade", side_effect=lambda *a: calls.append(a) or real(*a)):
            got = B.simulate(*args)
        self.assertEqual(len(calls), len(got["log"]))
        self.assertTrue(same(got, py(B.simulate, *args)[1]))


def _series(ticker, dates, rets, p0=10.0):
    tr, p = [p0], p0
    for r in rets:
        p *= 1 + r
        tr.append(p)
    return {"ticker": ticker, "kind": "br", "currency": "BRL", "dates": list(dates), "close": list(tr), "tr": tr,
            "divs": [], "sources": ["test"], "notes": []}


@BUILT
class HandlerParityTest(unittest.TestCase):
    """h_btst end to end (offline fixtures): identical output with and without the kernels."""

    def run_btst(self, q, data, cdi):
        today = date(2026, 11, 9)

        class _Date(date):
            @classmethod
            def today(cls):
                return cls(today.year, today.month, today.day)
        with mock.patch.object(B, "date", _Date), mock.patch.object(quantdata, "load", return_value=(data, {}, [])), \
                mock.patch.object(quantdata, "cdi_rates", return_value=cdi), \
                mock.patch.object(quantdata, "series", side_effect=LookupError("offline")):
            return B.h_btst(q)

    def test_methods(self):
        rng = random.Random(9)
        dates = bdays(date(2026, 11, 9) - timedelta(days=6 * 365), 1500)
        data = {t: _series(t, dates[s:], [rng.gauss(0.0004, sd) for _ in dates[s + 1:]])
                for t, s, sd in (("AAA3", 0, 0.012), ("BBB3", 0, 0.02), ("CCC3", 300, 0.015), ("NEW3", 1200, 0.01))}
        cdi = {d: 0.0003 for d in dates}
        for q in ({"tickers": "AAA3,BBB3,CCC3,NEW3", "method": "EW", "period": "5Y", "bench": "CDI", "cost": "10"},
                  {"tickers": "AAA3,BBB3,CCC3,NEW3", "method": "MINVAR", "period": "5Y", "max": "60"},
                  {"tickers": "AAA3,BBB3,CCC3", "method": "RP", "period": "3Y", "rebal": "Q", "cov": "LW"},
                  {"weights": "AAA3:40,BBB3:35,CCC3:25", "method": "USER", "period": "5Y", "rebal": "A", "cost": "0"}):
            got = self.run_btst(q, data, cdi)
            with native.python_only():
                want = self.run_btst(q, data, cdi)
            self.assertTrue(same(got, want), q)


if __name__ == "__main__":
    unittest.main()
