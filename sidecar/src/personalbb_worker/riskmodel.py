"""PBB-BR1: the equity factor risk model behind the portfolio analytics suite (TEV active risk, POPT optimisation tasks,
SCEN factor-shock scenarios). Stdlib only (palinalg.py).

Universe and data
  Point in time (default): candidates = today's IBrX 100 and Ibovespa members, today's POOL_SIZE most traded listed
  stocks (brapi list, one class per company, no liquidity floor today) and the stocks that left the exchange in the
  window, from imported COTAHIST bars (price index with splits neutralised, no proceeds; traded value in R$). At each
  refresh, E = the EST_SIZE most traded candidates by mean daily traded value over the 63 sessions to that date (data
  up to that date only), so names that later fell out or left still count then. Without COTAHIST imports for the
  window, names delisted in it are missing (noted). If the CVM data cannot be loaded, E = today's index members
  (survivorship bias, noted). Prices are dividend-adjusted daily closes (app.h_prices, the series of BETA/RISK);
  traded value = close × volume. Dates are the Ibovespa's (^BVSP). Other assets (holdings and benchmark members
  outside E) are added on demand with extend(), from the factor returns.

Factors, in the groups of the reference screens
  MARKET    MKT  Brazilian equity market: the cross-section's intercept (every Brazilian equity has exposure 1).
  COUNTRY   SPX  US equities (S&P 500 in US$, observed). Exposure of a foreign asset (US-listed, BDR) = its weekly beta to
                 the S&P 500 in local currency (2 years, shrunk toward 1); 0 for Brazilian equities.
  CURRENCY  USD  USD/BRL (PTAX, observed). Exposure 1 for foreign assets; for Brazilian equities the partial weekly beta to
                 USD/BRL controlling for the Ibovespa (2 years, shrunk toward 0 with a prior sd of 0.5).
  INDUSTRY  IND:<id>  B3 economic sectors (sectorgroups.py, the classification of EXPO): 0/1 dummies whose returns are
                 constrained to a cap-weighted sum of zero, so MKT is the market itself; a sector with fewer than 3
                 members of E joins "Outros".
  STYLE     SIZE ln market cap · BETA 1-year daily beta to the Ibovespa · MOM 12-1 month log return · VOL 6-month
            daily volatility · REV 1-month log return · LIQ ln 3-month mean traded value, orthogonalised to size ·
            VALUE book/price · EY earnings/price · DY dividend yield · PROFIT ROE · GROWTH revenue growth (y/y TTM).
            Raw descriptors are clipped at median ± 5 MAD, standardised over E (cap-weighted mean 0, equal-weighted sd
            1) and truncated at ±3; a missing descriptor is 0 (the average). Fundamentals, point in time (CVM
            DFP/ITR through pitshares, figures received before the date, cutoff = date − 1 day): VALUE = book / cap,
            EY = trailing-12-month income / cap, PROFIT = income / book, GROWTH = change of the 12-month income over a
            year ÷ the book a year before; DY = the proceeds that went ex in the last 12 months, from the dividend-
            adjusted over the split-adjusted close. Market cap = today's (brapi / TradingView) moved back by the
            split-adjusted close; for a delisted name, CVM shares × the COTAHIST close then. When fewer than 60% of
            today's E have CVM figures, the TradingView screener's current values are carried back by price instead
            (book, earnings and dividends per share held constant: an approximation, reported in "fundamentals").
Estimation
  Exposures are refreshed every 21 sessions with data up to that date. Each session, a cross-sectional WLS (weights
  √cap) of r_i − x_USD,i · Δ(USD/BRL) over E on [MKT, industries (constrained), styles] gives the factor returns; the
  observed factors' returns are their own daily moves. Specific return u_i = r_i − Σ_k x_ik f_k.
Risk
  F = zero-mean EWMA covariance of daily factor returns (half-life 90 sessions) × 252. Specific variance s_i² = EWMA of
  u_i² (half-life 90) × 252, shrunk 25% toward its sector's median, floored at (8% a.a.)²; with fewer than 40
  observations, the sector median × 1.5. Asset covariance Σ = X F X' + diag(s²).
  Brazilian non-equities outside E (FIIs, ETFs, funds) are modelled by time series: daily betas to MKT and USD (2 years),
  specific = the residual.
Snapshots of F, exposures and specific variances at the last 13 refresh dates (≈ 1 year) serve TEV's history and
risk change and POPT's back-test. The model is cached in kv for 12 hours (riskmodel:<version>:<last date>).
"""

import math
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from . import palinalg as la

MODEL_ID = "PBB-BR1"
VERSION = 2           # 2: point-in-time universe and CVM fundamentals
EST_INDEXES = ("IBXX", "IBOV")
ANN = 252
HIST = 504           # sessions of factor returns
WARM = 262           # sessions of history before the first refresh (descriptors look back 252)
REFRESH = 21
HL_COV = 90
HL_SPEC = 90
TRUNC = 3.0
MIN_SECTOR = 3
SPEC_FLOOR = 0.08 ** 2
SPEC_SHRINK = 0.25
MIN_SPEC_OBS = 40
FX_PRIOR_SD = 0.5
SPX_PRIOR_SD = 0.5
SNAPSHOTS = 13
EST_SIZE = 100       # point-in-time E: the most traded candidates at each refresh
POOL_SIZE = 200      # candidates from today's brapi stock list
DELISTED_MIN_TRADED = 5e6   # R$/day over some 63-session stretch of the window: a delisted name that could have been in E
PIT_MIN_COVERAGE = 0.6
CACHE_TTL = 12 * 3600
BENCH_TICKER = "^BVSP"

GROUPS = {"MARKET": ("Mercado", "Market"), "COUNTRY": ("País", "Country"), "CURRENCY": ("Moeda", "Currency"),
          "INDUSTRY": ("Setor", "Industry"), "STYLE": ("Estilo", "Style")}
GROUP_ORDER = ("STYLE", "INDUSTRY", "CURRENCY", "MARKET", "COUNTRY")
STYLES = [("SIZE", "Tamanho", "Size"), ("BETA", "Beta", "Beta"), ("MOM", "Momento", "Momentum"),
          ("VOL", "Volatilidade", "Volatility"), ("REV", "Reversão de curto prazo", "Short-term reversal"),
          ("LIQ", "Liquidez", "Liquidity"), ("VALUE", "Valor (VP/preço)", "Value (book/price)"),
          ("EY", "Lucro / preço", "Earnings yield"), ("DY", "Dividendos", "Dividend yield"),
          ("PROFIT", "Rentabilidade (ROE)", "Profitability (ROE)"), ("GROWTH", "Crescimento da receita", "Revenue growth")]
STYLE_IDS = [s[0] for s in STYLES]
FUND_STYLES = ("VALUE", "EY", "DY", "PROFIT", "GROWTH")
OTHER_SECTOR = ("outros", "Outros", "Other")
FOREIGN_SECTOR = ("exterior", "Exterior", "Foreign")  # label of foreign assets without a B3 sector (no industry factor)


# ================================================================ pure statistics

def _finite(x) -> bool:
    return isinstance(x, (int, float)) and math.isfinite(x)


def median(xs: list[float]) -> float | None:
    v = sorted(xs)
    n = len(v)
    if not n:
        return None
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2


