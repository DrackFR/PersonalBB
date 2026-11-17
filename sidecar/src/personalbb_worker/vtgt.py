"""VTGT — volatility targeting and position sizing for the LEDGER portfolio or a typed list of securities.

Inputs: today's holdings (ledger.positions(), accounts summed, BRL and USD positions; USD converted at PTAX sell,
last fixing carried forward — the RISK convention) or a typed list "PETR4:30,VALE3,IVVB11" (weights in % of capital;
untyped entries share the rest equally; no weights at all = equal weights, 100% invested). Prices are the
dividend-adjusted closes of the CHART path (stats_api.closes); sizing uses the last close.

Per-asset volatility σ_i (annualised, × √252), the user's choice:
  - GARCH: the GARCH(1,1) σ of the next session (garch.py QMLE on the last 10 years of daily log returns, shared
    with RISK's conditional section through risk.garch_sigmas; a series too short for GARCH falls back to EWMA);
  - EWMA: RiskMetrics λ = 0.94 on zero-mean daily log returns, h_{t+1} = λ h_t + (1 − λ) r_t², seeded with the
    mean r² of the first 30 returns.
Correlation R: sample correlation of daily simple returns on the dates every asset traded inside ?window (default
1Y, at least 60 common returns). Portfolio covariance Σ = D R D with D = diag(σ_i) (conditional vols, sample
correlation), portfolio vol σ_p = √(w'Σw).

Suggested weights (long only), ?method=:
  - ivol: inverse volatility, w_i ∝ 1/σ_i;
  - rp: risk parity / equal risk contribution, w_i (Σw)_i equal for every i, solved by cyclical coordinate descent
    on ½ y'Σy − (1/n) Σ ln y_i (each coordinate has a closed-form positive root; convex, so it converges);
  - scale: the current weights (portfolio or typed) unchanged in shape.
The shape is then scaled by k so that σ_p = target (default 15% a.a.), subject to the caps: every weight ≤ ?max_w
(capped names are fixed at the cap and the rest is re-scaled to the target: a quadratic in the scale) and the
gross exposure Σw ≤ ?lev (default 1.0 = no leverage; when the cap binds, the vol ends below target and says so).
Quantities: value_i = w_i × capital (capital = invested market value of the portfolio, or ?capital, default R$100k
for a list), rounded DOWN to the lot: ?lot=auto (B3 shares and company units 100; FIIs, ETFs and BDRs 1; US
shares 1; crypto fractional), 100, 1 (B3 odd-lot market) or frac (no rounding). Cash residual = capital −
Σ qty × price (negative = financed when lev > 1). Risk contributions (Euler: w_i (Σw)_i / σ_p, adds up to σ_p) are
given before (current weights) and after (rounded quantities).

History (?bt=years, default 5; 0 = off): what realised vol a vol-targeted version of the chosen method would have had.
Monthly rebalancing at the last common session of each month; at each rebalance date only data up to that close is
used — σ_i from the same model (EWMA: its own recursion; GARCH: parameters re-fitted once a year on the trailing ≤ 10
years ending at the previous 31 Dec, then filtered forward — no parameter look-ahead), R from the trailing 252 common
returns; the weights then drift with prices until the next rebalance. Cash earns 0% and leverage costs nothing
(the comparison is about volatility, not carry). The base ("sem alvo") holds the same shape at 100% exposure (the
current weights as they are for ?method=scale). For ?method=scale the shape is today's weights held throughout — a
hindsight choice of holdings, stated in the notes. Turnover is one-way Σ|w_new − w_drifted| / 2 per rebalance.

Results that need GARCH fits cache them in the kv table (per ticker and fit cut-off).
"""

import hashlib
import json
import math
import re
from bisect import bisect_right
from datetime import date, timedelta
from operator import mul

from . import store
from .net import now_iso
from .risk import cov_matrix, euler

ANN = 252
LAMBDA = 0.94
EWMA_SEED = 30
TARGET_DEFAULT = 15.0
LIST_CAPITAL = 100_000.0
MAX_ASSETS = 25
CORR_MIN = 60
CORR_WINDOWS = {"6M": 182, "1Y": 365, "2Y": 730, "3Y": 1095}
BT_LOOKBACK = 252
BT_DEFAULT = 5
RV_WINDOW = 63
FIT_YEARS = 10
BAND = 0.20                  # "on target" month: realised vol within ±20% of the target
GFIT_CACHE = 1
METHODS = ("ivol", "rp", "scale")
MODELS = ("garch", "ewma")
LOTS = ("auto", "100", "1", "frac")
ENTRY_RX = re.compile(r"^([A-Z0-9^][A-Z0-9.\-^]{0,24})(?::(\d+(?:[.,]\d+)?))?$")


# ---------------------------------------------------------------- volatility

def log_returns(cs: list[float]) -> list[float]:
    return [math.log(b / a) for a, b in zip(cs, cs[1:])]


