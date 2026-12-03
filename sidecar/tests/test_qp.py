"""ADMM QP solver (qp.py): textbook problems with known answers, constraint handling, a factor-model-sized problem."""

from _isolation import TMP as _TMP  # noqa: F401

import random
import time
import unittest

from personalbb_worker import qp


class QPTest(unittest.TestCase):
    def test_box_and_budget(self):
        # min ½ Σ x_i² − x_0 s.t. Σx = 1, 0 ≤ x ≤ 0.6  →  x0 = 0.6, the rest share 0.4 equally
        n = 5
        pb = qp.Problem(n)
        pb.p = [1.0] * n
        pb.q = [-1.0] + [0.0] * (n - 1)
        pb.row({i: 1.0 for i in range(n)}, 1.0, 1.0)
        for i in range(n):
            pb.row({i: 1.0}, 0.0, 0.6)
        r = qp.solve(pb)
        self.assertEqual(r["status"], "solved")
        self.assertAlmostEqual(r["x"][0], 0.6, delta=1e-4)
        for v in r["x"][1:]:
            self.assertAlmostEqual(v, 0.1, delta=1e-4)

    def test_min_variance_two_assets(self):
        # var 0.04 and 0.09, corr 0: weights ∝ 1/var → (0.6923, 0.3077)
        pb = qp.Problem(2)
        pb.block([0, 1], [[0.04, 0.0], [0.0, 0.09]], 2.0)
        pb.row({0: 1.0, 1: 1.0}, 1.0, 1.0)
        pb.row({0: 1.0}, 0.0, 1.0)
        pb.row({1: 1.0}, 0.0, 1.0)
        r = qp.solve(pb)
        self.assertAlmostEqual(r["x"][0], 0.09 / 0.13, delta=1e-4)

    def test_turnover_split_rows(self):
        # move toward x* = (1, 0, 0) from w0 = (1/3, 1/3, 1/3) with one-way turnover ≤ 20%
        n = 3
        w0 = [1 / 3] * 3
        pb = qp.Problem(2 * n)          # w, t
        for i in range(n):
            pb.p[i] = 1.0
        pb.q[0] = -1.0
        pb.row({i: 1.0 for i in range(n)}, 1.0, 1.0)
        for i in range(n):
            pb.row({i: 1.0}, 0.0, 1.0)
            pb.row({n + i: 1.0, i: -1.0}, -w0[i], qp.INF)
            pb.row({n + i: 1.0, i: 1.0}, w0[i], qp.INF)
        pb.row({n + i: 0.5 for i in range(n)}, -qp.INF, 0.2)
        r = qp.solve(pb)
        self.assertEqual(r["status"], "solved")
        x = r["x"][:n]
        self.assertAlmostEqual(sum(abs(a - b) for a, b in zip(x, w0)) / 2, 0.2, delta=1e-4)
        self.assertAlmostEqual(x[0], 1 / 3 + 0.2, delta=1e-3)

    def test_factor_sized_problem_is_fast(self):
        rnd = random.Random(5)
        n, K = 90, 27
        X = [[rnd.gauss(0, 1) for _ in range(K)] for _ in range(n)]
        G = [[rnd.gauss(0, 0.1) for _ in range(K)] for _ in range(K)]
        F = [[sum(G[i][k] * G[j][k] for k in range(K)) + (0.01 if i == j else 0.0) for j in range(K)] for i in range(K)]
        s2 = [0.02 + 0.05 * rnd.random() for _ in range(n)]
        wb = [1 / n] * n
        alpha = [rnd.gauss(0, 1) for _ in range(n)]
        lam = 500.0
        N = n + K + n
        pb = qp.Problem(N)
        for i in range(n):
            pb.p[i] = 2 * lam * s2[i]
            pb.q[i] = -alpha[i] * 0.01 - 2 * lam * s2[i] * wb[i]
        pb.block(list(range(n, n + K)), F, 2 * lam)
        pb.row({i: 1.0 for i in range(n)}, 1.0, 1.0)
        c = [sum(X[i][k] * wb[i] for i in range(n)) for k in range(K)]
        for k in range(K):
            e = {n + k: 1.0}
            e.update({i: -X[i][k] for i in range(n)})
            pb.row(e, -c[k], -c[k])
        for i in range(n):
            pb.row({i: 1.0}, 0.0, 0.05)
            pb.row({n + K + i: 1.0, i: -1.0}, -wb[i], qp.INF)
            pb.row({n + K + i: 1.0, i: 1.0}, wb[i], qp.INF)
        pb.row({n + K + i: 0.5 for i in range(n)}, -qp.INF, 0.3)
        t0 = time.time()
        r = qp.solve(pb)
        dt = time.time() - t0
        self.assertEqual(r["status"], "solved", r)
        x = r["x"]
        self.assertAlmostEqual(sum(x[:n]), 1.0, delta=1e-4)
        self.assertLessEqual(max(x[:n]), 0.05 + 1e-4)
        self.assertGreaterEqual(min(x[:n]), -1e-4)
        self.assertLessEqual(sum(abs(a - b) for a, b in zip(x[:n], wb)) / 2, 0.3 + 1e-3)
        self.assertLess(dt, 20.0)

    def test_frontier_sequence_converges_at_large_risk_aversion(self):
        # POPT's frontier: the same problem with the risk aversion swept over three orders of magnitude, from a
        # concentrated start (one name at 28%) with ±5% trade limits. Before the problem was equilibrated, the far end
        # (λ·P ≫ q) stopped at max_iter. Every point must converge, warm-started from the previous one, and the
        # active variance must not rise as λ grows.
        rnd = random.Random(11)
        n, K = 60, 20
        X = [[rnd.gauss(0, 1) for _ in range(K)] for _ in range(n)]
        G = [[rnd.gauss(0, 0.1) for _ in range(K)] for _ in range(K)]
        F = [[sum(G[i][k] * G[j][k] for k in range(K)) + (0.01 if i == j else 0.0) for j in range(K)] for i in range(K)]
        s2 = [0.02 + 0.05 * rnd.random() for _ in range(n)]
        wb = [1 / n] * n
        w0 = [0.28] + [0.72 / (n - 1)] * (n - 1)
        alpha = [rnd.gauss(0, 1) for _ in range(n)]
        c = [sum(X[i][k] * wb[i] for i in range(n)) for k in range(K)]

        def problem(lam):
            pb = qp.Problem(n + K)          # active weights a = w − wb and active factor exposures
            for i in range(n):
                pb.p[i] = 2 * lam * s2[i]
                pb.q[i] = -alpha[i] * 0.01
            pb.block(list(range(n, n + K)), F, 2 * lam)
            pb.row({i: 1.0 for i in range(n)}, 0.0, 0.0)
            for k in range(K):
                e = {n + k: 1.0}
                e.update({i: -X[i][k] for i in range(n)})
                pb.row(e, 0.0, 0.0)
            for i in range(n):              # long only and |trade| ≤ 5%
                pb.row({i: 1.0}, max(-wb[i], w0[i] - wb[i] - 0.05), w0[i] - wb[i] + 0.05)
            return pb

        def active_var(x):
            xf = x[n:]
            return sum(s2[i] * x[i] ** 2 for i in range(n)) + sum(xf[a] * F[a][b] * xf[b] for a in range(K) for b in range(K))

        warm, last = {}, None
        for lam in (0.5, 5.0, 50.0, 500.0, 5000.0, 25000.0):
            r = qp.solve(problem(lam), x0=warm.get("x"), y0=warm.get("y"), **({"rho": warm["rho"]} if warm else {}))
            self.assertEqual(r["status"], "solved", (lam, r["iter"], r["r_prim"], r["r_dual"]))
            v = active_var(r["x"])
            if last is not None:
                self.assertLessEqual(v, last * (1 + 1e-3) + 1e-9, lam)
            last, warm = v, r
        # the far end sits at the trade limits of the concentrated name
        self.assertAlmostEqual(r["x"][0], w0[0] - wb[0] - 0.05, delta=1e-4)


if __name__ == "__main__":
    unittest.main()
