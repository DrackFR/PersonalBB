"""Comparable-companies table (COMP) on brapi Pro fundamentals.

Per company: price, market cap, EV, P/L, P/VP, EV/EBITDA, EV/Receita, dividend
yield, ROE, ROIC, margins, dívida líquida/EBITDA and brapi's third-party
analyst fields. Each value records its basis: "provided" (taken from brapi as
is) or "computed" (derived here from brapi inputs because the ratio was not
given). ROIC and dívida líquida/EBITDA are always computed. Missing inputs give
null, never 0; valuation multiples with a non-positive value are not
meaningful and become null too (noted per row).

Peers: an explicit list, else same `sector` from brapi's asset list ranked by
closeness of market cap (|log(mcap / target mcap)|), one share class per
company. peers_by=activity takes instead the issuers brapi v2 lists under the
target's main revenue activity (/revenue-sources/compare: the activity with the
largest share of the latest fiscal year's segment sum), mapped to their most
liquid B3 class and ranked the same way; when brapi cannot answer it falls back
to the sector (said in `selection.activity_error`). Median/mean rows cover peers
only (not the target), and the target's premium/discount is target / median - 1.

Optional columns (OPTIONAL, hidden by default in the UI): beta, debt/equity,
current ratio, PEG and revenue / earnings growth — brapi v2 statistics /
financial-data fields the original table did not show, always "provided".

Routes are exposed via ROUTES_GET for app.py to mount.
"""

import math
import re
import statistics

from . import config, fixtures
from .net import SourceError
from .sources import brapi_pro

TAX_RATE = 0.34  # IR + CSLL, used only when brapi has no cleanNopat

# key, pt label, en label, kind (multiple | pct | money | price | count | text)
METRICS = [
    ("price", "Preço", "Price", "price"),
    ("market_cap", "Valor de mercado", "Market cap", "money"),
    ("ev", "EV", "EV", "money"),
    ("pe", "P/L", "P/E", "multiple"),
    ("pvp", "P/VP", "P/B", "multiple"),
    ("ev_ebitda", "EV/EBITDA", "EV/EBITDA", "multiple"),
    ("ev_revenue", "EV/Receita", "EV/Revenue", "multiple"),
    ("dy", "Dividend yield", "Dividend yield", "pct"),
    ("roe", "ROE", "ROE", "pct"),
    ("roic", "ROIC", "ROIC", "pct"),
    ("gross_margin", "Margem bruta", "Gross margin", "pct"),
    ("ebitda_margin", "Margem EBITDA", "EBITDA margin", "pct"),
    ("net_margin", "Margem líquida", "Net margin", "pct"),
    ("net_debt_ebitda", "Dív. líq./EBITDA", "Net debt/EBITDA", "multiple"),
    ("target_mean", "Preço-alvo médio (terceiros)", "Mean target (third-party)", "price"),
    ("target_upside", "Potencial vs alvo (terceiros)", "Upside to target (third-party)", "pct"),
    ("n_analysts", "Nº analistas (terceiros)", "# analysts (third-party)", "count"),
    ("recommendation", "Recomendação (terceiros)", "Recommendation (third-party)", "text"),
]
# Optional columns (brapi v2 statistics / financial-data as given; hidden by default in the UI). Kept apart from
# METRICS, which W (monitorfields), FLDS (fields) and the keyless COMP (compfree) also list.
OPTIONAL_METRICS = [
    ("beta", "Beta", "Beta", "ratio"),
    ("debt_to_equity", "Dívida/PL", "Debt/Equity", "ratio"),
    ("current_ratio", "Liquidez corrente", "Current ratio", "ratio"),
    ("peg", "PEG", "PEG", "ratio"),
    ("revenue_growth", "Cresc. receita", "Revenue growth", "pct"),
    ("earnings_growth", "Cresc. lucro", "Earnings growth", "pct"),
]
OPTIONAL = {k for k, *_ in OPTIONAL_METRICS}
# Peer statistics skip absolute prices, counts and text (a median share price means nothing).
STAT_KEYS = [k for k, *_, kind in METRICS + OPTIONAL_METRICS if kind not in ("text", "price", "count")]
POSITIVE_ONLY = {"pe", "pvp", "ev_ebitda", "ev_revenue"}
THIRD_PARTY = ["target_mean", "target_high", "target_low", "target_upside", "recommendation",
               "recommendation_mean", "n_analysts"]

