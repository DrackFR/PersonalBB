"""SDIAG: statistical diagnostics of one series — distribution, normality, tails, dependence and memory (W2-3 / OB-1.6,
the stdlib part; Shapiro–Wilk, Lilliefors, Anderson–Darling and distribution fits are the `extras` block, which
needs the `analysis` pack, OB-3.7).

Input (GET /api/mstats): ?id= a security (PETR4, SPY.US, ^BVSP, BTC-USD.CRYPTO: adjusted closes, the CHART / BETA path)
or a SERIES id (SGS:433, FRED:DGS10 …: app._series), or ?expr= a CALC expression (calc.h_calc). ?years= 1–40 (default 5
for a security, 15 otherwise). ?tr= the transform analysed:
  RET   log returns ln(v_t / v_{t−1}) (default for a security; needs positive values)
  PCT   simple returns v_t / v_{t−1} − 1
  DIFF  first differences v_t − v_{t−1}
  LEVEL the values as they are
  AUTO  (default for SERIES / CALC) LEVEL when KPSS does not reject level-stationarity at 5 %, else DIFF.
Everything below is computed on that transformed series x_1..x_n. Hurst, variance ratio and normality on the LEVELS of a
trending series (prices, indices) are meaningless — a pitfall OpenBB falls into by default; such inputs get a warning.

Moments: mean, s.d. (n − 1), skewness G1 and excess kurtosis G2 (the adjusted Fisher–Pearson estimators, as SAS / Excel
/ pandas). Standard errors: normal-theory (mean s/√n; G1 √(6n(n−1)/((n−2)(n+1)(n+3))); G2 2·SE(G1)·√((n²−1)/((n−3)(n+5))))
and an iid bootstrap (B = 200, fixed seed) that does not assume normality — under fat tails the normal-theory SEs of
skewness and kurtosis are far too small, and with a tail index α ≤ 4 the kurtosis does not exist at all. Annualised mean
and vol use the detected frequency (D 252, or 365 for crypto; W 52; M 12; Q 4; A 1).

Normality: Jarque–Bera JB = n/6 (g1² + g2²/4) on the population moments, p from χ²(2) (asymptotic: over-rejects below
n ≈ 100 and rejects almost any daily return series with n in the thousands). D'Agostino–Pearson K² = Z(√b1)² + Z(b2)²
(D'Agostino 1970 skewness transform; Anscombe & Glynn 1983 kurtosis transform; the scipy normaltest formulas),
p from χ²(2); needs n ≥ 20.

Tails: empirical VaR and ES at 1 % and 5 % in both tails (linear-interpolation quantile; ES = mean beyond it) next to the
Gaussian values with the same mean and s.d.; the counts beyond show how few points a 1 % estimate rests on. Hill tail
index α̂_k = [ (1/k) Σ_{i≤k} ln X_(i) − ln X_(k+1) ]⁻¹ on the k largest losses and gains of x − mean, s.e. α̂/√k; k defaults to
5 % of n (10–250, ?k= overrides; none when that side has < 20 values or k > half of them) and the Hill plot (α̂ against k) is returned so the choice can be judged — the
estimator assumes a Pareto tail and iid draws and is sensitive to k; volatility clustering biases it.

Dependence: ACF of x and of x² up to 20 lags with the ±1.96/√n band, Ljung–Box Q at 5, 10 and 20 lags (on x² this is
McLeod–Li: ARCH effects). Under conditional heteroskedasticity the band and Q on x are too narrow (over-reject).

Memory: Hurst exponent by rescaled range (R/S, non-overlapping blocks of sizes 10…n/4, log-spaced, OLS slope of
log R/S on log size) with the Anis–Lloyd–Peters expected R/S of iid data, E[R/S](s) = (s − ½)/s · Γ((s−1)/2) /
(√π Γ(s/2)) · Σ_{i<s} √((s−i)/i), giving the small-sample bias (classical R/S of white noise is ≈ 0.55–0.6, not 0.5) and
the corrected H = 0.5 + slope of log(R/S) − log E[R/S]; and DFA-1 (detrended fluctuation analysis, linear detrending in
non-overlapping boxes from both ends): α ≈ H for a stationary series. A shuffle null (the same values in random order,
30 permutations, 20 above 2 500 points, fixed seed) gives the 5–95 % band of both under "no memory" for this very sample. Short-range
dependence (AR, GARCH) also lifts H at these sample sizes: H > 0.5 is not proof of long memory.
Variance ratio (Lo & MacKinlay 1988, overlapping, bias-corrected) for q = 2, 4, 8, 16: VR(q) = Var(q-period sums) /
(q Var(x)), z under iid and the heteroskedasticity-robust z*; VR > 1 = positive autocorrelation (momentum), < 1 =
mean reversion. Only meaningful when x are increments (returns / differences).

Stationarity context: ADF and KPSS on x (forecast.py).

Extras (`extras`, only with the `analysis` pack — scipy / statsmodels, imported lazily; without it `extras` is null and
`needs_pack` = "analysis", everything above is unchanged; no stdlib port of Shapiro–Wilk / Lilliefors, decision of
2026-11-10). H0 of every test: "x is drawn from a normal distribution" (sample size n; no degrees of freedom).
  Shapiro–Wilk W and p (scipy.stats.shapiro, Royston 1992 / AS R94); the algorithm is calibrated for 3 <= n <= 5000, and
  the series is already capped at MAX_OBS = 5000 most recent values, so it runs on all of them (if a caller ever passes
  more, every ceil(n/5000)-th value is used and `subsampled` says so).
  Lilliefors D = sup |F_n − Φ((x − x̄)/s)| (KS with estimated mean and s.d., statsmodels.stats.diagnostic.lilliefors);
  p by pvalmethod="approx" (Dallal & Wilkinson 1986 formula; the Lilliefors 1967 table above p = 0.1); the "table"
  p (interpolated Lilliefors table, clipped to [0.001, 0.2]) is returned too as `p_table`.
  Anderson–Darling A² for the normal with estimated parameters (scipy.stats.anderson, critical values 15/10/5/2.5/1 %
  of Stephens 1974) and p from the D'Agostino–Stephens (1986) formula on A*² = A²(1 + 0.75/n + 2.25/n²).
  Fits by maximum likelihood on x (fitted on the standardised series for numerical stability, parameters mapped back):
  normal, Student-t (df, loc, scale; best of several starting dfs), skew-normal, Laplace — log-likelihood, AIC = 2k − 2LL,
  BIC = k ln n − 2LL, the KS distance to the fitted cdf (descriptive: its p is invalid with estimated parameters),
  ranked by AIC; the implied VaR/ES (1 % / 5 %, both tails, per period, losses = −quantile) of every fit next to the
  empirical ones. Normal-inverse-Gaussian / generalized hyperbolic are left out: scipy's numerical fits of them often
  stop on a ridge of the likelihood (parameters not identified), so ranking them by AIC would mislead.
Results are cached in memory per input and last observation.
"""

