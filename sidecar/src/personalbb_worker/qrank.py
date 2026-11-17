"""PLUTO — quantamental stock ranking (an AI of the KRNS family, its own function and panel).

One sector-relative composite rank over a PRESET universe (members of a B3 index, MEMB's carteira do dia), combining
fundamental and price signals, with every input shown. Deterministic; the AI only explains a row on request.

Universe  members.members(<index>) — IBOV, IBXL, IBXX, IDIV, SMLL (preset lists only, so the route stays public); one
          share class per company (the one with the larger index weight; the other is listed as dropped), at most
          MAX_UNIVERSE names (largest weights first). Sector = B3's sector of the carteira do dia (marketmap.sector).
Inputs (read through the layers other screens use; nothing new is fetched here):
  fundamentals  CVM DFP of the latest fiscal year with filings (cvm.build_screen_metrics: the SCREEN table, Piotroski
                from fscores.screen_metrics, loans and cash; fscores.dfp_rows + br_fields on the same zip: revenue,
                gross profit, EBIT, net income (consolidated and attributable to the parent), cash from operations,
                total assets, equity). Financial institutions (fscores.classify_br: CVM sector or bank layout) have
                gross profitability, ROIC, accruals, Piotroski and EBIT/EV marked not applicable.
  market cap    brapi asset list (movers.universe, the same list COMP / MOST read).
  prices        quantdata.series (total-return index, proceeds reinvested) and the Ibovespa (^BVSP) for beta.
  consensus     analyst.snapshot (Yahoo earningsTrend: FY1 EPS now vs 30 / 90 days ago, up/down revisions in 30 days).
                Consensus price-target history does not exist in the app: that metric is listed as unavailable.
Method (constants below; the payload carries the same text)
  1. winsorise each metric across the universe at its 5th / 95th percentiles (limits reported per metric);
  2. z-score within the B3 sector when sector_neutral=1 — a sector with fewer than MIN_SECTOR values of a metric is
     scored against the whole universe instead (flagged); a metric with fewer than MIN_METRIC values is not scored;
     signs are flipped where lower is better (accruals, volatility, beta);
  3. pillar score = mean of the stock's available z-scores of that pillar, only when at least half of the pillar's
     applicable metrics are available (else the pillar is missing);
  4. composite = weighted mean of the available pillars, weights renormalised over them; it exists only when the
     available pillars carry ≥ MIN_COVERAGE of the total weight (and at least two pillars when two or more are
     weighted) — otherwise the stock is dropped with that reason;
  5. rank (1 = best, ties share the rank), mid-rank percentile and decile (1 = top).
  No imputation: a missing value stays missing and is counted (coverage).
Cost: the assembly is cached per universe (TTL; PARTIAL_TTL when the consensus time budget ran out or many prices
failed). A cold IBOV run downloads ≈ 85 price histories (≈ 6 in parallel, 20–60 s), up to two CVM DFP zips (once a
day at most, shared with SCREEN) and asks Yahoo for each name within YAHOO_BUDGET seconds (the rest is retried on the
next run). Scoring (weights, sector neutrality) is recomputed per request from the cached inputs and is instant.
"""

import json
import math
import time
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import ai, config, store
from .kvcache import cached
from .net import SourceError, now_iso

PRESETS = ("IBOV", "IBXL", "IBXX", "IDIV", "SMLL")
MAX_UNIVERSE = 150
TTL = 12 * 3600
PARTIAL_TTL = 3600
WINSOR = (0.05, 0.95)
MIN_SECTOR = 5            # values of a metric in a sector to z-score inside it
MIN_METRIC = 8            # values of a metric in the universe to score it at all
MIN_PILLAR_SHARE = 0.5    # available / applicable metrics of a pillar
MIN_COVERAGE = 0.6        # weight share of the available pillars
MIN_OBS = 150             # daily closes in the last 365 days for volatility (as FACT)
STALE_DAYS = 7            # last close older than this before the universe's last date: no price metrics
YAHOO_BUDGET = 90.0       # seconds of consensus requests per assembly
YAHOO_WORKERS = 3
CACHE_VERSION = 1
TAX_RATE = 0.34           # ROIC's NOPAT, as COMP (comps.TAX_RATE)

PILLARS = [  # id, weight key, pt, en
    ("quality", "q", "Qualidade", "Quality"),
    ("value", "v", "Valor", "Value"),
    ("momentum", "m", "Momento", "Momentum"),
    ("revisions", "r", "Revisões", "Revisions"),
    ("lowrisk", "l", "Baixo risco", "Low risk"),
]
PILLAR_IDS = [p[0] for p in PILLARS]

