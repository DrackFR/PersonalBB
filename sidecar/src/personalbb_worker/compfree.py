"""COMP without a brapi token and for any listed company: comparable companies from keyless sources.

  GET /api/compfree/<ID>?peers=&n=&basis=tv|filings&by=industry|sector&scope=market|global&ccy=local|USD

Peers: an explicit list, else the companies of the same TradingView industry (or sector, when the industry has too few)
on the same market (or on the 19 GEQS markets with scope=global), one class per company, ranked by closeness of market
cap (|log(mcap / target mcap)|). Everything comes in two or three requests to the scanner GEQS already uses
(sources/tradingview_scanner.py: unofficial, personal use).

Two bases, never mixed in one column:
  tv       the ratios TradingView publishes (trailing twelve months); EV/EBITDA and EV/revenue are computed here from its
           current EV and its TTM EBITDA and revenue, so every multiple uses today's EV.
  filings  recomputed here from the last fiscal year's statements as FIN shows them (CVM DFP for B3, SEC XBRL for the US)
           with the scanner's price and market cap; companies of other markets have no filings source here. Slow the
           first time: what did not finish in DEADLINE seconds is listed in `pending` and keeps loading.

Every value carries its basis (tv, computed, filings). A missing input gives null, never 0; a non-positive multiple is
null with a note. Median and mean cover peers only; premium = target / median - 1 (comps.py's own functions)."""

import math
import re
import threading
from concurrent.futures import ThreadPoolExecutor, wait

from . import comps, config, geqs, kvcache, markets, ratios
from .comps import _div, _f
from .net import SourceError, now_iso
from .sources import tradingview_scanner as tvs

TTL = 600
PEERS_TTL = 6 * 3600
FILINGS_TTL = 12 * 3600
DEADLINE = 15.0
MIN_INDUSTRY = 3
COLUMNS = ["name", "description", "exchange", "country", "sector", "industry", "currency", "close", "change", "volume", "market_cap_basic",
           "enterprise_value_current", "price_earnings_ttm", "price_book_ratio", "ebitda_ttm", "total_revenue_ttm", "dividends_yield_current",
           "return_on_equity", "return_on_invested_capital", "gross_margin_ttm", "ebitda_margin_ttm", "net_margin_ttm", "net_debt_to_ebitda_fq",
           "price_target_average", "price_target_high", "price_target_low", "recommendation_mark", "recommendation_total",
           "fiscal_period_end_current", "Perf.1M", "Perf.3M", "Perf.6M", "Perf.Y", "total_revenue_yoy_growth_ttm",
           "earnings_per_share_diluted_yoy_growth_ttm", "float_shares_outstanding", "total_shares_outstanding",
           "debt_to_equity_fq", "earnings_per_share_forecast_next_fy", "earnings_per_share_diluted_ttm"]
# Yahoo suffix of the id -> scanner path. Each path answers in its own currency; "global" converts everything to US$.
SUFFIX_MARKET = {s: m for m, ss in {
    "america": "US", "canada": "TO V NE CN", "mexico": "MX", "argentina": "BA", "chile": "SN", "uk": "L IL", "germany": "DE F BE DU HM HA MU SG",
    "france": "PA", "netherlands": "AS", "belgium": "BR", "portugal": "LS", "ireland": "IR", "italy": "MI", "spain": "MC", "switzerland": "SW",
    "austria": "VI", "sweden": "ST", "norway": "OL", "denmark": "CO", "finland": "HE", "poland": "WA", "turkey": "IS", "israel": "TA", "ksa": "SR",
    "rsa": "JO", "japan": "T", "china": "SS SZ", "hongkong": "HK", "taiwan": "TW TWO", "korea": "KS", "india": "NS BO", "singapore": "SI",
    "indonesia": "JK", "malaysia": "KL", "thailand": "BK", "australia": "AX", "newzealand": "NZ"}.items() for s in ss.split()}
SUFFIX_EXCHANGES: dict[str, list[str]] = {}
for _ex, _sfx in geqs.EXCHANGE_SUFFIX.items():
    SUFFIX_EXCHANGES.setdefault(_sfx, []).append(_ex)
for _sfx in geqs.EURONEXT.values():
    SUFFIX_EXCHANGES.setdefault(_sfx, []).append("EURONEXT")
