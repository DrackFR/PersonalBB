"""SCEN: scenario shocks on the current LEDGER portfolio through per-holding factor betas, and historical replays.

Factors (each optional, ?factors=IBOV,USD,DI,BRENT,SPX):
  IBOV   Ibovespa points (brapi ^BVSP, stats_api.closes)                       shock in %  (simple return)
  USD    USDBRL PTAX venda (BCB SGS 1, macroseries USDBRL.FX)                  shock in %  (simple return)
  DI     DI1 1-year rate: the 252-business-day vertex of the B3 DI1 curve (curveanalytics: flat-forward on stored DI1
         settlements, brapi Pro) — local history only (~1 year of backfill), so DI narrows the estimation window;
                                                                                 shock in bp (change of the rate)
  BRENT  Brent crude, continuous front-month future (brapi BZ=F; FRED EIA spot fallback), in US$  shock in %
  SPX    S&P 500 index (brapi ^GSPC), in US$                                    shock in %
Estimation: for each holding, OLS of its returns (BRL; USD holdings converted at PTAX, as RISK) on the factor
moves — returns for price factors, the rate change (decimal) for DI — over the dates every series traded inside the
window (?window=1Y|2Y|3Y, default 2Y), daily (?freq=D) or weekly (?freq=W, default: last close of each ISO week —
B3, PTAX (≈13h), Brent and the S&P close at different times, so daily betas to the foreign factors are biased toward
zero; weekly returns absorb most of that asynchrony). Multiple regression with an intercept, classical t-stats, R²
and residual vol (annualised). A holding needs ≥ 40 weekly / 120 daily common observations.
Scenario P&L of a holding = market value × Σ_k β_k × shock_k (no intercept: a scenario is an instantaneous move;
DI shock in bp ÷ 10 000). The portfolio total adds the modelled holdings; holdings without a model are listed with no
P&L (never assumed). Linear and static: no convexity (options), no correlation change, no second-round effects.
Historical scenarios replay the factors' actual moves between two closes (last close on or before each date) through
today's betas, next to the realised return of each holding over the same window when it has prices there (then the
P&L of today's quantities at that return). A factor without data in the window (DI before the local DI1 history) is
left out and named.
"""

import hashlib
import math
import time
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from . import kvcache
from .stats import resample_last, since_for

FACTORS = [  # id, pt, en, kind (ret|diff), unit of the shock
    ("IBOV", "Ibovespa", "Ibovespa", "ret", "%"),
    ("USD", "Dólar (USDBRL PTAX)", "US dollar (USDBRL PTAX)", "ret", "%"),
    ("DI", "DI1 1 ano (vértice 252 DU)", "DI1 1-year (252 bd vertex)", "diff", "bp"),
    ("BRENT", "Petróleo Brent (US$)", "Brent crude (US$)", "ret", "%"),
    ("SPX", "S&P 500 (US$)", "S&P 500 (US$)", "ret", "%"),
]
FIDS = [f[0] for f in FACTORS]
KIND = {f[0]: f[3] for f in FACTORS}
WINDOWS = {"1Y": "1Y", "2Y": "2Y", "3Y": "3Y"}
FREQS = {"D": 252, "W": 52}
MIN_OBS = {"D": 120, "W": 40}
PRESETS = [  # id, pt, en, shocks (% for price factors, bp for DI)
    ("BRRISK", "Risco Brasil", "Brazil risk", {"IBOV": -10, "USD": 8, "DI": 150}),
    ("CMDTY", "Queda de commodities", "Commodity slump", {"BRENT": -20, "IBOV": -5, "USD": 3}),
    ("RATES", "Choque de juros", "Rates shock", {"DI": 200, "IBOV": -6, "USD": 3}),
    ("GLOBAL", "Aversão global a risco", "Global risk-off", {"SPX": -15, "IBOV": -12, "USD": 10, "BRENT": -15, "DI": 75}),
    ("RISKON", "Rali de risco", "Risk-on rally", {"SPX": 5, "IBOV": 8, "USD": -5, "DI": -75}),
]
HISTORICAL = [  # id, pt, en, start close, end close
    ("GFC08", "Crise de 2008 (pico → fundo)", "2008 crisis (peak → trough)", "2008-05-20", "2008-10-27"),
    ("JOESLEY", "Joesley Day (17→18/05/2017)", "Joesley Day (May 17→18, 2017)", "2017-05-17", "2017-05-18"),
    ("TRUCK18", "Greve dos caminhoneiros 2018", "2018 truckers' strike", "2018-05-15", "2018-06-18"),
    ("COVID", "Covid-19 (fev → mar 2020)", "Covid-19 (Feb → Mar 2020)", "2020-02-19", "2020-03-23"),
    ("FED22", "Aperto do Fed 2022 (jan → out)", "2022 Fed tightening (Jan → Oct)", "2022-01-03", "2022-10-12"),
    ("FISC24", "Estresse fiscal BR 2024 (set → dez)", "Brazil fiscal stress 2024 (Sep → Dec)", "2024-09-30", "2024-12-18"),
]
DI_VERTEX = 2          # curveanalytics.VERTICES index of the 252-DU vertex ("1A")
HIST_YEARS = 20        # history asked of the macro series for the replays (their default window is 10 years)
CACHE_TTL = 3 * 3600


