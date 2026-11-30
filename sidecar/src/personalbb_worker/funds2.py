"""brapi v2 fund and ETF routes (sources/brapi_funds2.py), the LEDGER look-through and the brapi-first paths of FHLD,
FFLOW <CNPJ> and MEMB.

Routes (GET, all under /api/fundsv2/…; parameters are brapi's own names, validated, see brapi_funds2.ENDPOINTS):
  holdings, exposure, holders, crowding, crowding/history, crowding/timeline, holdings/history, indexes/composition,
  screener — the new endpoints; list, indicators, nav/history, dividends, profile, portfolio, fiagro/reports,
  fiagro/portfolio, fidc/reports, fidc/portfolio, fip/reports — the per-ticker endpoints of FUND with every parameter
  (cnpjs= reaches funds without a ticker). Every answer: {endpoint, params, data, source, ingested_at, stale, fixture}.

Portfolio scope (personal in ai_exposure): scope=portfolio (or symbols=PORT / CARTEIRA) on a per-fund endpoint uses the
fund-like tickers (units ending in 11–15, CNPJs) of today's open LEDGER positions; holders?scope=portfolio gives the
fund-holder summary of each held stock (brapi's own direct|indirect|all scope goes in reach=); crowding,
crowding/timeline and screener filter brapi's ranking to the held tickers; indexes/composition?scope=portfolio adds the
portfolio's weight and the active weight to every member; holdings/history?asset=PORT gives one fund's position in each
held stock.

LOOK-THROUGH (/api/fundsv2/lookthrough, = exposure?scope=portfolio): the holdings and BRL values of EXPO
(exposure.load_book — the same valuation: last CHART close, USD at PTAX); funds held by CNPJ (a 14-digit ticker in the
LEDGER, which CHART cannot price) at qty × the latest NAV per unit (brapi indicators, else the CVM daily report). The
B3 part (stocks, units, BDRs, ETFs, FIIs, funds) goes to brapi /funds/exposure as WEIGHTS only ("PETR4:12.5%"), so
brapi never sees the money; brapi opens every fund down to the final assets and joins share classes and BDRs by
company. US stocks, crypto and macro holdings stay local lines (their own issuer, no look-through). Results: exposure by
issuer (direct + via funds, with the paths: "via BOVA11 + fundos você tem X% em PETR"), by held asset (what each input
resolves to), by asset class, sector (brapi's sector names) and country; overlap between funds and direct positions;
concentration (top-1/5/10 and HHI by issuer, as EXPO computes it). Fallback when brapi is unavailable: direct
positions as their own issuers, plus the funds whose equity positions are already in the CVM CDA tables of FHLD
(cvmf_cda_pos, by fund CNPJ; nothing is downloaded); every other fund stays one opaque line. `source_used` says which.

brapi-first elsewhere (brapifirst.prefer; the original source answers when brapi fails):
  * FHLD <ticker> (cvmfunds.h_fhld): brapi /funds/holders (scope direct, or indirect / all, which CVM cannot do) in
    FHLD's shape; CVM CDA inverted as the fallback, and for an ISIN or HIST (13-month history: CVM only).
  * FFLOW <CNPJ> (cvmfunds.h_fflow_fund): one fund's months from brapi /funds/nav/history (daily NAV, subscriptions,
    redemptions) + /funds/list; CVM informe diário as the fallback. FFLOW by class or manager stays CVM: brapi has no
    flow aggregate by CVM class or by manager.
  * MEMB (members.members): B3's portfolio of the day stays first — brapi's composition is the tracking ETF's CDA, months
    old and approximated, so it is not the same data; brapi answers when B3 fails, or first with source=brapi.
"""

import math
import re
from datetime import date

from . import brapifirst, config
from .net import SourceError
from .sources import brapi_funds2 as B2

_FUNDLIKE = re.compile(r"^[A-Z]{4}1[1-5][A-Z]?$")
PORT_WORDS = ("PORT", "CARTEIRA", "LEDGER")
FHLD_PAGES = 5            # FHLD: up to 500 holder funds (brapi pages of 100); the summary totals cover all of them
LOOK_LIMIT = 500          # look-through: companies on one page (brapi's maximum); the rest is summed as "outras"
HOLDERS_PORT_MAX = 15     # holders?scope=portfolio: stocks summarised (largest positions first)
HIST_PORT_MAX = 10


def _f(x):
    try:
        return float(x) if x is not None else None
    except (TypeError, ValueError):
        return None


def is_portfolio(q: dict) -> bool:
    if str(q.get("scope") or "").lower() in ("portfolio", "carteira"):
        return True
    return any(str(q.get(k) or "").strip().upper() in PORT_WORDS for k in ("symbols", "symbol", "tickers", "asset"))


def portfolio_public(q: dict, g: tuple = ()) -> bool:
    """ai_exposure PUBLIC_WHEN predicate: the explicit form is public, the LEDGER form personal."""
    return not is_portfolio(q)


def _portfolio_ids() -> tuple[list[str], list[str]]:
    """(fund-like tickers, CNPJs) among today's open LEDGER positions."""
    tickers = brapifirst.portfolio_tickers()
    cnpjs = [B2.digits(t) for t in tickers if B2.is_cnpj(t)]
    funds = [t.upper() for t in tickers if _FUNDLIKE.match(t.upper())]
    return funds, cnpjs


def _stocks_of_portfolio() -> list[str]:
    return [t.upper() for t in brapifirst.portfolio_tickers() if re.match(r"^[A-Z]{4}\d{1,2}[A-Z]?$", t.upper())]


def _envelope(r: dict, **extra) -> dict:
    return {**r, **extra}


# ------------------------------------------------------------------ generic per-endpoint handlers

FUND_ENDPOINTS = ("holdings", "list", "indicators", "nav_history", "dividends", "profile", "portfolio", "fiagro_reports",
                  "fiagro_portfolio", "fidc_reports", "fidc_portfolio", "fip_reports")


def generic(endpoint: str, q: dict) -> dict:
    force = q.get("refresh") == "1"
    if endpoint in FUND_ENDPOINTS and is_portfolio(q):
        funds, cnpjs = _portfolio_ids()
        if not funds and not cnpjs:
            raise ValueError("carteira sem fundos, ETFs ou FIIs no LEDGER / no fund, ETF or REIT in the LEDGER portfolio")
        qq = {k: v for k, v in q.items() if k not in ("scope", "symbols", "cnpjs")}
        if funds:
            qq["symbols"] = ",".join(funds[:20])
        if cnpjs:
            qq["cnpjs"] = ",".join(cnpjs[:20])
        return _envelope(B2.fetch(endpoint, qq, force), scope="portfolio",
                         portfolio={"funds": funds, "cnpjs": cnpjs, "truncated": len(funds) > 20 or len(cnpjs) > 20})
    return _envelope(B2.fetch(endpoint, q, force), scope="explicit")


