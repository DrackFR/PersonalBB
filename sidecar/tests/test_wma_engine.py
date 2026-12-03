from _isolation import TMP as _TMP  # noqa: F401  (must come before personalbb_worker)

# WMA engine (wma_engine.py): period helpers, rolling windows, the contribution formulas (A)–(G) and the simple method,
# official contributions, the residual row, splice panels and the tree helpers. Pure maths: no network, no database.

import random
import unittest

from personalbb_worker import wma_engine as E


def _rw(rng, n, start=100.0, sd=0.8):
    """A positive random walk."""
    out, x = [], start
    for _ in range(n):
        x *= 1 + rng.gauss(0.2, sd) / 100
        out.append(round(x, 6))
    return out


class PeriodTests(unittest.TestCase):
    def test_month_and_quarter_shifts(self):
        self.assertEqual(E.month_add("2025-11-01", 3), "2026-02-01")
        self.assertEqual(E.month_add("2025-01-15", -1), "2024-12-01")
        self.assertEqual(E.shift("2025-10-01", 1, "Q"), "2026-01-01")
        self.assertEqual(E.shift("2024-02-28", 2, "D"), "2024-03-01")
        with self.assertRaises(ValueError):
            E.shift("2025-01-01", 1, "W")

    def test_norm_period_and_range(self):
        self.assertEqual(E.norm_period("2026-05-17", "Q"), "2026-04-01")
        self.assertEqual(E.norm_period("2026-05-17", "M"), "2026-05-01")
        self.assertEqual(E.norm_period("2026-05-17T00:00", "D"), "2026-05-17")
        self.assertEqual(E.period_range("2025-11-20", "2026-02-03", "M"),
                         ["2025-11-01", "2025-12-01", "2026-01-01", "2026-02-01"])
        self.assertEqual(E.period_range("2025-02-15", "2025-08-01", "Q"), ["2025-01-01", "2025-04-01", "2025-07-01"])

    def test_align_keeps_gaps_as_none(self):
        periods = E.period_range("2025-01-01", "2025-04-01", "M")
        self.assertEqual(E.align({"2025-01-31": 1, "2025-03-01": "2.5", "2025-04-01": None}, periods, "M"),
                         [1.0, None, 2.5, None])
        self.assertEqual(E.align([("2025-02-01", 7)], periods, "M"), [None, 7.0, None, None])


class WindowTests(unittest.TestCase):
    def test_rolling_sum_never_fills_missing_values(self):
        xs = [1, 2, None, 4, 5, 6, 7]
        self.assertEqual(E.rolling_sum(xs, 3), [None, None, None, None, None, 15, 18])
        self.assertEqual(E.rolling_sum(xs, 1), xs)

    def test_growth_over_windows(self):
        xs = [10.0] * 3 + [11.0] * 3
        self.assertAlmostEqual(E.growth(xs, 3, 3)[5], 10.0)
        self.assertIsNone(E.growth(xs, 3, 3)[4])
        self.assertAlmostEqual(E.growth([100.0, 102.0], 1)[1], 2.0)
        self.assertIsNone(E.pct(5.0, 0.0))

    def test_residual_and_total_of(self):
        self.assertEqual(E.residual([3.0, None, 1.0], [[1.0, 1.0, None], [1.5, 1.0, 1.0]]), [0.5, None, None])
        self.assertEqual(E.total_of([[1.0, None], [2.0, 3.0]]), [3.0, None])


