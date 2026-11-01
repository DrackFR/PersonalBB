"""FCTR (fatores Brasil): monthly long–short factor returns on B3 stocks built on FACT's panel (factors.panel), in
terciles, with quality and a cap-weighted market, their statistics and correlations, and a security's factor loadings.

Factors (each month-end m ranks the stocks with a valid point-in-time signal; the factor return of month m+1 is the
equal-weighted top third minus the bottom third, total returns, at least 20 ranked stocks, no costs):
  - MKT: Ibovespa (published, total return) − CDI (BCB SGS 12); MKTCW: the market-cap-weighted return of every
    eligible stock in the universe − CDI (a "cap-weighted universe" market);
  - SMB (size): small − big by point-in-time market cap (CVM share counts × class closes);
  - HML (value): high − low book-to-price (parent book equity from the latest DFP/ITR received before m ÷ market cap;
    negative book excluded); EP: high − low earnings yield (TTM parent net income ÷ market cap; losses excluded);
  - WML (momentum 12-1): winners − losers by the total return from m−12 to m−1;
  - LOWVOL: low − high annualised daily volatility over the 365 days to m;
  - QUAL (quality): high − low ROE = TTM parent net income ÷ parent book equity (both received before m; positive
    book only; losses included as low quality).
The universe, the point-in-time rules, the data sources and their limits are FACT's (factors.py docstring): TODAY =
today's most traded stocks (survivorship bias and look-ahead in the membership) or PIT = the companies listed at each
month-end per CVM, delisted ones included, priced by brapi and imported COTAHIST. FACT ranks top/bottom 30%; FCTR uses
terciles (1/3) by default (split=30 gives FACT's legs).
Loadings: a security's monthly total return (quantdata.series; USD assets in BRL at PTAX) in excess of CDI regressed
by OLS on the chosen market (IBOV or CW), SMB, value (HML or EP), WML, LOWVOL and QUAL over the common months (a factor
with too few months is dropped so at least 24 months remain); classical standard errors, alpha annualised × 12, and
36-month rolling betas.
"""

import math

from . import factors as F

WINDOWS = F.WINDOWS
MODES = F.MODES
MIN_MONTHS = 24
ROLL = 36
FACTORS = [  # (id, panel key, pt, en)
    ("MKT", "MKT", "Mercado (Ibovespa − CDI)", "Market (Ibovespa − CDI)"),
    ("MKTCW", "MKTCW", "Mercado ponderado por valor (universo − CDI)", "Cap-weighted market (universe − CDI)"),
    ("SMB", "SMB", "Tamanho SMB (pequenas − grandes)", "Size SMB (small − big)"),
    ("HML", "VALUE", "Valor HML (B/P alto − baixo)", "Value HML (high − low B/P)"),
    ("EP", "EP", "Lucro/preço E/P (alto − baixo)", "Earnings yield E/P (high − low)"),
    ("WML", "MOM", "Momento 12-1 WML (vencedores − perdedores)", "Momentum 12-1 WML (winners − losers)"),
    ("LOWVOL", "LOWVOL", "Baixa volatilidade (baixa − alta)", "Low volatility (low − high)"),
    ("QUAL", "QUAL", "Qualidade ROE (alto − baixo)", "Quality ROE (high − low)"),
]
KEY = {f: k for f, k, _, _ in FACTORS}
COUNT = {"SMB": "n_SMB", "HML": "n_VALUE", "EP": "n_EP", "WML": "n_MOM", "LOWVOL": "n_LOWVOL", "QUAL": "n_QUAL",
         "MKTCW": "n_CW"}


# ---------------------------------------------------------------- pure computation

def p_two_sided(t: float | None, df: float) -> float | None:
    from .events import p_t
    return p_t(t, df) if t is not None and df >= 1 else None


def factor_table(rows: list[dict]) -> dict[str, list[float | None]]:
    """{FCTR id: [monthly return or None per row]} from the panel rows."""
    return {f: [r.get(k) for r in rows] for f, k, _, _ in FACTORS}