def _h(endpoint):
    return lambda q: generic(endpoint, q)


# ------------------------------------------------------------------ holders, crowding, composition, screener, history

def holders(q: dict) -> dict:
    force = q.get("refresh") == "1"
    if not is_portfolio(q):
        return _envelope(B2.fetch("holders", q, force), scope="explicit")
    stocks = _stocks_of_portfolio()[:HOLDERS_PORT_MAX]
    if not stocks:
        raise ValueError("carteira sem ações no LEDGER / no stock in the LEDGER portfolio")
    reach = q.get("reach") or "direct"
    rows, errors, srcs = [], {}, []
    for t in stocks:
        try:
            r = B2.fetch("holders", {"symbol": t, "scope": reach, "limit": 5, "issuer": q.get("issuer") or ""}, force)
        except (SourceError, LookupError) as e:
            if isinstance(e, B2.TokenMissing):
                raise
            errors[t] = str(e)
            continue
        d, s = r["data"], r["data"].get("summary") or {}
        srcs.append(r)
        top = d.get("funds") or []
        rows.append({"symbol": t, "name": (d.get("asset") or {}).get("name"), "reference_date": d.get("reference_date"),
                     "funds_count": s.get("funds_count"), "total_market_value": s.get("total_market_value"),
                     "total_value": s.get("total_value"), "buyers": s.get("buyers_count"), "sellers": s.get("sellers_count"),
                     "change_value": s.get("change_value"),
                     "top": [{"symbol": f.get("symbol"), "cnpj": f.get("cnpj"), "name": f.get("name"),
                              "weight": f.get("weight"), "market_value": f.get("market_value")} for f in top[:5]]})
    return {"endpoint": "holders", "scope": "portfolio", "reach": reach, "rows": rows, "errors": errors,
            "source": srcs[0]["source"] if srcs else B2.SOURCE,
            "ingested_at": min((r["ingested_at"] for r in srcs if r["ingested_at"]), default=None),
            "stale": any(r["stale"] for r in srcs), "fixture": config.MODE == "fixtures"}


def _held_filter(rows: list[dict], held: set[str]) -> list[dict]:
    out = []
    for r in rows:
        syms = set(r.get("b3_symbols") or []) | {r.get("symbol") or ""}
        if syms & held:
            out.append({**r, "held": sorted(syms & held)})
    return out


def crowding(q: dict) -> dict:
    force = q.get("refresh") == "1"
    if not is_portfolio(q):
        return _envelope(B2.fetch("crowding", q, force), scope="explicit")
    held = set(_stocks_of_portfolio())
    if not held:
        raise ValueError("carteira sem ações no LEDGER / no stock in the LEDGER portfolio")
    qq = {k: v for k, v in q.items() if k not in ("scope", "page", "limit")}
    r = B2.fetch_pages("crowding", {**B2.validate("crowding", qq), "limit": 500}, "companies", 2, force)
    data = dict(r["data"])
    data["companies"] = _held_filter(data.get("companies") or [], held)
    missing = sorted(held - {s for c in data["companies"] for s in c["held"]})
    return {**r, "data": data, "scope": "portfolio", "not_ranked": missing}


def crowding_timeline(q: dict) -> dict:
    force = q.get("refresh") == "1"
    if not is_portfolio(q):
        return _envelope(B2.fetch("crowding_timeline", q, force), scope="explicit")
    held = set(_stocks_of_portfolio())
    qq = {k: v for k, v in q.items() if k not in ("scope", "limit")}
    r = B2.fetch("crowding_timeline", {**qq, "limit": 300}, force)
    data = dict(r["data"])
    data["companies"] = _held_filter(data.get("companies") or [], held)
    return {**r, "data": data, "scope": "portfolio",
            "not_ranked": sorted(held - {s for c in data["companies"] for s in c["held"]})}


def screener(q: dict) -> dict:
    force = q.get("refresh") == "1"
    if not is_portfolio(q):
        return _envelope(B2.fetch("screener", q, force), scope="explicit")
    funds, cnpjs = _portfolio_ids()
    if not funds and not cnpjs:
        raise ValueError("carteira sem fundos no LEDGER / no fund in the LEDGER portfolio")
    qq = {k: v for k, v in q.items() if k not in ("scope", "page", "limit")}
    r = B2.fetch_pages("screener", {**B2.validate("screener", qq), "limit": 200}, "results", 5, force)
    want = set(funds) | set(cnpjs)
    data = dict(r["data"])
    data["results"] = [x for x in data.get("results") or []
                       if (x.get("symbol") or "").upper() in want or B2.digits(x.get("cnpj") or (x.get("fund") or {}).get("cnpj")) in want]
    return {**r, "data": data, "scope": "portfolio", "portfolio": {"funds": funds, "cnpjs": cnpjs}}


def holdings_history(q: dict) -> dict:
    force = q.get("refresh") == "1"
    if str(q.get("asset") or "").strip().upper() not in PORT_WORDS and str(q.get("scope") or "").lower() != "portfolio":
        return _envelope(B2.fetch("holdings_history", q, force), scope="explicit")
    stocks = _stocks_of_portfolio()[:HIST_PORT_MAX]
    if not stocks:
        raise ValueError("carteira sem ações no LEDGER / no stock in the LEDGER portfolio")
    base = {k: v for k, v in q.items() if k not in ("asset", "assetCnpj", "scope")}
    series, errors, last = [], {}, None
    for t in stocks:
        try:
            r = B2.fetch("holdings_history", {**base, "asset": t}, force)
        except (SourceError, LookupError) as e:
            if isinstance(e, B2.TokenMissing):
                raise
            errors[t] = str(e)
            continue
        last = r
        series.append({"asset": t, "history": r["data"].get("history") or []})
    return {"endpoint": "holdings_history", "scope": "portfolio", "fund": (last or {}).get("data", {}).get("fund"),
            "series": series, "errors": errors, "source": (last or {}).get("source", B2.SOURCE),
            "ingested_at": (last or {}).get("ingested_at"), "stale": bool((last or {}).get("stale")),
            "fixture": config.MODE == "fixtures"}


