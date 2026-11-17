"""NEFIN: NEFIN-USP's daily Brazilian risk factors (sources/nefin.py) — cumulative growth, a period table (calendar
years and trailing periods), statistics, rolling return and volatility, correlations, and the regression of a security
or of the LEDGER portfolio on the factors.

Statistics use daily decimal returns over the chosen window: annualised mean = daily mean × 252, volatility = daily
standard deviation × √252, Sharpe = their ratio (the factors are already excess / zero-cost returns), t = mean ÷
(sd ÷ √n) assuming independent days, cumulative and CAGR by compounding. The period table always covers the whole
file. Rolling: compounded return and annualised volatility over the last `roll` days.

Regression (daily): y = r − Rf on [1, Rm − Rf, SMB, HML, WML, IML] (model CAPM | FF3 | C4 | N5) by OLS over the
window's days on which both exist. An asset return counts only when its previous close is on the previous NEFIN day,
so no return spans a gap. Classical and Newey–West (Bartlett kernel, L = ⌊4 (n/100)^(2/9)⌋) standard errors, p from
the Newey–West t; alpha annualised × 252; each factor's contribution to the mean excess return = β × its mean × 252;
rolling betas over `roll` days sampled every 21 days.
Security: quantdata's total-return series (proceeds reinvested; USD assets in BRL at PTAX).
PORT, basis HOLD: today's LEDGER holdings at today's weights, held constant (rebalanced daily) — the exposure of the
portfolio as it is now, back-cast; a day counts when holdings worth ≥ 80% of the weight have a return. PORT, basis TWR:
the realised daily time-weighted return of the ledger as PERF builds it (trades replayed; cash earns nothing).
"""

import calendar
import math
from bisect import bisect_right
from datetime import date, timedelta

from . import factors as F
from .events import p_t
from .optimiser import inverse
from .sources import nefin as src

ANN = 252
WINDOWS = {"1Y": 1, "3Y": 3, "5Y": 5, "10Y": 10, "MAX": None}
MODELS = {"CAPM": ("MKT",), "FF3": ("MKT", "SMB", "HML"), "C4": ("MKT", "SMB", "HML", "WML"), "N5": src.FACTORS}
BASES = ("HOLD", "TWR")
ROLLS = (63, 126, 252)
MIN_OBS = 60
MIN_COVER = 0.8
CHART_POINTS = 1500
ROLL_POINTS = 600
BETA_STEP = 21
NAMES = {
    "MKT": ("Mercado (Rm − Rf)", "Market (Rm − Rf)"),
    "SMB": ("Tamanho SMB (pequenas − grandes)", "Size SMB (small − big)"),
    "HML": ("Valor HML (B/M alto − baixo)", "Value HML (high − low B/M)"),
    "WML": ("Momento WML (vencedores − perdedores)", "Momentum WML (winners − losers)"),
    "IML": ("Iliquidez IML (ilíquidas − líquidas)", "Illiquidity IML (illiquid − liquid)"),
    "RF": ("Livre de risco (Rf)", "Risk-free (Rf)"),
}
# (id, months back or None for year-to-date / 0 for the whole file, annualised)
TRAILING = [("1M", 1, False), ("3M", 3, False), ("6M", 6, False), ("YTD", None, False), ("12M", 12, False),
            ("3A", 36, True), ("5A", 60, True), ("10A", 120, True), ("MAX", 0, True)]


# ---------------------------------------------------------------- pure computation

def _r(x: float | None, nd: int = 6) -> float | None:
    return None if x is None or not math.isfinite(x) else round(x, nd)


def months_before(d: date, m: int) -> date:
    y, mo = divmod(d.year * 12 + d.month - 1 - m, 12)
    return date(y, mo + 1, min(d.day, calendar.monthrange(y, mo + 1)[1]))


def window_start(dates: list[str], window: str) -> int:
    """Index of the first date inside the window (the window ends on the last date)."""
    years = WINDOWS[window]
    if years is None:
        return 0
    return bisect_right(dates, months_before(date.fromisoformat(dates[-1]), 12 * years).isoformat())


