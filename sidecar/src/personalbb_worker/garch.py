"""GARCH(1,1) volatility (GARCH), the Vol State built on it (VOLS) and the data behind CHART's GARCH bands.

Model, on daily log returns r_t of the dividend-adjusted closes (stats_api.closes: the CHART/BETA path), demeaned
(e_t = r_t − mean):
    h_t = ω + α e²_{t−1} + β h_{t−1},   e_t | past ~ N(0, h_t)   (h_1 = sample variance)
fitted by Gaussian quasi-maximum likelihood. Constraints ω > 0, α ≥ 0, β ≥ 0, α + β < 1 hold by construction through
the reparametrisation θ = (ln ω, logit((α+β)/0.9999), logit(α/(α+β))) — persistence is capped at 0.9999 so
near-integrated fits cannot run up the flat ridge to α+β → 1 (σ∞ and half-life stay finite) — minimised with Nelder–Mead in pure Python (no numpy:
the shipped worker runs on the embedded Python). The optimisation runs on returns in percent for conditioning.
Starting point: variance targeting (ω = s²·(1−α−β)) at the best of a small (α, β) grid; when the optimiser fails or
ends worse than that start, the variance-targeted start is kept (method says so).

Outputs (vol figures annualised, in %, × √252):
  - params ω (daily, decimal²), α, β, persistence α+β, σ∞ = √(ω/(1−α−β)·252), half-life ln 0.5 / ln(α+β) (sessions:
    the time for a shock to the variance to decay by half), log-likelihood, AIC/BIC, n.
  - vol[i]: the conditional vol for the NEXT session as known at the close of dates[i] (σ_{t+1|t}); vol[-1] is "now".
    CHART's bands for bar t therefore use close and vol of bar t−1:  close_{t−1}·(1 ± z·vol_{t−1}/√252).
  - rv[i]: realised vol, sample stdev of the last 21 log returns ending at dates[i].
  - forecast k = 1…30 sessions: h_{T+k} = σ²∞ + (α+β)^{k−1}·(h_{T+1} − σ²∞); per-day σ and the average to the
    horizon √(mean h_{T+1..T+k}) — the vol to price a k-day option on.
  - percentile of today's σ among every vol[i] (share ≤ now), histogram of the vol history, and one histogram per
    calendar year on common bins (the ridgeline "density of vol over time").

VOLS states (from the same fit): thresholds are the 50th and 85th percentiles of the whole vol history (in-sample,
so a replayed date is classified with thresholds that saw the future):
    Calmo (calm) σ < p50 · Transição (transition) p50 ≤ σ ≤ p85 · Estresse (stress) σ > p85.
The transition matrix P(R_{t+1} | R_t) counts consecutive sessions; expected duration is 1/(1 − p_ii) sessions and
the mean observed spell length is given next to it.

Results are cached in the kv table per (ticker, years), keyed by the last bar date and the number of returns, so a
fit runs once per new close.
"""

import json
import math
from datetime import date, timedelta

from . import native, store
from .net import now_iso

ANN = 252
MIN_RETURNS = 120
RV_WINDOW = 21
HORIZON = 30
HIST_BINS = 30
RIDGE_BINS = 40
CACHE_VERSION = 2
STATES = [("calm", "Calmo", "Calm"), ("transition", "Transição", "Transition"), ("stress", "Estresse", "Stress")]
Q_LO, Q_HI = 0.50, 0.85


# ---------------------------------------------------------------- likelihood and optimiser

def nll(omega: float, alpha: float, beta: float, e2: list[float], h0: float) -> float:
    """Gaussian negative log-likelihood of the GARCH(1,1) filter (h_1 = h0).

    Reference implementation: fit() runs its bit-identical Rust twin (sidecar/native, garch_nll) when the extension
    is built (native.py). Change both together; test_native checks that they agree exactly."""
    log = math.log
    h, s = h0, 0.0
    for x in e2:
        if h <= 1e-300:
            return math.inf
        s += log(h) + x / h
        h = omega + alpha * x + beta * h
    return 0.5 * (s + len(e2) * math.log(2 * math.pi))