def standardize(raw: dict[str, float | None], caps: dict[str, float], members: list[str]) -> tuple[dict[str, float], dict]:
    """z-scores of every key of `raw` with E's statistics: raw clipped at median ± 5 MAD, cap-weighted mean, equal-weighted
    sd, truncated at ±TRUNC; missing → 0. Returns (z, stats) — stats re-applies the same transform to other assets."""
    vals = [raw[t] for t in members if _finite(raw.get(t))]
    if len(vals) < 5:
        return {t: 0.0 for t in raw}, {"ok": False}
    med = median(vals)
    mad = median([abs(v - med) for v in vals]) or (max(vals) - min(vals)) / 10 or 1.0
    lo, hi = med - 5 * 1.4826 * mad, med + 5 * 1.4826 * mad
    clip = lambda v: min(hi, max(lo, v))
    pairs = [(clip(raw[t]), caps.get(t) or 0.0) for t in members if _finite(raw.get(t))]
    cw = sum(c for _, c in pairs)
    mean = sum(v * c for v, c in pairs) / cw if cw > 0 else sum(v for v, _ in pairs) / len(pairs)
    ew = sum(v for v, _ in pairs) / len(pairs)
    sd = math.sqrt(sum((v - ew) ** 2 for v, _ in pairs) / max(1, len(pairs) - 1)) or 1.0
    st = {"ok": True, "lo": lo, "hi": hi, "mean": mean, "sd": sd}
    return {t: apply_stats(v, st) for t, v in raw.items()}, st


def apply_stats(v, st: dict) -> float:
    if not st.get("ok") or not _finite(v):
        return 0.0
    z = (min(st["hi"], max(st["lo"], v)) - st["mean"]) / st["sd"]
    return max(-TRUNC, min(TRUNC, z))


def ols(y: list[float], cols: list[list[float]]) -> dict | None:
    """OLS with an intercept: {"b": [slopes], "se": [their standard errors], "n", "resid"}; None when singular/short."""
    n, k = len(y), len(cols)
    if n < k + 5:
        return None
    X = [[1.0] + [c[i] for c in cols] for i in range(n)]
    A = la.zeros(k + 1)
    for row in X:
        for i in range(k + 1):
            for j in range(k + 1):
                A[i][j] += row[i] * row[j]
    b = [sum(X[r][i] * y[r] for r in range(n)) for i in range(k + 1)]
    try:
        inv = la.inverse_spd(A)
    except ArithmeticError:
        return None
    beta = la.matvec(inv, b)
    resid = [y[r] - la.dot(X[r], beta) for r in range(n)]
    s2 = sum(e * e for e in resid) / max(1, n - k - 1)
    return {"b": beta[1:], "se": [math.sqrt(max(0.0, inv[i][i] * s2)) for i in range(1, k + 1)], "n": n, "resid": resid,
            "a": beta[0]}


def shrink(b: float, se: float, prior: float, prior_sd: float) -> float:
    """Bayesian shrinkage of an estimate toward a prior (normal prior and likelihood)."""
    if not _finite(b) or not _finite(se):
        return prior
    if se <= 0:
        return b
    w = prior_sd ** 2 / (prior_sd ** 2 + se ** 2)
    return prior + w * (b - prior)


# ---------------------------------------------------------------- aligned series

def align(levels: dict[str, float], dates: list[str], max_gap: int = 0) -> list[float | None]:
    """Values on `dates` (carried forward at most max_gap dates; None otherwise)."""
    out, last, gap = [], None, 0
    for d in dates:
        v = levels.get(d)
        if _finite(v) and v > 0:
            last, gap = v, 0
            out.append(v)
        elif last is not None and gap < max_gap:
            gap += 1
            out.append(last)
        else:
            out.append(None)
    return out


def rets(px: list[float | None]) -> list[float | None]:
    """Simple returns between consecutive dates (None where either close is missing); rets[0] = None."""
    return [None] + [(b / a - 1) if (a and b) else None for a, b in zip(px, px[1:])]


def px_at(px: list[float | None], j: int, back: int = 5) -> float | None:
    for k in range(j, max(-1, j - back - 1), -1):
        if 0 <= k < len(px) and px[k]:
            return px[k]
    return None


def kday(px: list[float | None], j: int, k: int) -> float | None:
    """Return over k sessions ending at j (closes looked back up to 5 sessions)."""
    a, b = px_at(px, j - k), px_at(px, j)
    return b / a - 1 if a and b else None


# ---------------------------------------------------------------- descriptors

def price_descriptors(px: list[float | None], tv: list[float | None], m_ret: list[float | None], j: int) -> dict:
    """SIZE needs the cap and is added by the caller; BETA, VOL, MOM, REV, LIQ from prices up to index j."""
    r = rets(px[max(0, j - 252):j + 1])
    m = m_ret[max(0, j - 252):j + 1]
    out: dict[str, float | None] = {}
    pairs = [(a, b) for a, b in zip(r, m) if a is not None and b is not None]
    if len(pairs) >= 120:
        mx = sum(b for _, b in pairs) / len(pairs)
        my = sum(a for a, _ in pairs) / len(pairs)
        vx = sum((b - mx) ** 2 for _, b in pairs)
        out["BETA"] = sum((a - my) * (b - mx) for a, b in pairs) / vx if vx > 0 else None
    r6 = [x for x in r[-126:] if x is not None]
    if len(r6) >= 60:
        mu = sum(r6) / len(r6)
        out["VOL"] = math.sqrt(sum((x - mu) ** 2 for x in r6) / (len(r6) - 1) * ANN)
    a, b = px_at(px, j - 252), px_at(px, j - 21)
    out["MOM"] = math.log(b / a) if a and b else None
    a, b = px_at(px, j - 21), px_at(px, j)
    out["REV"] = math.log(b / a) if a and b else None
    t3 = [x for x in tv[max(0, j - 62):j + 1] if x is not None and x > 0]
    out["LIQ"] = math.log(sum(t3) / len(t3)) if len(t3) >= 20 else None
    return out


def fund_descriptors(f: dict | None, p_now: float | None, p_j: float | None) -> dict:
    """VALUE, EY, DY carried back by price (per-share fundamentals held constant); PROFIT and GROWTH as they are."""
    out: dict[str, float | None] = {k: None for k in FUND_STYLES}
    if not f:
        return out
    ratio = (p_now / p_j) if p_now and p_j else None
    for k in ("VALUE", "EY", "DY"):
        v = f.get(k)
        out[k] = v * ratio if _finite(v) and ratio else None
    out["PROFIT"] = f.get("PROFIT") if _finite(f.get("PROFIT")) else None
    g = f.get("GROWTH")
    out["GROWTH"] = max(-1.0, min(3.0, g)) if _finite(g) else None
    return out


def pit_descriptors(pf: list | None, cap: float | None) -> dict:
    """VALUE = book / cap, EY = trailing-12-month income / cap, PROFIT = income / book (ROE), GROWTH = change of the
    12-month income over a year ÷ the book a year before — CVM figures received before the date (pf = [book, income,
    book a year before, income a year before], company level, R$; see pit_fundamentals) and the cap on that date. A
    price-to-book outside 0.005–1000 means mismatched units: nothing is used."""
    out: dict[str, float | None] = {"VALUE": None, "EY": None, "PROFIT": None, "GROWTH": None}
    if not pf or not cap or cap <= 0:
        return out
    book, ni, book1, ni1 = (list(pf) + [None] * 4)[:4]
    if _finite(book) and book > 0:
        if not 0.005 <= cap / book <= 1000:
            return out
        out["VALUE"] = book / cap
        out["PROFIT"] = ni / book if _finite(ni) else None
    if _finite(ni):
        out["EY"] = ni / cap
    if _finite(ni) and _finite(ni1) and _finite(book1) and book1 > 0:
        out["GROWTH"] = max(-1.0, min(3.0, (ni - ni1) / book1))
    return out


