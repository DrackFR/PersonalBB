"""Risk of the current LEDGER holdings (RISK): VaR/ES, beta, volatility, drawdown, risk contributions, stress.

Holdings are today's positions (ledger.positions(): splits applied, accounts summed) valued at the last
close; cash is left out, so every % is of the invested value. USD positions are converted at PTAX (sell,
closing; last fixing carried forward) and their returns are in BRL; other currencies are excluded.

Method: historical simulation on today's weights. The portfolio return of day t is Σ w_i r_i,t (constant
weights) over the dates every modelled holding and the Ibovespa traded inside the window. Returns are
simple returns of dividend-adjusted closes (stats_api.closes, the same series as BETA).
  - Historical VaR at confidence c: the k-th worst daily return, k = ⌈n(1−c)⌉; ES: mean of the k worst.
  - Parametric (variance-covariance, normal, zero mean — the RiskMetrics convention for short horizons):
    VaR = z_c σ, ES = σ φ(z_c) / (1−c).
  - Horizons beyond one day scale by √h (square-root-of-time; assumes i.i.d. returns).
  - Contributions: Euler split of σ_p = √(w'Σw) — component_i = w_i (Σw)_i / σ_p adds up to σ_p, so
    component_i / σ_p is each holding's share of the parametric VaR; the historical ES is split by each
    holding's return on the k tail days (adds up to the ES).
  - Beta: OLS on daily returns vs ^BVSP over the same dates (stats.regress), so the portfolio beta is Σ w_i β_i.
Stress: historical windows replay each holding's own return between two closes (a holding without history
then is proxied by β × the Ibovespa's return); simple shocks apply β × shock for the Ibovespa and the
shock to the BRL value of USD positions. Both ignore liquidity, gaps inside the window and correlation
changes — they are approximations, not forecasts.
Conditional VaR (section "garch"): 1-day VaR/ES 95/99 with each holding's GARCH(1,1) σ for the next session —
filtered historical simulation and parametric on the residual correlation (see garch_var below).
"""

import json
import math
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from statistics import NormalDist

from . import manifest, native
from .performance import carry_forward, stats as index_stats
from .stats import PERIODS, regress, since_for

BENCH = "^BVSP"
CONFS = (0.95, 0.99)
HORIZONS = (1, 10)
MIN_OBS = 60   # closes inside the window for a holding to enter the return-based statistics
SCENARIOS = [  # (id, pt, en, start close, end close)
    ("GFC08", "Crise de 2008 (pico → fundo)", "2008 crisis (peak → trough)", "2008-05-20", "2008-10-27"),
    ("JOESLEY", "Joesley Day", "Joesley Day", "2017-05-17", "2017-05-18"),
    ("TRUCK18", "Greve dos caminhoneiros 2018", "2018 truckers' strike", "2018-05-15", "2018-06-18"),
    ("COVID", "Covid-19 (fev → mar 2020)", "Covid-19 (Feb → Mar 2020)", "2020-02-19", "2020-03-23"),
]
SHOCKS = [("IBOV-10", "Ibovespa −10% (via beta)", "Ibovespa −10% (via beta)", "bench", -0.10),
          ("IBOV-20", "Ibovespa −20% (via beta)", "Ibovespa −20% (via beta)", "bench", -0.20),
          ("USD+10", "Dólar +10% (posições em USD)", "USD/BRL +10% (USD positions)", "usd", 0.10),
          ("USD-10", "Dólar −10% (posições em USD)", "USD/BRL −10% (USD positions)", "usd", -0.10)]

_N = NormalDist()


# ---------------------------------------------------------------- pure statistics
# Rust twins (sidecar/native/src/risk.rs, via native.py): the public functions below call the kernel when the extension
# is built; a kernel returns None when it declines the input (ints, NaN through sorted(), inputs on which Python raises)
# and the reference implementation (the _-prefixed function, or the body itself) runs. Each reference says "change
# both together": test_native_risk checks native == python_only() exactly.

def _nat(name: str, *args):
    """The named Rust twin's result, or None (extension not built or built without this module's kernels, or the
    kernel declined: run the Python reference)."""
    fn = getattr(native.module(), name, None)
    return None if fn is None else fn(*args)


