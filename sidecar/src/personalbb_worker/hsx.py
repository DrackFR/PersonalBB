"""HSN / HSP / SGP: spread variants of two securities (normalised, percentage / log ratio, statistical pair spread).

Data: dividend-adjusted closes of the CHART path (stats_api.closes, through pairs.load_series), inner-joined on the
dates both securities have a positive close. `dropped` counts the dates of the selected range that only one had. Each
security stays in its own currency.

mode=norm  A*_t = 100·A_t/A_0, B*_t = 100·B_t/B_0 (0 = first common date of the range); spread = A* − B* (points).
mode=pct   pct_t = (A_t/B_t − 1)·100 (%), lr_t = ln(A_t/B_t). Price levels, so only the path is meaningful when the
           two prices are on unrelated scales.
mode=stat  Hedge ratio on log prices, ln A = α + β ln B + s, over the whole range (in sample):
             OLS  β = Sxy/Sxx
             TLS  β = (Syy − Sxx + √((Syy − Sxx)² + 4 Sxy²)) / (2 Sxy)   (orthogonal regression)
           both with α = mean(ln A) − β·mean(ln B); the spread s is the vertical residual in either case.
           Rolling mean μ_t and sample sd σ_t over `window` sessions give the bands μ±σ, μ±2σ and z_t = (s_t − μ_t)/σ_t.
           Half-life: AR(1) Δs_t = a + b·s_{t−1} + u_t, half-life = −ln 2 / ln(1 + b) sessions, null unless −1 < b < 0.
           Engle–Granger: ADF (no constant, AIC lag) on the OLS residual with MacKinnon (2010) N=2 critical values and
           MacKinnon (1994) p-value (pairs.engle_granger); always on the OLS residual, also when hedge=tls.
           Correlation: Pearson of daily log returns, full range and rolling over `window` returns.
"""

from __future__ import annotations

import math
from datetime import date, timedelta

from .net import now_iso
from .pairs import engle_granger, half_life, linreg, load_series

PERIODS = {"1M": 31, "3M": 92, "6M": 183, "1Y": 366, "2Y": 731, "3Y": 1096, "5Y": 1827, "10Y": 3653}
DEFAULT_PERIOD = {"norm": "1Y", "pct": "1Y", "stat": "2Y"}
WINDOW_DEFAULT = 60
WINDOW_MIN, WINDOW_MAX = 10, 750
STAT_MIN_OBS = 60


def since_of(period: str, today: date) -> str:
    """First date of a range ("" for MAX)."""
    if period == "MAX":
        return ""
    if period == "YTD":
        return f"{today.year - 1}-12-31"
    return (today - timedelta(days=PERIODS[period])).isoformat()


def align(a: dict[str, float], b: dict[str, float], since: str = "") -> tuple[list[str], list[float], list[float], dict]:
    """Common dates from `since` with a positive close in both, and how many dates only one series had."""
    ka = {d for d, x in a.items() if d >= since and x and x > 0}
    kb = {d for d, x in b.items() if d >= since and x and x > 0}
    ds = sorted(ka & kb)
    only_a, only_b = len(ka - kb), len(kb - ka)
    return ds, [a[d] for d in ds], [b[d] for d in ds], {"a_only": only_a, "b_only": only_b, "total": only_a + only_b}


def rebase(x: list[float], base: float = 100.0) -> list[float]:
    return [v / x[0] * base for v in x]


def mean_sd(x: list[float]) -> tuple[float, float | None]:
    n = len(x)
    m = sum(x) / n
    return m, math.sqrt(sum((v - m) ** 2 for v in x) / (n - 1)) if n > 1 else None


def norm_spread(pa: list[float], pb: list[float]) -> dict:
    na, nb = rebase(pa), rebase(pb)
    return {"a_norm": na, "b_norm": nb, "spread": [x - y for x, y in zip(na, nb)]}