class FormulaTests(unittest.TestCase):
    def test_fixed_base_laspeyres_adds_up(self):
        """(A) a 2024=100 index: Σ w_i·ΔI_i / I_tot,t−k equals the headline change exactly."""
        rng = random.Random(1)
        n, w = 30, {"a": 0.5, "b": 0.3, "c": 0.2}
        idx = {k: _rw(rng, n) for k in w}
        tot = [sum(w[k] * idx[k][t] for k in w) for t in range(n)]
        regs = [{"start": -10 ** 9, "w": w, "link_tot": 100.0, "link": {k: 100.0 for k in w}}]
        for lag in (1, 12):
            parts = {k: E.contrib_linked(idx[k], tot, regs, k, lag) for k in w}
            g = E.growth(tot, lag)
            for t in range(lag, n):
                self.assertAlmostEqual(sum(parts[k][t] for k in w), g[t], places=9)
            self.assertIsNone(parts["a"][lag - 1])

    def test_chain_linked_december_links_add_up_across_links(self):
        """(D/E) weights change at each December link; a YoY window crossing a link still adds up exactly."""
        rng = random.Random(2)
        n = 36
        idx = {k: _rw(rng, n) for k in "abc"}
        ws = [{"a": 0.5, "b": 0.3, "c": 0.2}, {"a": 0.4, "b": 0.35, "c": 0.25}, {"a": 0.3, "b": 0.3, "c": 0.4}]
        regs = [{"start": -10 ** 9, "w": ws[0], "link_tot": 100.0, "link": {k: 100.0 for k in "abc"}},
                {"start": 11, "w": ws[1]}, {"start": 23, "w": ws[2]}]
        tot = []
        for t in range(n):
            if t <= 11:
                tot.append(sum(ws[0][k] * idx[k][t] for k in "abc"))
            else:
                L = 11 if t <= 23 else 23
                w = ws[1] if t <= 23 else ws[2]
                tot.append(tot[L] * sum(w[k] * idx[k][t] / idx[k][L] for k in "abc"))
        parts = {k: E.contrib_linked(idx[k], tot, regs, k, 12) for k in "abc"}
        g = E.growth(tot, 12)
        for t in range(12, n):
            self.assertAlmostEqual(sum(parts[k][t] for k in "abc"), g[t], places=9)
        self.assertEqual(E.regime_weight(regs, "a", n)[11], 50.0)
        self.assertEqual(E.regime_weight(regs, "a", n)[12], 40.0)
        self.assertEqual(E.regime_index(regs, 23), 1)
        self.assertEqual(E.regime_index(regs, 24), 2)

    def test_linked_blank_without_a_regime_or_with_a_gap(self):
        regs = [{"start": 5, "w": {"a": 1.0}}]
        idx = [100.0 + t for t in range(20)]
        out = E.contrib_linked(idx, list(idx), regs, "a", 1)
        self.assertIsNone(out[5])          # t0 = 4 is before the first link
        self.assertIsNotNone(out[7])
        idx[10] = None
        out = E.contrib_linked(idx, [100.0 + t for t in range(20)], regs, "a", 1)
        self.assertIsNone(out[10])
        self.assertIsNone(out[11])

    def test_linked_from_the_first_link_period(self):
        """t−lag equal to the first regime's own link period needs only that regime: not blank."""
        rng = random.Random(7)
        n = 30
        idx = {k: _rw(rng, n) for k in "ab"}
        ws = [{"a": 0.6, "b": 0.4}, {"a": 0.5, "b": 0.5}]
        regs = [{"start": 2, "w": ws[0]}, {"start": 14, "w": ws[1]}]
        tot = [99.0, 99.5, 100.0]
        for t in range(3, n):
            L, w = (2, ws[0]) if t <= 14 else (14, ws[1])
            tot.append(tot[L] * sum(w[k] * idx[k][t] / idx[k][L] for k in "ab"))
        for lag in (1, 12):
            parts = {k: E.contrib_linked(idx[k], tot, regs, k, lag) for k in "ab"}
            g = E.growth(tot, lag)
            t = 2 + lag   # t0 = the first link period
            self.assertIsNotNone(parts["a"][t])
            self.assertAlmostEqual(parts["a"][t] + parts["b"][t], g[t], places=9)
            self.assertIsNone(parts["a"][1 + lag])   # t0 before the first link: still blank

    def test_closed_regime_blanks_later_periods(self):
        """A regime without weights after the last one (dec_regimes' end marker): no stale weights carried forward."""
        regs = [{"start": 2, "w": {"a": 1.0}}, {"start": 8, "w": {}}]
        idx = [100.0 + t for t in range(14)]
        out = E.contrib_linked(idx, list(idx), regs, "a", 1)
        self.assertIsNotNone(out[8])
        self.assertIsNone(out[9])
        w = E.regime_weight(regs, "a", 14)
        self.assertEqual((w[8], w[9]), (100.0, None))

    def test_monthly_weights_and_compounding_add_up(self):
        """(B) w·r/100 per month; (C) Σ_k c_k Π_{j<k}(1+π_j) gives the 12-month contributions that add up to the
        compounded headline."""
        rng = random.Random(3)
        n, comps = 30, "abc"
        w = {"a": [50.0], "b": [30.0], "c": [20.0]}
        r = {k: [rng.gauss(0.4, 0.6) for _ in range(n)] for k in comps}
        pi = []
        for t in range(n):
            p = sum(w[k][t] * r[k][t] / 100 for k in comps)
            pi.append(p)
            grown = {k: w[k][t] * (1 + r[k][t] / 100) for k in comps}
            s = sum(grown.values())
            for k in comps:
                w[k].append(100 * grown[k] / s)
        c = {k: E.contrib_weighted_rate(w[k][:n], r[k]) for k in comps}
        c12 = {k: E.contrib_compound(c[k], pi, 12) for k in comps}
        for t in range(11, n):
            yoy = 1.0
            for j in range(t - 11, t + 1):
                yoy *= 1 + pi[j] / 100
            self.assertAlmostEqual(sum(c12[k][t] for k in comps), (yoy - 1) * 100, places=9)
        self.assertIsNone(c12["a"][10])
        pi2 = list(pi)
        pi2[15] = None
        self.assertIsNone(E.contrib_compound(c["a"], pi2, 12)[20])

    def test_share_times_growth(self):
        """(F) nominal share four quarters earlier × volume growth."""
        out = E.contrib_share([20.0, 22, 24, 26, 28], [100.0, 100, 100, 100, 110], [None, None, None, None, 5.0], 4)
        self.assertAlmostEqual(out[4], 1.0)
        self.assertIsNone(out[3])

    def test_levels_add_up_exactly_with_windows(self):
        """(G) (S_i,t − S_i,t−lag)/S_tot,t−lag: children add up to the total for every window/lag."""
        rng = random.Random(4)
        n = 40
        kids = {k: _rw(rng, n, 50 + 10 * i) for i, k in enumerate("abcd")}
        tot = [sum(kids[k][t] for k in kids) for t in range(n)]
        for window, lag in ((1, 1), (1, 12), (3, 3), (3, 12)):
            parts = {k: E.contrib_levels(kids[k], tot, window, lag) for k in kids}
            g = E.growth(tot, lag, window)
            for t in range(window - 1 + lag, n):
                self.assertAlmostEqual(sum(parts[k][t] for k in kids), g[t], places=9)
            w = {k: E.weight_levels(kids[k], tot, window, lag) for k in kids}
            self.assertAlmostEqual(sum(w[k][n - 1] for k in kids), 100.0, places=9)
        chg = {k: E.change_levels(kids[k], 1, 1) for k in kids}
        self.assertAlmostEqual(sum(chg[k][5] for k in kids), tot[5] - tot[4], places=9)

    def test_levels_missing_value_blanks_every_window_that_holds_it(self):
        li = [10.0] * 20
        li[8] = None
        out = E.contrib_levels(li, [100.0] * 20, 3, 3)
        self.assertEqual([t for t, v in enumerate(out) if v is None], [0, 1, 2, 3, 4, 8, 9, 10, 11, 12, 13])


