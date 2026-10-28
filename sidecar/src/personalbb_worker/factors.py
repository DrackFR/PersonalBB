"""Factor research (FACT) on the liquid B3 universe: monthly long–short factor returns and the exposures of the
current LEDGER portfolio.

Universe: today's most traded B3 stocks (quantdata.universe: the MOST liquidity floor, one share class per company),
top N by traded value (default 100). Monthly total returns from month-end levels of each stock's total-return index
(quantdata.series: proceeds reinvested). At each month-end m the stocks with a valid signal are ranked and the factor
return of month m+1 is the equal-weighted top 30% minus the bottom 30% (at least 20 ranked stocks):
  - MOM (12-1): total return from m−12 to m−1 (the most recent month skipped), winners minus losers;
  - LOWVOL: annualised volatility of daily total returns over the 365 days to m; low minus high;
  - SMB (size): market cap at m approximated as today's market cap × close_m ÷ today's close (closes in current-share
    units, so splits are neutral; the share count is held at today's — buybacks and issuance are a residual
    look-ahead); small minus big;
  - MKT: Ibovespa (published, a total-return index) minus CDI (BCB SGS 12).
A stock enters month m only with ≥ 150 closes in the 365 days to m (point-in-time trading activity), a close in the
last 7 days of m, and a close at the end of m+1.
Value (HML) is not computed: CVM DFP book equity is stored with its receipt date (point in time) but share counts by
date are not, so book-to-market would need today's share count; there is no free P/L or P/VP history.
Exposures: the current LEDGER holdings at today's weights (constant, rebalanced monthly; a month counts when holdings
worth ≥ 80% of the weight have a return, renormalised). Excess return over CDI is regressed by OLS on MKT, MOM, LOWVOL
and SMB — classical standard errors, alpha annualised × 12.
Survivorship and look-ahead: the universe is today's listings ranked by today's liquidity, which biases every factor
(failed, delisted and taken-over stocks — often small, illiquid losers — are missing). Research-grade, not tradable.
Runtime: the factor panel is cached for CACHE_TTL; a cold run downloads N price histories (≈ 6 in parallel; about
20–60 s for 100 stocks), later runs reuse the 12-hour series cache.
"""

import json
import math
import time
from bisect import bisect_right
from datetime import date, timedelta

from . import store
from .optimiser import inverse

TOP_FRAC = 0.3
MIN_STOCKS = 20
MIN_OBS = 150
WINDOWS = {"5Y": 5, "10Y": 10, "15Y": 15, "MAX": 25}
CACHE_TTL = 6 * 3600
FACTORS = [  # (id, pt, en)
    ("MKT", "Mercado (Ibovespa − CDI)", "Market (Ibovespa − CDI)"),
    ("MOM", "Momento 12-1 (vencedores − perdedores)", "Momentum 12-1 (winners − losers)"),
    ("LOWVOL", "Baixa volatilidade (baixa − alta)", "Low volatility (low − high)"),
    ("SMB", "Tamanho (pequenas − grandes)", "Size (small − big)"),
]
LS = ("MOM", "LOWVOL", "SMB")


# ---------------------------------------------------------------- pure computation

def month_add(m: str, k: int) -> str:
    y, mo = int(m[:4]), int(m[5:7]) - 1 + k
    return f"{y + mo // 12:04d}-{mo % 12 + 1:02d}"


def month_points(s: dict, month_end: dict[str, str], keep: set[str] | None = None) -> dict[str, dict]:
    """Per month (YYYY-MM): total-return level, close, closes in the 365 days to the month's last close and the
    annualised daily volatility over them — only months whose last close is within 7 days of the market's month-end."""
    ds, tr, cl = s["dates"], s["tr"], s["close"]
    last: dict[str, int] = {}
    for i, d in enumerate(ds):
        last[d[:7]] = i
    out = {}
    for m, i in last.items():
        end = month_end.get(m)
        if keep is not None and m not in keep or not end or ds[i] < (date.fromisoformat(end) - timedelta(days=7)).isoformat():
            continue
        a = bisect_right(ds, (date.fromisoformat(ds[i]) - timedelta(days=365)).isoformat())
        rets = [tr[j] / tr[j - 1] - 1 for j in range(a + 1, i + 1) if tr[j - 1]]
        vol = None
        if len(rets) > 20:
            mu = sum(rets) / len(rets)
            vol = math.sqrt(sum((r - mu) ** 2 for r in rets) / (len(rets) - 1) * 252)
        out[m] = {"tr": tr[i], "close": cl[i], "n": i - a + 1, "vol": vol}
    return out