def compound(xs) -> float:
    acc = 1.0
    for x in xs:
        if x is not None:
            acc *= 1 + x
    return acc - 1


def growth(xs: list[float | None]) -> list[float]:
    """Growth of 1 after each day (a missing day carries the level)."""
    acc, out = 1.0, []
    for x in xs:
        if x is not None:
            acc *= 1 + x
        out.append(acc)
    return out


def max_drawdown(xs: list[float | None]) -> float | None:
    peak, worst = 1.0, 0.0
    for g in growth(xs):
        peak = max(peak, g)
        worst = min(worst, g / peak - 1)
    return worst if xs else None


def annualise(total: float, days: int) -> float | None:
    return (1 + total) ** (ANN / days) - 1 if days and total > -1 else None


def stats(xs: list[float | None]) -> dict:
    v = [x for x in xs if x is not None]
    n = len(v)
    if n < 2:
        return {"n": n}
    mean = sum(v) / n
    sd = math.sqrt(sum((x - mean) ** 2 for x in v) / (n - 1))
    cum = compound(v)
    t = mean / (sd / math.sqrt(n)) if sd else None
    return {"n": n, "ann_mean": mean * ANN, "cum": cum, "cagr": annualise(cum, n), "vol": sd * math.sqrt(ANN),
            "sharpe": mean / sd * math.sqrt(ANN) if sd else None, "t": t, "p": p_t(t, n - 1),
            "max_dd": max_drawdown(v), "hit": sum(1 for x in v if x > 0) / n, "best": max(v), "worst": min(v)}


def corr_matrix(cols: dict[str, list[float | None]], ids) -> list[list[float | None]]:
    return [[F.corr(cols[a], cols[b]) for b in ids] for a in ids]


def sample_idx(n: int, max_points: int, first: int = 0) -> list[int]:
    """Evenly spaced indices from `first` to n − 1, always ending on the last one."""
    if n <= first:
        return []
    step = max(1, math.ceil((n - first) / max_points))
    idx = list(range(first, n, step))
    return idx if idx[-1] == n - 1 else idx + [n - 1]


def calendar_years(table: dict) -> list[dict]:
    """Compounded return per calendar year and series, newest first; `partial` marks a year the file does not cover
    from early January to late December."""
    dates = table["dates"]
    rows: dict[str, dict] = {}
    for i, d in enumerate(dates):
        row = rows.setdefault(d[:4], {"year": d[:4], "days": 0, "first": d, "last": d, **{s: 1.0 for s in src.SERIES}})
        row["days"] += 1
        row["last"] = d
        for s in src.SERIES:
            if (x := table[s][i]) is not None:
                row[s] *= 1 + x
    out = []
    for y, r in rows.items():
        partial = r["first"] > f"{y}-01-10" or r["last"] < f"{y}-12-20"
        out.append({"year": y, "days": r["days"], "partial": partial, **{s: _r(r[s] - 1) for s in src.SERIES}})
    return out[::-1]


def trailing(table: dict) -> list[dict]:
    """Returns over trailing periods ending on the last date: cumulative up to 12 months, annualised beyond; a period
    the file does not cover is left out."""
    dates = table["dates"]
    last = date.fromisoformat(dates[-1])
    out = []
    for pid, months, ann in TRAILING:
        if months == 0:
            i0 = 0
        else:
            cut = date(last.year - 1, 12, 31) if months is None else months_before(last, months)
            if cut.isoformat() < dates[0]:
                continue
            i0 = bisect_right(dates, cut.isoformat())
        days = len(dates) - i0
        if not days:
            continue
        vals = {}
        for s in src.SERIES:
            total = compound(table[s][i0:])
            vals[s] = _r(annualise(total, days) if ann else total)
        out.append({"id": pid, "from": dates[i0], "days": days, "ann": ann, **vals})
    return out