def index_composition(q: dict) -> dict:
    force = q.get("refresh") == "1"
    if not is_portfolio(q):
        return _envelope(B2.fetch("index_composition", q, force), scope="explicit")
    given = str(q.get("symbols") or "").strip()
    sym = B2.v_syms(1)("index", q.get("index") or (given if given.upper() not in PORT_WORDS else "") or "IBOV")
    r = B2.fetch("index_composition", {"symbols": sym, "limit": 500, "referenceDate": q.get("referenceDate") or ""}, force)
    idx = ((r["data"].get("indexes") or [{}])[0]) or {}
    from . import exposure
    book = exposure.load_book()
    pw = {h["ticker"].upper(): h["weight"] or 0.0 for h in book["priced"]}
    rows = []
    for h in idx.get("holdings") or []:
        s = (h.get("symbol") or "").upper()
        w = pw.get(s, 0.0)
        rows.append({**h, "portfolio_weight": w, "active_weight": w - (h.get("weight") or 0.0)})
    members = {(h.get("symbol") or "").upper() for h in idx.get("holdings") or []}
    outside = [{"symbol": t, "portfolio_weight": w} for t, w in sorted(pw.items(), key=lambda kv: -kv[1]) if t not in members]
    overlap = sum(min(r["portfolio_weight"], r.get("weight") or 0.0) for r in rows)
    active_share = 0.5 * (sum(abs(r["active_weight"]) for r in rows) + sum(o["portfolio_weight"] for o in outside))
    return {**r, "data": {**r["data"], "indexes": [{**idx, "holdings": rows}]}, "scope": "portfolio",
            "portfolio": {"value": book["value"], "outside_index": outside, "overlap": overlap,
                          "active_share": active_share, "unpriced": book["unpriced"]}}


# ------------------------------------------------------------------ LEDGER look-through

ASSET_CLASS_LABELS = {
    "equity": ("Ações", "Equities"), "fixedIncome": ("Renda fixa", "Fixed income"), "fixed_income": ("Renda fixa", "Fixed income"),
    "cash": ("Caixa", "Cash"), "commodity": ("Commodities", "Commodities"), "crypto": ("Cripto", "Crypto"),
    "fund": ("Fundos não abertos", "Funds not opened"), "other": ("Outros", "Other"),
}
# EXPO's classes that go to brapi (B3-listed or fund); the rest stay local lines
SENT_CLASSES = ("br_eq", "fii", "fund", "bdr")
LOCAL_CLASS = {"us_eq": "equity", "crypto": "crypto", "macro": "other"}


def _cnpj_nav(cnpj: str) -> tuple[float | None, str | None, str]:
    """Latest NAV per unit of a fund held by CNPJ: brapi indicators, else the CVM daily report already loaded."""
    try:
        r = B2.fetch("indicators", {"cnpjs": cnpj})
        it = next(iter(r["data"].get("items") or []), None)
        if it and it.get("nav_per_share"):
            return it["nav_per_share"], it.get("as_of"), "brapi"
    except (SourceError, LookupError):
        pass
    try:
        from . import cvmfunds
        row = cvmfunds._one("SELECT quota_end, last_day FROM cvmf_flow WHERE cnpj=? AND quota_end IS NOT NULL "
                            "ORDER BY period DESC LIMIT 1", (cnpj,))
        if row and row.get("quota_end"):
            return row["quota_end"], row.get("last_day"), "CVM"
    except Exception:  # noqa: BLE001 — the table may not exist yet
        pass
    return None, None, "—"


def _book() -> dict:
    """EXPO's book plus funds held by CNPJ, each row classified like EXPO (asset class, sector group)."""
    from . import exposure, markets, risk, sectorgroups
    book = exposure.load_book()
    if book["empty"]:
        return {**book, "rows": []}
    priced = [dict(h) for h in book["priced"]]
    tickers = [h["ticker"] for h in priced]
    try:
        groups = sectorgroups.group_of(tickers)
    except Exception:  # noqa: BLE001 — classification must not take the look-through down
        groups = {}
    rows = []
    for h in priced:
        g = groups.get(h["ticker"]) or {"id": "na", "pt": "Sem setor", "en": "No sector"}
        r = markets.route(h["ticker"])
        rows.append({**h, **exposure.classify(h["ticker"], h["currency"], g, r.market if r else None),
                     "group_pt": g["pt"], "group_en": g["en"], "valuation": "EXPO (último fechamento)"})
    unpriced = list(book["unpriced"])
    holdings, _ = risk._holdings()
    for h in holdings:
        if h["ticker"] in unpriced and B2.is_cnpj(h["ticker"]):
            nav, asof, src = _cnpj_nav(B2.digits(h["ticker"]))
            if nav:
                unpriced.remove(h["ticker"])
                rows.append({**h, "ticker": B2.digits(h["ticker"]), "price": nav, "price_date": asof, "mv": h["qty"] * nav,
                             "asset_class": "fund", "ccy": "BRL", "group_pt": "Fundo (CNPJ)", "group_en": "Fund (CNPJ)",
                             "valuation": f"qtd. × cota ({src})"})
    value = sum(r["mv"] for r in rows)
    for r in rows:
        r["weight"] = r["mv"] / value if value else None
    rows.sort(key=lambda r: -r["mv"])
    return {**book, "rows": rows, "value": value, "unpriced": unpriced}


def _issuer_of(ticker: str) -> str:
    t = ticker.upper()
    return t[:4] if re.match(r"^[A-Z]{4}\d{1,2}[A-Z]?$", t) else t


def _local_company(r: dict) -> dict:
    return {"id": f"local:{r['ticker']}", "name": r["ticker"], "symbol": r["ticker"], "b3_symbols": [r["ticker"]],
            "isin": None, "country": "US" if r["asset_class"] == "us_eq" else None, "sector": None,
            "weight": r["weight"], "value": r["mv"], "paths": [{"input": r["ticker"], "via": [], "weight": r["weight"]}],
            "paths_count": 1, "local": True}


def _split_direct(c: dict, held: set[str]) -> dict:
    """direct = paths whose input is one of the company's own tickers (or the company's line itself); the rest is via funds."""
    own = set(c.get("b3_symbols") or []) | {c.get("symbol") or ""}
    direct = sum(p.get("weight") or 0.0 for p in c.get("paths") or [] if p.get("input") in own and not p.get("via"))
    total = c.get("weight") or 0.0
    vias = sorted({p.get("input") for p in c.get("paths") or [] if p.get("input") not in own or p.get("via")} - {None})
    return {**c, "direct_weight": direct, "indirect_weight": max(0.0, total - direct), "via_inputs": vias,
            "held_directly": bool(own & held)}


