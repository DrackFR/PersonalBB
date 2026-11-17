"""Performance statistics shared by ALGO, CIX, PLAN and PERF: the QuantStats / ffn metric set, stdlib only.

Input is an equity curve (dates ascending, ISO strings; values > 0), optionally a risk-free accumulated index and a
benchmark curve on the same dates (missing benchmark values = None, skipped pairwise). Returns are simple period
returns of the curve; `periods` is the annualisation (252 trading days, 365 crypto, 12 monthly).

  summary(dates, values, rf_index=None, bench=None, periods=252) -> dict of metrics (None where undefined)
  drawdowns(dates, values, top=5) -> the worst drawdown episodes (start, trough, recovery, depth, days)
  monthly(dates, values) -> [{year, months: [12 × return|None], total}]
  rolling(dates, values, window=126, bench=None, periods=252) -> {dates, sharpe, vol, beta}

Definitions follow QuantStats where it has one: Sharpe/Sortino on excess returns (rf = 0 without an index),
Sortino uses the downside deviation over all periods, Omega at a 0 threshold, tail ratio = |p95 / p5|, Ulcer index =
RMS of percentage drawdowns, VaR/CVaR historical at 95 %, kurtosis is excess kurtosis, capture ratios compare the
compounded returns of the up / down benchmark periods.

summary, drawdowns, monthly and rolling run in Rust when the extension is built (native.py; sidecar/native/src/
perfstats.rs), bit-identical to the `_py` reference functions here; the kernel hands back to Python (returns None)
for inputs outside what it twins exactly (non-ISO dates, NaN reaching a sort, a complex power, odd types).
"""

import math
from datetime import date

from . import native


def _rets(values: list[float]) -> list[float]:
    return [b / a - 1 for a, b in zip(values, values[1:]) if a]


def _mean(x: list[float]) -> float | None:
    return sum(x) / len(x) if x else None


def _std(x: list[float]) -> float | None:
    if len(x) < 2:
        return None
    m = sum(x) / len(x)
    return math.sqrt(sum((v - m) ** 2 for v in x) / (len(x) - 1))


