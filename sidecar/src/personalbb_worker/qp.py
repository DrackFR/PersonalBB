"""Convex quadratic programs for POPT (optask.py), stdlib only: ADMM in the form of OSQP (Stellato et al., 2020).

    minimise ½ x'Px + q'x   subject to   lo ≤ A x ≤ hi        (lo = hi for equalities, ±inf for one-sided rows)

P = diag(p) + Σ_b coef_b · B_b on index blocks (B_b dense positive semidefinite, e.g. the factor covariance on the
exposure variables). Each iteration solves (P + σI + A'ρA) x = r. That matrix is a diagonal plus a low-rank part — rows
with one entry are diagonal; pairs of two-entry rows whose cross terms cancel (t − w, t + w with the same ρ, the
turnover split) are diagonal too; longer rows and the P blocks (through their Cholesky columns) are rank-one terms — so it
is solved with the Woodbury identity: an R×R LU (R = number of rank-one terms) instead of a dense N×N factorisation.
The problem is first equilibrated (Ruiz scaling of variables and rows, plus a cost factor, as OSQP does): without it a
large risk aversion (the far end of POPT's frontier) left the iteration at max_iter. ρ is adapted from the ratio of the
relative residuals (OSQP's rule), equality rows use 10³ρ, over-relaxation α = 1.6. Stops when the primal and dual
residuals, measured in the original units, are below eps_abs + eps_rel × scale, or after max_iter (status "max_iter").
"""

import math

from . import palinalg as la

INF = float("inf")


def lu_factor(A: list[list[float]]) -> tuple[list[list[float]], list[int]]:
    n = len(A)
    M = [row[:] for row in A]
    piv = list(range(n))
    for k in range(n):
        p = max(range(k, n), key=lambda i: abs(M[i][k]))
        if abs(M[p][k]) < 1e-300:
            raise ArithmeticError("matriz singular / singular matrix")
        if p != k:
            M[k], M[p] = M[p], M[k]
            piv[k], piv[p] = piv[p], piv[k]
        Mk = M[k]
        d = Mk[k]
        for i in range(k + 1, n):
            Mi = M[i]
            f = Mi[k] / d
            if f:
                Mi[k] = f
                for j in range(k + 1, n):
                    Mi[j] -= f * Mk[j]
            else:
                Mi[k] = 0.0
    return M, piv


def lu_solve(LU: tuple[list[list[float]], list[int]], b: list[float]) -> list[float]:
    M, piv = LU
    n = len(M)
    y = [b[piv[i]] for i in range(n)]
    for i in range(n):
        Mi = M[i]
        s = y[i]
        for k in range(i):
            s -= Mi[k] * y[k]
        y[i] = s
    for i in range(n - 1, -1, -1):
        Mi = M[i]
        s = y[i]
        for k in range(i + 1, n):
            s -= Mi[k] * y[k]
        y[i] = s / Mi[i]
    return y


class Problem:
    """Builder: variables by index; rows as sparse {col: coef} with bounds."""

    def __init__(self, n: int):
        self.n = n
        self.p = [0.0] * n
        self.q = [0.0] * n
        self.blocks: list[tuple[list[int], list[list[float]], float]] = []
        self.rows: list[dict[int, float]] = []
        self.lo: list[float] = []
        self.hi: list[float] = []

    def row(self, entries: dict[int, float], lo: float = -INF, hi: float = INF) -> int:
        e = {k: v for k, v in entries.items() if v}
        self.rows.append(e)
        self.lo.append(lo)
        self.hi.append(hi)
        return len(self.rows) - 1

    def block(self, idx: list[int], B: list[list[float]], coef: float = 1.0):
        if coef:
            self.blocks.append((idx, B, coef))

    def objective(self, x: list[float]) -> float:
        v = sum(0.5 * self.p[i] * x[i] * x[i] + self.q[i] * x[i] for i in range(self.n))
        for idx, B, c in self.blocks:
            xs = [x[i] for i in idx]
            v += 0.5 * c * la.quad(xs, B)
        return v