def nelder_mead(f, x0: list[float], step: float = 0.5, max_iter: int = 600, xtol: float = 1e-6, ftol: float = 1e-9):
    """Minimise f from x0 (standard reflection/expansion/contraction/shrink). Returns (x, f(x), iterations)."""
    n = len(x0)
    pts = [list(x0)] + [[x0[j] + (step if j == i else 0.0) for j in range(n)] for i in range(n)]
    vals = [f(p) for p in pts]
    it = 0
    for it in range(1, max_iter + 1):
        order = sorted(range(n + 1), key=lambda i: vals[i])
        pts, vals = [pts[i] for i in order], [vals[i] for i in order]
        if (abs(vals[-1] - vals[0]) <= ftol * (1 + abs(vals[0]))
                and max(abs(pts[i][j] - pts[0][j]) for i in range(1, n + 1) for j in range(n)) <= xtol):
            break
        c = [sum(p[j] for p in pts[:-1]) / n for j in range(n)]
        xr = [c[j] + (c[j] - pts[-1][j]) for j in range(n)]
        fr = f(xr)
        if fr < vals[0]:
            xe = [c[j] + 2 * (c[j] - pts[-1][j]) for j in range(n)]
            fe = f(xe)
            pts[-1], vals[-1] = (xe, fe) if fe < fr else (xr, fr)
        elif fr < vals[-2]:
            pts[-1], vals[-1] = xr, fr
        else:
            outside = fr < vals[-1]
            xc = [c[j] + (0.5 if outside else -0.5) * ((xr if outside else pts[-1])[j] - c[j]) for j in range(n)]
            fc = f(xc)
            if fc < (fr if outside else vals[-1]):
                pts[-1], vals[-1] = xc, fc
            else:
                for i in range(1, n + 1):
                    pts[i] = [pts[0][j] + 0.5 * (pts[i][j] - pts[0][j]) for j in range(n)]
                    vals[i] = f(pts[i])
    best = min(range(n + 1), key=lambda i: vals[i])
    return pts[best], vals[best], it


def _sig(x: float) -> float:
    return 1 / (1 + math.exp(-x)) if x > -700 else 0.0


def _logit(p: float) -> float:
    return math.log(p / (1 - p))


PMAX = 0.9999   # persistence cap: keeps σ∞ finite and half-life ≤ ~6,931 sessions on near-integrated ridges


def _unpack(theta: list[float]) -> tuple[float, float, float]:
    omega = math.exp(max(-700.0, min(700.0, theta[0])))
    p, s = PMAX * _sig(theta[1]), _sig(theta[2])
    return omega, p * s, p * (1 - s)


def _objective(e2: list[float], h0: float):
    """(ω, α, β) → nll(ω, α, β, e2, h0): the Rust kernel when it is built (e2 copied once; the GIL is released during
    each call), otherwise the Python loop."""
    nat = native.module()
    if nat is None:
        return lambda w, a, b: nll(w, a, b, e2, h0)
    series = nat.GarchSeries(e2)
    return lambda w, a, b: series.nll(w, a, b, h0)


def _search(e2: list[float], var: float) -> tuple:
    """Variance-targeted starts on a small (α, β) grid, then Nelder–Mead from the best one and a restarted second
    pass: (best start (nll, ω, α, β), θ, nll(θ), iterations).

    Reference implementation of the Rust twin GarchSeries.fit (sidecar/native/src/garch.rs) that fit() runs when the
    extension is built; it returns None (and fit runs this) when a NaN reaches a sort. Change both together;
    test_native_garch checks that they agree exactly."""
    obj = _objective(e2, var)
    starts = []
    for p in (0.90, 0.95, 0.98, 0.995):
        for a in (0.03, 0.06, 0.10, 0.15):
            if a < p:
                starts.append((obj(var * (1 - p), a, p - a), var * (1 - p), a, p - a))
    s0 = min(starts)
    f = lambda th: obj(*_unpack(th))
    th0 = [math.log(s0[1]), _logit((s0[2] + s0[3]) / PMAX), _logit(s0[2] / (s0[2] + s0[3]))]
    x, fx, iters = nelder_mead(f, th0)
    # A second pass from the optimum (restarted simplex) catches early collapse on flat ridges.
    x2, fx2, it2 = nelder_mead(f, x, step=0.2)
    if fx2 < fx:
        x, fx = x2, fx2
    iters += it2
    return s0, x, fx, iters


