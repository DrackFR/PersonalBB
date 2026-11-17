"""Univariate forecasting (FCST) on any SERIES id (SGS:, FRED:, WB:, DBN:, … through app._series) or any security's
close (the CHART / BETA price path, stats_api.closes), stdlib only — the capabilities of statsmodels / functime /
gluonts' classical models ported without numpy.

Frequency is detected from the median gap between observations (D ≤ 4 days < W ≤ 10 < M ≤ 45 < Q ≤ 140 < A) and sets
the seasonal period m (M 12, Q 4, W 52 with ≥ 3 years, D and A none). LOG fits every model on ln y (prices: the
default) and maps forecasts back with exp (the median of a log-normal forecast) — intervals stay positive.

Models (all fitted on the same y):
  NAIVE  y_T;  SNAIVE  y_{T+h−m(k+1)};  DRIFT  y_T + h (y_T − y_1)/(T − 1)  — intervals σ√h, σ√(k+1), σ√(h(1+h/T))
         with σ the RMS of the one-step residuals (Hyndman & Athanasopoulos, FPP3 §5.5).
  ETS with additive errors (Hyndman et al. 2008, error-correction form): SES (A,N,N), Holt (A,A,N), damped Holt
         (A,Ad,N), seasonal (A,N,A), Holt–Winters additive (A,A,A), damped (A,Ad,A), multiplicative seasonality
         (A,A,M), damped (A,Ad,M). Smoothing parameters and the initial level / slope minimise the SSE by Nelder–Mead
         (0 < α < 1, 0 < β < α, 0 < γ < 1 − α, 0.80 ≤ φ ≤ 0.98); seasonal initial states by the classical heuristic
         (first two seasons). AICc = n ln(2π SSE/n) + n + 2k(n/(n−k−1)), k = parameters + initial states + σ²;
         "ETS" is the lowest AICc. Intervals: analytic for the linear (additive-seasonal) class,
         σ²_h = σ²[1 + Σ_{j<h} c_j²], c_j = α + βφ_j + γ·1{j ≡ 0 mod m}; multiplicative seasonality by simulation
         (bootstrap of the in-sample residuals, 600 paths).
  ARIMA(p,d,q)(P,D,Q)_m by conditional sum of squares (CSS, Box & Jenkins) with stationarity / invertibility enforced
         through the partial-autocorrelation parametrisation (Monahan 1984; Jones 1980), started from Hannan–Rissanen
         and refined by Nelder–Mead. d by repeated KPSS (level, 5 %; Kwiatkowski et al. 1992, short Newey–West lag
         ⌊4(n/100)^¼⌋), D = 1 when the seasonal strength F_s > 0.64 (Wang, Smith & Hyndman 2006 — forecast::nsdiffs),
         orders by the Hyndman–Khandakar stepwise search on AICc (p, q ≤ 3, P, Q ≤ 1), a mean/drift when d + D ≤ 1.
         Intervals from the ψ-weights of the full model (differencing included). ADF (constant, ⌊(n−1)^⅓⌋ lags,
         MacKinnon 1994 p-value) is reported next to KPSS.
  THETA  Assimakopoulos & Nikolopoulos (2000) in the Hyndman & Billah (2003) form: SES level + half the OLS slope,
         ŷ_{T+h} = ℓ_T + ½ b [h − 1 + 1/α − (1−α)^T/α]; seasonal data (lag-m autocorrelation significant at 90 %)
         deseasonalised multiplicatively first (classical decomposition). Intervals from SES (approximate).
  ENS    equal-weight combination of the best ETS, ARIMA and THETA (the M4 "Comb" benchmark idea); its bands are the
         mean of the members' bands (an approximation).

Back-test: rolling origin — up to 5 origins spaced ⌈h/2⌉ apart ending h before the last observation, every model
refitted at each origin (warm-started), errors on the original scale pooled over origins and horizons: MAE, RMSE,
MAPE (zeros skipped) and MASE (each origin scaled by the in-sample MAE of the seasonal naive). The default model shown
is the lowest back-test MASE.
Residual diagnostics: ACF up to 2m (24 at most, 20 for non-seasonal data) with ±1.96/√n, Ljung–Box Q (df = lags −
ARMA parameters).
Caveats: daily prices are close to a random walk — NAIVE / DRIFT are hard to beat and intervals matter more than the
line; models are fitted on the history only (no exogenous information); CSS ARIMA differs slightly from exact MLE.
"""

import math
import random
import threading
import time
from datetime import date, timedelta

from .optimiser import solve

PERIOD = {"D": 1, "W": 52, "M": 12, "Q": 4, "A": 1}
DEFAULT_H = {"D": 20, "W": 13, "M": 12, "Q": 8, "A": 5}
MAX_H = {"D": 250, "W": 104, "M": 60, "Q": 20, "A": 10}
MAX_OBS = {"D": 1000, "W": 520, "M": 360, "Q": 160, "A": 100}
Z80, Z95 = 1.2815515655446004, 1.959963984540054
SIMS = 600
CACHE_TTL = 6 * 3600

MODEL_NAMES = {  # id: (pt, en, family)
    "NAIVE": ("Ingênuo (random walk)", "Naive (random walk)", "Benchmark"),
    "SNAIVE": ("Ingênuo sazonal", "Seasonal naive", "Benchmark"),
    "DRIFT": ("Random walk com drift", "Random walk with drift", "Benchmark"),
    "SES": ("Suavização exponencial simples (A,N,N)", "Simple exponential smoothing (A,N,N)", "ETS"),
    "HOLT": ("Holt (A,A,N)", "Holt (A,A,N)", "ETS"),
    "HOLTD": ("Holt amortecido (A,Ad,N)", "Damped Holt (A,Ad,N)", "ETS"),
    "SEAS": ("Nível + sazonalidade (A,N,A)", "Level + seasonality (A,N,A)", "ETS"),
    "HWA": ("Holt–Winters aditivo (A,A,A)", "Holt–Winters additive (A,A,A)", "ETS"),
    "HWAD": ("Holt–Winters aditivo amortecido (A,Ad,A)", "Damped additive Holt–Winters (A,Ad,A)", "ETS"),
    "HWM": ("Holt–Winters multiplicativo (A,A,M)", "Holt–Winters multiplicative (A,A,M)", "ETS"),
    "HWMD": ("Holt–Winters multiplicativo amortecido (A,Ad,M)", "Damped multiplicative Holt–Winters (A,Ad,M)", "ETS"),
    "ARIMA": ("ARIMA automático", "Auto ARIMA", "ARIMA"),
    "THETA": ("Método Theta", "Theta method", "Theta"),
    "ENS": ("Combinação (ETS + ARIMA + Theta)", "Combination (ETS + ARIMA + Theta)", "Ensemble"),
}
ETS_SPECS = {  # id: (trend, damped, season)
    "SES": (False, False, None), "HOLT": (True, False, None), "HOLTD": (True, True, None),
    "SEAS": (False, False, "A"), "HWA": (True, False, "A"), "HWAD": (True, True, "A"),
    "HWM": (True, False, "M"), "HWMD": (True, True, "M"),
}


# ---------------------------------------------------------------- small numerics

def _mean(x):
    return sum(x) / len(x) if x else 0.0


def _var(x, ddof=1):
    n = len(x)
    if n <= ddof:
        return 0.0
    m = sum(x) / n
    return sum((v - m) ** 2 for v in x) / (n - ddof)