class _System:
    """(D + U diag(c) U') x = r by Woodbury; U columns sparse."""

    def __init__(self, D: list[float], cols: list[dict[int, float]], c: list[float]):
        self.D, self.cols = D, cols
        self.Dinv = [1.0 / d for d in D]
        R = len(cols)
        S = la.zeros(R)
        for a in range(R):
            ca = cols[a]
            S[a][a] = 1.0 / c[a]
            for b in range(a, R):
                cb = cols[b]
                small, big = (ca, cb) if len(ca) <= len(cb) else (cb, ca)
                s = sum(v * big[i] * self.Dinv[i] for i, v in small.items() if i in big)
                S[a][b] += s
                if b != a:
                    S[b][a] += s
        self.LU = lu_factor(S) if R else None

    def solve(self, r: list[float]) -> list[float]:
        v = [ri * di for ri, di in zip(r, self.Dinv)]
        if not self.cols:
            return v
        g = [sum(val * v[i] for i, val in col.items()) for col in self.cols]
        h = lu_solve(self.LU, g)
        for col, hk in zip(self.cols, h):
            if hk:
                for i, val in col.items():
                    v[i] -= self.Dinv[i] * val * hk
        return v


def equilibrate(pb: Problem, iters: int = 15) -> tuple[list[float], list[float]]:
    """Ruiz equilibration (OSQP's scaling): D (variables) and E (rows) such that every column of [P; A] and every row
    of A of the scaled problem has an ∞-norm near 1. P's blocks keep their shape (D_idx B D_idx)."""
    n, m = pb.n, len(pb.rows)
    D, E = [1.0] * n, [1.0] * m
    for _ in range(iters):
        cn = [abs(pb.p[j]) * D[j] * D[j] for j in range(n)]
        for idx, B, c in pb.blocks:
            for a, i in enumerate(idx):
                row = B[a]
                v = abs(c) * D[i] * max(abs(row[b]) * D[idx[b]] for b in range(len(idx)))
                if v > cn[i]:
                    cn[i] = v
        rn = [0.0] * m
        for r, e in enumerate(pb.rows):
            for j, a in e.items():
                v = abs(a) * E[r] * D[j]
                if v > cn[j]:
                    cn[j] = v
                if v > rn[r]:
                    rn[r] = v
        D = [d / math.sqrt(x) if x > 1e-8 else d for d, x in zip(D, cn)]
        E = [e / math.sqrt(x) if x > 1e-8 else e for e, x in zip(E, rn)]
    return D, E


def scaled(pb: Problem, D: list[float], E: list[float]) -> tuple[Problem, float]:
    """The problem in scaled variables x̄ = D⁻¹x, rows E·A, and a cost factor c (P̄ = c·DPD, q̄ = c·Dq) that brings the
    objective's mean column norm (or ‖q̄‖∞) to 1."""
    n = pb.n
    s = Problem(n)
    pd = [pb.p[j] * D[j] * D[j] for j in range(n)]
    blocks = [(idx, [[B[a][b] * D[idx[a]] * D[idx[b]] for b in range(len(idx))] for a in range(len(idx))], c)
              for idx, B, c in pb.blocks]
    qd = [pb.q[j] * D[j] for j in range(n)]
    cn = [abs(x) for x in pd]
    for idx, B, c in blocks:
        for a, i in enumerate(idx):
            cn[i] = max(cn[i], abs(c) * max(abs(v) for v in B[a]))
    cost = 1.0 / max(1e-6, sum(cn) / max(1, n), max((abs(x) for x in qd), default=0.0))
    cost = min(cost, 1e6)
    s.p = [cost * x for x in pd]
    s.blocks = [(idx, B, c * cost) for idx, B, c in blocks]
    s.q = [cost * x for x in qd]
    for r, e in enumerate(pb.rows):
        s.rows.append({j: a * E[r] * D[j] for j, a in e.items()})
        s.lo.append(pb.lo[r] * E[r] if pb.lo[r] > -INF else -INF)
        s.hi.append(pb.hi[r] * E[r] if pb.hi[r] < INF else INF)
    return s, cost


