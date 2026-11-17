"""PAIR — pairs trading / cointegration of two securities, and PAIR SCAN over a list.

Data: dividend-adjusted closes of the CHART path (stats_api.closes, through corrmap.load_closes), on the dates both
traded, inside the last ?years (default 3). Each security stays in its own currency (a BR × US pair carries FX).

Hedge ratio: OLS of log prices, ln A_t = α + β ln B_t + e_t (in-sample), plus the rolling OLS β over ?window sessions
(default 120) for the chart. Spread s_t = ln A_t − α − β ln B_t.

Engle–Granger: ADF on the in-sample OLS residuals without constant or trend (the statsmodels `coint` convention):
    Δe_t = γ e_{t−1} + Σ_{i=1..p} φ_i Δe_{t−i} + u_t,   τ = γ̂ / se(γ̂)
lag p chosen by AIC over 0…p_max, p_max = ⌈12 (n/100)^{1/4}⌉ (Schwert), the candidate regressions on a common sample
(the first p_max observations dropped), the chosen one re-run on every observation it can use. Critical values are
MacKinnon (2010) for N = 2 variables with constant: c(T) = τ∞ + β₁/T + β₂/T²; the p-value is MacKinnon's (1994)
approximate response surface (asymptotic), N = 2, constant. Out of sample the spread with the in-sample α, β is a
known series, so its plain ADF (with constant, N = 1 tables) checks that the relation held after the split.

Half-life of mean reversion: AR(1) of the in-sample spread, Δs_t = a + b s_{t−1} + u_t (an Euler-discretised
Ornstein–Uhlenbeck process, θ = −ln(1 + b) per session): half-life = −ln 2 / ln(1 + b) sessions (None when b ≥ 0).

z-score: z_t = s_t / sd(in-sample spread), the in-sample α, β, sd applied to every date (out of sample: no
look-ahead). Bands ±1 and ±2.

Back-test (separately in and out of sample, each starting flat): at the close of t, z_t > ?entry (2) opens short the
spread (sell A, buy β·B), z_t < −entry opens long; a short closes once z_t < ?exit (0.5), a long once z_t > −exit (one
change per close). Positions are taken at the close and earn the next session's return (no look-ahead within the
sample, though in-sample α, β, sd saw the whole in-sample window). Legs are weighted 1/(1+|β|) and β/(1+|β|) of gross
capital; daily return = pos × (w_A r_A − w_B r_B) with simple returns; ?cost (default 10) bps of gross per side on
every position change. A position still open at the end of a sample is closed at its last close.

Scanner: every pair of a list (≤ 15 tickers → ≤ 105 pairs), both directions tested, the direction with the lower
p-value kept. Keeping the better of two tests roughly doubles the false-positive rate (≈ 8% of unrelated random walks
fall below 0.05 on the raw minimum), so the scan's `pvalue` is Bonferroni-adjusted for the two directions,
min(1, 2 p_min) (≤ 5% false positives per pair again); the one-direction p is `pvalue_raw` (the PAIR view of that
direction shows it). Ranked by p-value, then half-life. With many pairs some low p-values are still luck (≈ 5% of
unrelated pairs), so the scan reports how many pairs were tested.

Extras (only with the `analysis` pack; without it `extras` is None and `needs_pack` is "analysis"; the stdlib numbers
above are unchanged either way), all on the in-sample window:
  * Johansen (1991) trace and max-eigenvalue tests of ln A, ln B (statsmodels `coint_johansen`), deterministic term
    det_order = 0 (unrestricted constant: the series may drift, the cointegrating relation has no trend), lag order
    k_ar_diff = p − 1 with p the VAR(levels) order picked by AIC (cap JO_CAP, `ic` selectable). Critical values are
    statsmodels' (MacKinnon–Haug–Michelis 1999 response surfaces, 90/95/99%). Rank by the sequential trace test at 5%;
    the first eigenvector scaled to 1 on ln A gives the Johansen hedge ratio, next to the Engle–Granger β.
  * Granger causality in both directions on LOG RETURNS (stationary; levels would give spurious F), F-test of
    "the p lags of the other series add nothing", lags p = 1…GR_CAP by AIC of the unrestricted regression (constant +
    p own lags + p lags of the other), computed with the stdlib OLS here, p-value from the F distribution (scipy).
    Returns-only Granger ignores the error-correction term, so for a cointegrated pair it can miss the leading leg.
  * MacKinnon p-values and critical values from statsmodels (`mackinnonp`, `mackinnoncrit`, regression "c") next to the
    stdlib ones. The p-value surface is MacKinnon (1994) in both (the 2010 paper only re-estimates the critical values
    and adds finite-sample terms), so the two p-values agree to rounding; both are reported, with the difference.
"""

import hashlib
import json
import math
from datetime import date, timedelta
from operator import mul
from statistics import NormalDist

from . import packs, store
from .net import now_iso

ANN = 252
YEARS_DEFAULT = 3
SPLIT_DEFAULT = 0.7
ENTRY_DEFAULT = 2.0
EXIT_DEFAULT = 0.5
COST_DEFAULT = 10.0
WINDOW_DEFAULT = 120
MIN_OBS = 120
SCAN_MAX = 15
SCAN_CACHE = 2
JO_CAP = 8        # max VAR order tried for the Johansen lag choice
GR_CAP = 10       # max lags tried for Granger causality
JO_DET = 0        # Johansen deterministic term: unrestricted constant
_N = NormalDist()

