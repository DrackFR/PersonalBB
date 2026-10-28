"""RISK: VaR/ES on hand-checkable series, Euler/tail contributions, beta additivity, stress and the handler (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import random
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import fx, ledger, risk, stats_api
from personalbb_worker.risk import analyse, cov_matrix, euler, hist_var_es, param_var_es, tail_contrib, window_return


def _bdays(start: date, n: int) -> list[str]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def _closes(dates: list[str], rets: list[float], p0: float) -> dict[str, float]:
    out, p = {dates[0]: p0}, p0
    for d, r in zip(dates[1:], rets):
        p *= 1 + r
        out[d] = p
    return out


class VarTest(unittest.TestCase):
    rets = [(i - 50) / 1000 for i in range(100)]   # −5.0% … +4.9%, one each

    def test_historical(self):
        var, es = hist_var_es(list(reversed(self.rets)), 0.95)
        self.assertAlmostEqual(var, 0.046)                     # 5th worst of 100
        self.assertAlmostEqual(es, (0.05 + 0.049 + 0.048 + 0.047 + 0.046) / 5)
        self.assertEqual(hist_var_es(self.rets, 0.99), (0.05, 0.05))

    def test_parametric_normal(self):
        var, es = param_var_es(0.01, 0.95)
        self.assertAlmostEqual(var, 0.0164485, places=6)
        self.assertAlmostEqual(es, 0.0206271, places=6)       # σ φ(z) / (1 − c)
        self.assertAlmostEqual(param_var_es(0.01, 0.99)[0], 0.0232635, places=6)


class ContributionTest(unittest.TestCase):
    def test_euler_components_add_up(self):
        cov = [[0.04, 0.006], [0.006, 0.01]]
        sigma, marginal, comp = euler([0.5, 0.5], cov)
        self.assertAlmostEqual(sigma, math.sqrt(0.25 * 0.04 + 0.25 * 0.01 + 2 * 0.25 * 0.006))
        self.assertAlmostEqual(sum(comp), sigma)
        self.assertAlmostEqual(comp[0], 0.5 * (0.5 * 0.04 + 0.5 * 0.006) / sigma)

    def test_cov_matrix(self):
        c = cov_matrix([[1.0, 2.0, 3.0], [2.0, 4.0, 6.0]])
        self.assertEqual(c, [[1.0, 2.0], [2.0, 4.0]])

    def test_tail_contrib_sums_to_es(self):
        rng = random.Random(7)
        a = [rng.gauss(0, 0.02) for _ in range(200)]
        b = [rng.gauss(0, 0.01) for _ in range(200)]
        w = [0.3, 0.7]
        port = [w[0] * x + w[1] * y for x, y in zip(a, b)]
        self.assertAlmostEqual(sum(tail_contrib(w, [a, b], port, 0.95)), hist_var_es(port, 0.95)[1])

    def test_window_return(self):
        c = {"2020-02-19": 100.0, "2020-03-20": 70.0, "2020-03-24": 75.0}
        self.assertAlmostEqual(window_return(c, "2020-02-19", "2020-03-23"), -0.30)   # last close on/before the end
        self.assertIsNone(window_return(c, "2017-05-17", "2017-05-18"))               # no history at the start


class AnalyseTest(unittest.TestCase):
    def setUp(self):
        rng = random.Random(42)
        self.dates = _bdays(date(2019, 6, 3), 400)                  # covers the Covid window
        rb = [rng.gauss(0.0003, 0.015) for _ in self.dates[1:]]
        self.bench = _closes(self.dates, rb, 100_000.0)
        self.a = _closes(self.dates, rb, 10.0)                       # beta 1
        self.b = _closes(self.dates, [2 * r for r in rb], 20.0)      # beta 2
        self.c = {d: 5.0 for d in self.dates[-10:]}                  # recent listing: too short to model
        last = self.dates[-1]
        self.holdings = [{"ticker": "AAAA3", "qty": 1000 / self.a[last], "currency": "BRL"},
                         {"ticker": "BBBB3", "qty": 1000 / self.b[last], "currency": "BRL"},
                         {"ticker": "CCCC3", "qty": 100, "currency": "BRL"},
                         {"ticker": "NOPX3", "qty": 5, "currency": "BRL"}]
        self.closes = {"AAAA3": self.a, "BBBB3": self.b, "CCCC3": self.c}
        self.since = self.dates[-260]

    def test_metrics(self):
        r = analyse(self.holdings, self.closes, self.bench, 0.95, 1, self.since)
        self.assertAlmostEqual(r["value"], 2500)
        self.assertAlmostEqual(r["value_modelled"], 2000)
        self.assertEqual(r["short_history"], ["CCCC3"])
        self.assertEqual(r["unpriced"], ["NOPX3"])
        self.assertEqual(r["n_obs"], 259)
        m = r["metrics"]
        self.assertAlmostEqual(m["beta"], 1.5, places=9)            # Σ w β = 0.5 × 1 + 0.5 × 2
        pos = {p["ticker"]: p for p in r["positions"]}
        self.assertAlmostEqual(pos["AAAA3"]["beta"], 1.0, places=9)
        self.assertAlmostEqual(pos["BBBB3"]["beta"], 2.0, places=9)
        self.assertAlmostEqual(pos["BBBB3"]["vol"], 2 * pos["AAAA3"]["vol"], places=9)
        modelled = [p for p in r["positions"] if p["modelled"]]
        self.assertAlmostEqual(sum(p["risk_share"] for p in modelled), 1.0)
        self.assertAlmostEqual(sum(p["cvar_brl"] for p in modelled), m["var_param_brl"])
        self.assertAlmostEqual(sum(p["es_contrib_brl"] for p in modelled), m["es_hist_brl"])
        # The portfolio is 1.5× the benchmark every day, so its vol is 1.5× the benchmark's.
        self.assertAlmostEqual(m["vol"], 1.5 * m["bench_vol"], places=9)
        self.assertAlmostEqual(m["var_param"], 1.6448536 * m["vol"] / math.sqrt(252), places=6)
        rows = {(x["conf"], x["horizon"]): x for x in r["var_table"]}
        self.assertEqual(set(rows), {(0.95, 1), (0.95, 10), (0.99, 1), (0.99, 10)})
        self.assertAlmostEqual(rows[(0.99, 10)]["hist_var"], rows[(0.99, 1)]["hist_var"] * math.sqrt(10))
        self.assertAlmostEqual(rows[(0.95, 1)]["hist_es_brl"], rows[(0.95, 1)]["hist_es"] * 2000)
        self.assertLessEqual(m["max_drawdown"], 0)

    def test_custom_conf_and_horizon(self):
        r = analyse(self.holdings, self.closes, self.bench, 0.975, 5, self.since)
        self.assertIn((0.975, 5), {(x["conf"], x["horizon"]) for x in r["var_table"]})
        self.assertEqual(len(r["var_table"]), 3 * 3)

    def test_stress(self):
        r = analyse(self.holdings, self.closes, self.bench, 0.95, 1, self.since)
        sc = {s["id"]: s for s in r["scenarios"]}
        covid = sc["COVID"]
        ra = window_return(self.a, "2020-02-19", "2020-03-23")
        rb_ = window_return(self.b, "2020-02-19", "2020-03-23")
        self.assertAlmostEqual(covid["bench_ret"], ra)               # AAAA3 tracks the index exactly
        self.assertEqual((covid["n_hist"], covid["n_proxy"]), (2, 0))
        self.assertEqual(covid["missing"], ["CCCC3"])                # short history has no beta to proxy with
        self.assertAlmostEqual(covid["pnl_brl"], 1000 * ra + 1000 * rb_)
        self.assertIsNone(sc["JOESLEY"]["pnl_brl"])                  # before every series starts
        self.assertAlmostEqual(sc["IBOV-10"]["pnl_brl"], -0.10 * (1000 * 1 + 1000 * 2 + 500 * 1))
        self.assertEqual(sc["IBOV-10"]["beta_assumed_1"], ["CCCC3"])
        self.assertNotIn("USD+10", sc)                               # no USD positions

    def test_without_benchmark(self):
        r = analyse(self.holdings, self.closes, None, 0.95, 1, self.since)
        self.assertIsNone(r["metrics"]["beta"])
        self.assertIsNone(r["bench"])
        self.assertIsNotNone(r["metrics"]["var_hist"])


class HandlerTest(unittest.TestCase):
    def test_usd_converted_and_shocked(self):
        dates = _bdays(date.today() - timedelta(days=500), 330)
        rng = random.Random(3)
        rb = [rng.gauss(0, 0.01) for _ in dates[1:]]
        series = {"^BVSP": _closes(dates, rb, 100_000.0), "AAAA3": _closes(dates, rb, 10.0),
                  "SPY.US": _closes(dates, [rng.gauss(0, 0.01) for _ in dates[1:]], 400.0)}
        pos = {"positions": [{"ticker": "AAAA3", "qty": 100, "currency": "BRL"}, {"ticker": "AAAA3", "qty": 50, "currency": "BRL"},
                             {"ticker": "SPY.US", "qty": 2, "currency": "USD"}, {"ticker": "ZZZZ3", "qty": 0, "currency": "BRL"},
                             {"ticker": "EUR1", "qty": 1, "currency": "EUR"}]}
        ptax = {"obs": [{"date": d, "value": 5.0} for d in dates]}
        with mock.patch.object(ledger, "positions", return_value=pos), \
                mock.patch.object(stats_api, "closes", side_effect=lambda t: (series[t], "test")), \
                mock.patch.object(fx, "series", return_value=ptax):
            r = risk.h_risk({"conf": "99", "horizon": "10"})
        self.assertEqual((r["conf"], r["horizon"]), (0.99, 10))
        self.assertEqual(r["excluded"], ["EUR1"])
        p = {x["ticker"]: x for x in r["positions"]}
        self.assertAlmostEqual(p["AAAA3"]["qty"], 150)                # accounts summed
        self.assertAlmostEqual(p["SPY.US"]["price"], series["SPY.US"][dates[-1]] * 5.0)
        sc = {s["id"]: s for s in r["scenarios"]}
        self.assertAlmostEqual(sc["USD+10"]["pnl_brl"], 0.10 * p["SPY.US"]["mv"])
        self.assertIsNotNone(r["fx_note"])

    def test_empty_and_bad_conf(self):
        with mock.patch.object(ledger, "positions", return_value={"positions": []}):
            self.assertTrue(risk.h_risk({})["empty"])
        with self.assertRaises(ValueError):
            risk.h_risk({"conf": "40"})


if __name__ == "__main__":
    unittest.main()
