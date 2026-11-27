"""Portfolio optimisation (PORTOPT): minimum variance, maximum Sharpe, risk parity and equal weight over a ticker
list (default: the current LEDGER holdings), long-only with a cap (and an optional floor) per asset.

Inputs: daily total-return series (quantdata.series: proceeds reinvested at the ex-date close, USD assets in BRL at
PTAX) on the dates every asset traded inside the window. μ = mean daily simple return × 252 (arithmetic); Σ = daily
covariance × 252, either the sample covariance (n − 1) or Ledoit–Wolf (2004) shrinkage toward a scaled identity
(closed form, the shrinkage intensity δ is reported). Risk-free = CDI (BCB SGS 12, % a.d.): mean daily rate over the
same dates × 252, the same convention as μ.

Solvers (stdlib, exact up to rounding for n ≤ 40):
  - quadratic programme  min ½w'Qw − c'w  s.t. Aw = b, lo ≤ w ≤ hi  by a primal active-set method (Nocedal & Wright,
    algorithm 16.3) from a feasible start — minimum variance (Σw = 1) and every frontier point (Σw = 1, μ'w = m);
  - maximum return: greedy fill of the highest μ (a linear programme over a capped simplex);
  - efficient frontier: 20 target returns evenly spaced from the minimum-variance return to the maximum return;
  - maximum Sharpe: best frontier point, refined by golden-section search on the target return between its
    neighbours (the Sharpe ratio is quasi-concave along the efficient frontier);
  - risk parity (equal risk contribution): Spinu's convex problem min ½y'Σy − Σ b_i ln y_i by cyclical coordinate
    descent (Griveau-Billion, Richard & Roncalli 2013), w = y / Σy. Long-only; the cap is not imposed (it would break
    the equal contributions) — a breach is reported. Converged = every Euler risk share within RP_ACCEPT of its
    budget; otherwise ArithmeticError, and PORTOPT leaves the RP row out with rp_error and a note (no stand-in).
Risk contributions are the Euler split of σ_p: w_i (Σw)_i / w'Σw (they add up to 100%).
Caveats: historical μ is a noisy estimate of expected return and maximum-Sharpe weights are very sensitive to it;
past covariance is not future covariance; no transaction costs or taxes.
"""

import math
from datetime import date

PER_YEAR = 252
MAX_ASSETS = 40
MIN_OBS = 120          # common daily returns needed in the window
WINDOWS = {"1Y": 365, "2Y": 730, "3Y": 1095, "5Y": 1826}
N_FRONTIER = 20
METHODS = [  # (id, pt, en)
    ("MINVAR", "Mínima variância", "Minimum variance"),
    ("MAXSHARPE", "Máximo Sharpe", "Maximum Sharpe"),
    ("RP", "Paridade de risco", "Risk parity"),
    ("EW", "Pesos iguais", "Equal weight"),
]


# ---------------------------------------------------------------- linear algebra

# Rust twin: sidecar/native/src/atlas.rs (atlas_ols) follows this function operation for operation; change both together
# (test_native_atlas compares them exactly).
def solve(M: list[list[float]], rhs: list[float], tol: float = 1e-14) -> list[float] | None:
    """Gaussian elimination with partial pivoting; None when the matrix is (numerically) singular."""
    n = len(rhs)
    a = [row[:] + [rhs[i]] for i, row in enumerate(M)]
    scale = max((abs(x) for row in M for x in row), default=0.0) or 1.0
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(a[r][col]))
        if abs(a[piv][col]) <= tol * scale:
            return None
        a[col], a[piv] = a[piv], a[col]
        p = a[col][col]
        for r in range(col + 1, n):
            f = a[r][col] / p
            if f:
                ar, ac = a[r], a[col]
                for k in range(col, n + 1):
                    ar[k] -= f * ac[k]
    x = [0.0] * n
    for r in range(n - 1, -1, -1):
        x[r] = (a[r][n] - sum(a[r][k] * x[k] for k in range(r + 1, n))) / a[r][r]
    return x


def mat_vec(M: list[list[float]], v: list[float]) -> list[float]:
    return [sum(a * b for a, b in zip(row, v)) for row in M]