def tail_k(n: int, conf: float) -> int:
    return max(1, math.ceil(n * (1 - conf) - 1e-9))


def hist_var_es(rets: list[float], conf: float) -> tuple[float, float]:
    """(VaR, ES) as positive loss fractions: k-th worst return and the mean of the k worst.

    Reference implementation of the Rust twin risk_hist_var_es (sidecar/native/src/risk.rs; used inside
    risk_analyse_core and risk_garch_core, not routed alone: no faster at ~250 returns): change both together."""
    s = sorted(rets)
    k = tail_k(len(s), conf)
    return -s[k - 1], -sum(s[:k]) / k


def param_var_es(sigma: float, conf: float) -> tuple[float, float]:
    z = _N.inv_cdf(conf)
    return z * sigma, sigma * _N.pdf(z) / (1 - conf)


def cov_matrix(cols: list[list[float]]) -> list[list[float]]:
    """Sample covariance (n − 1) of equally long return columns."""
    out = _nat("risk_cov_matrix", cols)
    return out if out is not None else _cov_matrix(cols)


def _cov_matrix(cols: list[list[float]]) -> list[list[float]]:
    """Reference implementation of the Rust twin risk_cov_matrix (sidecar/native/src/risk.rs): change both together."""
    n = len(cols[0])
    mu = [sum(c) / n for c in cols]
    return [[sum((a - mu[i]) * (b - mu[j]) for a, b in zip(cols[i], cols[j])) / (n - 1) for j in range(len(cols))]
            for i in range(len(cols))]


def euler(weights: list[float], cov: list[list[float]]) -> tuple[float, list[float], list[float]]:
    """σ_p, marginal (∂σ/∂w_i) and component (w_i × marginal) contributions; components add up to σ_p."""
    out = _nat("risk_euler", weights, cov)
    return out if out is not None else _euler(weights, cov)


def _euler(weights: list[float], cov: list[list[float]]) -> tuple[float, list[float], list[float]]:
    """Reference implementation of the Rust twin risk_euler (sidecar/native/src/risk.rs): change both together."""
    sw = [sum(cov[i][j] * weights[j] for j in range(len(weights))) for i in range(len(weights))]
    sigma = math.sqrt(max(0.0, sum(w * s for w, s in zip(weights, sw))))
    marginal = [s / sigma if sigma else 0.0 for s in sw]
    return sigma, marginal, [w * m for w, m in zip(weights, marginal)]


def tail_contrib(weights: list[float], cols: list[list[float]], port: list[float], conf: float) -> list[float]:
    """Each holding's share of the historical ES: −w_i × its mean return on the k worst portfolio days.

    Reference implementation of the Rust twin risk_tail_contrib (sidecar/native/src/risk.rs; used inside
    risk_analyse_core, not routed alone: converting the columns costs more than the C sort): change both together."""
    k = tail_k(len(port), conf)
    tail = sorted(range(len(port)), key=lambda t: port[t])[:k]
    return [-w * sum(c[t] for t in tail) / k for w, c in zip(weights, cols)]


def common_dates(series: dict[str, dict[str, float]], since: str) -> list[str]:
    """Dates (on/after since) every series has a close."""
    out = _nat("risk_common_dates", series, since) if isinstance(since, str) else None
    return out if out is not None else _common_dates(series, since)


def _common_dates(series: dict[str, dict[str, float]], since: str) -> list[str]:
    """Reference implementation of the Rust twin risk_common_dates (sidecar/native/src/risk.rs): change both together."""
    sets = [{d for d, c in s.items() if c and d >= since} for s in series.values()]
    return sorted(set.intersection(*sets)) if sets else []


def align(series: dict[str, dict[str, float]], since: str) -> tuple[list[str], dict[str, list[float]]]:
    """Dates (on/after since) every series traded, and each series' simple returns between consecutive ones."""
    out = _nat("risk_align", series, since) if isinstance(since, str) else None
    return out if out is not None else _align(series, since)


