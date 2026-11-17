"""ATLAS — macro → equity map (an AI of the KRNS family, its own function and panel).

Which stocks and sectors OUTSIDE the portfolio move with rates, the dollar, oil and the US market, and how they behaved
in each phase of the economic cycle. SCEN does the same regression for the LEDGER holdings only; ATLAS runs it on a
universe (a B3 index preset — today's members, top MAX_NAMES by weight — or a list of up to MAX_NAMES tickers).

Factors: SCEN's set (scenarios.FACTORS, levels from scenarios.factor_levels): IBOV (market), USD (USDBRL PTAX), DI (rate),
BRENT, SPX. Price factors enter as simple returns; the rate enters as its CHANGE IN PERCENTAGE POINTS (1 pp = 100 bp).
The rate is the 1-year DI1 vertex (SCEN's local DI1 history) when that history covers the whole window; otherwise the
CDI overnight rate (BCB SGS 12, annualised, ≈ Selic: the policy rate, which only moves on Copom decisions) — the
payload names which one was used.

(a) Per stock: joint OLS of its total returns (proceeds reinvested, quantdata; USD stocks in BRL at PTAX) on the five
    factor moves, with an intercept, over the dates every series has a level inside the window (weekly = last level of
    each ISO week, default; daily optional), as scenarios.align does. Coefficients, classical and Newey–West HAC standard
    errors (Bartlett kernel, L = ⌊4 (n/100)^(2/9)⌋, nefin.ols), t from the HAC errors, R², observations, sample dates.
(b) A joint regression's slope on a non-market factor IS the partial sensitivity after the market (and after the other
    factors): the stock's response to that factor holding IBOV fixed.
(c) Monthly total returns over CYCLE_YEARS, minus the CDI of the month, split by the OECD CLI phase known at the time
    (era.known_phase: the CLI of 2 months before, already published) — mean excess return, hit rate (share of months
    above the CDI), months per phase, "few" when a phase has fewer than MIN_PHASE months.
Sectors (B3's classification, sectorgroups / members): median beta and the share of names with |t_HAC| > 2, per factor;
median mean excess return per phase. "What a move implies": β × σ for a 1-σ move of each factor (σ of that factor's
moves at the regression frequency over the window). Now: each factor's last 1-month move in units of its monthly σ, the
implied move of each stock for that move (β × move), and the cycle phase in force.

Cost: one quantdata.series per name (cached 12 h each, 6 in parallel), five factor series (cached by their modules), the
CLI (FRED, cached), the CDI (BCB SGS 12) and the index members (B3, cached 6 h). The regressions run through the Rust
twin of nefin.ols when the extension is built (_ols; 60 names × 10 years daily: 4.0 s in Python, 0.6 s with it, the
rest being scenarios.align). A cold
run over 40 names is bounded by the 40 price histories (~20–60 s on a cold cache, seconds once the series are cached);
the assembled payload is cached ATLAS_TTL per universe/country/window/frequency/day.
"""

import hashlib
import math
import time
from datetime import date, timedelta
from statistics import median

from . import era, native, scenarios
from .kvcache import cached
from .stats import resample_last

