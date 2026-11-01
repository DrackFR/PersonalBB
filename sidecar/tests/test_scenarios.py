"""SCEN: multi-factor OLS on exact linear data, alignment (weekly, rate differences), scenario P&L, historical windows
and the handler on mocked holdings and factors (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import random
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import fx, ledger, scenarios, stats_api
from personalbb_worker.scenarios import align, moves, ols, scenario_pnl, shock_units, solve, window_move


def _bdays(start: date, n: int) -> list[str]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def _levels(dates, rets, p0):
    out, p = {dates[0]: p0}, p0
    for d, r in zip(dates[1:], rets):
        p *= 1 + r
        out[d] = p
    return out


class PureTest(unittest.TestCase):
    def test_solve(self):
        self.assertEqual([round(x, 9) for x in solve([[2.0, 1.0], [1.0, 3.0]], [3.0, 5.0])], [0.8, 1.4])
        self.assertIsNone(solve([[1.0, 2.0], [2.0, 4.0]], [1.0, 2.0]))

    def test_ols_recovers_coefficients(self):
        rng = random.Random(1)
        x1 = [rng.gauss(0, 0.01) for _ in range(200)]
        x2 = [rng.gauss(0, 0.02) for _ in range(200)]
        y = [0.001 + 1.5 * a - 0.4 * b for a, b in zip(x1, x2)]
        r = ols(y, [x1, x2], 252)
        self.assertAlmostEqual(r["coef"][0], 0.001, places=9)
        self.assertAlmostEqual(r["coef"][1], 1.5, places=9)
        self.assertAlmostEqual(r["coef"][2], -0.4, places=9)
        self.assertAlmostEqual(r["r2"], 1.0, places=9)
        noisy = [v + rng.gauss(0, 0.005) for v in y]
        r2 = ols(noisy, [x1, x2], 252)
        self.assertLess(r2["r2"], 1.0)
        self.assertGreater(r2["t"][1], 5)
        self.assertIsNone(ols(y[:3], [x1[:3], x2[:3]], 252))           # too few observations
        self.assertIsNone(ols(y, [x1, x1], 252))                         # collinear

    def test_moves_and_align(self):
        self.assertEqual(moves({"2024-01-01": 0.10, "2024-01-02": 0.115}, "diff"), {"2024-01-02": 0.115 - 0.10})
        self.assertAlmostEqual(moves({"2024-01-01": 100.0, "2024-01-02": 110.0}, "ret")["2024-01-02"], 0.1)
        dates = _bdays(date(2024, 1, 1), 30)                             # Mon 1 Jan 2024 …
        y = {d: 100.0 + i for i, d in enumerate(dates)}
        f = {"IBOV": {d: 50.0 + i for i, d in enumerate(dates) if i != 3}, "DI": {d: 0.10 + i / 1e4 for i, d in enumerate(dates)}}
        ds, ys, xs = align(y, f, "D", "2024-01-01")
        self.assertEqual(len(ds), 28)                                    # 29 common dates (one IBOV gap) → 28 moves
        self.assertAlmostEqual(xs["DI"][0], 1e-4)
        ds, ys, xs = align(y, f, "W", "2024-01-01")
        self.assertEqual(ds[0], "2024-01-12")                            # Fridays: last common date of each ISO week
        self.assertAlmostEqual(xs["DI"][0], 5e-4)

    def test_shocks_and_pnl(self):
        u = shock_units({"IBOV": -10, "DI": 150})
        self.assertAlmostEqual(u["IBOV"], -0.10)
        self.assertAlmostEqual(u["DI"], 0.015)
        models = [{"ticker": "A", "mv": 1000.0, "betas": {"IBOV": 1.2, "DI": -2.0}},
                  {"ticker": "B", "mv": 500.0, "betas": None}]
        p = scenario_pnl(models, u)
        self.assertAlmostEqual(p["rows"][0]["ret"], 1.2 * -0.10 + -2.0 * 0.015)
        self.assertAlmostEqual(p["pnl"], 1000 * (1.2 * -0.10 - 0.03))
        self.assertAlmostEqual(p["rows"][0]["contrib"]["IBOV"], -120.0)
        self.assertIsNone(p["rows"][1]["pnl"])
        self.assertAlmostEqual(p["coverage"], 1000 / 1500)
        self.assertAlmostEqual(p["ret_total"], p["pnl"] / 1500)

    def test_window_move(self):
        lv = {"2020-02-19": 100.0, "2020-02-20": 98.0, "2020-03-20": 70.0}
        self.assertAlmostEqual(window_move(lv, "2020-02-19", "2020-03-23", "ret"), -0.3)    # end: last close on/before
        self.assertIsNone(window_move(lv, "2019-01-01", "2020-03-23", "ret"))              # no history at the start
        self.assertAlmostEqual(window_move({"2020-01-01": 0.10, "2020-01-03": 0.12}, "2020-01-01", "2020-01-03", "diff"), 0.02)


class HandlerTest(unittest.TestCase):
    def test_scen(self):
        dates = _bdays(date.today() - timedelta(days=800), 560)
        rng = random.Random(5)
        ri = [rng.gauss(0, 0.012) for _ in dates[1:]]
        ru = [rng.gauss(0, 0.008) for _ in dates[1:]]
        levels = {"IBOV": _levels(dates, ri, 100_000.0), "USD": _levels(dates, ru, 5.0)}
        closes = {"AAAA3": _levels(dates, [1.3 * a - 0.5 * b for a, b in zip(ri, ru)], 20.0)}
        pos = {"positions": [{"ticker": "AAAA3", "qty": 100, "currency": "BRL"}, {"ticker": "NEW3", "qty": 10, "currency": "BRL"}]}
        closes["NEW3"] = {d: 10.0 for d in dates[-5:]}                                     # too short to model
        with mock.patch.object(ledger, "positions", return_value=pos), \
                mock.patch.object(stats_api, "closes", side_effect=lambda t: (closes[t], "test")), \
                mock.patch.object(fx, "series", return_value={"obs": []}), \
                mock.patch.object(scenarios, "factor_levels",
                                  return_value=(levels, {"IBOV": "t", "USD": "t"}, {"DI": "sem dados", "BRENT": "x", "SPX": "x"})):
            r = scenarios.h_scen({"freq": "D", "ibov": "-10", "usd": "8", "di": "150"})
        self.assertEqual(r["used"], ["IBOV", "USD"])
        m = {x["ticker"]: x for x in r["models"]}
        self.assertAlmostEqual(m["AAAA3"]["betas"]["IBOV"], 1.3, places=6)
        self.assertAlmostEqual(m["AAAA3"]["betas"]["USD"], -0.5, places=6)
        self.assertIsNone(m["NEW3"]["betas"])
        self.assertIn("poucas", m["NEW3"]["reason"]["pt"])
        self.assertIn("too few", m["NEW3"]["reason"]["en"])
        mv = m["AAAA3"]["mv"]
        self.assertAlmostEqual(r["scenario"]["pnl"], mv * (1.3 * -0.10 - 0.5 * 0.08), places=4)
        self.assertEqual(r["shocks_ignored"], ["DI"])
        self.assertTrue(any("DI" in n["pt"] and "DI" in n["en"] for n in r["notes"]))
        self.assertEqual(len(r["presets"]), len(scenarios.PRESETS))
        self.assertEqual({h["id"] for h in r["historical"]}, {x[0] for x in scenarios.HISTORICAL})
        hist = {h["id"]: h for h in r["historical"]}
        start = dates[0]
        for sid, *_, a, b in scenarios.HISTORICAL:                                         # only windows inside the data
            self.assertEqual(hist[sid]["model_pnl"] is None, a < start, sid)
            if a >= start:
                exp = mv * (1.3 * hist[sid]["moves"]["IBOV"] - 0.5 * hist[sid]["moves"]["USD"])
                self.assertAlmostEqual(hist[sid]["model_pnl"], exp, places=4)
        with self.assertRaises(ValueError):
            scenarios.h_scen({"factors": "IBOV,XYZ"})
        with self.assertRaises(ValueError):
            scenarios.h_scen({"window": "9Y"})
        with self.assertRaises(ValueError):                                                # explicit empty ≠ all five
            scenarios.h_scen({"factors": ""})
        self.assertEqual(scenarios._parse_factors({}), list(scenarios.FIDS))


if __name__ == "__main__":
    unittest.main()