def _align(series: dict[str, dict[str, float]], since: str) -> tuple[list[str], dict[str, list[float]]]:
    """Reference implementation of the Rust twin risk_align (sidecar/native/src/risk.rs): change both together."""
    common = _common_dates(series, since)
    return common[1:], {k: [s[b] / s[a] - 1 for a, b in zip(common, common[1:])] for k, s in series.items()}


def span_sigma(own: list[str], by: dict[str, float], a: str, b: str) -> tuple[float, int]:
    """(σ, sessions) of a holding's return from common date a to b: the root of the summed one-session GARCH variances
    of its own sessions x with a < x ≤ b (a return over a holiday of another market spans 2+ of its sessions).

    Twin: risk_span_sigma (exported, not routed: one FFI call per date costs more than the bisect); garch_var runs the
    whole per-holding loop in Rust (RiskSpans.z, twin of _garch_z) unless this function has been replaced (mock)."""
    span = own[bisect_right(own, a):bisect_right(own, b)]
    var = sum(by[x] ** 2 for x in span)
    return math.sqrt(var), len(span)


_SPAN_SIGMA = span_sigma


def _n_since(c: dict[str, float], since: str) -> int:
    """Number of dates on/after since (analyse's n_in)."""
    out = _nat("risk_n_since", c, since) if isinstance(since, str) else None
    return out if out is not None else sum(1 for d in c if d >= since)


def window_return(closes: dict[str, float], start: str, end: str) -> float | None:
    """Close-to-close return between two dates (last close on or before each); None without history at start."""
    if not closes or min(closes) > start:
        return None
    on = carry_forward(closes)
    a, b = on(date.fromisoformat(start)), on(date.fromisoformat(end))
    return b / a - 1 if a and b else None


# ---------------------------------------------------------------- analysis

def _analyse_core(cols: list[list[float]], w: list[float], n: int, confs: list[float], conf: float) -> tuple:
    """analyse()'s numeric core on the aligned returns: (portfolio returns, covariance, σ, marginal, component,
    [(hist VaR, hist ES) per conf in confs], portfolio index from 1.0, tail (ES) contributions at conf)."""
    out = _nat("risk_analyse_core", cols, w, n, confs, conf)
    return out if out is not None else _analyse_core_py(cols, w, n, confs, conf)


def _analyse_core_py(cols: list[list[float]], w: list[float], n: int, confs: list[float], conf: float) -> tuple:
    """Reference implementation of the Rust twin risk_analyse_core (sidecar/native/src/risk.rs), extracted from
    analyse() without changing its results: change both together (test_native_risk)."""
    port = [sum(wi * c[t] for wi, c in zip(w, cols)) for t in range(n)]
    cov = cov_matrix(cols)
    sigma, marginal, component = euler(w, cov)
    hist = [hist_var_es(port, c) for c in confs]
    idx = [1.0]
    for r in port:
        idx.append(idx[-1] * (1 + r))
    tails = tail_contrib(w, cols, port, conf)
    return port, cov, sigma, marginal, component, hist, idx, tails