PRESETS = [  # B3 index code (members.INDEXES), pt, en
    ("IBXL", "IBrX 50", "IBrX 50"),
    ("IBOV", "Ibovespa (40 maiores)", "Ibovespa (top 40)"),
    ("IDIV", "Dividendos (IDIV)", "Dividends (IDIV)"),
    ("SMLL", "Small Cap (40 maiores)", "Small Cap (top 40)"),
    ("IFNC", "Financeiro (IFNC)", "Financials (IFNC)"),
    ("IMAT", "Materiais Básicos (IMAT)", "Basic Materials (IMAT)"),
    ("ICON", "Consumo (ICON)", "Consumer (ICON)"),
    ("IEEX", "Energia Elétrica (IEE)", "Electric Utilities (IEE)"),
    ("UTIL", "Utilidade Pública (UTIL)", "Utilities (UTIL)"),
    ("INDX", "Industrial (INDX)", "Industrials (INDX)"),
    ("IMOB", "Imobiliário (IMOB)", "Real Estate (IMOB)"),
]
PRESET_IDS = [p[0] for p in PRESETS]
DEFAULT_PRESET = "IBXL"
MAX_NAMES = 40
COUNTRIES = era.ERA_COUNTRIES          # BRA, USA, CHN, G7 — the CLI used for the phases
FREQS = scenarios.FREQS                # D 252, W 52
MIN_OBS = scenarios.MIN_OBS            # D 120, W 40
YEARS_MIN, YEARS_MAX, YEARS_DEFAULT = 1, 5, 3
CYCLE_YEARS = 10                       # months of history for the phase table (a 3-year window has ~9 months per phase)
MIN_PHASE = era.ERA_MIN_PHASE          # 12 months
T_SIG = 2.0
ATLAS_TTL = 12 * 3600
LENS = {"IBOV": "market", "DI": "rates", "USD": "dollar", "BRENT": "oil", "SPX": "us"}
FACTOR_NAMES = {f[0]: (f[1], f[2]) for f in scenarios.FACTORS}
FACTOR_NAMES["DI"] = ("Juros: DI1 1 ano (variação em p.p.)", "Rates: DI1 1-year (change in pp)")
SELIC_NAMES = ("Juros: CDI/Selic (variação em p.p.)", "Rates: CDI/Selic (change in pp)")


# ---------------------------------------------------------------- pure statistics

def _sd(xs: list[float]) -> float | None:
    if len(xs) < 2:
        return None
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def rate_to_pp(levels: dict[str, float]) -> dict[str, float]:
    """Decimal rate levels (0.1475) → percentage points (14.75): their differences are then changes in pp."""
    return {d: v * 100 for d, v in levels.items() if v is not None}


def cdi_annual_pp(rates: dict[str, float]) -> dict[str, float]:
    """{day: CDI annualised in % (pp)} from daily decimal rates (SGS 12): ((1 + r)^252 − 1) × 100."""
    return {d: ((1 + r) ** 252 - 1) * 100 for d, r in rates.items() if r is not None}


def _ols(y: list[float], X: list[list[float]]) -> dict | None:
    """nefin.ols through its Rust twin (native/src/atlas.rs, ols_core) when the extension is built (native.py) and
    the input is in its domain: the kernel returns False where nefin.ols returns None, and None to decline (then
    nefin.ols answers). nefin.ols, optimiser.inverse / solve and nefin.newey_west are the reference: change them
    together with atlas.rs; test_native_atlas checks that they agree exactly."""
    from .nefin import ols
    nat = native.module()
    if nat is not None:
        out = nat.atlas_ols(y, X)
        if out is not None:
            return out or None
    return ols(y, X)


def regress(y_levels: dict[str, float], levels: dict[str, dict[str, float]], keep: list[str], freq: str, since: str) -> dict:
    """Joint OLS of the stock's returns on the factor moves (scenarios.align: common dates, resampled; rate factor
    'DI' as differences, the rest as returns). {ok: True, …} or {ok: False, reason: {pt, en}, n}."""
    dates, y, xs = scenarios.align(y_levels, {k: levels[k] for k in keep}, freq, since)
    n = len(dates)
    if n < MIN_OBS[freq]:
        return {"ok": False, "n": n, "reason": {"pt": f"poucas observações em comum ({n}; mínimo {MIN_OBS[freq]})",
                                                "en": f"too few common observations ({n}; minimum {MIN_OBS[freq]})"}}
    X = [[1.0] + [xs[k][i] for k in keep] for i in range(n)]
    r = _ols(y, X)
    if r is None:
        return {"ok": False, "n": n, "reason": {"pt": "regressão singular (série sem variação?)",
                                                "en": "singular regression (constant series?)"}}
    per = FREQS[freq]
    beta = dict(zip(keep, r["beta"][1:]))
    t_hac = {k: (b / s if s else None) for k, b, s in zip(keep, r["beta"][1:], r["se_nw"][1:])}
    t_ols = {k: (b / s if s else None) for k, b, s in zip(keep, r["beta"][1:], r["se"][1:])}
    sd_y = _sd(y)
    return {"ok": True, "n": n, "start": dates[0], "end": dates[-1], "beta": beta, "t": t_hac, "t_ols": t_ols,
            "se_hac": dict(zip(keep, r["se_nw"][1:])), "lags": r["lags"], "alpha": r["beta"][0],
            "alpha_ann": r["beta"][0] * per, "r2": r["r2"], "r2_adj": r["r2_adj"],
            "vol": sd_y * math.sqrt(per) if sd_y is not None else None,
            "resid_vol": math.sqrt(r["s2"] * per) if r.get("s2") is not None else None}


