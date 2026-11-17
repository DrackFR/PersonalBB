"""REGM: market regimes from a Gaussian hidden Markov model on log returns (pure Python: no numpy in the worker).

Model. K hidden states (default 4, ?k=2..5); each state j emits the period's log return r_t ~ N(μ_j, σ_j²); the state
follows a first-order Markov chain with transition matrix A. Returns are daily (?freq=D, default) or weekly (W: last
close of each ISO week) log returns of dividend-adjusted closes, from the same price path as CHART (app.h_prices;
brapi indices such as ^BVSP through stats_api.closes), over the last ?years (default 10).

Fit. Baum–Welch (EM) with per-step scaling (Rabiner): forward α̂_t normalised to sum 1 with c_t its normaliser,
backward β̂_t divided by c_{t+1}; log-likelihood = Σ log c_t, smoothed probabilities γ_t = α̂_t·β̂_t. Deterministic
start: 2-D k-means (Lloyd, 25 rounds) on the trailing mean and trailing standard deviation of the returns (20 days, or
8 weeks), standardised, with the centroids seeded from K equal groups of the series sorted by trailing volatility; the
initial μ/σ come from those clusters and A from their transition counts (+1). At most 100 EM iterations; stops when
the log-likelihood gain is below 1e-5 per observation. Each σ² has a floor of 1e-3 × the sample variance (numerical
guard only). Two data guards keep a state from being spent on glitches: (1) returns are fitted after a robust clip
at median ± 10 × 1.4826·MAD of the non-zero returns (an unadjusted split or bad print would otherwise take a whole state
of its own — maximum likelihood always isolates a ~40σ point); the unclipped returns are kept for segment price returns
and display; (2) exact-zero returns (unchanged or forward-filled closes, common on illiquid tickers) are treated as
missing observations: emission 1 in every state and no weight in the M-step, so they cannot form a near-zero-σ state
that flickers. The log-likelihood is that of the observed (non-zero) returns and BIC uses their count. The most likely
path is the Viterbi path (log space), with the same clipping and missing-data treatment.

Labels (by μ and σ of each state):
  - K ≥ 3: the highest-σ state is "Crash" when its μ is negative;
  - of the remaining states, the highest μ is "Alta" and the lowest μ is "Baixa";
  - the others are "Lateral" (numbered by μ, highest first, when there is more than one: K = 5 without a crash);
  - K = 2: Alta / Baixa by μ only (no crash rule).
So K = 4 normally gives Alta / Lateral / Baixa / Crash; when the most volatile state has a positive mean (a violent
rally regime), there is no Crash and two Lateral states appear instead.

Outputs: states (label, μ and σ annualised — ×252 / √252 daily, ×52 / √52 weekly —, share of time on the Viterbi path,
expected duration 1/(1 − p_ii) in periods and trading days), the transition matrix, the current state — the most
probable state at the last bar (γ_T, which is also the filtered probability) with the full probability vector, plus
the Viterbi state and how long the current Viterbi segment has lasted —, segments of the Viterbi path (most recent
last) with their price return, the daily path (date, state, smoothed probability of that state), a histogram of
segment durations per state, log-likelihood and BIC (−2 LL + p ln n, n = non-zero returns, p = K² + 2K − 1). Results are cached in the kv
table keyed by ticker, frequency, years, K, last bar date and number of bars.
"""

import math
import time
from datetime import date, timedelta
from operator import mul

from . import kvcache, native

K_DEFAULT = 4
K_MIN, K_MAX = 2, 5
MAX_ITER = 100
TOL = 1e-5           # log-likelihood gain per observation that stops EM
VAR_FLOOR = 1e-3     # × sample variance
PER_YEAR = {"D": 252, "W": 52}
DAYS_PER = {"D": 1, "W": 5}
CACHE_TTL = 30 * 86400  # the key already carries the last bar date
DUR_BINS = [(1, 1), (2, 5), (6, 10), (11, 21), (22, 63), (64, 126), (127, None)]
ORDER = {"alta": 0, "lateral": 1, "baixa": 2, "crash": 3}
NAMES = {"alta": ("Alta", "Bull"), "lateral": ("Lateral", "Sideways"), "baixa": ("Baixa", "Bear"), "crash": ("Crash", "Crash")}
LOG_2PI = math.log(2 * math.pi)