def fit(returns: list[float]) -> dict:
    """GARCH(1,1) QMLE on daily log returns (decimal). Raises ValueError on short or constant series."""
    n = len(returns)
    if n < MIN_RETURNS:
        raise ValueError(f"histórico curto: {n} retornos (mínimo {MIN_RETURNS}) / short history: {n} returns (minimum {MIN_RETURNS})")
    mu = sum(returns) / n
    e = [(r - mu) * 100 for r in returns]          # percent: better-conditioned likelihood surface
    e2 = [x * x for x in e]
    var = sum(e2) / n
    if var <= 1e-12:
        raise ValueError("série sem variação (retornos nulos) / series with no variation (null returns)")
    # The whole search in one Rust call when the extension is built (None: a NaN reached a sort, Python decides).
    nat = native.module()
    got = nat.GarchSeries(e2).fit(var) if nat is not None else None
    s0, x, fx, iters = got if got is not None else _search(e2, var)
    if math.isfinite(fx) and fx <= s0[0]:
        omega, alpha, beta = _unpack(x)
        method, ll = "qmle", -fx
    else:
        omega, alpha, beta = s0[1], s0[2], s0[3]
        method, ll = "variance_targeting", -s0[0]
    # Back to decimal returns: ω scales by 1e-4; the log-likelihood shifts by n·ln(100).
    ll += n * math.log(100)
    k = 3
    return {"mu": mu, "omega": omega / 1e4, "alpha": alpha, "beta": beta, "persistence": alpha + beta,
            "loglik": ll, "aic": 2 * k - 2 * ll, "bic": k * math.log(n) - 2 * ll, "n": n, "iterations": iters,
            "method": method, "sample_var": var / 1e4}


def filter_next(returns: list[float], mu: float, omega: float, alpha: float, beta: float, h0: float) -> list[float]:
    """Next-session conditional variance after each return: out[i] = h_{i+2} (decimal²), i.e. known at close i.

    Reference implementation of the Rust twin garch_filter_next (sidecar/native/src/garch.rs), used when the
    extension is built and every input is a float. Change both together; test_native_garch checks they agree."""
    nat = native.module()
    if nat is not None:
        got = nat.garch_filter_next(returns, mu, omega, alpha, beta, h0)
        if got is not None:
            return got
    out, h = [], h0
    for r in returns:
        x = (r - mu) ** 2
        h = omega + alpha * x + beta * h
        out.append(h)
    return out


def half_life(persistence: float) -> float | None:
    """Sessions for a variance shock to halve: ln 0.5 / ln(α+β); None when α+β ≥ 1 (no mean reversion) or ≤ 0."""
    if not 0 < persistence < 1:
        return None
    return math.log(0.5) / math.log(persistence)


def forecast(h1: float, omega: float, persistence: float, horizon: int = HORIZON) -> list[dict]:
    """k = 1…horizon: per-day annualised σ (%) and the average-to-horizon σ (%) from h1 = h_{T+1}."""
    lr = omega / (1 - persistence) if persistence < 1 else None
    out, acc = [], 0.0
    for k in range(1, horizon + 1):
        hk = lr + persistence ** (k - 1) * (h1 - lr) if lr is not None else h1 + (k - 1) * omega
        acc += hk
        out.append({"k": k, "vol": math.sqrt(max(hk, 0) * ANN) * 100, "avg": math.sqrt(max(acc / k, 0) * ANN) * 100})
    return out