_B3 = re.compile(r"^[A-Z]{4}\d{1,2}[A-Z]?$")
_ID = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,19}$")
MAX_PEERS = 30
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="compfree")
_running: dict[str, object] = {}
_lock = threading.Lock()


# ------------------------------------------------------------------ ids

def canonical(raw: str, us: bool = False) -> str:
    """'petr4', 'AAPL US' or 'sap.de' -> the PersonalBB id; a bare symbol next to a US target is a US one."""
    s = raw.strip().upper().replace(" ", ".")
    s = s.removesuffix(".EQUITY")
    if not _ID.match(s):
        raise ValueError(f"ticker inválido: {raw} / invalid ticker: {raw}")
    if "." not in s and not _B3.match(s) and us:
        return f"{s}.US"
    base, _, sfx = s.rpartition(".")
    return f"{base.zfill(4)}.HK" if sfx == "HK" and base.isdigit() else s


def candidates(sec_id: str) -> list[str]:
    """TradingView symbols a PersonalBB id can be ('AAPL.US' does not say the exchange)."""
    if _B3.match(sec_id):
        return [f"BMFBOVESPA:{sec_id}"]
    base, dot, sfx = sec_id.rpartition(".")
    if not dot:
        return []
    if sfx == "US":
        b = base.replace("-", ".")
        return [f"{ex}:{b}" for ex in ("NASDAQ", "NYSE", "AMEX", "OTC")]
    if sfx == "HK":
        return [f"HKEX:{base.lstrip('0')}"]
    bases = list(dict.fromkeys([base, base.replace("-", "_"), base.replace("-", ".")]))
    return [f"{ex}:{b}" for ex in SUFFIX_EXCHANGES.get(sfx, []) for b in bases]


def market_of(sec_id: str) -> str | None:
    """The scanner path of an id; None for a market it has no path for."""
    return "brazil" if _B3.match(sec_id) else SUFFIX_MARKET.get(sec_id.rpartition(".")[2])


# ------------------------------------------------------------------ scanner

def lookup(ids: list[str]) -> tuple[dict[str, dict], str, bool]:
    """{id: scanner row} for the ids it knows, with the oldest read time. One request per market: only a market's own
    path answers in its currency."""
    by: dict[str, list[str]] = {}
    for i in ids:
        if m := market_of(i):
            by.setdefault(m, []).append(i)
    out: dict[str, dict] = {}
    at, old = [], False
    for m, group in by.items():
        want = {c: i for i in group for c in candidates(i)}
        tickers = sorted(want)
        rows, ingested, stale = kvcache.cached(f"compfree:q2:{m}:" + ",".join(sorted(group)), TTL,
                                               lambda m=m, tickers=tickers: tvs.scan(m, COLUMNS, [], None, True, len(tickers) + 5, False, {"tickers": tickers})[1])
        at.append(ingested)
        old = old or stale
        for r in sorted(rows, key=lambda r: -(_f(r.get("market_cap_basic")) or 0)):
            if r["symbol"] in want:
                out.setdefault(want[r["symbol"]], r)
    return out, min(at) if at else now_iso(), old


def usd_values(ids: list[str], rows: dict[str, dict]) -> dict[str, tuple[float | None, float | None]]:
    """{id: (market cap, EV) in US$} — the scanner converts them itself."""
    tickers = sorted(rows[i]["symbol"] for i in ids if i in rows)
    cols = ["market_cap_basic", "enterprise_value_current"]
    got, _, _ = kvcache.cached("compfree:usd:" + ",".join(tickers), TTL,
                               lambda: tvs.scan("global", cols, [], None, True, len(tickers) + 5, True, {"tickers": tickers})[1])
    by = {r["symbol"]: (_f(r["market_cap_basic"]), _f(r["enterprise_value_current"])) for r in got}
    return {i: by.get(rows[i]["symbol"], (None, None)) for i in ids if i in rows}