def factor_sigma(levels: dict[str, dict[str, float]], keep: list[str], freq: str, since: str) -> tuple[dict[str, float | None], int]:
    """σ of each factor's moves at the regression frequency, over the dates every factor has a level (≥ since)."""
    if not keep:
        return {}, 0
    anchor = levels[keep[0]]
    dates, _, xs = scenarios.align(anchor, {k: levels[k] for k in keep}, freq, since)
    return {k: _sd(xs[k]) for k in keep}, len(dates)


def monthly_moves(lv: dict[str, float], kind: str, since: str) -> dict[str, float]:
    """Month-end to month-end moves (returns or differences) from `since` on."""
    me = resample_last({d: v for d, v in lv.items() if d >= since and v is not None}, "M")
    return scenarios.moves(me, kind)


def factor_now(lv: dict[str, float], kind: str, since: str, today: str) -> dict:
    """Last 1-month move (last level vs the level ~30 days before it), σ of monthly moves over the window, z = move/σ."""
    if not lv:
        return {"last_date": None, "move_1m": None, "sigma_m": None, "z_1m": None}
    last = max(lv)
    start = (date.fromisoformat(last) - timedelta(days=30)).isoformat()
    mv = scenarios.window_move(lv, start, last, kind)
    sm = _sd(list(monthly_moves(lv, kind, since).values()))
    return {"last_date": last, "move_1m": mv, "sigma_m": sm, "z_1m": (mv / sm) if mv is not None and sm else None,
            "stale_days": (date.fromisoformat(today) - date.fromisoformat(last)).days}


def assign_phases(months: list[str], phases: dict[str, str]) -> dict[str, str | None]:
    """Each month's phase as known at the time: the CLI of ERA_LAG months before (no look-ahead)."""
    return {m: era.known_phase(phases, m) for m in months}


def phase_stats(mret: dict[str, float], cdi_m: dict[str, float], known: dict[str, str | None]) -> dict[str, dict]:
    """Per phase: months, mean monthly excess return over the CDI, hit rate (share of months above the CDI), few."""
    out = {}
    for ph in era.PHASE_ORDER:
        ex = [mret[m] - cdi_m[m] for m, p in known.items() if p == ph and m in mret and m in cdi_m]
        n = len(ex)
        out[ph] = {"n": n, "mean": sum(ex) / n if n else None, "mean_ann": sum(ex) / n * 12 if n else None,
                   "hit": sum(1 for x in ex if x > 0) / n if n else None, "few": n < MIN_PHASE}
    return out


def sector_summary(stocks: list[dict], keep: list[str]) -> list[dict]:
    """By sector: per factor the median beta and the share of names with |t_HAC| > T_SIG; per phase the median mean
    excess return (phases with enough months only)."""
    groups: dict[str, dict] = {}
    for s in stocks:
        sec = s.get("sector") or {"id": "na", "pt": "Sem setor", "en": "No sector"}
        g = groups.setdefault(sec["id"], {"id": sec["id"], "pt": sec["pt"], "en": sec["en"], "tickers": []})
        g["tickers"].append(s)
    out = []
    for g in groups.values():
        mods = [s for s in g["tickers"] if s.get("beta")]
        fac = {}
        for k in keep:
            bs = [s["beta"][k] for s in mods if s["beta"].get(k) is not None]
            ts = [s["t"][k] for s in mods if s["t"].get(k) is not None]
            fac[k] = {"n": len(bs), "median_beta": median(bs) if bs else None,
                      "share_sig": sum(1 for x in ts if abs(x) > T_SIG) / len(ts) if ts else None}
        phs = {}
        for ph in era.PHASE_ORDER:
            ms = [s["phases"][ph]["mean"] for s in g["tickers"] if s.get("phases") and s["phases"][ph]["mean"] is not None
                  and not s["phases"][ph]["few"]]
            phs[ph] = {"n": len(ms), "median_mean": median(ms) if ms else None}
        out.append({"id": g["id"], "pt": g["pt"], "en": g["en"], "n": len(g["tickers"]), "n_modelled": len(mods),
                    "tickers": [s["ticker"] for s in g["tickers"]], "factors": fac, "phases": phs})
    out.sort(key=lambda g: (-g["n"], g["pt"]))
    return out