def long_short(signal: dict[str, float], ret: dict[str, float], high_long: bool) -> tuple[float | None, int]:
    """Equal-weighted top 30% minus bottom 30% by signal (high_long: the high-signal group is the long leg)."""
    names = [t for t in signal if t in ret]
    if len(names) < MIN_STOCKS:
        return None, len(names)
    names.sort(key=lambda t: (signal[t], t))
    k = max(1, int(len(names) * TOP_FRAC))
    low, high = names[:k], names[-k:]
    long_, short = (high, low) if high_long else (low, high)
    return sum(ret[t] for t in long_) / k - sum(ret[t] for t in short) / k, len(names)


def factor_returns(points: dict[str, dict[str, dict]], mcap_now: dict[str, float], close_now: dict[str, float],
                   months: list[str]) -> list[dict]:
    """[{month (holding), MOM, LOWVOL, SMB, n_*}] for each holding month months[k+1] formed at months[k]."""
    out = []
    for m, nxt in zip(months, months[1:]):
        ret, mom, vol, size = {}, {}, {}, {}
        for t, p in points.items():
            a, b = p.get(m), p.get(nxt)
            if not a or not b or a["n"] < MIN_OBS or not a["tr"]:
                continue
            ret[t] = b["tr"] / a["tr"] - 1
            p1, p12 = p.get(month_add(m, -1)), p.get(month_add(m, -12))
            if p1 and p12 and p12["tr"]:
                mom[t] = p1["tr"] / p12["tr"] - 1
            if a["vol"]:
                vol[t] = a["vol"]
            if mcap_now.get(t) and close_now.get(t):
                size[t] = mcap_now[t] * a["close"] / close_now[t]
        row = {"month": nxt}
        row["MOM"], row["n_MOM"] = long_short(mom, ret, True)
        row["LOWVOL"], row["n_LOWVOL"] = long_short(vol, ret, False)
        row["SMB"], row["n_SMB"] = long_short(size, ret, False)
        out.append(row)
    return out


def summary(xs: list[float]) -> dict:
    n = len(xs)
    if n < 2:
        return {"n": n, "mean": None, "ann": None, "vol": None, "sharpe": None, "t": None, "hit": None, "cum": None, "max_dd": None}
    m = sum(xs) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1))
    cum, peak, mdd = 1.0, 1.0, 0.0
    for x in xs:
        cum *= 1 + x
        peak = max(peak, cum)
        mdd = min(mdd, cum / peak - 1)
    return {"n": n, "mean": m, "ann": m * 12, "vol": sd * math.sqrt(12), "sharpe": m / sd * math.sqrt(12) if sd else None,
            "t": m / (sd / math.sqrt(n)) if sd else None, "hit": sum(1 for x in xs if x > 0) / n, "cum": cum - 1, "max_dd": mdd}


def ols(y: list[float], X: list[list[float]]) -> dict | None:
    """OLS with an intercept column already in X (rows = observations). Coefficients, classical t-stats, R²."""
    n, k = len(y), len(X[0])
    if n <= k + 2:
        return None
    XtX = [[sum(r[i] * r[j] for r in X) for j in range(k)] for i in range(k)]
    inv = inverse(XtX)
    if inv is None:
        return None
    Xty = [sum(r[i] * yy for r, yy in zip(X, y)) for i in range(k)]
    beta = [sum(inv[i][j] * Xty[j] for j in range(k)) for i in range(k)]
    fit = [sum(b * x for b, x in zip(beta, r)) for r in X]
    res = [a - b for a, b in zip(y, fit)]
    ssr = sum(e * e for e in res)
    my = sum(y) / n
    sst = sum((a - my) ** 2 for a in y)
    s2 = ssr / (n - k)
    se = [math.sqrt(max(0.0, s2 * inv[i][i])) for i in range(k)]
    r2 = 1 - ssr / sst if sst else None
    return {"beta": beta, "se": se, "t": [b / s if s else None for b, s in zip(beta, se)], "r2": r2,
            "r2_adj": 1 - (1 - r2) * (n - 1) / (n - k) if r2 is not None else None, "n": n, "resid_vol": math.sqrt(s2 * 12)}


