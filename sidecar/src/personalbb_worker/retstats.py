"""HRH and STAT: the historical return distribution and the return / risk statistics of one security (stdlib only).

Prices are the dividend-adjusted closes of the CHART / BETA path (stats_api.closes → app.h_prices; brapi for ^BVSP).
Nothing is filled in: a statistic whose inputs are missing is None (the UI shows "—"), a benchmark without prices is
listed with its error, never as zero.

GET /api/hrh/<ticker>      Historical return distribution (HRH)
  q: freq= D|W|M (sampling; W/M = last close of each ISO week / month); period= 3M|6M|1Y|2Y|3Y|5Y|10Y|MAX (default 1Y);
     calc= return horizon in periods, 1–60 (default 1; > 1 gives overlapping returns P_t / P_{t−calc} − 1);
     bins= auto (Freedman–Diaconis, clamped to 10–60) or 5–100; ret= simple|log; cl= 0.90|0.95|0.98|0.99
  Returns: simple r = P_t / P_{t−c} − 1 or log r = ln(P_t / P_{t−c}). Mean, median, sample σ (n − 1), annualised vol =
  σ·√(periods per year / c) (252 trading days, 365 crypto, 52 weekly, 12 monthly), skewness G1 and excess kurtosis G2
  (adjusted Fisher–Pearson). Normality: Anderson–Darling A² with A*² = A²(1 + 0.75/n + 2.25/n²) and the D'Agostino &
  Stephens case-4 p; χ² goodness of fit on the histogram bins against the fitted normal (adjacent bins merged until each
  expects ≥ 5; ndf = bins − 3) and its CL = P(χ²_ndf ≤ χ²); Jarque–Bera n/6·(g1² + g2²/4) with its χ²₂ p. "Normal at CL"
  = A–D p > 1 − CL, χ² CL < CL. Tails: share of returns beyond mean ± kσ vs the normal 2(1 − Φ(k)). Quantiles: linear
  interpolation of the sorted sample vs mean + z_q σ. Latest: the last close of the price path (the live bar during the
  session) against the sample: percentile = share of returns ≤ it, z = (r − mean)/σ, how many were at least as far in the
  same direction and the normal's expectation n·(1 − Φ(|z|)).

GET /api/retstat/<ticker>  Return and risk statistics (STAT)
  q: period= 6M|1Y|2Y|3Y|5Y|10Y|MAX (default 2Y); bench= comma-separated ids (default: Ibovespa + S&P 500 ETF for B3,
     S&P 500 + Nasdaq-100 ETFs for the US, BTC + S&P 500 for crypto); window= rolling-volatility window 10–126 (default 30)
  Daily simple returns. perfstats.summary: total return, CAGR = (P_end/P_start)^(365.25/days) − 1, annualised mean =
  mean·252, annualised vol = σ·√252, Sharpe = mean(r − rf)/σ(r − rf)·√252, Sortino = mean(r − rf)/DD·√252 with DD = √(Σ
  min(r − rf, 0)² / n), Calmar = CAGR/|max drawdown|, max drawdown = min(P/peak − 1), VaR 95 % = 5th percentile of the
  daily returns (historical), skewness g1, excess kurtosis g2, positive days = share of returns > 0. Risk-free: the CDI
  accumulated index (CDI.IDX, BCB SGS 12) for B3 securities — without it Sharpe and Sortino are None, never rf = 0;
  0 for US and crypto (stated in the answer). Benchmarks: OLS of the security's daily return on the benchmark's over the
  common sessions: correlation, β, R², α = intercept·252 (arithmetic) with its two-sided p-value (normal approximation
  of t = α̂/se(α̂)). Rolling volatility: σ of the last `window` daily returns ·√252. Drawdown: P/running peak − 1, the
  deepest episode with its peak, trough and recovery dates.
"""

import math
import statistics
import threading
import time
from datetime import date, timedelta

from . import perfstats
from .forecast import chi2_sf
from .memorystats import NORM, ad_pvalue, histogram as fd_histogram, jarque_bera, qq, skew_kurt
from .stats import resample_last

PERIOD_DAYS = {"3M": 92, "6M": 183, "1Y": 366, "2Y": 731, "3Y": 1096, "5Y": 1827, "10Y": 3653, "MAX": None}
FREQ_PER_YEAR = {"D": 252, "W": 52, "M": 12}
CLS = (0.90, 0.95, 0.98, 0.99)
MIN_OBS = 20
CACHE_TTL = 600