# key, pillar, direction (+1 higher is better), applies to financials, pt, en
METRICS = [
    ("piotroski", "quality", 1, False, "Piotroski F (fração dos testes)", "Piotroski F (share of tests passed)"),
    ("roe", "quality", 1, True, "ROE (lucro / PL)", "ROE (net income / equity)"),
    ("roic", "quality", 1, False, "ROIC (EBIT × (1 − 34%) / (PL + dív. líq.))", "ROIC (EBIT × (1 − 34%) / (equity + net debt))"),
    ("gpa", "quality", 1, False, "Lucro bruto / ativo", "Gross profit / assets"),
    ("accruals", "quality", -1, False, "Accruals ((lucro − FCO) / ativo)", "Accruals ((net income − CFO) / assets)"),
    ("ey", "value", 1, True, "Lucro / valor de mercado (E/P)", "Earnings yield (E/P)"),
    ("ebit_ev", "value", 1, False, "EBIT / EV", "EBIT / EV"),
    ("bp", "value", 1, True, "PL / valor de mercado (B/P)", "Book-to-price (B/P)"),
    ("dy", "value", 1, True, "Dividend yield 12m", "Dividend yield 12m"),
    ("mom_12_1", "momentum", 1, True, "Retorno total 12-1 meses", "Total return 12-1 months"),
    ("mom_6_1", "momentum", 1, True, "Retorno total 6-1 meses", "Total return 6-1 months"),
    ("eps_rev_90d", "revisions", 1, True, "Revisão do LPA FY1 em 90 dias", "FY1 EPS revision over 90 days"),
    ("eps_rev_30d", "revisions", 1, True, "Revisão do LPA FY1 em 30 dias", "FY1 EPS revision over 30 days"),
    ("rev_breadth", "revisions", 1, True, "(altas − baixas) / analistas, 30 dias", "(ups − downs) / analysts, 30 days"),
    ("vol_1y", "lowrisk", -1, True, "Volatilidade 1 ano (diária, anualizada)", "1-year volatility (daily, annualised)"),
    ("beta", "lowrisk", -1, True, "Beta ao Ibovespa (semanal, 2 anos)", "Beta to the Ibovespa (weekly, 2 years)"),
]
METRIC_KEYS = [m[0] for m in METRICS]
UNAVAILABLE = [
    {"key": "target_rev", "pillar": "revisions",
     "pt": "Revisão do preço-alvo de consenso: o app não guarda histórico do alvo — indisponível",
     "en": "Consensus price-target revision: the app keeps no target history — unavailable"},
]
SRC_CVM = "CVM DFP"
SRC_MCAP = "brapi (lista de ativos)"
SRC_PX = "brapi · retorno total (proventos reinvestidos)"
SRC_YF = "Yahoo Finance (consenso)"

METHOD = [
    "Universo: membros de um índice B3 (carteira do dia), uma classe por empresa. Cada métrica é winsorizada nos "
    "percentis 5 e 95 do universo e vira z-score dentro do setor B3 (setor com menos de 5 valores usa o universo, "
    "sinalizado); o sinal é invertido onde menor é melhor (accruals, volatilidade, beta). Pilar = média dos z-scores "
    "disponíveis, exigindo ao menos metade das métricas aplicáveis. Composto = média ponderada dos pilares disponíveis "
    "com os pesos renormalizados, só se eles somam ≥ 60% do peso; depois posição, percentil e decil. Sem imputação: "
    "dado ausente fica ausente e é contado na cobertura.",
    "Universe: members of a B3 index (portfolio of the day), one share class per company. Each metric is winsorised at "
    "the universe's 5th and 95th percentiles and turned into a z-score within the B3 sector (a sector with fewer than 5 "
    "values uses the universe, flagged); the sign is flipped where lower is better (accruals, volatility, beta). Pillar "
    "= mean of the available z-scores, requiring at least half of the applicable metrics. Composite = weighted mean of "
    "the available pillars with the weights renormalised, only when they carry ≥ 60% of the weight; then rank, "
    "percentile and decile. No imputation: missing data stays missing and is counted in the coverage.",
]
CAVEATS = [
    ["Ranking de triagem: sem backtest e sem qualquer afirmação de desempenho futuro. Não é recomendação.",
     "Screening rank: no back-test and no claim about future performance. Not a recommendation."],
    ["Não é o modelo quantamental pré-registrado do usuário (docs/modelo-quantamental-v3.md): sem protocolo de hold-out, "
     "não serve como evidência a favor ou contra ele.",
     "This is NOT the user's pre-registered quantamental model (docs/modelo-quantamental-v3.md): no hold-out protocol, "
     "it is no evidence for or against it."],
    ["Fundamentos do último exercício anual (DFP consolidada), não TTM; valor de mercado de hoje (brapi). Universo = "
     "membros de hoje: viés de sobrevivência.",
     "Fundamentals of the latest fiscal year (consolidated DFP), not TTM; today's market cap (brapi). Universe = today's "
     "members: survivorship bias."],
    ["Consenso do Yahoo (não oficial, cobertura irregular em small caps); proventos brutos da brapi no dividend yield.",
     "Yahoo consensus (unofficial, patchy for small caps); gross brapi proceeds in the dividend yield."],
]


# ------------------------------------------------------------------ pure computation

def percentile(xs: list[float], p: float) -> float:
    """Linear-interpolated percentile of a sorted list (p in 0…1)."""
    k = (len(xs) - 1) * p
    f = math.floor(k)
    c = min(f + 1, len(xs) - 1)
    return xs[f] + (xs[c] - xs[f]) * (k - f)


def winsorise(vals: dict[str, float], lo: float = WINSOR[0], hi: float = WINSOR[1]) -> tuple[dict[str, float], list | None]:
    """Values clipped to the [lo, hi] percentiles of the cross-section; (clipped, [low limit, high limit]). Fewer than
    three values are returned as they are (limits None)."""
    if len(vals) < 3:
        return dict(vals), None
    xs = sorted(vals.values())
    a, b = percentile(xs, lo), percentile(xs, hi)
    return {t: min(max(v, a), b) for t, v in vals.items()}, [a, b]


def _mean_sd(xs: list[float]) -> tuple[float, float]:
    m = sum(xs) / len(xs)
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1)) if len(xs) > 1 else 0.0
    return m, sd


def zscores(vals: dict[str, float], sector_of: dict[str, str], neutral: bool, min_sector: int = MIN_SECTOR) -> tuple[dict[str, float], list[str]]:
    """z-scores of one metric: within each sector when neutral (sectors with fewer than min_sector values use the
    universe mean and sd — returned as the fallback list), else against the universe. A zero dispersion gives 0
    (every value equal: no information either way)."""
    if len(vals) < 2:
        return {}, []
    um, usd = _mean_sd(list(vals.values()))

    def z(x, m, sd):
        return (x - m) / sd if sd > 0 else 0.0
    if not neutral:
        return {t: z(v, um, usd) for t, v in vals.items()}, []
    groups: dict[str, list[str]] = {}
    for t in vals:
        groups.setdefault(sector_of.get(t) or "na", []).append(t)
    out, fallback = {}, []
    for g, ts in sorted(groups.items()):
        if len(ts) >= min_sector:
            m, sd = _mean_sd([vals[t] for t in ts])
        else:
            m, sd = um, usd
            fallback.append(g)
        for t in ts:
            out[t] = z(vals[t], m, sd)
    return out, fallback