def corr(a: list[float | None], b: list[float | None]) -> float | None:
    xy = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
    if len(xy) < 3:
        return None
    mx, my = sum(x for x, _ in xy) / len(xy), sum(y for _, y in xy) / len(xy)
    sxy = sum((x - mx) * (y - my) for x, y in xy)
    sx, sy = math.sqrt(sum((x - mx) ** 2 for x, _ in xy)), math.sqrt(sum((y - my) ** 2 for _, y in xy))
    return sxy / (sx * sy) if sx and sy else None


# ---------------------------------------------------------------- data

def _market(months: list[str], month_end: dict[str, str]) -> tuple[dict[str, float], dict[str, float], list[str]]:
    """Monthly Ibovespa and CDI returns {holding month: r} for months[1:]."""
    from . import quantdata
    notes = []
    ibov: dict[str, float] = {}
    try:
        s = quantdata.series("^BVSP")
        pts = month_points({**s, "close": s["tr"]}, month_end)
        ibov = {nxt: pts[nxt]["tr"] / pts[m]["tr"] - 1 for m, nxt in zip(months, months[1:]) if m in pts and nxt in pts}
    except Exception as e:
        notes.append(f"Ibovespa indisponível: {e}")
    ends = [month_end[m] for m in months]
    idx = quantdata.cdi_index(ends, quantdata.cdi_rates(ends[0]))
    cdi = {nxt: b / a - 1 for nxt, a, b in zip(months[1:], idx, idx[1:])}
    return ibov, cdi, notes


def panel(n: int, years: int) -> dict:
    """Factor returns over the window (cached CACHE_TTL)."""
    from . import quantdata
    key = f"fact:panel:{n}:{years}:{date.today().isoformat()[:7]}"
    hit = store.kv_get(key)
    if hit and time.time() - json.loads(hit)["epoch"] < CACHE_TTL:
        return json.loads(hit)["data"]
    t0 = time.time()
    uni = quantdata.universe(n)
    if len(uni) < MIN_STOCKS * 2:
        raise LookupError(f"universo líquido pequeno demais ({len(uni)} ações)")
    data, errors, notes = quantdata.load([r["ticker"] for r in uni], "BRL")
    mcap = {r["ticker"]: r.get("market_cap") for r in uni}
    close_now = {t: s["close"][-1] for t, s in data.items() if s["close"]}
    this_month = date.today().isoformat()[:7]
    month_end: dict[str, str] = {}
    for s in data.values():
        for d in s["dates"]:
            if d[:7] < this_month and d > month_end.get(d[:7], ""):
                month_end[d[:7]] = d
    first_hold = month_add(this_month, -12 * years)
    months = sorted(m for m in month_end if m >= month_add(first_hold, -1))
    if len(months) < 13:
        raise LookupError("histórico mensal curto demais")
    keep = set(months) | {month_add(m, -k) for m in months[:1] for k in range(1, 13)}
    points = {t: month_points(s, month_end, keep) for t, s in data.items()}
    rows = factor_returns(points, mcap, close_now, months)
    ibov, cdi, mnotes = _market(months, month_end)
    for r in rows:
        r["MKT"] = ibov[r["month"]] - cdi[r["month"]] if r["month"] in ibov and r["month"] in cdi else None
        r["CDI"] = cdi.get(r["month"])
        r["date"] = month_end[r["month"]]
    data_out = {"rows": rows, "universe": [{"ticker": r["ticker"], "name": r.get("name"), "sector": r.get("sector"),
                                            "market_cap": r.get("market_cap"), "traded": r.get("traded"),
                                            "since": data[r["ticker"]]["dates"][0] if r["ticker"] in data else None}
                                           for r in uni],
                "errors": errors, "notes": notes + mnotes, "seconds": round(time.time() - t0, 1),
                "month_end": month_end, "computed_at": date.today().isoformat()}
    store.kv_set(key, json.dumps({"epoch": time.time(), "data": data_out}))
    return data_out