def realised(returns: list[float], window: int = RV_WINDOW) -> list[float | None]:
    """Rolling sample stdev of the last `window` returns, annualised %; None before the window fills.

    Reference implementation of the Rust twin garch_realised (float inputs, int window ≥ 2). Change both together."""
    nat = native.module()
    if nat is not None:
        got = nat.garch_realised(returns, window)
        if got is not None:
            return got
    out: list[float | None] = []
    s = s2 = 0.0
    for i, r in enumerate(returns):
        s += r
        s2 += r * r
        if i >= window:
            old = returns[i - window]
            s -= old
            s2 -= old * old
        if i >= window - 1:
            v = (s2 - s * s / window) / (window - 1)
            out.append(math.sqrt(max(v, 0) * ANN) * 100)
        else:
            out.append(None)
    return out


def quantile(sorted_xs: list[float], q: float) -> float:
    """Linear-interpolation quantile of an ascending list (numpy's default)."""
    if not sorted_xs:
        raise ValueError("lista vazia / empty list")
    pos = q * (len(sorted_xs) - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(sorted_xs) - 1)
    return sorted_xs[lo] + (sorted_xs[hi] - sorted_xs[lo]) * (pos - lo)


def histogram(xs: list[float], lo: float, hi: float, bins: int) -> list[int]:
    """Counts of xs in `bins` equal bins over [lo, hi] (outside values go to the end bins).

    Reference implementation of the Rust twin garch_histogram (float inputs, int bins ≥ 1). Change both together."""
    nat = native.module()
    if nat is not None:
        got = nat.garch_histogram(xs, lo, hi, bins)
        if got is not None:
            return got
    w = (hi - lo) / bins or 1.0
    out = [0] * bins
    for x in xs:
        out[min(bins - 1, max(0, int((x - lo) / w)))] += 1
    return out


def analyse(dates: list[str], closes: list[float]) -> dict:
    """Full GARCH payload from ascending dates and closes (pure; the handler adds ticker/sources)."""
    pairs = [(d, c) for d, c in zip(dates, closes) if c and c > 0]
    rets, rdates = [], []
    for (_, a), (d, b) in zip(pairs, pairs[1:]):
        rets.append(math.log(b / a))
        rdates.append(d)
    p = fit(rets)
    pers = p["persistence"]
    args = (rets, rdates, p["mu"], p["omega"], p["alpha"], p["beta"], p["sample_var"], pers)
    nat = native.module()
    got = nat.garch_analyse_core(*args) if nat is not None else None
    (vol, rv), (s_inf, pct, mean, lo, hi, top, median, h_last), (hist, edges, rid_edges, rows) = \
        got if got is not None else _analyse_core(*args)
    ridge = [{"year": y, "n": n_y, "mean": m_y, "density": dens} for y, n_y, m_y, dens in rows]
    now = vol[-1]
    return {
        "params": {"omega": p["omega"], "alpha": p["alpha"], "beta": p["beta"], "persistence": pers,
                   "sigma_inf": s_inf, "half_life": half_life(pers), "mu_ann": p["mu"] * ANN * 100,
                   "loglik": p["loglik"], "aic": p["aic"], "bic": p["bic"], "n": p["n"], "method": p["method"],
                   "iterations": p["iterations"]},
        "dates": rdates, "vol": [round(x, 4) for x in vol], "rv": [None if x is None else round(x, 4) for x in rv],
        "returns": [round(r * 100, 4) for r in rets],
        "now": now, "prev": vol[-2] if len(vol) > 1 else None, "as_of": rdates[-1],
        "percentile": pct, "mean": mean, "min": lo, "max": top, "median": median,
        "forecast": forecast(h_last, p["omega"], pers),
        "hist": {"edges": edges, "counts": hist},
        "ridge": {"edges": rid_edges, "years": ridge},
    }