_TICKER = re.compile(r"^[A-Z0-9]{4,6}[0-9]{1,2}[A-Z]?$")


# ------------------------------------------------------------------ helpers

def _f(v):
    """Numeric or None (brapi uses null; never treat a missing value as 0)."""
    if isinstance(v, bool) or v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _div(a, b):
    a, b = _f(a), _f(b)
    if a is None or b is None or b == 0:
        return None
    return a / b


def _sum(*vals):
    """Sum of present values; None if every input is missing."""
    xs = [_f(v) for v in vals]
    xs = [x for x in xs if x is not None]
    return sum(xs) if xs else None


def _latest(rows) -> dict:
    """Most recent annual statement row (consolidated preferred on ties)."""
    rows = [r for r in rows or [] if isinstance(r, dict) and r.get("endDate")]
    if not rows:
        return {}
    rows.sort(key=lambda r: (str(r["endDate"])[:10], r.get("consolidationType") == "consolidated"), reverse=True)
    return rows[0]


def root(ticker: str) -> str:
    """Company root of a B3 ticker (PETR4 -> PETR)."""
    return re.sub(r"\d+[A-Z]?$", "", ticker.upper())


def _is_fractional(ticker: str) -> bool:
    return bool(re.match(r"^[A-Z]{4}\d{1,2}F$", ticker.upper()))


def parse_tickers(s) -> list[str]:
    if not s:
        return []
    items = s if isinstance(s, (list, tuple)) else re.split(r"[,\s;]+", str(s))
    out = []
    for x in items:
        x = x.strip().upper()
        if not x:
            continue
        if not _TICKER.match(x):
            raise ValueError(f"ticker inválido: {x} / invalid ticker: {x}")
        if x not in out:
            out.append(x)
    return out


# ------------------------------------------------------------------ metrics