def solve(pb: Problem, x0: list[float] | None = None, eps_abs: float = 1e-6, eps_rel: float = 1e-5,
          max_iter: int = 15000, rho: float = 0.1, sigma: float = 1e-6, alpha: float = 1.6, scale: bool = True,
          y0: list[float] | None = None) -> dict:
    """ADMM on the equilibrated problem (scale=True, the default) with OSQP's unscaled termination: the residuals are
    measured in the original units, so the tolerances mean the same with or without scaling. x0 / y0 / rho warm-start
    a sequence of similar problems (POPT's frontier): pass the previous result's "x", "y" and "rho"."""
    if y0 is not None and len(y0) != len(pb.rows):
        y0 = None
    if scale and pb.n:
        D, E = equilibrate(pb)
        s, cost = scaled(pb, D, E)
        r = _admm(s, [a / d for a, d in zip(x0, D)] if x0 is not None else None, eps_abs, eps_rel, max_iter, rho, sigma,
                  alpha, D, E, cost, [cost * a / e for a, e in zip(y0, E)] if y0 is not None else None)
        r["x"] = [a * d for a, d in zip(r["x"], D)]
        r["y"] = [a * e / cost for a, e in zip(r["y"], E)]
        r["obj"] = pb.objective(r["x"])
        return r
    return _admm(pb, x0, eps_abs, eps_rel, max_iter, rho, sigma, alpha, y0=y0)


