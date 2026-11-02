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
"""

import hashlib
import json
import math
from datetime import date, timedelta
from operator import mul
from statistics import NormalDist

from . import store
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
_N = NormalDist()

# MacKinnon (2010), Table 2 (constant): [τ∞, β₁, β₂] for 1%, 5%, 10%; N = number of variables.
CRIT_C = {
    1: ((-3.43035, -6.5393, -16.786), (-2.86154, -2.8903, -4.234), (-2.56677, -1.5384, -2.809)),
    2: ((-3.89644, -10.9519, -22.527), (-3.33613, -6.1101, -6.823), (-3.04445, -4.2412, -2.720)),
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
            raise ValueError("matriz singular")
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
        raise ValueError("série sem variação")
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
    return {lab: t0 + b1 / nobs + b2 / nobs ** 2 for lab, (t0, b1, b2) in zip(("1%", "5%", "10%"), CRIT_C[N])}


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
        raise ValueError("série curta para ADF")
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
        raise ValueError("ADF: regressão singular")
    p = best[1]
    y, cols = design(p, p)
    r = ols_cols(y, cols)
    stat = r["t"][0]
    if stat is None:
        raise ValueError("ADF: resíduos nulos")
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
            exit_: float = EXIT_DEFAULT, cost_bps: float = COST_DEFAULT, window: int = WINDOW_DEFAULT) -> dict:
    n = len(dates)
    if n < MIN_OBS:
        raise ValueError(f"poucos pregões em comum: {n} (mínimo {MIN_OBS})")
    la, lb = [math.log(x) for x in pa], [math.log(x) for x in pb]
    k = max(60, min(n - 30, int(round(n * split))))
    eg = engle_granger(la[:k], lb[:k])
    alpha, beta = eg["alpha"], eg["beta"]
    spread = [ya - alpha - beta * xb for ya, xb in zip(la, lb)]
    ins = spread[:k]
    sd = math.sqrt(sum(s * s for s in ins) / (k - 1))
    if sd <= 0:
        raise ValueError("spread sem variação")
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
            "oos_adf": oos, "half_life": hl["half_life"], "ar_b": hl["b"], "theta": hl["theta"],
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
        raise ValueError(f"{key}: número inválido") from None
    if not lo <= x <= hi:
        raise ValueError(f"{key} entre {lo:g} e {hi:g}")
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
        raise ValueError("informe a e b (ex.: a=PETR4&b=PETR3)")
    if a == b:
        raise ValueError("a e b iguais")
    years, since = _since(q)
    split = _float(q, "split", SPLIT_DEFAULT * 100, 30, 95) / 100
    entry = _float(q, "entry", ENTRY_DEFAULT, 0.5, 5)
    exit_ = _float(q, "exit", EXIT_DEFAULT, 0, 3)
    if exit_ >= entry:
        raise ValueError("exit deve ser menor que entry")
    cost = _float(q, "cost", COST_DEFAULT, 0, 200)
    window = int(_float(q, "window", WINDOW_DEFAULT, 20, 750))
    closes, errors, sources = load_series([a, b])
    for t in (a, b):
        if t not in closes:
            raise LookupError(f"{t}: {errors.get(t) or 'sem preços'}")
    ds, pa, pb = align(closes[a], closes[b], since)
    res = analyse(ds, pa, pb, split, entry, exit_, cost, window)
    return {"a": a, "b": b, "years": years, "sources": [sources.get(a), sources.get(b)], "computed_at": now_iso(), **res}


def h_pair_scan(q):
    """PAIR SCAN: Engle–Granger test of every pair in a list (both directions), ranked by p-value then half-life.

    GET /api/pair/scan?tickers=PETR4,PETR3,VALE3&years=3  (≤ 15 tickers)"""
    from .corrmap import parse_tickers
    tickers = parse_tickers(q.get("tickers"), 100)
    if len(tickers) < 2:
        raise ValueError("informe ao menos 2 tickers (tickers=PETR4,PETR3,…)")
    if len(tickers) > SCAN_MAX:
        raise ValueError(f"no máximo {SCAN_MAX} tickers ({SCAN_MAX * (SCAN_MAX - 1) // 2} pares)")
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