def ewma_next(rets: list[float], lam: float = LAMBDA, seed: int = EWMA_SEED) -> list[float]:
    """Next-session variance after each return (out[i] = h_{i+1|i}, decimal²), zero-mean RiskMetrics recursion."""
    if not rets:
        return []
    m = min(seed, len(rets))
    h = sum(r * r for r in rets[:m]) / m
    out = []
    for r in rets:
        h = lam * h + (1 - lam) * r * r
        out.append(h)
    return out


def _fit_cached(ticker: str, cutoff: str, window: list[float], fit_fn) -> dict:
    key = f"vtgt:gfit:v{GFIT_CACHE}:{ticker}:{cutoff}"
    sig = f"{len(window)}|{window[-1]:.10g}|{sum(window):.10g}"
    hit = store.kv_get(key)
    if hit:
        old = json.loads(hit)
        if old.get("sig") == sig:
            return old["p"]
    p = fit_fn(window)
    keep = {k: p[k] for k in ("mu", "omega", "alpha", "beta", "sample_var", "method")}
    store.kv_set(key, json.dumps({"sig": sig, "p": keep}))
    return keep


def garch_path(ticker: str, rdates: list[str], rets: list[float], since: str = "", fit_fn=None) -> dict[str, float]:
    """{date: σ_next daily} for return dates ≥ since; dates of year Y use parameters fitted on the trailing ≤ 10 years of
    returns up to 31 Dec of Y−1 (no look-ahead). Years without enough history are left out (caller falls back)."""
    from . import garch
    fit_fn = fit_fn or garch.fit
    out: dict[str, float] = {}
    years = sorted({d[:4] for d in rdates if d >= since})
    for y in years:
        cutoff = f"{int(y) - 1}-12-31"
        end = bisect_right(rdates, cutoff)
        start = max(0, end - FIT_YEARS * ANN)
        window = rets[start:end]
        if len(window) < garch.MIN_RETURNS:
            continue
        try:
            p = _fit_cached(ticker, cutoff, window, fit_fn)
        except ValueError:
            continue
        stop = bisect_right(rdates, f"{y}-12-31")
        h = p["sample_var"]
        mu, w, a, b = p["mu"], p["omega"], p["alpha"], p["beta"]
        for j in range(start, stop):
            e = rets[j] - mu
            h = w + a * e * e + b * h
            if j >= end and rdates[j] >= since:
                out[rdates[j]] = math.sqrt(h)
    return out


# ---------------------------------------------------------------- portfolio algebra

def corr_of(cols: list[list[float]]) -> list[list[float]]:
    cov = cov_matrix(cols)
    sd = [math.sqrt(max(cov[i][i], 0.0)) for i in range(len(cols))]
    return [[(cov[i][j] / (sd[i] * sd[j]) if sd[i] and sd[j] else (1.0 if i == j else 0.0)) for j in range(len(cols))]
            for i in range(len(cols))]


def cov_from(sig: list[float], R: list[list[float]]) -> list[list[float]]:
    return [[sig[i] * sig[j] * R[i][j] for j in range(len(sig))] for i in range(len(sig))]


def quad(a: list[float], cov: list[list[float]], b: list[float]) -> float:
    return sum(a[i] * sum(map(mul, cov[i], b)) for i in range(len(a)) if a[i])


def port_vol(w: list[float], cov: list[list[float]]) -> float:
    return math.sqrt(max(0.0, quad(w, cov, w)))


def inv_vol(sig: list[float]) -> list[float]:
    if any(s <= 0 for s in sig):
        raise ValueError("volatilidade nula: não há como ponderar pelo inverso / zero volatility: cannot weight by the inverse")
    x = [1 / s for s in sig]
    tot = sum(x)
    return [v / tot for v in x]


def erc(cov: list[list[float]], tol: float = 1e-10, max_iter: int = 2000) -> tuple[list[float], int]:
    """Equal-risk-contribution weights (sum 1) and the number of sweeps (cyclical coordinate descent)."""
    n = len(cov)
    if any(cov[i][i] <= 0 for i in range(n)):
        raise ValueError("volatilidade nula: paridade de risco indefinida / zero volatility: risk parity undefined")
    b = 1.0 / n
    y = [1 / math.sqrt(cov[i][i]) for i in range(n)]
    it = 0
    for it in range(1, max_iter + 1):
        for i in range(n):
            a = cov[i][i]
            c = sum(cov[i][j] * y[j] for j in range(n)) - a * y[i]
            y[i] = (-c + math.sqrt(c * c + 4 * a * b)) / (2 * a)
        rc = [y[i] * sum(map(mul, cov[i], y)) for i in range(n)]
        if max(rc) - min(rc) <= tol * max(rc):
            break
    tot = sum(y)
    return [v / tot for v in y], it