def rank(me_id: str, target: dict, rows: list[dict], market: str, n: int) -> tuple[list[str], int]:
    """Peer ids by market-cap closeness, one class per company, the target's own company left out."""
    me_root = comps.root(me_id) if _B3.match(me_id) else (target.get("description") or "").upper()
    cap = _f(target.get("market_cap_basic"))
    best: dict[str, dict] = {}
    for r in rows:
        rid = geqs.to_id(r["symbol"], market, r.get("country"))
        mc = _f(r.get("market_cap_basic"))
        if not rid or not mc or mc <= 0 or rid == me_id or comps._is_fractional(rid) or r.get("total_revenue_ttm") is None:
            continue
        key = comps.root(rid) if _B3.match(rid) else (r.get("description") or rid).upper()
        if key == me_root or (_B3.match(rid) and rid.endswith(("34", "35", "39", "31", "32", "33"))):  # BDRs are foreign companies
            continue
        r = {**r, "id": rid}
        if key not in best or (_f(r.get("volume")) or 0) > (_f(best[key].get("volume")) or 0):
            best[key] = r
    dist = lambda r: abs(math.log(_f(r["market_cap_basic"]) / cap)) if cap and cap > 0 else 0.0
    order = sorted(best.values(), key=lambda r: (dist(r), -(_f(r.get("volume")) or 0), r["id"]))
    return [r["id"] for r in order[:n]], len(best)


def find_peers(me_id: str, target: dict, n: int, by: str, scope: str) -> tuple[list[str], dict]:
    market = "global" if scope == "global" else market_of(me_id) or "global"
    levels = [("sector", target.get("sector"))] if by == "sector" else [("industry", target.get("industry")), ("sector", target.get("sector"))]
    info: dict = {"method": "sector", "scope": scope, "market": market, "target_market_cap": _f(target.get("market_cap_basic"))}
    ids: list[str] = []
    for level, value in levels:
        if not value:
            continue
        filters = [{"left": level, "operation": "equal", "right": value}, {"left": "type", "operation": "in_range", "right": ["stock"]}]
        if market != "brazil":  # the scanner's primary listing of a B3 company is often the class nobody trades
            filters.append({"left": "is_primary", "operation": "equal", "right": True})
        if market == "america":
            filters.append({"left": "subtype", "operation": "not_in_range", "right": ["preferred"]})
        cols = ["name", "description", "exchange", "country", "currency", "volume", "market_cap_basic", "total_revenue_ttm"]
        usd = market == "global"  # caps in different currencies are only comparable converted
        rows, ingested, _ = kvcache.cached(f"compfree:p:{market}:{level}:{value}", PEERS_TTL,
                                           lambda: tvs.scan(market, cols, filters, "market_cap_basic", True, 400, usd)[1])
        me = target if not usd else {**target, "market_cap_basic": next(
            (r["market_cap_basic"] for r in rows if r["symbol"] == target["symbol"]), None)}
        ids, count = rank(me_id, me, rows, market, n)
        info.update(level=level, sector=value, candidates=count, list_source=tvs.SOURCE, list_ingested_at=ingested)
        if count >= MIN_INDUSTRY:
            break
    if not ids:
        raise LookupError("nenhum par encontrado no setor; informe os pares / no peer found in the sector; provide the peers")
    return ids, info


# ------------------------------------------------------------------ rows

def recommendation(mark: float | None) -> str | None:
    """TradingView's 1 (strong buy) … 5 (strong sell) average -> the key COMP shows."""
    if mark is None:
        return None
    return "strong_buy" if mark <= 1.5 else "buy" if mark <= 2.5 else "hold" if mark <= 3.5 else "sell" if mark <= 4.5 else "strong_sell"


def _clean(row: dict) -> None:
    for k in comps.POSITIVE_ONLY:
        if row.get(k) is not None and row[k] <= 0:
            row["notes"].append(f"{k}: valor não significativo ({row[k]:.2f}) -> nulo")
            row[k] = None
            row["basis"].pop(k, None)