def metrics(rec: dict, list_item: dict | None = None) -> dict:
    """One comps row from a brapi /api/quote/{t}?modules=... result."""
    d = rec.get("data") or {}
    ks = d.get("defaultKeyStatistics") or {}
    fd = d.get("financialData") or {}
    prof = d.get("summaryProfile") or {}
    inc = _latest(d.get("incomeStatementHistory"))
    bal = _latest(d.get("balanceSheetHistory"))
    row = {"ticker": rec["ticker"], "name": d.get("longName") or d.get("shortName"),
           "sector": (list_item or {}).get("sector") or prof.get("sectorDisp") or prof.get("sector"),
           "subsector": (list_item or {}).get("subsector") or prof.get("industryDisp") or prof.get("industry"),
           "statement_date": inc.get("endDate") or bal.get("endDate"),
           "source": rec.get("source"), "ingested_at": rec.get("ingested_at"), "stale": rec.get("stale", False)}
    basis, notes = {}, []

    def put(key, provided=None, computed=None):
        """First non-None provided value wins; else the computed candidate."""
        for v in provided or []:
            v = _f(v)
            if v is not None:
                row[key], basis[key] = v, "provided"
                break
        else:
            v = _f(computed() if callable(computed) else computed)
            row[key] = v
            if v is not None:
                basis[key] = "computed"
        if key in POSITIVE_ONLY and row[key] is not None and row[key] <= 0:
            notes.append(f"{key}: valor não significativo ({row[key]:.2f}) -> nulo")
            row[key] = None
            basis.pop(key, None)

    # Inputs (TTM from financialData, latest annual statements as fallback).
    revenue = _f(fd.get("totalRevenue")) if _f(fd.get("totalRevenue")) is not None else _f(inc.get("totalRevenue"))
    ebitda = _f(fd.get("ebitda")) if _f(fd.get("ebitda")) is not None else _f(inc.get("cleanEbitda"))
    gross = _f(fd.get("grossProfits")) if _f(fd.get("grossProfits")) is not None else _f(inc.get("grossProfit"))
    net_income = _f(ks.get("netIncomeToCommon")) if _f(ks.get("netIncomeToCommon")) is not None else _f(inc.get("netIncome"))
    equity = _f(bal.get("shareholdersEquity")) if _f(bal.get("shareholdersEquity")) is not None \
        else _f(bal.get("totalStockholderEquity"))
    debt = _f(fd.get("totalDebt"))
    if debt is None:
        debt = _sum(bal.get("loansAndFinancing"), bal.get("longTermLoansAndFinancing"),
                    bal.get("debentures"), bal.get("longTermDebentures"))
    cash = _f(fd.get("totalCash"))
    if cash is None:
        cash = _sum(bal.get("cash"), bal.get("shortTermInvestments"))
    net_debt = _f(fd.get("netDebt"))
    if net_debt is None and debt is not None and cash is not None:
        net_debt = debt - cash
    shares = _f(ks.get("sharesOutstanding"))

    put("price", [d.get("regularMarketPrice"), fd.get("currentPrice")])
    put("market_cap", [d.get("marketCap"), ks.get("marketCap"), (list_item or {}).get("market_cap")],
        lambda: row["price"] * shares if row["price"] is not None and shares is not None else None)
    mcap = row["market_cap"]
    put("ev", [ks.get("enterpriseValue")], lambda: mcap + net_debt if mcap is not None and net_debt is not None else None)
    ev = row["ev"]
    put("pe", [d.get("priceEarnings"), ks.get("trailingPE")],
        lambda: _div(mcap, net_income) if mcap is not None and net_income is not None
        else _div(row["price"], ks.get("trailingEps") or d.get("earningsPerShare")))
    put("pvp", [ks.get("priceToBook")], lambda: _div(mcap, equity))
    put("ev_ebitda", [ks.get("enterpriseToEbitda"), fd.get("enterpriseToEbitda")], lambda: _div(ev, ebitda) if ebitda and ebitda > 0 else None)
    put("ev_revenue", [ks.get("enterpriseToRevenue"), fd.get("enterpriseToRevenue")], lambda: _div(ev, revenue))
    put("dy", [ks.get("dividendYield"), ks.get("yield")])
    put("roe", [fd.get("returnOnEquity")], lambda: _div(net_income, equity) if equity and equity > 0 else None)

    def roic():
        nopat = _f(inc.get("cleanNopat"))
        if nopat is None and _f(inc.get("ebit")) is not None:
            nopat = _f(inc.get("ebit")) * (1 - TAX_RATE)
        invested = equity + net_debt if equity is not None and net_debt is not None else None
        return _div(nopat, invested) if invested and invested > 0 else None
    put("roic", [], roic)
    put("gross_margin", [fd.get("grossMargins"), fd.get("grossMargin")], lambda: _div(gross, revenue))
    put("ebitda_margin", [fd.get("ebitdaMargins"), fd.get("ebitdaMargin")], lambda: _div(ebitda, revenue))
    put("net_margin", [fd.get("profitMargins"), fd.get("netMargin"), ks.get("profitMargins")],
        lambda: _div(net_income, revenue))
    put("net_debt_ebitda", [], lambda: _div(net_debt, ebitda) if ebitda and ebitda > 0 else None)
    put("beta", [ks.get("beta"), d.get("beta")])
    put("debt_to_equity", [fd.get("debtToEquity")])
    put("current_ratio", [fd.get("currentRatio")])
    put("peg", [ks.get("pegRatio")])
    put("revenue_growth", [fd.get("revenueGrowth")])
    put("earnings_growth", [fd.get("earningsGrowth")])
    if ebitda is not None and ebitda <= 0:
        notes.append("EBITDA não positivo: EV/EBITDA e dív. líq./EBITDA nulos")

    # Third-party analyst consensus as exposed by brapi (often null).
    put("target_mean", [fd.get("targetMeanPrice")])
    put("target_high", [fd.get("targetHighPrice")])
    put("target_low", [fd.get("targetLowPrice")])
    put("recommendation_mean", [fd.get("recommendationMean")])
    put("n_analysts", [fd.get("numberOfAnalystOpinions")])
    row["recommendation"] = fd.get("recommendationKey") or None
    if row["recommendation"]:
        basis["recommendation"] = "provided"
    put("target_upside", [], lambda: _div(row["target_mean"], row["price"]) - 1
        if _div(row["target_mean"], row["price"]) is not None else None)
    row["basis"] = basis
    row["notes"] = notes
    return row