# ---------------------------------------------------------------- data

def resolve_universe(q) -> tuple[list[str], dict, dict[str, dict]]:
    """(tickers, universe meta, {ticker: {id, pt, en}} sectors known from the source)."""
    from . import optimiser as O
    raw = q.get("tickers")
    names = O.parse_tickers(raw)
    if names:
        if len(names) > MAX_NAMES:
            raise ValueError(f"no máximo {MAX_NAMES} tickers / at most {MAX_NAMES} tickers")
        return names, {"kind": "tickers", "id": None, "pt": "Lista", "en": "List", "truncated": 0}, {}
    uid = (q.get("universe") or DEFAULT_PRESET).upper().strip()
    if uid not in PRESET_IDS:
        raise ValueError(f"universe ∈ {', '.join(PRESET_IDS)} (ou tickers=A,B,C)")
    from . import marketmap, members
    rows = [r for r in members.members(uid)["rows"] if r.get("ticker")]
    pt, en = next((p[1], p[2]) for p in PRESETS if p[0] == uid)
    sectors = {}
    for r in rows[:MAX_NAMES]:
        sid, spt, sen = marketmap.sector(r.get("sector"))
        sectors[r["ticker"]] = {"id": sid, "pt": spt, "en": sen}
    return ([r["ticker"] for r in rows[:MAX_NAMES]],
            {"kind": "preset", "id": uid, "pt": pt, "en": en, "truncated": max(0, len(rows) - MAX_NAMES)}, sectors)


def _sectors_for(names: list[str], known: dict[str, dict]) -> dict[str, dict]:
    missing = [t for t in names if t not in known]
    out = dict(known)
    if missing:
        try:
            from . import sectorgroups
            out.update(sectorgroups.group_of(missing))
        except Exception:
            pass
    return {t: out.get(t) or {"id": "na", "pt": "Sem setor", "en": "No sector"} for t in names}


def _rate_series(levels: dict, since: str, cdi_rates: dict[str, float]) -> tuple[dict[str, float] | None, str, dict]:
    """(rate levels in pp, which, note). DI1 when its local history covers the window (first point ≤ since + 31 days);
    else the CDI overnight rate annualised (≈ Selic)."""
    di = levels.get("DI")
    if di:
        first = min(di)
        if first <= (date.fromisoformat(since) + timedelta(days=31)).isoformat():
            return rate_to_pp(di), "DI1", {}
        note = {"pt": f"Juros: o histórico DI1 local começa em {first}, depois do início da janela ({since}); usado o CDI "
                      "anualizado (≈ Selic, BCB SGS 12) — muda só nas reuniões do Copom.",
                "en": f"Rates: the local DI1 history starts on {first}, after the window start ({since}); the annualised CDI "
                      "(≈ Selic, BCB SGS 12) is used instead — it only moves on Copom decisions."}
    else:
        note = {"pt": "Juros: sem histórico DI1 local (CURVE BR); usado o CDI anualizado (≈ Selic, BCB SGS 12).",
                "en": "Rates: no local DI1 history (CURVE BR); the annualised CDI (≈ Selic, BCB SGS 12) is used instead."}
    if not cdi_rates:
        return None, "none", note
    return cdi_annual_pp(cdi_rates), "SELIC", note