def tv_row(sec_id: str, r: dict, ingested: str, stale: bool) -> dict:
    """One COMP row from a scanner row (percentages as fractions, like comps.metrics)."""
    from datetime import datetime, timezone
    pc = lambda k: _f(r.get(k)) / 100 if _f(r.get(k)) is not None else None
    ev, ebitda, rev = _f(r.get("enterprise_value_current")), _f(r.get("ebitda_ttm")), _f(r.get("total_revenue_ttm"))
    end = _f(r.get("fiscal_period_end_current"))
    row = {
        "ticker": sec_id, "name": r.get("description"), "sector": r.get("sector"), "subsector": r.get("industry"), "currency": r.get("currency"),
        "country": r.get("country"), "exchange": r.get("exchange"), "tv": r["symbol"],
        "statement_date": datetime.fromtimestamp(end, timezone.utc).date().isoformat() if end else None,
        "change_1m": pc("Perf.1M"), "change_3m": pc("Perf.3M"), "change_6m": pc("Perf.6M"), "change_1y": pc("Perf.Y"),
        "rev_growth": pc("total_revenue_yoy_growth_ttm"), "eps_growth": pc("earnings_per_share_diluted_yoy_growth_ttm"),
        "float_shares": _f(r.get("float_shares_outstanding")), "shares": _f(r.get("total_shares_outstanding")),
        "float_pct": _div(r.get("float_shares_outstanding"), r.get("total_shares_outstanding")),
        "debt_equity": _f(r.get("debt_to_equity_fq")), "eps": _f(r.get("earnings_per_share_diluted_ttm")),
        "eps_next": _f(r.get("earnings_per_share_forecast_next_fy")),
        "price": _f(r.get("close")), "change_1d": pc("change"), "market_cap": _f(r.get("market_cap_basic")), "ev": ev, "pe": _f(r.get("price_earnings_ttm")),
        "pvp": _f(r.get("price_book_ratio")), "ev_ebitda": _div(ev, ebitda) if ebitda and ebitda > 0 else None, "ev_revenue": _div(ev, rev),
        "dy": pc("dividends_yield_current"), "roe": pc("return_on_equity"), "roic": pc("return_on_invested_capital"),
        "gross_margin": pc("gross_margin_ttm"), "ebitda_margin": pc("ebitda_margin_ttm"), "net_margin": pc("net_margin_ttm"),
        "net_debt_ebitda": _f(r.get("net_debt_to_ebitda_fq")) if ebitda and ebitda > 0 else None,
        "target_mean": _f(r.get("price_target_average")), "target_high": _f(r.get("price_target_high")), "target_low": _f(r.get("price_target_low")),
        "recommendation_mean": _f(r.get("recommendation_mark")), "recommendation": recommendation(_f(r.get("recommendation_mark"))),
        "n_analysts": _f(r.get("recommendation_total")), "source": tvs.SOURCE, "ingested_at": ingested, "stale": stale, "notes": []}
    up = _div(row["target_mean"], row["price"])
    row["target_upside"] = up - 1 if up is not None else None
    row["basis"] = {k: "computed" if k in ("ev_ebitda", "ev_revenue", "target_upside") else "tv"
                    for k, *_ in comps.METRICS if row.get(k) is not None}
    if ebitda is not None and ebitda <= 0:
        row["notes"].append("EBITDA não positivo: EV/EBITDA e dív. líq./EBITDA nulos")
    _clean(row)
    return row


def load_filings(sec_id: str) -> dict:
    """The inputs of the last fiscal year from the statements FIN shows, in currency units."""
    from . import app  # late: app imports the modules that import this one
    us = markets.route(sec_id) is not None
    q = {"doc": "DFP", "n": "1"}
    key = app.h_fin({**q, "stmt": "KEY"}, sec_id)
    bpp = app.h_fin({**q, "stmt": "BPP", "depth": "4"}, sec_id)
    if not key.get("columns"):
        raise LookupError(f"{sec_id}: sem demonstrações / no statements")
    col = key["columns"][0]
    val = {r["code"]: r["values"].get(col) for r in key["rows"] if r}
    scale = 1e6 if us else (1000.0 if key.get("escala") == "MIL" else 1.0)
    dre = app.h_fin({**q, "stmt": "DRE", "depth": "4"}, sec_id)
    spec = ratios.US if us else ratios.BR
    money = lambda v: v * scale if v is not None else None
    return {"end": col.split("|")[-1], "cash": money(val.get("k02")), "debt": money(val.get("k03")), "revenue": money(val.get("k05")),
            "gross": money(val.get("k07")), "ebitda": money(val.get("k09")), "ebit": money(ratios._value(dre, spec["ebit"][1], col, not us)), "net_income": money(val.get("k13")),
            "equity": money(ratios._value(bpp, spec["pl"][1], col, not us)), "source": "SEC XBRL" if us else "CVM DFP",
            "currency": "USD" if us else "BRL"}