def _analyse_core(rets: list[float], rdates: list[str], mu: float, omega: float, alpha: float, beta: float,
                  h0: float, pers: float) -> tuple:
    """The numbers of analyse() after the fit: ((vol, rv), (σ∞, percentile, mean, min, hist top, max, median,
    h_{T+1}), (hist counts, hist edges, ridge edges, ridge rows (year, n, mean, density))).

    Reference implementation of the Rust twin garch_analyse_core (sidecar/native/src/garch.rs), which returns None
    (and this runs) for non-float inputs or a NaN in the vol series. Change both together; test_native_garch checks
    that they agree exactly."""
    hs = filter_next(rets, mu, omega, alpha, beta, h0)
    vol = [math.sqrt(h * ANN) * 100 for h in hs]
    rv = realised(rets)
    lr_var = omega / (1 - pers) if pers < 1 else None
    s_inf = math.sqrt(lr_var * ANN) * 100 if lr_var is not None else None
    now = vol[-1]
    srt = sorted(vol)
    pct = sum(1 for x in vol if x <= now) / len(vol) * 100
    lo, hi = srt[0], srt[-1]
    if hi - lo < 1e-9:
        hi = lo + 1e-6
    hist = histogram(vol, lo, hi, HIST_BINS)
    edges = [lo + (hi - lo) * i / HIST_BINS for i in range(HIST_BINS + 1)]
    years: dict[str, list[float]] = {}
    for d, x in zip(rdates, vol):
        years.setdefault(d[:4], []).append(x)
    rid_edges = [lo + (hi - lo) * i / RIDGE_BINS for i in range(RIDGE_BINS + 1)]
    rows = []
    for y in sorted(years):
        xs = years[y]
        c = histogram(xs, lo, hi, RIDGE_BINS)
        rows.append((y, len(xs), sum(xs) / len(xs), [k / len(xs) for k in c]))
    return ((vol, rv), (s_inf, pct, sum(vol) / len(vol), lo, hi, srt[-1], quantile(srt, 0.5), hs[-1]),
            (hist, edges, rid_edges, rows))


# ---------------------------------------------------------------- VOLS

def state_of(x: float, q_lo: float, q_hi: float) -> int:
    return 0 if x < q_lo else 1 if x <= q_hi else 2


def vol_state(dates: list[str], vol: list[float]) -> dict:
    """Calmo / Transição / Estresse by the p50 / p85 of the vol history; transitions, spells and the timeline."""
    if len(vol) < 2:
        raise ValueError("histórico curto para estados de vol / short history for vol states")
    nat = native.module()
    got = nat.garch_vol_state_core(vol, Q_LO, Q_HI) if nat is not None else None
    q_lo, q_hi, st, counts, probs, rows, run = got if got is not None else _vol_state_core(vol, Q_LO, Q_HI)
    states = []
    for (sid, pt, en), (share, dur, mean_spell, n_spells) in zip(STATES, rows):
        states.append({"id": sid, "pt": pt, "en": en, "share": share, "expected_duration": dur,
                       "mean_spell": mean_spell, "spells": n_spells})
    cur = st[-1]
    return {"thresholds": {"p50": q_lo, "p85": q_hi}, "state": st, "current": cur, "current_spell": run,
            "now": vol[-1], "delta_pp": vol[-1] - vol[-2], "counts": counts, "probs": probs, "states": states,
            "phase": [[round(a, 3), round(b, 3), s] for a, b, s in zip(vol, vol[1:], st[1:])]}