def pillar_score(zs: dict[str, float | None], applicable: list[str], min_share: float = MIN_PILLAR_SHARE) -> dict:
    """{score, n, of}: mean of the available z-scores among the applicable metrics, None below the coverage rule."""
    have = [zs[k] for k in applicable if zs.get(k) is not None]
    need = max(1, math.ceil(len(applicable) * min_share - 1e-9))
    score = sum(have) / len(have) if applicable and len(have) >= need else None
    return {"score": score, "n": len(have), "of": len(applicable)}


def composite(pillars: dict[str, float | None], weights: dict[str, float], min_cov: float = MIN_COVERAGE) -> dict:
    """{score, coverage, used}: weighted mean of the available pillars (weights renormalised over them). None when the
    available pillars carry less than min_cov of the weight, or when fewer than two pillars are available while two or
    more are weighted."""
    weighted = [p for p, w in weights.items() if w > 0]
    total = sum(weights[p] for p in weighted)
    used = [p for p in weighted if pillars.get(p) is not None]
    wu = sum(weights[p] for p in used)
    cov = wu / total if total else 0.0
    ok = used and cov >= min_cov - 1e-9 and len(used) >= min(2, len(weighted))
    return {"score": sum(weights[p] * pillars[p] for p in used) / wu if ok else None, "coverage": cov, "used": used}


def rank_rows(scores: dict[str, float]) -> dict[str, dict]:
    """{ticker: {rank, pct, decile}}: rank 1 = highest score, ties share the best rank; mid-rank percentile in 0…1
    (ties share it); decile 1 = top tenth."""
    xs = list(scores.values())
    n = len(xs)
    out = {}
    for t, x in scores.items():
        above = sum(1 for y in xs if y > x)
        below = sum(1 for y in xs if y < x)
        eq = n - above - below
        pct = (below + (eq - 1) / 2) / (n - 1) if n > 1 else 1.0
        out[t] = {"rank": above + 1, "pct": pct, "decile": min(10, 1 + int(round((1 - pct) * 10, 9)))}
    return out


def score(stocks: list[dict], weights: dict[str, float], neutral: bool) -> dict:
    """Rank the assembled stocks. stocks: [{ticker, sector: {id}, financial, metrics: {key: {v, …}}}]. Returns
    {rows (ranked, best first), dropped, limits, fallback, unscored}."""
    sector_of = {s["ticker"]: (s.get("sector") or {}).get("id") or "na" for s in stocks}
    z_by: dict[str, dict[str, float]] = {}
    limits, fallback, unscored = {}, {}, []
    for key, _pil, sign, *_ in METRICS:
        vals = {s["ticker"]: s["metrics"][key]["v"] for s in stocks
                if (s["metrics"].get(key) or {}).get("v") is not None}
        if len(vals) < MIN_METRIC:
            unscored.append(key)
            z_by[key] = {}
            continue
        w, lim = winsorise(vals)
        z, fb = zscores(w, sector_of, neutral)
        z_by[key] = {t: sign * v for t, v in z.items()}
        limits[key] = lim
        if fb:
            fallback[key] = fb
    rows, dropped = [], []
    for s in stocks:
        t = s["ticker"]
        mz = {k: z_by[k].get(t) for k in METRIC_KEYS}
        pil = {}
        for pid in PILLAR_IDS:
            app = [k for k, p, _sg, fin_ok, *_ in METRICS if p == pid and (fin_ok or not s.get("financial"))]
            pil[pid] = pillar_score(mz, app)
        comp = composite({p: pil[p]["score"] for p in PILLAR_IDS}, weights)
        app_all = [k for k, _p, _sg, fin_ok, *_ in METRICS if fin_ok or not s.get("financial")]
        row = {"ticker": t, "name": s.get("name"), "sector": s.get("sector"), "financial": bool(s.get("financial")),
               "index_weight": s.get("weight"), "composite": comp["score"], "coverage": comp["coverage"],
               "pillars_used": comp["used"], "pillars": pil,
               "metrics": {k: {**(s["metrics"].get(k) or {"v": None}), "z": mz[k],
                               "status": "na" if k not in app_all else ("ok" if (s["metrics"].get(k) or {}).get("v") is not None
                                                                         else "missing")}
                           for k in METRIC_KEYS},
               "metrics_n": sum(1 for k in app_all if (s["metrics"].get(k) or {}).get("v") is not None),
               "metrics_of": len(app_all)}
        if comp["score"] is None:
            dropped.append({"ticker": t, "name": s.get("name"), "reason": "coverage", "coverage": comp["coverage"],
                            "pillars": [p for p in PILLAR_IDS if pil[p]["score"] is not None]})
        rows.append(row)
    ranks = rank_rows({r["ticker"]: r["composite"] for r in rows if r["composite"] is not None})
    ranked = []
    for r in rows:
        if r["ticker"] in ranks:
            ranked.append({**r, **ranks[r["ticker"]]})
    ranked.sort(key=lambda r: (r["rank"], r["ticker"]))
    return {"rows": ranked, "dropped": dropped, "limits": limits, "fallback": fallback, "unscored": unscored}


# ------------------------------------------------------------------ raw metrics (pure, from the assembled inputs)

def _m(v, date_=None, src=None, why=None) -> dict:
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return {"v": None, "why": why}
    return {"v": float(v), "date": date_, "src": src}