# MacKinnon (2010), "Critical Values for Cointegration Tests", Queen's Economics WP 1227, Table 2 (constant, "τc"):
# [τ∞, β₁, β₂, β₃] for 1%, 5%, 10%; c(T) = τ∞ + β₁/T + β₂/T² + β₃/T³; N = number of variables (β₃ = 0 where the paper
# gives none). Same numbers as statsmodels' tau_c_2010 (test_pairs_packs compares them).
CRIT_C = {
    1: ((-3.43035, -6.5393, -16.786, -79.433), (-2.86154, -2.8903, -4.234, -40.040), (-2.56677, -1.5384, -2.809, 0.0)),
    2: ((-3.89644, -10.9519, -33.527, 0.0), (-3.33613, -6.1101, -6.823, 0.0), (-3.04445, -4.2412, -2.720, 0.0)),
}
# MacKinnon (1994) p-value surface (constant): τ*, τ_min, τ_max, small-p and large-p polynomial coefficients.
P_C = {
    1: (-1.61, -18.83, 2.74, (2.1659, 1.4412, 0.038269), (1.7339, 0.93202, -0.12745, -0.010368)),
    2: (-2.62, -18.86, 0.92, (2.92, 1.5012, 0.039796), (2.1945, 0.64695, -0.29198, -0.042377)),
}


# ---------------------------------------------------------------- linear algebra

def solve(A: list[list[float]], b: list[float]) -> list[float]:
    """Gaussian elimination with partial pivoting (small dense systems)."""
    n = len(b)
    M = [row[:] + [b[i]] for i, row in enumerate(A)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(M[r][c]))
        if abs(M[p][c]) < 1e-300:
            raise ValueError("matriz singular / singular matrix")
        M[c], M[p] = M[p], M[c]
        for r in range(c + 1, n):
            f = M[r][c] / M[c][c]
            if f:
                for k in range(c, n + 1):
                    M[r][k] -= f * M[c][k]
    x = [0.0] * n
    for r in range(n - 1, -1, -1):
        x[r] = (M[r][n] - sum(M[r][k] * x[k] for k in range(r + 1, n))) / M[r][r]
    return x


def ols_cols(y: list[float], X: list[list[float]]) -> dict:
    """OLS of y on the columns X (no implicit constant): coefficients, their t-stats, SSR, n, k."""
    k, n = len(X), len(y)
    xtx = [[sum(map(mul, X[i], X[j])) for j in range(k)] for i in range(k)]
    xty = [sum(map(mul, X[i], y)) for i in range(k)]
    b = solve(xtx, xty)
    fit = [sum(b[i] * X[i][t] for i in range(k)) for t in range(n)] if k else [0.0] * n
    resid = [a - f for a, f in zip(y, fit)]
    ssr = sum(r * r for r in resid)
    s2 = ssr / (n - k) if n > k else float("nan")
    tv = []
    for i in range(k):
        e = [0.0] * k
        e[i] = 1.0
        vii = solve(xtx, e)[i]
        se = math.sqrt(s2 * vii) if s2 > 0 and vii > 0 else 0.0
        tv.append(b[i] / se if se else None)
    return {"b": b, "t": tv, "ssr": ssr, "n": n, "k": k, "resid": resid}


def aic(ssr: float, n: int, k: int) -> float:
    """statsmodels OLS AIC: −2 llf + 2k, llf = −n/2 (ln 2π + ln(SSR/n) + 1)."""
    llf = -n / 2 * (math.log(2 * math.pi) + math.log(ssr / n) + 1) if ssr > 0 else math.inf
    return -2 * llf + 2 * k


def linreg(x: list[float], y: list[float]) -> dict:
    """y = α + β x by OLS (closed form): α, β, residuals, R²."""
    n = len(x)
    mx, my = sum(x) / n, sum(y) / n
    sxx = sum((a - mx) ** 2 for a in x)
    if sxx <= 0:
        raise ValueError("série sem variação / series with no variation")
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    beta = sxy / sxx
    alpha = my - beta * mx
    resid = [b - alpha - beta * a for a, b in zip(x, y)]
    syy = sum((b - my) ** 2 for b in y)
    return {"alpha": alpha, "beta": beta, "resid": resid,
            "r2": 1 - sum(r * r for r in resid) / syy if syy > 0 else None}


def rolling_beta(x: list[float], y: list[float], window: int) -> list[float | None]:
    """OLS β of y on x over the trailing `window` points (running sums); None until the window fills."""
    out: list[float | None] = []
    sx = sy = sxx = sxy = 0.0
    for i, (a, b) in enumerate(zip(x, y)):
        sx += a
        sy += b
        sxx += a * a
        sxy += a * b
        if i >= window:
            a0, b0 = x[i - window], y[i - window]
            sx -= a0
            sy -= b0
            sxx -= a0 * a0
            sxy -= a0 * b0
        if i >= window - 1:
            den = sxx - sx * sx / window
            out.append((sxy - sx * sy / window) / den if den > 1e-15 else None)
        else:
            out.append(None)
    return out