def _index_panel(n=26, official=None, method=None):
    rng = random.Random(5)
    periods = E.period_range("2024-01-01", E.month_add("2024-01-01", n - 1), "M")
    w = {"a": 0.6, "b": 0.4}
    idx = {k: _rw(rng, n) for k in w}
    tot = [sum(w[k] * idx[k][t] for k in w) for t in range(n)]
    s = {"level": {"T": tot, **idx}}
    if official:
        s["contrib:yoy"] = official
    p = {"family": "index", "freq": "M", "periods": periods, "root": "T",
         "nodes": [{"id": "T", "parent": None}, {"id": "a", "parent": "T"}, {"id": "b", "parent": "T"}],
         "s": s, "regimes": [{"start": -10 ** 9, "w": w, "link_tot": 100.0, "link": {"a": 100.0, "b": 100.0}}],
         "base_weight": {"a": 60.0, "b": 40.0}, "lags": {"mom": 1, "yoy": 12}, "residual": True}
    if method:
        p["default_method"] = method
    return p, idx, tot


class ComputeTests(unittest.TestCase):
    def test_index_exact_adds_up_and_residual_is_zero(self):
        p, idx, tot = _index_panel()
        out = E.compute(p, "contribution", "yoy")
        self.assertEqual(out["unit"], "pp")
        g = E.growth(tot, 12)
        for t in range(12, len(tot)):
            self.assertAlmostEqual(out["total"][t], g[t], places=9)
            self.assertAlmostEqual(out["values"][E.RESID_ID][t], 0.0, places=9)
        self.assertIsNone(out["values"]["a"][11])

    def test_simple_method_is_weight_times_own_growth(self):
        p, idx, tot = _index_panel(method="simple")
        out = E.compute(p, "contribution", "yoy")
        ga = E.growth(idx["a"], 12)
        self.assertAlmostEqual(out["values"]["a"][20], 60.0 * ga[20] / 100, places=9)
        exact = E.compute(p, "contribution", "yoy", "exact")
        self.assertAlmostEqual(exact["values"][E.RESID_ID][20], 0.0, places=9)
        self.assertNotAlmostEqual(out["values"][E.RESID_ID][20], 0.0, places=6)

    def test_official_contributions_win_where_published(self):
        n = 26
        off = {"a": [None] * (n - 1) + [9.99]}
        p, _, _ = _index_panel(official=off)
        out = E.compute(p, "contribution", "yoy")
        self.assertEqual(out["values"]["a"][n - 1], 9.99)
        self.assertIsNotNone(out["values"]["a"][n - 2])
        self.assertNotEqual(out["values"]["a"][n - 2], 9.99)

    def test_other_dimensions(self):
        p, idx, tot = _index_panel()
        self.assertEqual(E.compute(p, "weight", "yoy")["values"]["a"][3], 60.0)
        self.assertEqual(E.compute(p, "level", "yoy")["total"], tot)
        self.assertAlmostEqual(E.compute(p, "growth", "mom")["values"]["b"][4], E.pct(idx["b"][4], idx["b"][3]))
        with self.assertRaises(ValueError):
            E.compute(p, "volume", "yoy")
        with self.assertRaises(ValueError):
            E.compute(p, "contribution", "qoq")

    def test_rates_family_mom_and_yoy(self):
        n = 14
        periods = E.period_range("2025-01-01", E.month_add("2025-01-01", n - 1), "M")
        p = {"family": "rates", "freq": "M", "periods": periods, "root": "0", "base_tr": "mom", "residual": True,
             "nodes": [{"id": "0", "parent": None}, {"id": "1", "parent": "0"}, {"id": "2", "parent": "0"}],
             "s": {"rate:mom": {"0": [0.5] * n, "1": [1.0] * n, "2": [0.0] * n},
                   "rate:yoy": {"0": [None] * 11 + [6.16778, 6.16778, 6.16778]},
                   "weight": {"1": [50.0] * n, "2": [50.0] * n}},
             "lags": {"mom": 1, "yoy": 12}}
        mom = E.compute(p, "contribution", "mom")
        self.assertAlmostEqual(mom["values"]["1"][0], 0.5)
        self.assertAlmostEqual(mom["values"]["_resid"][0], 0.0)
        yoy = E.compute(p, "contribution", "yoy")
        self.assertAlmostEqual(yoy["values"]["1"][11], (1.005 ** 12 - 1) * 100, places=4)
        self.assertEqual(yoy["values"]["2"][11], 0.0)
        self.assertIsNone(yoy["values"]["1"][10])
        with self.assertRaises(ValueError):
            E.compute(p, "level", "mom")

    def test_levels_family_change_and_growth(self):
        periods = E.period_range("2025-01-01", "2025-04-01", "M")
        p = {"family": "levels", "freq": "M", "periods": periods, "root": "T",
             "nodes": [{"id": "T", "parent": None}, {"id": "a", "parent": "T"}, {"id": "b", "parent": "T"}],
             "s": {"level": {"T": [100.0, 103, 104, 110], "a": [60.0, 62, 62, 65], "b": [40.0, 41, 42, 45]}},
             "tr": {"chg": [1, 1, "chg"], "mom": [1, 1, "pct"]}, "unit_level": "thous."}
        chg = E.compute(p, "contribution", "chg")
        self.assertEqual((chg["unit"], chg["values"]["a"][1], chg["total"][3]), ("thous.", 2.0, 6.0))
        mom = E.compute(p, "contribution", "mom")
        self.assertAlmostEqual(mom["values"]["a"][1] + mom["values"]["b"][1], mom["total"][1])
        self.assertNotIn(E.RESID_ID, mom["values"])
        with self.assertRaises(ValueError):
            E.compute(p, "contribution", "yoy")

    def test_share_family(self):
        periods = E.period_range("2024-01-01", "2025-04-01", "Q")
        n = len(periods)
        p = {"family": "share", "freq": "Q", "periods": periods, "root": "T", "residual": True,
             "nodes": [{"id": "T", "parent": None}, {"id": "a", "parent": "T"}, {"id": "b", "parent": "T"}],
             "s": {"nominal": {"T": [100.0] * n, "a": [30.0] * n, "b": [70.0] * n},
                   "rate:yoy": {"T": [None] * 4 + [2.0, 2.2], "a": [None] * 4 + [4.0, 1.0], "b": [None] * 4 + [1.0, 2.0]}},
             "lags": {"yoy": 4}}
        out = E.compute(p, "contribution", "yoy")
        self.assertAlmostEqual(out["values"]["a"][4], 1.2)
        self.assertAlmostEqual(out["values"]["b"][4], 0.7)
        self.assertAlmostEqual(out["values"][E.RESID_ID][4], 0.1)
        self.assertAlmostEqual(E.compute(p, "weight", "yoy")["values"]["a"][5], 30.0)

    def test_splice_takes_the_part_in_force(self):
        p1, _, _ = _index_panel()
        p2, _, _ = _index_panel()
        p2["regimes"] = [{"start": -10 ** 9, "w": {"a": 0.1, "b": 0.9}, "link_tot": 100.0, "link": {"a": 100.0, "b": 100.0}}]
        switch = p1["periods"][20]
        sp = {"family": "splice", "freq": "M", "periods": p1["periods"], "root": "T", "nodes": p1["nodes"],
              "parts": [{"from": p1["periods"][0], "panel": p1}, {"from": switch, "panel": p2}], "lags": {"yoy": 12}}
        out = E.compute(sp, "weight", "yoy")
        self.assertEqual(out["values"]["a"][19], 60.0)
        self.assertEqual(out["values"]["a"][20], 10.0)
        c = E.compute(sp, "contribution", "yoy")
        self.assertIn(E.RESID_ID, c["values"])


class TreeTests(unittest.TestCase):
    NODES = [{"id": "0", "parent": None}, {"id": "1", "parent": "0"}, {"id": "11", "parent": "1"},
             {"id": "12", "parent": "1"}, {"id": "2", "parent": "0"}, {"id": "111", "parent": "11"}]

    def test_children_subtree_depths(self):
        self.assertEqual(E.children_map(self.NODES), {"0": ["1", "2"], "1": ["11", "12"], "11": ["111"]})
        self.assertEqual([n["id"] for n in E.subtree(self.NODES, "1")], ["1", "11", "12", "111"])
        d = E.depths(E.subtree(self.NODES, "1"), "1")
        self.assertEqual((d["1"], d["11"], d["111"]), (0, 1, 2))
        self.assertIsNone(E.depths(self.NODES, "1")["2"])


if __name__ == "__main__":
    unittest.main()