def pct_spread(pa: list[float], pb: list[float]) -> dict:
    return {"pct": [(x / y - 1) * 100 for x, y in zip(pa, pb)], "log_ratio": [math.log(x / y) for x, y in zip(pa, pb)]}


def summary(s: list[float]) -> dict:
    """Last, mean, sample sd, z of the last value against the range, min, max and share of values ≤ last."""
    m, sd = mean_sd(s)
    last = s[-1]
    return {"last": last, "mean": m, "sd": sd, "z": (last - m) / sd if sd else None, "min": min(s), "max": max(s),
            "pctile": 100 * sum(1 for v in s if v <= last) / len(s)}


def hedge(la: list[float], lb: list[float], method: str = "ols") -> dict:
    """la = α + β·lb by OLS or total least squares (orthogonal regression); spread = vertical residual."""
    if method == "ols":
        r = linreg(lb, la)
        return {"alpha": r["alpha"], "beta": r["beta"], "r2": r["r2"], "spread": r["resid"]}
    n = len(la)
    ma, mb = sum(la) / n, sum(lb) / n
    sxx = sum((x - mb) ** 2 for x in lb)
    syy = sum((y - ma) ** 2 for y in la)
    sxy = sum((x - mb) * (y - ma) for x, y in zip(lb, la))
    if sxx <= 0 or syy <= 0 or sxy == 0:
        raise ValueError("TLS indefinido: séries sem covariância / TLS undefined: series with no covariance")
    beta = (syy - sxx + math.sqrt((syy - sxx) ** 2 + 4 * sxy * sxy)) / (2 * sxy)
    alpha = ma - beta * mb
    return {"alpha": alpha, "beta": beta, "r2": sxy * sxy / (sxx * syy),
            "spread": [y - alpha - beta * x for x, y in zip(lb, la)]}


def rolling_bands(s: list[float], window: int) -> dict:
    """Trailing mean, sample sd and z = (s − mean)/sd; None until the window fills or when sd = 0."""
    mean: list[float | None] = [None] * len(s)
    sd: list[float | None] = [None] * len(s)
    z: list[float | None] = [None] * len(s)
    for i in range(window - 1, len(s)):
        m, d = mean_sd(s[i - window + 1:i + 1])
        mean[i], sd[i] = m, d
        if d and d > 1e-12:
            z[i] = (s[i] - m) / d
    return {"mean": mean, "sd": sd, "z": z}


def correlation(x: list[float], y: list[float]) -> float | None:
    if len(x) < 3:
        return None
    mx, my = sum(x) / len(x), sum(y) / len(y)
    vx = sum((v - mx) ** 2 for v in x)
    vy = sum((v - my) ** 2 for v in y)
    if vx <= 0 or vy <= 0:
        return None
    return sum((a - mx) * (b - my) for a, b in zip(x, y)) / math.sqrt(vx * vy)


def stat_spread(pa: list[float], pb: list[float], window: int = WINDOW_DEFAULT, method: str = "ols") -> dict:
    n = len(pa)
    if n < STAT_MIN_OBS:
        raise ValueError(f"poucos pregões em comum: {n} (mínimo {STAT_MIN_OBS}) / too few common trading days: {n} (minimum {STAT_MIN_OBS})")
    if window > n:
        raise ValueError(f"janela ({window}) maior que a amostra ({n}) / window ({window}) longer than the sample ({n})")
    la, lb = [math.log(v) for v in pa], [math.log(v) for v in pb]
    h = hedge(la, lb, method)
    s = h.pop("spread")
    bands = rolling_bands(s, window)
    m, sd = mean_sd(s)
    hl = half_life(s)
    try:
        eg = engle_granger(la, lb)
        adf = {"stat": eg["stat"], "lag": eg["lag"], "nobs": eg["nobs"], "crit": eg["crit"], "pvalue": eg["pvalue"],
               "beta_ols": eg["beta"]}
    except ValueError:  # residual identically zero or singular: no statistic
        adf = None
    ra = [y - x for x, y in zip(la, la[1:])]
    rb = [y - x for x, y in zip(lb, lb[1:])]
    rho = [None] * n
    for i in range(window, n):
        rho[i] = correlation(ra[i - window:i], rb[i - window:i])
    return {**h, "method": method, "window": window, "spread": s, "mean": bands["mean"], "roll_sd": bands["sd"],
            "z": bands["z"], "z_now": bands["z"][-1], "z_full": (s[-1] - m) / sd if sd and sd > 1e-12 else None,
            "half_life": hl["half_life"], "ar_b": hl["b"], "adf": adf, "corr": correlation(ra, rb), "roll_corr": rho}


