"""ERA — portfolios optimised for the economic cycle (an AI of the KRNS family, its own function and panel).

Monthly total returns (quantdata: proceeds reinvested, USD assets in BRL at PTAX) split by the OECD CLI phase that was
known at the time (cycles.py's quadrant rule: expansion, slowdown, recession, recovery; the CLI of month m steers the
weights held in m + 2, as it is published around m + 1). Per phase: each asset's annualised return, volatility and
Sharpe over the CDI, and the maximum-Sharpe / minimum-variance / risk-parity / equal-weight portfolios from
optimiser.py's solvers (μ and Σ annualised ×12, Ledoit–Wolf or sample Σ, a cap per asset). The portfolio for the phase
in force now, and a walk-forward back-test: each month, weights from earlier months only — the months that had the same
known phase (all earlier months while that phase is rare) vs every earlier month (static max Sharpe) vs equal weight vs
the CDI, rebalanced monthly with a cost on turnover. The month in progress is left out (no month-end yet).
"""

import math
from datetime import date

from . import macroseries
from .kvcache import cached
from .net import SourceError

# Asset classes with ≥ 10 years of history in the sources (B3 fixed-income ETFs only have months there): Brazilian
# equities, dividend payers, the S&P 500 in BRL, gold in BRL (PTAX) and the dollar. Cash (CDI) is the risk-free rate.
ERA_DEFAULT = ["BOVA11", "DIVO11", "IVVB11", "GOLD.CMD", "USDBRL.FX"]
ERA_NAMES = {"BOVA11": "Ibovespa (ETF)", "DIVO11": "Dividendos BR (ETF)", "IVVB11": "S&P 500 em R$ (ETF)", "GOLD.CMD": "Ouro (em R$)",
             "USDBRL.FX": "Dólar (USDBRL)", "SMAL11": "Small caps BR (ETF)"}
ERA_COUNTRIES = ("BRA", "USA", "CHN", "G7")
ERA_LAG = 2            # the CLI of month m is published around m+1: it can set the weights held in month m+2
ERA_MIN_PHASE = 12     # months of a phase before its own estimates are used (else every past month)
ERA_WARMUP = 24        # months before the walk-forward back-test starts
ERA_MAX_ASSETS = 12
ERA_TTL = 12 * 3600
PHASE_ORDER = ("recovery", "expansion", "slowdown", "recession")


def month_ends(dates: list[str], values: list[float]) -> dict[str, float]:
    """{YYYY-MM: the month's last value} (dates ascending)."""
    out: dict[str, float] = {}
    for d, v in zip(dates, values):
        if v is not None and v > 0:
            out[d[:7]] = v
    return out


def monthly_returns(me: dict[str, float]) -> dict[str, float]:
    """{YYYY-MM: simple return from the previous month's end}; a gap month breaks the chain (no return for it)."""
    ms = sorted(me)
    out = {}
    for a, b in zip(ms, ms[1:]):
        if _next_month(a) == b:
            out[b] = me[b] / me[a] - 1
    return out


def _next_month(m: str, k: int = 1) -> str:
    y, mo = int(m[:4]), int(m[5:7]) + k
    while mo > 12:
        y, mo = y + 1, mo - 12
    while mo < 1:
        y, mo = y - 1, mo + 12
    return f"{y:04d}-{mo:02d}"


def cycle_history(code: str) -> tuple[dict[str, str], dict]:
    """{YYYY-MM: phase} of a country's OECD CLI (cycles.py's quadrant rule) and its provenance. FRED's API when keyed,
    its public CSV otherwise."""
    from . import cycles
    from .sources import fred
    sid = next(c[1] for c in cycles.COUNTRIES if c[0] == code)
    try:
        s = fred.series(sid, cycles.YEARS)
        obs, ing, stale = [(o["date"], o["value"]) for o in s["obs"]], s.get("ingested_at"), bool(s.get("stale"))
    except SourceError:
        obs, ing, stale = macroseries._fred_csv(sid)
    phases = {d[:7]: cycles.phase(x, y) for d, _, x, y in cycles.points(obs)}
    if not phases:
        raise SourceError("FRED", f"{sid}: sem observações do CLI / {sid}: no CLI observations")
    return phases, {"series": f"FRED:{sid}", "source": "OECD CLI via FRED", "ingested_at": ing, "stale": stale}


def known_phase(phases: dict[str, str], month: str, lag: int = ERA_LAG) -> str | None:
    """The phase that could steer the weights held during `month`: the CLI of `lag` months before."""
    return phases.get(_next_month(month, -lag))