def _scaled(items: list[dict] | None, share: float, value: float, key: str) -> list[dict]:
    out = []
    for x in items or []:
        w = (x.get("weight") or 0.0) * share
        out.append({**x, "weight": w, "value": w * value, "id": x.get(key)})
    return out


def _merge(buckets: list[dict], extra: dict[str, float], value: float, key: str) -> list[dict]:
    by = {b["id"]: dict(b) for b in buckets}
    for k, w in extra.items():
        b = by.setdefault(k, {key: k, "id": k, "weight": 0.0, "value": 0.0})
        b["weight"] = (b.get("weight") or 0.0) + w
        b["value"] = b["weight"] * value
    return sorted(by.values(), key=lambda b: -(b.get("weight") or 0.0))


def _concentration(weights: list[float]) -> dict:
    ws = sorted((w for w in weights if w and w > 0), reverse=True)
    hhi = sum(w * w for w in ws)
    return {"hhi": hhi, "effective_n": 1 / hhi if hhi else None, "top1": ws[0] if ws else None,
            "top5": sum(ws[:5]), "top10": sum(ws[:10])}


def _overlap(companies: list[dict]) -> list[dict]:
    """Issuers reached through more than one path: held directly and via a fund, or via two or more funds."""
    out = [c for c in companies if (c["direct_weight"] > 1e-12 and c["indirect_weight"] > 1e-12) or len(c["via_inputs"]) >= 2]
    return sorted(out, key=lambda c: -(c.get("weight") or 0.0))


def _brapi_look(rows: list[dict], value: float, force: bool) -> dict:
    sent = [r for r in rows if r["asset_class"] in SENT_CLASSES and r["currency"] == "BRL"][:200]
    share = sum(r["weight"] or 0.0 for r in sent)
    if not sent or share <= 0:
        raise brapifirst.BrapiUnusable("brapi: nenhuma posição da B3 ou fundo para abrir / no B3 or fund position to open")
    positions = ",".join(f"{r['ticker']}:{(r['weight'] / share) * 100:.4f}%" for r in sent)
    r = B2.fetch("exposure", params={"positions": B2.v_positions("positions", positions), "limit": LOOK_LIMIT, "page": 1},
                 force=force)
    d = r["data"]
    held = {x["ticker"] for x in rows}
    companies = []
    for c in d.get("companies") or []:
        w = (c.get("weight") or 0.0) * share
        paths = [{**p, "weight": (p.get("weight") or 0.0) * share} for p in c.get("paths") or []]
        companies.append(_split_direct({**c, "weight": w, "value": w * value, "paths": paths}, held))
    sent_ids = {id(x) for x in sent}
    local = [x for x in rows if id(x) not in sent_ids]
    for x in local:
        companies.append(_split_direct(_local_company(x), held))
    companies.sort(key=lambda c: -(c.get("weight") or 0.0))
    for i, c in enumerate(companies, 1):
        c["rank"] = i
    local_cls: dict[str, float] = {}
    for x in local:
        k = LOCAL_CLASS.get(x["asset_class"], "other")
        local_cls[k] = local_cls.get(k, 0.0) + (x["weight"] or 0.0)
    by_class = _merge(_scaled(d.get("asset_classes"), share, value, "asset_class"), local_cls, value, "asset_class")
    for b in by_class:
        b["pt"], b["en"] = ASSET_CLASS_LABELS.get(b["id"], (b["id"], b["id"]))
    us = sum(x["weight"] or 0.0 for x in local if x["asset_class"] == "us_eq")
    by_country = _merge(_scaled(d.get("countries"), share, value, "country"), {"US": us} if us else {}, value, "country")
    by_sector = _scaled(d.get("sectors"), share, value, "sector")
    tot = d.get("totals") or {}
    inputs = []
    by_ticker = {x["ticker"]: x for x in rows}
    for i in d.get("inputs") or []:
        key = (i.get("symbol") or "").upper() or B2.digits(i.get("cnpj") or i.get("id"))
        x = by_ticker.get(key) or by_ticker.get(B2.digits(i.get("cnpj"))) or {}
        inputs.append({"ticker": key, "name": i.get("name"), "kind": i.get("kind"), "weight": x.get("weight"),
                       "value": x.get("mv"), "resolved": i.get("resolved"), "reference_date": i.get("reference_date"),
                       "reason": i.get("reason"), "asset_class": x.get("asset_class"), "sent": True,
                       "valuation": x.get("valuation")})
    for x in local:
        inputs.append({"ticker": x["ticker"], "name": x["ticker"], "kind": "local", "weight": x["weight"], "value": x["mv"],
                       "resolved": 1.0, "reference_date": x.get("price_date"), "reason": None,
                       "asset_class": x["asset_class"], "sent": False, "valuation": x.get("valuation")})
    cov = d.get("coverage") or {}
    resolved = (cov.get("resolved") or 0.0) * share + (1 - share)
    unresolved = [{**u, "weight": (u.get("weight") or 0.0) * share} for u in cov.get("unresolved") or []]
    shown = sum(c["weight"] for c in companies)
    comp_total = (tot.get("companies_weight") or 0.0) * share + sum(x["weight"] or 0.0 for x in local if x["asset_class"] == "us_eq")
    pag = d.get("pagination") or {}
    return {"companies": companies, "by_class": by_class, "by_sector": by_sector, "by_country": by_country,
            "inputs": inputs, "local": [x["ticker"] for x in local], "sent_share": share,
            "totals": {"companies_count": (tot.get("companies_count") or 0) + sum(1 for x in local if x["asset_class"] == "us_eq"),
                       "companies_weight": comp_total, "listed_weight": (tot.get("listed_weight") or 0.0) * share,
                       "not_companies_weight": (tot.get("not_companies_weight") or 0.0) * share,
                       "other_companies_weight": max(0.0, comp_total - shown),
                       "truncated": bool(pag.get("has_next_page"))},
            "coverage": {"resolved": resolved, "oldest_reference_date": cov.get("oldest_reference_date"),
                         "unresolved": unresolved,
                         "other_unresolved": {**(cov.get("other_unresolved") or {}),
                                              "weight": ((cov.get("other_unresolved") or {}).get("weight") or 0.0) * share}},
            "sector_basis": "brapi (setores do /api/quote/list)",
            "source": r["source"], "ingested_at": r["ingested_at"], "stale": r["stale"], "fixture": r["fixture"]}


