"""RBT rule back-test engine (offline, synthetic prices): execution timing, costs, shorts, cash, vol targeting,
causality of the expanding HMM / GARCH fits, walk-forward, Monte Carlo and the handler with mocked data."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import math
import random
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import rulebt as R


def synth(n=1500, seed=3, mu=0.0003, sd=0.015, d0=date(2015, 1, 5)):
    """Business-day dates, closes and opens of a random walk (overnight gap + intraday move)."""
    rng = random.Random(seed)
    ds, c, o, p, d = [], [], [], 100.0, d0
    while len(ds) < n:
        if d.weekday() < 5:
            g, i = rng.gauss(0, 0.004), rng.gauss(mu, sd)
            o.append(p * math.exp(g))
            p *= math.exp(g + i)
            c.append(p)
            ds.append(d.isoformat())
        d += timedelta(days=1)
    return ds, c, o


def zeros(n):
    return [0.0] * n


class SimulateTest(unittest.TestCase):
    def test_buy_and_hold_open_execution(self):
        ds, c, o = synth(300)
        s = R.simulate(ds, c, o, zeros(300), [1.0] * 300, 10, "OPEN", 0, 0)
        # decision at close 10, bought at the open of 11: equity = close / open of 11 afterwards
        self.assertEqual(s["equity"][0], 1.0)
        for i in (11, 50, 299):
            self.assertAlmostEqual(s["equity"][i - 10], c[i] / o[11], places=10)

    def test_close_execution_is_one_session_later(self):
        ds, c, o = synth(300)
        s = R.simulate(ds, c, o, zeros(300), [1.0] * 300, 10, "CLOSE", 0, 0)
        self.assertAlmostEqual(s["equity"][1], 1.0, places=12)          # bought at the close of 11: day 11 flat
        self.assertAlmostEqual(s["equity"][-1], c[-1] / c[11], places=10)

    def test_no_look_ahead_on_the_signal_day(self):
        # the price jumps +50% overnight into day 21; a rule that "knows" at close 20 cannot capture the gap
        ds, c, o = synth(60, sd=0.0)
        o = [x for x in o]
        c = [x for x in c]
        for i in range(21, 60):
            c[i] *= 1.5
            o[i] *= 1.5
        want = [0.0] * 60
        want[20] = 1.0
        for i in range(21, 60):
            want[i] = 1.0
        s = R.simulate(ds, c, o, zeros(60), want, 0, "OPEN", 0, 0)
        self.assertLess(max(s["equity"]), 1.05)

    def test_round_trip_costs(self):
        ds = [f"2020-01-{d:02d}" for d in range(1, 11)]
        c = [10.0] * 10
        o = [10.0] * 10
        want = [1.0, 1.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
        s = R.simulate(ds, c, o, zeros(10), want, 0, "OPEN", cost_bps=10, slip_bps=10)
        self.assertAlmostEqual(s["equity"][-1], (1 - 0.002) * (1 - 0.002 * (1 - 0.002) / (1 - 0.002)), places=9)
        self.assertEqual(len(s["trades"]), 1)
        self.assertAlmostEqual(s["trades"][0]["ret"], s["equity"][-1] - 1, places=12)
        self.assertAlmostEqual(s["costs"], 0.004, places=5)

    def test_short_with_collateral(self):
        ds, c, o = synth(200, sd=0.01)
        s = R.simulate(ds, c, o, zeros(200), [-1.0] * 200, 0, "CLOSE", 0, 0)
        # short at the close of 1: equity = 2 − p/p₁ while it stays positive
        for i in (5, 100, 199):
            self.assertAlmostEqual(s["equity"][i], 2 - c[i] / c[1], places=9)
        self.assertEqual(s["trades"][0]["side"], -1)

    def test_cash_earns_cdi_and_borrow_fee(self):
        ds, c, o = synth(100)
        cash = [0.0] + [0.0004] * 99
        s = R.simulate(ds, c, o, cash, [0.0] * 100, 0, "OPEN", 0, 0)
        self.assertAlmostEqual(s["equity"][-1], 1.0004 ** 99, places=10)
        flat = [10.0] * 100
        s2 = R.simulate(ds, flat, flat, zeros(100), [-1.0] * 100, 0, "OPEN", 0, 0, borrow=2.52)
        self.assertAlmostEqual(s2["equity"][-1], 1 - 98 * 0.0001, places=9)   # 2.52 % / 252 a day on the shorted notional (1)

    def test_vol_target_band(self):
        ds, c, o = synth(300)
        want = [0.5 + 0.01 * (i % 3) for i in range(300)]   # wiggles inside the band: one trade only
        s = R.simulate(ds, c, o, zeros(300), want, 0, "OPEN", 5, 0, band=0.1)
        self.assertEqual(s["executions"], 1)
        s = R.simulate(ds, c, o, zeros(300), want, 0, "OPEN", 5, 0, band=0.0)
        self.assertGreater(s["executions"], 100)


class SignalsTest(unittest.TestCase):
    def test_sma_and_directions_are_causal(self):
        ds, c, _ = synth(800)
        rules = {"ma": (20, 100), "pma": 50, "mom": 6}
        d1 = R.directions(c, rules, None, None)
        c2 = c[:500] + [x * 3 for x in c[500:]]
        d2 = R.directions(c2, rules, None, None)
        self.assertEqual(d1[:500], d2[:500])
        self.assertIsNone(d1[98])
        self.assertIsNotNone(d1[126])
        self.assertEqual(R.sma([1, 2, 3, 4], 2), [None, 1.5, 2.5, 3.5])

    def test_and_combination_and_sides(self):
        self.assertEqual(R.directions([1.0] * 3, {}, None, None), [1, 1, 1])
        reg = ["alta", "baixa", "crash", "lateral2"]
        d = R.directions([1.0] * 4, {}, None, reg)
        self.assertEqual(d, [1, -1, -1, 1])
        self.assertEqual(R.targets([1, -1, 0, None], None, "LONG", None, 1.0), [1.0, 0.0, 0.0, None])
        self.assertEqual(R.targets([1, -1], None, "LS", None, 1.0), [1.0, -1.0])
        t = R.targets([1, 1, -1], [0.30, 0.05, 0.15], "LS", 0.15, 2.0)
        self.assertAlmostEqual(t[0], 0.5)
        self.assertAlmostEqual(t[1], 2.0)   # capped
        self.assertAlmostEqual(t[2], -1.0)

    def test_momentum_vs_cdi(self):
        c = [100.0] * 30 + [101.0] * 30
        idx = [1.02 ** (i / 21) for i in range(60)]
        d0 = R.directions(c, {"mom": 1}, idx, None)
        d1 = R.directions(c, {"mom": 1, "momref": "CDI"}, idx, None)
        self.assertEqual(d0[40], 1)      # +1 % > 0
        self.assertEqual(d1[40], -1)     # +1 % < 2 % CDI over the month

    def test_ewma_sigma(self):
        r = [None] + [0.01, -0.01] * 50
        s = R.ewma_sigma(r)
        self.assertIsNone(s[19])
        self.assertAlmostEqual(s[20], 0.01 * math.sqrt(252), places=9)
        self.assertAlmostEqual(s[-1], 0.01 * math.sqrt(252), places=9)

    def test_expanding_fits_do_not_see_the_future(self):
        ds, c, _ = synth(1300, seed=9)
        r = R.log_returns(c)
        first = 600
        st1, fits = R.hmm_states(r, 2, "EXPANDING", first, ds)
        g1, gf = R.garch_sigma(r, "EXPANDING", first, ds)
        cut = 1000
        r2 = r[:cut + 1] + [x * 4 for x in r[cut + 1:]]
        st2, _ = R.hmm_states(r2, 2, "EXPANDING", first, ds)
        g2, _ = R.garch_sigma(r2, "EXPANDING", first, ds)
        self.assertEqual(st1[:cut + 1], st2[:cut + 1])
        self.assertEqual(g1[:cut + 1], g2[:cut + 1])
        self.assertTrue(all(x is None for x in st1[:first]))
        self.assertTrue(all(x is not None for x in st1[first:]))
        self.assertEqual([f["date"][:4] for f in fits], sorted({d[:4] for d in ds[first:]}))
        self.assertEqual(len(gf), len(fits))


class EngineTest(unittest.TestCase):
    def cfg(self, **kw):
        base = dict(rules={"ma": (20, 100), "pma": None, "mom": None, "momref": "0", "regm": False, "k": 4}, vt=None, vol="EWMA",
                    cap=1.0, band=0.0, side="LONG", exec="OPEN", cost=5, slip=5, borrow=0.0, fit="EXPANDING", split_date=None,
                    split_pct=0.7, wf=False, mc=200, block=21, window_start="2016-01-01", cash="CDI")
        return base | kw

    def test_run_payload(self):
        ds, c, o = synth(1500)
        cash = [0.0] + [0.0004] * (len(ds) - 1)
        idx = [1.0]
        for x in cash[1:]:
            idx.append(idx[-1] * 1.0004)
        out = R.run(ds, c, o, cash, idx, self.cfg(wf=True))
        m = out["metrics"]
        self.assertEqual(len(out["dates"]), len(out["equity"]))
        self.assertEqual(len(out["dates"]), len(out["bh"]))
        self.assertGreaterEqual(out["start"], "2016-01-01")
        for k in ("cagr", "vol", "sharpe", "sortino", "max_drawdown", "calmar", "trades", "win_rate", "exposure"):
            self.assertIn(k, m["strategy"])
        self.assertAlmostEqual(m["cdi"]["total"], 1.0004 ** out["sessions"] - 1, places=6)
        self.assertIn("is", out["split"])
        self.assertTrue(out["walk_forward"]["years"])
        self.assertEqual(out["monte_carlo"]["n"], 200)
        self.assertLessEqual(out["monte_carlo"]["cagr"]["p5"], out["monte_carlo"]["cagr"]["p95"])

    def test_monte_carlo_is_deterministic(self):
        rng = random.Random(1)
        rets = [rng.gauss(0.0004, 0.01) for _ in range(1000)]
        a = R.monte_carlo(rets, 1450, 100)
        b = R.monte_carlo(rets, 1450, 100)
        self.assertEqual(a["cagr"], b["cagr"])
        flat = R.monte_carlo([0.001] * 500, 730, 100)
        self.assertAlmostEqual(flat["cagr"]["p5"], flat["cagr"]["p95"], places=12)
        self.assertEqual(flat["prob_loss"], 0.0)


class HandlerTest(unittest.TestCase):
    def test_handler_with_mocked_sources(self):
        ds, c, o = synth(3000, d0=date.today() - timedelta(days=4300))
        rates = {d: 0.0004 for d in ds}
        with mock.patch.object(R, "_bars", return_value=(ds, c, o, "test", "Teste", "BRL")), \
                mock.patch("personalbb_worker.quantdata.cdi_rates", return_value=rates) as cr:
            d = R.h_rbt({"pma": "100", "vt": "15", "years": "5", "mc": "100"}, "test3")
            self.assertEqual(d["ticker"], "TEST3")
            self.assertEqual(d["params"]["vt"], 0.15)
            self.assertTrue(d["rules"])
            self.assertGreater(d["metrics"]["cdi"]["total"], 0)
            d2 = R.h_rbt({"pma": "100", "vt": "15", "years": "5", "mc": "100"}, "test3")
            self.assertEqual(d2["computed_at"], d["computed_at"])
            self.assertEqual(cr.call_count, 1)   # second call served from the kv cache
            with self.assertRaises(ValueError):
                R.h_rbt({"ma": "200,50"}, "test3")
            with self.assertRaises(ValueError):
                R.h_rbt({"exec": "NOW"}, "test3")


if __name__ == "__main__":
    unittest.main()