_cache: dict[tuple, tuple[float, dict]] = {}
_lock = threading.Lock()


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


def is_crypto(ticker: str) -> bool:
    return ticker.upper().endswith(".CRYPTO")


def since(period: str, today: date | None = None) -> str | None:
    days = PERIOD_DAYS[period]
    return None if days is None else ((today or date.today()) - timedelta(days=days)).isoformat()


def quantile(srt: list[float], q: float) -> float:
    """Linear interpolation between order statistics (type 7, as numpy's default) of a sorted list."""
    k = (len(srt) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return srt[lo] + (srt[hi] - srt[lo]) * (k - lo)


# ---------------------------------------------------------------- prices

def load(ticker: str) -> dict:
    """{id, name, currency, dates, closes, source} — adjusted closes, oldest first, of any security id or ^ index."""
    t = ticker.upper()
    if t.startswith("^"):
        from .stats_api import closes, label
        c, src = closes(t)
        ds = sorted(d for d, v in c.items() if v)
        return {"id": t, "name": label(t), "currency": None, "dates": ds, "closes": [float(c[d]) for d in ds], "source": src}
    from .app import h_prices  # lazy: app imports this module
    d = h_prices({}, t)
    bars = [b for b in d.get("bars") or [] if (b.get("adj_close") or b.get("close"))]
    sec = d.get("security") or {}
    return {"id": t, "name": sec.get("name"), "currency": sec.get("currency"),
            "dates": [b["date"][:10] for b in bars], "closes": [float(b.get("adj_close") or b["close"]) for b in bars],
            "source": " + ".join(d.get("sources") or []), "errors": d.get("errors") or []}


# ---------------------------------------------------------------- HRH: return distribution

def returns(dates: list[str], closes: list[float], calc: int = 1, log: bool = False) -> tuple[list[str], list[float]]:
    """(dates, returns) over `calc` periods: P_t / P_{t−calc} − 1 or its log; the date is the later close's."""
    out_d, out_r = [], []
    for i in range(calc, len(closes)):
        a, b = closes[i - calc], closes[i]
        if a > 0 and b > 0:
            out_d.append(dates[i])
            out_r.append(math.log(b / a) if log else b / a - 1)
    return out_d, out_r


def bins_fixed(x: list[float], bins: int, mean: float, sd: float) -> dict:
    lo, hi = min(x), max(x)
    w = (hi - lo) / bins or 1.0
    counts = [0] * bins
    for v in x:
        counts[min(bins - 1, int((v - lo) / w))] += 1
    edges = [lo + i * w for i in range(bins + 1)]
    nd = statistics.NormalDist(mean, sd) if sd > 0 else None
    normal = [len(x) * (nd.cdf(b) - nd.cdf(a)) for a, b in zip(edges, edges[1:])] if nd else None
    return {"edges": edges, "counts": counts, "normal": normal}


def anderson_darling(x: list[float]) -> dict | None:
    """A² against the normal with mean and σ estimated (case 4); A*² and the D'Agostino–Stephens p (memorystats)."""
    n = len(x)
    if n < 8:
        return None
    m, sd = statistics.fmean(x), statistics.stdev(x)
    if sd <= 0:
        return None
    srt = sorted(x)
    cdf = [min(max(NORM.cdf((v - m) / sd), 1e-15), 1 - 1e-15) for v in srt]
    s = math.fsum((2 * i + 1) * (math.log(cdf[i]) + math.log(1 - cdf[n - 1 - i])) for i in range(n))
    a2 = -n - s / n
    return {"a2": a2, "a2_star": a2 * (1 + 0.75 / n + 2.25 / (n * n)), "p": ad_pvalue(a2, n)}


def chi2_gof(hist: dict) -> dict | None:
    """χ² of the histogram against the fitted normal, adjacent bins merged until each expects ≥ 5; ndf = k − 3."""
    if not hist.get("normal"):
        return None
    groups, obs, exp = [], 0, 0.0
    for o, e in zip(hist["counts"], hist["normal"]):
        obs += o
        exp += e
        if exp >= 5:
            groups.append([obs, exp])
            obs, exp = 0, 0.0
    if exp > 0 or obs:
        if groups:
            groups[-1][0] += obs
            groups[-1][1] += exp
        else:
            groups.append([obs, exp])
    ndf = len(groups) - 3
    if ndf < 1:
        return None
    chi2 = math.fsum((o - e) ** 2 / e for o, e in groups if e > 0)
    sf = chi2_sf(chi2, ndf)
    return {"chi2": chi2, "ndf": ndf, "cl": 1 - sf, "p": sf, "groups": len(groups)}


def latest(x: list[float], xd: list[str], mean: float, sd: float, quote: dict | None) -> dict | None:
    """The last return of the sample (the latest close of the price path) placed in the distribution."""
    if not x or sd <= 0:
        return None
    r, n = x[-1], len(x)
    z = (r - mean) / sd
    far = sum(1 for v in x if (v >= r if r >= mean else v <= r))
    return {"date": xd[-1], "value": r, "z": z, "pct_rank": sum(1 for v in x if v <= r) / n,
            "at_least": far, "direction": "up" if r >= mean else "down", "normal_expect": n * (1 - NORM.cdf(abs(z))),
            "close": (quote or {}).get("last"), "prev_close": (quote or {}).get("prev"), "time": (quote or {}).get("time"),
            "live": xd[-1] == date.today().isoformat()}


def distribution(dates: list[str], closes: list[float], *, calc: int = 1, log: bool = False, bins: int | None = None,
                 cl: float = 0.95, per_year: int = 252, quote: dict | None = None) -> dict:
    """Everything HRH shows (pure)."""
    xd, x = returns(dates, closes, calc, log)
    n = len(x)
    if n < MIN_OBS:
        raise ValueError(f"poucas observações: {n} (mínimo {MIN_OBS}) — aumente o período / too few observations: {n} (minimum {MIN_OBS}); lengthen the period")
    mean, sd = statistics.fmean(x), statistics.stdev(x)
    srt = sorted(x)
    g1, g2, G1, G2 = skew_kurt(x)
    hist = fd_histogram(x, mean, sd) if bins is None else bins_fixed(x, bins, mean, sd)
    ad = anderson_darling(x)
    gof = chi2_gof(hist)
    jb = jarque_bera(x)
    ib, iw = max(range(n), key=x.__getitem__), min(range(n), key=x.__getitem__)
    tails = []
    for k in (1, 2, 3):
        c = sum(1 for v in x if abs(v - mean) > k * sd)
        tails.append({"k": k, "count": c, "share": c / n, "normal": 2 * (1 - NORM.cdf(k))})
    quants = [{"q": q, "observed": quantile(srt, q), "normal": mean + NORM.inv_cdf(q) * sd} for q in (0.01, 0.05, 0.95, 0.99)]
    return {
        "n": n, "first": xd[0], "last": xd[-1], "calc": calc, "log": log, "cl": cl,
        "dates": xd, "x": x, "price_dates": dates, "prices": closes,
        "stats": {"mean": mean, "median": quantile(srt, 0.5), "sd": sd, "ann_vol": sd * math.sqrt(per_year / calc),
                  "per_year": per_year, "skew": G1, "kurt": G2, "g1": g1, "g2": g2,
                  "best": {"value": x[ib], "date": xd[ib]}, "worst": {"value": x[iw], "date": xd[iw]}},
        "normality": {"ad": ad, "chi2": gof, "jb": jb,
                      "normal_ad": None if ad is None else ad["p"] > 1 - cl,
                      "normal_chi2": None if gof is None else gof["cl"] < cl,
                      "normal_jb": jb["p"] > 1 - cl},
        "tails": tails, "quantiles": quants,
        "sample": {"n": n, "up": sum(1 for v in x if v > 0), "down": sum(1 for v in x if v < 0),
                   "flat": sum(1 for v in x if v == 0), "bins": len(hist["counts"]), "bins_auto": bins is None},
        "hist": hist, "qq": qq(x), "latest": latest(x, xd, mean, sd, quote),
    }


def _int(q, key: str, lo: int, hi: int, default: int) -> int:
    raw = str(q.get(key) or "").strip()
    if not raw:
        return default
    if not raw.isdigit() or not lo <= int(raw) <= hi:
        raise ValueError(f"{key} entre {lo} e {hi} / {key} between {lo} and {hi}")
    return int(raw)


def _memo(key, fn):
    with _lock:
        hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1] | {"cached": True}
    out = fn()
    with _lock:
        if len(_cache) > 32:
            _cache.clear()
        _cache[key] = (time.time(), out)
    return out | {"cached": False}