def _registry_cnpj(ticker: str) -> str | None:
    """A fund ticker's CNPJ from brapi caches already on disk (FUND / FII registry rows); no network."""
    try:
        from .sources import brapi_funds
        row = brapi_funds._db().execute("SELECT payload_json FROM brapi_fund_data WHERE symbol=? AND kind='registry'",
                                        (ticker,)).fetchone()
        if row:
            import json
            return B2.digits((json.loads(row["payload_json"]) or {}).get("cnpj")) or None
    except Exception:  # noqa: BLE001
        return None
    return None


def _cvm_positions(cnpj: str) -> tuple[list[dict], str | None]:
    """Equity positions of a fund from the CDA months FHLD already loaded: [{code, weight}] (value ÷ PL), period."""
    try:
        from . import cvmfunds
        per = cvmfunds._one("SELECT MAX(p.period) AS period FROM cvmf_cda_pos p WHERE p.cnpj=?", (cnpj,))
        if not per or not per.get("period"):
            return [], None
        fund = cvmfunds._one("SELECT pl FROM cvmf_cda_fund WHERE period=? AND cnpj=?", (per["period"], cnpj))
        pl = (fund or {}).get("pl")
        if not pl or pl <= 0:
            return [], None
        rows = cvmfunds._q("SELECT code, value FROM cvmf_cda_pos WHERE period=? AND cnpj=? AND value > 0",
                           (per["period"], cnpj))
        return [{"code": r["code"], "weight": r["value"] / pl} for r in rows], per["period"]
    except Exception:  # noqa: BLE001 — tables absent until FHLD runs once
        return [], None


def _local_look(rows: list[dict], value: float) -> dict:
    """Fallback: direct positions as their own issuers; funds opened through CVM CDA rows already on disk."""
    held = {x["ticker"] for x in rows}
    comps: dict[str, dict] = {}
    inputs, unresolved = [], []
    opened_any = None

    def add(issuer, name, sym, w, inp, via):
        c = comps.setdefault(issuer, {"id": f"local:{issuer}", "name": name, "symbol": sym, "b3_symbols": [],
                                      "isin": None, "country": None, "sector": None, "weight": 0.0, "paths": [],
                                      "paths_count": 0, "local": True})
        if sym not in c["b3_symbols"]:
            c["b3_symbols"].append(sym)
        c["weight"] += w
        c["paths"].append({"input": inp, "via": via, "weight": w})
        c["paths_count"] += 1
    by_class: dict[str, float] = {}
    for x in rows:
        w = x["weight"] or 0.0
        if x["asset_class"] in ("fund", "fii"):
            cnpj = B2.digits(x["ticker"]) if B2.is_cnpj(x["ticker"]) else _registry_cnpj(x["ticker"])
            pos, period = _cvm_positions(cnpj) if cnpj else ([], None)
            got = sum(p["weight"] for p in pos)
            for p in pos:
                add(_issuer_of(p["code"]), p["code"], p["code"], w * p["weight"], x["ticker"], [])
            if pos:
                opened_any = max(opened_any or "", period)
                by_class["equity"] = by_class.get("equity", 0.0) + w * got
            rest = w * max(0.0, 1 - got)
            if rest > 1e-12:
                by_class["fund"] = by_class.get("fund", 0.0) + rest
                unresolved.append({"id": cnpj or x["ticker"], "symbol": x["ticker"], "name": x["ticker"], "weight": rest,
                                   "reason": "noComposition" if not pos else "partial", "via": [], "kind": "localFund"})
            inputs.append({"ticker": x["ticker"], "name": x["ticker"], "kind": "fund", "weight": w, "value": x["mv"],
                           "resolved": got if pos else 0.0, "reference_date": cvm_period(period), "reason": None if pos else "noComposition",
                           "asset_class": x["asset_class"], "sent": False, "valuation": x.get("valuation")})
        else:
            add(_issuer_of(x["ticker"]), x["ticker"], x["ticker"], w, x["ticker"], [])
            k = LOCAL_CLASS.get(x["asset_class"], "equity")
            by_class[k] = by_class.get(k, 0.0) + w
            inputs.append({"ticker": x["ticker"], "name": x["ticker"], "kind": "direct", "weight": w, "value": x["mv"],
                           "resolved": 1.0, "reference_date": x.get("price_date"), "reason": None,
                           "asset_class": x["asset_class"], "sent": False, "valuation": x.get("valuation")})
    companies = []
    for c in comps.values():
        c["value"] = c["weight"] * value
        companies.append(_split_direct(c, held))
    companies.sort(key=lambda c: -c["weight"])
    for i, c in enumerate(companies, 1):
        c["rank"] = i
    sectors: dict[str, float] = {}
    for x in rows:
        if x["asset_class"] not in ("fund", "fii"):
            sectors[x.get("group_pt") or "Sem setor"] = sectors.get(x.get("group_pt") or "Sem setor", 0.0) + (x["weight"] or 0.0)
    unres = sum(u["weight"] for u in unresolved)
    cls = [{"id": k, "asset_class": k, "weight": w, "value": w * value,
            "pt": ASSET_CLASS_LABELS.get(k, (k, k))[0], "en": ASSET_CLASS_LABELS.get(k, (k, k))[1]}
           for k, w in sorted(by_class.items(), key=lambda kv: -kv[1])]
    return {"companies": companies, "by_class": cls,
            "by_sector": [{"id": s, "sector": s, "weight": w, "value": w * value} for s, w in sorted(sectors.items(), key=lambda kv: -kv[1])],
            "by_country": [], "inputs": inputs, "local": [x["ticker"] for x in rows], "sent_share": 0.0,
            "totals": {"companies_count": len(companies), "companies_weight": sum(c["weight"] for c in companies),
                       "listed_weight": None, "not_companies_weight": unres, "other_companies_weight": 0.0, "truncated": False},
            "coverage": {"resolved": 1 - unres, "oldest_reference_date": cvm_period(opened_any), "unresolved": unresolved,
                         "other_unresolved": {"count": 0, "weight": 0.0}},
            "sector_basis": "EXPO (B3 / brapi, só posições diretas)",
            "source": "LEDGER + CVM CDA (carteiras já carregadas pelo FHLD)", "ingested_at": None, "stale": False,
            "fixture": config.MODE == "fixtures"}