def analyse(holdings: list[dict], closes: dict[str, dict[str, float]], bench: dict[str, float] | None,
            conf: float = 0.95, horizon: int = 1, since: str = "") -> dict:
    """holdings: [{ticker, qty, currency}]; closes: BRL closes per ticker (USD already converted)."""
    priced, unpriced = [], []
    for h in holdings:
        c = closes.get(h["ticker"]) or {}
        if c:
            last = max(c)
            priced.append({**h, "price": c[last], "price_date": last, "mv": h["qty"] * c[last]})
        else:
            unpriced.append(h["ticker"])
    value = sum(h["mv"] for h in priced)
    if not priced or value <= 0:
        raise LookupError("nenhuma posição com preço / no position with a price")
    n_in = lambda c: _n_since(c, since)
    modelled = [h for h in priced if n_in(closes[h["ticker"]]) >= MIN_OBS]
    short = [h["ticker"] for h in priced if h not in modelled]
    if not modelled:
        raise LookupError(f"histórico curto: nenhuma posição com {MIN_OBS} pregões na janela / short history: no position with {MIN_OBS} sessions in the window")
    use_bench = bool(bench) and n_in(bench) >= MIN_OBS
    m_value = sum(h["mv"] for h in modelled)
    w = [h["mv"] / m_value for h in modelled]
    series = {h["ticker"]: closes[h["ticker"]] for h in modelled} | ({BENCH: bench} if use_bench else {})
    dates, rets = align(series, since)
    if len(dates) < 20:
        raise LookupError(f"poucos pregões em comum entre as posições ({len(dates)}) / too few common sessions across positions ({len(dates)})")
    cols = [rets[h["ticker"]] for h in modelled]
    confs = sorted({*CONFS, conf})
    port, cov, sigma, marginal, component, hist, idx, tails = _analyse_core(cols, w, len(dates), confs, conf)

    var_rows = []
    for c, (hv, he) in zip(confs, hist):
        pv, pe = param_var_es(sigma, c)
        for h in sorted({*HORIZONS, horizon}):
            s = math.sqrt(h)
            row = {"conf": c, "horizon": h, "hist_var": hv * s, "hist_es": he * s, "param_var": pv * s, "param_es": pe * s}
            var_rows.append(row | {k + "_brl": v * m_value for k, v in row.items() if k not in ("conf", "horizon")})
    head = next(r for r in var_rows if r["conf"] == conf and r["horizon"] == horizon)

    betas: dict[str, float | None] = {}
    port_reg = None
    if use_bench:
        xb = rets[BENCH]
        for h, c in zip(modelled, cols):
            try:
                betas[h["ticker"]] = regress(list(zip(dates, xb, c)), 252)["beta_raw"]
            except ValueError:
                betas[h["ticker"]] = None
        try:
            port_reg = regress(list(zip(dates, xb, port)), 252)
        except ValueError:
            port_reg = None
    ist = index_stats(idx)
    hs = math.sqrt(horizon)
    z = _N.inv_cdf(conf)
    positions = []
    for i, (h, wi, mc, cc, te) in enumerate(zip(modelled, w, marginal, component, tails)):
        positions.append({
            "ticker": h["ticker"], "currency": h["currency"], "qty": h["qty"], "price": h["price"], "price_date": h["price_date"],
            "mv": h["mv"], "weight": h["mv"] / value, "weight_model": wi, "vol": math.sqrt(cov[i][i] * 252), "beta": betas.get(h["ticker"]),
            "mcr": mc * math.sqrt(252), "risk_share": cc / sigma if sigma else None,
            "cvar_brl": z * cc * hs * m_value, "es_contrib_brl": te * hs * m_value, "modelled": True})
    for h in priced:
        if h not in modelled:
            positions.append({"ticker": h["ticker"], "currency": h["currency"], "qty": h["qty"], "price": h["price"],
                              "price_date": h["price_date"], "mv": h["mv"], "weight": h["mv"] / value, "modelled": False})

    # Stress: every priced holding, on its full history.
    beta_of = lambda t: betas.get(t)
    scen = []
    for sid, pt, en, a, b in SCENARIOS:
        rb = window_return(bench or {}, a, b)
        pnl, n_hist, n_proxy, missing = 0.0, 0, 0, []
        for h in priced:
            r = window_return(closes[h["ticker"]], a, b)
            if r is not None:
                n_hist += 1
            elif rb is not None and beta_of(h["ticker"]) is not None:
                r, n_proxy = beta_of(h["ticker"]) * rb, n_proxy + 1
            else:
                missing.append(h["ticker"])
                continue
            pnl += r * h["mv"]
        ok = n_hist + n_proxy > 0
        scen.append({"id": sid, "pt": pt, "en": en, "kind": "historical", "start": a, "end": b, "bench_ret": rb,
                     "pnl_brl": pnl if ok else None, "pnl_pct": pnl / value if ok else None,
                     "n_hist": n_hist, "n_proxy": n_proxy, "missing": missing})
    usd_mv = sum(h["mv"] for h in priced if h["currency"] == "USD")
    for sid, pt, en, kind, s in SHOCKS:
        if kind == "usd":
            if not usd_mv:
                continue
            pnl, assumed = s * usd_mv, []
        else:
            assumed = [h["ticker"] for h in priced if beta_of(h["ticker"]) is None]
            pnl = sum(s * (beta_of(h["ticker"]) if beta_of(h["ticker"]) is not None else 1.0) * h["mv"] for h in priced)
        scen.append({"id": sid, "pt": pt, "en": en, "kind": "shock", "shock": s, "pnl_brl": pnl, "pnl_pct": pnl / value,
                     "beta_assumed_1": assumed})

    return {
        "value": value, "value_modelled": m_value, "coverage": m_value / value, "conf": conf, "horizon": horizon,
        "n_obs": len(dates), "since": dates[0], "until": dates[-1],
        "metrics": {
            "var_hist": head["hist_var"], "es_hist": head["hist_es"], "var_param": head["param_var"], "es_param": head["param_es"],
            "var_hist_brl": head["hist_var_brl"], "es_hist_brl": head["hist_es_brl"],
            "var_param_brl": head["param_var_brl"], "es_param_brl": head["param_es_brl"],
            "vol": sigma * math.sqrt(252), "max_drawdown": ist["max_drawdown"], "window_return": ist["total"],
            "beta": port_reg["beta_raw"] if port_reg else None, "beta_adj": port_reg["beta_adj"] if port_reg else None,
            "r2": port_reg["r2"] if port_reg else None, "corr": port_reg["corr"] if port_reg else None,
            "bench_vol": port_reg["vol_bench"] if port_reg else None},
        "var_table": var_rows, "positions": sorted(positions, key=lambda p: -p["mv"]), "scenarios": scen,
        "unpriced": unpriced, "short_history": short, "bench": BENCH if use_bench else None,
    }


