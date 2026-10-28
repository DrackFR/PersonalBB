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
"""

import math
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from statistics import NormalDist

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

def tail_k(n: int, conf: float) -> int:
    return max(1, math.ceil(n * (1 - conf) - 1e-9))


def hist_var_es(rets: list[float], conf: float) -> tuple[float, float]:
    """(VaR, ES) as positive loss fractions: k-th worst return and the mean of the k worst."""
    s = sorted(rets)
    k = tail_k(len(s), conf)
    return -s[k - 1], -sum(s[:k]) / k


def param_var_es(sigma: float, conf: float) -> tuple[float, float]:
    z = _N.inv_cdf(conf)
    return z * sigma, sigma * _N.pdf(z) / (1 - conf)


def cov_matrix(cols: list[list[float]]) -> list[list[float]]:
    """Sample covariance (n − 1) of equally long return columns."""
    n = len(cols[0])
    mu = [sum(c) / n for c in cols]
    return [[sum((a - mu[i]) * (b - mu[j]) for a, b in zip(cols[i], cols[j])) / (n - 1) for j in range(len(cols))]
            for i in range(len(cols))]


def euler(weights: list[float], cov: list[list[float]]) -> tuple[float, list[float], list[float]]:
    """σ_p, marginal (∂σ/∂w_i) and component (w_i × marginal) contributions; components add up to σ_p."""
    sw = [sum(cov[i][j] * weights[j] for j in range(len(weights))) for i in range(len(weights))]
    sigma = math.sqrt(max(0.0, sum(w * s for w, s in zip(weights, sw))))
    marginal = [s / sigma if sigma else 0.0 for s in sw]
    return sigma, marginal, [w * m for w, m in zip(weights, marginal)]


def tail_contrib(weights: list[float], cols: list[list[float]], port: list[float], conf: float) -> list[float]:
    """Each holding's share of the historical ES: −w_i × its mean return on the k worst portfolio days."""
    k = tail_k(len(port), conf)
    tail = sorted(range(len(port)), key=lambda t: port[t])[:k]
    return [-w * sum(c[t] for t in tail) / k for w, c in zip(weights, cols)]


def align(series: dict[str, dict[str, float]], since: str) -> tuple[list[str], dict[str, list[float]]]:
    """Dates (on/after since) every series traded, and each series' simple returns between consecutive ones."""
    sets = [{d for d, c in s.items() if c and d >= since} for s in series.values()]
    common = sorted(set.intersection(*sets)) if sets else []
    return common[1:], {k: [s[b] / s[a] - 1 for a, b in zip(common, common[1:])] for k, s in series.items()}


def window_return(closes: dict[str, float], start: str, end: str) -> float | None:
    """Close-to-close return between two dates (last close on or before each); None without history at start."""
    if not closes or min(closes) > start:
        return None
    on = carry_forward(closes)
    a, b = on(date.fromisoformat(start)), on(date.fromisoformat(end))
    return b / a - 1 if a and b else None


# ---------------------------------------------------------------- analysis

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
        raise LookupError("nenhuma posição com preço")
    n_in = lambda c: sum(1 for d in c if d >= since)
    modelled = [h for h in priced if n_in(closes[h["ticker"]]) >= MIN_OBS]
    short = [h["ticker"] for h in priced if h not in modelled]
    if not modelled:
        raise LookupError(f"histórico curto: nenhuma posição com {MIN_OBS} pregões na janela")
    use_bench = bool(bench) and n_in(bench) >= MIN_OBS
    m_value = sum(h["mv"] for h in modelled)
    w = [h["mv"] / m_value for h in modelled]
    series = {h["ticker"]: closes[h["ticker"]] for h in modelled} | ({BENCH: bench} if use_bench else {})
    dates, rets = align(series, since)
    if len(dates) < 20:
        raise LookupError(f"poucos pregões em comum entre as posições ({len(dates)})")
    cols = [rets[h["ticker"]] for h in modelled]
    port = [sum(wi * c[t] for wi, c in zip(w, cols)) for t in range(len(dates))]
    cov = cov_matrix(cols)
    sigma, marginal, component = euler(w, cov)

    var_rows = []
    for c in sorted({*CONFS, conf}):
        hv, he = hist_var_es(port, c)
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
    idx = [1.0]
    for r in port:
        idx.append(idx[-1] * (1 + r))
    ist = index_stats(idx)
    tails = tail_contrib(w, cols, port, conf)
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


# ---------------------------------------------------------------- HTTP handler

def _conf(q) -> float:
    raw = (q.get("conf") or "95").strip().replace(",", ".").rstrip("%")
    c = float(raw)
    c = c / 100 if c > 1 else c
    if not 0.5 <= c < 1:
        raise ValueError("conf entre 50 e 99.9 (ex.: 95, 99 ou 0.975)")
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
        raise ValueError("horizon entre 1 e 250 pregões")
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
    res = analyse(holdings, closes, bench, conf, horizon, since_for(window))
    return {**res, "window": window, "errors": errors, "excluded": excluded, "fx_note": fx_note,
            "as_of": date.today().isoformat(), "bench_label": stats_api.label(BENCH)}


ROUTES_GET = [(r"^/api/risk$", h_risk)]