def _stats(rows: list[dict]) -> tuple[dict, dict, dict]:
    med, mean, cnt = {}, {}, {}
    for k in STAT_KEYS:
        xs = [r[k] for r in rows if r.get(k) is not None]
        cnt[k] = len(xs)
        med[k] = statistics.median(xs) if xs else None
        mean[k] = statistics.fmean(xs) if xs else None
    return med, mean, cnt


def premium(target: dict, med: dict) -> dict:
    """target / median - 1 where both exist and the median is positive."""
    out = {}
    for k in STAT_KEYS:
        t, m = target.get(k), med.get(k)
        out[k] = (t / m - 1) if t is not None and m is not None and m > 0 else None
    return out


# ------------------------------------------------------------------ peers

def select_peers(ticker: str, stocks: list[dict], n: int = 8) -> tuple[list[str], dict]:
    """Same-sector peers ranked by market-cap closeness; one class per company."""
    ticker = ticker.upper()
    by_t = {s["stock"].upper(): s for s in stocks if s.get("stock")}
    me = by_t.get(ticker)
    if not me:
        raise LookupError(f"{ticker} não está na lista de ativos brapi; informe os pares (COMP {ticker} PAR1 PAR2 …) / {ticker} is not in the brapi asset list; provide the peers (COMP {ticker} PEER1 PEER2 ...)")
    sector, mcap = me.get("sector"), _f(me.get("market_cap"))
    if not sector:
        raise LookupError(f"brapi não informa o setor de {ticker}; informe os pares manualmente / brapi does not report the sector of {ticker}; provide the peers manually")
    best = {}  # root -> most liquid class
    for t, s in by_t.items():
        if s.get("sector") != sector or root(t) == root(ticker) or _is_fractional(t):
            continue
        if s.get("type") not in (None, "stock") or _f(s.get("market_cap")) is None or _f(s["market_cap"]) <= 0:
            continue
        cur = best.get(root(t))
        if cur is None or (_f(s.get("volume")) or 0) > (_f(cur.get("volume")) or 0):
            best[root(t)] = s
    def dist(s):
        if mcap is None or mcap <= 0:
            return 0.0
        return abs(math.log(_f(s["market_cap"]) / mcap))
    ranked = sorted(best.values(), key=lambda s: (dist(s), -(_f(s.get("volume")) or 0), s["stock"]))
    return [s["stock"].upper() for s in ranked[:n]], {"sector": sector, "candidates": len(best),
                                                      "target_market_cap": mcap}


def main_activity(ticker: str, force: bool = False) -> dict | None:
    """{"activity", "label", "share", "year"} of the target's largest revenue activity (brapi v2 revenue sources,
    latest fiscal year with segments), or None when brapi has none."""
    from .sources import brapi_stocks as bs
    res = bs.revenue_sources([ticker], force=force)
    for r in res["results"]:
        years = [y for y in r.get("years") or [] if y.get("activities")]
        if not years:
            continue
        y = max(years, key=lambda y: y.get("fiscalYear") or 0)
        a = max(y["activities"], key=lambda a: _f(a.get("share")) or 0)
        return {"activity": a.get("activity"), "label": a.get("activityLabel"), "share": _f(a.get("share")),
                "year": y.get("fiscalYear")}
    return None