# ---------------------------------------------------------------- pure statistics

def moves(levels: dict[str, float], kind: str) -> dict[str, float]:
    """Period moves between consecutive dates: simple returns (ret) or differences (diff)."""
    ds = sorted(d for d, v in levels.items() if v is not None and (kind == "diff" or v > 0))
    if kind == "diff":
        return {b: levels[b] - levels[a] for a, b in zip(ds, ds[1:])}
    return {b: levels[b] / levels[a] - 1 for a, b in zip(ds, ds[1:])}


def align(y: dict[str, float], factors: dict[str, dict[str, float]], freq: str, since: str) -> tuple[list[str], list[float], dict[str, list[float]]]:
    """Dates (≥ since) the holding and every factor have a level, resampled (last level per ISO week for W), and the
    moves between consecutive kept dates: (dates of the moves, holding returns, {factor: moves})."""
    common = {d for d, v in y.items() if d >= since and v}
    for lv in factors.values():
        common &= {d for d, v in lv.items() if v is not None}
    keep = sorted(resample_last({d: 1.0 for d in common}, freq)) if freq != "D" else sorted(common)
    ys = moves({d: y[d] for d in keep}, "ret")
    xs = {k: moves({d: lv[d] for d in keep}, KIND.get(k, "ret")) for k, lv in factors.items()}
    dates = keep[1:]
    return dates, [ys[d] for d in dates], {k: [m[d] for d in dates] for k, m in xs.items()}


def solve(A: list[list[float]], b: list[float]) -> list[float] | None:
    """Gaussian elimination with partial pivoting; None when singular."""
    n = len(A)
    M = [row[:] + [bb] for row, bb in zip(A, b)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(M[r][c]))
        if abs(M[p][c]) < 1e-18:
            return None
        M[c], M[p] = M[p], M[c]
        for r in range(c + 1, n):
            f = M[r][c] / M[c][c]
            if f:
                for k in range(c, n + 1):
                    M[r][k] -= f * M[c][k]
    x = [0.0] * n
    for r in range(n - 1, -1, -1):
        x[r] = (M[r][n] - sum(M[r][k] * x[k] for k in range(r + 1, n))) / M[r][r]
    return x


def ols(y: list[float], cols: list[list[float]], per_year: int) -> dict | None:
    """y = a + Σ b_k x_k. Coefficients (a first), classical standard errors / t, R², adjusted R², residual vol
    annualised (√(s² · per_year)). None when there are too few observations or the design is singular."""
    n, k = len(y), len(cols) + 1
    if n <= k + 2:
        return None
    X = [[1.0] + [c[t] for c in cols] for t in range(n)]
    XtX = [[sum(r[i] * r[j] for r in X) for j in range(k)] for i in range(k)]
    Xty = [sum(r[i] * yy for r, yy in zip(X, y)) for i in range(k)]
    beta = solve(XtX, Xty)
    if beta is None:
        return None
    inv_diag = []
    for i in range(k):
        e = solve(XtX, [1.0 if j == i else 0.0 for j in range(k)])
        if e is None:
            return None
        inv_diag.append(e[i])
    res = [yy - sum(b * x for b, x in zip(beta, r)) for r, yy in zip(X, y)]
    ssr = sum(e * e for e in res)
    my = sum(y) / n
    sst = sum((a - my) ** 2 for a in y)
    s2 = ssr / (n - k)
    se = [math.sqrt(max(0.0, s2 * v)) for v in inv_diag]
    r2 = 1 - ssr / sst if sst else None
    return {"coef": beta, "se": se, "t": [b / s if s else None for b, s in zip(beta, se)], "r2": r2,
            "r2_adj": 1 - (1 - r2) * (n - 1) / (n - k) if r2 is not None else None, "n": n,
            "resid_vol": math.sqrt(s2 * per_year), "vol": math.sqrt(sst / (n - 1) * per_year) if n > 1 else None}