# ---------------------------------------------------------------- conditional VaR (GARCH)
# "VaR condicional GARCH": the same modelled holdings and weights, but each holding's volatility is today's GARCH(1,1)
# σ for the next session (garch.fit on up to GARCH_YEARS of its own BRL log returns) instead of the window's average.
#   - Filtered historical simulation (Barone-Adesi et al.): on every common date t of the window, each holding's
#     standardised residual z_i,t = (r_i,t − m μ_i) / σ_i,t is (σ_i,t = √ of the summed one-session GARCH variances
#     over the m of its own sessions the common-date return spans — m > 1 after another market's holiday or, for
#     crypto, over a weekend; each variance known at the close before its session)
#     rescaled by today's σ_i,T+1; scenario P&L_t = Σ w_i σ_i,T+1 z_i,t (zero mean, as the parametric VaR). VaR = k-th
#     worst scenario, ES = mean of the k worst — the residuals keep the cross-sectional dependence and fat tails.
#   - Parametric with GARCH σ: σ_p = √(w' D R D w), D = diag(σ_i,T+1), R = correlation of the residuals z over the window
#     (constant conditional correlation); VaR = z_c σ_p, ES = σ_p φ(z_c)/(1−c). Euler components on D R D.
# A holding whose GARCH fit fails (short history, constant series) keeps its window sample σ (method "sample").
# One day only: multi-day GARCH VaR would need the σ term structure and simulation of paths, not √h scaling.

GARCH_YEARS = 10
GARCH_CACHE = 1


def _garch_params(ticker: str, ds: list[str], cs: list[float]) -> dict:
    """GARCH(1,1) params of a holding's BRL closes, cached per (ticker, last date, n, last close)."""
    import json
    from . import garch, store
    key = f"riskgarch:v{GARCH_CACHE}:{ticker}"
    sig = f"{ds[-1]}|{len(ds)}|{cs[-1]:.8g}"
    hit = store.kv_get(key)
    if hit:
        old = json.loads(hit)
        if old.get("sig") == sig:
            return old["p"]
    rets = [math.log(b / a) for a, b in zip(cs, cs[1:])]
    p = garch.fit(rets)
    keep = {k: p[k] for k in ("mu", "omega", "alpha", "beta", "persistence", "sample_var", "method", "n")}
    store.kv_set(key, json.dumps({"sig": sig, "p": keep}))
    return keep