def _vol_state_core(vol: list[float], p_lo: float, p_hi: float) -> tuple:
    """The numbers of vol_state(): (q_lo, q_hi, state per bar, transition counts, transition probabilities, per state
    (share %, expected duration, mean spell, spells), current spell length). len(vol) ≥ 2.

    Reference implementation of the Rust twin garch_vol_state_core (sidecar/native/src/garch.rs), which returns None
    (and this runs) for non-float input or a NaN. Change both together; test_native_garch checks they agree."""
    srt = sorted(vol)
    q_lo, q_hi = quantile(srt, p_lo), quantile(srt, p_hi)
    st = [state_of(x, q_lo, q_hi) for x in vol]
    counts = [[0] * 3 for _ in range(3)]
    for a, b in zip(st, st[1:]):
        counts[a][b] += 1
    probs = [[c / sum(row) if sum(row) else None for c in row] for row in counts]
    spells: list[list[int]] = [[], [], []]
    run = 1
    for a, b in zip(st, st[1:]):
        if a == b:
            run += 1
        else:
            spells[a].append(run)
            run = 1
    spells[st[-1]].append(run)   # the current spell (still open)
    rows = []
    for i in range(len(STATES)):
        pii = probs[i][i]
        rows.append((st.count(i) / len(st) * 100, (1 / (1 - pii)) if pii is not None and pii < 1 else None,
                     sum(spells[i]) / len(spells[i]) if spells[i] else None, len(spells[i])))
    return q_lo, q_hi, st, counts, probs, rows, run


# ---------------------------------------------------------------- data, cache and routes

def _years(q) -> int:
    y = q.get("years") or "10"
    if not str(y).isdigit() or not 1 <= int(y) <= 30:
        raise ValueError("years entre 1 e 30 / years between 1 and 30")
    return int(y)


def _window(cl: dict[str, float], years: int) -> tuple[list[str], list[float]]:
    ds = sorted(d for d, c in cl.items() if c and c > 0)
    if not ds:
        raise LookupError("sem preços / no prices")
    since = (date.fromisoformat(ds[-1]) - timedelta(days=round(365.25 * years))).isoformat()
    ds = [d for d in ds if d >= since]
    return ds, [cl[d] for d in ds]


def garch_for(ticker: str, years: int = 10, closes_fn=None) -> dict:
    """The GARCH payload for a ticker (cached per last bar date)."""
    t = ticker.upper()
    if closes_fn is None:
        from .stats_api import closes as closes_fn  # lazy: stats_api imports app
    cl, src = closes_fn(t)
    ds, cs = _window(cl, years)
    key = f"garch:v{CACHE_VERSION}:{t}:{years}"
    sig = f"{ds[-1]}|{len(ds)}|{cs[-1]:.8g}"
    hit = store.kv_get(key)
    if hit:
        old = json.loads(hit)
        if old.get("sig") == sig:
            return old["data"] | {"cached": True}
    data = analyse(ds, cs) | {"ticker": t, "years": years, "source": src, "first": ds[0], "computed_at": now_iso()}
    store.kv_set(key, json.dumps({"sig": sig, "data": data}, ensure_ascii=False))
    return data | {"cached": False}


def h_garch(q, ticker):
    return garch_for(ticker, _years(q))


def h_vols(q, ticker):
    g = garch_for(ticker, _years(q))
    vs = vol_state(g["dates"], g["vol"])
    p = g["params"]
    return {"ticker": g["ticker"], "years": g["years"], "source": g["source"], "as_of": g["as_of"], "first": g["first"],
            "dates": g["dates"], "vol": g["vol"], "params": p, "percentile": g["percentile"], "cached": g["cached"],
            "computed_at": g["computed_at"], **vs,
            "rule": {"pt": "Calmo: σ abaixo do percentil 50 do histórico; Transição: entre p50 e p85; Estresse: acima de p85 "
                           "(limiares de toda a amostra).",
                     "en": "Calm: σ below the 50th percentile of its history; Transition: p50 to p85; Stress: above p85 "
                           "(full-sample thresholds)."}}


ROUTES_GET = [
    (r"^/api/garch/([A-Za-z0-9._^=\-]+)$", h_garch),
    (r"^/api/vols/([A-Za-z0-9.\-^]+)$", h_vols),
]