def target_weights(shape: list[float], cov: list[list[float]], target: float, max_w: float, lev: float) -> tuple[list[float], dict]:
    """Scale a non-negative shape so σ_p = target with every weight ≤ max_w and Σw ≤ lev (all decimals, annual)."""
    n = len(shape)
    tot = sum(shape)
    if tot <= 0:
        raise ValueError("pesos nulos / zero weights")
    s = [x / tot for x in shape]
    fixed: set[int] = set()
    T2 = target * target
    info = {"lev_bound": False, "capped": [], "below_target": False}
    while True:
        wf = [max_w if i in fixed else 0.0 for i in range(n)]
        sf = [0.0 if i in fixed else s[i] for i in range(n)]
        a, bq, f = quad(sf, cov, sf), quad(sf, cov, wf), quad(wf, cov, wf)
        if f >= T2 and fixed:
            # the capped names alone already reach the target: scale them down uniformly, the rest stays out
            k = target / math.sqrt(f) if f > 0 else 0.0
            w = [x * k for x in wf]
            break
        if a <= 0:
            c = 0.0
        else:
            c = (-bq + math.sqrt(max(0.0, bq * bq - a * (f - T2)))) / a
        room = lev - sum(wf)
        ssum = sum(sf)
        if ssum > 0 and c * ssum > room + 1e-12:
            c = max(0.0, room / ssum)
            info["lev_bound"] = True
        w = [wf[i] + c * sf[i] for i in range(n)]
        new = [i for i in range(n) if i not in fixed and w[i] > max_w + 1e-12]
        if not new:
            break
        fixed.update(new)
        info["lev_bound"] = False
        if len(fixed) == n:
            w = [max_w] * n
            f = quad(w, cov, w)
            if f > T2:
                w = [x * target / math.sqrt(f) for x in w]
            elif sum(w) > lev:
                w = [x * lev / sum(w) for x in w]
            break
    info["capped"] = sorted(i for i in range(n) if max_w < 1 and w[i] >= max_w - 1e-9)
    vol = port_vol(w, cov)
    info["below_target"] = vol < target * (1 - 1e-6)
    info["vol"] = vol
    return w, info


def contributions(w: list[float], cov: list[list[float]]) -> tuple[float, list[float | None]]:
    """σ_p and each asset's share of it (Euler components / σ_p, add up to 1)."""
    sigma, _, comp = euler(w, cov)
    return sigma, [c / sigma if sigma else None for c in comp]


def div_ratio(w: list[float], sig: list[float], cov: list[list[float]]) -> float | None:
    sp = port_vol(w, cov)
    return sum(a * b for a, b in zip(w, sig)) / sp if sp else None


def round_lots(w: list[float], capital: float, prices: list[float], lots: list[int]) -> list[float]:
    """Quantities for weights w of capital, rounded down to each lot (0 = fractional, 6 decimals)."""
    out = []
    for wi, p, lot in zip(w, prices, lots):
        raw = wi * capital / p if p > 0 else 0.0
        out.append(math.floor(raw / lot + 1e-9) * lot if lot else math.floor(raw * 1e6) / 1e6)
    return out


def shape_for(method: str, sig: list[float], cov: list[list[float]], w0: list[float]) -> list[float]:
    if method == "ivol":
        return inv_vol(sig)
    if method == "rp":
        return erc(cov)[0]
    if sum(w0) <= 0:
        raise ValueError("sem pesos atuais para escalar / no current weights to scale")
    return list(w0)


# ---------------------------------------------------------------- back-test

def _month_ends(dates: list[str]) -> list[int]:
    return [i for i in range(len(dates)) if i + 1 == len(dates) or dates[i + 1][:7] != dates[i][:7]]


def _stats(rets: list[float], dates: list[str], target: float | None) -> dict:
    n = len(rets)
    eq, peak, mdd = 1.0, 1.0, 0.0
    for r in rets:
        eq *= 1 + r
        peak = max(peak, eq)
        mdd = min(mdd, eq / peak - 1)
    mu = sum(rets) / n if n else 0.0
    sd = math.sqrt(sum((r - mu) ** 2 for r in rets) / (n - 1)) if n > 1 else 0.0
    months: dict[str, list[float]] = {}
    for d, r in zip(dates, rets):
        months.setdefault(d[:7], []).append(r)
    mrv = {}
    for m, xs in months.items():
        if len(xs) >= 10:
            mm = sum(xs) / len(xs)
            mrv[m] = math.sqrt(sum((x - mm) ** 2 for x in xs) / (len(xs) - 1) * ANN)
    out = {"vol": sd * math.sqrt(ANN), "cagr": eq ** (ANN / n) - 1 if n and eq > 0 else None, "total": eq - 1,
           "max_dd": mdd, "ret_vol": (mu * ANN) / (sd * math.sqrt(ANN)) if sd else None, "n": n, "monthly": mrv}
    if target and mrv:
        xs = list(mrv.values())
        out["mad_pp"] = sum(abs(x - target) for x in xs) / len(xs) * 100
        out["on_target"] = sum(1 for x in xs if abs(x - target) <= BAND * target) / len(xs)
    return out