def stats(rows: list[dict]) -> list[dict]:
    """Per factor: FACT's summary (n, mean, ann, vol, Sharpe, t, hit, cum, max DD) + two-sided p of the mean, the
    average number of ranked stocks and the first month with a value."""
    out = []
    tab = factor_table(rows)
    for f, _, pt, en in FACTORS:
        xs = [x for x in tab[f] if x is not None]
        s = F.summary(xs)
        cnt = [r[COUNT[f]] for r, x in zip(rows, tab[f]) if x is not None and r.get(COUNT[f]) is not None] if f in COUNT else []
        out.append({"id": f, "pt": pt, "en": en, **s, "p": p_two_sided(s["t"], s["n"] - 1),
                    "avg_stocks": sum(cnt) / len(cnt) if cnt else None,
                    "since": next((r["month"] for r, x in zip(rows, tab[f]) if x is not None), None)})
    return out


def cumulative(rows: list[dict]) -> tuple[dict[str, list[float | None]], dict[str, list[float | None]]]:
    """Growth of 1 (None before the factor's first month) and its drawdown from the running peak."""
    cum, dd = {}, {}
    for f, xs in factor_table(rows).items():
        acc, peak, line, dline, started = 1.0, 1.0, [], [], False
        for x in xs:
            if x is not None:
                started = True
                acc *= 1 + x
                peak = max(peak, acc)
            line.append(acc if started else None)
            dline.append(acc / peak - 1 if started else None)
        cum[f], dd[f] = line, dline
    return cum, dd


def corr_matrix(rows: list[dict]) -> list[list[float | None]]:
    tab = factor_table(rows)
    ids = [f for f, *_ in FACTORS]
    return [[F.corr(tab[a], tab[b]) for b in ids] for a in ids]


def choose_regressors(y: dict[str, float], rows: list[dict], wanted: list[str]) -> tuple[list[str], list[str]]:
    """Regressors with enough common months: drop (never the market) the factor with the fewest months while the
    joint sample is below MIN_MONTHS. Returns (kept, dropped)."""
    keep, dropped = list(wanted), []
    by = {r["month"]: r for r in rows}

    def joint(fs):
        return sum(1 for m in y if m in by and all(by[m].get(KEY[f]) is not None for f in fs))
    while joint(keep) < MIN_MONTHS and len(keep) > 1:
        worst = min(keep[1:], key=lambda f: (sum(1 for m in y if m in by and by[m].get(KEY[f]) is not None), -keep.index(f)))
        keep.remove(worst)
        dropped.append(worst)
    return keep, dropped


def loadings(y: dict[str, float], rows: list[dict], regs: list[str], roll: int = ROLL) -> dict:
    """OLS of y {month: excess return} on the regressors over the common months; rolling `roll`-month betas."""
    by = {r["month"]: r for r in rows}
    months = [m for m in sorted(y) if m in by and all(by[m].get(KEY[f]) is not None for f in regs)]
    out: dict = {"regressors": regs, "n_months": len(months), "since": months[0] if months else None,
                 "until": months[-1] if months else None}
    if len(months) < MIN_MONTHS:
        out["reason"] = f"poucos meses em comum ({len(months)}; mínimo {MIN_MONTHS}) / too few common months"
        return out
    Y = [y[m] for m in months]
    X = [[1.0] + [by[m][KEY[f]] for f in regs] for m in months]
    reg = F.ols(Y, X)
    if not reg:
        out["reason"] = "regressão singular (fatores colineares) / singular regression (collinear factors)"
        return out
    df = reg["n"] - len(regs) - 1
    out["coef"] = [{"factor": f, "beta": b * (12 if f == "ALPHA" else 1), "se": s * (12 if f == "ALPHA" else 1), "t": t,
                    "p": p_two_sided(t, df)}
                   for f, b, s, t in zip(["ALPHA"] + regs, reg["beta"], reg["se"], reg["t"])]
    out.update(r2=reg["r2"], r2_adj=reg["r2_adj"], resid_vol=reg["resid_vol"],
               ann_excess=sum(Y) / len(Y) * 12, vol=_sd(Y) * math.sqrt(12) if len(Y) > 1 else None)
    rolling = []
    if len(months) >= roll + 6:
        for i in range(roll, len(months) + 1):
            r = F.ols(Y[i - roll:i], X[i - roll:i])
            if r:
                rolling.append({"month": months[i - 1], **{f: b for f, b in zip(regs, r["beta"][1:])},
                                "alpha": r["beta"][0] * 12, "r2": r["r2"]})
    out["rolling"] = rolling
    out["roll"] = roll
    out["series"] = [{"month": m, "excess": y[m], "fit": sum(b * x for b, x in zip(reg["beta"], X[k]))} for k, m in enumerate(months)]
    return out