def _ratio(a, b, positive_den=True):
    if a is None or b is None or b == 0 or (positive_den and b < 0):
        return None
    return a / b


def fundamental_metrics(f: dict | None, mcap: float | None, financial: bool, mcap_date: str | None) -> dict:
    """Quality and value metrics (except DY) from one company's DFP fields f = {revenue, gp, ebit, ni, ni_parent, cfo,
    ta, equity, debt, cash, piotroski, piotroski_max, end, received, year} and its market cap."""
    out = {}
    if not f:
        why = "sem DFP / no DFP"
        for k in ("piotroski", "roe", "roic", "gpa", "accruals", "ey", "ebit_ev", "bp"):
            out[k] = _m(None, why=why)
        return out
    d, src = f.get("end"), f"{SRC_CVM} {f.get('year')}"
    eq, ta, ni = f.get("equity"), f.get("ta"), f.get("ni")
    nd = f["debt"] - f["cash"] if f.get("debt") is not None and f.get("cash") is not None else None
    if financial:
        na = "não se aplica a financeiras / not applicable to financials"
        for k in ("piotroski", "roic", "gpa", "accruals", "ebit_ev"):
            out[k] = _m(None, why=na)
    else:
        pmax = f.get("piotroski_max")
        out["piotroski"] = _m(f["piotroski"] / pmax if f.get("piotroski") is not None and pmax and pmax >= 5 else None, d, src,
                              "testes insuficientes / too few tests" if f.get("piotroski") is not None else "sem dado / no data")
        inv = eq + nd if eq is not None and nd is not None else None
        out["roic"] = _m(_ratio(f["ebit"] * (1 - TAX_RATE), inv) if f.get("ebit") is not None else None, d, src,
                         "capital investido ≤ 0 ou ausente / invested capital ≤ 0 or missing")
        out["gpa"] = _m(_ratio(f.get("gp"), ta), d, src, "sem lucro bruto ou ativo / no gross profit or assets")
        out["accruals"] = _m(_ratio(ni - f["cfo"], ta) if ni is not None and f.get("cfo") is not None else None, d, src,
                             "sem FCO ou lucro / no CFO or net income")
        ev = mcap + nd if mcap is not None and nd is not None else None
        out["ebit_ev"] = _m(_ratio(f.get("ebit"), ev), d or mcap_date, f"{src} · {SRC_MCAP}",
                            "EV ≤ 0 ou ausente / EV ≤ 0 or missing")
    out["roe"] = _m(_ratio(ni, eq), d, src, "PL ≤ 0 ou lucro ausente / equity ≤ 0 or no income")
    ni_p = f.get("ni_parent") if f.get("ni_parent") is not None else ni
    out["ey"] = _m(_ratio(ni_p, mcap), d, f"{src} · {SRC_MCAP}", "sem lucro ou valor de mercado / no income or market cap")
    out["bp"] = _m(_ratio(eq, mcap) if eq is not None and eq > 0 else None, d, f"{src} · {SRC_MCAP}",
                   "PL ≤ 0 ou sem valor de mercado / equity ≤ 0 or no market cap")
    return out


def _at(dates: list[str], day: str) -> int:
    """Index of the last date on or before `day` (−1 if none)."""
    return bisect_right(dates, day) - 1


def price_metrics(s: dict | None, bench: dict | None, asof: str) -> dict:
    """Momentum, DY, volatility and beta from a quantdata series {dates, close, tr, divs} and the ^BVSP series."""
    keys = ("mom_12_1", "mom_6_1", "dy", "vol_1y", "beta")
    if not s or not s.get("dates"):
        return {k: _m(None, why="sem preços / no prices") for k in keys}
    ds, tr, cl = s["dates"], s["tr"], s["close"]
    last = ds[-1]
    if last < (date.fromisoformat(asof) - timedelta(days=STALE_DAYS)).isoformat():
        return {k: _m(None, why=f"último negócio {last} / last trade {last}") for k in keys}
    end = date.fromisoformat(last)
    out = {}

    def tr_at(days):
        i = _at(ds, (end - timedelta(days=days)).isoformat())
        if i < 0 or ds[i] < (end - timedelta(days=days + 10)).isoformat() or not tr[i]:
            return None
        return tr[i]
    p1, p6, p12 = tr_at(30), tr_at(182), tr_at(365)
    out["mom_12_1"] = _m(p1 / p12 - 1 if p1 and p12 else None, last, SRC_PX, "histórico < 12 meses / history < 12 months")
    out["mom_6_1"] = _m(p1 / p6 - 1 if p1 and p6 else None, last, SRC_PX, "histórico < 6 meses / history < 6 months")
    a = bisect_right(ds, (end - timedelta(days=365)).isoformat())
    rets = [tr[j] / tr[j - 1] - 1 for j in range(max(a, 1), len(ds)) if tr[j - 1]]
    vol = None
    if len(rets) >= MIN_OBS:
        m = sum(rets) / len(rets)
        vol = math.sqrt(sum((r - m) ** 2 for r in rets) / (len(rets) - 1) * 252)
    out["vol_1y"] = _m(vol, last, SRC_PX, f"menos de {MIN_OBS} pregões em 1 ano / fewer than {MIN_OBS} sessions in 1 year")
    if "divs" in s and cl and cl[-1]:
        since = (end - timedelta(days=365)).isoformat()
        out["dy"] = _m(sum(v for d, v in s["divs"] if since < d <= last) / cl[-1], last, "brapi · proventos 12m")
    else:
        out["dy"] = _m(None, why="sem proventos na fonte / no proceeds in the source")
    beta = None
    if bench and bench.get("dates"):
        from . import stats
        since = (end - timedelta(days=730)).isoformat()
        xy = stats.aligned_returns(dict(zip(ds, tr)), dict(zip(bench["dates"], bench["tr"])), "W", since)
        if len(xy) >= 40:
            try:
                beta = stats.regress(xy, 52)["beta_raw"]
            except ValueError:
                beta = None
    out["beta"] = _m(beta, last, f"{SRC_PX} · ^BVSP", "menos de 40 semanas em comum / fewer than 40 common weeks")
    return out


