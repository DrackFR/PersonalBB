"""NOWC: seasonal adjustment, first principal component, OLS, the bridge with a ragged edge (contributions add up to
the nowcast, missing indicators re-weighted), the pseudo out-of-sample history (no look-ahead, beats an AR(1) when a
factor drives the data), the quarter and GDP bridge, and the handler in fixtures and (mocked) live mode."""

import _isolation  # noqa: F401

import math
import random
import unittest
from unittest import mock

from personalbb_worker import config, nowcast as N
from personalbb_worker.altdata import month_shift
from personalbb_worker.net import SourceError


def months(n: int, end: str = "2026-09") -> list[str]:
    return [month_shift(end, -k) for k in range(n - 1, -1, -1)]


def panel(n: int = 150, seed: int = 3, ragged: dict | None = None):
    rng = random.Random(seed)
    ms = months(n)
    loads = {"A": 1.0, "B": 0.7, "C": 0.5}
    lv = {i: 100.0 for i in loads}
    ib, f = 100.0, 0.0
    target, ind = {}, {i: {} for i in loads}
    for k, m in enumerate(ms):
        f = 0.3 * f + rng.gauss(0, 1)
        if k < n - 2:
            ib *= math.exp((0.1 + 0.5 * f + rng.gauss(0, 0.2)) / 100)
            target[m] = ib
        for i, b in loads.items():
            lv[i] *= math.exp((b * f + rng.gauss(0, 0.4)) / 100)
            if k < n - (ragged or {}).get(i, 0):
                ind[i][m] = lv[i]
    return target, ind


class PiecesTest(unittest.TestCase):
    def test_seasonal_adjust_removes_a_fixed_pattern(self):
        season = [1.08, 0.95, 1.0, 1.02, 0.97, 1.0, 1.05, 0.93, 1.0, 1.01, 0.99, 1.0]
        lv = {m: 100 * 1.002 ** k * season[int(m[5:7]) - 1] for k, m in enumerate(months(72))}
        g = N.growth(N.seasonal_adjust(lv))
        for v in g.values():
            self.assertAlmostEqual(v, 100 * math.log(1.002), places=6)
        short = {m: 1.0 for m in months(20)}
        self.assertEqual(N.seasonal_adjust(short), short)

    def test_growth_needs_consecutive_months(self):
        g = N.growth({"2026-01": 100.0, "2026-02": 110.0, "2026-04": 121.0})
        self.assertEqual(list(g), ["2026-02"])
        self.assertAlmostEqual(g["2026-02"], 100 * math.log(1.1))

    def test_first_pc(self):
        rng = random.Random(1)
        f = [rng.gauss(0, 1) for _ in range(400)]
        cols = []
        for noise in (0.3, 0.3, 0.3):
            x = [a + rng.gauss(0, noise) for a in f]
            mu, sd = sum(x) / len(x), math.sqrt(sum((v - sum(x) / len(x)) ** 2 for v in x) / (len(x) - 1))
            cols.append([(v - mu) / sd for v in x])
        w, share = N.first_pc(cols)
        self.assertAlmostEqual(sum(v * v for v in w), 1.0)
        for v in w:
            self.assertAlmostEqual(abs(v), 1 / math.sqrt(3), places=2)
        self.assertGreater(share, 0.85)

    def test_ols_exact(self):
        rows = [[1.0, x, x * x] for x in range(10)]
        fit = N.ols(rows, [2 + 3 * x - 0.5 * x * x for x in range(10)])
        for b, want in zip(fit["beta"], (2, 3, -0.5)):
            self.assertAlmostEqual(b, want)
        self.assertAlmostEqual(fit["r2"], 1.0)
        self.assertIsNone(N.ols([[1.0, 1.0], [1.0, 1.0], [1.0, 1.0], [1.0, 1.0]], [1, 2, 3, 4]))  # singular
        self.assertIsNone(N.ols([[1.0, 2.0]], [1.0]))

    def test_quarter_helpers(self):
        self.assertEqual(N.quarter_of("2026-09"), "2026Q3")
        self.assertEqual(N.quarter_months("2026Q4"), ["2026-10", "2026-11", "2026-12"])
        self.assertEqual(N.prev_quarter("2026Q1"), "2025Q4")