def dy_from_prices(adj: list[float | None], raw: list[float | None] | None, j: int) -> float | None:
    """Dividend yield of the last 12 months on date j from the prices alone: the dividend-adjusted close over the
    split-adjusted one, A(t) = Π (1 − D_k / P_k) over the ex-dates after t, so 1 − A(j − 252) / A(j) is the yield of the
    proceeds that went ex in (j − 252, j]."""
    if not raw:
        return None
    a0, r0, a1, r1 = px_at(adj, j - 252, 5), px_at(raw, j - 252, 5), px_at(adj, j, 5), px_at(raw, j, 5)
    if not (a0 and r0 and a1 and r1):
        return None
    dy = 1.0 - (a0 / r0) / (a1 / r1)
    return dy if -0.01 <= dy <= 0.6 else None


def rank_members(cands: list[str], tvs: dict[str, list], j: int, size: int) -> list[str]:
    """The `size` most traded of `cands` by mean daily traded value over the 63 sessions to j (data up to j only)."""
    def liq(t):
        v = [x for x in (tvs.get(t) or [])[max(0, j - 62):j + 1] if x]
        return sum(v) / len(v) if len(v) >= 20 else 0.0
    ranked = sorted(cands, key=lambda t: -liq(t))
    return [t for t in ranked[:size] if liq(t) > 0] or ranked[:size]


def weekly(px: list[float | None], j: int, weeks: int = 104) -> list[float | None]:
    """5-session returns ending at j, j−5, … (oldest first)."""
    out = []
    for w in range(weeks, 0, -1):
        e = j - 5 * (w - 1)
        out.append(kday(px, e, 5) if e - 5 >= 0 else None)
    return out


def fx_beta(px, ibov, usd, j) -> float:
    """Partial weekly beta to USD/BRL, controlling for the Ibovespa, shrunk toward 0."""
    y, a, b = weekly(px, j), weekly(ibov, j), weekly(usd, j)
    rows = [(p, q, r) for p, q, r in zip(y, a, b) if p is not None and q is not None and r is not None]
    if len(rows) < 40:
        return 0.0
    fit = ols([p for p, _, _ in rows], [[q for _, q, _ in rows], [r for _, _, r in rows]])
    return shrink(fit["b"][1], fit["se"][1], 0.0, FX_PRIOR_SD) if fit else 0.0


def foreign_beta(px, usd, spx, j) -> float:
    """Weekly beta of a foreign asset's local-currency return (BRL return net of USD/BRL) to the S&P 500, shrunk to 1."""
    y, u, s = weekly(px, j), weekly(usd, j), weekly(spx, j)
    rows = [((1 + p) / (1 + q) - 1, r) for p, q, r in zip(y, u, s) if p is not None and q is not None and r is not None]
    if len(rows) < 40:
        return 1.0
    fit = ols([p for p, _ in rows], [[r for _, r in rows]])
    return shrink(fit["b"][0], fit["se"][0], 1.0, SPX_PRIOR_SD) if fit else 1.0


# ---------------------------------------------------------------- the model

def factor_list(industries: list[tuple[str, str, str]]) -> list[dict]:
    out = [{"id": "MKT", "pt": "Mercado Brasil", "en": "Brazil equity market", "group": "MARKET"},
           {"id": "SPX", "pt": "Ações EUA (S&P 500)", "en": "US equities (S&P 500)", "group": "COUNTRY"},
           {"id": "USD", "pt": "Dólar (USD/BRL)", "en": "US dollar (USD/BRL)", "group": "CURRENCY"}]
    out += [{"id": f"IND:{i}", "pt": pt, "en": en, "group": "INDUSTRY"} for i, pt, en in industries]
    out += [{"id": s, "pt": pt, "en": en, "group": "STYLE"} for s, pt, en in STYLES]
    return out


def _refresh_points(n: int) -> list[int]:
    """Refresh indices (ascending): the last date and every REFRESH sessions before it, down to the first one at or before
    the first estimation day's start."""
    first = n - HIST - 1
    pts, j = [], n - 1
    while j >= WARM - 10:
        pts.append(j)
        if j <= first:
            break
        j -= REFRESH
    return sorted(pts)