def cvm_period(p: str | None) -> str | None:
    return f"{p[:4]}-{p[4:]}" if p and len(p) == 6 else p


def lookthrough(q: dict) -> dict:
    """Look-through exposure of today's LEDGER holdings (see the module docstring)."""
    force = q.get("refresh") == "1"
    book = _book()
    if book["empty"]:
        return {"empty": True, "scope": "portfolio", "excluded": book["excluded"]}
    rows, value = book["rows"], book["value"]
    if not rows:
        raise LookupError("nenhuma posição com preço / no position with a price")
    if config.MODE == "fixtures":
        out = {**_brapi_look(rows, value, force), "source_used": "fixture"}
    else:
        out = brapifirst.prefer(lambda: _brapi_look(rows, value, force), lambda: _local_look(rows, value),
                                what="look-through da carteira")
    comps = out["companies"]
    out["overlap"] = _overlap(comps)[:50]
    out["concentration"] = _concentration([c["weight"] for c in comps])
    out["companies"] = comps[:int(q.get("limit") or 300)]
    funds_w = sum(x["weight"] or 0.0 for x in rows if x["asset_class"] in ("fund", "fii"))
    return {**out, "scope": "portfolio", "as_of": date.today().isoformat(), "value": value, "n": len(rows),
            "funds_weight": funds_w,
            "holdings": [{k: x.get(k) for k in ("ticker", "qty", "price", "price_date", "mv", "weight", "asset_class",
                                                "group_pt", "group_en", "valuation")} for x in rows],
            "unpriced": book["unpriced"], "errors": book["errors"], "excluded": book["excluded"], "fx_note": book["fx_note"]}


def exposure_route(q: dict) -> dict:
    if is_portfolio(q) or not str(q.get("positions") or "").strip():
        if not is_portfolio(q):
            raise ValueError("informe positions=TICKER:valor,… ou scope=portfolio / give positions=TICKER:value,… or scope=portfolio")
        return lookthrough(q)
    return _envelope(B2.fetch("exposure", q, q.get("refresh") == "1"), scope="explicit")


# ------------------------------------------------------------------ FHLD, brapi first (cvmfunds.h_fhld)

STATUS = {"new": "new", "increased": "up", "decreased": "down", "unchanged": "same", "exited": "exited"}


def fhld_brapi(code: str, period: str | None = None, scope: str | None = None, force: bool = False) -> dict:
    """FHLD's answer from brapi /funds/holders (pages of 100, up to FHLD_PAGES). BrapiUnusable for an ISIN."""
    from . import cvmfunds
    from .sources.cvm_funds import fmt_cnpj
    q = code.strip().upper()
    if re.match(r"^[A-Z]{2}[A-Z0-9]{9}\d$", q) and not re.match(r"^[A-Z]{4}\d{1,2}$", q):
        raise brapifirst.BrapiUnusable("brapi: holders aceita ticker ou CNPJ, não ISIN / takes a ticker or CNPJ, not an ISIN")
    params = {"symbol": B2.v_sym("symbol", q), "limit": 100, "sortBy": "marketValue"}
    if period:
        params["referenceDate"] = B2.v_date("period", period)
    if scope and scope != "direct":
        params["scope"] = B2.v_enum("direct", "indirect", "all")("scope", scope)
    r = B2.fetch_pages("holders", params, "funds", FHLD_PAGES, force)
    d = r["data"]
    s = d.get("summary") or {}
    with_prev = bool(d.get("previous_reference_date"))
    regs = {}
    cnpjs = [B2.digits(f.get("cnpj")) for f in d.get("funds") or [] if f.get("cnpj")]
    if cnpjs:
        try:   # gestor / classe from the CVM registry FHLD/FFLOW already loaded (no download here)
            marks = ",".join("?" * len(cnpjs[:900]))
            regs = {x["cnpj"]: x for x in cvmfunds._q(f"SELECT cnpj, gestor, gestor_doc, admin, classe FROM cvmf_reg "
                                                      f"WHERE cnpj IN ({marks})", tuple(cnpjs[:900]))}
        except Exception:  # noqa: BLE001
            regs = {}
    rows = []
    for f in d.get("funds") or []:
        ch = f.get("change") or {}
        cn = B2.digits(f.get("cnpj"))
        reg = regs.get(cn) or {}
        qty, pq = f.get("quantity") or 0.0, ch.get("previous_quantity")
        cv = ch.get("change_value")
        rows.append({
            "cnpj": fmt_cnpj(cn) if cn else None, "symbol": f.get("symbol"), "name": f.get("name"),
            "tp": (f.get("asset_type") or "").upper() or None, "classe": reg.get("classe"), "gestor": reg.get("gestor"),
            "gestor_doc": cvmfunds._public_doc(reg.get("gestor_doc")), "admin": reg.get("admin"),
            "qty": qty, "value": f.get("market_value") or 0.0, "pct_pl": f.get("weight"),
            "prev_qty": pq if with_prev else None, "prev_value": ch.get("previous_market_value") if with_prev else None,
            "chg_qty": (qty - pq) if with_prev and pq is not None else (qty if ch.get("status") == "new" else None),
            "chg_pct": (qty - pq) / pq if with_prev and pq else None,
            "status": STATUS.get(ch.get("status")) if with_prev else None,
            "lent_qty": None, "lent_value": None, "buy_value": cv if cv and cv > 0 else None,
            "sell_value": -cv if cv and cv < 0 else None, "confid": False,
            "total_value": f.get("value"), "direct_value": f.get("direct_value"), "indirect_value": f.get("indirect_value"),
            "paths": [[v.get("symbol") or v.get("name") for v in p.get("via") or []] for p in f.get("paths") or []],
            "return12m": f.get("return12m"), "_doc": reg.get("gestor_doc") or ""})
    # by manager only with the CVM registry on disk (brapi's holders carry no manager): else one "unregistered" lump
    managers = cvmfunds.by_manager([{**x, "chg_qty": x["chg_qty"] or 0.0} for x in rows], with_prev) if regs else []
    held = [x for x in rows if x["qty"] > 0]

    def count(st):
        return sum(1 for x in rows if x["status"] == st) if with_prev else None
    summary = {"holders": s.get("funds_count") if s.get("funds_count") is not None else len(held),
               "holders_prev": sum(1 for x in rows if (x["prev_qty"] or 0) > 0) if with_prev else None,
               "value": s.get("total_market_value") if s.get("total_market_value") is not None else sum(x["value"] for x in held),
               "qty": s.get("total_quantity") if s.get("total_quantity") is not None else sum(x["qty"] for x in held),
               "value_prev": sum(x["prev_value"] or 0.0 for x in rows) if with_prev else None,
               "qty_prev": sum(x["prev_qty"] or 0.0 for x in rows) if with_prev else None,
               "new": count("new"), "exited": count("exited"), "up": count("up"), "down": count("down"),
               "lent_value": None, "buy_value": cvmfunds._sum(x["buy_value"] for x in rows),
               "sell_value": cvmfunds._sum(x["sell_value"] for x in rows),
               "managers": sum(1 for g in managers if g["funds"] and g["gestor"]),
               "short_holders": 0, "short_value": 0.0, "buyers": s.get("buyers_count"), "sellers": s.get("sellers_count"),
               "change_value": s.get("change_value"), "total_value": s.get("total_value"),
               "direct_only": s.get("direct_only_count"), "indirect_only": s.get("indirect_only_count"),
               "both": s.get("both_count"), **cvmfunds.concentration([x["value"] for x in held])}
    if d.get("truncated"):   # the previous month is known only for the fetched pages: no partial totals
        summary.update(holders_prev=None, value_prev=None, qty_prev=None)
    for x in rows:
        del x["_doc"]
    ref, prev = d.get("reference_date"), d.get("previous_reference_date")
    asset = d.get("asset") or {}
    notes = [cvmfunds._note(
        "Fonte: brapi /api/v2/funds/holders (carteiras mensais da CVM já consolidadas pela brapi; variação em quantidade "
        "ajustada por desdobramentos, grupamentos e bonificações). Vendidos (ações tomadas e vendidas), emprestadas e o "
        "histórico de 13 meses só existem no caminho CVM (FHLD … HIST).",
        "Source: brapi /api/v2/funds/holders (CVM monthly portfolios consolidated by brapi; change in shares adjusted for "
        "splits, reverse splits and bonus shares). Short funds, lent shares and the 13-month history exist only on the "
        "CVM path (FHLD … HIST).")]
    if d.get("truncated"):
        notes.append(cvmfunds._note(f"Mostrando os {len(rows)} maiores fundos; os totais do resumo cobrem todos.",
                                    f"Showing the {len(rows)} largest funds; the summary totals cover all of them."))
    return {"query": q, "code": asset.get("symbol") or q, "isin": None, "label": asset.get("name"),
            "period": (ref or "")[:7] or None, "prev_period": (prev or "")[:7] or None, "date": ref,
            "periods": [p[:7] for p in (ref, prev) if p], "partial_period": None, "summary": summary, "holders": rows,
            "shorts": [], "by_manager": managers, "history": [], "registry": bool(regs), "bad_rows": 0,
            "missing": [], "errors": [], "loading": False, "notes": notes, "scope": d.get("scope") or "direct",
            "asset": asset, "truncated": bool(d.get("truncated")),
            "source": r["source"], "ingested_at": r["ingested_at"], "stale": r["stale"], "fixture": r["fixture"]}