def _annual(cols: list[list[float]], cov_method: str) -> tuple[list[float], list[list[float]]]:
    from . import optimiser as O
    mu, cov = O.mean_cov(cols)
    if cov_method == "LW":
        cov, _ = O.ledoit_wolf(cols)
    return [m * 12 for m in mu], [[x * 12 for x in row] for row in cov]


def portfolios(names: list[str], cols: list[list[float]], rf: float, max_w: float, cov_method: str = "LW",
               notes: list[str] | None = None, label: str = "") -> dict:
    """Max Sharpe, min variance, risk parity and equal weight on monthly return columns (annualised ×12).
    Risk parity that does not converge (optimiser.risk_parity raises ArithmeticError) has no answer: RP is
    {"weights": None, …, "error": reason} and a note "<label>: …" goes to notes — never the last iterate or EW under
    the RP name (it is a display column, not a held portfolio: nothing needs a stand-in)."""
    from . import optimiser as O
    n = len(names)
    mu, cov = _annual(cols, cov_method)
    lo, hi = O.bounds(n, max(max_w, 1.0 / n))
    front = O.frontier(mu, cov, lo, hi)
    try:
        rp, rp_error = O.risk_parity(cov), None
    except ArithmeticError as e:
        if type(e) is not ArithmeticError:       # ZeroDivisionError / OverflowError are bugs, not solver outcomes
            raise
        rp, rp_error = None, str(e)
        if notes is not None:
            notes.append(f"{label + ': ' if label else ''}paridade de risco omitida — {e}")
    ws = {"MAXSHARPE": O.max_sharpe(mu, cov, rf, lo, hi, front), "MINVAR": front[0][1], "RP": rp, "EW": [1.0 / n] * n}
    out = {}
    for k, w in ws.items():
        if w is None:
            out[k] = {"weights": None, "ret": None, "vol": None, "sharpe": None, "error": rp_error}
            continue
        s = O.stats(w, mu, cov, rf)
        out[k] = {"weights": {x: round(v, 6) if abs(v) > 1e-9 else 0.0 for x, v in zip(names, w)},
                  "ret": s["ret"], "vol": s["vol"], "sharpe": s["sharpe"]}
    return out


def asset_stats(cols: list[list[float]], rf_m: list[float]) -> list[dict]:
    """Per column: annualised mean return, vol and Sharpe (excess over the CDI of the same months)."""
    out = []
    n = len(rf_m)
    for c in cols:
        if len(c) < 2:
            out.append({"ret": None, "vol": None, "sharpe": None})
            continue
        m = sum(c) / len(c)
        sd = math.sqrt(sum((x - m) ** 2 for x in c) / (len(c) - 1))
        ex = sum(x - r for x, r in zip(c, rf_m)) / n
        out.append({"ret": m * 12, "vol": sd * math.sqrt(12), "sharpe": ex * 12 / (sd * math.sqrt(12)) if sd else None})
    return out


def _curve_stats(rets: list[float], cdi: list[float]) -> dict:
    if not rets:
        return {"cagr": None, "vol": None, "sharpe": None, "max_dd": None, "total": None}
    eq, peak, dd = 1.0, 1.0, 0.0
    for r in rets:
        eq *= 1 + r
        peak = max(peak, eq)
        dd = min(dd, eq / peak - 1)
    m = sum(rets) / len(rets)
    sd = math.sqrt(sum((x - m) ** 2 for x in rets) / (len(rets) - 1)) if len(rets) > 1 else 0.0
    ex = sum(r - c for r, c in zip(rets, cdi)) / len(rets)
    return {"cagr": eq ** (12 / len(rets)) - 1, "vol": sd * math.sqrt(12) if sd else 0.0,
            "sharpe": ex * 12 / (sd * math.sqrt(12)) if sd else None, "max_dd": dd, "total": eq - 1}