def _rolling_vol(rets: list[float], window: int = RV_WINDOW) -> list[float | None]:
    out: list[float | None] = []
    s = s2 = 0.0
    for i, r in enumerate(rets):
        s += r
        s2 += r * r
        if i >= window:
            o = rets[i - window]
            s -= o
            s2 -= o * o
        if i >= window - 1:
            out.append(math.sqrt(max(0.0, (s2 - s * s / window) / (window - 1)) * ANN))
        else:
            out.append(None)
    return out


def backtest(dates: list[str], cols: list[list[float]], sig_at: list[dict[str, float]], method: str, w0: list[float],
             target: float, max_w: float, lev: float, since: str) -> dict:
    """Monthly-rebalanced vol-targeted portfolio vs the unscaled shape. dates[t] / cols[i][t]: aligned simple returns;
    sig_at[i][date]: σ_next (daily decimal) known at that close."""
    n = len(cols)
    ends = [k for k in _month_ends(dates) if k >= BT_LOOKBACK - 1 and dates[k] >= since and k + 1 < len(dates)]
    if not ends:
        raise ValueError(f"histórico comum curto para o back-test: {len(dates)} retornos (mínimo {BT_LOOKBACK} + 1 mês) / common history too short for the back-test: {len(dates)} returns (minimum {BT_LOOKBACK} + 1 month)")
    k0 = ends[0]
    reb = set(ends)
    v_vt = v_base = None
    cash_vt = cash_base = 0.0
    r_vt, r_base, out_dates, expo, turns, missing = [], [], [], [], [], set()
    for t in range(k0, len(dates)):
        if t > k0 and v_vt is not None:
            nav0 = sum(v_vt) + cash_vt
            nb0 = sum(v_base) + cash_base
            v_vt = [x * (1 + cols[i][t]) for i, x in enumerate(v_vt)]
            v_base = [x * (1 + cols[i][t]) for i, x in enumerate(v_base)]
            r_vt.append((sum(v_vt) + cash_vt) / nav0 - 1)
            r_base.append((sum(v_base) + cash_base) / nb0 - 1)
            out_dates.append(dates[t])
        if t in reb:
            d = dates[t]
            sig = []
            for i in range(n):
                s = sig_at[i].get(d)
                if s is None:
                    missing.add(i)
                    s = 0.0
                sig.append(s * math.sqrt(ANN))
            if any(s <= 0 for s in sig):
                continue  # keep the previous weights until every σ is known (only at the very start)
            R = corr_of([c[t - BT_LOOKBACK + 1:t + 1] for c in cols])
            cov = cov_from(sig, R)
            shape = shape_for(method, sig, cov, w0)
            w, info = target_weights(shape, cov, target, max_w, lev)
            base = list(w0) if method == "scale" else [x / sum(shape) for x in shape]
            nav = (sum(v_vt) + cash_vt) if v_vt is not None else 1.0
            nb = (sum(v_base) + cash_base) if v_base is not None else 1.0
            if v_vt is not None:
                turns.append(sum(abs(wi - x / nav) for wi, x in zip(w, v_vt)) / 2)
            v_vt = [wi * nav for wi in w]
            cash_vt = nav - sum(v_vt)
            v_base = [wi * nb for wi in base]
            cash_base = nb - sum(v_base)
            expo.append([d, round(sum(w), 4), round(info["vol"] * 100, 3)])
    if v_vt is None or not r_vt:
        raise ValueError("back-test sem rebalanceamentos válidos / back-test with no valid rebalances")
    eq_vt, eq_b, a, b = [], [], 1.0, 1.0
    for x, y in zip(r_vt, r_base):
        a *= 1 + x
        b *= 1 + y
        eq_vt.append(round(a, 6))
        eq_b.append(round(b, 6))
    s_vt, s_b = _stats(r_vt, out_dates, target), _stats(r_base, out_dates, target)
    months = [{"month": m, "rv_vt": s_vt["monthly"].get(m), "rv_base": s_b["monthly"].get(m)} for m in sorted(s_vt["monthly"])]
    ex_by_month = {e[0][:7]: e[1] for e in expo}
    for m in months:
        prev = [k for k in ex_by_month if k < m["month"]]
        m["exposure"] = ex_by_month[max(prev)] if prev else None
    for s in (s_vt, s_b):
        s.pop("monthly")
    rv_vt, rv_b = _rolling_vol(r_vt), _rolling_vol(r_base)
    return {"start": dates[k0], "end": out_dates[-1], "rebalances": len(expo), "dates": out_dates,
            "eq_vt": eq_vt, "eq_base": eq_b,
            "rv_vt": [None if x is None else round(x * 100, 3) for x in rv_vt],
            "rv_base": [None if x is None else round(x * 100, 3) for x in rv_b],
            "exposure": expo, "months": months, "rv_window": RV_WINDOW,
            "turnover": sum(turns) / len(turns) if turns else None,
            "mean_exposure": sum(e[1] for e in expo) / len(expo),
            "stats": {"vt": s_vt, "base": s_b}, "sigma_fallback": sorted(missing)}