def build(data: dict) -> dict:
    """The model from loaded data (pure; see load_data for the shape). Raises LookupError without enough data."""
    dates = data["dates"]
    n = len(dates)
    if n < HIST // 2 + WARM:
        raise LookupError("histórico curto demais para o modelo de risco / history too short for the risk model")
    ibov = align(data["bench"], dates, 3)
    usd = align(data["usd"], dates, 5)
    spx = align(data["spx"], dates, 5)
    m_ret, usd_ret, spx_ret = rets(ibov), rets(usd), rets(spx)
    caps_now, fund, sec = data["caps"], data["fund"], data["sector"]
    px = {t: align(c, dates, 0) for t, c in data["closes"].items()}
    raw_px = {t: align(c, dates, 0) for t, c in (data.get("raw") or {}).items()}
    tvs = {t: align(v, dates, 0) for t, v in data.get("traded", {}).items()}
    # candidates (coverage): every priced asset of the universe list; the estimation universe E is chosen among them
    # at each refresh (est_size: the N most traded then, point in time; without it, all of them)
    est = [t for t in data["universe"] if t in px and sum(1 for x in px[t][-HIST:] if x) >= 60]
    est_size = data.get("est_size")
    pitf = data.get("pit") or {}
    pit_caps = data.get("pit_caps") or {}
    core = rank_members(est, tvs, n - 1, est_size) if est_size else est     # today's E, for the coverage test
    pit_cov = sum(1 for t in core if pitf.get(t)) / max(1, len(core))
    fmode = "pit" if pitf and pit_cov >= PIT_MIN_COVERAGE else "carried"
    if len(est) < 30:
        raise LookupError(f"universo de estimação com {len(est)} ativos com preço (mín. 30) / estimation universe has {len(est)} priced assets (min 30)")
    # industries: B3 sectors with ≥ MIN_SECTOR members of E; the rest → Outros
    count: dict[str, int] = {}
    for t in est:
        count[sec.get(t, OTHER_SECTOR)[0]] = count.get(sec.get(t, OTHER_SECTOR)[0], 0) + 1
    names = {s[0]: s for s in (sec.get(t, OTHER_SECTOR) for t in est)}
    keep = sorted(i for i, c in count.items() if c >= MIN_SECTOR and i != OTHER_SECTOR[0])
    small = [i for i in count if i not in keep]
    industries = [names[i] for i in keep] + ([OTHER_SECTOR] if small else [])
    ind_of = {t: (sec.get(t, OTHER_SECTOR)[0] if sec.get(t, OTHER_SECTOR)[0] in keep else OTHER_SECTOR[0]) for t in est}
    factors = factor_list(industries)
    fids = [f["id"] for f in factors]
    K = len(fids)
    col = {f: i for i, f in enumerate(fids)}
    ind_ids = [f"IND:{i[0]}" for i in industries]

    def p_now(t):
        return px_at(px[t], n - 1, 10)

    def cap_at(t, j):
        """Today's cap moved back by the split-adjusted close when there is one (dividends do not shrink a past cap),
        else by the adjusted close; a name without today's cap (delisted) uses its point-in-time CVM cap."""
        pc = (pit_caps.get(t) or {}).get(dates[j])
        if pc and not caps_now.get(t):
            return pc
        r = raw_px.get(t)
        pn, pj = (px_at(r, n - 1, 10), px_at(r, j)) if r else (p_now(t), px_at(px[t], j))
        c = caps_now.get(t)
        return c * pj / pn if c and pn and pj else None

    # ---- exposures at each refresh point
    pts = _refresh_points(n)
    X_at: dict[int, dict[str, list[float]]] = {}
    E_at: dict[int, list[str]] = {}
    caps_at: dict[int, dict[str, float]] = {}
    stats_at: dict[int, dict] = {}
    raw_now: dict[str, dict] = {}
    for j in pts:
        raw: dict[str, dict] = {}
        caps: dict[str, float] = {}
        for t in est:
            if not px_at(px[t], j):
                continue
            d = price_descriptors(px[t], tvs.get(t, [None] * n), m_ret, j)
            c = cap_at(t, j)
            d["SIZE"] = math.log(c) if c and c > 0 else None
            if fmode == "pit":
                d.update(pit_descriptors((pitf.get(t) or {}).get(dates[j]), c))
            else:
                d.update(fund_descriptors(fund.get(t), p_now(t), px_at(px[t], j)))
            dy = dy_from_prices(px[t], raw_px.get(t), j)
            if dy is not None:
                d["DY"] = dy
            raw[t] = d
            if c:
                caps[t] = c
        priced = list(raw)
        members = rank_members(priced, tvs, j, est_size) if est_size else priced
        if len(members) < 30:
            continue
        # liquidity orthogonal to size (cross-sectional OLS on E)
        pairs = [(raw[t]["SIZE"], raw[t]["LIQ"]) for t in members if _finite(raw[t].get("SIZE")) and _finite(raw[t].get("LIQ"))]
        liq = [0.0, 0.0]
        if len(pairs) >= 10:
            mx = sum(a for a, _ in pairs) / len(pairs)
            my = sum(b for _, b in pairs) / len(pairs)
            vx = sum((a - mx) ** 2 for a, _ in pairs)
            bb = sum((a - mx) * (b - my) for a, b in pairs) / vx if vx > 0 else 0.0
            liq = [my - bb * mx, bb]
        for t in members:
            d = raw[t]
            if _finite(d.get("LIQ")) and _finite(d.get("SIZE")):
                d["LIQ"] = d["LIQ"] - liq[0] - liq[1] * d["SIZE"]
            elif _finite(d.get("LIQ")):
                d["LIQ"] = None
        for t in priced:                    # coverage names outside E: E's liquidity line
            if t in members:
                continue
            d = raw[t]
            d["LIQ"] = d["LIQ"] - liq[0] - liq[1] * d["SIZE"] if _finite(d.get("LIQ")) and _finite(d.get("SIZE")) else None
        z: dict[str, dict[str, float]] = {t: {} for t in priced}
        sts = {}
        for s in STYLE_IDS:                 # E's statistics, applied to every priced candidate
            zz, st = standardize({t: raw[t].get(s) for t in priced}, caps, members)
            sts[s] = st
            for t in priced:
                z[t][s] = zz[t]
        X = {}
        for t in priced:
            x = [0.0] * K
            x[col["MKT"]] = 1.0
            x[col["USD"]] = fx_beta(px[t], ibov, usd, j)
            x[col[f"IND:{ind_of[t]}"]] = 1.0
            for s in STYLE_IDS:
                x[col[s]] = z[t][s]
            X[t] = x
        X_at[j], E_at[j], caps_at[j], stats_at[j] = X, members, caps, {"styles": sts, "liq": liq}
        if j == n - 1:
            raw_now = raw
    if n - 1 not in X_at:
        raise LookupError("exposições de hoje indisponíveis / today's exposures unavailable")
    ref_pts = sorted(X_at)

    # ---- daily cross-sections
    est_cols = [col["MKT"]] + [col[i] for i in ind_ids] + [col[s] for s in STYLE_IDS]
    start = n - HIST
    fret: list[list[float]] = []
    fdates: list[str] = []
    lam = 0.5 ** (1 / HL_SPEC)
    spec_S: dict[str, float] = {}
    spec_W: dict[str, float] = {}
    spec_N: dict[str, int] = {}
    snaps_spec: dict[int, dict[str, list]] = {}
    snap_pts = set(ref_pts[-SNAPSHOTS:])
    cur_ref, Abase, design, vw = None, None, {}, {}
    cur_free, cur_ref_ind, cur_ratio = [], ind_ids[0], {}
    for t_i in range(start, n):
        rj = max(p for p in ref_pts if p <= t_i - 1) if any(p <= t_i - 1 for p in ref_pts) else None
        if rj is None:
            continue
        X, caps, E = X_at[rj], caps_at[rj], E_at[rj]
        if rj != cur_ref:
            cur_ref = rj
            # sector cap weights for the industry constraint: Σ c_s f_s = 0, reference = the largest sector
            csum: dict[str, float] = {}
            for t in E:
                csum[ind_of[t]] = csum.get(ind_of[t], 0.0) + (caps.get(t) or 0.0)
            tot = sum(csum.values()) or 1.0
            cw = {f"IND:{i}": csum.get(i, 0.0) / tot for i, _, _ in industries}
            ref = max(ind_ids, key=lambda i: cw[i])
            free = [i for i in ind_ids if i != ref]
            ratio = {i: (cw[i] / cw[ref] if cw[ref] > 0 else 0.0) for i in free}
            design, vw = {}, {}
            floor_cap = min(caps.values()) if caps else 1.0
            for t in E:
                x = X[t]
                row = [1.0] + [x[col[i]] - ratio[i] * x[col[ref]] for i in free] + [x[col[s]] for s in STYLE_IDS]
                design[t] = row
                vw[t] = math.sqrt(caps.get(t) or floor_cap)
            mean_w = sum(vw.values()) / len(vw)
            vw = {t: w / mean_w for t, w in vw.items()}
            p = 1 + len(free) + len(STYLE_IDS)
            Abase = la.zeros(p)
            for t, row in design.items():
                w = vw[t]
                for a in range(p):
                    ra = row[a] * w
                    if ra:
                        Aa = Abase[a]
                        for b in range(p):
                            Aa[b] += ra * row[b]
            cur_free, cur_ref_ind, cur_ratio = free, ref, ratio
        fx_t = usd_ret[t_i] or 0.0
        sp_t = spx_ret[t_i] or 0.0
        A = [r[:] for r in Abase]
        b = [0.0] * len(A)
        present = []
        for t, row in design.items():
            a0, a1 = px[t][t_i - 1], px[t][t_i]
            w = vw[t]
            if a0 and a1:
                y = a1 / a0 - 1 - X[t][col["USD"]] * fx_t
                present.append((t, y))
                for a in range(len(row)):
                    b[a] += row[a] * w * y
            else:
                for a in range(len(row)):
                    ra = row[a] * w
                    if ra:
                        for c in range(len(row)):
                            A[a][c] -= ra * row[c]
        if len(present) < 20:
            continue
        g = la.solve_spd(A, b, 1e-10)
        f = [0.0] * K
        f[col["MKT"]] = g[0]
        for k, i in enumerate(cur_free):
            f[col[i]] = g[1 + k]
        f[col[cur_ref_ind]] = -sum(cur_ratio[i] * f[col[i]] for i in cur_free)
        for k, s in enumerate(STYLE_IDS):
            f[col[s]] = g[1 + len(cur_free) + k]
        f[col["USD"]] = fx_t
        f[col["SPX"]] = sp_t
        fret.append(f)
        fdates.append(dates[t_i])
        for t, x in X.items():              # specific returns of every covered asset, E or not
            a0, a1 = px[t][t_i - 1], px[t][t_i]
            if not (a0 and a1):
                continue
            y = a1 / a0 - 1 - x[col["USD"]] * fx_t
            u = y - sum(x[k] * f[k] for k in est_cols)
            spec_S[t] = lam * spec_S.get(t, 0.0) + u * u
            spec_W[t] = lam * spec_W.get(t, 0.0) + 1.0
            spec_N[t] = spec_N.get(t, 0) + 1
        if t_i in snap_pts:
            snaps_spec[t_i] = {t: [spec_S[t] / spec_W[t] * ANN, spec_N[t]] for t in spec_S}
    if len(fret) < 120:
        raise LookupError("poucos dias de retornos de fatores / too few days of factor returns")
    snaps_spec[n - 1] = {t: [spec_S[t] / spec_W[t] * ANN, spec_N[t]] for t in spec_S}

    def finish_spec(raw_spec: dict[str, list]) -> dict[str, float]:
        by_ind: dict[str, list[float]] = {}
        for t, (v, cnt) in raw_spec.items():
            if cnt >= MIN_SPEC_OBS:
                by_ind.setdefault(ind_of.get(t, OTHER_SECTOR[0]), []).append(v)
        allv = [v for vs in by_ind.values() for v in vs]
        gmed = median(allv) or 0.09
        out = {}
        for t in est:
            v, cnt = raw_spec.get(t, [None, 0])
            med = median(by_ind.get(ind_of[t], [])) or gmed
            s2 = (1 - SPEC_SHRINK) * v + SPEC_SHRINK * med if v is not None and cnt >= MIN_SPEC_OBS else med * 1.5
            out[t] = max(SPEC_FLOOR, s2)
        return out

    # ---- factor covariance (now and at the snapshots)
    def cov_until(idx: int) -> list[list[float]]:
        rows = [r for r, d in zip(fret, fdates) if d <= dates[idx]]
        F = la.ewma_cov(rows, HL_COV)
        return [[v * ANN for v in row] for row in F]

    snaps = []
    for j in ref_pts[-SNAPSHOTS:]:
        if j < start:
            continue
        prel = {}
        for t in est:
            a, b = px_at(px[t], j), p_now(t)
            if a and b:
                prel[t] = a / b
        snaps.append({"date": dates[j], "cov": cov_until(j), "x": X_at[j],
                      "spec": finish_spec(snaps_spec.get(j, snaps_spec[n - 1])), "prel": prel})
    return {
        "id": MODEL_ID, "version": VERSION, "as_of": dates[-1], "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "factors": factors, "groups": {g: list(GROUPS[g]) for g in GROUP_ORDER},
        "dates": dates, "fdates": fdates, "fret": fret,
        "cov": cov_until(n - 1), "x": X_at[n - 1], "spec": finish_spec(snaps_spec[n - 1]),
        "snapshots": snaps,
        "refresh": [{"idx": j, "date": dates[j], "styles": stats_at[j]["styles"], "liq": stats_at[j]["liq"]} for j in ref_pts],
        "series": {"ibov": ibov, "usd": usd, "spx": spx},
        "industry_of": ind_of, "industries": [list(i) for i in industries], "sector": {t: list(sec.get(t, OTHER_SECTOR)) for t in est},
        "caps": {t: caps_now[t] for t in est if caps_now.get(t)},
        "last": {t: [dates[max(k for k in range(n) if px[t][k])], p_now(t)] for t in est if p_now(t)},
        "raw": {t: {k: (round(v, 6) if _finite(v) else None) for k, v in d.items()} for t, d in raw_now.items()},
        "universe": E_at[n - 1], "n_universe": len(E_at[n - 1]), "n_coverage": len(X_at[n - 1]),
        "fundamentals": {"mode": fmode, "coverage": round(pit_cov, 3)},
        "universe_mode": "pit" if est_size else "today", "n_candidates": len(est),
        "n_delisted": sum(1 for t in est if not p_now(t)),
        "sources": data.get("sources", {}), "notes": data.get("notes", []),
    }