def shock_units(shocks: dict[str, float]) -> dict[str, float]:
    """User shocks (% for price factors, bp for DI) → model units (decimal return / decimal rate change)."""
    return {k: (v / 10000 if KIND.get(k) == "diff" else v / 100) for k, v in shocks.items() if v is not None}


def scenario_pnl(models: list[dict], shocks: dict[str, float]) -> dict:
    """models: [{ticker, mv, betas: {factor: β} | None}]; shocks in model units. P&L per holding and the total."""
    rows, total, mv_mod, mv_all = [], 0.0, 0.0, 0.0
    for m in models:
        mv_all += m["mv"]
        if not m.get("betas"):
            rows.append({"ticker": m["ticker"], "ret": None, "pnl": None, "contrib": {}})
            continue
        contrib = {k: b * shocks.get(k, 0.0) for k, b in m["betas"].items()}
        r = sum(contrib.values())
        rows.append({"ticker": m["ticker"], "ret": r, "pnl": r * m["mv"], "contrib": {k: v * m["mv"] for k, v in contrib.items()}})
        total += r * m["mv"]
        mv_mod += m["mv"]
    return {"rows": rows, "pnl": total, "ret_modelled": total / mv_mod if mv_mod else None,
            "ret_total": total / mv_all if mv_all else None, "coverage": mv_mod / mv_all if mv_all else None}


def level_on(levels: dict[str, float], day: str) -> tuple[str, float] | None:
    """(date, level) of the last observation on or before day."""
    ds = sorted(levels)
    i = bisect_right(ds, day) - 1
    return (ds[i], levels[ds[i]]) if i >= 0 else None


def window_move(levels: dict[str, float], start: str, end: str, kind: str, max_gap: int = 7) -> float | None:
    """Move between the closes on/before start and end; None when the series has no observation within max_gap
    calendar days before start (no history there) or before end."""
    a, b = level_on(levels, start), level_on(levels, end)
    if not a or not b:
        return None
    if (date.fromisoformat(start) - date.fromisoformat(a[0])).days > max_gap or (date.fromisoformat(end) - date.fromisoformat(b[0])).days > max_gap:
        return None
    if kind == "diff":
        return b[1] - a[1]
    return b[1] / a[1] - 1 if a[1] else None


# ---------------------------------------------------------------- data

def _di_levels() -> tuple[dict[str, float], str]:
    """{session: 1-year DI1 rate (decimal)} from the stored DI1 settlements."""
    from . import curveanalytics
    hist = curveanalytics.history(curveanalytics._stored_di_bars())
    return ({r["date"]: r["rates"][DI_VERTEX] / 100 for r in hist if r["rates"][DI_VERTEX] is not None},
            "B3 DI1 (brapi Pro) — histórico local, vértice 252 DU")


def _macro(tid: str) -> tuple[dict[str, float], str]:
    from .app import h_prices     # lazy: app imports this module
    d = h_prices({"years": str(HIST_YEARS)}, tid)
    return {b["date"]: (b.get("adj_close") or b["close"]) for b in d["bars"] if b.get("close")}, " + ".join(d.get("sources") or [])


def factor_levels(ids: list[str]) -> tuple[dict[str, dict[str, float]], dict[str, str], dict[str, str]]:
    """({factor: {date: level}}, {factor: source}, {factor: error})."""
    from . import stats_api
    fetch = {"IBOV": lambda: stats_api.closes("^BVSP"), "USD": lambda: _macro("USDBRL.FX"), "DI": _di_levels,
             "BRENT": lambda: _macro("BRENT.CMD"), "SPX": lambda: stats_api.closes("^GSPC")}

    def one(k):
        try:
            return k, fetch[k](), None
        except Exception as e:
            return k, None, str(e)
    with ThreadPoolExecutor(max_workers=5) as pool:
        got = list(pool.map(one, ids))
    lv = {k: v[0] for k, v, _ in got if v and v[0]}
    src = {k: v[1] for k, v, _ in got if v and v[0]}
    err = {k: e or "sem dados / no data" for k, v, e in got if not (v and v[0])}
    return lv, src, err


# ---------------------------------------------------------------- analysis