def h_hrh(q, ticker):
    """HRH: historical return distribution of a security — histogram vs normal, normality, tails, quantiles, latest.

    q: freq= D|W|M; period= 3M|6M|1Y|2Y|3Y|5Y|10Y|MAX (default 1Y); calc= 1–60 periods (default 1); bins= auto|5–100;
    ret= simple|log; cl= 0.90|0.95|0.98|0.99 (default 0.95)"""
    freq = (q.get("freq") or "D").upper()
    period = (q.get("period") or "1Y").upper()
    ret = (q.get("ret") or "simple").lower()
    if freq not in FREQ_PER_YEAR or period not in PERIOD_DAYS or ret not in ("simple", "log"):
        raise ValueError(f"freq ∈ {list(FREQ_PER_YEAR)}, period ∈ {list(PERIOD_DAYS)}, ret ∈ simple|log")
    calc = _int(q, "calc", 1, 60, 1)
    braw = str(q.get("bins") or "auto").lower()
    bins = None if braw == "auto" else _int(q, "bins", 5, 100, 20)
    try:
        cl = float(q.get("cl") or 0.95)
    except ValueError:
        cl = -1.0
    if not any(abs(cl - c) < 1e-9 for c in CLS):
        raise ValueError(f"cl ∈ {list(CLS)}")
    src = load(ticker.upper())
    if not src["dates"]:
        raise LookupError(f"{ticker.upper()}: sem preços / {ticker.upper()}: no prices")
    key = ("hrh", src["id"], freq, period, calc, bins, ret, cl, src["dates"][-1], len(src["dates"]), src["closes"][-1])

    def run():
        closes = dict(zip(src["dates"], src["closes"]))
        cut = since(period)
        if cut:
            closes = {d: v for d, v in closes.items() if d >= cut}
        closes = resample_last(closes, freq)
        ds = sorted(closes)
        per_year = 365 if freq == "D" and is_crypto(src["id"]) else FREQ_PER_YEAR[freq]
        quote = None
        if freq == "D" and calc == 1 and not src["id"].startswith("^"):
            from . import quotes
            row = quotes.row(src["id"])
            quote = row if row.get("last") is not None and row.get("date") == ds[-1] else None
        res = distribution(ds, [closes[d] for d in ds], calc=calc, log=ret == "log", bins=bins, cl=cl,
                           per_year=per_year, quote=quote)
        return _rr({"id": src["id"], "name": src["name"], "currency": src["currency"], "source": src["source"],
                    "freq": freq, "period": period, "ret": ret, **res, "computed_at": date.today().isoformat()})
    return _memo(key, run)