def rolling(dates: list[str], cols: dict[str, list[float | None]], n: int, max_points: int = ROLL_POINTS) -> dict:
    """Compounded return and annualised volatility over the last n days, sampled to at most max_points dates."""
    size = len(dates)
    idx = sample_idx(size, max_points, n - 1)
    out = {"days": n, "dates": [dates[i] for i in idx], "ret": {}, "vol": {}}
    for f, xs in cols.items():
        logs, s1, s2, cnt = [0.0], [0.0], [0.0], [0]
        for x in xs:
            ok = x is not None and x > -1
            logs.append(logs[-1] + (math.log1p(x) if ok else 0.0))
            s1.append(s1[-1] + (x if ok else 0.0))
            s2.append(s2[-1] + (x * x if ok else 0.0))
            cnt.append(cnt[-1] + (1 if ok else 0))
        ret, vol = [], []
        for i in idx:
            a, b = i + 1 - n, i + 1
            k = cnt[b] - cnt[a]
            ret.append(_r(math.expm1(logs[b] - logs[a])) if k else None)
            var = (s2[b] - s2[a] - (s1[b] - s1[a]) ** 2 / k) / (k - 1) if k > 1 else None
            vol.append(_r(math.sqrt(max(0.0, var) * ANN)) if var is not None else None)
        out["ret"][f], out["vol"][f] = ret, vol
    return out


def aligned_returns(dates: list[str], levels: list[float], pos: dict[str, int]) -> dict[str, float]:
    """{date: simple return} for consecutive closes that fall on consecutive NEFIN days."""
    out = {}
    for i in range(1, len(dates)):
        a, b = pos.get(dates[i - 1]), pos.get(dates[i])
        if a is not None and b == a + 1 and levels[i - 1]:
            out[dates[i]] = levels[i] / levels[i - 1] - 1
    return out


def nw_lags(n: int) -> int:
    return int(4 * (n / 100) ** (2 / 9))


# Rust twin: sidecar/native/src/atlas.rs (atlas_ols) follows this function operation for operation; change both together
# (test_native_atlas compares them exactly).
def newey_west(X: list[list[float]], e: list[float], inv: list[list[float]], lags: int) -> list[float]:
    """Newey–West (Bartlett) standard errors: sqrt of diag((X'X)⁻¹ S (X'X)⁻¹)."""
    k = len(X[0])
    u = [[row[j] * ei for row, ei in zip(X, e)] for j in range(k)]  # columns of x_t e_t
    S = [[sum(a * b for a, b in zip(u[i], u[j])) for j in range(k)] for i in range(k)]
    for lag in range(1, lags + 1):
        w = 1 - lag / (lags + 1)
        G = [[sum(a * b for a, b in zip(u[i][lag:], u[j][:-lag])) for j in range(k)] for i in range(k)]
        for i in range(k):
            for j in range(k):
                S[i][j] += w * (G[i][j] + G[j][i])
    V = [[sum(inv[i][a] * S[a][b] * inv[b][j] for a in range(k) for b in range(k)) for j in range(k)] for i in range(k)]
    return [math.sqrt(max(0.0, V[i][i])) for i in range(k)]


# Rust twin: sidecar/native/src/atlas.rs (atlas_ols) follows this function operation for operation; change both together
# (test_native_atlas compares them exactly).
def ols(y: list[float], X: list[list[float]]) -> dict | None:
    """OLS with the intercept column in X: coefficients, classical and Newey–West standard errors, R², residuals."""
    n, k = len(y), len(X[0])
    if n <= k + 2:
        return None
    inv = inverse([[sum(r[i] * r[j] for r in X) for j in range(k)] for i in range(k)])
    if inv is None:
        return None
    xty = [sum(r[i] * yy for r, yy in zip(X, y)) for i in range(k)]
    beta = [sum(inv[i][j] * xty[j] for j in range(k)) for i in range(k)]
    fit = [sum(b * x for b, x in zip(beta, r)) for r in X]
    e = [a - b for a, b in zip(y, fit)]
    ssr = sum(x * x for x in e)
    my = sum(y) / n
    sst = sum((a - my) ** 2 for a in y)
    s2 = ssr / (n - k)
    r2 = 1 - ssr / sst if sst else None
    return {"beta": beta, "se": [math.sqrt(max(0.0, s2 * inv[i][i])) for i in range(k)],
            "se_nw": newey_west(X, e, inv, nw_lags(n)), "lags": nw_lags(n), "r2": r2,
            "r2_adj": 1 - (1 - r2) * (n - 1) / (n - k) if r2 is not None else None, "n": n, "s2": s2, "fit": fit}