def activity_peers(ticker: str, stocks: list[dict], n: int = 8, force: bool = False) -> tuple[list[str], dict]:
    """Issuers with revenue in the target's main activity (brapi v2 /revenue-sources/compare), each as its most
    liquid B3 share class in brapi's asset list, ranked by market-cap closeness like select_peers."""
    from .sources import brapi_stocks as bs
    act = main_activity(ticker, force)
    if not act or not act.get("activity"):
        raise LookupError(f"brapi v2 não tem fontes de receita para {ticker} / brapi v2 has no revenue sources for {ticker}")
    cmp = bs.revenue_compare(act["activity"], force=force).get("data") or {}
    issuers = cmp.get("issuers") or []
    roots = {str(x.get("issuerCode") or "").upper() for x in issuers if x.get("issuerCode")}
    roots.discard(root(ticker))
    by_t = {s["stock"].upper(): s for s in stocks if s.get("stock")}
    mcap = _f((by_t.get(ticker.upper()) or {}).get("market_cap"))
    best = {}
    for t, s in by_t.items():
        if root(t) not in roots or _is_fractional(t) or s.get("type") not in (None, "stock"):
            continue
        if _f(s.get("market_cap")) is None or _f(s["market_cap"]) <= 0:
            continue
        cur = best.get(root(t))
        if cur is None or (_f(s.get("volume")) or 0) > (_f(cur.get("volume")) or 0):
            best[root(t)] = s

    def dist(s):
        return abs(math.log(_f(s["market_cap"]) / mcap)) if mcap and mcap > 0 else 0.0
    ranked = sorted(best.values(), key=lambda s: (dist(s), -(_f(s.get("volume")) or 0), s["stock"]))
    if not ranked:
        raise LookupError(f"nenhum emissor listado na B3 em {act['activity']} / no B3-listed issuer in {act['activity']}")
    return [s["stock"].upper() for s in ranked[:n]], {
        "activity": act["activity"], "activity_label": act.get("label"), "activity_share": act.get("share"),
        "activity_year": act.get("year"), "issuers": len(issuers), "candidates": len(best),
        "target_market_cap": mcap, "activity_source": bs.SOURCE}


# ------------------------------------------------------------------ main

def _build(ticker: str, peers: list[str], records: dict, list_by_t: dict, selection: dict,
           missing: list[str], errors: list[str], source: str) -> dict:
    if ticker not in records:
        det = f" ({'; '.join(errors).replace(' / ', ' | ')})" if errors else ""
        raise LookupError(f"{ticker}: sem dados na brapi Pro{det} / {ticker}: no data on brapi Pro{det}")
    target = {**metrics(records[ticker], list_by_t.get(ticker)), "role": "target"}
    rows = [{**metrics(records[p], list_by_t.get(p)), "role": "peer"} for p in peers if p in records]
    if source != fixtures.SOURCE:  # fictitious fixture tickers never go to Yahoo
        yahoo_consensus([target, *rows], errors)
    med, mean, cnt = _stats(rows)
    ingested = [r["ingested_at"] for r in [target, *rows] if r.get("ingested_at")]
    return {
        "ticker": ticker, "target": target, "peers": rows, "rows": [target, *rows],
        "median": med, "mean": mean, "count": cnt, "premium_vs_median": premium(target, med),
        "metrics": [{"key": k, "pt": pt, "en": en, "kind": kind, "third_party": k in THIRD_PARTY,
                     "optional": k in OPTIONAL} for k, pt, en, kind in METRICS + OPTIONAL_METRICS],
        "third_party_fields": THIRD_PARTY,
        "selection": selection, "missing": missing, "errors": errors,
        "source": source, "ingested_at": min(ingested) if ingested else None,
        "ingested_at_max": max(ingested) if ingested else None,
        "stale": any(r.get("stale") for r in [target, *rows]),
    }


def yahoo_consensus(rows: list[dict], errors: list[str]) -> None:
    """Fill the third-party consensus fields brapi left empty from Yahoo (analyst.py, cached per symbol); the basis of
    each filled field is "yahoo". Only rows with no brapi target are asked, so a full brapi answer costs nothing."""
    from . import analyst  # lazy: analyst -> ee -> eeg import this module's peers lazily too
    fails = 0
    for r in rows:
        if r.get("target_mean") is not None or not r.get("ticker"):
            continue
        try:
            y = analyst.compact(analyst.snapshot(r["ticker"]))
        except Exception:  # noqa: BLE001 — a Yahoo miss leaves the brapi row as it was
            fails += 1
            continue
        basis = r.setdefault("basis", {})
        for k in THIRD_PARTY:
            if r.get(k) is None and y.get(k) is not None:
                r[k] = y[k]
                basis[k] = "yahoo"
        if r.get("target_upside") is None and r.get("target_mean") and r.get("price"):
            r["target_upside"] = r["target_mean"] / r["price"] - 1
            basis["target_upside"] = "yahoo"
    if fails:
        errors.append(f"consenso Yahoo indisponível para {fails} ativo(s)")