# ---------------------------------------------------------------- inputs

def parse_entries(raw: str | None) -> list[tuple[str, float | None]]:
    """'PETR4:30, VALE3 ivvb11:10' -> [('PETR4', 30.0), ('VALE3', None), ('IVVB11', 10.0)] (unique, in order)."""
    out: list[tuple[str, float | None]] = []
    seen = set()
    for tok in re.split(r"[\s,;]+", (raw or "").upper()):
        if not tok:
            continue
        m = ENTRY_RX.match(tok)
        if not m:
            raise ValueError(f"entrada inválida: {tok} (use TICKER ou TICKER:peso%) / invalid entry: {tok} (use TICKER or TICKER:weight%)")
        t, wv = m.group(1), m.group(2)
        if t in seen:
            continue
        seen.add(t)
        out.append((t, float(wv.replace(",", ".")) if wv else None))
    if len(out) > MAX_ASSETS:
        raise ValueError(f"no máximo {MAX_ASSETS} ativos / at most {MAX_ASSETS} assets")
    return out


def typed_weights(entries: list[tuple[str, float | None]]) -> list[float]:
    """Weights (fractions of capital) from typed %: missing ones share what is left; none typed = equal weights."""
    given = [w for _, w in entries if w is not None]
    if not given:
        return [1 / len(entries)] * len(entries)
    rest = 100 - sum(given)
    k = sum(1 for _, w in entries if w is None)
    if k and rest <= 0:
        raise ValueError("pesos digitados somam 100% ou mais: não sobra peso para os ativos sem peso / typed weights add up to 100% or more: no weight left for the unweighted assets")
    return [(w if w is not None else rest / k) / 100 for _, w in entries]


def lot_for(ticker: str, market: str | None, mode: str, group: str | None) -> int:
    """Lot size: 0 = fractional."""
    if mode == "frac":
        return 0
    if market == "CRYPTO":
        return 0
    if market is not None:      # US shares (and anything else routed): whole units
        return 1
    if mode == "1":
        return 1
    if mode == "100":
        return 100
    from .pitshares import kind_of_ticker
    kind = kind_of_ticker(ticker)
    if kind in ("ON", "PN"):
        return 100
    if kind == "UNIT":
        return 1 if group in ("fii", "fund", "bdr") else 100
    return 1                    # BDRs (…32-35) and other B3 codes


def _num(q, key, default, lo, hi) -> float:
    raw = (q.get(key) or "").strip().replace(",", ".").rstrip("%")
    if not raw:
        return default
    try:
        x = float(raw)
    except ValueError:
        raise ValueError(f"{key}: número inválido / {key}: invalid number") from None
    if not lo <= x <= hi:
        raise ValueError(f"{key} entre {lo:g} e {hi:g} / {key} between {lo:g} and {hi:g}")
    return x


def _choice(q, key, options, default) -> str:
    v = (q.get(key) or default).strip().lower()
    if v not in options:
        raise ValueError(f"{key} ∈ {list(options)}")
    return v


def _portfolio() -> tuple[list[dict], list[str]]:
    from . import ledger
    agg: dict[tuple, float] = {}
    for p in ledger.positions()["positions"]:
        k = (p["ticker"], (p.get("currency") or "BRL").upper())
        agg[k] = agg.get(k, 0.0) + p["qty"]
    held = [{"ticker": t, "currency": c, "qty": q} for (t, c), q in agg.items() if q > 1e-9]
    excluded = sorted(h["ticker"] for h in held if h["currency"] not in ("BRL", "USD"))
    return sorted((h for h in held if h["currency"] in ("BRL", "USD")), key=lambda h: h["ticker"]), excluded


def _to_brl(closes: dict[str, dict[str, float]], usd: list[str], errors: dict[str, str]) -> str | None:
    if not usd:
        return None
    from . import fx
    from .performance import carry_forward
    try:
        first = min(min(closes[t]) for t in usd)
        years = min(20, max(1, date.today().year - int(first[:4]) + 1))
        ptax = carry_forward({o["date"]: o["value"] for o in fx.series("PTAX", "USD", years)["obs"] if o["value"]})
        for t in usd:
            closes[t] = {d: c * r for d, c in closes[t].items() if (r := ptax(date.fromisoformat(d)))}
        return "USD convertido pela PTAX de venda (fechamento)"
    except Exception as e:  # noqa: BLE001 — USD names drop out, the rest still sizes
        for t in usd:
            errors[t] = f"sem PTAX para converter: {e}"
            closes.pop(t, None)
        return None