# ---------------------------------------------------------------- assets outside E

def extend(model: dict, ticker: str, closes: dict[str, float], traded: dict[str, float] | None, kind: str,
           sector: tuple | list | None = None, cap: float | None = None, fund: dict | None = None,
           pitf: dict[str, list] | None = None, raw: dict[str, float] | None = None) -> dict | None:
    """Exposures (today and at each snapshot) and specific variance of an asset outside E, from its BRL closes and the
    model's factor returns. kind: "br_eq" (descriptor model), "br_other" (time-series betas to MKT and USD) or "foreign"
    (USD = 1, SPX = weekly beta). Fundamentals as the model's: pitf ({date: [book, income, book a year before, income a
    year before]}, see pit_fundamentals) when given, else `fund` carried back by price; DY from the split-adjusted
    closes `raw` when given, as in build. None without enough prices."""
    dates = model["dates"]
    n = len(dates)
    fids = [f["id"] for f in model["factors"]]
    col = {f: i for i, f in enumerate(fids)}
    K = len(fids)
    px = align(closes, dates, 0)
    if sum(1 for x in px[-HIST:] if x) < 60 or not px_at(px, n - 1, 10):
        return None
    tv = align(traded or {}, dates, 0)
    raw_al = align(raw, dates, 0) if raw else None
    ser = model["series"]
    ibov, usd, spx = ser["ibov"], ser["usd"], ser["spx"]
    m_ret = rets(ibov)
    idx = {d: i for i, d in enumerate(dates)}
    p_now = px_at(px, n - 1, 10)
    ind = None
    if sector and f"IND:{sector[0]}" in col:
        ind = f"IND:{sector[0]}"

    def x_at(j: int) -> list[float]:
        x = [0.0] * K
        if kind == "foreign":
            x[col["USD"]] = 1.0
            x[col["SPX"]] = foreign_beta(px, usd, spx, j)
            return x
        if kind == "br_other":
            return ts_x  # fixed time-series betas (computed below)
        ref = max((r for r in model["refresh"] if r["idx"] <= j), key=lambda r: r["idx"], default=model["refresh"][-1])
        d = price_descriptors(px, tv, m_ret, j)
        pj = px_at(px, j)
        if raw_al:
            rn, rj_ = px_at(raw_al, n - 1, 10), px_at(raw_al, j)
            c = cap * rj_ / rn if cap and rj_ and rn else None
        else:
            c = cap * pj / p_now if cap and pj and p_now else None
        d["SIZE"] = math.log(c) if c and c > 0 else None
        if pitf is not None:
            d.update(pit_descriptors(pitf.get(dates[j]), c))
        else:
            d.update(fund_descriptors(fund, p_now, pj))
        dy = dy_from_prices(px, raw_al, j)
        if dy is not None:
            d["DY"] = dy
        if _finite(d.get("LIQ")) and _finite(d.get("SIZE")):
            d["LIQ"] = d["LIQ"] - ref["liq"][0] - ref["liq"][1] * d["SIZE"]
        else:
            d["LIQ"] = None
        x[col["MKT"]] = 1.0
        x[col["USD"]] = fx_beta(px, ibov, usd, j)
        if ind:
            x[col[ind]] = 1.0
        for s in STYLE_IDS:
            x[col[s]] = apply_stats(d.get(s), ref["styles"].get(s, {}))
        return x

    # specific returns against the factor returns (exposures of the last snapshot ≤ the day)
    r = rets(px)
    pts = sorted({r_["idx"] for r_ in model["refresh"]})
    ts_x = [0.0] * K
    if kind == "br_other":
        ys, mk, ux = [], [], []
        for d, f in zip(model["fdates"], model["fret"]):
            i = idx[d]
            if r[i] is not None:
                ys.append(r[i])
                mk.append(f[col["MKT"]])
                ux.append(f[col["USD"]])
        fit = ols(ys, [mk, ux])
        if fit:
            ts_x[col["MKT"]] = shrink(fit["b"][0], fit["se"][0], 0.5, 0.5)
            ts_x[col["USD"]] = shrink(fit["b"][1], fit["se"][1], 0.0, FX_PRIOR_SD)
    cache: dict[int, list[float]] = {}
    lam = 0.5 ** (1 / HL_SPEC)
    S = W = 0.0
    cnt = 0
    snap_dates = {s["date"] for s in model["snapshots"]}
    spec_at: dict[str, float] = {}
    for d, f in zip(model["fdates"], model["fret"]):
        i = idx[d]
        rj = max((p for p in pts if p <= i - 1), default=None)
        if rj is None or r[i] is None:
            if d in snap_dates and W:
                spec_at[d] = S / W * ANN
            continue
        if rj not in cache:
            cache[rj] = x_at(rj)
        x = cache[rj]
        u = r[i] - sum(a * b for a, b in zip(x, f))
        S, W, cnt = lam * S + u * u, lam * W + 1.0, cnt + 1
        if d in snap_dates:
            spec_at[d] = S / W * ANN
    meds = [v for v in model["spec"].values()]
    gmed = median(meds) or 0.09
    finish = lambda v: max(SPEC_FLOOR, (1 - SPEC_SHRINK) * v + SPEC_SHRINK * gmed) if v is not None and cnt >= MIN_SPEC_OBS else gmed * 1.5
    x_now = x_at(n - 1)
    snaps = {}
    for s in model["snapshots"]:
        j = idx[s["date"]]
        if px_at(px, j):
            snaps[s["date"]] = {"x": cache.get(j) or x_at(j), "spec": finish(spec_at.get(s["date"])), "prel": px_at(px, j) / p_now}
    return {"ticker": ticker, "kind": kind, "x": x_now, "spec": finish(S / W * ANN if W else None), "n_obs": cnt,
            "snapshots": snaps}