def estimate(priced: list[dict], closes: dict[str, dict[str, float]], levels: dict[str, dict[str, float]],
             use: list[str], freq: str, since: str) -> tuple[list[str], list[dict], list[str]]:
    """Factors kept (enough overlap with the price factors), per-holding models and notes."""
    notes = []
    keep = list(use)
    base = [k for k in keep if k != "DI"]
    if "DI" in keep:
        probe = {k: levels[k] for k in base} | {"DI": levels["DI"]}
        anchor = levels[base[0]] if base else levels["DI"]
        n_di = len(align(anchor, probe, freq, since)[0])
        if n_di < MIN_OBS[freq]:
            keep.remove("DI")
            first = min(levels["DI"]) if levels["DI"] else None
            notes.append({"pt": f"DI fora do modelo: só {n_di} observações em comum (mínimo {MIN_OBS[freq]}); histórico DI1 "
                                f"local desde {first or '—'} — abra CURVE BR e baixe o histórico (refresh) para incluí-lo.",
                          "en": f"DI left out of the model: only {n_di} common observations (minimum {MIN_OBS[freq]}); local "
                                f"DI1 history since {first or '—'} — open CURVE BR and download the history (refresh) to include it."})
        else:
            first = min(d for d in levels["DI"] if d >= since) if any(d >= since for d in levels["DI"]) else None
            if first and first > since:
                notes.append({"pt": f"Janela limitada pelo histórico DI1 local: desde {first} (sem DI, use os demais fatores "
                                    "para a janela inteira).",
                              "en": f"Window limited by the local DI1 history: since {first} (drop DI to use the other factors "
                                    "over the whole window)."})
    models = []
    for h in priced:
        t = h["ticker"]
        row = {"ticker": t, "mv": h["mv"], "weight": h.get("weight"), "currency": h["currency"], "betas": None}
        if not keep:
            row["reason"] = {"pt": "nenhum fator disponível", "en": "no factor available"}
            models.append(row)
            continue
        dates, y, xs = align(closes[t], {k: levels[k] for k in keep}, freq, since)
        row.update(n=len(dates), start=dates[0] if dates else None, end=dates[-1] if dates else None)
        if len(dates) < MIN_OBS[freq]:
            row["reason"] = {"pt": f"poucas observações em comum ({len(dates)}; mínimo {MIN_OBS[freq]})",
                             "en": f"too few common observations ({len(dates)}; minimum {MIN_OBS[freq]})"}
            models.append(row)
            continue
        reg = ols(y, [xs[k] for k in keep], FREQS[freq])
        if reg is None:
            row["reason"] = {"pt": "regressão singular (série sem variação?)", "en": "singular regression (constant series?)"}
            models.append(row)
            continue
        row.update(betas=dict(zip(keep, reg["coef"][1:])), t=dict(zip(keep, reg["t"][1:])),
                   se=dict(zip(keep, reg["se"][1:])), alpha=reg["coef"][0], r2=reg["r2"], r2_adj=reg["r2_adj"],
                   resid_vol=reg["resid_vol"], vol=reg["vol"])
        models.append(row)
    return keep, models, notes


def historical(models: list[dict], closes: dict, levels: dict[str, dict[str, float]], keep: list[str]) -> list[dict]:
    out = []
    for sid, pt, en, a, b in HISTORICAL:
        mv = {k: window_move(lv, a, b, KIND[k]) for k, lv in levels.items()}
        avail = {k: v for k, v in mv.items() if v is not None and k in keep}
        missing = [k for k in keep if mv.get(k) is None]
        model = scenario_pnl(models, avail)
        ok = bool(avail) and bool(model["coverage"])
        realised, n_real, mv_real = 0.0, 0, 0.0
        per = {}
        for m in models:
            r = window_move(closes.get(m["ticker"]) or {}, a, b, "ret")
            per[m["ticker"]] = r
            if r is not None:
                realised += r * m["mv"]
                n_real += 1
                mv_real += m["mv"]
        out.append({"id": sid, "pt": pt, "en": en, "start": a, "end": b, "moves": mv, "missing_factors": missing,
                    "model_pnl": model["pnl"] if ok else None, "model_ret": model["ret_total"] if ok else None,
                    "model_coverage": model["coverage"], "model_rows": model["rows"],
                    "realised_pnl": realised if n_real else None, "realised_ret": realised / mv_real if mv_real else None,
                    "realised_n": n_real, "realised_coverage": mv_real / sum(m["mv"] for m in models) if models else None,
                    "realised_by": per})
    return out