def revision_metrics(snap: dict | None, why: str | None = None) -> dict:
    """FY1 EPS revisions from an analyst.snapshot (None + why when Yahoo had nothing)."""
    keys = ("eps_rev_90d", "eps_rev_30d", "rev_breadth")
    fy1 = ((snap or {}).get("periods") or {}).get("fy1") if snap else None
    if not fy1:
        return {k: _m(None, why=why or "sem consenso FY1 / no FY1 consensus") for k in keys}
    d, src = snap.get("ingested_at"), f"{SRC_YF} · {fy1.get('label') or 'FY1'}"
    n = fy1.get("eps_n")
    up, down = fy1.get("up_30d"), fy1.get("down_30d")
    return {"eps_rev_90d": _m(fy1.get("eps_rev_90d"), d, src, "LPA de 90 dias atrás ausente ou ≤ 0 / EPS 90 days ago missing or ≤ 0"),
            "eps_rev_30d": _m(fy1.get("eps_rev_30d"), d, src, "LPA de 30 dias atrás ausente ou ≤ 0 / EPS 30 days ago missing or ≤ 0"),
            "rev_breadth": _m((up - down) / n if up is not None and down is not None and n else None, d, src,
                              "sem contagem de revisões / no revision counts")}


# ------------------------------------------------------------------ data assembly (network, cached)

def _members(code: str, force: bool = False) -> tuple[list[dict], list[dict], dict]:
    """(one row per company, dropped duplicates, meta) of a preset index, capped at MAX_UNIVERSE by weight."""
    from . import members, marketmap
    from .comps import root
    m = members.members(code, force)
    best: dict[str, dict] = {}
    dup = []
    for r in m["rows"]:
        t = r.get("ticker")
        if not t:
            continue
        k = root(t)
        cur = best.get(k)
        if cur is None or (r.get("weight") or 0) > (cur.get("weight") or 0):
            if cur is not None:
                dup.append({"ticker": cur["ticker"], "name": cur.get("name"), "reason": "class", "kept": t})
            best[k] = r
        else:
            dup.append({"ticker": t, "name": r.get("name"), "reason": "class", "kept": cur["ticker"]})
    rows = sorted(best.values(), key=lambda r: -(r.get("weight") or 0))
    capped = [{"ticker": r["ticker"], "name": r.get("name"), "reason": "cap"} for r in rows[MAX_UNIVERSE:]]
    out = []
    for r in rows[:MAX_UNIVERSE]:
        sid, pt, en = marketmap.sector(r.get("sector"))
        out.append({"ticker": r["ticker"], "name": r.get("name"), "weight": r.get("weight"),
                    "sector": {"id": sid, "pt": pt, "en": en}})
    return out, dup + capped, {"index": m["index"], "name": m["name"], "date": m.get("date"), "count": m["count"],
                              "source": m.get("source"), "ingested_at": m.get("ingested_at"), "stale": bool(m.get("stale"))}


def _fundamentals(tickers: list[str], notes: list[str]) -> tuple[dict[str, dict], dict[str, bool], dict]:
    """({ticker: DFP fields}, {ticker: financial}, meta) for the latest fiscal year with filings."""
    from . import app, fscores
    from .sources import cvm
    today = date.today()
    year, path, rows = None, None, []
    for y in (today.year - 1, today.year - 2):
        try:
            if config.MODE != "fixtures":
                cvm.build_screen_metrics(y)
            rows = store.rows("SELECT cd_cvm, metrics_json, available_at FROM screen_metric WHERE year=?", (y,))
            if rows:
                year = y
                path, _ = cvm._doc_zip("DFP", y)
                break
        except Exception as e:  # noqa: BLE001 — a year not published yet: try the one before
            notes.append(f"DFP {y}: {e}")
    if year is None:
        return {}, {}, {"year": None}
    screen = {cvm._norm_cvm(r["cd_cvm"]): (json.loads(r["metrics_json"] or "{}"), r.get("available_at")) for r in rows}
    try:
        dfp = fscores.dfp_rows(path, year)
    except Exception as e:  # noqa: BLE001 — the screen table still gives Piotroski, ROE inputs are then missing
        notes.append(f"DFP {year} (linhas): {e}")
        dfp = {}
    sectors = {cvm._norm_cvm(r["cd_cvm"]): r.get("sector") for r in store.rows("SELECT cd_cvm, sector FROM company")}
    out, fin = {}, {}
    received = []
    from .comps import root
    for t in tickers:
        try:
            cd = app.resolve(t).get("cd_cvm")
        except Exception:  # noqa: BLE001
            cd = None
        if not cd:  # units (BPAC11) and renamed classes are often missing from the register: same company root
            sib = store.one("SELECT cd_cvm FROM security WHERE ticker LIKE ? AND cd_cvm IS NOT NULL AND cd_cvm != '' "
                            "ORDER BY ticker LIMIT 1", (root(t) + "%",))
            cd = sib["cd_cvm"] if sib else None
        if not cd:
            continue
        cd = cvm._norm_cvm(cd)
        sm, rec = screen.get(cd, ({}, None))
        cur = (dfp.get(cd) or {}).get("ÚLTIMO") or []
        vals, layout = {}, {"bank": False}
        if cur:
            vals, _, layout = fscores.br_fields(fscores.stmt_map(cur))
        if not sm and not vals:
            continue
        fin[t] = fscores.classify_br(sectors.get(cd), bool(layout.get("bank")))["financial"]
        ends = [r["dt_fim"] for r in cur if r.get("statement") in ("BPA", "BPP") and r.get("dt_fim")]
        debt = sm.get("div_cp", 0) + sm.get("div_lp", 0) if ("div_cp" in sm or "div_lp" in sm) else None
        cash = sm.get("caixa", 0) + sm.get("aplic", 0) if ("caixa" in sm or "aplic" in sm) else None
        out[t] = {"year": year, "end": max(ends) if ends else f"{year}-12-31", "received": rec, "cd_cvm": cd,
                  "revenue": vals.get("revenue", sm.get("receita")), "gp": vals.get("gp", sm.get("lucro_bruto")),
                  "ebit": vals.get("ebit", sm.get("ebit")), "ni": vals.get("ni", sm.get("lucro_liq")),
                  "ni_parent": vals.get("ni_parent"), "cfo": vals.get("cfo"), "ta": vals.get("ta", sm.get("ativo")),
                  "equity": vals.get("equity", sm.get("pl")), "debt": debt, "cash": cash,
                  "piotroski": sm.get("piotroski"), "piotroski_max": sm.get("piotroski_max")}
        if rec:
            received.append(rec)
    return out, fin, {"year": year, "received_max": max(received) if received else None, "source": f"{SRC_CVM} {year}"}