def _admm(pb: Problem, x0, eps_abs, eps_rel, max_iter, rho, sigma, alpha, Dv=None, Ev=None, cost: float = 1.0,
          y0=None) -> dict:
    n, m = pb.n, len(pb.rows)
    Dv = Dv or [1.0] * n
    Ev = Ev or [1.0] * m
    A, lo, hi = pb.rows, pb.lo, pb.hi
    eq = [lo[r] == hi[r] for r in range(m)]
    # P's dense blocks as rank-one columns (Cholesky)
    pcols, pc = [], []
    for idx, B, c in pb.blocks:
        L = la.cholesky(B, 1e-12 * max(1e-300, sum(B[i][i] for i in range(len(B))) / max(1, len(B))))
        for k in range(len(idx)):
            col = {idx[i]: L[i][k] for i in range(k, len(idx)) if L[i][k]}
            if col:
                pcols.append(col)
                pc.append(c)

    def system(rho_v: list[float]) -> _System:
        D = [pb.p[i] + sigma for i in range(n)]
        off: dict[tuple[int, int], float] = {}
        cols, cw = list(pcols), list(pc)
        for r, e in enumerate(A):
            rr = rho_v[r]
            items = list(e.items())
            if len(items) <= 2:
                for i, a in items:
                    D[i] += rr * a * a
            if len(items) == 2:
                (i, a), (j, b) = items
                key = (i, j) if i < j else (j, i)
                off[key] = off.get(key, 0.0) + rr * a * b
            elif len(items) > 2:
                cols.append(dict(items))
                cw.append(rr)
        for (i, j), v in off.items():
            if abs(v) > 1e-14 * (D[i] + D[j]):
                # v(e_i e_j' + e_j e_i') = v (e_i + e_j)(e_i + e_j)' − v (e_i e_i' + e_j e_j')
                cols.append({i: 1.0, j: 1.0})
                cw.append(v)
                D[i] -= v
                D[j] -= v
        return _System(D, cols, cw)

    def rho_vec(base):
        return [base * 1e3 if eq[r] else base for r in range(m)]

    def Ax(x):
        return [sum(a * x[i] for i, a in e.items()) for e in A]

    def ATy(y):
        out = [0.0] * n
        for e, yr in zip(A, y):
            if yr:
                for i, a in e.items():
                    out[i] += a * yr
        return out

    def Px(x):
        out = [pb.p[i] * x[i] for i in range(n)]
        for idx, B, c in pb.blocks:
            xs = [x[i] for i in idx]
            Bx = la.matvec(B, xs)
            for k, i in enumerate(idx):
                out[i] += c * Bx[k]
        return out

    clip = lambda v, a, b: a if v < a else b if v > b else v
    x = list(x0) if x0 is not None else [0.0] * n
    z = [clip(v, lo[r], hi[r]) for r, v in enumerate(Ax(x))]
    y = list(y0) if y0 is not None else [0.0] * m
    rv = rho_vec(rho)
    sysm = system(rv)
    status, it = "max_iter", 0
    r_prim = r_dual = INF
    for it in range(1, max_iter + 1):
        aty = ATy([rv[r] * z[r] - y[r] for r in range(m)])
        rhs = [sigma * x[i] - pb.q[i] + aty[i] for i in range(n)]
        xt = sysm.solve(rhs)
        zt = Ax(xt)
        x = [alpha * a + (1 - alpha) * b for a, b in zip(xt, x)]
        zr = [alpha * a + (1 - alpha) * b for a, b in zip(zt, z)]
        z_new = [clip(zr[r] + y[r] / rv[r], lo[r], hi[r]) for r in range(m)]
        y = [y[r] + rv[r] * (zr[r] - z_new[r]) for r in range(m)]
        z = z_new
        if it % 10 == 0 or it == max_iter:
            ax = Ax(x)
            px = Px(x)
            aty = ATy(y)
            # residuals in the original units: rows ÷ E, dual ÷ (c·D)
            r_prim = max((abs(a - b) / e for a, b, e in zip(ax, z, Ev)), default=0.0)
            r_dual = max((abs(a + b + c) / (cost * d) for a, b, c, d in zip(px, pb.q, aty, Dv)), default=0.0)
            sp = max(max((abs(a) / e for a, e in zip(ax, Ev)), default=0.0), max((abs(a) / e for a, e in zip(z, Ev)), default=0.0))
            sd = max(max((abs(a) / (cost * d) for a, d in zip(px, Dv)), default=0.0),
                     max((abs(a) / (cost * d) for a, d in zip(aty, Dv)), default=0.0),
                     max((abs(a) / (cost * d) for a, d in zip(pb.q, Dv)), default=0.0))
            if r_prim <= eps_abs + eps_rel * sp and r_dual <= eps_abs + eps_rel * sd:
                status = "solved"
                break
            if it % 50 == 0:
                # ρ from the residuals of the problem being iterated (the scaled one), as OSQP does
                rp_s = max((abs(a - b) for a, b in zip(ax, z)), default=0.0)
                rd_s = max((abs(a + b + c) for a, b, c in zip(px, pb.q, aty)), default=0.0)
                sp_s = max(max((abs(a) for a in ax), default=0.0), max((abs(a) for a in z), default=0.0))
                sd_s = max(max((abs(a) for a in px), default=0.0), max((abs(a) for a in aty), default=0.0),
                           max((abs(a) for a in pb.q), default=0.0))
                if not (sp_s > 0 and sd_s > 0 and rd_s > 0):
                    continue
                ratio = math.sqrt((rp_s / max(sp_s, 1e-12)) / max(rd_s / max(sd_s, 1e-12), 1e-30))
                if ratio > 5 or ratio < 0.2:
                    rho = min(1e6, max(1e-6, rho * ratio))
                    new = rho_vec(rho)
                    y = y  # duals are kept; z stays feasible
                    rv = new
                    sysm = system(rv)
    return {"x": x, "y": y, "status": status, "iter": it, "r_prim": r_prim, "r_dual": r_dual, "obj": pb.objective(x), "rho": rho}
