"""Small dense linear algebra for the portfolio analytics suite (riskmodel.py, tev.py, optask.py), stdlib only.

Matrices are lists of rows. Sizes stay small (factor models of ~30 factors, optimisation problems of ~250 variables),
so plain Python is fast enough; every routine is exact up to floating point and has no third-party dependency.
"""

import math


def zeros(n: int, m: int | None = None) -> list[list[float]]:
    return [[0.0] * (n if m is None else m) for _ in range(n)]


def eye(n: int, d: float = 1.0) -> list[list[float]]:
    out = zeros(n)
    for i in range(n):
        out[i][i] = d
    return out


def matvec(A: list[list[float]], x: list[float]) -> list[float]:
    return [sum(a * b for a, b in zip(row, x)) for row in A]


def tmatvec(A: list[list[float]], x: list[float]) -> list[float]:
    """A' x."""
    m = len(A[0]) if A else 0
    out = [0.0] * m
    for row, xi in zip(A, x):
        if xi:
            for j, a in enumerate(row):
                if a:
                    out[j] += a * xi
    return out


def dot(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def quad(x: list[float], A: list[list[float]], y: list[float] | None = None) -> float:
    """x' A y (y = x by default)."""
    return dot(x, matvec(A, x if y is None else y))


def cholesky(A: list[list[float]], jitter: float = 0.0) -> list[list[float]]:
    """Lower-triangular L with L L' = A (+ jitter·I). Raises ArithmeticError when A is not positive definite."""
    n = len(A)
    L = zeros(n)
    for i in range(n):
        Li = L[i]
        for j in range(i + 1):
            Lj = L[j]
            s = A[i][j] - sum(Li[k] * Lj[k] for k in range(j))
            if i == j:
                s += jitter
                if s <= 0.0:
                    raise ArithmeticError("matriz não é positiva definida / matrix is not positive definite")
                Li[i] = math.sqrt(s)
            else:
                Li[j] = s / Lj[j]
    return L


def chol_solve(L: list[list[float]], b: list[float]) -> list[float]:
    """Solves L L' x = b."""
    n = len(L)
    y = [0.0] * n
    for i in range(n):
        Li = L[i]
        y[i] = (b[i] - sum(Li[k] * y[k] for k in range(i))) / Li[i]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        x[i] = (y[i] - sum(L[k][i] * x[k] for k in range(i + 1, n))) / L[i][i]
    return x


def solve_spd(A: list[list[float]], b: list[float], ridge: float = 1e-12) -> list[float]:
    """Solution of A x = b for a symmetric positive (semi)definite A, with a relative ridge for near-singular systems."""
    n = len(A)
    scale = max(1e-300, sum(A[i][i] for i in range(n)) / max(1, n))
    for k in range(6):
        try:
            return chol_solve(cholesky(A, ridge * scale * (100 ** k)), b)
        except ArithmeticError:
            continue
    raise ArithmeticError("sistema singular / singular system")


def inverse_spd(A: list[list[float]]) -> list[list[float]]:
    n = len(A)
    L = cholesky(A, 1e-12 * max(1e-300, sum(A[i][i] for i in range(n)) / max(1, n)))
    cols = [chol_solve(L, [1.0 if i == j else 0.0 for i in range(n)]) for j in range(n)]
    return [[cols[j][i] for j in range(n)] for i in range(n)]


def sym_sub(A: list[list[float]], idx: list[int], jdx: list[int] | None = None) -> list[list[float]]:
    jdx = idx if jdx is None else jdx
    return [[A[i][j] for j in jdx] for i in idx]


def ewma_weights(n: int, half_life: float) -> list[float]:
    """Weights of n observations (oldest first) with the given half-life, normalised to sum 1."""
    lam = 0.5 ** (1.0 / half_life)
    w = [lam ** (n - 1 - i) for i in range(n)]
    s = sum(w)
    return [x / s for x in w]


def ewma_cov(rows: list[list[float]], half_life: float) -> list[list[float]]:
    """Zero-mean EWMA covariance of observation rows (oldest first): Σ_t w_t r_t r_t'."""
    if not rows:
        return []
    k = len(rows[0])
    w = ewma_weights(len(rows), half_life)
    out = zeros(k)
    for wt, r in zip(w, rows):
        for i in range(k):
            ri = r[i] * wt
            if ri:
                oi = out[i]
                for j in range(i + 1):
                    oi[j] += ri * r[j]
    for i in range(k):
        for j in range(i):
            out[j][i] = out[i][j]
    return out
