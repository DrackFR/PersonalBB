"""PORTOPT: QP solver vs closed forms and brute force, risk parity, Ledoit–Wolf, frontier and the handler (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import random
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import optimiser as O
from personalbb_worker import quantdata


def _project(v, lo, hi):
    """Euclidean projection onto {Σw = 1, lo ≤ w ≤ hi} (bisection on the shift)."""
    a, b = min(v) - max(hi) - 1, max(v) - min(lo) + 1
    for _ in range(60):
        t = (a + b) / 2
        if sum(min(max(x - t, l_), h_) for x, l_, h_ in zip(v, lo, hi)) > 1:
            a = t
        else:
            b = t
    t = (a + b) / 2
    return [min(max(x - t, l_), h_) for x, l_, h_ in zip(v, lo, hi)]


def _pg_minvar(cov, lo, hi, iters=1500):
    n = len(cov)
    w = [1 / n] * n
    step = 1 / (2 * max(sum(abs(x) for x in r) for r in cov))
    for _ in range(iters):
        g = O.mat_vec(cov, w)
        w = _project([wi - 2 * step * gi for wi, gi in zip(w, g)], lo, hi)
    return w


def _cols(rng, n, T=250, drift=0.0005):
    f = [[rng.gauss(0, 1) for _ in range(T)] for _ in range(2)]
    loads = [(rng.uniform(0.3, 1.5), rng.uniform(-1, 1), rng.uniform(0.5, 2)) for _ in range(n)]
    return [[0.01 * (a * f[0][t] + b * f[1][t] + c * rng.gauss(0, 1)) + rng.gauss(drift, 0.0003) for t in range(T)]
            for a, b, c in loads]


class SolverTest(unittest.TestCase):
    def test_two_asset_min_variance_closed_form(self):
        s1, s2, rho = 0.30, 0.20, 0.25
        c12 = rho * s1 * s2
        cov = [[s1 * s1, c12], [c12, s2 * s2]]
        w1 = (s2 * s2 - c12) / (s1 * s1 + s2 * s2 - 2 * c12)
        w = O.min_variance(cov, *O.bounds(2, 1.0))
        self.assertAlmostEqual(w[0], w1, places=9)
        self.assertAlmostEqual(w[1], 1 - w1, places=9)
        # A cap below the unconstrained answer binds exactly.
        w = O.min_variance(cov, *O.bounds(2, 0.6))
        self.assertAlmostEqual(w[1], 0.6, places=12)
        self.assertAlmostEqual(w[0], 0.4, places=12)

    def test_kkt_and_projected_gradient(self):
        rng = random.Random(7)
        for _ in range(12):
            n = rng.randint(2, 9)
            _, cov, _ = O.estimate(_cols(rng, n))
            mx = max(1 / n, rng.choice([0.25, 0.4, 1.0]))
            mn = rng.choice([0.0, 0.0, min(0.05, 1 / n)])
            lo, hi = O.bounds(n, mx, mn)
            w = O.min_variance(cov, lo, hi)
            ref = _pg_minvar(cov, lo, hi)
            self.assertAlmostEqual(sum(w), 1, places=10)
            self.assertTrue(all(l_ - 1e-12 <= x <= h_ + 1e-12 for x, l_, h_ in zip(w, lo, hi)))
            v, vr = O.dot(w, O.mat_vec(cov, w)), O.dot(ref, O.mat_vec(cov, ref))
            self.assertLessEqual(v, vr * (1 + 1e-7))
            # KKT: one multiplier λ with g_i = λ off the bounds, g_i ≥ λ at the floor, g_i ≤ λ at the cap.
            g = O.mat_vec(cov, w)
            inner = [g[i] for i in range(n) if lo[i] + 1e-9 < w[i] < hi[i] - 1e-9]
            lam = sum(inner) / len(inner) if inner else None
            if lam is not None:
                tol = 1e-9 * max(abs(x) for x in g)
                for i in range(n):
                    if lo[i] + 1e-9 < w[i] < hi[i] - 1e-9:
                        self.assertAlmostEqual(g[i], lam, delta=tol)
                    elif w[i] <= lo[i] + 1e-9:
                        self.assertGreaterEqual(g[i], lam - tol)
                    else:
                        self.assertLessEqual(g[i], lam + tol)

    def test_max_return_greedy_and_bounds(self):
        self.assertEqual(O.max_return([0.1, 0.3, 0.2], *O.bounds(3, 0.5)), [0.0, 0.5, 0.5])
        for x, y in zip(O.max_return([0.1, 0.3, 0.2], *O.bounds(3, 0.5, 0.1)), [0.1, 0.5, 0.4]):
            self.assertAlmostEqual(x, y, places=12)
        with self.assertRaises(ValueError):
            O.bounds(3, 0.30)          # 3 × 30% < 100%
        with self.assertRaises(ValueError):
            O.bounds(4, 0.5, 0.3)      # 4 × 30% > 100%

    def test_tangency_closed_form(self):
        # Long-only constraints not binding: w ∝ Σ⁻¹(μ − rf).
        mu, rf = [0.12, 0.10], 0.04
        cov = [[0.04, 0.006], [0.006, 0.0225]]
        inv = O.inverse(cov)
        z = O.mat_vec(inv, [m - rf for m in mu])
        tang = [x / sum(z) for x in z]
        w = O.max_sharpe(mu, cov, rf, *O.bounds(2, 1.0))
        self.assertAlmostEqual(w[0], tang[0], places=5)
        best = O.stats(tang, mu, cov, rf)["sharpe"]
        self.assertAlmostEqual(O.stats(w, mu, cov, rf)["sharpe"], best, places=9)

    def test_frontier_shape(self):
        rng = random.Random(3)
        mu, cov, _ = O.estimate(_cols(rng, 6, drift=0.0008))
        lo, hi = O.bounds(6, 0.4)
        front = O.frontier(mu, cov, lo, hi)
        self.assertEqual(len(front), O.N_FRONTIER)
        rets = [O.dot(mu, w) for _, w in front]
        vols = [math.sqrt(O.dot(w, O.mat_vec(cov, w))) for _, w in front]
        self.assertTrue(all(b > a for a, b in zip(rets, rets[1:])))
        self.assertTrue(all(b >= a - 1e-12 for a, b in zip(vols, vols[1:])))
        for (m, w) in front:
            self.assertAlmostEqual(O.dot(mu, w), m, places=9)
            self.assertAlmostEqual(sum(w), 1, places=10)
        self.assertAlmostEqual(rets[-1], O.dot(mu, O.max_return(mu, lo, hi)), places=9)


class RiskParityTest(unittest.TestCase):
    def test_equal_vol_cases(self):
        w = O.risk_parity([[0.04, 0, 0], [0, 0.04, 0], [0, 0, 0.04]])
        for x in w:
            self.assertAlmostEqual(x, 1 / 3, places=10)
        c = 0.5 * 0.04  # equal vols, constant correlation 0.5
        w = O.risk_parity([[0.04, c, c], [c, 0.04, c], [c, c, 0.04]])
        for x in w:
            self.assertAlmostEqual(x, 1 / 3, places=10)

    def test_diagonal_inverse_vol_and_equal_contributions(self):
        vols = [0.1, 0.2, 0.4]
        w = O.risk_parity([[v * v if i == j else 0 for j in range(3)] for i, v in enumerate(vols)])
        inv = [1 / v for v in vols]
        for x, y in zip(w, inv):
            self.assertAlmostEqual(x, y / sum(inv), places=9)
        rng = random.Random(11)
        _, cov, _ = O.estimate(_cols(rng, 7))
        rc = O.stats(O.risk_parity(cov), [0] * 7, cov, 0)["rc"]
        for x in rc:
            self.assertAlmostEqual(x, 1 / 7, places=8)


def _rp_before(cov, budgets=None, tol=1e-12):
    """risk_parity as it was before the convergence check (stopped silently after 20000 sweeps)."""
    n = len(cov)
    b = budgets or [1.0 / n] * n
    y = [1.0 / math.sqrt(cov[i][i]) for i in range(n)]
    for _ in range(20000):
        for i in range(n):
            s = sum(cov[i][j] * y[j] for j in range(n) if j != i)
            y[i] = (-s + math.sqrt(s * s + 4 * cov[i][i] * b[i])) / (2 * cov[i][i])
        sy = O.mat_vec(cov, y)
        if max(abs(y[i] * sy[i] - b[i]) for i in range(n)) < tol:
            break
    t = sum(y)
    return [x / t for x in y]


class RiskParityConvergenceTest(unittest.TestCase):
    """Non-convergence is an ArithmeticError (plain, so BTST/CIX fall back and PORTOPT/ERA omit RP), never silent."""

    def setUp(self):
        _, self.cov, _ = O.estimate(_cols(random.Random(11), 7))

    def test_converged_weights_unchanged(self):
        # Same fixed point as before; the per-sweep rescale changes the path, hence the last bits (1e-10, not 1e-12).
        rng = random.Random(29)
        for n in (2, 3, 7, 15, 30):
            _, cov, _ = O.estimate(_cols(rng, n))
            for a, b in zip(O.risk_parity(cov), _rp_before(cov)):
                self.assertAlmostEqual(a, b, delta=1e-10)
        budgets = [0.5, 0.3, 0.1, 0.05, 0.03, 0.01, 0.01]
        for a, b in zip(O.risk_parity(self.cov, budgets), _rp_before(self.cov, budgets)):
            self.assertAlmostEqual(a, b, delta=1e-10)

    def test_budgets_are_normalised(self):
        # Budgets not summing to 1 used to break the tolerance units (b = [1e-5, 2e-5] raised after 4 sweeps).
        for raw in ([1e-5, 2e-5], [1.0, 2.0], [100.0, 200.0]):
            w = O.risk_parity([[0.01, 0.002], [0.002, 0.04]], raw)
            ref = O.risk_parity([[0.01, 0.002], [0.002, 0.04]], [1 / 3, 2 / 3])
            for a, b in zip(w, ref):
                self.assertAlmostEqual(a, b, delta=1e-12)
        b7 = [5.0, 3.0, 1.0, 0.5, 0.3, 0.1, 0.1]
        for a, b in zip(O.risk_parity(self.cov, b7), O.risk_parity(self.cov, [x / sum(b7) for x in b7])):
            self.assertAlmostEqual(a, b, delta=1e-12)
        for bad in ([0.0, 0.0], [1.0, -0.5]):
            with self.assertRaises(ValueError):
                O.risk_parity([[0.01, 0.002], [0.002, 0.04]], bad)

    def test_near_singular_but_well_posed(self):
        # Two assets: risk parity = inverse vol for any ρ > −1. Near ρ = −1 the sweeps used to crawl along the scale
        # direction for > 20 000 sweeps; the per-sweep rescale converges in a handful.
        s1, s2 = 0.1, 0.2
        for gap in (1e-4, 1e-6):
            c = (gap - 1) * s1 * s2
            w = O.risk_parity([[s1 * s1, c], [c, s2 * s2]])
            self.assertAlmostEqual(w[0], 2 / 3, delta=1e-9)
            self.assertAlmostEqual(w[1], 1 / 3, delta=1e-9)
        # n = 50 equicorrelated just above the PSD limit −1/49: equal vols ⇒ equal weights.
        n, rho = 50, -1 / 49 + 1e-6
        w = O.risk_parity([[0.04 if i == j else rho * 0.04 for j in range(n)] for i in range(n)])
        for x in w:
            self.assertAlmostEqual(x, 1 / n, delta=1e-9)
        # three assets, one near-opposite pair
        v, r = [0.1, 0.2, 0.15], [[1, -0.9999, 0.3], [-0.9999, 1, -0.3], [0.3, -0.3, 1]]
        cov = [[r[i][j] * v[i] * v[j] for j in range(3)] for i in range(3)]
        rc = O.stats(O.risk_parity(cov), [0] * 3, cov, 0)["rc"]
        for x in rc:
            self.assertAlmostEqual(x, 1 / 3, delta=1e-8)

    def test_sweeps_exhausted_raises_plain_arithmetic_error(self):
        with mock.patch.object(O, "RP_MAX_ITER", 1), self.assertRaises(ArithmeticError) as cm:
            O.risk_parity(self.cov)
        self.assertIs(type(cm.exception), ArithmeticError)
        self.assertIn("paridade de risco não convergiu (1 iterações", str(cm.exception))
        self.assertIn("risk parity did not converge", str(cm.exception))

    def test_non_finite_input_raises(self):
        nan = float("nan")
        with self.assertRaises(ArithmeticError) as cm:
            O.risk_parity([[0.04, nan, 0.0], [nan, 0.09, 0.0], [0.0, 0.0, 0.01]])
        self.assertIs(type(cm.exception), ArithmeticError)

    def test_criterion_is_the_risk_spread_not_the_cap(self):
        # An unreachable sweep tolerance with few sweeps: the loop runs out, but the risk shares are equal to well within
        # RP_ACCEPT, so the result stands (the float floor of the residual is not a failure).
        with mock.patch.object(O, "RP_MAX_ITER", 60):
            w = O.risk_parity(self.cov, tol=1e-30)
        rc = O.stats(w, [0] * 7, self.cov, 0)["rc"]
        self.assertLess(max(abs(x - 1 / 7) for x in rc), O.RP_ACCEPT)
        for a, b in zip(w, _rp_before(self.cov)):
            self.assertAlmostEqual(a, b, delta=1e-10)


class LedoitWolfTest(unittest.TestCase):
    def test_matches_paper_formula(self):
        rng = random.Random(5)
        cols = _cols(rng, 4, T=40)
        shrunk, delta = O.ledoit_wolf(cols)
        p, n = 4, 40
        xs = [[x - sum(c) / n for x in c] for c in cols]
        S = [[sum(xs[i][k] * xs[j][k] for k in range(n)) / n for j in range(p)] for i in range(p)]
        mu = sum(S[i][i] for i in range(p)) / p
        d2 = sum((S[i][j] - (mu if i == j else 0)) ** 2 for i in range(p) for j in range(p)) / p
        b2bar = sum(sum((xs[i][k] * xs[j][k] - S[i][j]) ** 2 for i in range(p) for j in range(p)) for k in range(n)) / (n * n * p)
        ref = min(b2bar, d2) / d2
        self.assertAlmostEqual(delta, ref, places=12)
        self.assertTrue(0 < delta < 1)
        self.assertAlmostEqual(shrunk[0][1], (1 - ref) * S[0][1], places=14)
        self.assertAlmostEqual(shrunk[2][2], ref * mu + (1 - ref) * S[2][2], places=14)

    def test_shrinks_more_with_fewer_observations(self):
        rng = random.Random(9)
        many = _cols(rng, 10, T=1000)
        few = [c[:30] for c in many]
        self.assertGreater(O.ledoit_wolf(few)[1], O.ledoit_wolf(many)[1])


def _series(ticker, dates, rets, p0=10.0):
    tr, p = [p0], p0
    for r in rets:
        p *= 1 + r
        tr.append(p)
    return {"ticker": ticker, "kind": "br", "currency": "BRL", "dates": dates, "close": tr, "tr": tr, "divs": [],
            "sources": ["test"], "notes": []}


def _bdays(start: date, n: int) -> list[str]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


class HandlerTest(unittest.TestCase):
    def test_portopt_from_tickers(self):
        rng = random.Random(21)
        dates = _bdays(date.today() - timedelta(days=700), 480)
        cols = _cols(rng, 5, T=len(dates) - 1)
        data = {f"T{i}3": _series(f"T{i}3", dates, c) for i, c in enumerate(cols)}
        data["NEW3"] = _series("NEW3", dates[-50:], cols[0][-49:])           # short history: excluded
        with mock.patch.object(quantdata, "load", return_value=(data, {"BAD3": "sem histórico"}, [])), \
                mock.patch.object(quantdata, "cdi_annual_mean", return_value=0.10):
            r = O.h_portopt({"tickers": "T03,T13,T23,T33,T43,NEW3,BAD3", "window": "2Y", "max": "35", "cov": "LW"})
        self.assertEqual(r["tickers"], ["T03", "T13", "T23", "T33", "T43"])
        self.assertIn("NEW3", r["excluded"])
        self.assertIn("BAD3", r["excluded"])
        self.assertIsNotNone(r["shrinkage"])
        self.assertEqual(len(r["frontier"]), O.N_FRONTIER)
        m = {x["id"]: x for x in r["methods"]}
        for mid in ("MINVAR", "MAXSHARPE", "EW"):
            self.assertAlmostEqual(sum(m[mid]["weights"].values()), 1, places=9)
            self.assertLessEqual(max(m[mid]["weights"].values()), 0.35 + 1e-9)
            self.assertAlmostEqual(sum(m[mid]["rc"].values()), 1, places=9)
        self.assertLessEqual(m["MINVAR"]["vol"], m["EW"]["vol"] + 1e-12)
        self.assertGreaterEqual(m["MAXSHARPE"]["sharpe"], max(p["sharpe"] for p in r["frontier"]) - 1e-9)
        self.assertEqual(r["rf"], 0.10)

    def test_cap_raised_for_few_assets_and_ledger_default(self):
        rng = random.Random(4)
        dates = _bdays(date.today() - timedelta(days=500), 300)
        cols = _cols(rng, 3, T=len(dates) - 1)
        data = {t: _series(t, dates, c) for t, c in zip(("AAA3", "BBB4", "CCC3"), cols)}
        hold = {"weights": {"AAA3": 0.5, "BBB4": 0.3, "CCC3": 0.2}, "values": {}, "excluded": ["EUR1"], "errors": {}}
        with mock.patch.object(quantdata, "ledger_weights", return_value=hold), \
                mock.patch.object(quantdata, "load", return_value=(data, {}, [])), \
                mock.patch.object(quantdata, "cdi_annual_mean", return_value=0.1):
            r = O.h_portopt({"window": "1Y"})
        self.assertEqual(r["source"], "ledger")
        self.assertAlmostEqual(r["max_weight_effective"], 1 / 3)
        cur = next(x for x in r["methods"] if x["id"] == "CURRENT")
        self.assertAlmostEqual(cur["weights"]["AAA3"], 0.5)
        self.assertIn("EUR1", r["excluded"])
        with mock.patch.object(quantdata, "ledger_weights", return_value={"weights": {}, "excluded": []}):
            self.assertTrue(O.h_portopt({})["empty"])

    def test_risk_parity_not_converging_is_left_out_with_the_reason(self):
        rng = random.Random(21)
        dates = _bdays(date.today() - timedelta(days=700), 480)
        cols = _cols(rng, 5, T=len(dates) - 1)
        data = {f"T{i}3": _series(f"T{i}3", dates, c) for i, c in enumerate(cols)}
        q = {"tickers": ",".join(data), "window": "2Y", "max": "35"}

        def run(cap=O.RP_MAX_ITER):
            with mock.patch.object(quantdata, "load", return_value=(data, {}, [])), \
                    mock.patch.object(quantdata, "cdi_annual_mean", return_value=0.10), \
                    mock.patch.object(O, "RP_MAX_ITER", cap):
                return O.h_portopt(q)
        ok, bad = run(), run(cap=1)
        self.assertIsNone(ok["rp_error"])
        self.assertIn("RP", [m["id"] for m in ok["methods"]])
        self.assertNotIn("RP", [m["id"] for m in bad["methods"]])          # no stand-in under the RP name
        self.assertNotIn("RP", bad["allocation"])
        self.assertIn("risk parity did not converge", bad["rp_error"])
        self.assertTrue(any(n.startswith("paridade de risco omitida: paridade de risco não convergiu") for n in bad["notes"]))
        # every other method is untouched
        strip = lambda r: [m for m in r["methods"] if m["id"] != "RP"]
        self.assertEqual(strip(ok), bad["methods"])
        # a subclass is a bug, not a solver outcome: it surfaces
        with mock.patch.object(O, "risk_parity", side_effect=ZeroDivisionError("bug")):
            with self.assertRaises(ZeroDivisionError):
                run()


if __name__ == "__main__":
    unittest.main()