# ------------------------------------------------------------------ FFLOW <CNPJ>, brapi first (cvmfunds.h_fflow_fund)

def _ym_add(ym: str, n: int) -> str:
    k = int(ym[:4]) * 12 + int(ym[5:7]) - 1 + n
    return f"{k // 12}-{k % 12 + 1:02d}"


def fund_flow_brapi(cnpj: str, force: bool = False, today: date | None = None) -> dict:
    from . import cvmfunds
    from .sources.cvm_funds import fmt_cnpj
    d = B2.digits(cnpj)
    if len(d) != 14:
        raise ValueError(f"{cnpj}: CNPJ deve ter 14 dígitos / {cnpj}: CNPJ must have 14 digits")
    today = today or date.today()
    start = date(today.year - 1 - (today.month <= 1), (today.month - 2) % 12 + 1, 1).isoformat()
    r = B2.fetch_pages("nav_history", {"cnpjs": d, "startDate": start, "sortOrder": "asc", "limit": 1000}, "items", 3, force)
    pts = sorted((x for x in r["data"].get("items") or [] if x.get("date") and not x.get("class_or_series")),
                 key=lambda x: x["date"])
    if not pts:
        raise brapifirst.BrapiUnusable(f"brapi: sem histórico de cota para {fmt_cnpj(d)} / no NAV history")
    reg_raw = None
    try:
        lst = B2.fetch("list", {"cnpjs": d}, force)
        reg_raw = next(iter(lst["data"].get("items") or []), None)
    except (SourceError, LookupError):
        pass
    months: dict[str, dict] = {}
    for p in pts:
        m = months.setdefault(p["date"][:7], {"captc": 0.0, "resg": 0.0, "days": 0, "pl": None, "quota": None,
                                              "cotistas": None, "through": None})
        m["captc"] += p.get("applications") or 0.0
        m["resg"] += p.get("redemptions") or 0.0
        m["days"] += 1
        m["pl"] = p.get("equity") if p.get("equity") is not None else m["pl"]
        m["quota"] = p.get("nav_per_share") if p.get("nav_per_share") is not None else m["quota"]
        m["cotistas"] = p.get("investors") if p.get("investors") is not None else m["cotistas"]
        m["through"] = p["date"]
    keys = sorted(months)
    cur = today.isoformat()[:7]
    partial = keys[-1] if keys and keys[-1] == cur else None
    complete = [k for k in keys if k != partial]
    rets = {}
    for a, b in zip(keys, keys[1:]):
        qa, qb = months[a]["quota"], months[b]["quota"]
        if qa and qb and qa > 0 and abs(qb / qa - 1) <= cvmfunds.MAX_MONTHLY_MOVE and _ym_add(a, 1) == b:
            rets[b] = qb / qa - 1
    last = complete[-1] if complete else None
    windows = {}
    for w in cvmfunds.WINDOWS:
        ks = [_ym_add(last, -i) for i in range(w)][::-1] if last else []
        have = [k for k in ks if k in months]
        ret = math.prod(1 + rets[k] for k in ks) - 1 if ks and all(k in rets for k in ks) else None
        windows[str(w)] = {"net": cvmfunds._sum(months[k]["captc"] - months[k]["resg"] for k in have), "ret": ret,
                           "months": len(have), "of": w}
    registry = None
    if reg_raw:
        raw_cls = reg_raw.get("cvm_class")
        registry = {"name": reg_raw.get("name"), "classe": cvmfunds.class_key(raw_cls), "classe_raw": raw_cls,
                    "anbima": reg_raw.get("anbima_class"),
                    "fic": "cotas" in (reg_raw.get("cvm_class_type") or "").lower() or bool(cvmfunds._FIC_NAME.search(reg_raw.get("name") or "")),
                    "gestor": reg_raw.get("manager"), "gestor_doc": cvmfunds._public_doc(B2.digits(reg_raw.get("manager_cnpj"))),
                    "admin": reg_raw.get("administrator"), "admin_cnpj": cvmfunds._public_doc(B2.digits(reg_raw.get("administrator_cnpj"))),
                    "situacao": reg_raw.get("status")}
    lm = months.get(last) or (months[keys[-1]] if keys else {})
    label = (reg_raw or {}).get("asset_type")
    return {"cnpj": fmt_cnpj(d), "name": (registry or {}).get("name"), "registry": registry, "missing": [], "errors": [],
            "stale": r["stale"], "last_month": last, "pl": lm.get("pl"), "cotistas": lm.get("cotistas"), "windows": windows,
            "months": [{"period": k, "pl": months[k]["pl"], "captc": months[k]["captc"], "resg": months[k]["resg"],
                        "net": months[k]["captc"] - months[k]["resg"], "ret": rets.get(k), "cotistas": months[k]["cotistas"],
                        "through": months[k]["through"], "days": months[k]["days"], "label": label,
                        "partial": k == partial} for k in keys],
            "notes": [cvmfunds._note(
                "Fonte: brapi /api/v2/funds/nav/history (o informe diário da CVM, por CNPJ: cota, patrimônio, aplicações e "
                "resgates do dia) somado por mês aqui; a CVM direta é o caminho alternativo quando a brapi falha. A "
                "rentabilidade é a variação da cota de fim de mês (bruta de IR, líquida de taxas); um salto de mais de ±50% "
                "no mês (desdobramento) não tem rentabilidade.",
                "Source: brapi /api/v2/funds/nav/history (CVM's daily report by CNPJ: quota, net assets, the day's "
                "subscriptions and redemptions) summed per month here; CVM directly is the alternative path when brapi "
                "fails. The return is the month-end quota change (gross of income tax, net of fees); a move beyond ±50% in "
                "a month (a split) has no return.")],
            "source": r["source"], "ingested_at": r["ingested_at"], "fixture": r["fixture"]}