def _parse_factors(q) -> list[str]:
    """All five when the parameter is absent; an explicit empty selection is an error (never silently all five)."""
    raw = q.get("factors")
    raw = (",".join(FIDS) if raw is None else raw).upper().replace(" ", ",")
    ids = [x for x in raw.split(",") if x]
    if not ids:
        raise ValueError("nenhum fator selecionado / no factor selected")
    bad = [x for x in ids if x not in FIDS]
    if bad:
        raise ValueError(f"fatores desconhecidos: {', '.join(bad)} (use {', '.join(FIDS)}) / unknown factors: {', '.join(bad)} (use {', '.join(FIDS)})")
    return [f for f in FIDS if f in ids]


def _parse_shocks(q) -> dict[str, float]:
    out = {}
    for k in FIDS:
        v = q.get(k.lower())
        if v not in (None, ""):
            try:
                x = float(str(v).replace(",", "."))
            except ValueError:
                raise ValueError(f"choque {k} inválido: {v} / invalid shock {k}: {v}") from None
            if not math.isfinite(x) or abs(x) > (1000 if KIND[k] == "diff" else 90):
                raise ValueError(f"choque {k} fora do intervalo / shock {k} out of range")
            out[k] = x
    return out


def h_scen(q):
    from .exposure import load_book
    t0 = time.time()
    window = (q.get("window") or "2Y").upper()
    if window not in WINDOWS:
        raise ValueError(f"window ∈ {list(WINDOWS)}")
    freq = (q.get("freq") or "W").upper()
    if freq not in FREQS:
        raise ValueError("freq ∈ D, W")
    use = _parse_factors(q)
    shocks = _parse_shocks(q)
    book = load_book()
    if book["empty"]:
        return {"empty": True, "excluded": book["excluded"]}
    if not book["priced"]:
        raise LookupError("nenhuma posição com preço / no position with a price")
    levels, sources, ferr = factor_levels(FIDS)
    usable = [k for k in use if k in levels]
    since = since_for(window)
    sig = "|".join(f"{h['ticker']}:{h['qty']:.6g}:{h['price_date']}" for h in book["priced"])
    key = f"scen:v2:{window}:{freq}:{','.join(usable)}:{date.today().isoformat()}:{hashlib.sha1(sig.encode()).hexdigest()[:12]}"
    est, _, _ = kvcache.cached(key, CACHE_TTL, lambda: dict(zip(("keep", "models", "notes"),
                                                                  estimate(book["priced"], book["closes"], levels, usable, freq, since))))
    keep, models, notes = est["keep"], est["models"], list(est["notes"])
    if "DI" in use and "DI" not in levels:
        notes.insert(0, {"pt": "DI fora do modelo: nenhum ajuste DI1 guardado localmente (o histórico vem do CURVE BR — abra-o "
                               "e use refresh para baixar ~1 ano de contratos; exige token brapi Pro).",
                         "en": "DI left out of the model: no DI1 settlements stored locally (the history comes from CURVE BR — "
                               "open it and use refresh to download ~1 year of contracts; needs a brapi Pro token)."})
    for m in models:
        h = next(p for p in book["priced"] if p["ticker"] == m["ticker"])
        m["mv"], m["weight"] = h["mv"], h["weight"]
    hist = historical(models, book["closes"], levels, keep)
    mods = [m for m in models if m.get("betas")]
    port_beta = {k: sum((m["weight"] or 0) * m["betas"][k] for m in mods) for k in keep}
    out = {
        "as_of": date.today().isoformat(), "value": book["value"], "window": window, "freq": freq, "since": since,
        "factors": [{"id": f, "pt": pt, "en": en, "kind": kind, "unit": unit, "used": f in keep, "requested": f in use,
                     "source": sources.get(f), "error": ferr.get(f),
                     "first": min(levels[f]) if f in levels else None, "last": max(levels[f]) if f in levels else None,
                     "last_level": levels[f][max(levels[f])] if f in levels else None}
                    for f, pt, en, kind, unit in FACTORS],
        "used": keep, "models": models, "portfolio_beta": port_beta,
        "coverage": sum(m["mv"] for m in mods) / book["value"] if book["value"] else None,
        "presets": [{"id": i, "pt": pt, "en": en, "shocks": s} for i, pt, en, s in PRESETS],
        "historical": hist, "notes": notes,
        "unpriced": book["unpriced"], "errors": book["errors"], "excluded": book["excluded"], "fx_note": book["fx_note"],
        "seconds": round(time.time() - t0, 1),
    }
    if shocks:
        out["shocks"] = shocks
        out["scenario"] = scenario_pnl(models, shock_units({k: v for k, v in shocks.items() if k in keep}))
        out["shocks_ignored"] = [k for k in shocks if k not in keep]
    return out


ROUTES_GET = [(r"^/api/scen$", h_scen)]