def walk_forward(months: list[str], R: dict[str, list[float]], cdi: list[float], phases: dict[str, str], names: list[str],
                 max_w: float, cov_method: str, cost_bps: float = 10.0, warmup: int = ERA_WARMUP,
                 min_phase: int = ERA_MIN_PHASE) -> dict:
    """Each month t ≥ warmup: weights from months before t only — 'era' = max Sharpe on the past months that had the
    same known phase as t (every past month while that phase has fewer than min_phase), 'static' = max Sharpe on every
    past month, 'ew' = equal weight. Cost: cost_bps on the one-way turnover of each rebalance."""
    from . import optimiser as O
    n = len(names)
    lo, hi = O.bounds(n, max(max_w, 1.0 / n))
    cost = cost_bps / 1e4
    out = {k: [] for k in ("era", "static", "ew", "cdi")}
    prev = {"era": None, "static": None, "ew": None}
    used_phase = fallback = 0
    phase_seq = []
    for t in range(warmup, len(months)):
        ph = known_phase(phases, months[t])
        phase_seq.append(ph)
        past = list(range(t))
        same = [s for s in past if ph is not None and known_phase(phases, months[s]) == ph]
        basis = same if len(same) >= min_phase else past
        if basis is same:
            used_phase += 1
        else:
            fallback += 1
        rf_basis = sum(cdi[s] for s in basis) / len(basis) * 12
        rf_all = sum(cdi[s] for s in past) / len(past) * 12
        ws = {}
        for key, idx, rf in (("era", basis, rf_basis), ("static", past, rf_all)):
            mu, cov = _annual([[R[x][s] for s in idx] for x in names], cov_method)
            ws[key] = O.max_sharpe(mu, cov, rf, lo, hi)
        ws["ew"] = [1.0 / n] * n
        for key, w in ws.items():
            r = sum(wi * R[x][t] for wi, x in zip(w, names))
            if prev[key] is not None:
                r -= cost * sum(abs(a - b) for a, b in zip(w, prev[key])) / 2
            out[key].append(r)
            prev[key] = w  # (drift inside the month ignored: monthly rebalance to target)
        out["cdi"].append(cdi[t])
    tested = months[warmup:]
    cdi_t = out["cdi"]
    curves = {}
    for k, rs in out.items():
        eq, c = 1.0, []
        for r in rs:
            eq *= 1 + r
            c.append(round(eq, 5))
        curves[k] = c
    return {"months": tested, "curves": curves, "stats": {k: _curve_stats(v, cdi_t) for k, v in out.items()},
            "phases": phase_seq, "phase_months": used_phase, "fallback_months": fallback, "warmup": warmup, "cost_bps": cost_bps}


def build_era(names: list[str], country: str, max_w: float, cov_method: str, cost_bps: float) -> dict:
    from . import quantdata
    phases, meta = cycle_history(country)
    data, errors, notes = quantdata.load(names, "BRL")
    excluded = dict(errors)
    me = {}
    for t in names:
        if t in data:
            r = monthly_returns(month_ends(data[t]["dates"], data[t]["tr"]))
            if len(r) < ERA_WARMUP + 12:
                excluded[t] = f"histórico curto ({len(r)} meses)"
            else:
                me[t] = r
    names = [t for t in names if t in me]
    if len(names) < 2:
        det = "; ".join(f"{k}: {v}" for k, v in excluded.items()).replace(" / ", " | ")
        raise LookupError("são necessários ao menos 2 ativos com histórico mensal suficiente"
                          + (f" (fora: {det})" if excluded else "")
                          + " / at least 2 assets with enough monthly history are required"
                          + (f" (excluded: {det})" if excluded else ""))
    common = sorted(set.intersection(*(set(me[t]) for t in names)))
    # CDI of each month (BCB SGS 12 accrued), the risk-free rate and the cash line
    first_day = f"{_next_month(common[0], -1)}-01"
    rates = quantdata.cdi_rates(first_day)
    days = sorted(rates)
    cdi_me = month_ends(days, quantdata.cdi_index(days, rates))
    cdi_r = monthly_returns(cdi_me)
    this_month = date.today().isoformat()[:7]  # the month in progress has no month-end yet
    months = [m for m in common if m < this_month and m in cdi_r and known_phase(phases, m) is not None]
    if len(months) < ERA_WARMUP + 12:
        raise LookupError(f"poucos meses em comum entre ativos, CDI e ciclo ({len(months)}; mínimo {ERA_WARMUP + 12}) / too few common months across assets, CDI and cycle ({len(months)}; minimum {ERA_WARMUP + 12})")
    R = {t: [me[t][m] for m in months] for t in names}
    cdi = [cdi_r[m] for m in months]
    rf_all = sum(cdi) / len(cdi) * 12
    # every month's phase known at that time → per-phase behaviour and portfolios
    by_phase = {}
    for ph in PHASE_ORDER:
        idx = [i for i, m in enumerate(months) if known_phase(phases, m) == ph]
        row = {"n": len(idx)}
        cols = [[R[t][i] for i in idx] for t in names]
        row["assets"] = {t: s for t, s in zip(names, asset_stats(cols, [cdi[i] for i in idx]))} if idx else {}
        row["cdi"] = sum(cdi[i] for i in idx) / len(idx) * 12 if idx else None
        if len(idx) >= ERA_MIN_PHASE:
            row["portfolios"] = portfolios(names, cols, row["cdi"], max_w, cov_method, notes, f"fase {ph}")
        else:
            row["portfolios"] = None
        by_phase[ph] = row
    latest = max(phases)
    now_phase = phases[latest]
    run = 0
    m = latest
    while phases.get(m) == now_phase:
        run += 1
        m = _next_month(m, -1)
    all_months = portfolios(names, [R[t] for t in names], rf_all, max_w, cov_method, notes, "todos os meses")
    rec_row = by_phase.get(now_phase) or {}
    if rec_row.get("portfolios"):
        rec, basis = rec_row["portfolios"]["MAXSHARPE"], "phase"
    else:
        rec, basis = all_months["MAXSHARPE"], "all"
    bt = walk_forward(months, R, cdi, phases, names, max_w, cov_method, cost_bps)
    if excluded:
        notes.append("fora: " + "; ".join(f"{k} ({v})" for k, v in excluded.items()))
    return {
        "country": country, "cycle": meta, "phase_now": {"phase": now_phase, "cli_month": latest, "months": run,
                                                         "for_month": _next_month(latest, ERA_LAG)},
        "assets": [{"ticker": t, "name": data[t].get("name") or ERA_NAMES.get(t)} for t in names],
        "since": months[0], "until": months[-1], "n_months": len(months), "rf": rf_all,
        "by_phase": by_phase, "recommended": {**rec, "phase": now_phase, "basis": basis, "method": "MAXSHARPE"},
        "all_months": all_months,
        "backtest": bt, "excluded": excluded, "notes": notes, "max_weight": max(max_w, 1.0 / len(names)), "cov": cov_method,
        "method": ["Retornos mensais de retorno total (proventos reinvestidos; USD em R$ pela PTAX). Cada mês recebe a fase do "
                   f"OECD CLI de {ERA_LAG} meses antes (a que já estava publicada). Carteira = máximo Sharpe (μ e Σ anualizados ×12, "
                   f"Σ {'Ledoit–Wolf' if cov_method == 'LW' else 'amostral'}, teto por ativo) nos meses da mesma fase; backtest "
                   "walk-forward só com meses anteriores, rebalanceamento mensal com custo.",
                   "Monthly total returns (proceeds reinvested; USD in BRL at PTAX). Each month gets the OECD CLI phase of "
                   f"{ERA_LAG} months before (the one already published). Portfolio = maximum Sharpe (μ and Σ annualised ×12, "
                   f"{'Ledoit–Wolf' if cov_method == 'LW' else 'sample'} Σ, cap per asset) on the months of the same phase; "
                   "walk-forward back-test using past months only, monthly rebalance with costs."],
        "caveats": ["Poucos meses por fase: médias instáveis; o máximo Sharpe é muito sensível a μ.",
                    "O ciclo é o OECD CLI (indicador antecedente), não o PIB; fases mudam e podem ser revistas.",
                    "Sem impostos; custos só no giro mensal; viés de sobrevivência (ETFs de hoje)."],
    }