def dot(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


# Rust twin: sidecar/native/src/atlas.rs (atlas_ols) follows this function operation for operation; change both together
# (test_native_atlas compares them exactly).
def inverse(M: list[list[float]]) -> list[list[float]] | None:
    n = len(M)
    cols = []
    for j in range(n):
        x = solve(M, [1.0 if i == j else 0.0 for i in range(n)])
        if x is None:
            return None
        cols.append(x)
    return [[cols[j][i] for j in range(n)] for i in range(n)]


# ---------------------------------------------------------------- covariance

def mean_cov(cols: list[list[float]]) -> tuple[list[float], list[list[float]]]:
    """Means and sample covariance (n − 1) of equally long return columns."""
    n = len(cols[0])
    mu = [sum(c) / n for c in cols]
    xs = [[x - m for x in c] for c, m in zip(cols, mu)]
    p = len(cols)
    cov = [[0.0] * p for _ in range(p)]
    for i in range(p):
        for j in range(i, p):
            cov[i][j] = cov[j][i] = dot(xs[i], xs[j]) / (n - 1)
    return mu, cov


def ledoit_wolf(cols: list[list[float]]) -> tuple[list[list[float]], float]:
    """Ledoit & Wolf (2004) shrinkage of the covariance toward μ·I, μ = tr(S)/p, on demeaned returns.

    S = X'X / n (maximum likelihood), d² = ‖S − μI‖² / p, b̄² = Σ_k ‖x_k x_k' − S‖² / (n² p), b² = min(b̄², d²),
    δ = b² / d²; returns (δ μ I + (1 − δ) S, δ). ‖·‖ is the Frobenius norm. Uses ‖x_k x_k' − S‖² summed over k
    = Σ_k (x_k'x_k)² − n ‖S‖² (since S is the mean of x_k x_k')."""
    p, n = len(cols), len(cols[0])
    xs = [[x - sum(c) / n for x in c] for c in cols]
    S = [[0.0] * p for _ in range(p)]
    for i in range(p):
        for j in range(i, p):
            S[i][j] = S[j][i] = dot(xs[i], xs[j]) / n
    mu = sum(S[i][i] for i in range(p)) / p
    s2 = sum(x * x for row in S for x in row)
    d2 = (s2 - 2 * mu * mu * p + p * mu * mu) / p          # ‖S − μI‖² / p  (tr S = pμ)
    sq = [sum(xs[i][k] ** 2 for i in range(p)) for k in range(n)]
    b2bar = (sum(v * v for v in sq) - n * s2) / (n * n * p)
    b2 = min(max(b2bar, 0.0), d2)
    delta = b2 / d2 if d2 > 0 else 0.0
    shrunk = [[delta * mu * (i == j) + (1 - delta) * S[i][j] for j in range(p)] for i in range(p)]
    return shrunk, delta


# ---------------------------------------------------------------- solvers

def qp(Q: list[list[float]], c: list[float], A: list[list[float]], b: list[float], lo: list[float], hi: list[float],
       w0: list[float], tol: float = 1e-11) -> list[float]:
    """min ½w'Qw − c'w  s.t. Aw = b, lo ≤ w ≤ hi — primal active set from a feasible w0 (Q positive semi-definite,
    positive definite on the null space of the active constraints; rows of A independent)."""
    n, k = len(c), len(A)
    w = list(w0)
    work: dict[int, str] = {}                       # bounds held active: i -> "lo" | "hi"
    for _ in range(30 * n + 200):
        g = [gi - ci for gi, ci in zip(mat_vec(Q, w), c)]
        free = [i for i in range(n) if i not in work]
        m = len(free)
        M = [[0.0] * (m + k) for _ in range(m + k)]
        for a, i in enumerate(free):
            row = M[a]
            for bb, j in enumerate(free):
                row[bb] = Q[i][j]
            for r in range(k):
                row[m + r] = -A[r][i]
                M[m + r][a] = A[r][i]
        sol = solve(M, [-g[i] for i in free] + [0.0] * k)
        if sol is None:                             # degenerate: no move inside the working set
            step, nu = [0.0] * m, _least_squares_nu(A, g, free)
        else:
            step, nu = sol[:m], sol[m:]
        if max((abs(x) for x in step), default=0.0) <= tol:
            gscale = 1e-12 * (1 + max(abs(x) for x in g))
            worst, drop = -gscale, None
            for i, side in sorted(work.items()):
                lam = g[i] - sum(A[r][i] * nu[r] for r in range(k))
                mult = lam if side == "lo" else -lam
                if mult < worst:
                    worst, drop = mult, i
            if drop is None:
                return [min(max(x, l_), h_) for x, l_, h_ in zip(w, lo, hi)]
            del work[drop]
            continue
        alpha, block = 1.0, None
        for a, i in enumerate(free):
            p = step[a]
            if p < -1e-15:
                s = (lo[i] - w[i]) / p
            elif p > 1e-15:
                s = (hi[i] - w[i]) / p
            else:
                continue
            if s < alpha:
                alpha, block = max(s, 0.0), (i, "lo" if p < 0 else "hi")
        for a, i in enumerate(free):
            w[i] += alpha * step[a]
        if block:
            i, side = block
            w[i] = lo[i] if side == "lo" else hi[i]
            work[i] = side
    raise ArithmeticError("otimizador não convergiu / optimizer did not converge")


def _least_squares_nu(A: list[list[float]], g: list[float], free: list[int]) -> list[float]:
    """Equality multipliers that best fit g on the free set (ridge-regularised normal equations)."""
    k = len(A)
    N = [[sum(A[r][i] * A[s][i] for i in free) + (1e-12 if r == s else 0.0) for s in range(k)] for r in range(k)]
    return solve(N, [sum(A[r][i] * g[i] for i in free) for r in range(k)]) or [0.0] * k


def bounds(n: int, max_w: float, min_w: float = 0.0) -> tuple[list[float], list[float]]:
    if n < 1:
        raise ValueError("nenhum ativo / no assets")
    if not 0 <= min_w <= max_w <= 1:
        raise ValueError("pesos: 0 ≤ mínimo ≤ máximo ≤ 100% / weights: 0 ≤ minimum ≤ maximum ≤ 100%")
    if n * max_w < 1 - 1e-12 or n * min_w > 1 + 1e-12:
        raise ValueError(f"inviável: {n} ativos com peso entre {min_w:.0%} e {max_w:.0%} não somam 100% / infeasible: {n} assets with weight between {min_w:.0%} and {max_w:.0%} do not add up to 100%")
    return [min_w] * n, [max_w] * n


def _ridge(cov: list[list[float]]) -> list[list[float]]:
    eps = 1e-12 * (sum(cov[i][i] for i in range(len(cov))) / len(cov) or 1.0)
    return [[x + (eps if i == j else 0.0) for j, x in enumerate(row)] for i, row in enumerate(cov)]


def min_variance(cov: list[list[float]], lo: list[float], hi: list[float]) -> list[float]:
    n = len(cov)
    return qp(_ridge(cov), [0.0] * n, [[1.0] * n], [1.0], lo, hi, [1.0 / n] * n)


def max_return(mu: list[float], lo: list[float], hi: list[float]) -> list[float]:
    """Highest μ'w on {Σw = 1, lo ≤ w ≤ hi}: start at the floors, fill the best assets up to their caps."""
    w = list(lo)
    left = 1.0 - sum(w)
    for i in sorted(range(len(mu)), key=lambda i: (-mu[i], i)):
        add = min(hi[i] - w[i], left)
        w[i] += add
        left -= add
        if left <= 1e-15:
            break
    return w


def target_return(cov: list[list[float]], mu: list[float], m: float, lo: list[float], hi: list[float],
                  start: list[float]) -> list[float]:
    """Minimum variance with μ'w = m (start: any feasible point with that return)."""
    n = len(cov)
    if max(mu) - min(mu) < 1e-12:
        return min_variance(cov, lo, hi)
    return qp(_ridge(cov), [0.0] * n, [[1.0] * n, list(mu)], [1.0, m], lo, hi, start)


RP_MAX_ITER = 20000     # coordinate sweeps (typical inputs: < 20; ill-conditioned ones a few hundred — see risk_parity)
RP_ACCEPT = 1e-9        # largest |risk share − budget share| accepted as converged when the sweeps run out


def risk_parity(cov: list[list[float]], budgets: list[float] | None = None, tol: float = 1e-12) -> list[float]:
    """Equal (or budgeted) risk contributions, long-only, fully invested.

    Cyclic coordinate descent on y_i (Σy)_i = b_i (Griveau-Billion, Richard & Roncalli 2013), b normalised to Σb = 1,
    w = y / Σy. After every sweep y is rescaled by √(Σb / y'Σy) — the exact minimiser of the convex objective
    ½y'Σy − Σ b_i ln y_i along the scale direction, so it only lowers it; without it near-singular but well-posed Σ
    (a nearly opposite pair, n equicorrelated near ρ = −1/(n−1)) crawls along that direction for > 20 000 sweeps.
    Sweeps stop once max_i |y_i (Σy)_i − b_i| < tol (y'Σy = Σb = 1, so this is in risk-share units). Convergence is
    then checked on the result itself: the Euler risk shares w_i (Σw)_i / w'Σw must be within max(tol, RP_ACCEPT) of
    the budget shares b_i. Otherwise — sweeps exhausted far from the fixed point, a non-finite iterate, w'Σw ≤ 0 (e.g.
    a pair with ρ = −1 exactly: a zero-variance mix, risk shares 0/0, no answer) — it raises a plain ArithmeticError
    (BTST/CIX fall back to equal weight, flagged; PORTOPT/ERA report RP as unavailable). RP_ACCEPT sits well above the
    float floor of the y-residual (≈ 1e-13…1e-12 up to 250 assets), so a run that only missed tol by rounding is not
    reported as a failure."""
    n = len(cov)
    b = budgets or [1.0 / n] * n
    tb = sum(b)
    if any(x < 0 for x in b) or not tb > 0:
        raise ValueError("paridade de risco: orçamentos de risco devem ser ≥ 0 e somar mais que zero / risk parity: risk budgets must be ≥ 0 and sum to more than zero")
    b = [x / tb for x in b]          # the tolerances below are in risk-share units
    if any(cov[i][i] <= 0 for i in range(n)):
        raise ValueError("paridade de risco: ativo sem variância / risk parity: asset with no variance")
    y = [1.0 / math.sqrt(cov[i][i]) for i in range(n)]
    sweeps = 0
    for sweeps in range(1, RP_MAX_ITER + 1):
        for i in range(n):
            s = sum(cov[i][j] * y[j] for j in range(n) if j != i)
            y[i] = (-s + math.sqrt(s * s + 4 * cov[i][i] * b[i])) / (2 * cov[i][i])
        sy = mat_vec(cov, y)
        q = dot(y, sy)
        if q > 0 and math.isfinite(q):           # optimal scale: y'Σy = Σb = 1
            c = 1.0 / math.sqrt(q)
            y = [c * x for x in y]
            sy = [c * x for x in sy]
        if max(abs(y[i] * sy[i] - b[i]) for i in range(n)) < tol:
            break
    t = sum(y)
    w = [x / t for x in y]
    sw = mat_vec(cov, w)
    var = dot(w, sw)
    # Precision note: the shares divide by w'Σw, so as the portfolio variance → 0 (a nearly opposite pair: σ_p² ∝ 1 + ρ)
    # their rounding error can grow like ε / (1 + ρ), so a near-degenerate input may be reported as not converged once
    # that bound nears RP_ACCEPT (1 + ρ ≲ 1e-7; the 2-asset case is exact by symmetry). That is the honest side to err on.
    spread = max(abs(w[i] * sw[i] / var - b[i]) for i in range(n)) if var > 0 else math.nan
    if not spread <= max(tol, RP_ACCEPT):        # also catches NaN (non-finite iterate, w'Σw ≤ 0)
        raise ArithmeticError(
            f"paridade de risco não convergiu ({sweeps} iterações; maior desvio das contribuições de risco {spread:.1e}) / "
            f"risk parity did not converge ({sweeps} sweeps; largest risk-contribution deviation {spread:.1e})")
    return w


def stats(w: list[float], mu: list[float], cov: list[list[float]], rf: float) -> dict:
    """Annualised return/vol/Sharpe and Euler risk shares of a weight vector (μ, Σ already annual)."""
    sw = mat_vec(cov, w)
    var = max(0.0, dot(w, sw))
    vol = math.sqrt(var)
    ret = dot(w, mu)
    return {"ret": ret, "vol": vol, "sharpe": (ret - rf) / vol if vol > 0 else None,
            "rc": [wi * s / var if var > 0 else None for wi, s in zip(w, sw)]}


def frontier(mu: list[float], cov: list[list[float]], lo: list[float], hi: list[float],
             points: int = N_FRONTIER) -> list[tuple[float, list[float]]]:
    """[(target return, weights)] from the minimum-variance portfolio to the maximum-return one."""
    wmv = min_variance(cov, lo, hi)
    wmr = max_return(mu, lo, hi)
    m0, m1 = dot(mu, wmv), dot(mu, wmr)
    if m1 - m0 < 1e-10:
        return [(m0, wmv)]
    out = [(m0, wmv)]
    for k in range(1, points):
        m = m0 + (m1 - m0) * k / (points - 1)
        pw = out[-1][1]
        pm = dot(mu, pw)
        a = (m - pm) / (m1 - pm) if m1 > pm else 1.0
        start = [(1 - a) * x + a * y for x, y in zip(pw, wmr)]   # feasible, return exactly m
        out.append((m, target_return(cov, mu, m, lo, hi, start)))
    return out


def max_sharpe(mu: list[float], cov: list[list[float]], rf: float, lo: list[float], hi: list[float],
               front: list[tuple[float, list[float]]] | None = None) -> list[float]:
    """Highest (μ'w − rf)/σ on the efficient frontier: best grid point, then golden section between its neighbours."""
    front = front or frontier(mu, cov, lo, hi)
    sr = lambda w: stats(w, mu, cov, rf)["sharpe"] or -math.inf
    best = max(range(len(front)), key=lambda k: sr(front[k][1]))
    if len(front) == 1:
        return front[0][1]
    a_i, b_i = max(0, best - 1), min(len(front) - 1, best + 1)
    wa, wb = front[a_i][1], front[b_i][1]
    ma, mb = dot(mu, wa), dot(mu, wb)

    def at(m):
        x = (m - ma) / (mb - ma) if mb > ma else 0.0
        start = [(1 - x) * p + x * q for p, q in zip(wa, wb)]
        return target_return(cov, mu, m, lo, hi, start)
    g = (math.sqrt(5) - 1) / 2
    lo_m, hi_m = ma, mb
    c, d = hi_m - g * (hi_m - lo_m), lo_m + g * (hi_m - lo_m)
    wc, wd = at(c), at(d)
    fc, fd = sr(wc), sr(wd)
    for _ in range(40):
        if hi_m - lo_m < 1e-9:
            break
        if fc >= fd:
            hi_m, d, wd, fd = d, c, wc, fc
            c = hi_m - g * (hi_m - lo_m)
            wc = at(c)
            fc = sr(wc)
        else:
            lo_m, c, wc, fc = c, d, wd, fd
            d = lo_m + g * (hi_m - lo_m)
            wd = at(d)
            fd = sr(wd)
    cand = [front[best][1], wc, wd]
    return max(cand, key=sr)


# ---------------------------------------------------------------- estimation inputs

def align(series: dict[str, dict[str, float]], since: str) -> tuple[list[str], dict[str, list[float]]]:
    """Dates on/after since that every series has, and each series' simple returns between consecutive ones."""
    sets = [{d for d, v in s.items() if v and d >= since} for s in series.values()]
    common = sorted(set.intersection(*sets)) if sets else []
    return common[1:], {k: [s[b] / s[a] - 1 for a, b in zip(common, common[1:])] for k, s in series.items()}


def estimate(cols: list[list[float]], method: str = "SAMPLE") -> tuple[list[float], list[list[float]], float | None]:
    """Annualised μ and Σ from daily return columns; method SAMPLE or LW (returns the shrinkage δ)."""
    mu, cov = mean_cov(cols)
    delta = None
    if method == "LW":
        cov, delta = ledoit_wolf(cols)
    return [m * PER_YEAR for m in mu], [[x * PER_YEAR for x in row] for row in cov], delta


def optimise(names: list[str], cols: list[list[float]], rf: float, max_w: float, min_w: float = 0.0,
             cov_method: str = "SAMPLE", current: dict[str, float] | None = None, extras: dict | None = None) -> dict:
    """Every method on one set of daily return columns (rf annual). current: {name: weight} to compare.
    extras (opt-in): {linkage, prior_w, views, tau, delta, beta} adds HRP, Black–Litterman, minimum semivariance,
    minimum CVaR and minimum CDaR (see the section below) and downside statistics for every method."""
    n = len(names)
    mu, cov, delta = estimate(cols, cov_method)
    eff_max = max(max_w, 1.0 / n)
    lo, hi = bounds(n, eff_max, min_w)
    front = frontier(mu, cov, lo, hi)
    weights = {
        "MINVAR": front[0][1],
        "MAXSHARPE": max_sharpe(mu, cov, rf, lo, hi, front),
        "EW": [1.0 / n] * n,
    }
    # Risk parity that does not converge has no answer: its row is left out and rp_error says why (h_portopt adds a
    # note). Not the last iterate (it does not have equal contributions) and not EW (that would be mislabelled).
    rp_error = None
    try:
        weights["RP"] = risk_parity(cov)
    except ArithmeticError as e:
        if type(e) is not ArithmeticError:       # ZeroDivisionError / OverflowError are bugs, not solver outcomes
            raise
        rp_error = str(e)
    more: dict = {}
    if extras is not None:
        more = _extra_methods(names, cols, mu, cov, rf, lo, hi, weights, extras)
    rows = []
    for mid, pt, en in METHODS + (EXTRA_METHODS if extras is not None else []) \
            + ([("CURRENT", "Carteira atual", "Current portfolio")] if current else []):
        if mid not in weights and mid != "CURRENT":
            continue
        w = weights[mid] if mid != "CURRENT" else [current.get(x, 0.0) for x in names]
        s = stats(w, mu, cov, rf)
        rows.append({"id": mid, "pt": pt, "en": en, "ret": s["ret"], "vol": s["vol"], "sharpe": s["sharpe"],
                     "weights": {x: _clean(v) for x, v in zip(names, w)},
                     "rc": {x: _clean(v) for x, v in zip(names, s["rc"])}}
                    | (downside_stats(cols, w, extras.get("beta", 0.95)) if extras is not None else {}))
    rp_max = max(weights["RP"]) if "RP" in weights else 0.0
    vols = [math.sqrt(cov[i][i]) for i in range(n)]
    corr = [[cov[i][j] / (vols[i] * vols[j]) if vols[i] and vols[j] else None for j in range(n)] for i in range(n)]
    return {
        "methods": rows, "mu": mu, "vol": vols, "corr": corr, "shrinkage": delta, "max_weight_effective": eff_max,
        "rp_breach": rp_max > eff_max + 1e-9, "rp_error": rp_error,
        "frontier": [{"ret": m, "vol": stats(w, mu, cov, rf)["vol"], "sharpe": stats(w, mu, cov, rf)["sharpe"],
                      "weights": {x: _clean(v) for x, v in zip(names, w)}} for m, w in front],
    } | more


def _clean(x: float | None) -> float | None:
    if x is None:
        return None
    return 0.0 if abs(x) < 1e-10 else round(x, 10)


# ---------------------------------------------------------------- HRP, Black–Litterman, downside risk, lots
# (PyPortfolioOpt / skfolio capabilities, stdlib.)
#   HRP (López de Prado 2016): distance d_ij = √(½(1 − ρ_ij)) on the correlation of Σ, agglomerative clustering
#     (single, average, complete or Ward linkage by the Lance–Williams update — scipy's convention: leaves 0…n−1,
#     merge k is n + k, children ordered by id), quasi-diagonal order = the tree's leaves left to right, recursive
#     bisection of that list into halves with α = 1 − V₁/(V₁ + V₂), V = w'Σw of the cluster's inverse-variance
#     weights. Long-only, fully invested; the cap is not imposed (reported like risk parity).
#   Black–Litterman (He & Litterman 1999): prior excess returns π = δ Σ w_prior (market caps or equal weights,
#     δ = 2.5), views P·μ = Q (absolute "A = x%" or relative "A > B by x%", annual) with Idzorek-style confidences
#     c ∈ (0, 1]: Ω_kk = τ (1 − c)/c · p_k Σ p_k' (PyPortfolioOpt's idzorek omega), τ = 0.05;
#     μ_BL = π + τΣP'(τPΣP' + Ω)⁻¹(Q − Pπ), Σ_BL = Σ + τΣ − τΣP'(τPΣP' + Ω)⁻¹PτΣ; weights = max Sharpe on
#     (rf + μ_BL, Σ_BL) with the same cap / floor. No views ⇒ μ_BL = π.
#   Minimum semivariance: min (1/T) Σ_t min(r_t'w − B, 0)², B = 0 (daily), by Estrada's fixed point — the QP on the
#     semicovariance of the periods currently below B, repeated until that set stops changing. A fixed point
#     satisfies the KKT conditions of the exact (convex, C¹) problem, so it is the exact optimum; a cycle (rare)
#     stops at the best iterate and is flagged.
#   Minimum CVaR (Rockafellar & Uryasev 2000) and minimum CDaR (Chekhlov, Uryasev & Zabarankin 2005), β = 95 %, on
#     the historical daily scenarios: both are convex piecewise-linear in w, minimised by Kelley's cutting planes
#     (Künzi-Bay & Mayer 2006) — each cut is the exact subgradient at the current point (top-(1−β)T losses /
#     drawdowns), the master LP min θ s.t. θ ≥ cuts, Σw = 1, lo ≤ w ≤ hi is a dense tableau re-optimised by the dual
#     simplex. Stops when the best value minus the LP lower bound ≤ 1e-9 + 1e-7·|value| (the gap is reported: it is the
#     accuracy). CDaR uses drawdowns of the cumulative (uncompounded) return, as in the paper.
#   Discrete allocation: lots of 100 for B3 (1 with FRAC: fractional market), 1 share for US, 0.0001 for crypto;
#     floor of each target, then greedy: buy one lot of the affordable asset furthest below its target until the cash
#     buys nothing more (PyPortfolioOpt's greedy_portfolio). Prices: last close (BRL; USD at PTAX).

EXTRA_METHODS = [
    ("HRP", "Paridade de risco hierárquica", "Hierarchical risk parity"),
    ("BL", "Black–Litterman (máx. Sharpe)", "Black–Litterman (max Sharpe)"),
    ("SEMIV", "Mínima semivariância", "Minimum semivariance"),
    ("CVAR", "Mínimo CVaR", "Minimum CVaR"),
    ("CDAR", "Mínimo CDaR", "Minimum CDaR"),
]
LINKAGES = ("single", "average", "complete", "ward")


def linkage(dist: list[list[float]], method: str = "single") -> list[list]:
    """Agglomerative clustering of a distance matrix: [[a, b, height, size]] per merge (scipy ids, a < b)."""
    if method not in LINKAGES:
        raise ValueError(f"linkage ∈ {', '.join(LINKAGES)}")
    n = len(dist)
    size = {i: 1 for i in range(n)}
    d = {(i, j): dist[i][j] for i in range(n) for j in range(i + 1, n)}
    key = lambda a, b: (a, b) if a < b else (b, a)
    merges, nxt = [], n
    while len(size) > 1:
        (a, b), h = min(d.items(), key=lambda kv: (kv[1], kv[0]))
        na, nb = size.pop(a), size.pop(b)
        for c in size:
            dca, dcb, nc = d.pop(key(c, a)), d.pop(key(c, b)), size[c]
            if method == "single":
                v = min(dca, dcb)
            elif method == "complete":
                v = max(dca, dcb)
            elif method == "average":
                v = (na * dca + nb * dcb) / (na + nb)
            else:   # Ward (Lance–Williams)
                v = math.sqrt(max(0.0, ((nc + na) * dca ** 2 + (nc + nb) * dcb ** 2 - nc * h ** 2) / (nc + na + nb)))
            d[(c, nxt)] = v
        del d[(a, b)]
        size[nxt] = na + nb
        merges.append([a, b, h, na + nb])
        nxt += 1
    return merges


def leaf_order(merges: list[list], n: int) -> list[int]:
    """Leaves of the tree left to right (scipy's leaves_list / to_tree().pre_order())."""
    if n == 1:
        return [0]
    kids = {n + k: (m[0], m[1]) for k, m in enumerate(merges)}
    out, stack = [], [n + len(merges) - 1]
    while stack:
        x = stack.pop()
        if x < n:
            out.append(x)
        else:
            a, b = kids[x]
            stack += [b, a]
    return out


def _cluster_var(cov: list[list[float]], idx: list[int]) -> float:
    ivp = [1.0 / cov[i][i] for i in idx]
    s = sum(ivp)
    w = [x / s for x in ivp]
    return sum(w[a] * cov[i][j] * w[b] for a, i in enumerate(idx) for b, j in enumerate(idx))


def hrp(cov: list[list[float]], method: str = "single") -> tuple[list[float], list[int], list[list]]:
    """Hierarchical risk parity weights, the quasi-diagonal order and the linkage."""
    n = len(cov)
    if any(cov[i][i] <= 0 for i in range(n)):
        raise ValueError("HRP: ativo sem variância / HRP: asset with no variance")
    vol = [math.sqrt(cov[i][i]) for i in range(n)]
    dist = [[0.0 if i == j else math.sqrt(min(1.0, max(0.0, 0.5 * (1 - cov[i][j] / (vol[i] * vol[j])))))
             for j in range(n)] for i in range(n)]
    merges = linkage(dist, method) if n > 1 else []
    order = leaf_order(merges, n)
    w = [1.0] * n
    clusters = [order]
    while clusters:
        nxt = []
        for c in clusters:
            if len(c) < 2:
                continue
            h = len(c) // 2
            c1, c2 = c[:h], c[h:]
            v1, v2 = _cluster_var(cov, c1), _cluster_var(cov, c2)
            a = 1 - v1 / (v1 + v2) if v1 + v2 > 0 else 0.5
            for i in c1:
                w[i] *= a
            for i in c2:
                w[i] *= 1 - a
            nxt += [c1, c2]
        clusters = nxt
    return w, order, merges


def parse_views(raw: str | None, names: list[str]) -> tuple[list[dict], list[str]]:
    """'PETR4=15@50; VALE3>ITUB4=3@60' → [{kind, a, b, q, conf}] (q annual decimal, conf in (0, 1]), and errors."""
    views, errors = [], []
    for tok in (raw or "").replace(",", ";").split(";"):
        tok = tok.strip().upper()
        if not tok:
            continue
        try:
            lhs, rhs = tok.split("=", 1)
            val, _, conf = rhs.partition("@")
            q = float(val.replace("%", "")) / 100
            c = float(conf.replace("%", "")) / 100 if conf else 0.5
            if not 0 < c <= 1:
                raise ValueError("confiança entre 0 e 100% / confidence between 0 and 100%")
            if ">" in lhs or "<" in lhs:
                sep = ">" if ">" in lhs else "<"
                a, b = (x.strip() for x in lhs.split(sep, 1))
                if sep == "<":
                    a, b = b, a
                kind = "rel"
            else:
                a, b, kind = lhs.strip(), None, "abs"
            for x in (a, b):
                if x is not None and x not in names:
                    raise ValueError(f"{x} fora da carteira / {x} outside the portfolio")
            if a == b:
                raise ValueError("visão relativa com o mesmo ativo / relative view with the same asset")
            views.append({"kind": kind, "a": a, "b": b, "q": q, "conf": c, "text": tok})
        except ValueError as e:
            errors.append(f"{tok}: {e}")
    return views, errors


def black_litterman(cov: list[list[float]], prior_w: list[float], rf: float, views: list[dict], names: list[str],
                    tau: float = 0.05, delta: float = 2.5) -> dict:
    """Prior and posterior annual excess returns, posterior covariance and the views as used."""
    n = len(cov)
    pi = [delta * x for x in mat_vec(cov, prior_w)]
    if not views:
        return {"pi": pi, "post": list(pi), "cov_post": [[(1 + tau) * x for x in row] for row in cov], "views": []}
    k = len(views)
    P = [[0.0] * n for _ in range(k)]
    Q = []
    for r, v in enumerate(views):
        P[r][names.index(v["a"])] = 1.0
        if v["kind"] == "rel":
            P[r][names.index(v["b"])] = -1.0
            Q.append(v["q"])
        else:
            Q.append(v["q"] - rf)          # absolute views are total returns; the model works in excess of rf
    tS = [[tau * x for x in row] for row in cov]
    PtS = [mat_vec(tS, p) for p in P]                       # (τΣP')' rows = P τΣ (Σ symmetric)
    M = [[dot(PtS[i], P[j]) for j in range(k)] for i in range(k)]
    for i, v in enumerate(views):
        alpha = max((1 - v["conf"]) / v["conf"], 1e-9)
        M[i][i] += max(alpha * M[i][i], 1e-14)          # + Ω_ii = τ α p_i Σ p_i'
    resid = [q - dot(p, pi) for q, p in zip(Q, P)]
    x = solve(M, resid)
    if x is None:
        raise ArithmeticError("Black–Litterman: visões redundantes ou contraditórias com 100% de confiança / Black–Litterman: redundant or contradictory views with 100% confidence")
    post = [pi[i] + sum(PtS[r][i] * x[r] for r in range(k)) for i in range(n)]
    Minv_PtS = [solve(M, [PtS[r][j] for r in range(k)]) for j in range(n)]      # column j of M⁻¹ PτΣ
    cov_post = [[cov[i][j] + tS[i][j] - sum(PtS[r][i] * Minv_PtS[j][r] for r in range(k)) for j in range(n)] for i in range(n)]
    return {"pi": pi, "post": post, "cov_post": cov_post,
            "views": [v | {"implied_prior": dot(p, pi) + (rf if v["kind"] == "abs" else 0.0),
                           "posterior": dot(p, post) + (rf if v["kind"] == "abs" else 0.0)} for v, p in zip(views, P)]}


def semicov(R: list[list[float]], rows: list[int], bench: float = 0.0) -> list[list[float]]:
    """(1/T) Σ_{t ∈ rows} (r_t − B)(r_t − B)' over the chosen periods (T = all periods)."""
    n, T = len(R[0]), len(R)
    S = [[0.0] * n for _ in range(n)]
    for t in rows:
        x = [v - bench for v in R[t]]
        for i in range(n):
            xi = x[i]
            if xi:
                Si = S[i]
                for j in range(i, n):
                    Si[j] += xi * x[j]
    for i in range(n):
        for j in range(i, n):
            S[i][j] /= T
            S[j][i] = S[i][j]
    return S


def min_semivariance(R: list[list[float]], lo: list[float], hi: list[float], bench: float = 0.0,
                     max_iter: int = 60) -> tuple[list[float], float, bool]:
    """(weights, daily semideviation, converged) — Estrada's fixed point (see the section note)."""
    n, T = len(lo), len(R)
    f = lambda w: sum(min(dot(r, w) - bench, 0.0) ** 2 for r in R) / T
    w = [1.0 / n] * n
    best_w, best_f, seen, ok, prev = w, f(w), set(), False, None
    for _ in range(max_iter):
        down = tuple(t for t, r in enumerate(R) if dot(r, w) - bench < 0)
        if down in seen:
            ok = down == prev                  # fixed point: KKT of the exact problem; otherwise a cycle
            break
        seen.add(down)
        prev = down
        if not down:
            ok = True
            break
        w = qp(_ridge(semicov(R, list(down), bench)), [0.0] * n, [[1.0] * n], [1.0], lo, hi, [1.0 / n] * n)
        fw = f(w)
        if fw < best_f - 1e-18:
            best_w, best_f = w, fw
    return best_w, math.sqrt(best_f), ok


def _tail_weights(values: list[float], beta: float) -> list[tuple[int, float]]:
    """CVaR_β weights on the largest values: [(index, λ)], λ = 1/k for the top ⌊k⌋, the fraction for the next."""
    T = len(values)
    k = (1 - beta) * T
    order = sorted(range(T), key=lambda t: -values[t])
    full = int(math.floor(k + 1e-12))
    out = [(t, 1.0 / k) for t in order[:full]]
    frac = k - full
    if frac > 1e-12 and full < T:
        out.append((order[full], frac / k))
    return out


def cvar_cut(R: list[list[float]], w: list[float], beta: float) -> tuple[float, list[float]]:
    """CVaR_β of the daily losses −r_t'w and its subgradient (the cut θ ≥ a'w)."""
    n = len(w)
    loss = [-dot(r, w) for r in R]
    tw = _tail_weights(loss, beta)
    a = [0.0] * n
    for t, lam in tw:
        for i in range(n):
            a[i] -= lam * R[t][i]
    return sum(lam * loss[t] for t, lam in tw), a


def _cum(R: list[list[float]]) -> list[list[float]]:
    n = len(R[0])
    out, acc = [[0.0] * n], [0.0] * n
    for r in R:
        acc = [a + b for a, b in zip(acc, r)]
        out.append(acc)
    return out


def cdar_cut(C: list[list[float]], w: list[float], beta: float) -> tuple[float, list[float]]:
    """CDaR_β of the drawdowns of the cumulative return C_t'w (C_0 = 0) and its subgradient."""
    n = len(w)
    level = [dot(c, w) for c in C]
    peak_i, dd, arg = 0, [], []
    for t in range(1, len(C)):
        if level[t - 1] > level[peak_i]:
            peak_i = t - 1
        if level[t] > level[peak_i]:
            dd.append(0.0)
            arg.append(t)
        else:
            dd.append(level[peak_i] - level[t])
            arg.append(peak_i)
    tw = _tail_weights(dd, beta)
    a = [0.0] * n
    for k, lam in tw:
        cp, ct = C[arg[k]], C[k + 1]
        for i in range(n):
            a[i] += lam * (cp[i] - ct[i])
    return sum(lam * dd[k] for k, lam in tw), a


class _CutLP:
    """min θ s.t. θ ≥ a_j'w (cuts), Σw = 1, lo ≤ w ≤ hi, θ ≥ θ_lo — dense tableau; the dual simplex restores primal
    feasibility after each new cut (the objective row stays dual feasible: θ is the only cost)."""

    def __init__(self, lo: list[float], hi: list[float], theta_lo: float):
        n = len(lo)
        self.n, self.lo, self.tlo = n, lo, theta_lo
        nc = 2 * n + 1                                   # w' (n) · θ' · u (n upper-bound slacks)
        r0 = 1.0 - sum(lo)
        eq = [1.0] * n + [0.0] * (n + 1)
        rows, rhs = [eq], [r0]
        for i in range(n):
            row = [0.0] * nc
            row[i] = 1.0
            row[n + 1 + i] = 1.0
            rows.append(row)
            rhs.append(hi[i] - lo[i])
        rows[1] = [a - b for a, b in zip(rows[1], eq)]   # w'_0 is basic in the equality row
        rhs[1] -= r0
        self.T, self.b = rows, rhs
        self.basis = [0] + [n + 1 + i for i in range(n)]
        self.obj = [0.0] * nc
        self.obj[n] = 1.0
        self._dual()

    def _pivot(self, r: int, j: int):
        T, b = self.T, self.b
        pr = T[r]
        p = pr[j]
        pr = [x / p for x in pr]
        T[r] = pr
        b[r] /= p
        for i in range(len(T)):
            if i != r:
                f = T[i][j]
                if f:
                    T[i] = [x - f * y for x, y in zip(T[i], pr)]
                    b[i] -= f * b[r]
        f = self.obj[j]
        if f:
            self.obj = [x - f * y for x, y in zip(self.obj, pr)]
        self.basis[r] = j

    def _dual(self, tol: float = 1e-11):
        for _ in range(50 * (len(self.T) + len(self.obj))):
            r = min(range(len(self.b)), key=lambda i: (self.b[i], i))
            if self.b[r] >= -tol:
                return
            row = self.T[r]
            cand = [(self.obj[j] / -row[j], j) for j in range(len(row)) if row[j] < -1e-12]
            if not cand:
                raise ArithmeticError("LP inviável / infeasible LP")
            self._pivot(r, min(cand)[1])
        raise ArithmeticError("dual simplex não convergiu / dual simplex did not converge")

    def add_cut(self, a: list[float]):
        n = self.n
        for row in self.T:
            row.append(0.0)
        self.obj.append(0.0)
        row = list(a) + [-1.0] + [0.0] * n + [0.0] * (len(self.obj) - 2 * n - 2) + [1.0]
        rhs = self.tlo - dot(a, self.lo)
        for r, bv in enumerate(self.basis):
            f = row[bv]
            if f:
                row = [x - f * y for x, y in zip(row, self.T[r])]
                rhs -= f * self.b[r]
        self.T.append(row)
        self.b.append(rhs)
        self.basis.append(len(row) - 1)
        self._dual()

    def solution(self) -> tuple[list[float], float]:
        x = [0.0] * len(self.obj)
        for r, bv in enumerate(self.basis):
            x[bv] = self.b[r]
        return [l_ + v for l_, v in zip(self.lo, x[:self.n])], self.tlo + x[self.n]


def kelley(cut, lo: list[float], hi: list[float], theta_lo: float, starts: list[list[float]],
           max_iter: int = 400) -> dict:
    """Minimise a convex piecewise-linear F (cut(w) -> (F(w), subgradient)) over the capped simplex."""
    lp = _CutLP(lo, hi, theta_lo)
    best_w, best_f = None, math.inf
    for w in starts:
        f, a = cut(w)
        if f < best_f:
            best_w, best_f = w, f
        lp.add_cut(a)
    lb, it = -math.inf, 0
    for it in range(1, max_iter + 1):
        w, lb = lp.solution()
        w = [min(max(x, l_), h_) for x, l_, h_ in zip(w, lo, hi)]
        f, a = cut(w)
        if f < best_f:
            best_w, best_f = w, f
        if best_f - lb <= 1e-9 + 1e-7 * abs(best_f):
            break
        lp.add_cut(a)
    return {"w": best_w, "value": best_f, "lower_bound": lb, "gap": max(0.0, best_f - lb), "iterations": it}


def downside_stats(cols: list[list[float]], w: list[float], beta: float = 0.95) -> dict:
    """Daily CVaR_β, semideviation (annualised), CDaR_β and max drawdown of the uncompounded cumulative return."""
    R = [list(r) for r in zip(*cols)]
    if not R:
        return {}
    cv, _ = cvar_cut(R, w, beta)
    C = _cum(R)
    cd, _ = cdar_cut(C, w, beta)
    lvl = [dot(c, w) for c in C]
    peak, mdd = -math.inf, 0.0
    for x in lvl:
        peak = max(peak, x)
        mdd = max(mdd, peak - x)
    semi = math.sqrt(sum(min(dot(r, w), 0.0) ** 2 for r in R) / len(R)) * math.sqrt(PER_YEAR)
    return {"cvar": cv, "cdar": cd, "semidev": semi, "mdd": mdd}


def _extra_methods(names, cols, mu, cov, rf, lo, hi, weights: dict, ex: dict) -> dict:
    n = len(names)
    R = [list(r) for r in zip(*cols)]
    beta = ex.get("beta", 0.95)
    w_hrp, order, merges = hrp(cov, ex.get("linkage", "single"))
    weights["HRP"] = w_hrp
    prior_w = ex.get("prior_w") or [1.0 / n] * n
    bl = black_litterman(cov, prior_w, rf, ex.get("views") or [], names, ex.get("tau", 0.05), ex.get("delta", 2.5))
    mu_bl = [rf + x for x in bl["post"]]
    weights["BL"] = max_sharpe(mu_bl, bl["cov_post"], rf, lo, hi)
    w_sv, semi, sv_ok = min_semivariance(R, lo, hi)
    weights["SEMIV"] = w_sv
    starts = [[1.0 / n] * n if all(l_ <= 1.0 / n <= h_ for l_, h_ in zip(lo, hi)) else weights["MINVAR"], weights["MINVAR"]]
    theta_lo = min(min(-x for x in r) for r in R) - 1e-6
    cv = kelley(lambda w: cvar_cut(R, w, beta), lo, hi, theta_lo, starts)
    weights["CVAR"] = cv["w"]
    C = _cum(R)
    cd = kelley(lambda w: cdar_cut(C, w, beta), lo, hi, 0.0, starts)
    weights["CDAR"] = cd["w"]
    hrp_max = max(w_hrp)
    return {
        "hrp": {"order": [names[i] for i in order], "linkage": ex.get("linkage", "single"),
                "merges": [[a, b, round(h, 6), s] for a, b, h, s in merges], "breach": hrp_max > hi[0] + 1e-9},
        "bl": {"prior": ex.get("prior", "EQ"), "tau": ex.get("tau", 0.05), "delta": ex.get("delta", 2.5),
               "prior_w": {x: v for x, v in zip(names, prior_w)},
               "pi": {x: rf + v for x, v in zip(names, bl["pi"])}, "post": {x: v for x, v in zip(names, mu_bl)},
               "views": bl["views"]},
        "downside": {"beta": beta, "semivariance_converged": sv_ok, "semidev_daily": semi,
                     "cvar": {k: cv[k] for k in ("value", "lower_bound", "gap", "iterations")},
                     "cdar": {k: cd[k] for k in ("value", "lower_bound", "gap", "iterations")}},
    }


def lot_size(ticker: str, frac: bool = False) -> float:
    if ticker.endswith(".CRYPTO"):
        return 0.0001
    if "." in ticker or ticker.startswith("^"):
        return 1.0
    return 1.0 if frac else 100.0


def discrete_allocation(weights: dict[str, float], prices: dict[str, float], cash: float,
                        lots: dict[str, float]) -> dict:
    """Whole lots for a cash amount: floor of every target, then greedy on the largest shortfall."""
    names = [t for t, w in weights.items() if w and w > 1e-6 and prices.get(t)]
    unit = {t: prices[t] * lots[t] for t in names}
    n_lots = {t: math.floor(weights[t] * cash / unit[t] + 1e-9) for t in names}
    left = cash - sum(n_lots[t] * unit[t] for t in names)
    for _ in range(100000):
        cand = [(weights[t] - n_lots[t] * unit[t] / cash, t) for t in names if unit[t] <= left + 1e-9]
        cand = [c for c in cand if c[0] > 0]
        if not cand:
            break
        _, t = max(cand)
        n_lots[t] += 1
        left -= unit[t]
    rows = []
    for t, w in weights.items():
        q = n_lots.get(t, 0) * lots.get(t, 1.0)
        val = q * prices[t] if prices.get(t) else 0.0
        rows.append({"ticker": t, "target": w, "price": prices.get(t), "lot": lots.get(t), "lots": n_lots.get(t, 0),
                     "shares": round(q, 8), "value": val, "weight": val / cash if cash else None})
    err = [r["weight"] - r["target"] for r in rows if r["weight"] is not None]
    return {"rows": rows, "cash": cash, "invested": cash - left, "leftover": left,
            "rmse": math.sqrt(sum(e * e for e in err) / len(err)) if err else None}


# ---------------------------------------------------------------- HTTP handler

def parse_tickers(raw: str | None) -> list[str]:
    return list(dict.fromkeys(t.strip().upper() for t in (raw or "").replace(";", ",").replace(" ", ",").split(",")
                              if t.strip()))


def parse_pct(raw, default: float, name: str) -> float:
    if raw in (None, ""):
        return default
    x = float(str(raw).replace(",", ".").rstrip("%"))
    x = x / 100 if x > 1 else x
    if not 0 <= x <= 1:
        raise ValueError(f"{name} entre 0 e 100% / {name} between 0 and 100%")
    return x


def h_portopt(q, *, constrained=False):
    from . import quantdata
    from .stats import since_for
    window = (q.get("window") or "3Y").upper()
    if window not in WINDOWS:
        raise ValueError(f"window ∈ {list(WINDOWS)}")
    cov_method = (q.get("cov") or "SAMPLE").upper()
    if cov_method not in ("SAMPLE", "LW"):
        raise ValueError("cov ∈ SAMPLE, LW")
    controls = None
    if constrained:
        from . import packs, portopt_constraints
        packs.require("optim")
        controls = portopt_constraints.controls(q)
        max_w = portopt_constraints.percent(q.get("max"), 1.0)
        min_w = portopt_constraints.percent(q.get("min"), 0.0)
    else:
        max_w = parse_pct(q.get("max"), 0.30, "max")
        min_w = parse_pct(q.get("min"), 0.0, "min")
    tickers = parse_tickers(q.get("tickers"))
    source, current, excluded = "input", None, {}
    need_current = controls and (controls["turnover"] is not None or controls["cost_bps"] > 0)
    hold = quantdata.ledger_weights() if not tickers or need_current else None
    if need_current and (hold["excluded"] or hold["errors"]):
        unpriced = sorted(set(hold["excluded"]) | hold["errors"].keys())
        raise LookupError(f"posições atuais sem preço / current holdings without prices: {', '.join(unpriced)}")
    if not tickers:
        if not hold["weights"]:
            return {"empty": True, "excluded": hold["excluded"]}
        tickers, current, source = sorted(hold["weights"]), hold["weights"], "ledger"
        excluded.update({t: "moeda sem conversão" for t in hold["excluded"]})
    if len(tickers) > MAX_ASSETS:
        raise ValueError(f"no máximo {MAX_ASSETS} ativos / at most {MAX_ASSETS} assets")
    since = since_for(window)
    benchmark = controls["benchmark"] if controls else ""
    requested = list(dict.fromkeys([*tickers, benchmark])) if benchmark else tickers
    data, errors, notes = quantdata.load(requested, "BRL")
    if benchmark and (benchmark not in data or data[benchmark]["currency"] != "BRL"):
        raise LookupError(f"{benchmark}: benchmark sem histórico em BRL / no benchmark history in BRL")
    if controls:
        for ticker in list(data):
            if data[ticker]["currency"] != "BRL":
                errors[ticker] = "moeda sem conversão / currency without conversion"
                del data[ticker]
    closes = {t: dict(zip(s["dates"], s["tr"])) for t, s in data.items() if t in tickers}
    for t in list(closes):
        n_in = sum(1 for d in closes[t] if d >= since)
        if n_in < MIN_OBS:
            excluded[t] = f"histórico curto ({n_in} pregões na janela) / short history ({n_in} trading days in the window)"
            del closes[t]
    for t, e in errors.items():
        excluded[t] = e
    names = [t for t in tickers if t in closes]
    if len(names) < 2:
        det_pt = ", ".join(f"{k}: {str(v).partition(' / ')[0]}" for k, v in excluded.items())
        det_en = ", ".join(f"{k}: {str(v).partition(' / ')[2] or v}" for k, v in excluded.items())
        raise LookupError("são necessários ao menos 2 ativos com histórico na janela"
                          + (f" (fora: {det_pt})" if excluded else "")
                          + " / at least 2 assets with history in the window are needed"
                          + (f" (excluded: {det_en})" if excluded else ""))
    aligned = {t: closes[t] for t in names}
    if benchmark:
        aligned[benchmark] = dict(zip(data[benchmark]["dates"], data[benchmark]["tr"]))
    dates, rets = align(aligned, since)
    if len(dates) < MIN_OBS:
        raise LookupError(f"poucos pregões em comum entre os ativos ({len(dates)}; mínimo {MIN_OBS}) / too few common trading days across the assets ({len(dates)}; minimum {MIN_OBS})")
    cols = [rets[t] for t in names]
    rf = quantdata.cdi_annual_mean(dates[0], dates[-1])
    if controls:
        result = portopt_constraints.response(names, cols, rf, min_w, max_w, cov_method, controls,
                                               hold["weights"] if hold else None, rets.get(benchmark))
        return {"source": source, "window": window, "cov": cov_method, "n_obs": len(dates),
                "since": dates[0], "until": dates[-1], "rf": rf, "excluded": excluded,
                "notes": notes, "min_weight": min_w, "max_weight": max_w, **result}
    if current:
        tot = sum(current.get(t, 0.0) for t in names)
        current = {t: current.get(t, 0.0) / tot for t in names} if tot > 0 else None
    extras, more = None, {}
    if (q.get("extra") or "1") not in ("0", "false", "no"):
        extras, more = _extras_from_query(q, names, notes)
    res = optimise(names, cols, rf, max_w, min_w, cov_method, current, extras)
    if extras is not None:
        more |= _extras_response(q, res, data, names, notes)
    if res["max_weight_effective"] > max_w + 1e-12:
        notes.append(f"teto por ativo elevado de {max_w:.0%} para {res['max_weight_effective']:.1%} (= 1/{len(names)}) "
                     "para os pesos somarem 100%")
    if res["rp_breach"]:
        notes.append("paridade de risco não respeita o teto por ativo (impor o teto quebraria a igualdade das contribuições)")
    if res["rp_error"]:
        notes.append(f"paridade de risco omitida: {res['rp_error']}")
    if current and source == "ledger":
        notes.append("carteira atual = posições do LEDGER a preço de mercado (USD pela PTAX), só os ativos modelados, sem caixa")
    assets = [{"ticker": t, "mu": res["mu"][i], "vol": res["vol"][i],
               "sharpe": (res["mu"][i] - rf) / res["vol"][i] if res["vol"][i] else None,
               "current": current.get(t) if current else None} for i, t in enumerate(names)]
    return {
        "source": source, "tickers": names, "window": window, "since": dates[0], "until": dates[-1], "n_obs": len(dates),
        "rf": rf, "rf_source": "CDI (BCB SGS 12): média diária da janela × 252",
        "cov": cov_method, "shrinkage": res["shrinkage"], "max_weight": max_w, "min_weight": min_w,
        "max_weight_effective": res["max_weight_effective"], "assets": assets, "methods": res["methods"],
        "rp_error": res["rp_error"],
        "frontier": res["frontier"], "corr": res["corr"], "excluded": excluded, "notes": notes,
        "basis": "retornos diários de retorno total (proventos reinvestidos; USD em BRL pela PTAX), μ aritmético × 252",
        "as_of": date.today().isoformat(),
    } | more


def _extras_from_query(q, names: list[str], notes: list[str]) -> tuple[dict, dict]:
    """HRP / BL / downside options from the query: linkage, prior (EQ|MCAP), views, tau, delta, beta."""
    link = (q.get("linkage") or "single").lower()
    if link not in LINKAGES:
        raise ValueError(f"linkage ∈ {', '.join(LINKAGES)}")
    beta = parse_pct(q.get("beta"), 0.95, "beta")
    if not 0.5 <= beta < 1:
        raise ValueError("beta (confiança do CVaR/CDaR) entre 50% e 99,9% / beta (CVaR/CDaR confidence) between 50% and 99.9%")
    tau = float(q.get("tau") or 0.05)
    delta = float(q.get("delta") or 2.5)
    if not (0 < tau <= 1 and 0 < delta <= 20):
        raise ValueError("tau ∈ (0, 1], delta ∈ (0, 20]")
    views, errs = parse_views(q.get("views"), names)
    prior = (q.get("prior") or "EQ").upper()
    if prior not in ("EQ", "MCAP"):
        raise ValueError("prior ∈ EQ, MCAP")
    prior_w = None
    if prior == "MCAP":
        caps: dict = {}
        try:
            from . import monitorfields
            caps = monitorfields.extras(names, ["market_cap"])
        except Exception:
            pass
        mc = [(caps.get(t) or {}).get("market_cap") for t in names]
        if all(isinstance(x, (int, float)) and x > 0 for x in mc):
            prior_w = [x / sum(mc) for x in mc]
        else:
            miss = [t for t, x in zip(names, mc) if not (isinstance(x, (int, float)) and x > 0)]
            notes.append(f"Black–Litterman: sem valor de mercado para {', '.join(miss)} — prior de pesos iguais")
            prior = "EQ"
    if errs:
        notes.append("visões ignoradas: " + "; ".join(errs))
    return ({"linkage": link, "beta": beta, "tau": tau, "delta": delta, "views": views, "prior": prior, "prior_w": prior_w},
            {"view_errors": errs})


def _extras_response(q, res: dict, data: dict, names: list[str], notes: list[str]) -> dict:
    """Discrete allocation of every method's weights for a cash amount, plus the HRP / BL / downside blocks."""
    cash = float(str(q.get("cash") or 100000).replace(",", "."))
    if not cash > 0:
        raise ValueError("cash > 0")
    frac = (q.get("frac") or "") in ("1", "true", "yes")
    prices = {t: data[t]["close"][-1] for t in names if data.get(t) and data[t].get("close")}
    lots = {t: lot_size(t, frac) for t in names}
    alloc = {m["id"]: discrete_allocation({t: m["weights"].get(t) or 0.0 for t in names}, prices, cash, lots)
             for m in res["methods"]}
    if res["hrp"]["breach"]:
        notes.append("HRP não respeita o teto por ativo (como a paridade de risco)")
    if not res["downside"]["semivariance_converged"]:
        notes.append("mínima semivariância: iteração de Estrada ciclou — melhor ponto encontrado (pode não ser o ótimo exato)")
    return {"hrp": res["hrp"], "bl": res["bl"], "downside": res["downside"], "allocation": alloc, "cash": cash, "frac": frac,
            "lots": lots, "prices": prices, "price_dates": {t: data[t]["dates"][-1] for t in prices}}


def h_portopt_constrained(q):
    return h_portopt(q, constrained=True)


ROUTES_GET = [(r"^/api/portopt$", h_portopt), (r"^/api/portopt/constrained$", h_portopt_constrained)]