def _consensus(tickers: list[str], budget: float = YAHOO_BUDGET) -> tuple[dict[str, dict], dict[str, str], bool]:
    """({ticker: snapshot}, {ticker: why missing}, truncated) within a time budget (Yahoo is throttled per request)."""
    from . import analyst
    t0 = time.monotonic()
    snaps, why = {}, {}
    truncated = False

    def one(t):
        if time.monotonic() - t0 > budget:
            return t, None, "não consultado (limite de tempo; próxima atualização) / not fetched (time budget; next refresh)"
        try:
            return t, analyst.snapshot(t), None
        except (LookupError, SourceError, ValueError) as e:
            return t, None, str(e)[:160]
        except Exception as e:  # noqa: BLE001 — one odd answer never fails the rank
            return t, None, str(e)[:160]
    with ThreadPoolExecutor(max_workers=YAHOO_WORKERS) as pool:
        for t, s, w in pool.map(one, tickers):
            if s is not None:
                snaps[t] = s
            else:
                why[t] = w
                truncated = truncated or w.startswith("não consultado")
    return snaps, why, truncated


def assemble(code: str, force: bool = False) -> dict:
    """Raw inputs of a preset universe: per stock the metrics with date and source (no scoring)."""
    from . import movers, quantdata
    t0 = time.time()
    notes: list[str] = []
    uni, dropped, meta = _members(code, force)
    if not uni:
        raise LookupError(f"{code}: carteira do dia sem membros / {code}: today's portfolio has no members")
    tickers = [r["ticker"] for r in uni]
    data, perr, pnotes = quantdata.load(tickers + ["^BVSP"], "BRL")
    notes += pnotes
    bench = data.get("^BVSP")
    if bench is None:
        notes.append("Ibovespa (^BVSP) indisponível: beta ausente / Ibovespa unavailable: no beta")
    lasts = [data[t]["dates"][-1] for t in tickers if t in data and data[t].get("dates")]
    asof = max(lasts) if lasts else date.today().isoformat()
    from .comps import root
    mcap: dict[str, float] = {}
    by_root: dict[str, float] = {}
    mcap_at = None
    try:
        for r in movers.universe("stock"):
            if r.get("ticker") and r.get("market_cap"):
                mcap[r["ticker"].upper()] = float(r["market_cap"])
                by_root.setdefault(root(r["ticker"]), float(r["market_cap"]))
        mcap_at = date.today().isoformat()
        for t in tickers:  # brapi's market cap is the company's (same on every class); units (KLBN11) have none
            if t not in mcap and root(t) in by_root:
                mcap[t] = by_root[root(t)]
    except Exception as e:  # noqa: BLE001 — value metrics then show as missing
        notes.append(f"lista brapi indisponível (valor de mercado): {e}")
    fund, fin, fmeta = _fundamentals(tickers, notes)
    snaps, rwhy, truncated = _consensus(tickers)
    stocks = []
    for r in uni:
        t = r["ticker"]
        f = fund.get(t)
        metrics = {**fundamental_metrics(f, mcap.get(t), fin.get(t, False), mcap_at),
                   **price_metrics(data.get(t), bench, asof),
                   **revision_metrics(snaps.get(t), rwhy.get(t))}
        if t in perr:
            for k in ("mom_12_1", "mom_6_1", "dy", "vol_1y", "beta"):
                metrics[k] = _m(None, why=f"preços: {perr[t]}"[:160])
        stocks.append({**r, "financial": fin.get(t, False), "cd_cvm": (f or {}).get("cd_cvm"), "metrics": metrics,
                       "has_dfp": f is not None})
    cons_at = sorted(s.get("ingested_at") for s in snaps.values() if s.get("ingested_at"))
    partial = truncated or len(perr) > 0.1 * len(tickers)
    return {"universe": code, "index": meta, "stocks": stocks, "dropped": dropped, "price_errors": perr, "notes": notes,
            "vintage": {"fundamentals": fmeta, "prices": asof, "market_cap": mcap_at,
                        "consensus": [cons_at[0], cons_at[-1]] if cons_at else None, "members": meta.get("date")},
            "stale": meta["stale"] or any(d.get("stale") for d in data.values()), "partial": partial,
            "consensus_truncated": truncated, "seconds": round(time.time() - t0, 1)}


def _key(code: str) -> str:
    return f"qrank:v{CACHE_VERSION}:{code}"


def _ttl(key: str) -> float:
    try:
        rec = json.loads(store.kv_get(key) or "null")
    except ValueError:
        return TTL
    return PARTIAL_TTL if isinstance(rec, dict) and (rec.get("data") or {}).get("partial") else TTL