def garch_sigmas(ticker: str, closes: dict[str, float]) -> dict:
    """{'by_date': {date: σ of that date's return known at the previous close}, 'next': σ_T+1, params…} (daily, decimal)."""
    from . import garch
    ds = sorted(d for d, c in closes.items() if c and c > 0)
    if ds:
        cut = (date.fromisoformat(ds[-1]) - timedelta(days=round(365.25 * GARCH_YEARS))).isoformat()
        ds = [d for d in ds if d >= cut]
    cs = [closes[d] for d in ds]
    if len(cs) - 1 < garch.MIN_RETURNS:
        raise ValueError(f"histórico curto para GARCH: {max(len(cs) - 1, 0)} retornos (mínimo {garch.MIN_RETURNS}) / short history for GARCH: {max(len(cs) - 1, 0)} returns (minimum {garch.MIN_RETURNS})")
    p = _garch_params(ticker, ds, cs)
    rets = [math.log(b / a) for a, b in zip(cs, cs[1:])]
    hs = garch.filter_next(rets, p["mu"], p["omega"], p["alpha"], p["beta"], p["sample_var"])
    prev = [p["sample_var"]] + hs[:-1]          # variance of return i, known at close i−1
    return {"by_date": {d: math.sqrt(h) for d, h in zip(ds[1:], prev)}, "next": math.sqrt(hs[-1]), "mu": p["mu"],
            "persistence": p["persistence"], "method": p["method"], "n": p["n"]}


def _corr(cols: list[list[float]]) -> list[list[float]]:
    out = _nat("risk_corr", cols)
    return out if out is not None else _corr_py(cols)


def _corr_py(cols: list[list[float]]) -> list[list[float]]:
    """Reference implementation of the Rust twin risk_corr (sidecar/native/src/risk.rs): change both together."""
    cov = cov_matrix(cols)
    sd = [math.sqrt(cov[i][i]) for i in range(len(cols))]
    return [[(cov[i][j] / (sd[i] * sd[j]) if sd[i] and sd[j] else (1.0 if i == j else 0.0)) for j in range(len(cols))]
            for i in range(len(cols))]


def _garch_z(own: list[str], by: dict[str, float], prev_dates: list[str], dates: list[str], c: list[float], g: dict,
             last: float) -> list[float]:
    """One holding's standardised residuals over the common dates (garch_var's loop, extracted without changing its
    results). Reference implementation of the Rust twin RiskSpans.z (sidecar/native/src/risk.rs): change both
    together (test_native_risk)."""
    z = []
    for a, d, r in zip(prev_dates, dates, c):
        # standardise by the GARCH σ over every own session the aligned return spans (√2 for a 2-session gap)
        s, m = span_sigma(own, by, a, d)
        if not s:
            s, m = last, 1
        z.append((r - m * g["mu"]) / s if s else 0.0)
    return z


def _sample_z(c: list[float], n: int) -> tuple[float, list[float]]:
    """(window sample σ, residuals) of a holding without a GARCH fit."""
    out = _nat("risk_sample_z", c, n)
    return out if out is not None else _sample_z_py(c, n)


def _sample_z_py(c: list[float], n: int) -> tuple[float, list[float]]:
    """Reference implementation of the Rust twin risk_sample_z (sidecar/native/src/risk.rs), extracted from
    garch_var() without changing its results: change both together."""
    mu = sum(c) / n
    sd = math.sqrt(sum((x - mu) ** 2 for x in c) / (n - 1)) if n > 1 else 0.0
    return sd, [(x - mu) / sd if sd else 0.0 for x in c]


def _garch_core(w: list[float], s_next: list[float], zc: list[list[float]], cols: list[list[float]], n: int,
                confs: tuple) -> tuple:
    """garch_var()'s numeric core: (residual correlation R, σ_p, Euler components, [(FHS VaR, FHS ES) per conf],
    window sample σ per holding)."""
    out = _nat("risk_garch_core", w, s_next, zc, cols, n, list(confs))
    return out if out is not None else _garch_core_py(w, s_next, zc, cols, n, confs)