def exposures(rows: list[dict], month_end: dict[str, str]) -> dict:
    """Regression of the current LEDGER portfolio's monthly excess return on the factors."""
    from . import quantdata
    hold = quantdata.ledger_weights()
    w = hold["weights"]
    if not w:
        return {"empty": True}
    data, errors, _ = quantdata.load(sorted(w), "BRL")
    months = [r["month"] for r in rows]
    keep = set(months) | {month_add(m, -1) for m in months}
    pts = {t: month_points(s, month_end, keep) for t, s in data.items()}
    port, cover = {}, {}
    for m in months:
        prev = month_add(m, -1)
        got = {t: pts[t][m]["tr"] / pts[t][prev]["tr"] - 1 for t in pts if m in pts[t] and prev in pts[t] and pts[t][prev]["tr"]}
        cw = sum(w[t] for t in got)
        if cw >= 0.8 - 1e-9:
            port[m] = sum(w[t] * r for t, r in got.items()) / cw
            cover[m] = cw
    use = [r for r in rows if r["month"] in port and all(r.get(f) is not None for f, *_ in FACTORS) and r.get("CDI") is not None]
    y = [port[r["month"]] - r["CDI"] for r in use]
    X = [[1.0] + [r[f] for f, *_ in FACTORS] for r in use]
    reg = ols(y, X) if len(use) >= 12 else None
    out = {"weights": w, "n_months": len(use), "since": use[0]["month"] if use else None,
           "until": use[-1]["month"] if use else None, "errors": errors, "excluded": hold["excluded"],
           "coverage_min": min(cover.values()) if cover else None, "port": [{"month": r["month"], "ret": port[r["month"]]} for r in use]}
    if reg:
        names = ["ALPHA"] + [f for f, *_ in FACTORS]
        out["coef"] = [{"factor": f, "beta": b * (12 if f == "ALPHA" else 1), "t": t, "se": s * (12 if f == "ALPHA" else 1)}
                       for f, b, t, s in zip(names, reg["beta"], reg["t"], reg["se"])]
        out.update(r2=reg["r2"], r2_adj=reg["r2_adj"], resid_vol=reg["resid_vol"])
    else:
        out["reason"] = f"poucos meses com dados ({len(use)}; mínimo 12)"
    return out


# ---------------------------------------------------------------- HTTP handler

def h_fact(q):
    n = max(40, min(int(q.get("n") or 100), 150))
    window = (q.get("window") or "10Y").upper()
    if window not in WINDOWS:
        raise ValueError(f"window ∈ {list(WINDOWS)}")
    p = panel(n, WINDOWS[window])
    rows = [r for r in p["rows"] if any(r.get(f) is not None for f in LS)]
    if not rows:
        raise LookupError("nenhum mês com ações suficientes para formar os fatores")
    stats = []
    for f, pt, en in FACTORS:
        xs = [r[f] for r in rows if r.get(f) is not None]
        stats.append({"id": f, "pt": pt, "en": en, **summary(xs),
                      "avg_stocks": (sum(r[f"n_{f}"] for r in rows if r.get(f) is not None) / len(xs)) if f in LS and xs else None})
    corrm = [[corr([r.get(a) for r in rows], [r.get(b) for r in rows]) for b, *_ in FACTORS] for a, *_ in FACTORS]
    cum: dict[str, list[float | None]] = {}
    for f, *_ in FACTORS:
        acc, line = 1.0, []
        for r in rows:
            if r.get(f) is not None:
                acc *= 1 + r[f]
            line.append(acc)
        cum[f] = line
    try:
        expo = exposures(rows, p["month_end"])
    except Exception as e:
        expo = {"error": str(e)}
    return {
        "n": n, "window": window, "since": rows[0]["month"], "until": rows[-1]["month"], "months": len(rows),
        "rows": [{k: v for k, v in r.items()} for r in rows], "dates": [r["date"] for r in rows], "cum": cum,
        "stats": stats, "corr": corrm, "factors": [f for f, *_ in FACTORS], "exposures": expo,
        "universe": p["universe"], "errors": p["errors"], "notes": p["notes"], "seconds": p["seconds"],
        "computed_at": p["computed_at"], "value_note": "Valor (HML) não calculado: sem quantidade de ações por data "
        "(o PL das DFP da CVM é ponto-no-tempo, mas valor de mercado histórico exigiria a quantidade de hoje) e sem histórico "
        "gratuito de P/L ou P/VP.",
        "biases": ["Universo = ações listadas hoje e ranqueadas pela liquidez de hoje: viés de sobrevivência e look-ahead "
                   "(empresas que quebraram, fecharam o capital ou foram compradas não estão nos dados).",
                   "Tamanho usa o valor de mercado de hoje × fechamento do mês ÷ fechamento de hoje: a quantidade de ações é "
                   "a de hoje (recompras e emissões no período são look-ahead residual).",
                   "Carteiras iguais em peso, terços (30%) superiores e inferiores, rebalanceadas todo mês, sem custos."],
    }


ROUTES_GET = [(r"^/api/fact$", h_fact)]