# ------------------------------------------------------------------ MEMB fallback / opt-in (members.members)

def index_members(idx: str, force: bool = False) -> dict:
    """members.parse()'s shape from brapi /indexes/composition (approximated by the tracking ETF's CDA)."""
    r = B2.fetch_pages("index_composition", {"symbols": idx, "limit": 500}, "indexes", 1, force)
    ix = next(iter(r["data"].get("indexes") or []), None)
    if not ix or not ix.get("holdings"):
        raise brapifirst.BrapiUnusable(f"brapi: sem composição para {idx} / no composition for {idx}")
    rows = [{"ticker": (h.get("symbol") or "").upper(), "name": h.get("name"), "type": h.get("asset_class"), "qty": None,
             "weight": h.get("weight"), "sector": h.get("sector"), "subsector": None, "segment": h.get("sector")}
            for h in ix["holdings"] if h.get("symbol")]
    rows.sort(key=lambda x: (x["weight"] is None, -(x["weight"] or 0), x["ticker"]))
    for i, x in enumerate(rows, 1):
        x["rank"] = i
    sectors: dict[str, dict] = {}
    for x in rows:
        s = sectors.setdefault(x["sector"] or "—", {"sector": x["sector"] or "—", "weight": 0.0, "count": 0})
        s["weight"] += x["weight"] or 0
        s["count"] += 1
    tf = ix.get("tracking_fund") or {}
    return {"index": idx, "name": ix.get("name") or idx, "date": ix.get("reference_date"), "count": len(rows), "rows": rows,
            "sectors": sorted(sectors.values(), key=lambda s: -s["weight"]),
            "total_weight": sum(x["weight"] or 0 for x in rows), "top10_weight": sum(x["weight"] or 0 for x in rows[:10]),
            "reductor": None, "total_qty": None, "hhi": sum((x["weight"] or 0) ** 2 for x in rows) or None,
            "approximated": True, "tracking_fund": tf,
            "source": f"brapi — composição aproximada pela carteira CVM do {tf.get('symbol') or 'ETF'}",
            "ingested_at": r["ingested_at"], "stale": r["stale"],
            "basis": (f"peso = participação na parte investida do {tf.get('symbol') or 'ETF'} que replica o índice (carteira "
                      f"mensal à CVM de {ix.get('reference_date')}); aproximação, não a carteira teórica da B3")}


# ------------------------------------------------------------------ routes

def h_lookthrough(q):
    """LOOK: look-through exposure of the LEDGER (brapi /funds/exposure on EXPO's weights; CVM CDA fallback)."""
    return lookthrough({**q, "scope": "portfolio"})


ROUTES_GET = [
    (r"^/api/fundsv2/holdings$", _h("holdings")),
    (r"^/api/fundsv2/exposure$", exposure_route),
    (r"^/api/fundsv2/lookthrough$", h_lookthrough),
    (r"^/api/fundsv2/holders$", holders),
    (r"^/api/fundsv2/crowding$", crowding),
    (r"^/api/fundsv2/crowding/history$", _h("crowding_history")),
    (r"^/api/fundsv2/crowding/timeline$", crowding_timeline),
    (r"^/api/fundsv2/holdings/history$", holdings_history),
    (r"^/api/fundsv2/indexes/composition$", index_composition),
    (r"^/api/fundsv2/screener$", screener),
    (r"^/api/fundsv2/list$", _h("list")),
    (r"^/api/fundsv2/indicators$", _h("indicators")),
    (r"^/api/fundsv2/nav/history$", _h("nav_history")),
    (r"^/api/fundsv2/dividends$", _h("dividends")),
    (r"^/api/fundsv2/profile$", _h("profile")),
    (r"^/api/fundsv2/portfolio$", _h("portfolio")),
    (r"^/api/fundsv2/fiagro/reports$", _h("fiagro_reports")),
    (r"^/api/fundsv2/fiagro/portfolio$", _h("fiagro_portfolio")),
    (r"^/api/fundsv2/fidc/reports$", _h("fidc_reports")),
    (r"^/api/fundsv2/fidc/portfolio$", _h("fidc_portfolio")),
    (r"^/api/fundsv2/fip/reports$", _h("fip_reports")),
]