def _quantile(x: list[float], q: float) -> float | None:
    if not x:
        return None
    s = sorted(x)
    k = (len(s) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def _moments(x: list[float]) -> tuple[float | None, float | None]:
    n = len(x)
    if n < 4:
        return None, None
    m = sum(x) / n
    m2 = sum((v - m) ** 2 for v in x) / n
    if m2 <= 0:
        return None, None
    m3 = sum((v - m) ** 3 for v in x) / n
    m4 = sum((v - m) ** 4 for v in x) / n
    return m3 / m2 ** 1.5, m4 / m2 ** 2 - 3


def _compound(x: list[float]) -> float:
    p = 1.0
    for r in x:
        p *= 1 + r
    return p - 1


def _dd_series(values: list[float]) -> list[float]:
    peak, out = -math.inf, []
    for v in values:
        peak = max(peak, v)
        out.append(v / peak - 1 if peak > 0 else 0.0)
    return out


def _period_returns(dates: list[str], values: list[float], key) -> dict[str, float]:
    """Compounded return per calendar bucket (key(date) -> 'YYYY-MM' / 'YYYY'), from the previous bucket's last value."""
    last: dict[str, float] = {}
    order: list[str] = []
    for d, v in zip(dates, values):
        k = key(d)
        if k not in last:
            order.append(k)
        last[k] = v
    out, prev = {}, values[0] if values else None
    for k in order:
        if prev:
            out[k] = last[k] / prev - 1
        prev = last[k]
    return out


def summary(dates: list[str], values: list[float], rf_index: list[float] | None = None,
            bench: list[float | None] | None = None, periods: int = 252) -> dict:
    """The full metric set for one curve (see module doc)."""
    n = len(values)
    if n < 2 or not values[0]:
        return {"error": "série curta demais / series too short"}
    nat = native.module()
    if nat is not None:
        out = nat.perfstats_summary(dates, values, rf_index, bench, periods)
        if out is not None:
            return out
    return _summary_py(dates, values, rf_index, bench, periods)


def _summary_py(dates: list[str], values: list[float], rf_index: list[float] | None = None,
                bench: list[float | None] | None = None, periods: int = 252) -> dict:
    """Reference implementation of the Rust twin (native/src/perfstats.rs, summary_core) that summary runs when the
    extension is built (native.py) and the inputs are in its domain (the kernel returns None otherwise). Change
    both together; test_native_perfstats checks that they agree exactly."""
    n = len(values)
    if n < 2 or not values[0]:
        return {"error": "série curta demais / series too short"}
    rets = _rets(values)
    rf = _rets(rf_index) if rf_index and len(rf_index) == n else [0.0] * len(rets)
    ex = [r - f for r, f in zip(rets, rf)]
    days = (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days
    total = values[-1] / values[0] - 1
    cagr = (values[-1] / values[0]) ** (365.25 / days) - 1 if days > 0 and values[-1] > 0 else None
    sd = _std(rets)
    vol = sd * math.sqrt(periods) if sd is not None else None
    sd_ex = _std(ex)
    sharpe = (_mean(ex) / sd_ex * math.sqrt(periods)) if sd_ex else None
    down = math.sqrt(sum(min(x, 0.0) ** 2 for x in ex) / len(ex)) if ex else 0.0
    sortino = (_mean(ex) / down * math.sqrt(periods)) if down > 0 else None
    dd = _dd_series(values)
    mdd = min(dd)
    calmar = (cagr / abs(mdd)) if cagr is not None and mdd < 0 else None
    gains, losses = sum(r for r in rets if r > 0), -sum(r for r in rets if r < 0)
    omega = gains / losses if losses > 0 else None
    ulcer = math.sqrt(sum((x * 100) ** 2 for x in dd) / len(dd))
    upi = ((cagr or 0) * 100 / ulcer) if ulcer > 0 and cagr is not None else None
    skew, kurt = _moments(rets)
    p95, p5 = _quantile(rets, 0.95), _quantile(rets, 0.05)
    var95 = p5
    tail = [r for r in rets if p5 is not None and r <= p5]
    cvar95 = _mean(tail)
    tail_ratio = abs(p95 / p5) if p5 else None
    wins = [r for r in rets if r > 0]
    loss = [r for r in rets if r < 0]
    payoff = (_mean(wins) / abs(_mean(loss))) if wins and loss else None
    monthly_r = _period_returns(dates, values, lambda d: d[:7])
    yearly_r = _period_returns(dates, values, lambda d: d[:4])
    eps = _drawdowns_py(dates, values, top=1000)
    out = {
        "start": dates[0], "end": dates[-1], "days": days, "periods": periods,
        "total": total, "cagr": cagr, "vol": vol, "sharpe": sharpe, "sortino": sortino, "calmar": calmar,
        "omega": omega, "max_drawdown": mdd, "avg_drawdown": _mean([e["depth"] for e in eps]),
        "longest_drawdown_days": max((e["days"] for e in eps), default=0),
        "ulcer_index": ulcer, "ulcer_performance": upi, "skew": skew, "kurtosis": kurt,
        "var_95": var95, "cvar_95": cvar95, "tail_ratio": tail_ratio,
        "best_day": max(rets), "worst_day": min(rets),
        "best_month": max(monthly_r.values(), default=None), "worst_month": min(monthly_r.values(), default=None),
        "best_year": max(yearly_r.values(), default=None), "worst_year": min(yearly_r.values(), default=None),
        "win_rate": len(wins) / len(rets) if rets else None,
        "win_rate_month": (sum(1 for r in monthly_r.values() if r > 0) / len(monthly_r)) if monthly_r else None,
        "avg_win": _mean(wins), "avg_loss": _mean(loss), "payoff": payoff,
        "profit_factor": omega, "gain_to_pain": (sum(rets) / losses) if losses > 0 else None,
        "recovery_factor": (total / abs(mdd)) if mdd < 0 else None,
    }
    if bench and len(bench) == n:
        pairs = [(r, b2 / b1 - 1) for r, b1, b2 in zip(rets, bench, bench[1:]) if b1 and b2]
        if len(pairs) > 2:
            rs, bs = [p[0] for p in pairs], [p[1] for p in pairs]
            mb, mr = _mean(bs), _mean(rs)
            cov = sum((a - mr) * (b - mb) for a, b in pairs) / (len(pairs) - 1)
            vb = _std(bs)
            beta = cov / vb ** 2 if vb else None
            corr = cov / (_std(rs) * vb) if vb and _std(rs) else None
            alpha = ((mr - (beta or 0) * mb) * periods) if beta is not None else None
            diff = [a - b for a, b in pairs]
            te = _std(diff) * math.sqrt(periods) if _std(diff) else None
            ir = (_mean(diff) * periods / te) if te else None
            up = [(a, b) for a, b in pairs if b > 0]
            dn = [(a, b) for a, b in pairs if b < 0]
            upc = (_compound([a for a, _ in up]) / _compound([b for _, b in up])) if up and _compound([b for _, b in up]) else None
            dnc = (_compound([a for a, _ in dn]) / _compound([b for _, b in dn])) if dn and _compound([b for _, b in dn]) else None
            first = next((i for i, b in enumerate(bench) if b), None)
            last = next((i for i in range(n - 1, -1, -1) if bench[i]), None)
            out.update({"beta": beta, "alpha": alpha, "correlation": corr, "r2": corr * corr if corr is not None else None,
                        "tracking_error": te, "information_ratio": ir, "up_capture": upc, "down_capture": dnc,
                        "bench_total": (bench[last] / bench[first] - 1) if first is not None and last is not None else None})
    return out


def drawdowns(dates: list[str], values: list[float], top: int = 5) -> list[dict]:
    """Drawdown episodes, deepest first: {start (peak), trough, end (recovery or None), depth, days (peak→recovery
    or →last date while still under water)}."""
    if type(top) is int:
        nat = native.module()
        if nat is not None:  # out[:top] is the same for any |top| >= the episode count, hence the clamp
            out = nat.perfstats_drawdowns(dates, values, max(min(top, 1 << 40), -(1 << 40)))
            if out is not None:
                return out
    return _drawdowns_py(dates, values, top)


def _drawdowns_py(dates: list[str], values: list[float], top: int = 5) -> list[dict]:
    """Reference implementation of the Rust twin (native/src/perfstats.rs, drawdown_episodes) that drawdowns runs when the
    extension is built (native.py) and the inputs are in its domain (the kernel returns None otherwise). Change
    both together; test_native_perfstats checks that they agree exactly."""
    eps, peak_i, trough_i, in_dd = [], 0, 0, False
    peak = values[0] if values else 0
    for i, v in enumerate(values):
        if v >= peak:
            if in_dd:
                eps.append((peak_i, trough_i, i))
                in_dd = False
            peak, peak_i, trough_i = v, i, i
        else:
            in_dd = True
            if v < values[trough_i]:
                trough_i = i
    if in_dd:
        eps.append((peak_i, trough_i, None))
    out = []
    for p, t, e in eps:
        end = dates[e] if e is not None else None
        out.append({"start": dates[p], "trough": dates[t], "end": end, "depth": values[t] / values[p] - 1,
                    "days": (date.fromisoformat(end or dates[-1]) - date.fromisoformat(dates[p])).days})
    out.sort(key=lambda x: x["depth"])
    return out[:top]


def monthly(dates: list[str], values: list[float]) -> list[dict]:
    """Calendar table: one row per year with 12 monthly returns (None = no data) and the year's total."""
    nat = native.module()
    if nat is not None:
        out = nat.perfstats_monthly(dates, values)
        if out is not None:
            return out
    return _monthly_py(dates, values)


def _monthly_py(dates: list[str], values: list[float]) -> list[dict]:
    """Reference implementation of the Rust twin (native/src/perfstats.rs, perfstats_monthly) that monthly runs when the
    extension is built (native.py) and the inputs are in its domain (the kernel returns None otherwise). Change
    both together; test_native_perfstats checks that they agree exactly."""
    m = _period_returns(dates, values, lambda d: d[:7])
    y = _period_returns(dates, values, lambda d: d[:4])
    rows = []
    for yr in sorted(y):
        rows.append({"year": int(yr), "months": [m.get(f"{yr}-{k:02d}") for k in range(1, 13)], "total": y[yr]})
    return rows


def rolling(dates: list[str], values: list[float], window: int = 126, bench: list[float | None] | None = None,
            periods: int = 252) -> dict:
    """Rolling annualised Sharpe (rf = 0) and volatility, and beta when a benchmark is given, over `window` returns."""
    nat = native.module()
    if nat is not None:
        out = nat.perfstats_rolling(dates, values, window, bench, periods)
        if out is not None:
            return out
    return _rolling_py(dates, values, window, bench, periods)


def _rolling_py(dates: list[str], values: list[float], window: int = 126, bench: list[float | None] | None = None,
                periods: int = 252) -> dict:
    """Reference implementation of the Rust twin (native/src/perfstats.rs, rolling_core) that rolling runs when the
    extension is built (native.py) and the inputs are in its domain (the kernel returns None otherwise). Change
    both together; test_native_perfstats checks that they agree exactly."""
    rets = _rets(values)
    b = [(y / x - 1) if x and y else None for x, y in zip(bench, bench[1:])] if bench and len(bench) == len(values) else None
    out = {"dates": [], "sharpe": [], "vol": [], "beta": [] if b else None}
    for i in range(window, len(rets) + 1):
        w = rets[i - window:i]
        sd = _std(w)
        out["dates"].append(dates[i])
        out["vol"].append(sd * math.sqrt(periods) if sd else None)
        out["sharpe"].append(_mean(w) / sd * math.sqrt(periods) if sd else None)
        if b is not None:
            pr = [(x, y) for x, y in zip(w, b[i - window:i]) if y is not None]
            ys = [y for _, y in pr]
            vy = _std(ys)
            if len(pr) > 2 and vy:
                mx, my = _mean([x for x, _ in pr]), _mean(ys)
                out["beta"].append(sum((x - mx) * (y - my) for x, y in pr) / (len(pr) - 1) / vy ** 2)
            else:
                out["beta"].append(None)
    return out