def raw(code: str, refresh: bool = False) -> tuple[dict, str, bool]:
    key = _key(code)
    return cached(key, 0 if refresh else _ttl(key), lambda: assemble(code, refresh))


# ------------------------------------------------------------------ HTTP

def parse_query(q) -> dict:
    code = str(q.get("universe") or "IBOV").strip().upper()
    if code not in PRESETS:
        raise ValueError(f"universe ∈ {', '.join(PRESETS)}")
    w = str(q.get("weights") or "1,1,1,1,1")
    parts = [x.strip() for x in w.split(",")]
    if len(parts) != len(PILLARS):
        raise ValueError("weights = cinco números q,v,m,r,l (qualidade, valor, momento, revisões, baixo risco) / weights = five numbers q,v,m,r,l (quality, value, momentum, revisions, low risk)")
    try:
        ws = [float(x) for x in parts]
    except ValueError:
        raise ValueError("weights: números separados por vírgula / weights: comma-separated numbers") from None
    if any(not math.isfinite(x) or x < 0 or x > 100 for x in ws) or sum(ws) <= 0:
        raise ValueError("weights entre 0 e 100, ao menos um positivo / weights between 0 and 100, at least one positive")
    neutral = str(q.get("sector_neutral") if q.get("sector_neutral") is not None else "1").strip().lower()
    if neutral not in ("0", "1", "true", "false"):
        raise ValueError("sector_neutral ∈ 0, 1")
    top = q.get("top")
    if top not in (None, ""):
        if not str(top).isdigit() or not 1 <= int(top) <= MAX_UNIVERSE:
            raise ValueError(f"top entre 1 e {MAX_UNIVERSE} / top between 1 and {MAX_UNIVERSE}")
        top = int(top)
    else:
        top = None
    return {"universe": code, "weights": dict(zip(PILLAR_IDS, ws)), "neutral": neutral in ("1", "true"), "top": top,
            "refresh": str(q.get("refresh") or "").strip() not in ("", "0")}