def filings_row(base: dict, f: dict) -> dict:
    """The COMP row rebuilt on the filings inputs; price and market cap stay the scanner's."""
    row = {**base, "notes": list(base["notes"])}
    for k in ("ev", "pe", "pvp", "ev_ebitda", "ev_revenue", "roe", "roic", "gross_margin", "ebitda_margin", "net_margin", "net_debt_ebitda"):
        row[k] = None
    row["basis"] = {k: v for k, v in base["basis"].items() if k in ("price", "market_cap", "dy", *comps.THIRD_PARTY)}
    row["statement_date"], row["filings_source"] = f["end"], f["source"]
    cap = base["market_cap"] if base.get("currency") == f["currency"] else None
    if cap is None:
        row["notes"].append(f"balanço em {f['currency']}, preço em {base.get('currency')}: múltiplos omitidos / "
                            f"statements in {f['currency']}, price in {base.get('currency')}: multiples left out")
    nd = f["debt"] - f["cash"] if f["debt"] is not None and f["cash"] is not None else None
    ev = cap + nd if cap is not None and nd is not None else None
    eq, ebitda, ni = f["equity"], f["ebitda"], f["net_income"]
    invested = eq + nd if eq is not None and nd is not None else None
    vals = {"ev": ev, "pe": _div(cap, ni), "pvp": _div(cap, eq), "ev_ebitda": _div(ev, ebitda) if ebitda and ebitda > 0 else None,
            "ev_revenue": _div(ev, f["revenue"]), "roe": _div(ni, eq) if eq and eq > 0 else None,
            "roic": _div(f["ebit"] * (1 - comps.TAX_RATE), invested) if f["ebit"] is not None and invested and invested > 0 and f["currency"] == "BRL" else None,
            "gross_margin": _div(f["gross"], f["revenue"]), "ebitda_margin": _div(ebitda, f["revenue"]), "net_margin": _div(ni, f["revenue"]),
            "net_debt_ebitda": _div(nd, ebitda) if ebitda and ebitda > 0 else None}
    for k, v in vals.items():
        row[k] = v
        if v is not None:
            row["basis"][k] = "filings"
    if ebitda is None:
        row["notes"].append("sem depreciação itemizada: EBITDA e múltiplos dele em branco / depreciation not itemised: EBITDA and its multiples blank")
    _clean(row)
    return row


def filings_of(ids: list[str]) -> tuple[dict[str, dict], list[str], list[str]]:
    """({id: inputs}, pending ids, errors) — at most DEADLINE seconds; the rest keeps loading for the next call."""
    def one(i):
        try:
            return kvcache.cached(f"compfree:f:{i}", FILINGS_TTL, lambda: load_filings(i))[0]
        finally:
            with _lock:
                _running.pop(i, None)
    futs = {}
    with _lock:
        for i in ids:
            if i not in _running:
                _running[i] = _pool.submit(one, i)
            futs[i] = _running[i]
    wait(list(futs.values()), timeout=DEADLINE)
    out, pending, errors = {}, [], []
    for i, fu in futs.items():
        if not fu.done():
            pending.append(i)
            continue
        e = fu.exception()
        if e is None:
            out[i] = fu.result()
        else:
            errors.append(f"{i}: {e}")
    return out, pending, errors


# ------------------------------------------------------------------ view