def h_era(q):
    """Era: portfolios optimised for the economic-cycle phase (OECD CLI) — per-phase behaviour of each asset, max-Sharpe
    / min-variance / risk-parity weights per phase, the portfolio for the current phase and a walk-forward back-test
    (cycle-aware vs static max Sharpe vs equal weight vs CDI).

    tickers: comma list (default BOVA11,DIVO11,IVVB11,GOLD.CMD,USDBRL.FX); country: BRA | USA | CHN | G7 (default BRA);
    max: cap per asset in % (default 40); cov: LW | SAMPLE (default LW); cost: bps per rebalance turnover (default 10)."""
    from . import optimiser as O
    names = O.parse_tickers(q.get("tickers")) or list(ERA_DEFAULT)
    if len(names) > ERA_MAX_ASSETS:
        raise ValueError(f"no máximo {ERA_MAX_ASSETS} ativos / at most {ERA_MAX_ASSETS} assets")
    country = (q.get("country") or "BRA").upper()
    if country not in ERA_COUNTRIES:
        raise ValueError(f"country ∈ {', '.join(ERA_COUNTRIES)}")
    max_w = O.parse_pct(q.get("max"), 0.40, "max")
    cov = (q.get("cov") or "LW").upper()
    if cov not in ("LW", "SAMPLE"):
        raise ValueError("cov ∈ LW, SAMPLE")
    raw_cost = q.get("cost") or "10"
    try:
        cost = float(raw_cost)
    except ValueError:
        raise ValueError("cost deve ser um número (bps) / cost must be a number (bps)") from None
    if not 0 <= cost <= 200:
        raise ValueError("cost entre 0 e 200 bps / cost between 0 and 200 bps")
    key = f"era:v1:{','.join(names)}:{country}:{max_w:.4f}:{cov}:{cost:g}"
    data, ing, stale = cached(key, ERA_TTL, lambda: build_era(names, country, max_w, cov, cost))
    return {**data, "computed_at": ing, "stale": stale}


ROUTES_GET = [(r"^/api/era$", h_era)]