# ---------------------------------------------------------------- analysis (pure but for the GARCH fits)

def analyse(assets: list[dict], closes: dict[str, dict[str, float]], *, target: float, model: str, method: str,
            max_w: float, lev: float, capital: float, window_days: int, bt_years: int, sigma_fn=None, path_fn=None,
            today: date | None = None) -> dict:
    """assets: [{ticker, w0, qty_now|None, lot, currency, price_native}] already priced in `closes` (BRL)."""
    today = today or date.today()
    tick = [a["ticker"] for a in assets]
    notes: list[str] = []
    # per-asset σ now
    sig, sig_model, fallback = [], [], []
    for a in assets:
        c = closes[a["ticker"]]
        ds = sorted(d for d, v in c.items() if v and v > 0)
        cut = (date.fromisoformat(ds[-1]) - timedelta(days=round(365.25 * FIT_YEARS))).isoformat()
        cs = [c[d] for d in ds if d >= cut]
        s = None
        if model == "garch":
            try:
                s = (sigma_fn or _garch_now)(a["ticker"], c)
                sig_model.append("garch")
            except (ValueError, LookupError) as e:
                fallback.append({"ticker": a["ticker"], "reason": str(e)})
        if s is None:
            r = log_returns(cs)
            if len(r) < 20:
                raise ValueError(f"{a['ticker']}: histórico curto ({len(r)} retornos) / {a['ticker']}: short history ({len(r)} returns)")
            s = math.sqrt(ewma_next(r)[-1])
            sig_model.append("ewma")
        sig.append(s * math.sqrt(ANN))
    # correlation on the common dates of the window
    since = (today - timedelta(days=window_days)).isoformat()
    common = sorted(set.intersection(*[{d for d, v in closes[t].items() if v and d >= since} for t in tick]))
    if len(common) - 1 < CORR_MIN:
        raise ValueError(f"poucos pregões em comum na janela: {max(len(common) - 1, 0)} (mínimo {CORR_MIN}) / too few common trading days in the window: {max(len(common) - 1, 0)} (minimum {CORR_MIN})")
    cols = [[closes[t][b] / closes[t][a] - 1 for a, b in zip(common, common[1:])] for t in tick]
    R = corr_of(cols) if len(tick) > 1 else [[1.0]]
    cov = cov_from(sig, R)
    prices = [closes[t][max(closes[t])] for t in tick]
    w0 = [a["w0"] for a in assets]
    lots = [a["lot"] for a in assets]
    # suggestions for every method (the chosen one drives quantities and the back-test)
    methods = {}
    for m in METHODS:
        try:
            shp = shape_for(m, sig, cov, w0)
            w, info = target_weights(shp, cov, target, max_w, lev)
            methods[m] = {"weights": w, "info": info, "shape": shp}
        except ValueError as e:
            methods[m] = {"error": str(e)}
    if "error" in methods[method]:
        raise ValueError(methods[method]["error"])
    w_t = methods[method]["weights"]
    info = methods[method]["info"]
    qty = round_lots(w_t, capital, prices, lots)
    value = [q * p for q, p in zip(qty, prices)]
    w_f = [v / capital for v in value]
    vol0, rc0 = contributions(w0, cov)
    vol_t = port_vol(w_t, cov)
    vol_f, rcf = contributions(w_f, cov)
    rows = []
    for i, a in enumerate(assets):
        rows.append({"ticker": a["ticker"], "currency": a["currency"], "price": prices[i], "price_native": a.get("price_native"),
                     "last_date": max(closes[a["ticker"]]), "sigma": sig[i] * 100, "sigma_model": sig_model[i],
                     "w_now": w0[i], "qty_now": a.get("qty_now"), "value_now": w0[i] * capital,
                     "w_target": w_t[i], "w_final": w_f[i], "qty": qty[i], "value": value[i], "lot": lots[i],
                     "dqty": (qty[i] - a["qty_now"]) if a.get("qty_now") is not None else None,
                     "rc_before": rc0[i], "rc_after": rcf[i], "capped": i in info["capped"] and max_w < 1})
    invested = sum(value)
    if info["lev_bound"]:
        notes.append(f"limite de alavancagem {lev:g}× atingido: vol sugerida {vol_t * 100:.1f}% abaixo do alvo")
    elif info["below_target"]:
        notes.append(f"limite de peso por ativo: vol sugerida {vol_t * 100:.1f}% abaixo do alvo")
    if any(l == 100 for l in lots):
        notes.append("lote padrão B3 de 100 ações (FIIs, ETFs e BDRs: lote 1); arredondado para baixo — use LOT1 "
                     "(fracionário) ou FRAC para chegar mais perto dos pesos")
    if fallback:
        notes.append("EWMA no lugar do GARCH para: " + ", ".join(f["ticker"] for f in fallback))
    comparison = {}
    for m, x in methods.items():
        if "error" in x:
            comparison[m] = {"error": x["error"]}
        else:
            comparison[m] = {"exposure": sum(x["weights"]), "vol": x["info"]["vol"] * 100,
                             "max_weight": max(x["weights"]), "div_ratio": div_ratio(x["weights"], sig, cov),
                             "lev_bound": x["info"]["lev_bound"], "below_target": x["info"]["below_target"]}
    out = {"assets": rows, "as_of": max(r["last_date"] for r in rows),
           "portfolio": {"vol_before": vol0 * 100, "vol_target_weights": vol_t * 100, "vol_after": vol_f * 100,
                         "exposure_before": sum(w0), "exposure_target": sum(w_t), "exposure_after": sum(w_f),
                         "invested_after": invested, "cash_residual": capital - invested,
                         "div_before": div_ratio(w0, sig, cov), "div_after": div_ratio(w_f, sig, cov) if invested else None,
                         "lev_bound": info["lev_bound"], "below_target": info["below_target"],
                         "scale_factor": (sum(w_t) / sum(methods[method]["shape"])) if method == "scale" else None},
           "comparison": comparison,
           "corr": {"tickers": tick, "matrix": [[round(x, 4) for x in r] for r in R], "n": len(common) - 1,
                    "since": common[1], "until": common[-1]},
           "fallback": fallback, "notes": notes}
    if method == "rp":
        out["rp_sweeps"] = erc(cov)[1]
    if bt_years:
        try:
            out["backtest"] = _run_backtest(assets, closes, model, method, w0, target, max_w, lev, bt_years, today, path_fn)
            if method == "scale":
                out["backtest"]["note"] = "SCALE: pesos de hoje mantidos em todo o histórico (escolha de ativos com hindsight)"
        except ValueError as e:
            out["backtest"] = {"error": str(e)}
    return out