# ---------------------------------------------------------------- risk algebra

def factor_exposure(weights: dict[str, float], X: dict[str, list[float]], K: int) -> list[float]:
    out = [0.0] * K
    for t, w in weights.items():
        x = X.get(t)
        if x is not None and w:
            for k in range(K):
                out[k] += w * x[k]
    return out


def variance(weights: dict[str, float], X: dict[str, list[float]], F: list[list[float]], spec: dict[str, float]) -> tuple[float, float]:
    """(factor variance, specific variance) of a weight vector."""
    x = factor_exposure(weights, X, len(F))
    return la.quad(x, F), sum(w * w * spec.get(t, 0.0) for t, w in weights.items())


def decompose(wp: dict[str, float], wb: dict[str, float], X: dict[str, list[float]], F: list[list[float]],
              spec: dict[str, float]) -> dict:
    """Active risk of wp vs wb: TE, factor / specific split, per-factor and per-asset contributions (variance shares
    that add up to 1), marginal contributions, total risks and the ex-ante beta."""
    K = len(F)
    names = sorted(set(wp) | set(wb))
    a = {t: wp.get(t, 0.0) - wb.get(t, 0.0) for t in names}
    xa = factor_exposure(a, X, K)
    xp, xb = factor_exposure(wp, X, K), factor_exposure(wb, X, K)
    Fxa = la.matvec(F, xa)
    fvar = la.dot(xa, Fxa)
    svar = sum(a[t] ** 2 * spec.get(t, 0.0) for t in names)
    te2 = fvar + svar
    te = math.sqrt(max(0.0, te2))
    by_factor = [xa[k] * Fxa[k] / te2 if te2 > 0 else 0.0 for k in range(K)]
    assets = {}
    for t in names:
        x = X.get(t, [0.0] * K)
        fpart = a[t] * la.dot(x, Fxa)
        spart = a[t] ** 2 * spec.get(t, 0.0)
        assets[t] = {"active": a[t], "port": wp.get(t, 0.0), "bench": wb.get(t, 0.0),
                     "ctev": (fpart + spart) / te2 if te2 > 0 else 0.0, "ctev_factor": fpart / te2 if te2 > 0 else 0.0,
                     "ctev_spec": spart / te2 if te2 > 0 else 0.0,
                     "mcte": (la.dot(x, Fxa) + a[t] * spec.get(t, 0.0)) / te if te > 0 else 0.0,
                     "spec_vol": math.sqrt(spec.get(t, 0.0))}
    pv = la.quad(xp, F) + sum(w * w * spec.get(t, 0.0) for t, w in wp.items())
    bv = la.quad(xb, F) + sum(w * w * spec.get(t, 0.0) for t, w in wb.items())
    cpb = la.quad(xp, F, xb) + sum(wp.get(t, 0.0) * wb.get(t, 0.0) * spec.get(t, 0.0) for t in names)
    return {"te": te, "factor_var": fvar, "spec_var": svar, "factor_share": fvar / te2 if te2 > 0 else 0.0,
            "spec_share": svar / te2 if te2 > 0 else 0.0, "by_factor": by_factor, "assets": assets,
            "x_active": xa, "x_port": xp, "x_bench": xb, "port_vol": math.sqrt(max(0.0, pv)), "bench_vol": math.sqrt(max(0.0, bv)),
            "beta": cpb / bv if bv > 0 else None, "corr": cpb / math.sqrt(pv * bv) if pv > 0 and bv > 0 else None}


# ================================================================ data

def _bars(t: str, raw: dict[str, float] | None = None) -> tuple[dict[str, float], dict[str, float]]:
    """(dividend-adjusted closes, traded value); `raw` receives the split-adjusted closes (no proceeds)."""
    from .app import h_prices   # lazy: app imports the route modules
    d = h_prices({}, t)
    closes, traded = {}, {}
    for b in d.get("bars") or []:
        c = b.get("adj_close") or b.get("close")
        if c:
            closes[b["date"]] = c
            if raw is not None and b.get("close") and b.get("adj_close"):
                raw[b["date"]] = b["close"]
            if b.get("volume") and b.get("close"):
                traded[b["date"]] = b["close"] * b["volume"]
    return closes, traded