def build_payload(data: dict, p: dict, ingested: str | None, stale: bool) -> dict:
    res = score(data["stocks"], p["weights"], p["neutral"])
    rows = res["rows"][: p["top"]] if p["top"] else res["rows"]
    by_t = {s["ticker"]: s for s in data["stocks"]}
    dropped = list(data["dropped"]) + res["dropped"]
    reasons: dict[str, int] = {}
    for d in dropped:
        reasons[d["reason"]] = reasons.get(d["reason"], 0) + 1
    covs = sorted(r["coverage"] for r in res["rows"])
    msh = sorted(r["metrics_n"] / r["metrics_of"] for r in res["rows"] if r["metrics_of"])
    pillar_cov = {pid: sum(1 for s in res["rows"] if s["pillars"][pid]["score"] is not None) for pid in PILLAR_IDS}
    sectors = sorted({(s["sector"]["id"], s["sector"]["pt"], s["sector"]["en"]) for s in data["stocks"]})
    return {
        "universe": data["universe"], "index": data["index"],
        "presets": [{"code": c, "name": _preset_name(c)} for c in PRESETS],
        "weights": p["weights"], "sector_neutral": p["neutral"], "top": p["top"],
        "pillars": [{"id": i, "key": k, "pt": pt, "en": en} for i, k, pt, en in PILLARS],
        "metrics": [{"key": k, "pillar": pil, "direction": sg, "financials": fin_ok, "pt": pt, "en": en}
                    for k, pil, sg, fin_ok, pt, en in METRICS],
        "unavailable": UNAVAILABLE,
        "sectors": [{"id": a, "pt": b, "en": c} for a, b, c in sectors],
        "rows": rows,
        "counts": {"members": data["index"].get("count"), "universe": len(data["stocks"]), "ranked": len(res["rows"]),
                   "dropped": len(dropped), "dropped_by_reason": reasons, "with_dfp": sum(1 for s in data["stocks"] if s.get("has_dfp")),
                   "pillar_coverage": pillar_cov},
        "dropped": [{**d, "sector": (by_t.get(d["ticker"]) or {}).get("sector")} for d in dropped],
        "median_coverage": covs[len(covs) // 2] if covs else None,
        "median_metric_share": msh[len(msh) // 2] if msh else None,
        "winsor": {"pct": list(WINSOR), "limits": res["limits"]},
        "sector_fallback": res["fallback"], "unscored": res["unscored"],
        "rules": {"min_sector": MIN_SECTOR, "min_metric": MIN_METRIC, "min_pillar_share": MIN_PILLAR_SHARE,
                  "min_coverage": MIN_COVERAGE, "max_universe": MAX_UNIVERSE},
        "method": METHOD, "caveats": CAVEATS, "notes": data["notes"], "price_errors": data["price_errors"],
        "vintage": data["vintage"], "consensus_truncated": data.get("consensus_truncated", False),
        "partial": data.get("partial", False), "seconds": data.get("seconds"),
        "computed_at": ingested, "stale": bool(stale or data.get("stale")),
    }


def _preset_name(c: str) -> str:
    from . import members
    return members.INDEXES.get(c, c)


def h_qrank(q):
    """Pluto: quantamental rank of a preset B3 index (quality, value, momentum, estimate revisions, low risk),
    sector-relative z-scores, every input with its date and source.

    universe: IBOV | IBXL | IBXX | IDIV | SMLL (default IBOV); weights: q,v,m,r,l (five numbers 0–100, default
    1,1,1,1,1, renormalised over the available pillars); sector_neutral: 1 (default) | 0; top: return only the N best;
    refresh=1 rebuilds the inputs (prices, DFP, consensus)."""
    p = parse_query(q)
    data, ingested, stale = raw(p["universe"], p["refresh"])
    return build_payload(data, p, ingested, stale)


# ------------------------------------------------------------------ AI note

AI_MODEL, AI_EFFORT = "claude-haiku-5-5", "low"
AI_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["summary", "drivers", "drags", "gaps"],
             "properties": {"summary": {"type": "string"},
                            "drivers": {"type": "array", "items": {"type": "string"}},
                            "drags": {"type": "array", "items": {"type": "string"}},
                            "gaps": {"type": "array", "items": {"type": "string"}}}}
AI_SYSTEM = """You explain one row of a deterministic quantamental screening rank of Brazilian stocks. You get only that \
row's numbers: composite score, rank, decile, pillar scores (mean sector-relative z-scores; positive = better than \
sector peers) and each raw metric with its z-score (already signed so that positive is better), date and source.
Explain why the stock ranks where it does: summary (2–3 sentences), drivers (up to 4 pillars or metrics lifting it), \
drags (up to 4 pulling it down), gaps (missing data that limits the reading). Use only the numbers given — no outside \
knowledge about the company, no news, no forecasts, no recommendation to buy or sell. Write in {lang}."""


def _row_text(row: dict, n: int, universe: str, neutral: bool) -> str:
    names = {k: en for k, *_, en in METRICS}
    lines = [f"Universe: {universe} ({n} ranked), sector-neutral: {'yes' if neutral else 'no'}",
             f"Stock: {row['ticker']} — {row.get('name') or ''} — sector {row['sector']['en']}"
             + (" (financial institution)" if row.get("financial") else ""),
             f"Composite {row['composite']:.3f}, rank {row['rank']} of {n}, percentile {row['pct']:.2f}, decile {row['decile']}, "
             f"weight coverage {row['coverage']:.0%}"]
    for pid, _k, _pt, en in PILLARS:
        pl = row["pillars"][pid]
        lines.append(f"Pillar {en}: " + (f"{pl['score']:.2f}" if pl["score"] is not None else "missing") + f" ({pl['n']}/{pl['of']} metrics)")
    for k in METRIC_KEYS:
        m = row["metrics"][k]
        if m["status"] == "na":
            lines.append(f"- {names[k]}: not applicable")
        elif m.get("v") is None:
            lines.append(f"- {names[k]}: missing ({m.get('why') or ''})")
        else:
            lines.append(f"- {names[k]}: {m['v']:.4g} (z {m['z']:+.2f})" if m.get("z") is not None
                         else f"- {names[k]}: {m['v']:.4g} (not scored)")
            lines[-1] += f" [{m.get('src') or ''}, {m.get('date') or ''}]"
    return "\n".join(lines)


def h_qrank_ai(body):
    """Pluto: a short AI note (Claude Haiku, the user's key and daily budget) on why one stock ranks where it does,
    from that row's numbers only. Body: {ticker, universe, lang, weights?, sector_neutral?}. Cached per ticker,
    inputs vintage, weights and language; {disabled: reason} without a key or consent."""
    ticker = str(body.get("ticker") or "").strip().upper()[:16]
    if not ticker:
        raise ValueError("informe ticker / provide a ticker")
    lang = "en" if body.get("lang") == "en" else "pt"
    p = parse_query({"universe": body.get("universe"), "weights": body.get("weights"),
                     "sector_neutral": body.get("sector_neutral")})
    data, ingested, _ = raw(p["universe"])
    res = score(data["stocks"], p["weights"], p["neutral"])
    row = next((r for r in res["rows"] if r["ticker"] == ticker), None)
    if not row:
        raise LookupError(f"{ticker} não está ranqueado em {p['universe']} / {ticker} is not ranked in {p['universe']}")
    wtxt = ",".join(f"{p['weights'][x]:g}" for x in PILLAR_IDS)
    ck = f"qrank:ai:v1:{p['universe']}:{ticker}:{ingested}:{wtxt}:{int(p['neutral'])}:{lang}"
    hit = store.kv_get(ck)
    if hit:
        return {**json.loads(hit), "cached": True}
    try:
        ai._key()
        ai.require_consent()
    except ValueError as e:
        return {"disabled": str(e)}
    req = {**ai.base_body(AI_MODEL, AI_EFFORT, 3_000),
           "system": [{"type": "text", "text": AI_SYSTEM.replace("{lang}", "Brazilian Portuguese" if lang == "pt" else "English")}],
           "messages": [{"role": "user", "content": f"<row>\n{_row_text(row, len(res['rows']), p['universe'], p['neutral'])}\n</row>"}]}
    req["output_config"] = {**req["output_config"], "format": {"type": "json_schema", "schema": AI_SCHEMA}}
    msg = ai.call("qrank_note", req, ref=f"{p['universe']}:{ticker}")
    if msg.get("stop_reason") == "refusal":
        raise ValueError("a IA recusou esta linha / the AI refused this line")
    try:
        r = json.loads(ai.text_of(msg))
    except ValueError:
        raise ValueError("a IA devolveu uma nota inválida / the AI returned an invalid note") from None
    out = {"ticker": ticker, "universe": p["universe"], "summary": str(r.get("summary") or "")[:1200],
           "drivers": [str(x)[:240] for x in (r.get("drivers") or [])[:4]],
           "drags": [str(x)[:240] for x in (r.get("drags") or [])[:4]],
           "gaps": [str(x)[:240] for x in (r.get("gaps") or [])[:4]],
           "model": AI_MODEL, "cost": msg.get("_cost"), "at": now_iso(), "note": ai.NOTE_AI, "vintage": ingested}
    store.kv_set(ck, json.dumps(out, ensure_ascii=False))
    return {**out, "cached": False}


ROUTES_GET = [(r"^/api/qrank$", h_qrank)]
ROUTES_POST = [(r"^/api/qrank/ai$", h_qrank_ai)]