# ---------------------------------------------------------------- STAT: return and risk

def default_benches(ticker: str) -> list[str]:
    from . import markets
    t = ticker.upper()
    if is_crypto(t):
        return ["BTC-USD.CRYPTO", "SPY.US"]
    r = markets.route(t)
    if t.endswith(".US") or (r is not None and r.market == "US"):
        return ["SPY.US", "QQQ.US"]
    return ["IBOV.IDX", "SPY.US"]


def ols_alpha(xs: list[float], ys: list[float], per_year: int) -> dict | None:
    """y = α + βx by OLS: correlation, β, R², α·per_year and the two-sided p of α (normal approximation of t)."""
    n = len(xs)
    if n < 8:
        return None
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    sxx = math.fsum((x - mx) ** 2 for x in xs)
    syy = math.fsum((y - my) ** 2 for y in ys)
    sxy = math.fsum((x - mx) * (y - my) for x, y in zip(xs, ys))
    if sxx <= 0 or syy <= 0:
        return None
    beta = sxy / sxx
    alpha = my - beta * mx
    corr = sxy / math.sqrt(sxx * syy)
    s2 = math.fsum((y - alpha - beta * x) ** 2 for x, y in zip(xs, ys)) / (n - 2)
    se_a = math.sqrt(s2 * (1 / n + mx * mx / sxx))
    t = alpha / se_a if se_a > 0 else None
    return {"n": n, "corr": corr, "beta": beta, "r2": corr * corr, "alpha": alpha * per_year,
            "p_alpha": None if t is None else 2 * (1 - NORM.cdf(abs(t)))}


def rolling_vol(rets: list[float], window: int, per_year: int) -> list[float | None]:
    out: list[float | None] = []
    for i in range(len(rets)):
        if i + 1 < window:
            out.append(None)
            continue
        w = rets[i + 1 - window:i + 1]
        out.append(statistics.stdev(w) * math.sqrt(per_year))
    return out