def build_atlas(names: list[str], sectors_known: dict[str, dict], universe: dict, country: str, years: int, freq: str) -> dict:
    from . import quantdata
    t0 = time.time()
    today = date.today().isoformat()
    this_month = today[:7]
    since = (date.today() - timedelta(days=round(365.25 * years))).isoformat()
    cyc_first = era._next_month(this_month, -(CYCLE_YEARS * 12 + 1))
    notes: list[dict] = []
    # factors (SCEN's loader) and the CDI (risk-free for the phase table; the rate fallback)
    levels, sources, ferr = scenarios.factor_levels(scenarios.FIDS)
    try:
        rates = quantdata.cdi_rates(min(f"{cyc_first}-01", since))
    except Exception as e:
        rates = {}
        notes.append({"pt": f"CDI indisponível ({e}): sem retorno em excesso por fase.",
                      "en": f"CDI unavailable ({e}): no excess return by phase."})
    rate, rate_kind, rnote = _rate_series(levels, since, rates)
    if rnote:
        notes.append(rnote)
    if rate:
        levels["DI"] = rate
        sources["DI"] = sources.get("DI") if rate_kind == "DI1" else "BCB SGS 12 (CDI, anualizado)"
        ferr.pop("DI", None)
    else:
        levels.pop("DI", None)
    keep = [k for k in scenarios.FIDS if k in levels]
    if not keep:
        raise LookupError("nenhum fator macro disponível / no macro factor available: "
                          + "; ".join(f"{k}: {v}" for k, v in ferr.items()))
    for k, e in ferr.items():
        if k not in keep:
            notes.append({"pt": f"Fator {k} fora: {e}", "en": f"Factor {k} left out: {e}"})
    sigma, n_sigma = factor_sigma(levels, keep, freq, since)
    kinds = {k: ("diff" if k == "DI" else "ret") for k in keep}
    now = {k: factor_now(levels[k], kinds[k], since, today) for k in keep}
    # cycle phases (OECD CLI) and the CDI of each month
    try:
        phases, cmeta = era.cycle_history(country)
    except Exception as e:
        phases, cmeta = {}, {"series": None, "source": "OECD CLI via FRED", "error": str(e), "stale": True}
        notes.append({"pt": f"Ciclo indisponível ({e}): sem tabela por fase.", "en": f"Cycle unavailable ({e}): no phase table."})
    cdi_m = {}
    if rates:
        days = sorted(rates)
        cdi_m = era.monthly_returns(era.month_ends(days, quantdata.cdi_index(days, rates)))
    months = [m for m in sorted(cdi_m) if cyc_first < m < this_month]
    known = assign_phases(months, phases) if phases else {}
    # stocks
    data, errors, qnotes = quantdata.load(names, "BRL")
    for n_ in qnotes:
        notes.append({"pt": n_, "en": n_})
    sectors = _sectors_for(names, sectors_known)
    stocks, dropped = [], []
    for tk in names:
        s = data.get(tk)
        if s is None:
            dropped.append({"ticker": tk, "reason": {"pt": f"sem série: {errors.get(tk, 'sem dados')}",
                                                     "en": f"no series: {errors.get(tk, 'no data')}"}})
            continue
        y = {d: v for d, v in zip(s["dates"], s["tr"]) if v}
        reg = regress(y, levels, keep, freq, since)
        if not reg["ok"]:
            dropped.append({"ticker": tk, "reason": reg["reason"], "n": reg["n"]})
            continue
        mret = era.monthly_returns(era.month_ends(s["dates"], s["tr"]))
        row = {"ticker": tk, "name": s.get("name"), "sector": sectors[tk], "currency_note": s.get("fx"),
               "stale": bool(s.get("stale")), **{k: v for k, v in reg.items() if k != "ok"},
               "implied": {k: reg["beta"][k] * sigma[k] if sigma.get(k) is not None else None for k in keep},
               "now": {k: reg["beta"][k] * now[k]["move_1m"] if now[k]["move_1m"] is not None else None for k in keep},
               "phases": phase_stats(mret, cdi_m, known) if known else None,
               "last_price_date": s["dates"][-1] if s["dates"] else None}
        stocks.append(row)
    if not stocks:
        raise LookupError("nenhuma ação com histórico suficiente / no stock with enough history: "
                          + "; ".join(f"{d['ticker']}: {d['reason']['pt']}" for d in dropped[:8]))
    latest = max(phases) if phases else None
    now_phase = phases.get(latest) if latest else None
    run, m = 0, latest
    while m and phases.get(m) == now_phase:
        run += 1
        m = era._next_month(m, -1)
    ph_n = {ph: sum(1 for p in known.values() if p == ph) for ph in era.PHASE_ORDER}
    lags = sorted({s["lags"] for s in stocks})
    rate_label = FACTOR_NAMES["DI"] if rate_kind == "DI1" else SELIC_NAMES
    factors = []
    for fid, pt, en, kind, unit in scenarios.FACTORS:
        nm = rate_label if fid == "DI" else (pt, en)
        factors.append({"id": fid, "lens": LENS[fid], "pt": nm[0], "en": nm[1], "kind": kinds.get(fid, "diff" if fid == "DI" else "ret"),
                        "unit": "pp" if fid == "DI" else "ret", "used": fid in keep, "source": sources.get(fid),
                        "error": ferr.get(fid), "sigma": sigma.get(fid), **(now.get(fid) or {}),
                        "rate_kind": rate_kind if fid == "DI" else None})
    vintage = {"factors": {k: now[k]["last_date"] for k in keep},
               "prices_last": max((s["last_price_date"] for s in stocks if s["last_price_date"]), default=None),
               "cli_month": latest, "cycle_ingested_at": cmeta.get("ingested_at")}
    stale = bool(cmeta.get("stale")) or any(s["stale"] for s in stocks)
    return {
        "universe": universe, "country": country, "years": years, "freq": freq, "since": since, "today": today,
        "presets": [{"id": i, "pt": pt, "en": en} for i, pt, en in PRESETS], "max_names": MAX_NAMES,
        "factors": factors, "used": keep, "rate_kind": rate_kind, "sigma_obs": n_sigma, "t_sig": T_SIG,
        "t_kind": {"pt": f"t de Newey–West (HAC, Bartlett, L = {', '.join(map(str, lags))})",
                   "en": f"Newey–West t (HAC, Bartlett, L = {', '.join(map(str, lags))})"},
        "stocks": stocks, "dropped": dropped, "sectors": sector_summary(stocks, keep),
        "cycle": {**cmeta, "country": country, "lag": era.ERA_LAG, "min_months": MIN_PHASE, "years": CYCLE_YEARS,
                  "since": months[0] if months else None, "until": months[-1] if months else None, "months": ph_n,
                  "phase_now": {"phase": now_phase, "cli_month": latest, "months": run,
                                "for_month": era._next_month(latest, era.ERA_LAG) if latest else None},
                  "phase_this_month": era.known_phase(phases, this_month) if phases else None},
        "vintage": vintage, "stale": stale, "notes": notes, "seconds": round(time.time() - t0, 1),
        "method": {
            "pt": (f"Para cada ação: MQO conjunto dos retornos totais ({'semanais' if freq == 'W' else 'diários'}, proventos "
                   f"reinvestidos; ações em US$ convertidas pela PTAX) sobre os movimentos dos fatores do SCEN — Ibovespa, "
                   f"dólar, Brent e S&P 500 em retorno; juros em variação de pontos percentuais ({'DI1 1 ano' if rate_kind == 'DI1' else 'CDI ≈ Selic'}) — "
                   f"com intercepto, nas datas em que todas as séries têm nível, janela de {years} ano(s). t pelos erros de "
                   "Newey–West (HAC). Num modelo conjunto, o beta de juros, dólar, petróleo ou S&P é a sensibilidade parcial "
                   "depois do mercado (Ibovespa fixo). Movimento implícito = β × σ do fator na amostra. Fases: retornos "
                   f"mensais de {CYCLE_YEARS} anos menos o CDI do mês, cada mês com a fase do OECD CLI de {era.ERA_LAG} meses "
                   f"antes (já publicada); menos de {MIN_PHASE} meses numa fase = poucos."),
            "en": (f"For each stock: joint OLS of its total returns ({'weekly' if freq == 'W' else 'daily'}, proceeds reinvested; "
                   "USD stocks converted at PTAX) on SCEN's factor moves — Ibovespa, the dollar, Brent and the S&P 500 as "
                   f"returns; rates as a change in percentage points ({'DI1 1-year' if rate_kind == 'DI1' else 'CDI ≈ Selic'}) — "
                   f"with an intercept, over the dates every series has a level, {years}-year window. t from Newey–West "
                   "(HAC) errors. In a joint model the beta to rates, the dollar, oil or the S&P is the partial sensitivity "
                   "after the market (Ibovespa held fixed). Implied move = β × the factor's σ in the sample. Phases: "
                   f"{CYCLE_YEARS} years of monthly returns minus the month's CDI, each month with the OECD CLI phase of "
                   f"{era.ERA_LAG} months before (already published); fewer than {MIN_PHASE} months in a phase = too few."),
        },
        "caveats": [
            {"pt": "Betas são instáveis e dependem da amostra: mudam com a janela, a frequência e o regime.",
             "en": "Betas are unstable and sample-dependent: they change with the window, the frequency and the regime."},
            {"pt": "Correlação não é causalidade; fatores correlacionados entre si (Ibovespa, dólar, S&P) dividem o efeito.",
             "en": "Correlation is not causation; factors correlated with each other (Ibovespa, dollar, S&P) share the effect."},
            {"pt": "β × σ é o movimento médio associado, não uma previsão; o erro do modelo (1 − R²) costuma dominar.",
             "en": "β × σ is the average associated move, not a forecast; the model error (1 − R²) usually dominates."},
            {"pt": "Fases do CLI de hoje (revisões da OCDE não são reproduzidas); universo = membros atuais (viés de sobrevivência).",
             "en": "Phases from today's CLI vintage (OECD revisions are not replayed); universe = today's members (survivorship bias)."},
            {"pt": "Não é recomendação de investimento.", "en": "Not an investment recommendation."},
        ],
    }