def fetch_prices(tickers: list[str], workers: int = 6, raw: dict | None = None) -> tuple[dict, dict, dict]:
    """({ticker: adjusted closes}, {ticker: traded value}, {ticker: error}); `raw` receives {ticker: split-adjusted
    closes} when given."""
    def one(t):
        r: dict[str, float] = {}
        try:
            return t, (*_bars(t, r), r)
        except Exception as e:  # noqa: BLE001 — one asset without prices must not stop the model
            return t, e
    closes, traded, errors = {}, {}, {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for t, v in pool.map(one, tickers):
            if isinstance(v, Exception):
                errors[t] = str(v)
            elif v[0]:
                closes[t], traded[t] = v[0], v[1]
                if raw is not None and v[2]:
                    raw[t] = v[2]
            else:
                errors[t] = "sem preços / no prices"
    return closes, traded, errors


# ---------------------------------------------------------------- point in time (CVM, COTAHIST)

def _day_before(d: str, days: int = 1) -> str:
    return date.fromordinal(date.fromisoformat(d).toordinal() - days).isoformat()


def pit_fundamentals(book, tickers: list[str], days: list[str]) -> dict[str, dict[str, list]]:
    """{ticker: {day: [book, income, book a year before, income a year before]}}: company-level CVM figures (R$)
    received before each day (cutoff = day − 1; a year before = cutoff − 365), from a pitshares.Pit."""
    out: dict[str, dict[str, list]] = {}
    for t in tickers:
        cd = book.cd_of(t)
        if not cd:
            continue
        per = {}
        for d in days:
            cut, cut1 = _day_before(d), _day_before(d, 366)
            b, i = book.book_asof(cd, cut), book.ttm_asof(cd, cut)
            if not b and not i:
                continue
            b1, i1 = book.book_asof(cd, cut1), book.ttm_asof(cd, cut1)
            per[d] = [v["value"] if v else None for v in (b, i, b1, i1)]
        if per:
            out[t] = per
    return out


def pit_caps(book, series: dict[str, dict], tickers: list[str], days: list[str]) -> dict[str, dict[str, float]]:
    """{ticker: {day: market cap}} from CVM share counts received before the day × the raw COTAHIST closes of the
    company's classes (pitshares.Pit.signals, with its unit checks); for names without today's cap (delisted)."""
    from . import pitshares
    out: dict[str, dict[str, float]] = {}
    for t in tickers:
        cd = book.cd_of(t)
        if not cd:
            continue
        for d in days:
            c = pitshares.close_on(series[t], d)
            if not c:
                continue

            def price_of(x, d=d):
                s2 = series.get(x)
                c2 = pitshares.close_on(s2, d) if s2 else None
                return (c2[0], s2.get("events") or [], True) if c2 else None
            sig = book.signals(cd, _day_before(d), c[1], price_of)
            if sig and sig["mcap"] > 0:
                out.setdefault(t, {})[d] = sig["mcap"]
    return out


def delisted_series(listed: set[str], first: str, last: str) -> tuple[dict, dict, dict]:
    """Stocks that left the exchange inside [first, last] with imported COTAHIST bars: ({ticker: price index},
    {ticker: traded R$}, {ticker: pitshares series}). Only names whose 63-session mean traded value reached
    DELISTED_MIN_TRADED at some point (they could have been in E); price-only returns (no proceeds)."""
    from . import pitshares, store
    stale = _day_before(last, 10)
    rows = [r for r in pitshares.cotahist_tickers()
            if r["ticker"] not in listed and r["last"] and first <= r["last"] < stale and r["first"] <= last]
    src = pitshares.cotahist_source()
    closes, traded, series = {}, {}, {}
    for r in rows:
        t = r["ticker"]
        vol = store.rows("SELECT date, volume FROM price_bar WHERE ticker=? AND source=? AND date>=? ORDER BY date",
                         (t, src, first))
        tv = [float(x["volume"] or 0.0) for x in vol]
        best = max((sum(tv[i:i + 63]) / 63 for i in range(0, max(1, len(tv) - 62), 5)), default=0.0)
        if best < DELISTED_MIN_TRADED:
            continue
        s = pitshares.cotahist_series([t]).get(t)
        if not s:
            continue
        closes[t] = {d: v for d, v in zip(s["dates"], s["tr"]) if d >= first}
        traded[t] = {x["date"]: float(x["volume"]) for x in vol if x["volume"]}
        series[t] = s
    return closes, traded, series


def load_pit(universe: list[str], dates: list[str], closes: dict, traded: dict, raw: dict, caps: dict) -> dict:
    """Point-in-time inputs of build(): CVM data for the refresh dates (pitshares.ensure downloads the DFP/ITR/FRE/FCA
    zips once into the shared cache), the brapi candidate pool and COTAHIST names delisted in the window. Adds the
    pool's prices into closes / traded / raw. Raises when the CVM data cannot be loaded."""
    from . import pitshares, quantdata
    days = [dates[j] for j in _refresh_points(len(dates))]
    cvm_notes = pitshares.ensure(pitshares.years_for(days[0]))
    book = pitshares.pit()
    pitshares._brapi_names(book)
    pool_rows = quantdata.pit_pool(POOL_SIZE)
    pool = [r["ticker"] for r in pool_rows if r["ticker"] not in closes]
    c2, t2, _ = fetch_prices(pool, raw=raw)
    closes.update(c2)
    traded.update(t2)
    listed = set(closes) | {r["ticker"] for r in pool_rows}
    dc, dt, dser = delisted_series(listed, dates[0], dates[-1])
    closes.update(dc)
    traded.update(dt)
    cands = list(dict.fromkeys([t for t in universe if t in closes] + [t for t in pool if t in closes] + list(dc)))
    notes = [f"CVM: {x}" for x in cvm_notes[:5]]
    if not pitshares.cotahist_years():
        notes.append("sem COTAHIST importado: ações que saíram da bolsa no período ficam fora do universo (importe no "
                     "COTAHIST) / no COTAHIST imported: stocks delisted in the window are missing (import them in COTAHIST)")
    return {"universe": cands, "est_size": EST_SIZE, "pit": pit_fundamentals(book, cands, days),
            "pit_caps": pit_caps(book, dser, [t for t in dser if not caps.get(t)], days),
            "delisted": sorted(dc), "notes": notes}


TV_COLUMNS = ["name", "close", "market_cap_basic", "price_book_fq", "earnings_per_share_basic_ttm",
              "dividends_yield_current", "return_on_equity", "total_revenue_yoy_growth_ttm"]


def fundamentals(tickers: list[str], market: str = "brazil") -> tuple[dict[str, dict], dict[str, float], str | None]:
    """({ticker: {VALUE, EY, DY, PROFIT, GROWTH}}, {ticker: market cap}, error) from the TradingView screener."""
    from .sources import tradingview_scanner as tvs
    names = [t.replace(".US", "") for t in tickers]
    try:
        _, rows = tvs.scan(market, TV_COLUMNS, [{"left": "name", "operation": "in_range", "right": names}], "market_cap_basic",
                           True, len(names) + 20, usd=False)
    except Exception as e:  # noqa: BLE001
        return {}, {}, str(e)
    fund, caps = {}, {}
    suffix = ".US" if market == "america" else ""
    for r in rows:
        t = f"{r['name']}{suffix}"
        if t in fund:
            continue
        close = r.get("close")
        pb, eps = r.get("price_book_fq"), r.get("earnings_per_share_basic_ttm")
        dy, roe, g = r.get("dividends_yield_current"), r.get("return_on_equity"), r.get("total_revenue_yoy_growth_ttm")
        fund[t] = {"VALUE": 1 / pb if _finite(pb) and pb > 0 else None,
                   "EY": eps / close if _finite(eps) and _finite(close) and close > 0 else None,
                   "DY": dy / 100 if _finite(dy) else None, "PROFIT": roe / 100 if _finite(roe) else None,
                   "GROWTH": g / 100 if _finite(g) else None}
        if _finite(r.get("market_cap_basic")) and r["market_cap_basic"] > 0:
            caps[t] = float(r["market_cap_basic"])
    return fund, caps, None


def brapi_caps() -> dict[str, float]:
    try:
        from .sources import brapi_pro
        return {s["stock"].upper(): float(s["market_cap"]) for s in brapi_pro.quote_list()["stocks"]
                if s.get("stock") and _finite(s.get("market_cap")) and s["market_cap"] > 0}
    except Exception:  # noqa: BLE001
        return {}


def sectors(tickers: list[str]) -> dict[str, tuple[str, str, str]]:
    from . import sectorgroups
    try:
        g = sectorgroups.group_of(tickers)
    except Exception:  # noqa: BLE001
        g = {}
    out = {}
    for t in tickers:
        x = g.get(t)
        out[t] = (x["id"], x["pt"], x["en"]) if x and x.get("id") not in (None, "na") else OTHER_SECTOR
    return out


def _levels_usd() -> tuple[dict[str, float], str]:
    from . import fx
    s = fx.series("PTAX", "USD", 5)
    return {o["date"]: o["value"] for o in s["obs"] if o.get("value")}, "BCB PTAX"


def _levels_spx() -> tuple[dict[str, float], str]:
    from . import stats_api
    try:
        return stats_api.closes("^GSPC")[0], "brapi ^GSPC"
    except Exception:  # noqa: BLE001
        c, _ = _bars("SPY.US")
        return c, "SPY.US"


def load_data(pit: bool = True) -> dict:
    """Prices, fundamentals, sectors and observed factor levels for the candidates of E (network; cached by the price
    layer). pit: point-in-time universe and CVM fundamentals (load_pit); falls back to today's members with a note."""
    from . import members, stats_api
    universe: list[str] = []
    notes: list[str] = []
    for code in EST_INDEXES:
        try:
            for t in members.weights(code):
                if t not in universe:
                    universe.append(t)
        except Exception as e:  # noqa: BLE001
            notes.append(f"{code}: {e}")
    if len(universe) < 30:
        raise LookupError("carteiras teóricas da B3 indisponíveis / B3 theoretical portfolios unavailable: " + "; ".join(notes))
    bench, _ = stats_api.closes(BENCH_TICKER)
    dates = sorted(bench)[-(HIST + WARM + REFRESH):]
    raw: dict[str, dict[str, float]] = {}
    closes, traded, errors = fetch_prices(universe, raw=raw)
    caps_b = brapi_caps()
    extra: dict = {}
    if pit:
        try:
            extra = load_pit(universe, dates, closes, traded, raw, caps_b)
            notes += extra.pop("notes")
        except Exception as e:  # noqa: BLE001 — the model still builds on today's members
            extra = {}
            notes.append(f"dados da CVM indisponíveis: universo = membros de hoje (viés de sobrevivência) e fundamentos atuais "
                         f"levados ao passado / CVM data unavailable: today's members (survivorship bias) and current "
                         f"fundamentals carried back: {e}")
    cands = extra.get("universe") or [t for t in universe if t in closes]
    fund, caps_tv, ferr = fundamentals([t for t in cands if t not in extra.get("delisted", ())])
    if ferr:
        notes.append(f"fundamentos indisponíveis (estilos de valor, lucro, dividendos, ROE e crescimento neutros): {ferr}")
    caps = {**caps_b, **caps_tv}
    usd, usd_src = _levels_usd()
    spx, spx_src = _levels_spx()
    pit_on = bool(extra)
    return {"dates": dates, "bench": bench, "usd": usd, "spx": spx, "closes": closes, "traded": traded, "raw": raw,
            "universe": cands, "caps": {t: caps[t] for t in cands if t in caps},
            "fund": fund, "sector": sectors(cands), "errors": errors, "notes": notes,
            "est_size": extra.get("est_size"), "pit": extra.get("pit"), "pit_caps": extra.get("pit_caps"),
            "sources": {"prices": "brapi/COTAHIST (app.h_prices)" + (" + COTAHIST importado (saídas da bolsa)" if extra.get("delisted") else ""),
                        "fundamentals": ("CVM DFP/ITR (pitshares, ponto no tempo)" if pit_on else "") +
                                        (" · TradingView screener" if not ferr else ""),
                        "usd": usd_src, "spx": spx_src,
                        "universe": (f"{EST_SIZE} mais negociadas a cada revisão (ponto no tempo) entre membros do IBrX 100 ∪ "
                                     f"Ibovespa, {POOL_SIZE} mais negociadas da lista brapi e saídas no COTAHIST")
                                    if pit_on else "B3 (IBrX 100 ∪ Ibovespa de hoje)"}}


def model(force: bool = False) -> dict:
    """The cached model (rebuilt after CACHE_TTL or with force)."""
    from . import kvcache
    from .stats_api import closes
    last = max(closes(BENCH_TICKER)[0])
    key = f"riskmodel:{VERSION}:{last}"
    if force:
        from . import store
        store.kv_set(key, "")
    data, ingested, stale = kvcache.cached(key, CACHE_TTL, lambda: build(load_data()))
    return data


# ---------------------------------------------------------------- portfolio helpers

def classify_assets(tickers: list[str], currency: dict[str, str] | None = None) -> dict[str, dict]:
    """{ticker: {"kind": br_eq|br_other|foreign, "sector": (id, pt, en), "asset_class", "ccy"}} (exposure.classify)."""
    from . import markets
    from .exposure import classify
    sec = sectors(tickers)
    try:
        from . import sectorgroups
        groups = sectorgroups.group_of(tickers)
    except Exception:  # noqa: BLE001
        groups = {}
    out = {}
    for t in tickers:
        r = markets.route(t)
        c = classify(t, (currency or {}).get(t, "BRL"), groups.get(t) or {"id": "na"}, r.market if r else None)
        kind = "foreign" if c["ccy"] != "BRL" else ("br_eq" if c["asset_class"] == "br_eq" else "br_other")
        sector = sec[t]
        if kind == "foreign":
            if c["asset_class"] == "br_eq" and c["ccy"] == "USD":  # a bare foreign code held in USD ("AAPL"): not a B3 equity
                c = {**c, "asset_class": "us_eq"}
            if not sector or sector[0] == OTHER_SECTOR[0]:
                sector = FOREIGN_SECTOR
        out[t] = {"kind": kind, "sector": sector, **c}
    return out


def universe_view(m: dict, tickers: list[str], currency: dict[str, str] | None = None,
                  closes: dict[str, dict[str, float]] | None = None) -> dict:
    """Exposures and specific variances for `tickers`: E members from the model, the rest through extend() (prices
    fetched unless `closes` gives them in BRL). Returns {"X", "spec", "kind", "sector", "missing", "snapshots"}."""
    X, spec, meta, missing, last = {}, {}, {}, {}, {}
    snaps: dict[str, dict[str, dict]] = {s["date"]: {"x": {}, "spec": {}, "prel": {}} for s in m["snapshots"]}
    cls = classify_assets(tickers, currency)
    need = [t for t in tickers if t not in m["x"]]
    got_c, got_t, errs, got_raw = ({}, {}, {}, {})
    pitf: dict[str, dict] = {}
    pit_mode = (m.get("fundamentals") or {}).get("mode") == "pit"
    if need:
        if closes is not None:
            got_c = {t: closes[t] for t in need if closes.get(t)}
            missing_px = [t for t in need if t not in got_c]
            if missing_px:
                c2, t2, e2 = fetch_prices(missing_px, raw=got_raw)
                got_c.update(c2), got_t.update(t2), errs.update(e2)
        else:
            got_c, got_t, errs = fetch_prices(need, raw=got_raw)
        br = [t for t in need if cls[t]["kind"] == "br_eq"]
        fund, caps_tv, _ = fundamentals(br) if br else ({}, {}, None)
        caps = {**(brapi_caps() if br else {}), **caps_tv}
        if br and pit_mode:
            try:                            # the same CVM figures as E (already parsed by the model's build)
                from . import pitshares
                pitf = pit_fundamentals(pitshares.pit(), br, [r["date"] for r in m["refresh"]])
            except Exception:  # noqa: BLE001 — falls back to the carried screener values
                pitf = {}
    for t in tickers:
        meta[t] = {"kind": cls[t]["kind"], "sector": list(cls[t]["sector"]), "asset_class": cls[t]["asset_class"], "ccy": cls[t]["ccy"],
                   "in_model": t in m["x"]}
        if t in m["x"]:
            X[t], spec[t] = m["x"][t], m["spec"][t]
            if t in m.get("last", {}):
                last[t] = m["last"][t][1]
            for s in m["snapshots"]:
                if t in s["x"]:
                    snaps[s["date"]]["x"][t] = s["x"][t]
                    snaps[s["date"]]["spec"][t] = s["spec"][t]
                    if t in s.get("prel", {}):
                        snaps[s["date"]]["prel"][t] = s["prel"][t]
            continue
        c = got_c.get(t)
        if not c:
            missing[t] = errs.get(t, "sem preços / no prices")
            continue
        e = extend(m, t, c, got_t.get(t), cls[t]["kind"], cls[t]["sector"], caps.get(t), fund.get(t),
                   pitf.get(t) if t in pitf else None, got_raw.get(t))
        if not e:
            missing[t] = "histórico curto / short history"
            continue
        X[t], spec[t] = e["x"], e["spec"]
        last[t] = c[max(c)]
        for d, v in e["snapshots"].items():
            snaps[d]["x"][t] = v["x"]
            snaps[d]["spec"][t] = v["spec"]
            snaps[d]["prel"][t] = v["prel"]
    return {"X": X, "spec": spec, "meta": meta, "missing": missing, "snapshots": snaps, "last": last}