def _garch_core_py(w: list[float], s_next: list[float], zc: list[list[float]], cols: list[list[float]], n: int,
                   confs: tuple) -> tuple:
    """Reference implementation of the Rust twin risk_garch_core (sidecar/native/src/risk.rs), extracted from
    garch_var() without changing its results: change both together (test_native_risk)."""
    scen = [sum(wi * si * zi[t] for wi, si, zi in zip(w, s_next, zc)) for t in range(n)]
    R = _corr(zc)
    cov = [[s_next[i] * s_next[j] * R[i][j] for j in range(len(s_next))] for i in range(len(s_next))]
    sigma_p, _, comp = euler(w, cov)
    hist = [hist_var_es(scen, c) for c in confs]
    window_sd = [math.sqrt(sum((x - sum(c) / n) ** 2 for x in c) / (n - 1)) for c in cols]
    return R, sigma_p, comp, hist, window_sd


def garch_var(res: dict, closes: dict[str, dict[str, float]], since: str, sigmas_fn=garch_sigmas) -> dict:
    """The conditional-VaR section for an analyse() result (same modelled holdings and weights)."""
    mod = [p for p in res["positions"] if p.get("modelled")]
    tick = [p["ticker"] for p in mod]
    w = [p["weight_model"] for p in mod]
    m_value = res["value_modelled"]
    common = common_dates({t: closes[t] for t in tick}, since)
    dates, rets = align({t: closes[t] for t in tick}, since)
    prev_dates = common[:-1]
    cols = [rets[t] for t in tick]
    n = len(dates)
    nat = native.module()
    # the Rust residual loop, unless span_sigma was replaced (a test spying on it must see the Python loop)
    mk = getattr(nat, "RiskSpans", None)
    spans = mk(prev_dates, dates) if mk is not None and span_sigma is _SPAN_SIGMA else None
    sig, fallback = [], []
    for t, c in zip(tick, cols):
        try:
            g = sigmas_fn(t, closes[t])
            by = g["by_date"]
            own = sorted(by)
            last = g["next"]
            z = spans.z(own, by, c, g, last) if spans is not None else None
            if z is None:
                z = _garch_z(own, by, prev_dates, dates, c, g, last)
            sig.append({"next": g["next"], "z": z, "method": g["method"], "persistence": g["persistence"]})
        except (ValueError, LookupError) as e:
            sd, z = _sample_z(c, n)
            sig.append({"next": sd, "z": z, "method": "sample", "persistence": None})
            fallback.append({"ticker": t, "reason": str(e)})
    s_next = [s["next"] for s in sig]
    zc = [s["z"] for s in sig]
    R, sigma_p, comp, hist, window_sd = _garch_core(w, s_next, zc, cols, n, CONFS)
    rows = []
    for c, (fv, fe) in zip(CONFS, hist):
        pv, pe = param_var_es(sigma_p, c)
        row = {"conf": c, "horizon": 1, "fhs_var": fv, "fhs_es": fe, "param_var": pv, "param_es": pe}
        rows.append(row | {k + "_brl": v * m_value for k, v in row.items() if k not in ("conf", "horizon")})
    pos = [{"ticker": t, "weight_model": wi, "sigma_next_ann": s["next"] * math.sqrt(252),
            "sigma_window_ann": sd * math.sqrt(252), "ratio": s["next"] / sd if sd else None,
            "persistence": s["persistence"], "method": s["method"], "risk_share": ci / sigma_p if sigma_p else None}
           for t, wi, s, sd, ci in zip(tick, w, sig, window_sd, comp)]
    m = res["metrics"]
    return {"var_table": rows, "positions": pos, "sigma_ann": sigma_p * math.sqrt(252),
            "sigma_window_ann": m["vol"], "n_obs": n, "since": dates[0], "until": dates[-1], "fallback": fallback,
            "corr": {"tickers": tick, "matrix": [[round(x, 4) for x in r] for r in R]}, "fit_years": GARCH_YEARS}


# ---------------------------------------------------------------- HTTP handler

def _conf(q) -> float:
    raw = (q.get("conf") or "95").strip().replace(",", ".").rstrip("%")
    c = float(raw)
    c = c / 100 if c > 1 else c
    if not 0.5 <= c < 1:
        raise ValueError("conf entre 50 e 99.9 (ex.: 95, 99 ou 0.975) / conf between 50 and 99.9 (e.g. 95, 99 or 0.975)")
    return c