def _garch_now(ticker: str, closes: dict[str, float]) -> float:
    from .risk import garch_sigmas
    return garch_sigmas(ticker, closes)["next"]


def _run_backtest(assets, closes, model, method, w0, target, max_w, lev, years, today, path_fn) -> dict:
    tick = [a["ticker"] for a in assets]
    common = sorted(set.intersection(*[{d for d, v in closes[t].items() if v and v > 0} for t in tick]))
    since = (today - timedelta(days=round(365.25 * years))).isoformat()
    # trailing correlation window before the first rebalance: start the aligned series BT_LOOKBACK sessions earlier
    first = bisect_right(common, since)
    common = common[max(0, first - BT_LOOKBACK - 1):]
    dates = common[1:]
    cols = [[closes[t][b] / closes[t][a] - 1 for a, b in zip(common, common[1:])] for t in tick]
    sig_at, garch_from = [], {}
    for t in tick:
        ds = sorted(d for d, v in closes[t].items() if v and v > 0)
        cs = [closes[t][d] for d in ds]
        rets, rd = log_returns(cs), ds[1:]
        ew = {d: math.sqrt(h) for d, h in zip(rd, ewma_next(rets))}
        if model == "garch":
            g = (path_fn or garch_path)(t, rd, rets, since=since)
            ew = ew | g             # dates GARCH cannot cover (short history before them) keep the EWMA σ
            garch_from[t] = min(g) if g else None
        sig_at.append(ew)
    bt = backtest(dates, cols, sig_at, method, w0, target, max_w, lev, since)
    bt["model"] = model
    if model == "garch":
        late = [t for t, d in garch_from.items() if d is None or d > bt["start"]]
        bt["garch_from"] = garch_from
        if late:
            bt["note_garch"] = "EWMA até haver 120 retornos antes de 31/dez para o ajuste anual do GARCH: " + ", ".join(late)
    bt["years"] = years
    return bt


# ---------------------------------------------------------------- handler