# ---------------------------------------------------------------- initialisation

def _rolling(x: list[float], w: int) -> tuple[list[float], list[float]]:
    """Trailing mean and standard deviation over up to w points (fewer at the start)."""
    means, sds = [], []
    s = s2 = 0.0
    for t, v in enumerate(x):
        s += v
        s2 += v * v
        if t >= w:
            o = x[t - w]
            s -= o
            s2 -= o * o
        n = min(t + 1, w)
        m = s / n
        means.append(m)
        sds.append(math.sqrt(max(s2 / n - m * m, 0.0)))
    return means, sds


def kmeans_init(x: list[float], k: int, window: int = 20, rounds: int = 25) -> list[int]:
    """Deterministic cluster label per observation (see the module docstring)."""
    nat = native.module()
    got = nat.regimes_kmeans_start(x, k, window) if nat is not None else None
    f1, f2, cents = got if got is not None else _kmeans_start(x, k, window)
    if nat is not None:
        return nat.hmm_kmeans(f1, f2, cents, rounds)
    return _kmeans_rounds(f1, f2, cents, rounds)


def _kmeans_start(x: list[float], k: int, window: int) -> tuple[list[float], list[float], list[list[float]]]:
    """Standardised features (trailing mean, trailing sd) and the k starting centroids: K equal groups of the series
    sorted by trailing volatility.

    Reference implementation of the Rust twin regimes_kmeans_start (sidecar/native/src/regimes.rs) that kmeans_init
    runs when the extension is built; it returns None (and this runs) for non-float input or a NaN in the sort key.
    Change both together; test_native_regimes checks that they agree exactly."""
    T = len(x)
    m, s = _rolling(x, window)

    def z(v):
        mu = sum(v) / len(v)
        sd = math.sqrt(sum((a - mu) ** 2 for a in v) / len(v)) or 1.0
        return [(a - mu) / sd for a in v]
    f1, f2 = z(m), z(s)
    order = sorted(range(T), key=lambda t: (f2[t], t))
    cents = []
    for g in range(k):
        idx = order[g * T // k:(g + 1) * T // k] or order[-1:]
        cents.append([sum(f1[i] for i in idx) / len(idx), sum(f2[i] for i in idx) / len(idx)])
    return f1, f2, cents


def _kmeans_rounds(f1: list[float], f2: list[float], cents: list[list[float]], rounds: int) -> list[int]:
    """Lloyd rounds from the given centroids (updated in place); label per observation.

    Reference implementation of the Rust twin (sidecar/native, kmeans_rounds) that kmeans_init runs when the
    extension is built (native.py). Change both together; test_native checks that they agree exactly."""
    T, k = len(f1), len(cents)
    lab = [0] * T
    for _ in range(rounds):
        new = [min(range(k), key=lambda j: (f1[t] - cents[j][0]) ** 2 + (f2[t] - cents[j][1]) ** 2) for t in range(T)]
        if new == lab and _ > 0:
            break
        lab = new
        for j in range(k):
            idx = [t for t in range(T) if lab[t] == j]
            if idx:
                cents[j] = [sum(f1[i] for i in idx) / len(idx), sum(f2[i] for i in idx) / len(idx)]
    return lab


def _init_params(x: list[float], k: int, lab: list[int], floor: float):
    """Starting μ, σ² per cluster (σ² floored), A from the label transition counts (+1) and a uniform π.

    Reference implementation of the Rust twin regimes_init_params (sidecar/native/src/regimes.rs), used when the
    extension is built and the inputs are plain floats / ints in range. Change both together."""
    nat = native.module()
    if nat is not None:
        got = nat.regimes_init_params(x, k, lab, floor)
        if got is not None:
            return got
    tot_m = sum(x) / len(x)
    tot_v = sum((v - tot_m) ** 2 for v in x) / len(x)
    means, vars_ = [], []
    for j in range(k):
        v = [x[t] for t in range(len(x)) if lab[t] == j]
        if len(v) < 2:
            means.append(tot_m + (j - (k - 1) / 2) * math.sqrt(tot_v) * 0.1)
            vars_.append(tot_v)
            continue
        mu = sum(v) / len(v)
        means.append(mu)
        vars_.append(max(sum((a - mu) ** 2 for a in v) / len(v), floor))
    cnt = [[1.0] * k for _ in range(k)]
    for a, b in zip(lab, lab[1:]):
        cnt[a][b] += 1
    A = [[c / sum(row) for c in row] for row in cnt]
    return means, vars_, A, [1.0 / k] * k


# ---------------------------------------------------------------- Baum–Welch

def _emissions(x, means, vars_, mask=None):
    """Columns B[j][t] = N(x_t; μ_j, σ_j²), floored at 1e-300 (no all-zero rows); 1.0 where mask[t] is 0 (missing)."""
    cols = []
    for m, v in zip(means, vars_):
        iv = 0.5 / v
        nrm = 1.0 / math.sqrt(2 * math.pi * v)
        e = math.exp
        col = [max(nrm * e(-(xt - m) * (xt - m) * iv), 1e-300) for xt in x]
        if mask is not None:
            col = [b if o else 1.0 for b, o in zip(col, mask)]
        cols.append(col)
    return cols


CLIP_MADS = 10.0


def prepare(x: list[float]) -> tuple[list[float], list[int]]:
    """(clipped returns, observed mask): clip at median ± CLIP_MADS·1.4826·MAD of the non-zero returns; mask 0 on
    exact-zero returns (treated as missing)."""
    nat = native.module()
    got = nat.regimes_prepare(x, CLIP_MADS) if nat is not None else None
    return (got[0], got[1]) if got is not None else _prepare(x)


def _prepare(x: list[float]) -> tuple[list[float], list[int]]:
    """Reference implementation of the Rust twin regimes_prepare (sidecar/native/src/regimes.rs), which returns None
    (and this runs) for non-float input or a NaN. Change both together; test_native_regimes checks they agree."""
    mask = [0 if v == 0.0 else 1 for v in x]
    nz = sorted(v for v in x if v != 0.0)
    if not nz:
        return list(x), mask

    def median(a):
        n = len(a)
        return a[n // 2] if n % 2 else 0.5 * (a[n // 2 - 1] + a[n // 2])
    med = median(nz)
    sc = 1.4826 * median(sorted(abs(v - med) for v in nz))
    if sc <= 0:
        m = sum(nz) / len(nz)
        sc = math.sqrt(sum((v - m) ** 2 for v in nz) / len(nz))
    if sc <= 0:
        return list(x), mask
    lo, hi = med - CLIP_MADS * sc, med + CLIP_MADS * sc
    return [v if v == 0.0 else min(max(v, lo), hi) for v in x], mask


def _forward_backward(Bc, A, pi):
    """Scaled forward-backward. Returns (alpha rows, beta rows, log-likelihood, w rows) where
    w_t[j] = B_t(j) β̂_t(j) / c_t (t ≥ 1), used for ξ."""
    K = len(A)
    T = len(Bc[0])
    rows = list(zip(*Bc))
    AT = [list(col) for col in zip(*A)]
    alpha = [None] * T
    c = [0.0] * T
    a = [p * b for p, b in zip(pi, rows[0])]
    s = sum(a)
    c[0] = s
    alpha[0] = [v / s for v in a]
    for t in range(1, T):
        prev = alpha[t - 1]
        a = [sum(map(mul, prev, col)) * b for col, b in zip(AT, rows[t])]
        s = sum(a)
        c[t] = s
        alpha[t] = [v / s for v in a]
    beta = [None] * T
    beta[T - 1] = [1.0] * K
    w = [None] * T
    for t in range(T - 1, 0, -1):
        ct = c[t]
        wt = [b * bt / ct for b, bt in zip(rows[t], beta[t])]
        w[t] = wt
        beta[t - 1] = [sum(map(mul, Ai, wt)) for Ai in A]
    ll = sum(math.log(v) for v in c)
    return alpha, beta, ll, w


def fit(x: list[float], k: int = K_DEFAULT, max_iter: int = MAX_ITER, tol: float = TOL, window: int = 20) -> dict:
    """Gaussian HMM by Baum–Welch. Returns {means, vars, A, pi, gamma (rows), ll, iterations, converged}."""
    T = len(x)
    if T < 10 * k:
        raise ValueError(f"poucos retornos ({T}) para {k} estados / too few returns ({T}) for {k} states")
    nat = native.module()
    got = nat.regimes_prepare(x, CLIP_MADS) if nat is not None else None
    if got is not None:
        x, mask, n_obs, tot_v = got
    else:
        x, mask = _prepare(x)
        n_obs, tot_v = sum(mask), None
    if n_obs < 10 * k:
        raise ValueError(f"poucos retornos não nulos ({n_obs}) para {k} estados / too few non-null returns ({n_obs}) for {k} states")
    if tot_v is None:
        tot_v = _observed_var(x, mask, n_obs)
    if tot_v <= 0:
        raise ValueError("série sem variação / series with no variation")
    floor = max(VAR_FLOOR * tot_v, 1e-14)
    means, vars_, A, pi = _init_params(x, k, kmeans_init(x, k, window), floor)
    em = nat.hmm_em if nat is not None else _em
    means, vars_, A, pi, gamma, ll, it, converged = em(x, mask, means, vars_, A, pi, floor, max_iter, tol)
    return {"means": means, "vars": vars_, "A": A, "pi": pi, "gamma": gamma, "ll": ll, "iterations": it,
            "converged": converged, "x_fit": x, "mask": mask, "n_obs": n_obs}


def _observed_var(x: list[float], mask: list[int], n_obs: int) -> float:
    """Population variance of the observed (mask 1) returns.

    Reference implementation of the variance regimes_prepare (sidecar/native/src/regimes.rs) returns with the
    clipped series (None when n_obs is 0 or `** 2` overflows: fit then runs this). Change both together."""
    obs = [v for v, o in zip(x, mask) if o]
    mu0 = sum(obs) / n_obs
    return sum((v - mu0) ** 2 for v in obs) / n_obs


def _em(x: list[float], mask: list[int], means: list[float], vars_: list[float], A: list[list[float]],
        pi: list[float], floor: float, max_iter: int, tol: float) -> tuple:
    """Baum–Welch from the given start, then the final E-step: (means, vars, A, pi, gamma rows, ll, iterations,
    converged).

    Reference implementation of the Rust twin (sidecar/native, em) that fit() runs when the extension is built
    (native.py). Change both together; test_native checks that they agree exactly."""
    T, k = len(x), len(means)
    ll_old = -math.inf
    converged = False
    it = 0
    for it in range(1, max_iter + 1):
        Bc = _emissions(x, means, vars_, mask)
        alpha, beta, ll, w = _forward_backward(Bc, A, pi)
        # γ columns and ξ sums: S[i][j] = Σ_t α̂_t(i) w_{t+1}(j); ξ_ij ∝ A_ij S_ij
        gcols = [[a[i] * b[i] for a, b in zip(alpha, beta)] for i in range(k)]
        acols = list(zip(*alpha[:-1]))
        wcols = list(zip(*w[1:]))
        new_A = []
        for i in range(k):
            row = [A[i][j] * sum(map(mul, acols[i], wcols[j])) for j in range(k)]
            s = sum(row)
            new_A.append([v / s for v in row] if s > 0 else A[i])
        new_means, new_vars = [], []
        for j in range(k):
            g = [gi * o for gi, o in zip(gcols[j], mask)]   # missing (zero) returns carry no weight
            sg = sum(g)
            if sg < 1e-9:
                new_means.append(means[j])
                new_vars.append(vars_[j])
                continue
            m = sum(map(mul, g, x)) / sg
            v = sum(gi * (xi - m) * (xi - m) for gi, xi in zip(g, x)) / sg
            new_means.append(m)
            new_vars.append(max(v, floor))
        s0 = sum(gc[0] for gc in gcols)
        pi = [gc[0] / s0 for gc in gcols]
        means, vars_, A = new_means, new_vars, new_A
        if ll - ll_old < tol * T:
            converged = True
            break
        ll_old = ll
    # final E-step at the returned parameters (γ and LL consistent with them)
    alpha, beta, ll, _ = _forward_backward(_emissions(x, means, vars_, mask), A, pi)
    gamma = [[a * b for a, b in zip(ar, br)] for ar, br in zip(alpha, beta)]
    return means, vars_, A, pi, gamma, ll, it, converged


def viterbi(x: list[float], means, vars_, A, pi, mask=None) -> list[int]:
    """Most likely state path (log space; mask 0 = missing observation, emission 1 in every state).

    Reference implementation of the Rust twin regimes_viterbi (sidecar/native/src/regimes.rs), used when the
    extension is built and the inputs are plain floats / ints with agreeing shapes. Change both together;
    test_native_regimes checks that they agree exactly."""
    nat = native.module()
    if nat is not None:
        got = nat.regimes_viterbi(x, means, vars_, A, pi, mask)
        if got is not None:
            return got
    K, T = len(means), len(x)
    lA = [[math.log(max(a, 1e-300)) for a in row] for row in A]
    lAT = [list(col) for col in zip(*lA)]
    lc = [-0.5 * (LOG_2PI + math.log(v)) for v in vars_]
    iv = [0.5 / v for v in vars_]

    zero = [0.0] * K

    def le(t):
        if mask is not None and not mask[t]:
            return zero
        xt = x[t]
        return [lc[j] - (xt - means[j]) ** 2 * iv[j] for j in range(K)]
    d = [math.log(max(p, 1e-300)) + e for p, e in zip(pi, le(0))]
    back = []
    for t in range(1, T):
        e = le(t)
        bp, nd = [], []
        for j in range(K):
            col = lAT[j]
            best_i, best = 0, d[0] + col[0]
            for i in range(1, K):
                v = d[i] + col[i]
                if v > best:
                    best_i, best = i, v
            bp.append(best_i)
            nd.append(best + e[j])
        back.append(bp)
        d = nd
    s = max(range(K), key=lambda j: d[j])
    path = [s]
    for bp in reversed(back):
        s = bp[s]
        path.append(s)
    path.reverse()
    return path


# ---------------------------------------------------------------- labelling and summaries

def label_states(means: list[float], sds: list[float]) -> list[str]:
    """Keys alta / lateral / lateral2… / baixa / crash per state index (rules in the module docstring)."""
    K = len(means)
    keys: list[str | None] = [None] * K
    rest = list(range(K))
    if K >= 3:
        hv = max(rest, key=lambda j: sds[j])
        if means[hv] < 0:
            keys[hv] = "crash"
            rest.remove(hv)
    rest.sort(key=lambda j: -means[j])
    keys[rest[0]] = "alta"
    if len(rest) > 1:
        keys[rest[-1]] = "baixa"
    mids = rest[1:-1]
    for n, j in enumerate(mids):
        keys[j] = "lateral" if len(mids) == 1 else f"lateral{n + 1}"
    return keys  # type: ignore[return-value]


def _base(key: str) -> str:
    return "lateral" if key.startswith("lateral") else key


def segments(path: list[int], dates: list[str], closes: list[float]) -> list[dict]:
    """Runs of the same state. dates/closes include the bar before the first return (closes[t] ↔ return t−1)."""
    out = []
    start = 0
    for t in range(1, len(path) + 1):
        if t == len(path) or path[t] != path[start]:
            out.append({"from": dates[start + 1], "to": dates[t], "state": path[start], "periods": t - start,
                        "return": closes[t] / closes[start] - 1})
            start = t
    return out


def dur_hist(lengths_days: list[int]) -> list[dict]:
    out = []
    for lo, hi in DUR_BINS:
        out.append({"lo": lo, "hi": hi, "n": sum(1 for d in lengths_days if d >= lo and (hi is None or d <= hi))})
    return out


def _summary(path: list[int], order: list[int], gamma: list[list[float]]) -> tuple:
    """Viterbi path and γ in display order: (path renumbered, share of time per state, mean γ per state, γ rows
    reordered, transition counts of the path, γ of the path's state at each bar).

    Reference implementation of the Rust twin regimes_summary (sidecar/native/src/regimes.rs) that analyse() runs
    when the extension is built (None for unexpected types or shapes: then this runs). Change both together;
    test_native_regimes checks that they agree exactly."""
    T, k = len(path), len(order)
    new_id = {old: n for n, old in enumerate(order)}
    path = [new_id[s] for s in path]
    shares = [sum(1 for s in path if s == n) / T for n in range(k)]
    share_prob = [sum(g[j] for g in gamma) / T for j in order]
    gamma = [[g[j] for j in order] for g in gamma]
    counts = [[0] * k for _ in range(k)]
    for a, b in zip(path, path[1:]):
        counts[a][b] += 1
    return path, shares, share_prob, gamma, counts, [gamma[t][path[t]] for t in range(T)]


def analyse(dates: list[str], closes: list[float], k: int = K_DEFAULT, freq: str = "D") -> dict:
    """dates/closes: price series (ascending, positive). Returns the REGM payload (without ticker/source)."""
    t0 = time.perf_counter()
    x = [math.log(b / a) for a, b in zip(closes, closes[1:])]
    T = len(x)
    ppy, dpp = PER_YEAR[freq], DAYS_PER[freq]
    f = fit(x, k, window=20 if freq == "D" else 8)
    path = viterbi(f["x_fit"], f["means"], f["vars"], f["A"], f["pi"], f["mask"])
    sds = [math.sqrt(v) for v in f["vars"]]
    keys = label_states(f["means"], sds)
    # display order: Alta, Lateral(s), Baixa, Crash; ids are renumbered in that order
    order = sorted(range(k), key=lambda j: (ORDER[_base(keys[j])], keys[j]))
    nat = native.module()
    got = nat.regimes_summary(path, order, f["gamma"]) if nat is not None else None
    path, shares, share_prob, gamma, counts, gpath = got if got is not None else _summary(path, order, f["gamma"])
    segs = segments(path, dates, closes)
    states = []
    for n, j in enumerate(order):
        key = keys[j]
        pt, en = NAMES[_base(key)]
        suffix = f" {key[7:]}" if key.startswith("lateral") and key != "lateral" else ""
        pii = f["A"][j][j]
        dur = 1 / (1 - pii) if pii < 1 else None
        segl = [s["periods"] * dpp for s in segs if s["state"] == n]
        states.append({
            "id": n, "key": _base(key), "label": pt + suffix, "label_en": en + suffix,
            "mu_ann": f["means"][j] * ppy, "sigma_ann": sds[j] * math.sqrt(ppy),
            "mu": f["means"][j], "sigma": sds[j],
            "share": shares[n], "share_prob": share_prob[n],
            "duration_periods": dur, "duration_days": dur * dpp if dur else None,
            "segments": len(segl), "active": bool(segl), "avg_segment_days": sum(segl) / len(segl) if segl else None,
            "dur_hist": dur_hist(segl),
        })
    A = [[f["A"][i][j] for j in order] for i in order]
    n_par = k * k + 2 * k - 1
    probs = gamma[-1]
    cur = max(range(k), key=lambda j: probs[j])  # filtered = smoothed at the last bar
    return {
        "k": k, "freq": freq, "n": T, "periods_per_year": ppy, "days_per_period": dpp,
        "start": dates[0], "end": dates[-1],
        "states": states, "transition": A, "transition_counts": counts,
        "current": {"state": cur, "prob": probs[cur], "probs": probs, "date": dates[-1],
                    "viterbi_state": path[-1], "since": segs[-1]["from"], "periods": segs[-1]["periods"],
                    "days": segs[-1]["periods"] * dpp, "return": segs[-1]["return"]},
        "segments": segs,
        "path": [[dates[t + 1], path[t], round(gpath[t], 4)] for t in range(T)],
        "prices": [[d, c] for d, c in zip(dates, closes)],
        "ll": f["ll"], "bic": -2 * f["ll"] + n_par * math.log(f["n_obs"]), "aic": -2 * f["ll"] + 2 * n_par, "params": n_par,
        "iterations": f["iterations"], "converged": f["converged"],
        "elapsed_ms": round((time.perf_counter() - t0) * 1000),
    }


# ---------------------------------------------------------------- handler

def _closes(ticker: str, years: int) -> tuple[dict[str, float], str, str | None]:
    """{date: adjusted close}, source label and security name, through the CHART price path."""
    t = ticker.upper()
    if t.startswith("^"):
        from . import stats_api
        c, src = stats_api.closes(t)
        return c, src, stats_api.label(t)
    from .app import h_prices  # lazy: app imports this module
    d = h_prices({"years": str(years)}, t)
    sec = d.get("security") or {}
    return ({b["date"]: (b.get("adj_close") or b["close"]) for b in d["bars"] if b.get("close")},
            " + ".join(d.get("sources") or []), sec.get("name"))


def _int(q, key, default, lo, hi):
    v = q.get(key)
    if v is None or v == "":
        return default
    if not str(v).isdigit() or not lo <= int(v) <= hi:
        raise ValueError(f"{key} deve ser um inteiro entre {lo} e {hi} / {key} must be an integer between {lo} and {hi}")
    return int(v)


def h_regm(q, ticker):
    t = ticker.upper()
    years = _int(q, "years", 10, 1, 30)
    k = _int(q, "k", K_DEFAULT, K_MIN, K_MAX)
    freq = (q.get("freq") or "D").upper()
    if freq not in PER_YEAR:
        raise ValueError("freq ∈ D, W")
    raw, source, name = _closes(t, years)
    cut = (date.today() - timedelta(days=366 * years)).isoformat()
    c = {d: v for d, v in raw.items() if d >= cut and v and v > 0}
    if freq == "W":
        from .stats import resample_last
        c = resample_last(c, "W")
    ds = sorted(c)
    need = (30 if freq == "D" else 15) * k
    if len(ds) - 1 < need:
        raise ValueError(f"histórico curto: {max(len(ds) - 1, 0)} retornos; {need} necessários para {k} estados "
                         f"({'diário' if freq == 'D' else 'semanal'}) / short history: {max(len(ds) - 1, 0)} returns; {need} needed for {k} states ({'daily' if freq == 'D' else 'weekly'})")
    closes = [c[d] for d in ds]
    key = f"regm:v2:{t}:{freq}:{years}:{k}:{ds[-1]}:{len(ds)}:{closes[-1]:.6g}"
    data, ingested, _ = kvcache.cached(key, CACHE_TTL, lambda: analyse(ds, closes, k, freq))
    return {"ticker": t, "name": name, "years": years, "source": source, "computed_at": ingested, **data}


ROUTES_GET = [(r"^/api/regm/([A-Za-z0-9.\-^]+)$", h_regm)]