def regress(y: dict[str, float], table: dict, i0: int, regs: tuple[str, ...], roll: int) -> dict:
    """Daily excess return of y {date: return} on the factors over table rows i0…end."""
    rows = [i for i in range(i0, len(table["dates"])) if table["dates"][i] in y
            and table["RF"][i] is not None and all(table[f][i] is not None for f in regs)]
    out: dict = {"regressors": list(regs), "n": len(rows), "since": table["dates"][rows[0]] if rows else None,
                 "until": table["dates"][rows[-1]] if rows else None}
    if len(rows) < MIN_OBS:
        out["reason"] = {"pt": f"poucos dias em comum com os fatores ({len(rows)}; mínimo {MIN_OBS})",
                         "en": f"too few days in common with the factors ({len(rows)}; minimum {MIN_OBS})"}
        return out
    Y = [y[table["dates"][i]] - table["RF"][i] for i in rows]
    X = [[1.0] + [table[f][i] for f in regs] for i in rows]
    reg = ols(Y, X)
    if not reg:
        out["reason"] = {"pt": "regressão singular (fatores colineares)", "en": "singular regression (collinear factors)"}
        return out
    df = reg["n"] - len(regs) - 1
    coef = []
    for j, name in enumerate(("ALPHA",) + regs):
        scale = ANN if name == "ALPHA" else 1
        t = reg["beta"][j] / reg["se"][j] if reg["se"][j] else None
        t_nw = reg["beta"][j] / reg["se_nw"][j] if reg["se_nw"][j] else None
        row = {"factor": name, "beta": reg["beta"][j] * scale, "se": reg["se"][j] * scale, "t": t, "t_nw": t_nw,
               "p": p_t(t_nw, df)}
        if name != "ALPHA":
            mean = sum(x[j] for x in X) / len(X) * ANN
            row.update(mean=mean, contrib=reg["beta"][j] * mean)
        coef.append(row)
    mean_y = sum(Y) / len(Y)
    sd_y = math.sqrt(sum((v - mean_y) ** 2 for v in Y) / (len(Y) - 1))
    alpha = reg["beta"][0]
    pts = sample_idx(len(rows), CHART_POINTS)
    actual, explained = growth(Y), growth([f - alpha for f in reg["fit"]])
    out.update(coef=coef, r2=reg["r2"], r2_adj=reg["r2_adj"], nw_lags=reg["lags"], ann_excess=mean_y * ANN,
               vol=sd_y * math.sqrt(ANN), resid_vol=math.sqrt(reg["s2"] * ANN), alpha_ann=alpha * ANN,
               chart={"dates": [table["dates"][rows[k]] for k in pts], "actual": [_r(actual[k] - 1) for k in pts],
                      "factors": [_r(explained[k] - 1) for k in pts]},
               rolling=rolling_betas(Y, X, [table["dates"][i] for i in rows], regs, roll))
    return out


def rolling_betas(Y: list[float], X: list[list[float]], dates: list[str], regs: tuple[str, ...], roll: int) -> dict:
    """Betas (and annualised alpha, R²) over the last `roll` observations, every BETA_STEP observations."""
    points = []
    if len(Y) >= roll + BETA_STEP:
        ends = list(range(roll - 1, len(Y), BETA_STEP))
        if ends[-1] != len(Y) - 1:
            ends.append(len(Y) - 1)
        for end in ends:
            r = F.ols(Y[end + 1 - roll:end + 1], X[end + 1 - roll:end + 1])
            if r:
                points.append({"date": dates[end], "alpha": _r(r["beta"][0] * ANN), "r2": _r(r["r2"], 4),
                               **{f: _r(b, 4) for f, b in zip(regs, r["beta"][1:])}})
    return {"days": roll, "points": points}


# ---------------------------------------------------------------- subjects of the regression