def _sig(x):
    x = max(-35.0, min(35.0, x))
    return 1.0 / (1.0 + math.exp(-x))


def _logit(p):
    p = min(max(p, 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


def norm_cdf(z):
    return 0.5 * math.erfc(-z / math.sqrt(2))


def _gammaincc(a: float, x: float) -> float:
    """Regularised upper incomplete gamma Q(a, x) (series below a + 1, Lentz continued fraction above)."""
    if x <= 0:
        return 1.0
    lead = -x + a * math.log(x) - math.lgamma(a)
    if x < a + 1:
        ap, s, d = a, 1.0 / a, 1.0 / a
        for _ in range(10000):
            ap += 1
            d *= x / ap
            s += d
            if abs(d) < abs(s) * 1e-16:
                break
        return max(0.0, 1.0 - s * math.exp(lead))
    tiny = 1e-300
    b = x + 1 - a
    c, d = 1 / tiny, 1 / b
    h = d
    for i in range(1, 10000):
        an = -i * (i - a)
        b += 2
        d = an * d + b
        d = tiny if abs(d) < tiny else d
        c = b + an / c
        c = tiny if abs(c) < tiny else c
        d = 1 / d
        de = d * c
        h *= de
        if abs(de - 1) < 1e-16:
            break
    return min(1.0, math.exp(lead) * h)


def chi2_sf(x: float, k: float) -> float:
    return _gammaincc(k / 2, x / 2)


def nelder_mead(f, x0, step=None, max_eval=600, ftol=1e-10, xtol=1e-9):
    """Minimise f from x0 (downhill simplex, standard coefficients 1, 2, ½, ½). Returns (x, f(x), evaluations)."""
    n = len(x0)
    if n == 0:
        return [], f([]), 1
    step = step or [0.5] * n

    def F(x):
        try:
            v = f(x)
        except (OverflowError, ValueError, ZeroDivisionError):
            return math.inf
        return v if v == v else math.inf
    pts = [list(x0)] + [[x0[j] + (step[j] if j == i else 0.0) for j in range(n)] for i in range(n)]
    vals = [F(p) for p in pts]
    evals = n + 1
    while evals < max_eval:
        order = sorted(range(n + 1), key=lambda i: vals[i])
        pts, vals = [pts[i] for i in order], [vals[i] for i in order]
        best, worst = vals[0], vals[-1]
        if (abs(worst - best) <= ftol * (abs(best) + 1e-30) + 1e-300 and
                max(abs(pts[i][j] - pts[0][j]) for i in range(1, n + 1) for j in range(n)) <= xtol):
            break
        c = [sum(p[j] for p in pts[:-1]) / n for j in range(n)]
        xw = pts[-1]
        xr = [c[j] + (c[j] - xw[j]) for j in range(n)]
        fr = F(xr)
        evals += 1
        if fr < vals[0]:
            xe = [c[j] + 2 * (c[j] - xw[j]) for j in range(n)]
            fe = F(xe)
            evals += 1
            pts[-1], vals[-1] = (xe, fe) if fe < fr else (xr, fr)
        elif fr < vals[-2]:
            pts[-1], vals[-1] = xr, fr
        else:
            if fr < worst:
                xc = [c[j] + 0.5 * (xr[j] - c[j]) for j in range(n)]
            else:
                xc = [c[j] + 0.5 * (xw[j] - c[j]) for j in range(n)]
            fc = F(xc)
            evals += 1
            if fc < min(fr, worst):
                pts[-1], vals[-1] = xc, fc
            else:
                b0 = pts[0]
                for i in range(1, n + 1):
                    pts[i] = [b0[j] + 0.5 * (pts[i][j] - b0[j]) for j in range(n)]
                    vals[i] = F(pts[i])
                evals += n
    i = min(range(n + 1), key=lambda k: vals[k])
    return pts[i], vals[i], evals


def ols(X: list[list[float]], y: list[float], ridge: float = 1e-10) -> tuple[list[float], float, list[list[float]]] | None:
    """Least squares through the normal equations: (β, SSE, X'X)."""
    k = len(X[0]) if X else 0
    if not k or len(X) <= k:
        return None
    xtx = [[0.0] * k for _ in range(k)]
    xty = [0.0] * k
    for row, yi in zip(X, y):
        for i in range(k):
            ri = row[i]
            if ri:
                xty[i] += ri * yi
                xr = xtx[i]
                for j in range(i, k):
                    xr[j] += ri * row[j]
    for i in range(k):
        for j in range(i):
            xtx[i][j] = xtx[j][i]
    scale = max(xtx[i][i] for i in range(k)) or 1.0
    A = [[v + (ridge * scale if i == j else 0.0) for j, v in enumerate(r)] for i, r in enumerate(xtx)]
    beta = solve(A, xty)
    if beta is None:
        return None
    sse = sum((yi - sum(b * x for b, x in zip(beta, row))) ** 2 for row, yi in zip(X, y))
    return beta, sse, xtx


def acf(x: list[float], nlags: int) -> list[float]:
    n = len(x)
    m = _mean(x)
    d = [v - m for v in x]
    c0 = sum(v * v for v in d) / n if n else 0.0
    if c0 <= 0:
        return [0.0] * nlags
    return [sum(d[t] * d[t - k] for t in range(k, n)) / n / c0 for k in range(1, nlags + 1)]


def ljung_box(x: list[float], lags: int, dof: int = 0) -> dict:
    n = len(x)
    lags = max(1, min(lags, n - 2))
    r = acf(x, lags)
    q = n * (n + 2) * sum(rk * rk / (n - k) for k, rk in enumerate(r, 1))
    df = max(1, lags - dof)
    return {"q": q, "df": df, "lags": lags, "p": chi2_sf(q, df)}


def _diff(x: list[float], lag: int = 1) -> list[float]:
    return [x[i] - x[i - lag] for i in range(lag, len(x))]


# ---------------------------------------------------------------- stationarity and seasonality tests

ADF_CV = {"1%": -3.43, "5%": -2.86, "10%": -2.57}       # constant, asymptotic (MacKinnon)
KPSS_CV = [(0.10, 0.347), (0.05, 0.463), (0.025, 0.574), (0.01, 0.739)]


def adf_pvalue(tau: float) -> float:
    """MacKinnon (1994) approximate p-value, regression with a constant, one variable (statsmodels' mackinnonp)."""
    if tau > 2.74:
        return 1.0
    if tau < -18.83:
        return 0.0
    if tau <= -1.61:
        z = 2.1659 + 1.4412 * tau + 0.038269 * tau * tau
    else:
        z = 1.7339 + 0.093202 * tau - 0.012745 * tau ** 2 - 0.0010368 * tau ** 3
    return norm_cdf(z)


def adf(y: list[float], lags: int | None = None) -> dict | None:
    """Augmented Dickey–Fuller with a constant: Δy_t = a + γ y_{t−1} + Σ δ_i Δy_{t−i}; τ = γ̂ / se(γ̂)."""
    n = len(y)
    if n < 12:
        return None
    k = int((n - 1) ** (1 / 3)) if lags is None else lags
    k = max(0, min(k, (n - 10) // 3))
    dy = _diff(y)
    X, Y = [], []
    for i in range(k, len(dy)):
        X.append([1.0, y[i]] + [dy[i - j] for j in range(1, k + 1)])
        Y.append(dy[i])
    fit = ols(X, Y)
    if not fit:
        return None
    beta, sse, xtx = fit
    s2 = sse / max(1, len(Y) - len(beta))
    col = solve(xtx, [0.0, 1.0] + [0.0] * k)
    if not col or col[1] <= 0 or s2 <= 0:
        return None
    tau = beta[1] / math.sqrt(s2 * col[1])
    return {"stat": tau, "p": adf_pvalue(tau), "lags": k, "cv": ADF_CV, "unit_root_rejected": tau < ADF_CV["5%"]}


def kpss(y: list[float], lags: int | None = None) -> dict | None:
    """KPSS level-stationarity test (Bartlett kernel, short lag ⌊4(n/100)^¼⌋). p interpolated in [0.01, 0.10]."""
    n = len(y)
    if n < 8:
        return None
    m = _mean(y)
    e = [v - m for v in y]
    s, eta = 0.0, 0.0
    for v in e:
        s += v
        eta += s * s
    eta /= n * n
    lag = int(4 * (n / 100) ** 0.25) if lags is None else lags
    lag = max(0, min(lag, n - 1))
    s2 = sum(v * v for v in e) / n
    for k in range(1, lag + 1):
        s2 += 2 / n * (1 - k / (lag + 1)) * sum(e[t] * e[t - k] for t in range(k, n))
    if s2 <= 0:
        return None
    stat = eta / s2
    if stat <= KPSS_CV[0][1]:
        p = 0.10
    elif stat >= KPSS_CV[-1][1]:
        p = 0.01
    else:
        p = 0.10
        for (p1, c1), (p2, c2) in zip(KPSS_CV, KPSS_CV[1:]):
            if c1 <= stat <= c2:
                p = p1 + (p2 - p1) * (stat - c1) / (c2 - c1)
                break
    return {"stat": stat, "p": p, "lags": lag, "cv": {"10%": 0.347, "5%": 0.463, "1%": 0.739},
            "stationarity_rejected": stat > 0.463}


def ndiffs(y: list[float], max_d: int = 2) -> int:
    d, x = 0, list(y)
    while d < max_d and len(x) > 12:
        k = kpss(x)
        if not k or not k["stationarity_rejected"]:
            break
        x = _diff(x)
        d += 1
    return d


def _ma_trend(y: list[float], m: int) -> list[float | None]:
    """Centred moving average of order m (2×m for even m): the trend of a classical decomposition."""
    n, out = len(y), [None] * len(y)
    h = m // 2
    for t in range(h, n - h):
        if m % 2:
            out[t] = sum(y[t - h:t + h + 1]) / m
        else:
            out[t] = (0.5 * y[t - h] + sum(y[t - h + 1:t + h]) + 0.5 * y[t + h]) / m
    return out


def seasonal_indices(y: list[float], m: int, mult: bool) -> list[float] | None:
    """Classical decomposition seasonal indices by phase (t mod m), normalised (sum 0 / mean 1)."""
    if m < 2 or len(y) < 2 * m + 1:
        return None
    tr = _ma_trend(y, m)
    by = [[] for _ in range(m)]
    for t, (v, c) in enumerate(zip(y, tr)):
        if c is None or (mult and c <= 0):
            continue
        by[t % m].append(v / c if mult else v - c)
    if any(not b for b in by):
        return None
    idx = [_mean(b) for b in by]
    if mult:
        mu = _mean(idx)
        return [v / mu for v in idx] if mu > 0 else None
    mu = _mean(idx)
    return [v - mu for v in idx]


def seasonal_strength(y: list[float], m: int) -> float | None:
    """F_s = max(0, 1 − Var(remainder) / Var(seasonal + remainder)), additive classical decomposition."""
    idx = seasonal_indices(y, m, False)
    if idx is None:
        return None
    tr = _ma_trend(y, m)
    det = [(t, v - c) for t, (v, c) in enumerate(zip(y, tr)) if c is not None]
    rem = [d - idx[t % m] for t, d in det]
    vd = _var([d for _, d in det])
    return max(0.0, 1 - _var(rem) / vd) if vd > 0 else 0.0


def seasonal_acf_significant(y: list[float], m: int) -> bool:
    """Lag-m autocorrelation outside the 90 % band with Bartlett's variance (the Theta deseasonalisation test)."""
    n = len(y)
    if m < 2 or n < 3 * m:
        return False
    r = acf(y, m)
    lim = 1.645 * math.sqrt((1 + 2 * sum(v * v for v in r[:-1])) / n)
    return abs(r[-1]) > lim


# ---------------------------------------------------------------- benchmark models

def _band(mean: list[float], sd: list[float]) -> dict:
    return {"mean": mean, "lo80": [m - Z80 * s for m, s in zip(mean, sd)], "hi80": [m + Z80 * s for m, s in zip(mean, sd)],
            "lo95": [m - Z95 * s for m, s in zip(mean, sd)], "hi95": [m + Z95 * s for m, s in zip(mean, sd)]}


def _resid_stats(y, fitted):
    res = [None if f is None else v - f for v, f in zip(y, fitted)]
    e = [r for r in res if r is not None]
    return res, e


def fit_naive(y: list[float], m: int = 1, kind: str = "NAIVE") -> dict:
    n = len(y)
    lag = m if kind == "SNAIVE" else 1
    c = (y[-1] - y[0]) / (n - 1) if kind == "DRIFT" and n > 1 else 0.0
    fitted = [None] * lag + [y[t - lag] + c for t in range(lag, n)]
    res, e = _resid_stats(y, fitted)
    sig = math.sqrt(sum(v * v for v in e) / max(1, len(e) - (1 if kind == "DRIFT" else 0))) if e else 0.0

    def fc(H, intervals=True, rng=None):
        if kind == "SNAIVE":
            mean = [y[n - m + ((h - 1) % m)] for h in range(1, H + 1)]
            sd = [sig * math.sqrt((h - 1) // m + 1) for h in range(1, H + 1)]
        elif kind == "DRIFT":
            mean = [y[-1] + c * h for h in range(1, H + 1)]
            sd = [sig * math.sqrt(h * (1 + h / n)) for h in range(1, H + 1)]
        else:
            mean = [y[-1]] * H
            sd = [sig * math.sqrt(h) for h in range(1, H + 1)]
        return _band(mean, sd) | {"method": "analytic"} if intervals else {"mean": mean}
    params = {"drift": c} if kind == "DRIFT" else {"m": m} if kind == "SNAIVE" else {}
    return {"id": kind, "params": params, "k": 1 if kind == "DRIFT" else 0, "aic": None, "aicc": None,
            "sigma": sig, "fitted": fitted, "resid": res, "fc": fc, "x": None, "dof": 0}


# ---------------------------------------------------------------- exponential smoothing (ETS, additive errors)

def _ets_init(y: list[float], trend: bool, season: str | None, m: int) -> tuple[float, float, list[float]]:
    """Heuristic initial states: (ℓ_0, b_0, s_{1−m..0}) — state before the first observation."""
    n = len(y)
    if season:
        k = min(2, n // m)
        means = [_mean(y[j * m:(j + 1) * m]) for j in range(k)]
        b = (means[1] - means[0]) / m if trend and k > 1 else 0.0
        base = [means[0] + b * (i - (m - 1) / 2) for i in range(k * m)]
        if season == "A":
            s = [_mean([y[i + j * m] - base[i + j * m] for j in range(k)]) for i in range(m)]
            mu = _mean(s)
            s = [v - mu for v in s]
        else:
            s = [_mean([y[i + j * m] / base[i + j * m] for j in range(k) if base[i + j * m]]) or 1.0 for i in range(m)]
            mu = _mean(s)
            s = [v / mu for v in s] if mu > 0 else [1.0] * m
        return means[0] - b * (m + 1) / 2, b, s
    if trend:
        k = min(n - 1, 4) or 1
        b = (y[k] - y[0]) / k if n > 1 else 0.0
        return y[0] - b, b, []
    return y[0], 0.0, []


def _ets_unpack(x, trend, damped, season, init, scale):
    alpha = 1e-4 + 0.9998 * _sig(x[0])
    i = 1
    beta = gamma = 0.0
    phi = 1.0
    if trend:
        beta = alpha * _sig(x[i])
        i += 1
    if season:
        gamma = (1 - alpha) * _sig(x[i])
        i += 1
    if damped:
        phi = 0.8 + 0.18 * _sig(x[i])
        i += 1
    l0 = init[0] + x[i] * scale[0]
    i += 1
    b0 = init[1] + x[i] * scale[1] if trend else 0.0
    return alpha, beta, gamma, phi, l0, b0


def _ets_filter(y, alpha, beta, gamma, phi, l, b, s, season, m, keep=False):
    """One pass of the state equations: (SSE, final (ℓ, b, s), fitted or None). s is copied."""
    s = list(s)
    sse = 0.0
    fitted = [] if keep else None
    for t, yt in enumerate(y):
        lb = l + phi * b
        if season == "A":
            st = s[t % m]
            yhat = lb + st
            e = yt - yhat
            l = lb + alpha * e
            b = phi * b + beta * e
            s[t % m] = st + gamma * e
        elif season == "M":
            st = s[t % m]
            if st <= 0 or lb <= 0:
                return math.inf, None, None
            yhat = lb * st
            e = yt - yhat
            l = lb + alpha * e / st
            b = phi * b + beta * e / st
            s[t % m] = st + gamma * e / lb
        else:
            yhat = lb
            e = yt - yhat
            l = lb + alpha * e
            b = phi * b + beta * e
        sse += e * e
        if keep:
            fitted.append(yhat)
        if not -1e15 < l < 1e15:
            return math.inf, None, None
    return sse, (l, b, s), fitted


def _phi_sum(phi: float, h: int) -> float:
    return float(h) if phi == 1 else phi * (1 - phi ** h) / (1 - phi)


def fit_ets(y: list[float], mid: str, m: int = 1, warm: list[float] | None = None, max_eval: int | None = None) -> dict | None:
    trend, damped, season = ETS_SPECS[mid]
    n = len(y)
    if season and (m < 2 or n < 2 * m + 2):
        return None
    if season == "M" and min(y) <= 0:
        return None
    if n < (6 if not season else 2 * m + 2):
        return None
    init = _ets_init(y, trend, season, m)
    sd = math.sqrt(_var(y)) or abs(_mean(y)) or 1.0
    sdd = math.sqrt(_var(_diff(y))) if n > 2 else sd
    scale = (sd * 0.5, (sdd or sd) * 0.5)
    dims = 1 + trend + bool(season) + damped + 1 + trend

    def sse(x):
        a, bt, g, ph, l0, b0 = _ets_unpack(x, trend, damped, season, init, scale)
        return _ets_filter(y, a, bt, g, ph, l0, b0, init[2], season, m)[0]
    if warm and len(warm) == dims:
        x0 = list(warm)
        x, f, _ = nelder_mead(sse, x0, [0.4] * (dims - 1 - trend) + [0.05] * (1 + trend), max_eval or 60 * dims)
    else:
        x0 = [_logit((0.3 - 1e-4) / 0.9998)] + ([_logit(0.1)] if trend else []) + ([_logit(0.1)] if season else []) \
            + ([_logit((0.9 - 0.8) / 0.18)] if damped else []) + [0.0] + ([0.0] if trend else [])
        steps = [1.0] * (dims - 1 - trend) + [0.2] * (1 + trend)
        x, f, _ = nelder_mead(sse, x0, steps, max_eval or 150 * dims)
        x, f, _ = nelder_mead(sse, x, [0.3] * (dims - 1 - trend) + [0.05] * (1 + trend), max_eval or 80 * dims)
    if not math.isfinite(f):
        return None
    a, bt, g, ph, l0, b0 = _ets_unpack(x, trend, damped, season, init, scale)
    f, (lT, bT, sT), fitted = _ets_filter(y, a, bt, g, ph, l0, b0, init[2], season, m, keep=True)
    k = 1 + trend + bool(season) + damped + 1 + trend + ((m - 1) if season else 0) + 1
    sigma2 = f / max(1, n - (k - 1))
    ll2 = n * (math.log(2 * math.pi * max(f, 1e-300) / n) + 1)
    aic = ll2 + 2 * k
    aicc = aic + (2 * k * (k + 1) / (n - k - 1) if n - k - 1 > 0 else math.inf)
    resid = [v - fv for v, fv in zip(y, fitted)]
    e_c = [r - _mean(resid) for r in resid]

    def point(H):
        out = []
        for h in range(1, H + 1):
            lb = lT + _phi_sum(ph, h) * bT
            if season == "A":
                out.append(lb + sT[(n - 1 + h) % m])
            elif season == "M":
                out.append(lb * sT[(n - 1 + h) % m])
            else:
                out.append(lb)
        return out

    def fc(H, intervals=True, rng=None):
        mean = point(H)
        if not intervals:
            return {"mean": mean}
        if season != "M":
            sd_, acc = [], 0.0
            for h in range(1, H + 1):
                sd_.append(math.sqrt(sigma2 * (1 + acc)))
                c = a + bt * _phi_sum(ph, h) + (g if season and h % m == 0 else 0.0)
                acc += c * c
            return _band(mean, sd_) | {"method": "analytic"}
        rng = rng or random.Random(11)
        paths = []
        for _ in range(SIMS):
            l, b, s = lT, bT, list(sT)
            row = []
            for h in range(1, H + 1):
                lb = l + ph * b
                i = (n - 1 + h) % m
                st = s[i]
                yh = lb * st
                e = e_c[rng.randrange(n)]
                row.append(yh + e)
                if st > 0 and lb > 0:
                    l = lb + a * e / st
                    b = ph * b + bt * e / st
                    s[i] = st + g * e / lb
                else:
                    l, b = lb, ph * b
            paths.append(row)
        return _quantile_band(mean, paths) | {"method": "bootstrap"}
    params = {"alpha": a} | ({"beta": bt} if trend else {}) | ({"gamma": g} if season else {}) | ({"phi": ph} if damped else {}) \
        | {"l0": l0} | ({"b0": b0} if trend else {})
    return {"id": mid, "params": params, "k": k, "aic": aic, "aicc": aicc, "sigma": math.sqrt(sigma2), "fitted": fitted,
            "resid": resid, "fc": fc, "x": x, "dof": 0}


def _quantile_band(mean: list[float], paths: list[list[float]]) -> dict:
    out = {"mean": mean, "lo80": [], "hi80": [], "lo95": [], "hi95": []}
    for h in range(len(mean)):
        col = sorted(p[h] for p in paths)
        q = lambda p: col[min(len(col) - 1, max(0, int(round(p * (len(col) - 1)))))]
        out["lo95"].append(q(0.025))
        out["lo80"].append(q(0.10))
        out["hi80"].append(q(0.90))
        out["hi95"].append(q(0.975))
    return out


# ---------------------------------------------------------------- ARIMA (CSS)

def _pmul(a: list[float], b: list[float]) -> list[float]:
    out = [0.0] * (len(a) + len(b) - 1)
    for i, x in enumerate(a):
        if x:
            for j, y in enumerate(b):
                out[i + j] += x * y
    return out


def pacf_to_ar(r: list[float]) -> list[float]:
    """Partial autocorrelations in (−1, 1) → coefficients of a stationary AR polynomial 1 − Σ φ_j B^j (Monahan)."""
    phi: list[float] = []
    for k, rk in enumerate(r):
        phi = [phi[j] - rk * phi[k - 1 - j] for j in range(k)] + [rk]
    return phi


def ar_to_pacf(phi: list[float]) -> list[float] | None:
    """Inverse of pacf_to_ar (Durbin–Levinson backwards); None when the polynomial is not stationary."""
    phi = list(phi)
    r = [0.0] * len(phi)
    for k in range(len(phi) - 1, -1, -1):
        rk = phi[k]
        if abs(rk) >= 1:
            return None
        r[k] = rk
        phi = [(phi[j] + rk * phi[k - 1 - j]) / (1 - rk * rk) for j in range(k)]
    return r


def _atanh(r):
    r = max(-0.98, min(0.98, r))
    return 0.5 * math.log((1 + r) / (1 - r))


R_MAX = 0.995


def _arima_polys(x, order, m):
    p, q, P, Q = order
    rs = [R_MAX * math.tanh(v) for v in x[:p]]
    phi = pacf_to_ar(rs)
    i = p
    Phi = R_MAX * math.tanh(x[i]) if P else 0.0
    i += P
    th = [-c for c in pacf_to_ar([R_MAX * math.tanh(v) for v in x[i:i + q]])]
    i += q
    Th = R_MAX * math.tanh(x[i]) if Q else 0.0
    i += Q
    ar = [1.0] + [-c for c in phi]
    if P:
        ar = _pmul(ar, [1.0] + [0.0] * (m - 1) + [-Phi])
    ma = [1.0] + th
    if Q:
        ma = _pmul(ma, [1.0] + [0.0] * (m - 1) + [Th])
    return ar, ma, phi, Phi, th, Th, i


def _css(z: list[float], ar: list[float], ma: list[float], keep=False):
    """Conditional sum of squares of an ARMA on the demeaned z: e_t = z_t − Σ φ*_i z_{t−i} − Σ θ*_j e_{t−j} for
    t ≥ the AR order (earlier residuals 0)."""
    arl = [(i, c) for i, c in enumerate(ar) if i and c]
    mal = [(j, c) for j, c in enumerate(ma) if j and c]
    p0 = len(ar) - 1
    n = len(z)
    e = [0.0] * n
    sse = 0.0
    for t in range(p0, n):
        v = z[t]
        for i, c in arl:
            v += c * z[t - i]          # ar holds 1 − Σφ: + c·z = − φ z
        for j, c in mal:
            if t - j >= 0:
                v -= c * e[t - j]
        e[t] = v
        sse += v * v
        if sse > 1e300:
            return math.inf, e, n - p0
    return sse, e, n - p0


def _hannan_rissanen(z: list[float], p: int, q: int) -> tuple[list[float], list[float]]:
    n = len(z)
    if p + q == 0 or n < 3 * (p + q) + 20:
        return [0.0] * p, [0.0] * q
    k = min(max(p + q + 2, int(10 * math.log10(n))), n // 4)
    ehat = [0.0] * n
    if q:
        fit = ols([[z[t - i] for i in range(1, k + 1)] for t in range(k, n)], z[k:])
        if not fit:
            return [0.0] * p, [0.0] * q
        a = fit[0]
        for t in range(k, n):
            ehat[t] = z[t] - sum(a[i - 1] * z[t - i] for i in range(1, k + 1))
    t0 = k + q if q else p
    rows = [[z[t - i] for i in range(1, p + 1)] + [ehat[t - j] for j in range(1, q + 1)] for t in range(max(t0, p), n)]
    fit = ols(rows, z[max(t0, p):])
    if not fit:
        return [0.0] * p, [0.0] * q
    return fit[0][:p], fit[0][p:]


def difference_poly(d: int, D: int, m: int) -> list[float]:
    poly = [1.0]
    for _ in range(d):
        poly = _pmul(poly, [1.0, -1.0])
    for _ in range(D):
        poly = _pmul(poly, [1.0] + [0.0] * (m - 1) + [-1.0])
    return poly


def _apply_diff(y: list[float], d: int, D: int, m: int) -> list[float]:
    w = list(y)
    for _ in range(D):
        w = _diff(w, m)
    for _ in range(d):
        w = _diff(w)
    return w


def fit_arima(y: list[float], order: tuple[int, int, int, int], d: int, D: int, m: int, warm: list[float] | None = None,
              max_eval: int | None = None, mean: bool | None = None) -> dict | None:
    p, q, P, Q = order
    w = _apply_diff(y, d, D, m)
    use_mean = (d + D <= 1) if mean is None else mean
    mlen = (p + P * m) + 1
    if len(w) < mlen + max(10, 2 * (p + q + P + Q) + 4):
        return None
    mu0 = _mean(w) if use_mean else 0.0
    mu_scale = (math.sqrt(_var(w)) or 1.0) / math.sqrt(len(w)) * 3
    dims = p + q + P + Q + use_mean

    def unpack(x):
        ar, ma, *_rest, i = _arima_polys(x, order, m)
        mu = mu0 + x[i] * mu_scale if use_mean else 0.0
        return ar, ma, mu

    def obj(x):
        ar, ma, mu = unpack(x)
        return _css([v - mu for v in w], ar, ma)[0]
    if warm is not None and len(warm) == dims:
        x0 = list(warm)
        steps = [0.2] * dims
        budget = max_eval or 40 * dims + 40
    else:
        phi0, th0 = _hannan_rissanen([v - mu0 for v in w], p, q)
        r_ar = ar_to_pacf(phi0) if p else []
        r_ma = ar_to_pacf([-c for c in th0]) if q else []
        x0 = [_atanh(v / R_MAX) for v in (r_ar or [0.0] * p)] + [0.0] * P + \
             [_atanh(v / R_MAX) for v in (r_ma or [0.0] * q)] + [0.0] * Q + ([0.0] if use_mean else [])
        steps = [0.3] * dims
        budget = max_eval or 150 * dims + 100
    x, f, _ = nelder_mead(obj, x0, steps, budget) if dims else (x0, obj(x0), 1)
    if not math.isfinite(f):
        return None
    ar, ma, mu = unpack(x)
    sse, e, neff = _css([v - mu for v in w], ar, ma)
    _, _, phi, Phi, th, Th, _ = _arima_polys(x, order, m)
    k = dims + 1
    sigma2 = sse / max(1, neff - dims)
    ll2 = neff * (math.log(2 * math.pi * max(sse, 1e-300) / neff) + 1)
    aic = ll2 + 2 * k
    aicc = aic + (2 * k * (k + 1) / (neff - k - 1) if neff - k - 1 > 0 else math.inf)
    delta = difference_poly(d, D, m)
    full_ar = _pmul(ar, delta)
    nd = len(y) - len(w)
    p0 = len(ar) - 1
    resid = [None] * (nd + p0) + e[p0:]
    fitted = [None if r is None else v - r for v, r in zip(y, resid)]
    psi = [1.0]

    def psi_upto(H):
        while len(psi) < H:
            j = len(psi)
            v = ma[j] if j < len(ma) else 0.0
            for i in range(1, min(j, len(full_ar) - 1) + 1):
                v -= full_ar[i] * psi[j - i]
            psi.append(v)
        return psi[:H]

    def fc(H, intervals=True, rng=None):
        z = [v - mu for v in w]
        ee = list(e)
        arl = [(i, -c) for i, c in enumerate(ar) if i and c]
        mal = [(j, c) for j, c in enumerate(ma) if j and c]
        for _ in range(H):
            t = len(z)
            v = sum(c * z[t - i] for i, c in arl) + sum(c * ee[t - j] for j, c in mal if t - j >= 0)
            z.append(v)
            ee.append(0.0)
        wf = [mu + v for v in z[len(w):]]
        yy = list(y)
        for h in range(H):
            yy.append(wf[h] - sum(delta[k] * yy[-k] for k in range(1, len(delta))))
        mean_ = yy[len(y):]
        if not intervals:
            return {"mean": mean_}
        ps = psi_upto(H)
        sd_, acc = [], 0.0
        for h in range(H):
            acc += ps[h] * ps[h]
            sd_.append(math.sqrt(sigma2 * acc))
        return _band(mean_, sd_) | {"method": "analytic"}
    params = {f"ar{i + 1}": c for i, c in enumerate(phi)} | ({"sar1": Phi} if P else {}) \
        | {f"ma{j + 1}": c for j, c in enumerate(th)} | ({"sma1": Th} if Q else {}) | ({"mu": mu} if use_mean else {})
    return {"id": "ARIMA", "order": [p, d, q, P, D, Q, m if (P or Q or D) else 0], "params": params, "k": k, "aic": aic,
            "aicc": aicc, "sigma": math.sqrt(sigma2), "fitted": fitted, "resid": resid, "fc": fc, "x": x,
            "dof": p + q + P + Q, "mean": use_mean}


def auto_arima(y: list[float], m: int, d: int, D: int, max_steps: int = 40) -> dict | None:
    """Hyndman–Khandakar stepwise search over (p, q, P, Q) on AICc, then a full refit of the winner."""
    seasonal = m > 1
    fits: dict[tuple, dict | None] = {}

    def score(o):
        if o not in fits:
            fits[o] = fit_arima(y, o, d, D, m, max_eval=60 * (sum(o) + 1) + 60)
        f = fits[o]
        return f["aicc"] if f else math.inf

    def ok(o):
        p, q, P, Q = o
        return 0 <= p <= 3 and 0 <= q <= 3 and 0 <= P <= (1 if seasonal else 0) and 0 <= Q <= (1 if seasonal else 0) \
            and p + q + P + Q <= 5
    starts = [(2, 2, 1, 1), (0, 0, 0, 0), (1, 0, 1, 0), (0, 1, 0, 1)] if seasonal else [(2, 2, 0, 0), (0, 0, 0, 0), (1, 0, 0, 0), (0, 1, 0, 0)]
    best = min((o for o in starts if ok(o)), key=score)
    for _ in range(max_steps):
        p, q, P, Q = best
        moves = [(p + a, q + b, P + c, Q + e) for a, b, c, e in
                 [(1, 0, 0, 0), (-1, 0, 0, 0), (0, 1, 0, 0), (0, -1, 0, 0), (1, 1, 0, 0), (-1, -1, 0, 0),
                  (0, 0, 1, 0), (0, 0, -1, 0), (0, 0, 0, 1), (0, 0, 0, -1)]]
        cand = min((o for o in moves if ok(o)), key=score, default=None)
        if cand is None or score(cand) >= score(best) - 1e-9:
            break
        best = cand
    f0 = fits.get(best)
    if not f0:
        return None
    final = fit_arima(y, best, d, D, m, warm=f0["x"], max_eval=200 * (sum(best) + 1) + 100)
    if final and final["aicc"] > f0["aicc"]:
        final = f0
    final = final or f0
    final["tried"] = len(fits)
    final["order4"] = best
    return final


# ---------------------------------------------------------------- Theta

def fit_theta(y: list[float], m: int = 1, warm: list[float] | None = None, max_eval: int | None = None) -> dict | None:
    n = len(y)
    if n < 8:
        return None
    idx = None
    if m > 1 and min(y) > 0 and seasonal_acf_significant(y, m):
        idx = seasonal_indices(y, m, True)
    x = [v / idx[t % m] for t, v in enumerate(y)] if idx else list(y)
    tbar = (n - 1) / 2
    xbar = _mean(x)
    b = sum((t - tbar) * (v - xbar) for t, v in enumerate(x)) / sum((t - tbar) ** 2 for t in range(n))
    ses = fit_ets(x, "SES", 1, warm=warm, max_eval=max_eval)
    if not ses:
        return None
    a = ses["params"]["alpha"]
    lT = ses["fc"](1, False)["mean"][0]
    sig2 = ses["sigma"] ** 2
    si = (lambda h: idx[(n - 1 + h) % m]) if idx else (lambda h: 1.0)
    # one-step in-sample: SES fit + the drift term at horizon 1 (Hyndman & Billah), reseasonalised
    fitted = [(f + 0.5 * b * (1 / a - (1 - a) ** t / a)) * (idx[t % m] if idx else 1.0) for t, f in enumerate(ses["fitted"])]
    resid = [v - f for v, f in zip(y, fitted)]

    def fc(H, intervals=True, rng=None):
        mean = [(lT + 0.5 * b * (h - 1 + 1 / a - (1 - a) ** n / a)) * si(h) for h in range(1, H + 1)]
        if not intervals:
            return {"mean": mean}
        sd = [math.sqrt(sig2 * (1 + (h - 1) * a * a)) * si(h) for h in range(1, H + 1)]
        return _band(mean, sd) | {"method": "analytic (SES)"}
    k = ses["k"] + 1
    return {"id": "THETA", "params": {"alpha": a, "b0": b, "l0": ses["params"]["l0"]} | ({"deseasonalised": True} if idx else {}),
            "k": k, "aic": ses["aic"] + 2, "aicc": ses["aicc"] + 2, "sigma": math.sqrt(sig2), "fitted": fitted,
            "resid": resid, "fc": fc, "x": ses["x"], "dof": 0}


# ---------------------------------------------------------------- frequency, dates

def detect_freq(dates: list[str]) -> str:
    ds = [date.fromisoformat(d[:10]) for d in dates[-200:]]
    gaps = sorted((b - a).days for a, b in zip(ds, ds[1:]) if b > a)
    if not gaps:
        return "D"
    g = gaps[len(gaps) // 2]
    return "D" if g <= 4 else "W" if g <= 10 else "M" if g <= 45 else "Q" if g <= 140 else "A"


def _add_months(d: date, k: int) -> date:
    y, mo = divmod(d.month - 1 + k, 12)
    y += d.year
    mo += 1
    last = (date(y + (mo == 12), mo % 12 + 1, 1) - timedelta(days=1)).day
    return date(y, mo, min(d.day, last))


def future_dates(dates: list[str], freq: str, H: int, b3: bool = False) -> list[str]:
    last = date.fromisoformat(dates[-1][:10])
    out = []
    if freq == "D":
        recent = [date.fromisoformat(x[:10]) for x in dates[-60:]]
        weekends = any(x.weekday() >= 5 for x in recent)
        if b3:
            from .calendar_br import is_business_day
        d = last
        while len(out) < H:
            d += timedelta(days=1)
            if weekends or (is_business_day(d) if b3 else d.weekday() < 5):
                out.append(d.isoformat())
    elif freq == "W":
        out = [(last + timedelta(days=7 * h)).isoformat() for h in range(1, H + 1)]
    else:
        step = {"M": 1, "Q": 3, "A": 12}[freq]
        out = [_add_months(last, step * h).isoformat() for h in range(1, H + 1)]
    return out


# ---------------------------------------------------------------- the run

def _errors(actual: list[float], pred: list[float]) -> list[float]:
    return [a - p for a, p in zip(actual, pred)]


def _scale_mase(train: list[float], m: int) -> float | None:
    lag = m if m > 1 and len(train) > m + 1 else 1
    d = [abs(train[t] - train[t - lag]) for t in range(lag, len(train))]
    s = _mean(d)
    return s if s > 0 else None


def run(dates: list[str], values: list[float], h: int | None = None, log: bool = False, freq: str | None = None,
        origins: int = 5, b3: bool = False, only: list[str] | None = None) -> dict:
    """Fit every model on (dates, values), forecast h steps, back-test and diagnose. Pure (no I/O)."""
    if len(dates) != len(values):
        raise ValueError("datas e valores com tamanhos diferentes / dates and values with different lengths")
    freq = freq or detect_freq(dates)
    cap = MAX_OBS[freq]
    if len(values) > cap:
        dates, values = dates[-cap:], values[-cap:]
    n = len(values)
    if n < 16:
        raise LookupError(f"histórico curto demais para previsão ({n} observações; mínimo 16) / history too short for a forecast ({n} observations; minimum 16)")
    m = PERIOD[freq]
    if freq == "W" and n < 3 * 52:
        m = 1
    if m > 1 and n < 2 * m + 4:
        m = 1
    H = max(1, min(int(h or DEFAULT_H[freq]), MAX_H[freq]))
    notes = []
    if log and min(values) <= 0:
        log = False
        notes.append("LOG ignorado: a série tem valores ≤ 0")
    tf = (lambda v: math.log(v)) if log else (lambda v: v)
    inv = (lambda v: math.exp(min(v, 700))) if log else (lambda v: v)
    y = [tf(v) for v in values]

    # ---- tests and orders
    d = ndiffs(y)
    fs = seasonal_strength(y, m) if m > 1 else None
    D = 1 if fs is not None and fs > 0.64 and n >= 3 * m else 0
    tests = {"levels": {"adf": adf(y), "kpss": kpss(y)}}
    yd = _apply_diff(y, 1, 0, m)
    tests["diff1"] = {"adf": adf(yd), "kpss": kpss(yd)}
    tests["d"], tests["D"], tests["seasonal_strength"] = d, D, fs

    want = (lambda mid: only is None or mid in only)
    t0 = time.time()
    fits: dict[str, dict] = {}
    for kind in ("NAIVE", "SNAIVE", "DRIFT"):
        if kind == "SNAIVE" and m == 1:
            continue
        if want(kind):
            fits[kind] = fit_naive(y, m, kind)
    for mid in ETS_SPECS:
        if want(mid) and (f := fit_ets(y, mid, m)):
            fits[mid] = f
    ets_ids = [k for k in fits if k in ETS_SPECS]
    ets_best = min(ets_ids, key=lambda k: fits[k]["aicc"]) if ets_ids else None
    if want("ARIMA"):
        f = auto_arima(y, m, d, D if m > 1 else 0)
        if f:
            fits["ARIMA"] = f
    if want("THETA") and (f := fit_theta(y, m)):
        fits["THETA"] = f
    members = [k for k in (ets_best, "ARIMA", "THETA") if k and k in fits]
    if want("ENS") and len(members) >= 2:
        fits["ENS"] = _ensemble([fits[k] for k in members], y)
    fit_seconds = time.time() - t0

    # ---- back-test (rolling origin, refit at every origin)
    hb = max(1, min(H, n // 5))
    step = max(1, math.ceil(hb / 2))
    min_train = max(2 * m + 4 if m > 1 else 0, 16, n // 3)
    orig = [n - hb - k * step for k in range(origins) if n - hb - k * step >= min_train]
    bt: dict[str, dict] = {k: {"err": [], "pct": [], "scaled": []} for k in fits}
    arima_order = fits["ARIMA"]["order4"] if "ARIMA" in fits else None
    for o in sorted(orig):
        train = y[:o]
        actual = values[o:o + hb]
        scale = _scale_mase([inv(v) for v in train], m)
        preds: dict[str, list[float]] = {}
        for k, f in fits.items():
            if k == "ENS":
                continue
            g = _refit(k, train, m, f, d, D if m > 1 else 0, arima_order)
            if g:
                preds[k] = [inv(v) for v in g["fc"](hb, False)["mean"]]
        if "ENS" in fits:
            ps = [preds[k] for k in members if k in preds]
            if len(ps) >= 2:
                preds["ENS"] = [_mean(col) for col in zip(*ps)]
        for k, p in preds.items():
            e = _errors(actual, p)
            bt[k]["err"] += e
            bt[k]["pct"] += [abs(x) / abs(a) for x, a in zip(e, actual) if a]
            if scale:
                bt[k]["scaled"] += [abs(x) / scale for x in e]
    rng = random.Random(7)
    future = future_dates(dates, freq, H, b3)
    out_models = []
    for k, f in fits.items():
        band = f["fc"](H, True, rng)
        b = {key: [inv(v) for v in band[key]] for key in ("mean", "lo80", "hi80", "lo95", "hi95")}
        res = [r for r in f["resid"] if r is not None]
        nl = min(24, 2 * m) if m > 1 else 20
        nl = max(1, min(nl, len(res) // 4))
        e = bt[k]
        out_models.append({
            "id": k, "pt": MODEL_NAMES[k][0], "en": MODEL_NAMES[k][1], "family": MODEL_NAMES[k][2],
            "params": {p: _r(v) if isinstance(v, float) else v for p, v in f["params"].items()},
            "order": f.get("order"), "members": members if k == "ENS" else None,
            "aic": _r(f["aic"]), "aicc": _r(f["aicc"]), "k": f["k"], "sigma": _r(f["sigma"]),
            "interval": band.get("method"),
            "forecast": [_r(v) for v in b["mean"]], "lo80": [_r(v) for v in b["lo80"]], "hi80": [_r(v) for v in b["hi80"]],
            "lo95": [_r(v) for v in b["lo95"]], "hi95": [_r(v) for v in b["hi95"]],
            "fitted": [None if v is None else _r(inv(v)) for v in f["fitted"]],
            "backtest": {"n": len(e["err"]),
                         "mae": _r(_mean([abs(x) for x in e["err"]])) if e["err"] else None,
                         "rmse": _r(math.sqrt(_mean([x * x for x in e["err"]]))) if e["err"] else None,
                         "mape": _r(_mean(e["pct"])) if e["pct"] else None,
                         "mase": _r(_mean(e["scaled"])) if e["scaled"] else None,
                         "bias": _r(_mean(e["err"])) if e["err"] else None},
            "resid_acf": [_r(v) for v in acf(res, nl)] if len(res) > 4 else [],
            "resid_n": len(res), "resid_mean": _r(_mean(res)), "resid_sd": _r(math.sqrt(_var(res))) if len(res) > 1 else None,
            "ljung_box": {kk: _r(vv) if isinstance(vv, float) else vv for kk, vv in ljung_box(res, nl, f.get("dof", 0)).items()}
            if len(res) > nl + 2 else None,
        })
    base_id = "SNAIVE" if any(x["id"] == "SNAIVE" for x in out_models) else "NAIVE"
    base_mae = next((x["backtest"]["mae"] for x in out_models if x["id"] == base_id), None)
    for x in out_models:   # back-test MAE relative to the (seasonal) naive's back-test MAE: < 1 beats the benchmark
        x["backtest"]["rel_mae"] = _r(x["backtest"]["mae"] / base_mae) if base_mae and x["backtest"]["mae"] is not None else None
        x["backtest"]["rel_to"] = base_id
    scored = [x for x in out_models if x["backtest"]["mase"] is not None]
    best = min(scored, key=lambda x: x["backtest"]["mase"])["id"] if scored else ("ENS" if "ENS" in fits else ets_best or "NAIVE")
    if freq == "D" and log:
        notes.append("preços diários são próximos de um passeio aleatório: modelos raramente batem o ingênuo/drift fora da amostra")
    if fs is not None:
        notes.append(f"força sazonal F_s = {fs:.2f} ({'diferença sazonal no ARIMA' if D else 'sem diferença sazonal'})")
    return {
        "freq": freq, "m": m, "n": n, "h": H, "log": log, "dates": dates, "values": values, "future": future,
        "models": out_models, "best": best, "ets_best": ets_best, "members": members, "tests": _round_tests(tests),
        "backtest": {"origins": sorted(orig), "origin_dates": [dates[o - 1] for o in sorted(orig)], "horizon": hb, "step": step},
        "notes": notes, "fit_seconds": round(fit_seconds, 2),
    }


def _refit(k: str, train: list[float], m: int, f: dict, d: int, D: int, order) -> dict | None:
    if k in ("NAIVE", "SNAIVE", "DRIFT"):
        return fit_naive(train, m, k)
    if k in ETS_SPECS:
        return fit_ets(train, k, m, warm=f["x"])
    if k == "ARIMA":
        return fit_arima(train, order, d, D, m, warm=f["x"]) or fit_arima(train, order, d, D, m)
    if k == "THETA":
        return fit_theta(train, m, warm=f["x"])
    return None


def _ensemble(members: list[dict], y: list[float]) -> dict:
    n = len(y)

    def fc(H, intervals=True, rng=None):
        bands = [g["fc"](H, intervals, rng) for g in members]
        keys = ("mean", "lo80", "hi80", "lo95", "hi95") if intervals else ("mean",)
        out = {key: [_mean(col) for col in zip(*(b[key] for b in bands))] for key in keys}
        return out | ({"method": "mean of members"} if intervals else {})
    fitted = []
    for t in range(n):
        vals = [g["fitted"][t] for g in members if g["fitted"][t] is not None]
        fitted.append(_mean(vals) if len(vals) == len(members) else None)
    resid = [None if fv is None else v - fv for v, fv in zip(y, fitted)]
    e = [r for r in resid if r is not None]
    return {"id": "ENS", "params": {"members": len(members)}, "k": None, "aic": None, "aicc": None,
            "sigma": math.sqrt(_mean([x * x for x in e])) if e else None, "fitted": fitted, "resid": resid, "fc": fc,
            "x": None, "dof": 0}


def _r(x):
    if x is None or isinstance(x, (bool, int, str)):
        return x
    if not math.isfinite(x):
        return None
    return float(f"{x:.8g}")


def _round_tests(t: dict) -> dict:
    def rr(v):
        if isinstance(v, dict):
            return {k: rr(x) for k, x in v.items()}
        return _r(v) if isinstance(v, float) else v
    return rr(t)


# ---------------------------------------------------------------- inputs and HTTP

def load_input(sid: str, years: int | None) -> dict:
    """{kind, id, label, unit, source, dates, values} for a SERIES id (has ':') or a security id."""
    if ":" in sid:
        from .app import _series   # lazy: app imports this module through ROUTE_MODULES
        s = _series(sid, years or 15)
        obs = [(o["date"][:10], float(o["value"])) for o in s.get("obs") or [] if o.get("value") is not None]
        obs.sort()
        if not obs:
            raise LookupError(f"{sid}: série sem observações / {sid}: series with no observations")
        return {"kind": "series", "id": s.get("id") or sid, "label": s.get("label") or sid, "unit": s.get("unit") or "",
                "source": s.get("source"), "dates": [d for d, _ in obs], "values": [v for _, v in obs],
                "stale": bool(s.get("stale")), "series_freq": s.get("freq")}
    from .stats_api import closes, label
    c, src = closes(sid)
    ds = sorted(d for d, v in c.items() if v)
    if years:
        cut = (date.today() - timedelta(days=int(366 * years))).isoformat()
        ds = [d for d in ds if d >= cut]
    if not ds:
        raise LookupError(f"{sid}: sem preços / {sid}: no prices")
    return {"kind": "security", "id": sid, "label": label(sid), "unit": "preço (ajustado por proventos)", "source": src,
            "dates": ds, "values": [float(c[d]) for d in ds], "stale": False}


_cache: dict[tuple, tuple[float, dict]] = {}
_lock = threading.Lock()


def h_fcst(q):
    import urllib.parse
    sid = urllib.parse.unquote(q.get("id") or "").strip().upper()
    if not sid:
        raise ValueError("informe uma série (SGS:433, FRED:CPIAUCSL…) ou um ativo (PETR4) / enter a series (SGS:433, FRED:CPIAUCSL…) or an asset (PETR4)")
    is_sec = ":" not in sid
    lg = q.get("log")
    log = (lg in ("1", "true", "yes")) if lg not in (None, "") else is_sec
    years = int(q["years"]) if (q.get("years") or "").isdigit() and int(q["years"]) > 0 else (3 if is_sec else 15)
    h = int(q["h"]) if (q.get("h") or "").isdigit() and int(q["h"]) > 0 else None
    src = load_input(sid, years)
    key = (sid, h, log, years, src["dates"][-1], len(src["dates"]), src["values"][-1])
    with _lock:
        hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1]
    b3 = is_sec and "." not in sid and not sid.startswith("^")
    res = run(src["dates"], src["values"], h, log, b3=b3)
    out = {"id": src["id"], "label": src["label"], "unit": src["unit"], "kind": src["kind"], "source": src["source"],
           "stale": src.get("stale", False), "years": years, **res, "as_of": date.today().isoformat()}
    with _lock:
        if len(_cache) > 32:
            _cache.clear()
        _cache[key] = (time.time(), out)
    return out


ROUTES_GET = [(r"^/api/fcst$", h_fcst)]