def _sd(xs: list[float]) -> float:
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def security_excess(series: dict, rows: list[dict], month_end: dict[str, str]) -> dict[str, float]:
    """{holding month: total return − CDI} of a security over the panel's months (month-end closes within 7 days)."""
    months = [r["month"] for r in rows]
    keep = set(months) | {F.month_add(m, -1) for m in months}
    pts = F.month_points(series, month_end, keep)
    out = {}
    for r in rows:
        m, prev = r["month"], F.month_add(r["month"], -1)
        if m in pts and prev in pts and pts[prev]["tr"] and r.get("CDI") is not None:
            out[m] = pts[m]["tr"] / pts[prev]["tr"] - 1 - r["CDI"]
    return out


# ---------------------------------------------------------------- HTTP handler

def _choice(q, key, options, default):
    v = (q.get(key) or default).upper()
    if v not in options:
        raise ValueError(f"{key} ∈ {list(options)}")
    return v


def h_fctr(q):
    """Brazilian factor returns (MKT, cap-weighted MKT, SMB, HML, E/P, WML, LOWVOL, QUAL ROE) from B3 stocks in monthly
    long–short terciles, with stats, correlations and, given ?ticker=, the security's factor loadings.

    q: window= 5Y|10Y|15Y|MAX (default 10Y); n= universe size 40–150 (default 100); mode= TODAY|PIT (point-in-time CVM
    universe); split= T3 (terciles, default) | 30 (FACT's 30%/30%); ticker= security for the loadings (B3, index, ETF,
    US in BRL at PTAX); mkt= IBOV|CW market regressor; value= BP|EP value regressor."""
    from . import pitshares, quantdata
    n = max(40, min(int(q.get("n") or 100), 150))
    window = _choice(q, "window", WINDOWS, "10Y")
    mode = _choice(q, "mode", MODES, "TODAY")
    split = _choice(q, "split", ("T3", "30"), "T3")
    mkt = _choice(q, "mkt", ("IBOV", "CW"), "IBOV")
    value = _choice(q, "value", ("BP", "EP"), "BP")
    ticker = (q.get("ticker") or "").strip().upper() or None
    p = F.panel(n, WINDOWS[window], mode)
    allrows = p.get("rows_t3") if split == "T3" else p["rows"]
    if allrows is None:
        raise LookupError("painel de fatores sem terços (cache antigo) / factor panel without terciles (old cache)")
    rows = [r for r in allrows if any(r.get(KEY[f]) is not None for f, *_ in FACTORS if f not in ("MKT", "MKTCW"))]
    if not rows:
        raise LookupError("nenhum mês com ações suficientes para formar os fatores / no month with enough stocks")
    cum, dd = cumulative(rows)
    st = stats(rows)
    out = {
        "n": n, "window": window, "mode": mode, "split": split, "frac": 1 / 3 if split == "T3" else F.TOP_FRAC,
        "since": rows[0]["month"], "until": rows[-1]["month"], "months": len(rows),
        "factors": [f for f, *_ in FACTORS], "names": {f: {"pt": pt, "en": en} for f, _, pt, en in FACTORS},
        "dates": [r["date"] for r in rows], "month_list": [r["month"] for r in rows],
        "returns": factor_table(rows), "cdi": [r.get("CDI") for r in rows], "cum": cum, "drawdown": dd,
        "stats": st, "corr": corr_matrix(rows), "counts": {f: [r.get(c) for r in rows] for f, c in COUNT.items()},
        "universe_size": len(p["universe"]), "pool": p.get("pool"), "local": p.get("local"),
        "coverage": F.coverage_summary(p.get("coverage") or []), "fund_stats": p.get("fund_stats") or {},
        "cotahist": {"years": pitshares.cotahist_years(),
                     "suggest": pitshares.suggest_years(rows[0]["date"], rows[-1]["date"]) if mode == "PIT" else []},
        "errors": p["errors"], "notes": p["notes"] + (p.get("cvm_notes") or []), "seconds": p["seconds"],
        "computed_at": p["computed_at"], "limits": limits(mode, split, st),
    }
    if ticker:
        wanted = ["MKT" if mkt == "IBOV" else "MKTCW", "SMB", "HML" if value == "BP" else "EP", "WML", "LOWVOL", "QUAL"]
        try:
            data, errors, notes = quantdata.load([ticker], "BRL")
            if ticker not in data:
                raise LookupError(errors.get(ticker) or f"{ticker}: sem histórico / no history")
            s = data[ticker]
            y = security_excess(s, rows, p["month_end"])
            regs, dropped = choose_regressors(y, rows, wanted)
            lo = loadings(y, rows, regs)
            lo.update(ticker=ticker, name=s.get("name"), dropped=dropped, wanted=wanted, sources=s.get("sources") or [],
                      notes=notes + (s.get("notes") or []), currency=s.get("currency"), fx=s.get("fx"), stale=bool(s.get("stale")))
            out["loadings"] = lo
        except Exception as e:  # noqa: BLE001 — the factor panel stands on its own
            out["loadings"] = {"ticker": ticker, "error": str(e)}
    return out