def comps(ticker: str, peers=None, n: int = 8, force: bool = False, peers_by: str | None = None) -> dict:
    ticker = ticker.upper()
    n = max(1, min(int(n), 30))
    explicit = [p for p in parse_tickers(peers) if p != ticker]
    if ticker == fixtures.TICKER or config.MODE == "fixtures":
        return fixture_comps(ticker, explicit, n)
    lst = None
    list_by_t = {}
    if explicit:
        selection = {"method": "explicit"}
        try:  # the list only adds sector labels here; failure is not fatal
            lst = brapi_pro.quote_list()
        except Exception:
            lst = None
    else:
        lst = brapi_pro.quote_list(force)
        selection, act_error = None, None
        if peers_by == "activity":
            try:
                explicit, info = activity_peers(ticker, lst["stocks"], n, force)
                selection = {"method": "activity", **info, "list_source": lst["source"],
                             "list_ingested_at": lst["ingested_at"]}
            except (LookupError, SourceError, ValueError) as e:  # TokenMissing is a LookupError
                act_error = str(e)
        if selection is None:
            explicit, info = select_peers(ticker, lst["stocks"], n)
            selection = {"method": "sector", **info, "list_source": lst["source"], "list_ingested_at": lst["ingested_at"],
                         **({"activity_error": act_error} if act_error else {})}
    if lst:
        list_by_t = {s["stock"].upper(): s for s in lst["stocks"] if s.get("stock")}
    res = brapi_pro.fundamentals([ticker, *explicit], force=force)
    out = _build(ticker, explicit, res["records"], list_by_t, selection, res["missing"], res["errors"],
                 res.get("source") or brapi_pro.SOURCE)
    if res.get("v2_error"):  # brapi v2 first; these rows came from the v1 `modules=` fallback (brapi_pro)
        out["v2_error"] = res["v2_error"]
    return out


# ------------------------------------------------------------------ fixtures (FICTIONAL)

# ticker, name, price, shares (mi), revenue, ebitda, gross, net income, equity, debt, cash, dy  (R$ mi)
_FIX = [
    ("DEMO3", "Demonstração S.A. (fictícia)", 24.50, 5_000, 125_400, 34_000, 47_100, 16_000, 170_000, 90_000, 31_000, 0.055),
    ("DEMA3", "Alfa Demonstrativa S.A. (fictícia)", 18.20, 4_000, 98_000, 22_500, 35_000, 9_800, 110_000, 60_000, 12_000, 0.042),
    ("DEMB3", "Beta Exemplo S.A. (fictícia)", 41.00, 3_500, 150_000, 41_000, 60_200, 21_500, 190_000, 120_000, 40_000, 0.071),
    ("DEMC4", "Gama Ilustrativa S.A. (fictícia)", 9.75, 9_000, 70_500, 15_200, 21_000, -2_300, 60_000, 55_000, 8_000, None),
    ("DEMD3", "Delta Modelo S.A. (fictícia)", 63.10, 1_200, 52_000, 11_800, 19_400, 6_100, 48_000, 14_000, 9_500, 0.038),
    ("DEME3", "Épsilon Teste S.A. (fictícia)", 12.40, 6_500, 88_000, 19_900, 30_100, 8_700, 95_000, 70_000, 15_000, 0.064),
    ("DEMF3", "Zeta Simulada S.A. (fictícia)", 30.30, 2_000, 40_000, None, 13_000, 4_200, 41_000, None, 6_000, 0.050),
]