def _ffill(dates: list[str], series: dict[str, float]) -> list[float | None]:
    """series values on `dates`, carried forward from the latest earlier date; None before its first date."""
    keys = sorted(series)
    out, j, cur = [], 0, None
    for d in dates:
        while j < len(keys) and keys[j] <= d:
            cur = series[keys[j]]
            j += 1
        out.append(cur)
    return out


def risk_stats(dates: list[str], closes: list[float], *, per_year: int = 252, window: int = 30,
               rf: dict | None = None, benches: list[dict] | None = None) -> dict:
    """Everything STAT shows (pure). rf = {"id", "series": {date: index level}} or {"zero": True}; benches =
    [{"id", "label", "dates", "closes"} | {"id", "label", "error"}]."""
    n = len(closes)
    if n < MIN_OBS + 1:
        raise ValueError(f"poucas sessões: {n} (mínimo {MIN_OBS + 1}) — aumente o período / too few sessions: {n} (minimum {MIN_OBS + 1}); lengthen the period")
    rets = [b / a - 1 for a, b in zip(closes, closes[1:])]
    rf_note = None
    rf_index = None
    if rf and rf.get("series"):
        lv = _ffill(dates, rf["series"])
        if all(v is not None and v > 0 for v in lv):
            rf_index = lv
        else:
            rf_note = "sem CDI para todo o período"
    elif rf and not rf.get("zero"):
        rf_note = rf.get("error") or "sem taxa livre de risco"
    s = perfstats.summary(dates, closes, rf_index, None, per_year)
    sharpe, sortino = s.get("sharpe"), s.get("sortino")
    if rf and not rf.get("zero") and rf_index is None:
        sharpe = sortino = None   # B3 without the CDI: no ratio, never rf = 0
    mean = statistics.fmean(rets)
    sd = statistics.stdev(rets)
    ib, iw = max(range(len(rets)), key=rets.__getitem__), min(range(len(rets)), key=rets.__getitem__)
    dd = [v / p - 1 for v, p in zip(closes, _running_max(closes))]
    eps = perfstats.drawdowns(dates, closes, top=1)
    ep = eps[0] if eps and eps[0].get("depth", 0) < 0 else None
    rv = rolling_vol(rets, window, per_year)
    rv_dates = dates[1:]
    peak_i = max((i for i, v in enumerate(rv) if v is not None), key=lambda i: rv[i], default=None)
    trough_i = min(range(n), key=dd.__getitem__)
    rows = []
    bench_lines = []
    pos = {d: i for i, d in enumerate(dates)}
    for b in benches or []:
        if b.get("error") or not b.get("dates"):
            rows.append({"id": b["id"], "label": b.get("label") or b["id"], "error": b.get("error") or "sem preços / no prices"})
            continue
        bmap = dict(zip(b["dates"], b["closes"]))
        common = [d for d in dates if d in bmap]
        pairs = []
        for d0, d1 in zip(common, common[1:]):
            a0, a1 = closes[pos[d0]], closes[pos[d1]]
            b0, b1 = bmap[d0], bmap[d1]
            if a0 > 0 and b0 > 0:
                pairs.append((d1, b1 / b0 - 1, a1 / a0 - 1))
        reg = ols_alpha([p[1] for p in pairs], [p[2] for p in pairs], per_year)
        if reg is None:
            rows.append({"id": b["id"], "label": b.get("label") or b["id"], "error": f"poucas sessões em comum ({len(pairs)}) / too few common sessions ({len(pairs)})"})
            continue
        rows.append({"id": b["id"], "label": b.get("label") or b["id"], **reg})
        brets = [p[1] for p in pairs]
        brv = rolling_vol(brets, window, per_year)
        bench_lines.append({"id": b["id"], "label": b.get("label") or b["id"], "dates": [p[0] for p in pairs], "vol": brv})
    return {
        "first": dates[0], "last": dates[-1], "sessions": n, "per_year": per_year, "window": window,
        "rf": {"id": (rf or {}).get("id"), "zero": bool((rf or {}).get("zero")), "used": rf_index is not None, "note": rf_note},
        "risk": {"total": s.get("total"), "cagr": s.get("cagr"), "ann_mean": mean * per_year, "ann_vol": s.get("vol"),
                 "sharpe": sharpe, "sortino": sortino, "calmar": s.get("calmar"), "max_drawdown": s.get("max_drawdown")},
        "dist": {"mean": mean, "sd": sd, "best": {"value": rets[ib], "date": dates[ib + 1]},
                 "worst": {"value": rets[iw], "date": dates[iw + 1]}, "var95": s.get("var_95"), "skew": s.get("skew"),
                 "kurt": s.get("kurtosis"), "positive": sum(1 for r in rets if r > 0) / len(rets)},
        "benchmarks": rows,
        "rolling": {"dates": rv_dates, "vol": rv, "peak": None if peak_i is None else {"date": rv_dates[peak_i], "value": rv[peak_i]},
                    "current": rv[-1], "bench": bench_lines[:1]},
        "drawdown": {"dates": dates, "dd": dd, "current": dd[-1],
                     "trough": {"date": dates[trough_i], "value": dd[trough_i]},
                     "episode": None if ep is None else {"peak": ep.get("start"), "trough": ep.get("trough"),
                                                         "recovered": ep.get("end"), "depth": ep.get("depth")}},
    }