def _holdings() -> tuple[list[dict], list[str]]:
    from . import ledger
    agg: dict[tuple, float] = {}
    for p in ledger.positions()["positions"]:
        k = (p["ticker"], (p.get("currency") or "BRL").upper())
        agg[k] = agg.get(k, 0.0) + p["qty"]
    held = [{"ticker": t, "currency": c, "qty": q} for (t, c), q in agg.items() if q > 1e-9]
    excluded = sorted(h["ticker"] for h in held if h["currency"] not in ("BRL", "USD"))
    return [h for h in held if h["currency"] in ("BRL", "USD")], excluded


def h_risk(q):
    from . import fx, stats_api               # lazy: stats_api imports app, which imports this module's routes
    conf = _conf(q)
    horizon = int(q.get("horizon") or 1)
    if not 1 <= horizon <= 250:
        raise ValueError("horizon entre 1 e 250 pregões / horizon between 1 and 250 sessions")
    window = (q.get("window") or "1Y").upper()
    if window not in PERIODS:
        raise ValueError(f"window ∈ {list(PERIODS)}")
    holdings, excluded = _holdings()
    if not holdings:
        return {"empty": True, "excluded": excluded}
    errors: dict[str, str] = {}

    def one(t):
        try:
            return t, stats_api.closes(t)[0]
        except Exception as e:
            return t, e
    with ThreadPoolExecutor(max_workers=4) as pool:
        got = dict(pool.map(one, sorted({h["ticker"] for h in holdings} | {BENCH})))
    closes = {}
    for t, v in got.items():
        if isinstance(v, Exception):
            errors[t] = str(v)
        else:
            closes[t] = v
    bench = closes.pop(BENCH, None)
    fx_note = None
    usd = [h["ticker"] for h in holdings if h["currency"] == "USD" and h["ticker"] in closes]
    if usd:
        try:
            first = min(min(closes[t]) for t in usd)
            years = min(20, max(1, date.today().year - int(first[:4]) + 1))
            ptax = carry_forward({o["date"]: o["value"] for o in fx.series("PTAX", "USD", years)["obs"] if o["value"]})
            for t in usd:
                closes[t] = {d: c * r for d, c in closes[t].items() if (r := ptax(date.fromisoformat(d)))}
            fx_note = "USD convertido pela PTAX de venda (fechamento)"
        except Exception as e:
            for t in usd:
                errors[t] = f"sem PTAX para converter: {e}"
                closes.pop(t, None)
    today, since = date.today(), since_for(window)
    res = analyse(holdings, closes, bench, conf, horizon, since)
    try:
        res["garch"] = garch_var(res, closes, since)
    except Exception as e:  # noqa: BLE001 — the conditional section must not take the RISK panel down
        res["garch"] = {"error": str(e)}
    out = {**res, "window": window, "errors": errors, "excluded": excluded, "fx_note": fx_note,
           "as_of": today.isoformat(), "bench_label": stats_api.label(BENCH)}
    return manifest.with_recipe(out, lambda: _recipe(holdings, closes, bench, conf, horizon, window, since, today))


def _recipe(holdings, closes, bench, conf, horizon, window, since, today) -> dict:
    """C12: what RISK read — each holding's closes as used (USD already at PTAX), the benchmark, the GARCH params
    from their kv cache, the holdings rebuilt from the ledger, and the window resolved against today."""
    from . import store
    inputs = [manifest.data_input("holdings", [{k: h.get(k) for k in ("ticker", "qty", "currency")}
                                                   for h in sorted(holdings, key=lambda h: (h["ticker"], h["currency"]))])]
    inputs += [manifest.mapping_input(t, closes[t]) for t in sorted(closes)]
    inputs.append(manifest.mapping_input(f"bench:{BENCH}", bench))
    for t in sorted(closes):
        hit = store.kv_get(f"riskgarch:v{GARCH_CACHE}:{t}")
        inputs.append({"name": f"garch:{t}", "sha256": manifest.digest(json.loads(hit) if hit else None)})
    return manifest.recipe("risk", "risk", params={"window": window, "since": since, "conf": conf, "horizon": horizon},
                           inputs=inputs, clock=today)


ROUTES_GET = [(r"^/api/risk$", h_risk)]