def params(q) -> dict:
    """Validated query parameters."""
    mode = (q.get("mode") or "norm").lower()
    if mode not in DEFAULT_PERIOD:
        raise ValueError("mode ∈ norm, pct, stat")
    period = (q.get("period") or DEFAULT_PERIOD[mode]).upper()
    if period not in PERIODS and period not in ("YTD", "MAX"):
        raise ValueError(f"period ∈ {', '.join([*PERIODS, 'YTD', 'MAX'])}")
    method = (q.get("hedge") or "ols").lower()
    if method not in ("ols", "tls"):
        raise ValueError("hedge ∈ ols, tls")
    raw = (q.get("window") or "").strip()
    if raw and not (raw.isdigit() and WINDOW_MIN <= int(raw) <= WINDOW_MAX):
        raise ValueError(f"window entre {WINDOW_MIN} e {WINDOW_MAX} / window between {WINDOW_MIN} and {WINDOW_MAX}")
    start = (q.get("start") or "").strip()
    if start:
        try:
            ok = date.fromisoformat(start).isoformat() == start
        except ValueError:
            ok = False
        if not ok:
            raise ValueError("start no formato AAAA-MM-DD / start must be YYYY-MM-DD")
    return {"mode": mode, "period": period, "hedge": method, "window": int(raw) if raw else WINDOW_DEFAULT, "start": start}


def analyse(pa: list[float], pb: list[float], p: dict) -> dict:
    if len(pa) < 2:
        raise ValueError("sem pregões em comum no período / no common trading days in the range")
    if p["mode"] == "norm":
        r = norm_spread(pa, pb)
        return {**r, "stats": summary(r["spread"])}
    if p["mode"] == "pct":
        r = pct_spread(pa, pb)
        return {**r, "stats": summary(r["pct"]), "log_stats": summary(r["log_ratio"])}
    return stat_spread(pa, pb, p["window"], p["hedge"])


def h_hsx(q, a, b):
    """Spread of two securities: rebased (HSN), percentage and log ratio (HSP) or statistical pair spread (SGP).

    GET /api/hsx/PETR4/VALE3?mode=norm|pct|stat&period=1Y&window=60&start=2025-01-02&hedge=ols|tls"""
    a, b = a.upper(), b.upper()
    if a == b:
        raise ValueError("os dois ativos são iguais / the two securities are the same")
    p = params(q)
    since = p["start"] or since_of(p["period"], date.today())  # a chosen start replaces the range's first date
    closes, errors, sources = load_series([a, b])
    for t in (a, b):
        if t not in closes:
            raise LookupError(f"{t}: {errors.get(t) or 'sem preços / no prices'}")
    ds, pa, pb, dropped = align(closes[a], closes[b], since)
    res = analyse(pa, pb, p)
    return {"a": a, "b": b, **p, "dates": ds, "n": len(ds), "dropped": dropped, "a_close": pa, "b_close": pb,
            "sources": [sources.get(a), sources.get(b)], "computed_at": now_iso(), **res}


ROUTES_GET = [
    (r"^/api/hsx/([A-Za-z0-9._^=\-]+)/([A-Za-z0-9._^=\-]+)$", h_hsx),
]