def _running_max(xs: list[float]) -> list[float]:
    out, m = [], -math.inf
    for v in xs:
        m = max(m, v)
        out.append(m)
    return out


def h_retstat(q, ticker):
    """STAT: return and risk statistics of a security — return/risk ratios, daily distribution, benchmark regressions,
    rolling volatility and drawdown.

    q: period= 6M|1Y|2Y|3Y|5Y|10Y|MAX (default 2Y); bench= comma-separated benchmark ids (default by market);
    window= rolling-volatility window 10–126 sessions (default 30)"""
    period = (q.get("period") or "2Y").upper()
    if period not in PERIOD_DAYS or period == "3M":
        raise ValueError(f"period ∈ {[p for p in PERIOD_DAYS if p != '3M']}")
    window = _int(q, "window", 10, 126, 30)
    benches_req = [b.strip().upper() for b in str(q.get("bench") or "").replace(" ", ",").split(",") if b.strip()][:4]
    src = load(ticker.upper())
    if not src["dates"]:
        raise LookupError(f"{ticker.upper()}: sem preços / {ticker.upper()}: no prices")
    benches = benches_req or default_benches(src["id"])
    key = ("stat", src["id"], period, window, tuple(benches), src["dates"][-1], len(src["dates"]), src["closes"][-1])

    def run():
        cut = since(period)
        pairs = [(d, v) for d, v in zip(src["dates"], src["closes"]) if not cut or d >= cut]
        ds, cs = [d for d, _ in pairs], [v for _, v in pairs]
        crypto = is_crypto(src["id"])
        per_year = 365 if crypto else 252
        br = default_benches(src["id"])[0] == "IBOV.IDX" and not src["id"].endswith(".US")
        rf: dict = {"zero": True, "id": None}
        if br:
            try:
                c = load("CDI.IDX")
                rf = {"id": "CDI.IDX", "series": dict(zip(c["dates"], c["closes"]))} if c["dates"] else {"id": "CDI.IDX", "error": "CDI sem dados / CDI has no data"}
            except Exception as e:   # no CDI: Sharpe / Sortino become None (never rf = 0)
                rf = {"id": "CDI.IDX", "error": str(e)}
        rows = []
        for b in benches:
            if b == src["id"]:
                continue
            try:
                bl = load(b)
                rows.append({"id": b, "label": _bench_label(b, bl.get("name")), "dates": bl["dates"], "closes": bl["closes"]}
                            if bl["dates"] else {"id": b, "label": _bench_label(b, None), "error": "sem preços / no prices"})
            except Exception as e:
                rows.append({"id": b, "label": _bench_label(b, None), "error": str(e)})
        res = risk_stats(ds, cs, per_year=per_year, window=window, rf=rf, benches=rows)
        return _rr({"id": src["id"], "name": src["name"], "currency": src["currency"], "source": src["source"],
                    "period": period, **res, "computed_at": date.today().isoformat()})
    return _memo(key, run)


BENCH_LABELS = {"IBOV.IDX": "Ibovespa", "^BVSP": "Ibovespa", "SPY.US": "SPY", "QQQ.US": "QQQ", "BTC-USD.CRYPTO": "BTC"}


def _bench_label(bid: str, name: str | None) -> str:
    return BENCH_LABELS.get(bid) or name or bid


ROUTES_GET = [
    (r"^/api/hrh/([A-Za-z0-9._^=\-]+)$", h_hrh),
    (r"^/api/retstat/([A-Za-z0-9._^=\-]+)$", h_retstat),
]
