"""Return statistics: beta regression (BETA) and correlation matrix (CORR).

Pure functions over {date: close} maps, plus thin handlers that fetch prices
through the same paths as CHART (so adjusted closes, COTAHIST, Tiingo and
crypto all work). Returns are simple returns on dividend-adjusted closes where
available. Adjusted beta uses Blume's adjustment (0.67 × raw + 0.33).
"""

import math
from datetime import date, timedelta

PERIODS = {"6M": 182, "1Y": 365, "2Y": 730, "3Y": 1095, "5Y": 1826}
FREQS = {"D": 252, "W": 52, "M": 12}  # periods per year for annualising


def resample_last(closes: dict[str, float], freq: str) -> dict[str, float]:
    """Last close of each week (ISO week) or month; daily passes through."""
    if freq == "D":
        return dict(closes)
    out: dict[str, tuple[str, float]] = {}
    for d in sorted(closes):
        dt = date.fromisoformat(d)
        key = f"{dt.isocalendar()[0]}-W{dt.isocalendar()[1]:02d}" if freq == "W" else d[:7]
        out[key] = (d, closes[d])  # later dates overwrite: keeps the last close of the bucket
    return {d: c for d, c in out.values()}


def returns(closes: dict[str, float]) -> dict[str, float]:
    ds = sorted(d for d, c in closes.items() if c)
    return {b: closes[b] / closes[a] - 1 for a, b in zip(ds, ds[1:])}


def aligned_returns(a: dict[str, float], b: dict[str, float], freq: str, since: str) -> list[tuple[str, float, float]]:
    """Common-date returns of two close series after resampling (dates both series traded)."""
    common = sorted(set(a) & set(b))
    a2 = resample_last({d: a[d] for d in common if d >= since}, freq)
    b2 = resample_last({d: b[d] for d in common if d >= since}, freq)
    ra, rb = returns(a2), returns(b2)
    return [(d, rb[d], ra[d]) for d in sorted(set(ra) & set(rb))]  # (date, bench return x, security return y)


def regress(xy: list[tuple[str, float, float]], per_year: int) -> dict:
    n = len(xy)
    if n < 8:
        raise ValueError(f"poucos pontos em comum ({n}) — aumente o período ou use frequência diária / too few common points ({n}) — increase the period or use daily frequency")
    xs = [p[1] for p in xy]
    ys = [p[2] for p in xy]
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    if sxx == 0 or syy == 0:
        raise ValueError("série sem variação no período / series with no variation in the period")
    beta = sxy / sxx
    alpha = my - beta * mx
    corr = sxy / math.sqrt(sxx * syy)
    resid = [y - (alpha + beta * x) for x, y in zip(xs, ys)]
    s2 = sum(e * e for e in resid) / (n - 2)
    return {
        "n": n, "beta_raw": beta, "beta_adj": 0.67 * beta + 0.33, "alpha": alpha,
        "alpha_ann": (1 + alpha) ** per_year - 1, "r2": corr * corr, "corr": corr,
        "se_beta": math.sqrt(s2 / sxx), "vol_sec": math.sqrt(syy / (n - 1) * per_year),
        "vol_bench": math.sqrt(sxx / (n - 1) * per_year),
    }


def _pearson(xa: list[float], xb: list[float]) -> float | None:
    ma, mb = sum(xa) / len(xa), sum(xb) / len(xb)
    saa = sum((x - ma) ** 2 for x in xa)
    sbb = sum((x - mb) ** 2 for x in xb)
    sab = sum((x - ma) * (y - mb) for x, y in zip(xa, xb))
    return sab / math.sqrt(saa * sbb) if saa and sbb else None


def corr_matrix(series: dict[str, dict[str, float]], freq: str, since: str) -> dict:
    """Pearson ρ per pair on returns measured over the same intervals: each pair's closes are intersected first, then
    resampled and differenced (aligned_returns) — so a B3 return over a US holiday (or a crypto weekend) is never paired
    with a one-session return of the other series."""
    names = list(series)
    k = len(names)
    m = [[None] * k for _ in range(k)]
    obs = [[0] * k for _ in range(k)]
    for i, a in enumerate(names):
        own = list(returns(resample_last({d: c for d, c in series[a].items() if d >= since}, freq)).values())
        obs[i][i] = len(own)
        m[i][i] = (1.0 if _pearson(own, own) is not None else None) if len(own) >= 8 else None
        for j in range(i + 1, k):
            xy = aligned_returns(series[a], series[names[j]], freq, since)
            obs[i][j] = obs[j][i] = len(xy)
            if len(xy) >= 8:
                m[i][j] = m[j][i] = _pearson([p[2] for p in xy], [p[1] for p in xy])
    return {"names": names, "matrix": m, "obs": obs}


def since_for(period: str) -> str:
    return (date.today() - timedelta(days=PERIODS.get(period, 365))).isoformat()
