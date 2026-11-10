"""PORTOPT additions: HRP, Black–Litterman, minimum semivariance, CVaR / CDaR cutting planes, discrete allocation."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import random
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import optimiser as O
from personalbb_worker import quantdata


def _cov_from(vols, corr):
    n = len(vols)
    return [[corr[i][j] * vols[i] * vols[j] for j in range(n)] for i in range(n)]


class HRPTest(unittest.TestCase):
    def test_diagonal_cov_is_inverse_variance(self):
        vols = [0.1, 0.2, 0.3, 0.15, 0.25]
        cov = [[vols[i] ** 2 if i == j else 0.0 for j in range(5)] for i in range(5)]
        w, _, _ = O.hrp(cov)
        ivp = [1 / v ** 2 for v in vols]
        for a, b in zip(w, ivp):
            self.assertAlmostEqual(a, b / sum(ivp), places=12)

    def test_block_diagonal(self):
        # block A = assets 0, 2 (ρ 0.9); block B = assets 1, 3 (ρ 0.5); no correlation across blocks
        vols = [0.1, 0.3, 0.2, 0.3]
        corr = [[1, 0, 0.9, 0], [0, 1, 0, 0.5], [0.9, 0, 1, 0], [0, 0.5, 0, 1]]
        cov = _cov_from(vols, corr)
        for method in ("single", "ward", "average", "complete"):
            w, order, merges = O.hrp(cov, method)
            self.assertEqual({frozenset(order[:2]), frozenset(order[2:])}, {frozenset({0, 2}), frozenset({1, 3})}, method)
            # within block A: inverse variance 1/0.01 : 1/0.04 = 0.8 : 0.2
            self.assertAlmostEqual(w[0] / (w[0] + w[2]), 0.8, places=12)
            self.assertAlmostEqual(w[1] / (w[1] + w[3]), 0.5, places=12)
            vA = O._cluster_var(cov, [0, 2])
            vB = O._cluster_var(cov, [1, 3])
            self.assertAlmostEqual(w[0] + w[2], 1 - vA / (vA + vB), places=12)
            self.assertAlmostEqual(sum(w), 1, places=12)
            self.assertEqual(len(merges), 3)

    def test_linkage_heights_and_ward(self):
        d = [[0, 1, 4, 5], [1, 0, 3, 6], [4, 3, 0, 2], [5, 6, 2, 0]]
        m = O.linkage(d, "single")
        self.assertEqual(m[0][:3], [0, 1, 1])
        self.assertEqual(m[1][:3], [2, 3, 2])
        self.assertEqual(m[2][:3], [4, 5, 3])
        ward = O.linkage(d, "ward")
        # Ward distance between {0,1} and {2,3} by Lance–Williams from the pair merges
        self.assertEqual(ward[2][:2], [4, 5])
        self.assertEqual(O.leaf_order(m, 4), [0, 1, 2, 3])


class BlackLittermanTest(unittest.TestCase):
    cov = _cov_from([0.2, 0.3, 0.25], [[1, 0.3, 0.2], [0.3, 1, 0.4], [0.2, 0.4, 1]])
    names = ["A", "B", "C"]

    def test_no_views_is_prior(self):
        w = [0.5, 0.3, 0.2]
        r = O.black_litterman(self.cov, w, 0.1, [], self.names)
        pi = [2.5 * x for x in O.mat_vec(self.cov, w)]
        for a, b in zip(r["post"], pi):
            self.assertAlmostEqual(a, b, places=14)

    def test_full_confidence_absolute_view_is_met(self):
        views, errs = O.parse_views("A=20@100", self.names)
        self.assertEqual(errs, [])
        r = O.black_litterman(self.cov, [1 / 3] * 3, 0.1, views, self.names)
        self.assertAlmostEqual(r["post"][0] + 0.1, 0.20, places=6)
        self.assertAlmostEqual(r["views"][0]["posterior"], 0.20, places=6)

    def test_relative_view_moves_spread_by_confidence(self):
        prior = O.black_litterman(self.cov, [1 / 3] * 3, 0.1, [], self.names)["post"]
        spread0 = prior[1] - prior[2]
        out = []
        for c in (10, 50, 90):
            v, _ = O.parse_views(f"B>C=5@{c}", self.names)
            p = O.black_litterman(self.cov, [1 / 3] * 3, 0.1, v, self.names)["post"]
            out.append(p[1] - p[2])
        self.assertTrue(spread0 < out[0] < out[1] < out[2] < 0.05)
        # Idzorek omega at 50 %: α = 1 ⇒ the view and the prior get equal weight in the 1-D case
        self.assertAlmostEqual(out[1], (spread0 + 0.05) / 2, places=10)

    def test_parse_views_errors(self):
        v, e = O.parse_views("A=10; ZZZ=5; B<C=2@40; A=x", self.names)
        self.assertEqual([x["kind"] for x in v], ["abs", "rel"])
        self.assertEqual((v[1]["a"], v[1]["b"], v[1]["conf"]), ("C", "B", 0.4))
        self.assertEqual(v[0]["conf"], 0.5)
        self.assertEqual(len(e), 2)


def _brute(F, lo, hi, step=0.0005):
    best = (math.inf, None)
    k = int(round(1 / step))
    for i in range(k + 1):
        w = [i * step, 1 - i * step]
        if all(l_ - 1e-12 <= x <= h_ + 1e-12 for x, l_, h_ in zip(w, lo, hi)):
            best = min(best, (F(w), w[0]))
    return best


class DownsideTest(unittest.TestCase):
    R = [[0.10, -0.05], [-0.10, 0.05], [0.02, 0.01], [0.00, -0.02], [-0.03, 0.04], [0.05, -0.06]]

    def test_cvar_cutting_plane_matches_brute_force(self):
        for beta in (0.5, 0.7):
            lo, hi = [0.0, 0.0], [1.0, 1.0]
            res = O.kelley(lambda w: O.cvar_cut(self.R, w, beta), lo, hi, -1.0, [[0.5, 0.5]])
            fb, _ = _brute(lambda w: O.cvar_cut(self.R, w, beta)[0], lo, hi)
            self.assertLessEqual(res["value"], fb + 1e-12)          # never worse than the grid
            self.assertGreater(res["value"], fb - 1e-4)               # grid step 0.0005 bounds the miss
            self.assertAlmostEqual(res["value"], O.cvar_cut(self.R, res["w"], beta)[0], places=12)
            self.assertLessEqual(res["gap"], 1e-8)
            self.assertAlmostEqual(sum(res["w"]), 1, places=10)
        # tiny case by hand: β = 0.5 on 4 scenarios = mean of the 2 worst losses
        cv, _ = O.cvar_cut([[0.1], [-0.2], [0.05], [-0.1]], [1.0], 0.5)
        self.assertAlmostEqual(cv, 0.15)
        # fractional tail: k = 1.5 → (0.2 + 0.5·0.1) / 1.5
        cv, _ = O.cvar_cut([[0.1], [-0.2], [0.05], [-0.1]], [1.0], 0.625)
        self.assertAlmostEqual(cv, (0.2 + 0.05) / 1.5)

    def test_cvar_with_cap(self):
        lo, hi = [0.0, 0.0], [0.6, 0.6]
        res = O.kelley(lambda w: O.cvar_cut(self.R, w, 0.5), lo, hi, -1.0, [[0.5, 0.5]])
        fb, _ = _brute(lambda w: O.cvar_cut(self.R, w, 0.5)[0], lo, hi)
        self.assertLessEqual(res["value"], fb + 1e-12)
        self.assertGreater(res["value"], fb - 1e-4)
        self.assertLessEqual(max(res["w"]), 0.6 + 1e-9)

    def test_cdar_matches_brute_force(self):
        C = O._cum(self.R)
        lo, hi = [0.0, 0.0], [1.0, 1.0]
        res = O.kelley(lambda w: O.cdar_cut(C, w, 0.5), lo, hi, 0.0, [[0.5, 0.5]])
        fb, _ = _brute(lambda w: O.cdar_cut(C, w, 0.5)[0], lo, hi)
        self.assertLessEqual(res["value"], fb + 1e-12)
        self.assertGreater(res["value"], fb - 1e-4)
        self.assertLessEqual(res["gap"], 1e-8)
        # drawdowns by hand for asset 1 alone: levels 0, .1, 0, .02, .02, -.01, .04 → dd 0,.1,.08,.08,.11,.06
        dd, _ = O.cdar_cut(C, [1.0, 0.0], 0.0)
        self.assertAlmostEqual(dd, (0 + 0.1 + 0.08 + 0.08 + 0.11 + 0.06) / 6)

    def test_min_semivariance_exact(self):
        rng = random.Random(3)
        R = [[rng.gauss(0.001, 0.01), rng.gauss(0.0005, 0.02)] for _ in range(300)]
        w, semi, ok = O.min_semivariance(R, [0.0, 0.0], [1.0, 1.0])
        self.assertTrue(ok)
        f = lambda v: sum(min(r[0] * v[0] + r[1] * v[1], 0.0) ** 2 for r in R) / len(R)
        fb, _ = _brute(f, [0.0, 0.0], [1.0, 1.0], 0.001)
        self.assertLessEqual(semi ** 2, fb + 1e-12)
        self.assertAlmostEqual(semi ** 2, f(w), places=15)


class DiscreteTest(unittest.TestCase):
    def test_greedy_lots(self):
        w = {"PETR4": 0.5, "VALE3": 0.3, "AAPL.US": 0.2}
        prices = {"PETR4": 38.0, "VALE3": 61.0, "AAPL.US": 1200.0}
        lots = {t: O.lot_size(t) for t in w}
        self.assertEqual(lots, {"PETR4": 100.0, "VALE3": 100.0, "AAPL.US": 1.0})
        a = O.discrete_allocation(w, prices, 30000, lots)
        rows = {r["ticker"]: r for r in a["rows"]}
        self.assertEqual(rows["PETR4"]["shares"] % 100, 0)
        self.assertEqual(rows["VALE3"]["shares"] % 100, 0)
        self.assertAlmostEqual(a["invested"] + a["leftover"], 30000)
        self.assertGreaterEqual(a["leftover"], 0)
        # nothing affordable that is below target remains
        for t, r in rows.items():
            if r["weight"] < w[t]:
                self.assertGreater(prices[t] * lots[t], a["leftover"] - 1e-9)
        self.assertEqual(O.lot_size("PETR4", frac=True), 1.0)


def _series(ticker, dates, rets, p0=10.0):
    tr, p = [p0], p0
    for r in rets:
        p *= 1 + r
        tr.append(p)
    return {"ticker": ticker, "kind": "br", "currency": "BRL", "dates": dates, "close": tr, "tr": tr, "divs": [],
            "sources": ["test"], "notes": []}


def _bdays(start, n):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


class HandlerTest(unittest.TestCase):
    def test_portopt_extras(self):
        rng = random.Random(21)
        dates = _bdays(date.today() - timedelta(days=700), 480)
        f = [rng.gauss(0, 0.01) for _ in dates[1:]]
        data = {f"T{i}3": _series(f"T{i}3", dates, [0.0004 + (0.5 + 0.2 * i) * x + rng.gauss(0, 0.012) for x in f])
                for i in range(5)}
        with mock.patch.object(quantdata, "load", return_value=(data, {}, [])), \
                mock.patch.object(quantdata, "cdi_annual_mean", return_value=0.10):
            r = O.h_portopt({"tickers": "T03,T13,T23,T33,T43", "window": "2Y", "max": "40", "linkage": "ward",
                             "views": "T03=25@70;T13>T23=4@50;ZZZ3=1", "cash": "50000", "frac": "1"})
            off = O.h_portopt({"tickers": "T03,T13,T23,T33,T43", "window": "2Y", "extra": "0"})
        m = {x["id"]: x for x in r["methods"]}
        for mid in ("HRP", "BL", "SEMIV", "CVAR", "CDAR"):
            self.assertAlmostEqual(sum(m[mid]["weights"].values()), 1, places=8, msg=mid)
            self.assertIn("cvar", m[mid])
        for mid in ("BL", "SEMIV", "CVAR", "CDAR"):
            self.assertLessEqual(max(m[mid]["weights"].values()), 0.40 + 1e-8, mid)
        self.assertLessEqual(m["CVAR"]["cvar"], min(x["cvar"] for x in r["methods"]) + 1e-9)
        self.assertLessEqual(m["CDAR"]["cdar"], min(x["cdar"] for x in r["methods"]) + 1e-9)
        self.assertLessEqual(m["SEMIV"]["semidev"], min(x["semidev"] for x in r["methods"]) + 1e-9)
        self.assertEqual(len(r["bl"]["views"]), 2)
        self.assertEqual(len(r["view_errors"]), 1)
        self.assertAlmostEqual(r["allocation"]["HRP"]["cash"], 50000)
        self.assertTrue(all(v == 1.0 for v in r["lots"].values()))
        self.assertEqual(r["hrp"]["linkage"], "ward")
        self.assertNotIn("allocation", off)
        self.assertEqual([x["id"] for x in off["methods"]], ["MINVAR", "MAXSHARPE", "RP", "EW"])


if __name__ == "__main__":
    unittest.main()