# ---------------------------------------------------------------- ADF / Engle–Granger

def mackinnon_crit(N: int, nobs: int) -> dict:
    return {lab: t0 + b1 / nobs + b2 / nobs ** 2 + b3 / nobs ** 3
            for lab, (t0, b1, b2, b3) in zip(("1%", "5%", "10%"), CRIT_C[N])}


def mackinnon_p(stat: float, N: int) -> float:
    star, lo, hi, small, large = P_C[N]
    if stat > hi:
        return 1.0
    if stat < lo:
        return 0.0
    coef = small if stat <= star else large
    return _N.cdf(sum(c * stat ** i for i, c in enumerate(coef)))


def adf(x: list[float], constant: bool = False, maxlag: int | None = None) -> dict:
    """Augmented Dickey–Fuller τ with AIC lag selection (statsmodels adfuller(autolag='AIC') conventions)."""
    nobs = len(x)
    if nobs < 20:
        raise ValueError("série curta para ADF / series too short for ADF")
    dx = [b - a for a, b in zip(x, x[1:])]
    ntrend = 1 if constant else 0
    if maxlag is None:
        maxlag = int(math.ceil(12 * (nobs / 100) ** 0.25))
        maxlag = max(0, min(nobs // 2 - ntrend - 1, maxlag))

    def design(p: int, start: int):
        # rows t = start…len(dx)−1: y = Δx_t; columns e_{t} level (x[t]), Δx_{t−1..t−p}, [constant]
        y = dx[start:]
        cols = [x[start:len(dx)]] + [dx[start - i:len(dx) - i] for i in range(1, p + 1)]
        if constant:
            cols.append([1.0] * len(y))
        return y, cols

    # candidate lags on a common sample (first maxlag rows dropped)
    y, cols = design(maxlag, maxlag)
    k_all = len(cols)
    xtx = [[sum(map(mul, cols[i], cols[j])) for j in range(k_all)] for i in range(k_all)]
    xty = [sum(map(mul, c, y)) for c in cols]
    yy = sum(v * v for v in y)
    n = len(y)
    best = None
    for p in range(0, maxlag + 1):
        idx = list(range(p + 1)) + ([k_all - 1] if constant else [])
        A = [[xtx[i][j] for j in idx] for i in idx]
        bv = [xty[i] for i in idx]
        try:
            coef = solve(A, bv)
        except ValueError:
            continue
        ssr = max(yy - sum(c * v for c, v in zip(coef, bv)), 1e-300)
        ic = aic(ssr, n, len(idx))
        if best is None or ic < best[0]:
            best = (ic, p)
    if best is None:
        raise ValueError("ADF: regressão singular / ADF: singular regression")
    p = best[1]
    y, cols = design(p, p)
    r = ols_cols(y, cols)
    stat = r["t"][0]
    if stat is None:
        raise ValueError("ADF: resíduos nulos / ADF: null residuals")
    return {"stat": stat, "lag": p, "maxlag": maxlag, "nobs": r["n"], "gamma": r["b"][0], "aic": best[0]}


def engle_granger(y: list[float], x: list[float]) -> dict:
    """y = α + β x, ADF (no constant) on the residuals; MacKinnon N = 2 critical values and p-value."""
    lr = linreg(x, y)
    a = adf(lr["resid"], constant=False)
    return {"alpha": lr["alpha"], "beta": lr["beta"], "r2": lr["r2"], "resid": lr["resid"], "stat": a["stat"],
            "lag": a["lag"], "maxlag": a["maxlag"], "nobs": len(y), "crit": mackinnon_crit(2, len(y) - 1),
            "pvalue": mackinnon_p(a["stat"], 2)}


def half_life(s: list[float]) -> dict:
    """AR(1) Δs_t = a + b s_{t−1}: b, half-life −ln 2 / ln(1+b) sessions, OU θ = −ln(1+b) (None unless −1 < b < 0)."""
    lr = linreg(s[:-1], [q - p for p, q in zip(s, s[1:])])
    b = lr["beta"]
    if -1 < b < 0:
        theta = -math.log(1 + b)
        return {"b": b, "half_life": math.log(2) / theta, "theta": theta}
    return {"b": b, "half_life": None, "theta": None}


# ---------------------------------------------------------------- extras (analysis pack)

def granger_f(y: list[float], x: list[float], p: int, start: int | None = None) -> dict:
    """F-test that p lags of x add nothing to y_t = c + Σ a_i y_{t−i} + Σ b_i x_{t−i} + u (stdlib OLS).
    Rows t = start…n−1 (default p). F = ((SSR_r − SSR_u)/p) / (SSR_u/(n_obs − 2p − 1)), df = (p, n_obs − 2p − 1)."""
    n = len(y)
    start = p if start is None else start
    rows = list(range(start, n))
    yy = [y[t] for t in rows]
    one = [1.0] * len(rows)
    own = [[y[t - i] for t in rows] for i in range(1, p + 1)]
    oth = [[x[t - i] for t in rows] for i in range(1, p + 1)]
    ru = ols_cols(yy, [one] + own + oth)
    rr = ols_cols(yy, [one] + own)
    df2 = len(rows) - 2 * p - 1
    if df2 < 1 or ru["ssr"] <= 0:
        raise ValueError("Granger: amostra curta / Granger: sample too short")
    f = ((rr["ssr"] - ru["ssr"]) / p) / (ru["ssr"] / df2)
    return {"lags": p, "F": f, "df1": p, "df2": df2, "nobs": len(rows), "ssr_r": rr["ssr"], "ssr_u": ru["ssr"]}


def granger_lag(y: list[float], x: list[float], cap: int, ic: str = "aic") -> int:
    """Lag p in 1…cap minimising AIC (or BIC) of the unrestricted regression, all candidates on a common sample."""
    n = len(y)
    cap = max(1, min(cap, (n - 5) // 4))
    rows = list(range(cap, n))
    yy = [y[t] for t in rows]
    best = None
    for p in range(1, cap + 1):
        cols = [[1.0] * len(rows)] + [[y[t - i] for t in rows] for i in range(1, p + 1)] + [[x[t - i] for t in rows] for i in range(1, p + 1)]
        r = ols_cols(yy, cols)
        k = 2 * p + 1
        val = aic(r["ssr"], r["n"], k) if ic == "aic" else r["n"] * math.log(r["ssr"] / r["n"]) + k * math.log(r["n"])
        if best is None or val < best[0]:
            best = (val, p)
    return best[1]


def granger(ra: list[float], rb: list[float], cap: int = GR_CAP, ic: str = "aic", lags: int | None = None) -> dict:
    """Both directions on stationary series (log returns). `a_to_b`: does A help predict B?"""
    packs.require("analysis")
    from scipy.stats import f as fdist
    out = {}
    for key, (y, x) in (("a_to_b", (rb, ra)), ("b_to_a", (ra, rb))):
        p = lags or granger_lag(y, x, cap, ic)
        g = granger_f(y, x, p)
        g["pvalue"] = float(fdist.sf(g["F"], g["df1"], g["df2"]))
        g["reject_5"] = g["pvalue"] < 0.05
        out[key] = g
    return out | {"ic": ic, "cap": cap, "series": "log returns"}


def _johansen_k0(data, det_order: int):
    """Johansen trace / max-eig for a VAR(1) in levels (no lagged differences), numpy. R0 = Δy_t, R1 = y_{t−1}, both
    demeaned when det_order = 0 (unrestricted constant); S_ij = R_i'R_j / T; λ = eigenvalues of S11⁻¹ S10 S00⁻¹ S01;
    trace_r = −T Σ_{i>r} ln(1 − λ_i), maxeig_r = −T ln(1 − λ_{r+1}); eigenvectors scaled to v'S11 v = 1. Critical
    values: the same statsmodels tables (MacKinnon–Haug–Michelis 1999) as for k ≥ 1."""
    import numpy as np
    from types import SimpleNamespace
    from statsmodels.tsa.coint_tables import c_sja, c_sjt
    x = np.asarray(data, dtype=float)
    r0, r1 = np.diff(x, axis=0), x[:-1]
    if det_order == 0:
        r0, r1 = r0 - r0.mean(0), r1 - r1.mean(0)
    T, p = r0.shape
    s00, s11, s01 = r0.T @ r0 / T, r1.T @ r1 / T, r0.T @ r1 / T
    lam, vec = np.linalg.eig(np.linalg.solve(s11, s01.T @ np.linalg.solve(s00, s01)))
    order = np.argsort(-lam.real)
    lam, vec = lam.real[order], vec.real[:, order]
    vec = vec / np.sqrt(np.einsum("ij,jk,ki->i", vec.T, s11, vec))
    lr1 = np.array([-T * np.log(1 - lam[i:]).sum() for i in range(p)])
    lr2 = -T * np.log(1 - lam)
    cvm = np.array([c_sja(p - i, det_order) for i in range(p)])
    cvt = np.array([c_sjt(p - i, det_order) for i in range(p)])
    return SimpleNamespace(eig=lam, evec=vec, lr1=lr1, lr2=lr2, cvt=cvt, cvm=cvm)


def johansen(la: list[float], lb: list[float], det_order: int = JO_DET, k_ar_diff: int | None = None,
             maxlags: int = JO_CAP, ic: str = "aic") -> dict:
    """Johansen trace / max-eigenvalue tests for (ln A, ln B). Lag order by VAR(levels) `ic` up to `maxlags`."""
    packs.require("analysis")
    import warnings
    import numpy as np
    from statsmodels.tsa.api import VAR
    from statsmodels.tsa.vector_ar.vecm import coint_johansen
    data = np.column_stack([la, lb])
    n = len(la)
    chosen = None
    if k_ar_diff is None:
        top = max(1, min(maxlags, (n - 1) // 10))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            chosen = int(VAR(data).select_order(maxlags=top).selected_orders[ic])
        k_ar_diff = max(chosen - 1, 0)
    # statsmodels 0.15 `coint_johansen` with k_ar_diff = 0 pairs Δy_t with the level y_t instead of y_{t−1} (lx =
    # endog[:n][1:]), which gives a wrong statistic; for k_ar_diff ≥ 1 the pairing is y_{t−k} and correct (checked by
    # hand in test_pairs_packs). So k_ar_diff = 0 is computed here (_johansen_k0), k ≥ 1 by statsmodels.
    if k_ar_diff == 0 and det_order in (-1, 0):
        res = _johansen_k0(data, det_order)
    else:
        if k_ar_diff == 0:
            k_ar_diff = 1
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", np.exceptions.ComplexWarning)
            res = coint_johansen(data, det_order, k_ar_diff)
    if abs(np.imag(res.eig)).max() > 1e-10 or abs(np.imag(res.evec)).max() > 1e-10:
        raise ValueError("Johansen: autovalores complexos / Johansen: complex eigenvalues")
    eig, evec = np.real(res.eig), np.real(res.evec)
    lr1, lr2, cvt, cvm = (np.asarray(v, dtype=float) for v in (res.lr1, res.lr2, res.cvt, res.cvm))
    rank = 0
    while rank < 2 and lr1[rank] > cvt[rank, 1]:
        rank += 1
    rank_max = 0
    while rank_max < 2 and lr2[rank_max] > cvm[rank_max, 1]:
        rank_max += 1
    v = evec[:, 0] / evec[0, 0]
    rows = [{"h0": f"r ≤ {r}" if r else "r = 0", "eig": float(eig[r]), "trace": float(lr1[r]), "trace_cv": [float(c) for c in cvt[r]],
             "trace_reject_5": bool(lr1[r] > cvt[r, 1]), "maxeig": float(lr2[r]), "maxeig_cv": [float(c) for c in cvm[r]],
             "maxeig_reject_5": bool(lr2[r] > cvm[r, 1])} for r in range(2)]
    return {"det_order": det_order, "k_ar_diff": k_ar_diff, "var_order": chosen, "ic": ic, "maxlags": maxlags,
            "nobs": n - k_ar_diff - 1, "levels": [90, 95, 99], "rows": rows, "rank": rank, "rank_maxeig": rank_max, "vector_identified": rank >= 1,
            "vector": [float(v[0]), float(v[1])], "beta": float(-v[1])}


def mackinnon_compare(stat: float, N_total: int, nobs: int) -> dict:
    """Engle–Granger/ADF statistic against statsmodels' MacKinnon p and critical values (regression "c").
    `N_total` = variables in the regression (2 = pair, 1 = plain ADF), statsmodels' own N."""
    packs.require("analysis")
    from statsmodels.tsa.adfvalues import mackinnoncrit, mackinnonp
    p_sm = float(mackinnonp(stat, regression="c", N=N_total))
    crit = mackinnoncrit(N=N_total, regression="c", nobs=nobs)
    p_own = mackinnon_p(stat, N_total)
    own = mackinnon_crit(N_total, nobs)
    return {"stat": stat, "N": N_total, "nobs": nobs, "p_statsmodels": p_sm, "p_stdlib": p_own,
            "p_diff": p_sm - p_own, "differ": abs(p_sm - p_own) > 5e-4,
            "crit_statsmodels": {k: float(c) for k, c in zip(("1%", "5%", "10%"), crit)}, "crit_stdlib": own}


def extras_block(la: list[float], lb: list[float], eg: dict, oos_stat: float | None, n_oos: int) -> dict:
    """Everything the analysis pack adds, on the in-sample window (la, lb already cut). Each part fails alone."""
    out: dict = {"window": "in-sample", "n": len(la)}
    try:
        j = johansen(la, lb)
        j["beta_eg"] = eg["beta"]
        j["beta_diff"] = j["beta"] - eg["beta"]
        out["johansen"] = j
    except Exception as e:  # noqa: BLE001 - a failed part must not hide the others
        out["johansen"] = {"error": str(e)}
    try:
        ra = [b - a for a, b in zip(la, la[1:])]
        rb = [b - a for a, b in zip(lb, lb[1:])]
        out["granger"] = granger(ra, rb)
        out["granger"]["caveat"] = [
            "F homocedástico: com retornos de volatilidade agrupada (GARCH) rejeita H0 demais (≈10% no nível nominal de 5%); leia p-valores próximos de 5% com cautela.",
            "Homoskedastic F: with volatility-clustered (GARCH) returns it over-rejects (≈10% at a nominal 5%); read p-values near 5% with caution."]
        jr = out["johansen"].get("rank") if isinstance(out.get("johansen"), dict) else None
        out["granger"]["ecm_hint"] = bool(jr and jr >= 1)
        if out["granger"]["ecm_hint"]:
            out["granger"]["ecm_note"] = [
                "Johansen achou cointegração: o Granger só em retornos omite o termo de correção de erro; o modelo adequado seria um VECM.",
                "Johansen found cointegration: returns-only Granger omits the error-correction term; a VECM would be the right model."]
    except Exception as e:  # noqa: BLE001
        out["granger"] = {"error": str(e)}
    try:
        mk = {"eg": mackinnon_compare(eg["stat"], 2, eg["nobs"] - 1)}
        if oos_stat is not None:
            mk["oos"] = mackinnon_compare(oos_stat, 1, n_oos - 1)
        out["mackinnon"] = mk
    except Exception as e:  # noqa: BLE001
        out["mackinnon"] = {"error": str(e)}
    return out


# ---------------------------------------------------------------- back-test

def simulate(dates: list[str], z: list[float], ra: list[float], rb: list[float], beta: float, entry: float,
             exit_: float, cost_bps: float) -> dict:
    """z[t], ra[t], rb[t] on dates[t] (ra/rb: simple return from t−1 to t; ra[0] unused). The position decided at the
    close of t earns t+1; one change per close. Returns the daily strategy returns (from dates[1]), the positions held
    and the trade list."""
    wa, wb = 1 / (1 + abs(beta)), beta / (1 + abs(beta))
    fee = cost_bps / 1e4
    pos, rets, held, trades, cur, pending = 0, [], [], [], None, 0.0
    last = len(dates) - 1
    for t in range(len(dates)):
        if t > 0:
            r = pos * (wa * ra[t] - wb * rb[t]) - pending
            pending = 0.0
            rets.append(r)
            held.append(pos)
            if cur is not None:
                cur["g"] *= 1 + r
        new = pos
        if pos == 0 and t < last:
            new = -1 if z[t] > entry else 1 if z[t] < -entry else 0
        elif (pos < 0 and (z[t] < exit_ or t == last)) or (pos > 0 and (z[t] > -exit_ or t == last)):
            new = 0
        if new == pos:
            continue
        if new == 0:                   # exit at this close (t ≥ 1: the entry was at an earlier close)
            g = cur["g"] / (1 + rets[-1])
            rets[-1] -= fee
            trades.append({"entry": cur["entry"], "exit": dates[t], "side": cur["side"], "z_entry": cur["z_entry"],
                           "z_exit": z[t], "days": t - cur["i"], "ret": g * (1 + rets[-1]) - 1,
                           "forced": t == last and not (z[t] < exit_ if pos < 0 else z[t] > -exit_)})
            cur = None
        else:
            if rets:
                rets[-1] -= fee
                g0 = 1 - fee
            else:
                pending, g0 = fee, 1.0    # entry at the first close: the fee comes out of the next return
            cur = {"entry": dates[t], "side": "long" if new > 0 else "short", "z_entry": z[t], "i": t, "g": g0}
        pos = new
    return {"rets": rets, "pos": held, "trades": trades}


def metrics(rets: list[float], held: list[int], trades: list[dict]) -> dict:
    n = len(rets)
    eq, peak, mdd = 1.0, 1.0, 0.0
    for r in rets:
        eq *= 1 + r
        peak = max(peak, eq)
        mdd = min(mdd, eq / peak - 1)
    mu = sum(rets) / n if n else 0.0
    sd = math.sqrt(sum((r - mu) ** 2 for r in rets) / (n - 1)) if n > 1 else 0.0
    wins = [t for t in trades if t["ret"] > 0]
    return {"n": n, "total": eq - 1, "cagr": eq ** (ANN / n) - 1 if n and eq > 0 else None,
            "vol": sd * math.sqrt(ANN), "sharpe": mu / sd * math.sqrt(ANN) if sd else None, "max_dd": mdd,
            "trades": len(trades), "win_rate": len(wins) / len(trades) if trades else None,
            "avg_days": sum(t["days"] for t in trades) / len(trades) if trades else None,
            "exposure": sum(1 for p in held if p) / len(held) if held else None}


# ---------------------------------------------------------------- analysis

def align(a: dict[str, float], b: dict[str, float], since: str) -> tuple[list[str], list[float], list[float]]:
    ds = sorted(d for d in a.keys() & b.keys() if d >= since and a[d] and b[d] and a[d] > 0 and b[d] > 0)
    return ds, [a[d] for d in ds], [b[d] for d in ds]


def analyse(dates: list[str], pa: list[float], pb: list[float], split: float = SPLIT_DEFAULT, entry: float = ENTRY_DEFAULT,
            exit_: float = EXIT_DEFAULT, cost_bps: float = COST_DEFAULT, window: int = WINDOW_DEFAULT, extras_on: bool = True) -> dict:
    n = len(dates)
    if n < MIN_OBS:
        raise ValueError(f"poucos pregões em comum: {n} (mínimo {MIN_OBS}) / too few common trading days: {n} (minimum {MIN_OBS})")
    la, lb = [math.log(x) for x in pa], [math.log(x) for x in pb]
    k = max(60, min(n - 30, int(round(n * split))))
    eg = engle_granger(la[:k], lb[:k])
    alpha, beta = eg["alpha"], eg["beta"]
    spread = [ya - alpha - beta * xb for ya, xb in zip(la, lb)]
    ins = spread[:k]
    sd = math.sqrt(sum(s * s for s in ins) / (k - 1))
    if sd <= 0:
        raise ValueError("spread sem variação / spread with no variation")
    z = [s / sd for s in spread]
    hl = half_life(ins)
    oos = None
    if n - k >= 30:
        try:
            o = adf(spread[k:], constant=True)
            oos = {"stat": o["stat"], "lag": o["lag"], "nobs": n - k, "crit": mackinnon_crit(1, n - k - 1),
                   "pvalue": mackinnon_p(o["stat"], 1)}
        except ValueError:
            oos = None
    extras = None
    if extras_on and packs.available("analysis"):
        extras = extras_block(la[:k], lb[:k], eg, oos["stat"] if oos else None, n - k)
    ra = [0.0] + [b / a - 1 for a, b in zip(pa, pa[1:])]
    rb = [0.0] + [b / a - 1 for a, b in zip(pb, pb[1:])]
    sims = {}
    for lab, lo, hi in (("is", 0, k), ("oos", k - 1, n)):
        if hi - lo < 3:
            continue
        sim = simulate(dates[lo:hi], z[lo:hi], [0.0] + ra[lo + 1:hi], [0.0] + rb[lo + 1:hi], beta, entry, exit_, cost_bps)
        eq, acc = [], 1.0
        for r in sim["rets"]:
            acc *= 1 + r
            eq.append(round(acc, 6))
        for tr in sim["trades"]:
            tr["sample"] = lab
        sims[lab] = {"metrics": metrics(sim["rets"], sim["pos"], sim["trades"]), "dates": dates[lo + 1:hi], "equity": eq,
                     "trades": sim["trades"]}
    rbeta = rolling_beta(lb, la, window)
    ret_a, ret_b = ra[1:], rb[1:]
    ma, mb = sum(ret_a) / len(ret_a), sum(ret_b) / len(ret_b)
    va = sum((x - ma) ** 2 for x in ret_a)
    vb = sum((x - mb) ** 2 for x in ret_b)
    rho = sum((x - ma) * (y - mb) for x, y in zip(ret_a, ret_b)) / math.sqrt(va * vb) if va > 0 and vb > 0 else None
    zn = z[-1]
    state = "short" if zn > entry else "long" if zn < -entry else "exit" if abs(zn) < exit_ else "hold"
    return {"n": n, "split_index": k, "split_date": dates[k], "start": dates[0], "end": dates[-1],
            "alpha": alpha, "beta": beta, "r2": eg["r2"],
            "eg": {"stat": eg["stat"], "lag": eg["lag"], "maxlag": eg["maxlag"], "nobs": eg["nobs"], "crit": eg["crit"],
                   "pvalue": eg["pvalue"], "cointegrated_5": eg["pvalue"] < 0.05},
            "oos_adf": oos, "extras": extras, "needs_pack": None if extras is not None or not extras_on else "analysis",
            "half_life": hl["half_life"], "ar_b": hl["b"], "theta": hl["theta"],
            "sd": sd, "z_now": zn, "signal": state, "corr_returns": rho,
            "dates": dates, "z": [round(x, 4) for x in z], "spread": [round(x, 6) for x in spread],
            "rolling_beta": [None if x is None else round(x, 5) for x in rbeta], "window": window,
            "norm_a": [round(x / pa[0] * 100, 4) for x in pa], "norm_b": [round(x / pb[0] * 100, 4) for x in pb],
            "backtest": sims, "params": {"split": split, "entry": entry, "exit": exit_, "cost_bps": cost_bps}}


def scan_pair(da: dict[str, float], db: dict[str, float], since: str) -> dict | None:
    ds, pa, pb = align(da, db, since)
    if len(ds) < MIN_OBS:
        return None
    la, lb = [math.log(x) for x in pa], [math.log(x) for x in pb]
    best = None
    for y, x, flip in ((la, lb, False), (lb, la, True)):
        try:
            eg = engle_granger(y, x)
        except ValueError:
            continue
        if best is None or eg["pvalue"] < best[0]["pvalue"]:
            best = (eg, flip)
    if best is None:
        return None
    eg, flip = best
    hl = half_life(eg["resid"])
    sd = math.sqrt(sum(r * r for r in eg["resid"]) / (len(eg["resid"]) - 1))
    ra = [b / a - 1 for a, b in zip(pa, pa[1:])]
    rb = [b / a - 1 for a, b in zip(pb, pb[1:])]
    ma, mb = sum(ra) / len(ra), sum(rb) / len(rb)
    va, vb = sum((x - ma) ** 2 for x in ra), sum((x - mb) ** 2 for x in rb)
    rho = sum((x - ma) * (y - mb) for x, y in zip(ra, rb)) / math.sqrt(va * vb) if va > 0 and vb > 0 else None
    return {"flip": flip, "beta": eg["beta"], "stat": eg["stat"], "pvalue": min(1.0, 2 * eg["pvalue"]),
            "pvalue_raw": eg["pvalue"], "lag": eg["lag"],
            "half_life": hl["half_life"], "z_now": eg["resid"][-1] / sd if sd else None, "corr_returns": rho,
            "n": len(ds), "start": ds[0], "end": ds[-1]}


def scan(series: dict[str, dict[str, float]], since: str) -> list[dict]:
    names = sorted(series)
    out = []
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            a, b = names[i], names[j]
            r = scan_pair(series[a], series[b], since)
            if r is None:
                continue
            y, x = (b, a) if r.pop("flip") else (a, b)
            out.append({"a": y, "b": x, **r})
    out.sort(key=lambda r: (r["pvalue"], r["half_life"] if r["half_life"] is not None else math.inf))
    for k, r in enumerate(out, 1):
        r["rank"] = k
    return out


# ---------------------------------------------------------------- handlers

def load_series(tickers: list[str]) -> tuple[dict[str, dict], dict[str, str], dict[str, str]]:
    """corrmap.load_closes (parallel), then one serial retry of the tickers that hit a locked sqlite store (a fresh
    store migrating in several threads at once)."""
    from . import corrmap
    closes, errors, sources = corrmap.load_closes(tickers)
    again = [t for t, e in errors.items() if "locked" in e]
    if again:
        c2, e2, s2 = corrmap.load_closes(again, workers=1)
        closes.update(c2)
        sources.update(s2)
        for t in again:
            errors.pop(t, None)
        errors.update(e2)
    return closes, errors, sources


def _float(q, key, default, lo, hi) -> float:
    raw = (q.get(key) or "").strip().replace(",", ".").rstrip("%")
    if not raw:
        return default
    try:
        x = float(raw)
    except ValueError:
        raise ValueError(f"{key}: número inválido / {key}: invalid number") from None
    if not lo <= x <= hi:
        raise ValueError(f"{key} entre {lo:g} e {hi:g} / {key} between {lo:g} and {hi:g}")
    return x


def _since(q) -> tuple[int, str]:
    years = int(_float(q, "years", YEARS_DEFAULT, 1, 15))
    return years, (date.today() - timedelta(days=round(365.25 * years))).isoformat()


def h_pair(q):
    """PAIR cointegration of two securities: OLS and rolling hedge ratio, Engle–Granger ADF (MacKinnon p), half-life,
    spread z-score and an entry/exit back-test split in- vs out-of-sample.

    GET /api/pair?a=PETR4&b=PETR3&years=3&split=70&entry=2&exit=0.5&cost=10&window=120"""
    from .corrmap import parse_tickers
    a, b = (parse_tickers(q.get("a"), 1) or [""])[0], (parse_tickers(q.get("b"), 1) or [""])[0]
    if not a or not b:
        raise ValueError("informe a e b (ex.: a=PETR4&b=PETR3) / enter a and b (e.g. a=PETR4&b=PETR3)")
    if a == b:
        raise ValueError("a e b iguais / a and b are equal")
    years, since = _since(q)
    split = _float(q, "split", SPLIT_DEFAULT * 100, 30, 95) / 100
    entry = _float(q, "entry", ENTRY_DEFAULT, 0.5, 5)
    exit_ = _float(q, "exit", EXIT_DEFAULT, 0, 3)
    if exit_ >= entry:
        raise ValueError("exit deve ser menor que entry / exit must be less than entry")
    cost = _float(q, "cost", COST_DEFAULT, 0, 200)
    window = int(_float(q, "window", WINDOW_DEFAULT, 20, 750))
    closes, errors, sources = load_series([a, b])
    for t in (a, b):
        if t not in closes:
            raise LookupError(f"{t}: {errors.get(t) or 'sem preços / no prices'}")
    ds, pa, pb = align(closes[a], closes[b], since)
    res = analyse(ds, pa, pb, split, entry, exit_, cost, window)
    return {"a": a, "b": b, "years": years, "sources": [sources.get(a), sources.get(b)], "computed_at": now_iso(), **res}


def h_pair_scan(q):
    """PAIR SCAN: Engle–Granger test of every pair in a list (both directions), ranked by p-value then half-life.

    GET /api/pair/scan?tickers=PETR4,PETR3,VALE3&years=3  (≤ 15 tickers)"""
    from .corrmap import parse_tickers
    tickers = parse_tickers(q.get("tickers"), 100)
    if len(tickers) < 2:
        raise ValueError("informe ao menos 2 tickers (tickers=PETR4,PETR3,…) / enter at least 2 tickers (tickers=PETR4,PETR3,…)")
    if len(tickers) > SCAN_MAX:
        raise ValueError(f"no máximo {SCAN_MAX} tickers ({SCAN_MAX * (SCAN_MAX - 1) // 2} pares) / at most {SCAN_MAX} tickers ({SCAN_MAX * (SCAN_MAX - 1) // 2} pairs)")
    years, since = _since(q)
    closes, errors, sources = load_series(tickers)
    sig = json.dumps([years, since] + [[t, max(c), len(c), c[max(c)]] for t, c in sorted(closes.items())])
    key = f"pairscan:v{SCAN_CACHE}:" + hashlib.sha1(sig.encode()).hexdigest()
    hit = store.kv_get(key)
    if hit:
        old = json.loads(hit)
        if old.get("sig") == sig:
            return old["data"] | {"errors": errors, "cached": True}
    pairs = scan({t: c for t, c in closes.items()}, since)
    n_tested = len(closes) * (len(closes) - 1) // 2
    data = {"tickers": tickers, "years": years, "pairs": pairs, "tested": n_tested, "valid": len(pairs),
            "expected_false_5": round(0.05 * len(pairs), 1), "sources": sources, "computed_at": now_iso()}
    store.kv_set(key, json.dumps({"sig": sig, "data": data}, ensure_ascii=False))
    return data | {"errors": errors, "cached": False}


ROUTES_GET = [
    (r"^/api/pair$", h_pair),
    (r"^/api/pair/scan$", h_pair_scan),
]
