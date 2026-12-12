"""Relative-value statistics for notebooks: z-scores of a valuation multiple against its own history, against a sector
reference and against an index, the weighted combination of the three, and how long a series has stayed outside a
standard-deviation band. Standard library only; series are pandas Series, dicts {date: value} or lists of
(date, value) pairs, and results are plain lists and dicts (wrap them in pandas where a notebook wants a frame).

    import pql
    from pql import relval
    own = relval.zscore(pe_series, window=252)                 # {'z', 'mean', 'std', 'last', 'n', 'pct', …}
    sector = relval.cap_weighted({"AAA3": pe_a, "BBB4": pe_b}, {"AAA3": cap_a, "BBB4": cap_b})
    vs_sector = relval.zscore(relval.ratio(pe_series, sector), window=252)
    wz = relval.weighted_z({"own": own["z"], "sector": vs_sector["z"]}, {"own": 1, "sector": 2})
    out = relval.days_outside(pe_series, window=252, k=1.5)    # {'days', 'streak', 'side'}

Dates may be ISO strings, `date` objects or pandas Timestamps; only their first ten characters (YYYY-MM-DD) are used
to align series, and results carry ISO date strings."""

from __future__ import annotations

import math
from datetime import date

__all__ = ["series", "align", "ratio", "last_n", "stats", "zscore", "rolling_z", "days_outside", "weighted_z",
           "cap_weighted", "bands"]


def _num(v):
    """A finite float, or None."""
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _day(d) -> str:
    return str(d)[:10]


def series(data) -> list[tuple[str, float]]:
    """[(ISO date, value)] in date order, without empty values; one value per day (the last one given)."""
    if data is None:
        return []
    if hasattr(data, "items") and hasattr(data, "index") and not isinstance(data, dict):  # pandas Series
        pairs = list(data.items())
    elif isinstance(data, dict):
        pairs = list(data.items())
    else:
        pairs = [tuple(p)[:2] for p in data]
    out: dict[str, float] = {}
    for d, v in pairs:
        f = _num(v)
        if f is not None and d is not None and str(d)[:4].isdigit():
            out[_day(d)] = f
    return sorted(out.items())


def _asof(pts: list[tuple[str, float]], max_gap: int | None):
    """A function date -> the last value on or before that date (None when older than max_gap calendar days)."""
    i, last = 0, None

    def at(d: str):
        nonlocal i, last
        while i < len(pts) and pts[i][0] <= d:
            last = pts[i]
            i += 1
        if last is None:
            return None
        if max_gap is not None and (date.fromisoformat(d) - date.fromisoformat(last[0])).days > max_gap:
            return None
        return last[1]
    return at  # call with ascending dates only


def align(a, b, max_gap: int | None = 10) -> list[tuple[str, float, float]]:
    """[(date, a, b)] on the dates of `a`, with b's last value on or before each date (no older than max_gap days)."""
    pa, pb = series(a), series(b)
    at = _asof(pb, max_gap)
    out = []
    for d, va in pa:
        vb = at(d)
        if vb is not None:
            out.append((d, va, vb))
    return out


def ratio(a, b, max_gap: int | None = 10) -> list[tuple[str, float]]:
    """a ÷ b on a's dates (b forward-filled up to max_gap days); dates where b is zero or missing are left out."""
    return [(d, va / vb) for d, va, vb in align(a, b, max_gap) if vb]


def last_n(data, n: int | None = None, end=None) -> list[tuple[str, float]]:
    """The last n observations up to `end` (inclusive; default: the last date)."""
    pts = series(data)
    if end is not None:
        e = _day(end)
        pts = [p for p in pts if p[0] <= e]
    return pts[-int(n):] if n else pts


def stats(values) -> dict:
    """n, mean, std (sample), min, max, last, z of the last value and its percentile among the values."""
    xs = [f for f in (_num(v) for v in values) if f is not None]
    n = len(xs)
    if not n:
        return {"n": 0, "mean": None, "std": None, "min": None, "max": None, "last": None, "z": None, "pct": None}
    mean = sum(xs) / n
    std = math.sqrt(sum((x - mean) ** 2 for x in xs) / (n - 1)) if n > 1 else None
    last = xs[-1]
    z = (last - mean) / std if std else None
    pct = 100.0 * sum(1 for x in xs if x <= last) / n
    return {"n": n, "mean": mean, "std": std, "min": min(xs), "max": max(xs), "last": last, "z": z, "pct": pct}


def zscore(data, window: int | None = None, end=None, min_obs: int = 20) -> dict:
    """stats() of the last `window` observations up to `end`, plus 'date' (of the last value) and 'start'. z is None
    with fewer than min_obs observations."""
    pts = last_n(data, window, end)
    out = stats([v for _, v in pts])
    out["date"] = pts[-1][0] if pts else None
    out["start"] = pts[0][0] if pts else None
    if out["n"] < min_obs:
        out["z"] = None
    return out