def _fixture_record(row) -> dict:
    t, name, price, shares, rev, ebitda, gross, ni, eq, debt, cash, dy = row
    m = 1e6
    data = {
        "symbol": t, "longName": name, "regularMarketPrice": price, "marketCap": price * shares * m,
        "defaultKeyStatistics": {"sharesOutstanding": shares * m, "netIncomeToCommon": ni * m, "dividendYield": dy},
        "financialData": {"totalRevenue": rev * m, "ebitda": ebitda * m if ebitda is not None else None,
                          "grossProfits": gross * m, "totalDebt": debt * m if debt is not None else None,
                          "totalCash": cash * m,
                          # third-party consensus only on the target, to show the labelling
                          "targetMeanPrice": 28.0 if t == fixtures.TICKER else None,
                          "numberOfAnalystOpinions": 5 if t == fixtures.TICKER else None,
                          "recommendationKey": "buy" if t == fixtures.TICKER else None},
        "balanceSheetHistory": [{"type": "yearly", "endDate": "2025-12-31", "consolidationType": "consolidated",
                                 "shareholdersEquity": eq * m}],
        "incomeStatementHistory": [{"type": "yearly", "endDate": "2025-12-31", "consolidationType": "consolidated",
                                    "totalRevenue": rev * m, "netIncome": ni * m,
                                    "ebit": (ebitda * 0.8 * m) if ebitda is not None else None}],
        "summaryProfile": {"sectorDisp": "Fictício - Dados de Teste"},
    }
    return {"ticker": t, "data": data, "source": fixtures.SOURCE, "ingested_at": None, "stale": False}


def fixture_stocks() -> list[dict]:
    return [{"stock": r[0], "name": r[1], "close": r[2], "market_cap": r[2] * r[3] * 1e6, "volume": 1e6 * (i + 1),
             "sector": "Fictício - Dados de Teste", "subsector": None, "type": "stock"} for i, r in enumerate(_FIX)]


def fixture_comps(ticker: str, peers: list[str], n: int) -> dict:
    """Deterministic synthetic comps for DEMO3 (offline UI); same pipeline as live."""
    if ticker != fixtures.TICKER:
        raise LookupError(f"modo fixtures: COMP disponível só para {fixtures.TICKER} / fixtures mode: COMP available only for {fixtures.TICKER}")
    records = {r[0]: _fixture_record(r) for r in _FIX}
    stocks = fixture_stocks()
    if peers:
        selection = {"method": "explicit"}
    else:
        peers, info = select_peers(ticker, stocks, n)
        selection = {"method": "sector", **info, "list_source": fixtures.SOURCE, "list_ingested_at": None}
    out = _build(ticker, peers, records, {s["stock"]: s for s in stocks}, selection,
                 [p for p in peers if p not in records], [], fixtures.SOURCE)
    out["fixture"] = True
    return out


# ------------------------------------------------------------------ routes

def h_comps(q, ticker):
    """q: peers= explicit list, n= peer count, peers_by=sector (default) | activity (brapi v2 revenue sources)."""
    by = (q.get("peers_by") or "").lower() or None
    if by not in (None, "sector", "activity"):
        raise ValueError("peers_by deve ser sector ou activity / peers_by must be sector or activity")
    return comps(ticker, q.get("peers"), int(q.get("n") or 8), force=q.get("refresh") == "1", peers_by=by)


def h_pro(q, ticker):
    """Raw brapi Pro modules for one ticker (cached), for inspection panels."""
    t = ticker.upper()
    if t == fixtures.TICKER:
        rec = _fixture_record(_FIX[0])
        return {**rec, "modules": list(brapi_pro.MODULES), "fixture": True}
    res = brapi_pro.fundamentals([t], q.get("modules"), force=q.get("refresh") == "1")
    if t not in res["records"]:
        det = f" ({'; '.join(res['errors']).replace(' / ', ' | ')})" if res["errors"] else ""
        raise LookupError(f"{t}: sem dados na brapi Pro{det} / {t}: no data on brapi Pro{det}")
    return {**res["records"][t], "errors": res["errors"], **({"v2_error": res["v2_error"]} if res.get("v2_error") else {})}


def h_pro_list(q):
    """brapi asset list, optionally filtered by sector (q: sector=)."""
    lst = {"stocks": fixture_stocks(), "source": fixtures.SOURCE, "ingested_at": None, "stale": False} \
        if config.MODE == "fixtures" else brapi_pro.quote_list(q.get("refresh") == "1")
    stocks = lst["stocks"]
    if q.get("sector"):
        stocks = [s for s in stocks if s.get("sector") == q["sector"]]
    return {**lst, "stocks": stocks, "sectors": sorted({s["sector"] for s in lst["stocks"] if s.get("sector")})}


ROUTES_GET = [
    (r"^/api/comps/([A-Za-z0-9.]+)$", h_comps),
    (r"^/api/pro/([A-Za-z0-9.]+)$", h_pro),
    (r"^/api/pro-list$", h_pro_list),
]