def _parse(q) -> tuple[str, int, str]:
    country = (q.get("country") or "BRA").upper()
    if country not in COUNTRIES:
        raise ValueError(f"country ∈ {', '.join(COUNTRIES)}")
    raw = q.get("years") or str(YEARS_DEFAULT)
    if not str(raw).isdigit() or not YEARS_MIN <= int(raw) <= YEARS_MAX:
        raise ValueError(f"years deve ser um inteiro entre {YEARS_MIN} e {YEARS_MAX}")
    freq = (q.get("freq") or "W").upper()
    if freq not in FREQS:
        raise ValueError("freq ∈ W, D")
    return country, int(raw), freq


def h_atlas(q):
    """ATLAS: mapa macro → ações — betas de cada ação a juros (variação em p.p.), dólar, Brent, S&P 500 e Ibovespa (MQO
    conjunto, t HAC), o movimento implícito por 1 σ de cada fator, resumo por setor e o retorno em excesso por fase do
    ciclo (OECD CLI já publicado) / ATLAS: macro → equity map — each stock's betas to rates (change in pp), the dollar,
    Brent, the S&P 500 and the Ibovespa (joint OLS, HAC t), the implied move for 1 σ of each factor, a sector summary
    and the excess return by cycle phase (OECD CLI already published).

    universe: IBXL (default) | IBOV | IDIV | SMLL | IFNC | IMAT | ICON | IEEX | UTIL | INDX | IMOB (today's members, top
    40 by weight); tickers: comma list of up to 40 (wins over universe); country: BRA (default) | USA | CHN | G7 (the CLI
    of the phases); years: 1–5 (default 3, regression window); freq: W (default) | D."""
    country, years, freq = _parse(q)
    names, universe, sectors_known = resolve_universe(q)
    sig = hashlib.sha1(",".join(names).encode()).hexdigest()[:12]
    key = f"atlas:v1:{sig}:{country}:{years}:{freq}:{date.today().isoformat()}"
    data, ing, stale = cached(key, ATLAS_TTL, lambda: build_atlas(names, sectors_known, universe, country, years, freq))
    return {**data, "computed_at": ing, "stale": bool(stale or data.get("stale"))}


ROUTES_GET = [(r"^/api/atlas$", h_atlas)]