def security_returns(ticker: str, pos: dict[str, int]) -> tuple[dict[str, float], dict]:
    from . import quantdata
    data, errors, notes = quantdata.load([ticker], "BRL")
    if ticker not in data:
        raise LookupError(errors.get(ticker) or f"{ticker}: sem histórico / no history")
    s = data[ticker]
    return aligned_returns(s["dates"], s["tr"], pos), {
        "name": s.get("name"), "sources": s.get("sources") or [], "notes": notes + (s.get("notes") or []),
        "currency": s.get("currency"), "stale": bool(s.get("stale"))}


def holdings_returns(pos: dict[str, int]) -> tuple[dict[str, float], dict]:
    """Today's LEDGER weights held constant: the weighted return of the holdings with a return that day."""
    from . import quantdata
    hold = quantdata.ledger_weights()
    w = hold["weights"]
    if not w:
        return {}, {"empty": True, "excluded": hold["excluded"]}
    data, errors, notes = quantdata.load(sorted(w), "BRL")
    rets = {t: aligned_returns(s["dates"], s["tr"], pos) for t, s in data.items()}
    out = {}
    for d in sorted(set().union(*rets.values())):
        got = {t: r[d] for t, r in rets.items() if d in r}
        cover = sum(w[t] for t in got)
        if cover >= MIN_COVER - 1e-9:
            out[d] = sum(w[t] * x for t, x in got.items()) / cover
    return out, {"weights": w, "excluded": hold["excluded"], "errors": {**hold["errors"], **errors}, "notes": notes}


def twr_returns(pos: dict[str, int]) -> tuple[dict[str, float], dict]:
    """The ledger's realised daily time-weighted return, valued as PERF does."""
    from . import ledger, performance, totalreturn
    entries = ledger._active()
    if not entries:
        return {}, {"empty": True}
    days = performance.business_days(date.fromisoformat(min(e["trade_date"] for e in entries)), date.today())
    prices, errors = {}, {}
    for t in sorted({e["ticker"] for e in entries if e["ticker"] and (e.get("currency") or "BRL") == "BRL"}):
        try:
            rec = totalreturn.record(t)
            prices[t] = performance.carry_forward(dict(zip(rec["dates"], rec["closes"])))
        except Exception as e:  # noqa: BLE001 — valued at its last trade price, as PERF does
            errors[t] = str(e)
    book = performance.book(entries, days, lambda t, d: prices[t](d) if t in prices else None)
    index = performance.chain(book["values"], book["flows"])
    return aligned_returns([d.isoformat() for d in days], index, pos), {
        "mode": book["mode"], "excluded": book["excluded"], "errors": errors}


def regression_for(ticker: str, basis: str, table: dict, i0: int, model: str, roll: int) -> dict:
    pos = {d: i for i, d in enumerate(table["dates"])}
    if ticker == "PORT":
        y, info = (twr_returns if basis == "TWR" else holdings_returns)(pos)
        info["basis"] = basis
        if info.get("empty"):
            return {"ticker": ticker, **info}
    else:
        y, info = security_returns(ticker, pos)
    return {"ticker": ticker, "model": model, **info, **regress(y, table, i0, MODELS[model], roll)}


# ---------------------------------------------------------------- HTTP handler

def _choice(q: dict, key: str, options, default: str) -> str:
    v = (q.get(key) or default).upper()
    if v not in options:
        raise ValueError(f"{key} ∈ {list(options)}")
    return v