def h_vtgt(q):
    """VTGT vol targeting: weights and lot-rounded quantities that hit a target annual vol (GARCH or EWMA σ,
    correlation-aware), risk contributions before/after and a monthly-rebalanced no-look-ahead history.

    GET /api/vtgt?tickers=PETR4:30,VALE3&target=15&model=garch|ewma&method=ivol|rp|scale&max_w=100&lev=1&lot=auto
    &capital=&window=1Y&bt=5  — no tickers: the LEDGER portfolio."""
    from . import markets
    from .pairs import load_series
    target = _num(q, "target", TARGET_DEFAULT, 1, 100)
    model = _choice(q, "model", MODELS, "garch")
    method = _choice(q, "method", METHODS, "ivol")
    max_w = _num(q, "max_w", 100, 1, 100) / 100
    lev = _num(q, "lev", 1, 0.1, 5)
    lot_mode = _choice(q, "lot", LOTS, "auto")
    window = (q.get("window") or "1Y").upper()
    if window not in CORR_WINDOWS:
        raise ValueError(f"window ∈ {list(CORR_WINDOWS)}")
    bt_years = int(_num(q, "bt", BT_DEFAULT, 0, 15))
    entries = parse_entries(q.get("tickers"))
    errors: dict[str, str] = {}
    excluded: list[str] = []
    if entries:
        mode = "list"
        held = []
        for (t, _), w in zip(entries, typed_weights(entries)):
            r = markets.route(t)
            if r is not None and r.market not in ("US", "CRYPTO"):
                raise ValueError(f"{t}: só ações/FIIs/ETFs da B3, ações dos EUA (.US) e cripto / {t}: only B3 stocks/REITs/ETFs, US stocks (.US) and crypto")
            held.append({"ticker": r.id if r else t, "currency": "USD" if r else "BRL", "w_typed": w, "qty": None,
                         "market": r.market if r else None})
    else:
        mode = "portfolio"
        held, excluded = _portfolio()
        if not held:
            return {"empty": True, "mode": mode, "excluded": excluded}
        for h in held:
            r = markets.route(h["ticker"])
            h["market"] = r.market if r else None
    tickers = [h["ticker"] for h in held]
    closes, errs, sources = load_series(tickers)
    errors.update(errs)
    native_last = {t: c[max(c)] for t, c in closes.items() if c}
    fx_note = _to_brl(closes, [h["ticker"] for h in held if h["currency"] == "USD" and h["ticker"] in closes], errors)
    held = [h for h in held if closes.get(h["ticker"])]
    if not held:
        pt = "; ".join(f"{k}: {str(v).split(' / ', 1)[0]}" for k, v in errors.items())
        en = "; ".join(f"{k}: {str(v).split(' / ', 1)[-1]}" for k, v in errors.items())
        raise LookupError(f"nenhum ativo com preços: {pt} / no asset with prices: {en}")
    groups: dict[str, dict] = {}
    if lot_mode == "auto":
        units = [h["ticker"] for h in held if h["market"] is None and h["ticker"].endswith("11")]
        if units:
            try:
                from .sectorgroups import group_of
                groups = group_of(units)
            except Exception:  # noqa: BLE001 — unknown kind: B3 standard lot
                groups = {}
    prices = {h["ticker"]: closes[h["ticker"]][max(closes[h["ticker"]])] for h in held}
    if mode == "portfolio":
        mv = {h["ticker"]: h["qty"] * prices[h["ticker"]] for h in held}
        invested = sum(mv.values())
        capital = _num(q, "capital", invested, 1, 1e12) if q.get("capital") else invested
        cap_src = "informado" if q.get("capital") else "valor de mercado da carteira"
        w0 = {t: v / capital for t, v in mv.items()}
    else:
        capital = _num(q, "capital", LIST_CAPITAL, 1, 1e12)
        cap_src = "informado" if q.get("capital") else "padrão R$ 100 mil"
        w0 = {h["ticker"]: h["w_typed"] for h in held}   # a ticker without prices drops out with its weight
    assets = [{"ticker": h["ticker"], "currency": h["currency"], "w0": w0[h["ticker"]], "qty_now": h["qty"],
               "lot": lot_for(h["ticker"], h["market"], lot_mode, (groups.get(h["ticker"]) or {}).get("id")),
               "price_native": native_last.get(h["ticker"])} for h in held]
    key = json.dumps([q.get(k) for k in ("tickers", "target", "model", "method", "max_w", "lev", "lot", "capital", "window", "bt")]
                     + [[a["ticker"], round(a["w0"], 8), a["qty_now"], max(closes[a["ticker"]]), round(prices[a["ticker"]], 8)] for a in assets])
    ck = "vtgt:res:v1:" + hashlib.sha1(key.encode()).hexdigest()
    hit = store.kv_get(ck)
    if hit:
        old = json.loads(hit)
        if old.get("key") == key:
            return old["data"] | {"cached": True}
    res = analyse(assets, closes, target=target / 100, model=model, method=method, max_w=max_w, lev=lev, capital=capital,
                  window_days=CORR_WINDOWS[window], bt_years=bt_years)
    data = {"mode": mode, "params": {"target": target, "model": model, "method": method, "max_w": max_w * 100, "lev": lev,
                                     "lot": lot_mode, "window": window, "bt": bt_years},
            "capital": capital, "capital_source": cap_src, **res, "errors": errors, "excluded": excluded,
            "fx_note": fx_note, "sources": sources, "computed_at": now_iso()}
    store.kv_set(ck, json.dumps({"key": key, "data": data}, ensure_ascii=False))
    return data | {"cached": False}


ROUTES_GET = [(r"^/api/vtgt$", h_vtgt)]