def rolling_z(data, n: int, min_obs: int | None = None) -> list[tuple[str, float]]:
    """[(date, z)] where z = (value - mean of the last n values) / their sample std; starts once min_obs values
    (default n // 2, at least 5) are available."""
    pts = series(data)
    m = max(5, n // 2) if min_obs is None else max(2, min_obs)
    out = []
    s = s2 = 0.0
    q: list[float] = []
    for d, v in pts:
        q.append(v)
        s += v
        s2 += v * v
        if len(q) > n:
            old = q.pop(0)
            s -= old
            s2 -= old * old
        k = len(q)
        if k >= m:
            mean = s / k
            var = max(0.0, (s2 - k * mean * mean) / (k - 1))
            sd = math.sqrt(var)
            if sd > 1e-12 * max(1.0, abs(mean)):
                out.append((d, (v - mean) / sd))
    return out


def bands(data, n: int, ks=(1, 2), min_obs: int | None = None) -> list[dict]:
    """Rolling mean and ±k std bands: [{date, value, mean, std, 'up1', 'dn1', 'up2', 'dn2', …}] for charts."""
    pts = series(data)
    m = max(5, n // 2) if min_obs is None else max(2, min_obs)
    out = []
    for i, (d, v) in enumerate(pts):
        w = [x for _, x in pts[max(0, i + 1 - n): i + 1]]
        if len(w) < m:
            continue
        st = stats(w)
        row = {"date": d, "value": v, "mean": st["mean"], "std": st["std"]}
        for k in ks:
            sd = st["std"] or 0.0
            row[f"up{k}"], row[f"dn{k}"] = st["mean"] + k * sd, st["mean"] - k * sd
        out.append(row)
    return out


def days_outside(data, window: int | None = None, k: float = 2.0, end=None) -> dict:
    """How far a series has stayed outside mean ± k·std of its window (mean and std of the whole window):
    'days' = observations of the window outside the band, 'streak' = consecutive latest observations outside it on
    the same side as the last one, 'side' = +1 above, -1 below, 0 inside, plus the band itself."""
    pts = last_n(data, window, end)
    st = stats([v for _, v in pts])
    res = {"days": 0, "streak": 0, "side": 0, "n": st["n"], "lower": None, "upper": None, "k": k}
    if not st["std"]:
        return res
    lo, hi = st["mean"] - k * st["std"], st["mean"] + k * st["std"]
    res.update(lower=lo, upper=hi)
    sides = [1 if v > hi else -1 if v < lo else 0 for _, v in pts]
    res["days"] = sum(1 for s in sides if s)
    res["side"] = sides[-1]
    if sides[-1]:
        for s in reversed(sides):
            if s != sides[-1]:
                break
            res["streak"] += 1
    return res


def weighted_z(zs: dict, weights: dict) -> float | None:
    """Σ wᵢ·zᵢ ÷ Σ wᵢ over the components that have a z and a positive weight (a missing z drops out and the other
    weights are rescaled); None when nothing is left."""
    num = den = 0.0
    for name, w in (weights or {}).items():
        z, w = _num(zs.get(name)), _num(w)
        if z is None or not w or w <= 0:
            continue
        num += w * z
        den += w
    return num / den if den else None


def cap_weighted(multiples: dict, caps: dict, *, min_members: int = 1, max_gap: int | None = 10,
                 detail: bool = False) -> list:
    """Market-cap-weighted aggregate of a price-based multiple (P/E, P/B, P/Sales, EV/EBITDA…) across members:
    Σ capᵢ ÷ Σ (capᵢ ÷ multipleᵢ), i.e. the multiple of the sum of the members as if they were one company (the
    harmonic mean weighted by market cap; for EV/EBITDA it weights by market cap, not enterprise value). Each
    member's multiple and cap are forward-filled up to max_gap days; dates with fewer than min_members members are
    left out. Members with a non-positive multiple are left out (their denominator has no meaning for the sum).
    Returns [(date, value)], or [(date, value, members)] with detail=True."""
    ms = {k: series(v) for k, v in multiples.items()}
    cs = {k: series(v) for k, v in caps.items()}
    names = [k for k in ms if ms[k] and cs.get(k)]
    days = sorted({d for k in names for d, _ in ms[k]})
    at_m = {k: _asof(ms[k], max_gap) for k in names}
    at_c = {k: _asof(cs[k], max_gap) for k in names}
    out = []
    for d in days:
        cap_sum = den = 0.0
        count = 0
        for k in names:
            m, c = at_m[k](d), at_c[k](d)
            if m is None or c is None or m <= 0 or c <= 0:
                continue
            cap_sum += c
            den += c / m
            count += 1
        if count >= min_members and den > 0:
            out.append((d, cap_sum / den, count) if detail else (d, cap_sum / den))
    return out