def view(ticker: str, q: dict | None = None) -> dict:
    q = q or {}
    if config.MODE == "fixtures":
        raise LookupError("modo fixtures não tem comparáveis online / fixtures mode has no online comparables")
    us = ticker.upper().endswith(".US")
    tid = canonical(ticker)
    n = max(1, min(int(q.get("n") or 8), MAX_PEERS))
    basis = "filings" if q.get("basis") == "filings" else "tv"
    by = "sector" if q.get("by") == "sector" else "industry"
    scope = "global" if q.get("scope") == "global" else "market"
    usd = (q.get("ccy") or "").upper() == "USD"
    explicit = list(dict.fromkeys(canonical(p, us) for p in re.split(r"[,;\s]+", q.get("peers") or "") if p.strip()))
    explicit = [p for p in explicit if p != tid][:MAX_PEERS]
    if not candidates(tid) or not market_of(tid):
        raise LookupError(f"{tid}: mercado sem comparáveis (só ações listadas) / {tid}: no comparables for this market (listed stocks only)")
    if explicit:
        peers, info = explicit, {"method": "explicit"}
        rows, ingested, stale = lookup([tid, *peers])
    else:
        me, _, _ = lookup([tid])
        if tid not in me:
            raise LookupError(f"{tid}: ação não encontrada no TradingView / {tid}: stock not found on TradingView")
        peers, info = find_peers(tid, me[tid], n, by, scope)
        rows, ingested, stale = lookup([tid, *peers])
    if tid not in rows:
        raise LookupError(f"{tid}: ação não encontrada no TradingView / {tid}: stock not found on TradingView")
    have = [i for i in [tid, *peers] if i in rows]
    out = {i: tv_row(i, rows[i], ingested, stale) for i in have}
    errors: list[str] = []
    pending: list[str] = []
    if basis == "filings":
        got, pending, errors = filings_of(have)
        out = {i: filings_row(out[i], got[i]) for i in have if i in got}
        if tid not in out:
            why = "; ".join(errors) or "carregando / loading"
            if pending:
                raise SourceError("Filings", f"as demonstrações ainda estão carregando ({', '.join(pending)}): tente de novo em instantes / "
                                             f"statements still loading ({', '.join(pending)}): try again in a moment")
            raise LookupError(f"{tid}: sem demonstrações para recalcular ({why}) / {tid}: no statements to recompute ({why})")
    if q.get("rv") == "1" and basis == "tv":
        # Translate monetary values with the scanner's same-snapshot market-cap cross rates.
        out[tid]["listing_currency"] = out[tid]["currency"]
        currency = "USD" if usd else out[tid]["currency"]
        if any(r["currency"] != currency for r in out.values()):
            dollars = usd_values(list(out), rows)
            base = 1 if usd else _div(out[tid]["market_cap"], dollars[tid][0])
            for i, r in out.items():
                if r["currency"] == currency:
                    continue
                rate = _div(dollars[i][0], r["market_cap"])
                for key in ("price", "market_cap", "ev", "target_mean", "target_high", "target_low", "eps", "eps_next"):
                    r[key] = r[key] * rate * base if r[key] is not None and rate and base else None
                r["currency"] = currency
    elif usd:
        conv = usd_values(list(out), rows)
        for i, r in out.items():
            cap, ev = conv.get(i, (None, None))
            ratio = cap / r["market_cap"] if cap and r.get("market_cap") else None
            r["market_cap"] = cap
            r["ev"] = (r["ev"] * ratio if ratio and r.get("ev") is not None else None) if basis == "filings" else ev
    target = {**out[tid], "role": "target"}
    peer_rows = [{**out[p], "role": "peer"} for p in peers if p in out]
    med, mean, cnt = comps._stats(peer_rows)
    ccys = sorted({r["currency"] for r in [target, *peer_rows] if r.get("currency")})
    notes = []
    if len(ccys) > 1 and not usd:
        notes.append(f"preço, valor de mercado e EV em moedas diferentes ({', '.join(ccys)}): use US$ para comparar / "
                     f"price, market cap and EV in different currencies ({', '.join(ccys)}): use US$ to compare")
    if usd and q.get("rv") != "1":
        notes.append("valor de mercado e EV em US$; preço e preço-alvo na moeda da listagem / market cap and EV in US$; price and target in the listing currency")
    return {
        "ticker": tid, "target": target, "peers": peer_rows, "rows": [target, *peer_rows], "median": med, "mean": mean, "count": cnt,
        "premium_vs_median": comps.premium(target, med),
        "metrics": [{"key": k, "pt": pt, "en": en, "kind": kind, "third_party": k in comps.THIRD_PARTY} for k, pt, en, kind in comps.METRICS],
        "third_party_fields": comps.THIRD_PARTY, "selection": info, "basis": basis, "currency": "USD" if usd else (ccys[0] if len(ccys) == 1 else None),
        "missing": [p for p in peers if p not in out and p not in pending], "pending": pending, "errors": errors, "notes": notes,
        "source": tvs.SOURCE if basis == "tv" else f"CVM/SEC + {tvs.SOURCE} (preço)", "url": geqs.tv_url(rows[tid]["symbol"]),
        "ingested_at": ingested, "ingested_at_max": ingested, "stale": stale,
    }


def h_compfree(q, ticker):
    """COMP without a brapi token: any listed stock. q: peers=, n= (1-30, default 8), basis=tv|filings, by=industry|sector,
    scope=market|global, ccy=local|USD. rv=1 translates money fields into the target currency or USD."""
    return view(ticker, q)


ROUTES_GET = [(r"^/api/compfree/([A-Za-z0-9.\-]+)$", h_compfree)]