import math
import random
import re
import statistics
import threading
import time
import urllib.parse
from datetime import date

from .forecast import acf, adf, chi2_sf, kpss, ljung_box
from .garch import quantile

TRANSFORMS = ("AUTO", "RET", "PCT", "DIFF", "LEVEL")
PER_YEAR = {"D": 252, "W": 52, "M": 12, "Q": 4, "A": 1}
MIN_OBS = 30
MAX_OBS = 5000          # most recent observations kept (bounded CPU for the shuffle null)
BOOT = 200
SHUFFLES = 30
ACF_LAGS = 20
LB_LAGS = (5, 10, 20)
VR_QS = (2, 4, 8, 16)
CACHE_TTL = 6 * 3600
NORM = statistics.NormalDist()
_ID = re.compile(r"^(\^?[A-Z0-9.\-]+|[A-Z]+:[A-Z0-9_.]+)$")


def _r(x):
    if x is None or isinstance(x, (bool, int, str)):
        return x
    return float(f"{x:.8g}") if math.isfinite(x) else None


def _rr(v):
    if isinstance(v, dict):
        return {k: _rr(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_rr(x) for x in v]
    return _r(v) if isinstance(v, float) else v


def p_two(z: float) -> float:
    return 2 * (1 - NORM.cdf(abs(z)))


# ---------------------------------------------------------------- moments and normality

def _central(x: list[float]) -> tuple[float, float, float, float]:
    n = len(x)
    m = math.fsum(x) / n
    d = [v - m for v in x]
    m2 = math.fsum(v * v for v in d) / n
    m3 = math.fsum(v ** 3 for v in d) / n
    m4 = math.fsum(v ** 4 for v in d) / n
    return m, m2, m3, m4


def skew_kurt(x: list[float]) -> tuple[float, float, float, float]:
    """(g1, g2, G1, G2): population skewness / excess kurtosis and the adjusted sample estimators."""
    n = len(x)
    _, m2, m3, m4 = _central(x)
    if m2 <= 0:
        return 0.0, 0.0, 0.0, 0.0
    g1 = m3 / m2 ** 1.5
    g2 = m4 / (m2 * m2) - 3
    G1 = g1 * math.sqrt(n * (n - 1)) / (n - 2)
    G2 = ((n + 1) * g2 + 6) * (n - 1) / ((n - 2) * (n - 3))
    return g1, g2, G1, G2


def moments(x: list[float], ann: int | None = None, seed: int = 7) -> dict:
    n = len(x)
    m, m2, _, m4 = _central(x)
    sd = math.sqrt(m2 * n / (n - 1))
    g1, g2, G1, G2 = skew_kurt(x)
    ses = math.sqrt(6 * n * (n - 1) / ((n - 2) * (n + 1) * (n + 3)))
    sek = 2 * ses * math.sqrt((n * n - 1) / ((n - 3) * (n + 5)))
    # iid bootstrap: raw power sums of the deviations from the full-sample mean, re-centred per resample
    rng = random.Random(seed)
    d1 = [v - m for v in x]
    d2 = [v * v for v in d1]
    d3 = [a * b for a, b in zip(d1, d2)]
    d4 = [v * v for v in d2]
    bm, bs, bk, bsd = [], [], [], []
    idx = range(n)
    for _ in range(BOOT):
        ii = rng.choices(idx, k=n)
        mu = sum([d1[i] for i in ii]) / n
        s2, s3, s4 = sum([d2[i] for i in ii]) / n, sum([d3[i] for i in ii]) / n, sum([d4[i] for i in ii]) / n
        c2 = s2 - mu * mu
        c3 = s3 - 3 * mu * s2 + 2 * mu ** 3
        c4 = s4 - 4 * mu * s3 + 6 * mu * mu * s2 - 3 * mu ** 4
        bm.append(m + mu)
        bsd.append(math.sqrt(max(c2, 0.0) * n / (n - 1)))
        if c2 > 0:
            b1, b2 = c3 / c2 ** 1.5, c4 / (c2 * c2) - 3
            bs.append(b1 * math.sqrt(n * (n - 1)) / (n - 2))
            bk.append(((n + 1) * b2 + 6) * (n - 1) / ((n - 2) * (n - 3)))
    out = {"n": n, "mean": m, "sd": sd, "min": min(x), "max": max(x), "median": statistics.median(x),
           "skew": G1, "kurt": G2, "g1": g1, "g2": g2,
           "se": {"mean": sd / math.sqrt(n), "sd": math.sqrt(max(m4 - m2 * m2, 0.0) / n) / (2 * sd) if sd else None,
                  "skew": ses, "kurt": sek},
           "se_boot": {"mean": statistics.stdev(bm), "sd": statistics.stdev(bsd), "skew": statistics.stdev(bs),
                       "kurt": statistics.stdev(bk), "B": BOOT}}
    if ann:
        out["ann"] = {"per_year": ann, "mean": m * ann, "vol": sd * math.sqrt(ann)}
    return out


def jarque_bera(x: list[float]) -> dict:
    n = len(x)
    g1, g2, _, _ = skew_kurt(x)
    jb = n / 6 * (g1 * g1 + g2 * g2 / 4)
    return {"stat": jb, "p": chi2_sf(jb, 2), "df": 2}


def skewtest(x: list[float]) -> tuple[float, float]:
    """D'Agostino (1970) Z for √b1 (scipy.stats.skewtest). n ≥ 8."""
    n = len(x)
    b2 = skew_kurt(x)[0]
    y = b2 * math.sqrt((n + 1) * (n + 3) / (6.0 * (n - 2)))
    beta2 = 3.0 * (n * n + 27 * n - 70) * (n + 1) * (n + 3) / ((n - 2.0) * (n + 5) * (n + 7) * (n + 9))
    w2 = -1 + math.sqrt(2 * (beta2 - 1))
    delta = 1 / math.sqrt(0.5 * math.log(w2))
    alpha = math.sqrt(2.0 / (w2 - 1))
    y = y if y != 0 else 1.0
    z = delta * math.log(y / alpha + math.sqrt((y / alpha) ** 2 + 1))
    return z, p_two(z)


def kurtosistest(x: list[float]) -> tuple[float, float]:
    """Anscombe & Glynn (1983) Z for b2 (scipy.stats.kurtosistest). n ≥ 20 (approximation poor below)."""
    n = len(x)
    _, m2, _, m4 = _central(x)
    b2 = m4 / (m2 * m2)
    e = 3.0 * (n - 1) / (n + 1)
    varb2 = 24.0 * n * (n - 2) * (n - 3) / ((n + 1) ** 2 * (n + 3) * (n + 5))
    xx = (b2 - e) / math.sqrt(varb2)
    sqrtbeta1 = 6.0 * (n * n - 5 * n + 2) / ((n + 7) * (n + 9)) * math.sqrt((6.0 * (n + 3) * (n + 5)) / (n * (n - 2) * (n - 3)))
    a = 6.0 + 8.0 / sqrtbeta1 * (2.0 / sqrtbeta1 + math.sqrt(1 + 4.0 / sqrtbeta1 ** 2))
    term1 = 1 - 2 / (9.0 * a)
    denom = 1 + xx * math.sqrt(2 / (a - 4.0))
    if denom == 0:
        return math.nan, math.nan
    term2 = math.copysign(1, denom) * ((1 - 2.0 / a) / abs(denom)) ** (1 / 3.0)
    z = (term1 - term2) / math.sqrt(2 / (9.0 * a))
    return z, p_two(z)


def dagostino(x: list[float]) -> dict | None:
    if len(x) < 20:
        return None
    zs, ps = skewtest(x)
    zk, pk = kurtosistest(x)
    k2 = zs * zs + zk * zk
    return {"stat": k2, "p": chi2_sf(k2, 2), "z_skew": zs, "p_skew": ps, "z_kurt": zk, "p_kurt": pk}


def histogram(x: list[float], mean: float, sd: float) -> dict:
    n = len(x)
    srt = sorted(x)
    iqr = quantile(srt, 0.75) - quantile(srt, 0.25)
    lo, hi = srt[0], srt[-1]
    width = 2 * iqr / n ** (1 / 3) if iqr > 0 else 0
    bins = max(10, min(60, math.ceil((hi - lo) / width) if width > 0 else 20))
    w = (hi - lo) / bins or 1.0
    counts = [0] * bins
    for v in x:
        counts[min(bins - 1, int((v - lo) / w))] += 1
    edges = [lo + i * w for i in range(bins + 1)]
    normal = None
    if sd > 0:
        nd = statistics.NormalDist(mean, sd)
        normal = [n * (nd.cdf(b) - nd.cdf(a)) for a, b in zip(edges, edges[1:])]
    return {"edges": edges, "counts": counts, "normal": normal}


def qq(x: list[float], points: int = 300) -> list[list[float]]:
    """Normal Q–Q points (Blom positions), standardised sample quantiles; evenly thinned, both ends kept."""
    n = len(x)
    m = math.fsum(x) / n
    sd = statistics.stdev(x)
    srt = sorted(x)
    idx = range(n) if n <= points else sorted({round(i * (n - 1) / (points - 1)) for i in range(points)})
    return [[NORM.inv_cdf((i + 1 - 0.375) / (n + 0.25)), (srt[i] - m) / sd if sd else 0.0] for i in idx]


# ---------------------------------------------------------------- tails

def var_es(x: list[float], q: float) -> dict:
    """Left (losses, positive numbers) and right tail at level q, empirical and Gaussian."""
    srt = sorted(x)
    n = len(x)
    m = math.fsum(x) / n
    sd = statistics.stdev(x)
    lq, rq = quantile(srt, q), quantile(srt, 1 - q)
    left = [v for v in srt if v <= lq]
    right = [v for v in srt if v >= rq]
    z = NORM.inv_cdf(q)
    phi = math.exp(-z * z / 2) / math.sqrt(2 * math.pi)
    return {"q": q, "var_left": -lq, "es_left": -math.fsum(left) / len(left), "n_left": len(left),
            "var_right": rq, "es_right": math.fsum(right) / len(right), "n_right": len(right),
            "gauss_var_left": -(m + z * sd), "gauss_es_left": -(m - sd * phi / q),
            "gauss_var_right": m - z * sd, "gauss_es_right": m + sd * phi / q}


def hill(x: list[float], k: int | None = None, side: str = "left") -> dict | None:
    """Hill estimator on the k largest of −x (left) or x (right); with the Hill plot."""
    tail = sorted((-v if side == "left" else v for v in x), reverse=True)
    pos = sum(1 for v in tail if v > 0)
    n = len(x)
    if k is None:
        k = min(250, max(10, round(0.05 * n)))
    # the k extremes must be a small part of that side's values: a level series with a handful of negative months
    # (monthly IPCA) has no left tail to speak of
    if pos < 20 or k > pos // 2:
        return None
    logs = [math.log(v) for v in tail[:pos]]
    cum = _prefix_sum(logs)

    def alpha(j):
        s = cum[j] / j - logs[j]
        return 1 / s if s > 0 else None
    a = alpha(k)
    kmax = min(pos - 1, max(k, n // 5), 400)
    step = max(1, (kmax - 5) // 80)
    plot = [[j, alpha(j)] for j in range(5, kmax + 1, step) if alpha(j) is not None]
    return {"k": k, "alpha": a, "se": a / math.sqrt(k) if a else None, "threshold": tail[k], "plot": plot,
            "share": k / n}


def _prefix_sum(xs):
    p, s = [0.0], 0.0
    for v in xs:
        s += v
        p.append(s)
    return p


# ---------------------------------------------------------------- dependence

def dependence(x: list[float]) -> dict:
    n = len(x)
    lags = min(ACF_LAGS, max(1, n // 4))
    m = math.fsum(x) / n
    sq = [(v - m) ** 2 for v in x]
    lb = [L for L in LB_LAGS if L < n // 2]
    return {"lags": lags, "band": 1.96 / math.sqrt(n), "acf": acf(x, lags), "acf_sq": acf(sq, lags),
            "ljung_box": [ljung_box(x, L) for L in lb], "mcleod_li": [ljung_box(sq, L) for L in lb]}


# ---------------------------------------------------------------- memory

def _scales(n: int, smin: int = 10, count: int = 16) -> list[int]:
    smax = n // 4
    if smax < smin:
        return []
    out = sorted({int(round(math.exp(math.log(smin) + i * (math.log(smax) - math.log(smin)) / (count - 1))))
                  for i in range(count)})
    return [s for s in out if smin <= s <= smax]


def _slope(xs: list[float], ys: list[float]) -> float:
    mx, my = math.fsum(xs) / len(xs), math.fsum(ys) / len(ys)
    sxx = math.fsum((a - mx) ** 2 for a in xs)
    return math.fsum((a - mx) * (b - my) for a, b in zip(xs, ys)) / sxx


def rs_expected(s: int) -> float:
    """Anis–Lloyd (1976) expected R/S of s iid normal draws with Peters' (s − ½)/s factor."""
    g = math.exp(math.lgamma((s - 1) / 2) - math.lgamma(s / 2)) / math.sqrt(math.pi)
    return (s - 0.5) / s * g * math.fsum(math.sqrt((s - i) / i) for i in range(1, s))


def rescaled_range(x: list[float], s: int) -> float | None:
    vals = []
    for b in range(len(x) // s):
        blk = x[b * s:(b + 1) * s]
        m = math.fsum(blk) / s
        z = mx = mn = 0.0
        ss = 0.0
        for v in blk:
            d = v - m
            z += d
            ss += d * d
            mx, mn = max(mx, z), min(mn, z)
        sd = math.sqrt(ss / s)
        if sd > 0:
            vals.append((mx - mn) / sd)
    return math.fsum(vals) / len(vals) if vals else None


def hurst_rs(x: list[float], scales: list[int] | None = None) -> dict | None:
    scales = scales or _scales(len(x))
    pts = [(s, rescaled_range(x, s)) for s in scales]
    pts = [(s, r) for s, r in pts if r and r > 0]
    if len(pts) < 4:
        return None
    ls = [math.log(s) for s, _ in pts]
    lr = [math.log(r) for _, r in pts]
    le = [math.log(rs_expected(s)) for s, _ in pts]
    h = _slope(ls, lr)
    h_iid = _slope(ls, le)
    return {"h": h, "h_iid": h_iid, "h_corrected": 0.5 + _slope(ls, [a - b for a, b in zip(lr, le)]),
            "points": [[s, r, math.exp(e)] for (s, r), e in zip(pts, le)]}


def dfa(x: list[float], scales: list[int] | None = None) -> dict | None:
    """DFA-1: profile, linear fit in non-overlapping boxes taken from both ends, F(s) = RMS of the residuals."""
    n = len(x)
    scales = scales or _scales(n)
    m = math.fsum(x) / n
    y, acc = [], 0.0
    for v in x:
        acc += v - m
        y.append(acc)
    pts = []
    for s in scales:
        boxes = n // s
        if boxes < 2:
            continue
        tm = (s - 1) / 2
        stt = math.fsum((t - tm) ** 2 for t in range(s))
        f2 = []
        for start in [b * s for b in range(boxes)] + [n - (b + 1) * s for b in range(boxes)]:
            seg = y[start:start + s]
            ym = math.fsum(seg) / s
            b1 = math.fsum((t - tm) * (v - ym) for t, v in enumerate(seg)) / stt
            f2.append(math.fsum((v - ym - b1 * (t - tm)) ** 2 for t, v in enumerate(seg)) / s)
        f = math.sqrt(math.fsum(f2) / len(f2))
        if f > 0:
            pts.append((s, f))
    if len(pts) < 4:
        return None
    return {"alpha": _slope([math.log(s) for s, _ in pts], [math.log(f) for _, f in pts]),
            "points": [[s, f] for s, f in pts]}


def shuffle_null(x: list[float], sims: int | None = None, seed: int = 12345) -> dict | None:
    scales = _scales(len(x))
    sims = sims or (SHUFFLES if len(x) <= 2500 else 20)
    if len(scales) < 4:
        return None
    rng = random.Random(seed)
    hs, al = [], []
    xs = list(x)
    for _ in range(sims):
        rng.shuffle(xs)
        h = hurst_rs(xs, scales)
        d = dfa(xs, scales)
        if h:
            hs.append(h["h"])
        if d:
            al.append(d["alpha"])
    if len(hs) < 5 or len(al) < 5:
        return None
    hs.sort()
    al.sort()
    return {"sims": sims, "rs": [quantile(hs, 0.05), quantile(hs, 0.5), quantile(hs, 0.95)],
            "dfa": [quantile(al, 0.05), quantile(al, 0.5), quantile(al, 0.95)]}


def variance_ratio(x: list[float], qs=VR_QS) -> list[dict]:
    """Lo–MacKinlay (1988) overlapping variance ratio with the iid z and the heteroskedasticity-robust z*."""
    T = len(x)
    mu = math.fsum(x) / T
    d = [v - mu for v in x]
    d2 = [v * v for v in d]
    sum2 = math.fsum(d2)
    va = sum2 / (T - 1)
    cum = _prefix_sum(x)
    out = []
    for q in qs:
        if q >= T / 4 or va <= 0:
            continue
        m = q * (T - q + 1) * (1 - q / T)
        vc = math.fsum((cum[t + 1] - cum[t + 1 - q] - q * mu) ** 2 for t in range(q - 1, T)) / m
        vr = vc / va
        z = (vr - 1) / math.sqrt(2 * (2 * q - 1) * (q - 1) / (3 * q * T))
        theta = 0.0
        for j in range(1, q):
            delta = T * math.fsum(d2[t] * d2[t - j] for t in range(j, T)) / (sum2 * sum2)
            theta += (2 * (q - j) / q) ** 2 * delta
        zs = math.sqrt(T) * (vr - 1) / math.sqrt(theta) if theta > 0 else None
        out.append({"q": q, "vr": vr, "z": z, "p": p_two(z), "z_robust": zs, "p_robust": p_two(zs) if zs is not None else None})
    return out


# ---------------------------------------------------------------- extras (analysis pack: scipy / statsmodels)

SW_MAX = 5000
FIT_NAMES = ("norm", "t", "skewnorm", "laplace")
FIT_K = {"norm": 2, "t": 3, "skewnorm": 3, "laplace": 2}
FIT_PARAMS = {"norm": ("loc", "scale"), "t": ("df", "loc", "scale"), "skewnorm": ("a", "loc", "scale"),
              "laplace": ("loc", "scale")}
H0 = ["H0: a série é normal (média e desvio estimados)", "H0: the series is normal (mean and s.d. estimated)"]


def ad_pvalue(a2: float, n: int) -> float:
    """p of the Anderson–Darling normality test, case 4 (mean and variance estimated): D'Agostino & Stephens (1986,
    table 4.9) on A*² = A²(1 + 0.75/n + 2.25/n²)."""
    a = a2 * (1 + 0.75 / n + 2.25 / (n * n))
    if a >= 0.6:
        return math.exp(1.2937 - 5.709 * a + 0.0186 * a * a)
    if a >= 0.34:
        return math.exp(0.9177 - 4.279 * a - 1.38 * a * a)
    if a >= 0.2:
        return 1 - math.exp(-8.318 + 42.796 * a - 59.938 * a * a)
    return 1 - math.exp(-13.436 + 101.14 * a - 223.73 * a * a)


def shapiro_wilk(x: list[float]) -> dict:
    from . import packs
    packs.require("analysis")
    from scipy import stats
    n = len(x)
    step = -(-n // SW_MAX)                       # ceil: deterministic thinning only above the algorithm's n limit
    xs = x[::step] if step > 1 else x
    w, p = stats.shapiro(xs)
    return {"stat": float(w), "p": float(p), "n": len(xs), "subsampled": step > 1, "step": step,
            "reject_5": bool(p < 0.05), "h0": H0}


def lilliefors_test(x: list[float]) -> dict:
    from . import packs
    packs.require("analysis")
    from statsmodels.stats.diagnostic import lilliefors
    d, p = lilliefors(x, dist="norm", pvalmethod="approx")
    _, pt = lilliefors(x, dist="norm", pvalmethod="table")
    return {"stat": float(d), "p": float(p), "p_table": float(pt), "pvalmethod": "approx", "n": len(x),
            "reject_5": bool(p < 0.05), "h0": H0}


def anderson_darling(x: list[float]) -> dict:
    from . import packs
    packs.require("analysis")
    import warnings
    from scipy import stats
    with warnings.catch_warnings():              # scipy >= 1.17 asks for `method`; the tabulated critical values are wanted
        warnings.simplefilter("ignore", FutureWarning)
        r = stats.anderson(x, dist="norm")
    n = len(x)
    crit = [{"level": float(l) / 100, "value": float(c)} for l, c in zip(r.significance_level, r.critical_values)]
    c5 = next(c["value"] for c in crit if abs(c["level"] - 0.05) < 1e-9)
    return {"stat": float(r.statistic), "p": ad_pvalue(float(r.statistic), n), "critical": crit, "n": n,
            "reject_5": bool(r.statistic > c5), "h0": H0}


def _fit_one(name: str, z: list[float]):
    """MLE of one family on the standardised data z -> (scipy parameter tuple, loglik); best of several starts."""
    import numpy as np
    from scipy import stats
    d = getattr(stats, name)
    arr = np.asarray(z)
    starts: list = [()]
    if name == "t":
        starts = [(df,) for df in (3.0, 6.0, 12.0, 30.0)]
    elif name == "skewnorm":
        starts = [(a,) for a in (0.0, -2.0, 2.0)]
    best = None
    for s in starts:
        try:
            par = d.fit(arr, *s)
        except Exception:        # noqa: BLE001 — a start that does not converge is dropped, the others decide
            continue
        ll = float(np.sum(d.logpdf(arr, *par)))
        if math.isfinite(ll) and (best is None or ll > best[1]):
            best = (par, ll)
    return best


def _implied(d, par, qs=(0.01, 0.05), mean_exists: bool = True) -> list[dict]:
    """VaR (loss = -quantile) and ES of both tails of the fitted distribution, per period. ES is None (infinite) when
    the mean does not exist (Student-t with df <= 1)."""
    import warnings
    from scipy import integrate
    out = []
    for q in qs:
        vl, vr = -float(d.ppf(q, *par)), float(d.ppf(1 - q, *par))
        if mean_exists:
            with warnings.catch_warnings():     # a heavy t (df just above 1) makes quad complain; the value is still used
                warnings.simplefilter("ignore")
                es_l = -integrate.quad(lambda u: d.ppf(u, *par), 0, q, limit=100)[0] / q
                es_r = integrate.quad(lambda u: d.ppf(u, *par), 1 - q, 1, limit=100)[0] / q
        else:
            es_l = es_r = None
        out.append({"q": q, "var_left": vl, "es_left": es_l, "var_right": vr, "es_right": es_r})
    return out


def fit_distributions(x: list[float]) -> dict:
    """MLE fits ranked by AIC with the KS distance and the implied VaR/ES (parameters in the units of x)."""
    from . import packs
    packs.require("analysis")
    import numpy as np
    from scipy import stats
    n = len(x)
    m = math.fsum(x) / n
    sd = statistics.pstdev(x)
    z = [(v - m) / sd for v in x]
    fits, errors = [], []
    for name in FIT_NAMES:
        try:
            r = _fit_one(name, z)
        except Exception as e:      # noqa: BLE001 — one failing family never takes the others down
            errors.append({"name": name, "error": f"{type(e).__name__}: {e}"})
            continue
        if r is None:
            errors.append({"name": name, "error": "no convergence"})
            continue
        par_z, ll_z = r
        par = list(par_z)                          # location and scale are the last two parameters of every family
        par[-2] = m + sd * par_z[-2]
        par[-1] = sd * par_z[-1]
        d = getattr(stats, name)
        ll = ll_z - n * math.log(sd)
        k = FIT_K[name]
        try:
            ks = float(stats.kstest(np.asarray(x), lambda v, d=d, p=tuple(par): d.cdf(v, *p)).statistic)
        except Exception:           # noqa: BLE001
            ks = None
        try:
            implied = _implied(d, tuple(par), mean_exists=not (name == "t" and par[0] <= 1))
        except Exception as e:      # noqa: BLE001
            implied = {"error": f"{type(e).__name__}: {e}"}
        fits.append({"name": name, "k": k, "params": dict(zip(FIT_PARAMS[name], map(float, par))), "loglik": ll,
                     "aic": 2 * k - 2 * ll, "bic": k * math.log(n) - 2 * ll, "ks": ks, "implied": implied})
    fits.sort(key=lambda f: f["aic"])
    for i, f in enumerate(fits):
        f["rank"] = i + 1
        f["delta_aic"] = f["aic"] - fits[0]["aic"]
    return {"fits": fits, "errors": errors, "best": fits[0]["name"] if fits else None, "n": n,
            "ks_note": ["a distância KS é descritiva: o p-valor é inválido com parâmetros estimados",
                        "the KS distance is descriptive: its p-value is invalid with estimated parameters"]}


def extras(x: list[float]) -> dict:
    """Everything that needs the analysis pack (call only when packs.available("analysis"))."""
    from . import packs
    out = {}
    for key, fn in (("shapiro", shapiro_wilk), ("lilliefors", lilliefors_test), ("anderson", anderson_darling),
                    ("fit", fit_distributions)):
        try:
            out[key] = fn(x)
        except packs.PackMissing:
            raise
        except Exception as e:      # noqa: BLE001 — one failing part never 500s SDIAG; the UI shows the error
            out[key] = {"error": f"{type(e).__name__}: {e}"}
    return out


# ---------------------------------------------------------------- the whole diagnosis

def detect_freq(dates: list[str]) -> str:
    if len(dates) < 3:
        return "A"
    ds = [date.fromisoformat(d[:10]) for d in dates[-60:]]
    gaps = sorted((b - a).days for a, b in zip(ds, ds[1:]))
    g = gaps[len(gaps) // 2]
    return "D" if g <= 4 else "W" if g <= 10 else "M" if g <= 45 else "Q" if g <= 140 else "A"


def transform(dates: list[str], values: list[float], tr: str) -> tuple[list[str], list[float]]:
    if tr == "LEVEL":
        return list(dates), list(values)
    if tr in ("RET", "PCT") and any(v <= 0 for v in values):
        raise ValueError("retornos exigem valores positivos: use DIFF ou LEVEL / returns require positive values: use DIFF or LEVEL")
    pairs = list(zip(values, values[1:]))
    if tr == "RET":
        xs = [math.log(b / a) for a, b in pairs]
    elif tr == "PCT":
        xs = [b / a - 1 for a, b in pairs]
    elif tr == "DIFF":
        xs = [b - a for a, b in pairs]
    else:
        raise ValueError(f"tr ∈ {list(TRANSFORMS)}")
    return dates[1:], xs


def diagnose(dates: list[str], values: list[float], tr: str = "RET", per_year: int | None = None,
             k: int | None = None, kind: str = "security") -> dict:
    """Every statistic of the transformed series (pure)."""
    warnings = []
    auto = None
    if tr == "AUTO":
        kp = kpss(values)
        tr = "LEVEL" if kp and not kp["stationarity_rejected"] else "DIFF"
        auto = {"kpss_level": kp, "chosen": tr}
    xd, x = transform(dates, values, tr)
    if len(x) > MAX_OBS:
        xd, x = xd[-MAX_OBS:], x[-MAX_OBS:]
        warnings.append("max_obs")
    n = len(x)
    if n < MIN_OBS:
        raise ValueError(f"série curta: {n} observações (mínimo {MIN_OBS}) / short series: {n} observations (minimum {MIN_OBS})")
    if statistics.pstdev(x) == 0:
        raise ValueError("série constante: sem variação para analisar / constant series: no variation to analyze")
    freq = detect_freq(xd)
    ann = per_year or PER_YEAR[freq]
    mom = moments(x, ann if tr in ("RET", "PCT") else None)
    stat = {"adf": adf(x), "kpss": kpss(x)}
    if tr == "LEVEL" and stat["kpss"] and stat["kpss"]["stationarity_rejected"]:
        warnings.append("level_nonstationary")
    if kind == "security" and tr == "LEVEL":
        warnings.append("price_levels")
    xc = [v - mom["mean"] for v in x]   # Hill measures the tails from the centre (matters for level series)
    tails = {"levels": [var_es(x, q) for q in (0.01, 0.05)],
             "hill_left": hill(xc, k, "left"), "hill_right": hill(xc, k, "right")}
    for side in ("hill_left", "hill_right"):
        h = tails[side]
        if h and h["alpha"] and h["alpha"] <= 4:
            warnings.append("kurtosis_may_not_exist")
            break
    from . import packs
    ex = extras(x) if packs.available("analysis") else None
    return {"tr": tr, "auto": auto, "freq": freq, "n": n, "first": xd[0], "last": xd[-1],
            "extras": ex, "needs_pack": None if ex else "analysis",
            "x_dates": xd[-1500:], "x": x[-1500:],
            "moments": mom, "jarque_bera": jarque_bera(x), "dagostino": dagostino(x),
            "hist": histogram(x, mom["mean"], mom["sd"]), "qq": qq(x),
            "tails": tails, "dependence": dependence(x),
            "memory": {"rs": hurst_rs(x), "dfa": dfa(x), "null": shuffle_null(x), "vr": variance_ratio(x),
                       "increments": tr != "LEVEL"},
            "stationarity": stat, "warnings": warnings}


# ---------------------------------------------------------------- inputs and HTTP

def load(q) -> dict:
    """{kind, id, label, unit, source, dates, values, stale} for ?id= (security or SERIES id) or ?expr= (CALC)."""
    expr = urllib.parse.unquote(q.get("expr") or "").strip()
    sid = urllib.parse.unquote(q.get("id") or "").strip().upper()
    y = q.get("years")
    years = int(y) if (y or "").isdigit() and 1 <= int(y) <= 40 else None
    if y and years is None:
        raise ValueError("years entre 1 e 40 / years between 1 and 40")
    if expr or (sid and not _ID.match(sid)):
        from .calc import h_calc   # lazy: calc → app
        text = expr or sid
        c = h_calc({"expr": text, "years": str(years or 15)})
        obs = [(o["date"][:10], float(o["value"])) for o in c["obs"]]
        return {"kind": "expr", "id": text, "label": text, "unit": "", "source": " + ".join(c.get("sources") or []),
                "dates": [d for d, _ in obs], "values": [v for _, v in obs], "stale": c.get("stale", False),
                "years": years or 15}
    if not sid:
        raise ValueError("informe um ativo (PETR4), uma série (SGS:433) ou uma expressão do CALC (ACC(SGS:433,12)) / provide an asset (PETR4), a series (SGS:433) or a CALC expression (ACC(SGS:433,12))")
    from .forecast import load_input
    is_sec = ":" not in sid
    yrs = years or (5 if is_sec else 15)
    src = load_input(sid, yrs)
    return src | {"years": yrs}


_cache: dict[tuple, tuple[float, dict]] = {}
_lock = threading.Lock()


def h_mstats(q):
    if q.get("tr") and q["tr"].upper() not in TRANSFORMS:
        raise ValueError(f"tr ∈ {list(TRANSFORMS)}")
    src = load(q)
    tr = (q.get("tr") or ("RET" if src["kind"] == "security" else "AUTO")).upper()
    k = int(q["k"]) if (q.get("k") or "").isdigit() and int(q["k"]) >= 5 else None
    if not src["dates"]:
        raise LookupError("sem observações / no observations")
    from . import packs
    key = (src["kind"], src["id"], tr, src["years"], k, src["dates"][-1], len(src["dates"]), src["values"][-1],
           packs.available("analysis"))
    with _lock:
        hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1] | {"cached": True}
    crypto = src["kind"] == "security" and src["id"].endswith(".CRYPTO")
    res = diagnose(src["dates"], src["values"], tr, 365 if crypto and tr in ("RET", "PCT") else None, k, src["kind"])
    out = _rr({"id": src["id"], "label": src["label"], "unit": src.get("unit") or "", "kind": src["kind"],
               "source": src.get("source"), "stale": bool(src.get("stale")), "years": src["years"],
               "tr_requested": tr, **res, "computed_at": date.today().isoformat()})
    with _lock:
        if len(_cache) > 32:
            _cache.clear()
        _cache[key] = (time.time(), out)
    return out | {"cached": False}


ROUTES_GET = [(r"^/api/mstats$", h_mstats)]