def limits(mode: str, split: str, st: list[dict]) -> list[dict]:
    """Honest data limits, bilingual."""
    by = {s["id"]: s for s in st}
    out = []
    if mode == "PIT":
        out.append({"pt": "Universo ponto-no-tempo (CVM: cadastro + FCA, inclusive empresas que saíram da bolsa), ranqueado pela "
                          "liquidez dos 92 dias até cada data. Empresas que saíram só têm preço se o COTAHIST do ano foi "
                          "importado — sem ele, o viés de sobrevivência persiste em parte (ver cobertura). Ações só do COTAHIST "
                          "rendem preço sem proventos; na saída da bolsa o retorno vai até o último negócio.",
                    "en": "Point-in-time universe (CVM cadastro + FCA, delisted companies included), ranked by the 92-day "
                          "liquidity to each date. Delisted companies only have prices if that year's COTAHIST was imported — "
                          "without it survivorship bias partly remains (see coverage). COTAHIST-only stocks earn price "
                          "returns without proceeds; on delisting the return runs to the last trade."})
    else:
        out.append({"pt": "Universo = ações mais negociadas hoje: viés de sobrevivência e look-ahead (empresas que quebraram, "
                          "fecharam o capital ou foram compradas não entram). Use PIT para o universo ponto-no-tempo.",
                    "en": "Universe = today's most traded stocks: survivorship bias and look-ahead (companies that failed, went "
                          "private or were acquired are missing). Use PIT for the point-in-time universe."})
    out.append({"pt": "Dados contábeis (B/P, E/P, ROE) só contam a partir do recebimento na CVM (DT_RECEB) e só existem para "
                      "empresas com código CVM e contagem de ações plausível; antes de 2020 a contagem vem do Formulário de "
                      "Referência (uma foto por ano). Meses sem ações suficientes (< 20 com sinal) ficam vazios.",
                "en": "Accounting data (B/P, E/P, ROE) count only from their CVM receipt date (DT_RECEB) and exist only for "
                      "companies with a CVM code and a plausible share count; before 2020 the count comes from the "
                      "Formulário de Referência (one snapshot a year). Months with too few stocks (< 20 with a signal) are empty."})
    q = by.get("QUAL", {})
    out.append({"pt": f"Qualidade = ROE (lucro dos controladores em 12 meses ÷ patrimônio dos controladores), PL negativo fora; "
                      f"{q.get('n') or 0} meses com dados.",
                "en": f"Quality = ROE (TTM parent net income ÷ parent book equity), negative book left out; "
                      f"{q.get('n') or 0} months with data."})
    out.append({"pt": ("Terços (1/3 superior − 1/3 inferior)" if split == "T3" else "30% superiores − 30% inferiores (como no FACT)")
                      + ", pesos iguais, rebalanceamento mensal, retorno total do mês seguinte, sem custos nem impostos. "
                      "Mercado ponderado = média dos retornos do universo ponderada pelo valor de mercado ponto-no-tempo.",
                "en": ("Terciles (top 1/3 − bottom 1/3)" if split == "T3" else "Top 30% − bottom 30% (as in FACT)")
                      + ", equal weights, monthly rebalancing, next month's total return, no costs or taxes. Cap-weighted "
                      "market = universe returns weighted by point-in-time market cap."})
    out.append({"pt": "Estatística t e p supõem retornos mensais independentes; com vários fatores e janelas, alguns |t| ≥ 2 "
                      "aparecem por acaso.",
                "en": "t and p assume independent monthly returns; with several factors and windows some |t| ≥ 2 appear by chance."})
    return out


ROUTES_GET = [(r"^/api/fctr$", h_fctr)]