class RunTest(unittest.TestCase):
    def test_ragged_edge_contributions_add_up(self):
        target, ind = panel(ragged={"A": 1, "B": 1})
        res = N.run(target, ind, {i: True for i in ind})
        self.assertEqual(res["last_print"], "2026-07")
        self.assertGreater(res["bridge"]["beta_factor"], 0)  # oriented with activity
        first, second = res["nowcasts"]
        self.assertEqual(first["month"], "2026-08")
        self.assertEqual(first["missing"], [])
        self.assertAlmostEqual(first["coverage"], 1.0)
        self.assertEqual(second["missing"], ["A", "B"])
        self.assertLess(second["coverage"], 1.0)
        self.assertTrue(second["lag_is_nowcast"])
        self.assertAlmostEqual(second["lag"], first["value"])
        for n in res["nowcasts"]:
            total = n["const"] + n["lag_contrib"] + sum(c["contrib"] for c in n["contributions"])
            self.assertAlmostEqual(total, n["value"])
            self.assertLess(n["lo"], n["value"])
        self.assertAlmostEqual(second["level"], target["2026-07"] * math.exp((first["value"] + second["value"]) / 100))

    def test_nsa_indicators_are_adjusted_and_short_ones_dropped(self):
        target, ind = panel()
        ind["A"] = {m: v * (1.1 if m.endswith("-12") else 1.0) for m, v in ind["A"].items()}
        ind["SHORT"] = {m: 1.0 + k for k, m in enumerate(months(10))}
        res = N.run(target, ind, {"A": False, "B": True, "C": True, "SHORT": True})
        self.assertEqual(res["dropped"], ["SHORT"])
        self.assertTrue(next(x for x in res["indicators"] if x["id"] == "A")["sa_here"])
        self.assertGreater(min(abs(x["loading"]) for x in res["indicators"]), 0.3)

    def test_too_short_balanced_sample(self):
        target, ind = panel(n=35)
        with self.assertRaises(LookupError):
            N.run(target, ind, {i: True for i in ind})

    def test_pseudo_oos_has_no_look_ahead_and_beats_ar1(self):
        target, ind = panel(n=200)
        growths = {i: N.growth(v) for i, v in ind.items()}
        tg = N.growth(target)
        h = N.pseudo_oos(tg, growths)
        self.assertEqual(h["rmse"]["n"], N.OOS)
        self.assertLess(h["rmse"]["model"], h["rmse"]["ar1"])
        last = h["months"][-1]
        changed = {**tg, last: tg[last] + 50}
        self.assertAlmostEqual(N.pseudo_oos(changed, growths)["nowcast"][-1], h["nowcast"][-1])

    def test_quarter_and_gdp_bridge(self):
        target, ind = panel(n=150)
        ibq = N.quarterly_means(target)
        gdp = {q: v * 2 for q, v in ibq.items()}  # GDP q/q equals IBC-Br q/q exactly
        res = N.run(target, ind, {i: True for i in ind}, gdp)
        q = res["quarter"]
        self.assertEqual(q["quarter"], "2026Q3")
        self.assertEqual(q["sources"], {"2026-07": "print", "2026-08": "nowcast", "2026-09": "nowcast"})
        self.assertAlmostEqual(q["gdp"]["qoq"], q["qoq"], places=6)
        self.assertAlmostEqual(q["gdp"]["beta"], 1.0, places=6)

    def test_quarter_carries_the_last_level(self):
        levels = {m: 100.0 + k for k, m in enumerate(months(9, "2026-07"))}
        q = N.quarter_view(levels, {}, None)
        self.assertEqual(q["carried"], ["2026-08", "2026-09"])
        self.assertAlmostEqual(q["qoq"], 100 * (108.0 / ((105 + 106 + 107) / 3) - 1))


class HandlerTest(unittest.TestCase):
    def test_fixtures(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            out = N.h_nowcast({})
        self.assertTrue(out["fixture"])
        self.assertEqual({x["id"] for x in out["indicators"]}, set(N.SPEC))
        self.assertTrue(out["nowcasts"])
        self.assertEqual(out["target"]["code"], "24364")
        self.assertIsNotNone(out["quarter"]["gdp"])

    def test_live_keeps_going_without_one_indicator(self):
        target, ind = panel(n=150)
        ind = {"PIM": ind["A"], "VAREJO": ind["B"], "CARGA": ind["C"]}
        meta = {"source": "x", "fetched_at": "t", "stale": False}

        def indicator(src, code):
            hit = next(i for i, s in N.SPEC.items() if s[4] == code)
            if hit not in ind:
                raise SourceError("X", "fora do ar")
            return ind[hit], meta

        def sgs(code):
            if code == N.GDP[0]:
                raise SourceError("BCB SGS", "sem PIB")
            return target, meta

        with mock.patch.object(config, "MODE", "live"), mock.patch.object(N, "_sgs", side_effect=sgs), \
                mock.patch.object(N, "_indicator", side_effect=indicator), \
                mock.patch.object(N, "cached", side_effect=lambda k, ttl, fetch: (fetch(), "t", False)):
            out = N.h_nowcast({})
        self.assertFalse(out["fixture"])
        self.assertEqual({x["id"] for x in out["indicators"]}, {"PIM", "VAREJO", "CARGA"})
        self.assertEqual(set(out["errors"]), {"PESADOS", "CAGED", "EXPORT", "GDP"})
        self.assertIsNone(out["quarter"]["gdp"])


if __name__ == "__main__":
    unittest.main()