def limits() -> list[dict]:
    return [
        {"pt": "Fatores diários do NEFIN-USP: mercado (Rm − Rf), tamanho (SMB), valor (HML), momento (WML) e iliquidez (IML), "
               "carteiras long–short de ações da B3, e a taxa livre de risco diária (Rf). Definições e metodologia: "
               "nefin.com.br. O NEFIN atualiza o arquivo no máximo uma vez por semana.",
         "en": "NEFIN-USP daily factors: market (Rm − Rf), size (SMB), value (HML), momentum (WML) and illiquidity (IML), "
               "long–short portfolios of B3 stocks, and the daily risk-free rate (Rf). Definitions and methodology: "
               "nefin.com.br. NEFIN updates the file at most once a week."},
        {"pt": "Média anualizada = média diária × 252; volatilidade = desvio diário × √252; t supõe dias independentes. "
               "Retornos acumulados por composição, sem custos.",
         "en": "Annualised mean = daily mean × 252; volatility = daily sd × √252; t assumes independent days. Returns "
               "compounded, no costs."},
        {"pt": "Regressão diária do excesso sobre Rf; erros-padrão clássicos e de Newey–West (autocorrelação de "
               "pregões sem negócio); p pelo t de Newey–West. Ações pouco líquidas têm betas subestimados em dados "
               "diários. PORT (pesos atuais) mede a carteira de hoje projetada no passado, não o histórico realizado — "
               "use a base TWR para o realizado.",
         "en": "Daily regression of the excess over Rf; classical and Newey–West standard errors (autocorrelation from "
               "non-trading); p from the Newey–West t. Illiquid stocks show understated betas on daily data. PORT "
               "(current weights) back-casts today's portfolio, not the realised history — use the TWR basis for that."},
    ]


def h_nefin(q):
    """NEFIN-USP daily factors (Rm − Rf, SMB, HML, WML, IML, Rf): cumulative chart, statistics, correlations, period
    table, rolling return/volatility and, given ?ticker=, the regression of a security or of the LEDGER portfolio.

    q: window= 1Y|3Y|5Y|10Y|MAX (default 5Y); ticker= security (B3, index, ETF; USD assets in BRL at PTAX) or PORT;
    model= CAPM|FF3|C4|N5 regressors (default N5, all five); roll= 63|126|252 rolling window in days (default 252);
    basis= HOLD (today's LEDGER weights, default) | TWR (realised ledger return) — PORT only."""
    window = _choice(q, "window", WINDOWS, "5Y")
    model = _choice(q, "model", MODELS, "N5")
    basis = _choice(q, "basis", BASES, "HOLD")
    roll = int(q.get("roll") or 252)
    if roll not in ROLLS:
        raise ValueError(f"roll ∈ {list(ROLLS)}")
    ticker = (q.get("ticker") or "").strip().upper() or None
    table = src.factors()
    dates = table["dates"]
    i0 = window_start(dates, window)
    if len(dates) - i0 < 2:
        raise LookupError("janela sem dados suficientes / window without enough data")
    cols = {f: table[f][i0:] for f in src.FACTORS}
    pts = sample_idx(len(dates), CHART_POINTS, i0)
    cum = {f: growth(cols[f]) for f in src.FACTORS}
    out = {
        "attribution": table["attribution"], "meta": table["meta"], "fixture": table["fixture"],
        "factors": list(src.FACTORS), "names": {k: {"pt": pt, "en": en} for k, (pt, en) in NAMES.items()},
        "window": window, "since": dates[i0], "until": dates[-1], "first": dates[0], "days": len(dates) - i0,
        "chart": {"dates": [dates[i] for i in pts], "cum": {f: [_r(cum[f][i - i0] - 1) for i in pts] for f in src.FACTORS}},
        "stats": [{"id": f, **{k: _r(v, 8) if isinstance(v, float) else v for k, v in stats(cols[f]).items()}}
                  for f in src.FACTORS],
        "rf": {"cum": _r(compound(table["RF"][i0:])), "ann": _r(annualise(compound(table["RF"][i0:]), len(dates) - i0))},
        "corr": [[_r(c, 4) for c in row] for row in corr_matrix(cols, src.FACTORS)],
        "years": calendar_years(table), "trailing": trailing(table),
        "rolling": rolling(dates[i0:], cols, roll), "models": {k: list(v) for k, v in MODELS.items()},
        "limits": limits(),
    }
    if ticker:
        try:
            out["regression"] = regression_for(ticker, basis, table, i0, model, roll)
        except Exception as e:  # noqa: BLE001 — the factor panel stands on its own
            out["regression"] = {"ticker": ticker, "error": str(e)}
    return out


ROUTES_GET = [(r"^/api/nefin$", h_nefin)]
