"""Total-return analysis (TRA): price-return and total-return indices for any security, side by side.

Total return reinvests each cash distribution at the close of its ex date (CRSP convention):
    r_t = s_t × (P_t + D_t) / P_{t-1} − 1      (price return: the same without D_t)
P is the close as stored, s_t a split factor effective on t (shares × s_t), D_t the cash per share going ex on t.

  - Brazil (brapi): closes and proceeds come in current-share units (splits, reverse splits and bonuses
    already folded in). Proceeds are dated by the last cum date (lastDatePrior), so they go ex on the next
    session; amounts are gross (JCP before its 15% withholding). Manually imported COTAHIST bars are raw
    and are converted to current-share units with brapi's stock events (factor = new shares per old share).
  - US (Tiingo): raw closes, with splitFactor and divCash on the ex date.
  - Yahoo ids (.YF, SAP.DE, EURUSD=X): split-adjusted closes; equities/ETFs/funds reinvest cash dividends on the ex
    date; exchange sessions (252 a year, FX 260).
  - Crypto: no distributions (total return = price). Indices (^BVSP …): as published — Ibovespa is
    already a total-return index.
  - INDEX / CMDTY / FX ids (CDI, SELIC, IPCA, IBOV, BRENT, WTI, USDBRL … — macroseries.py): the series as served by
    /api/prices; CDI/SELIC/IPCA are already accumulated (total-return) indices, so "TRA PETR4 VS CDI" compares like
    with like. IPCA is monthly (annualised with 12 periods a year).
"""

import math
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

PERIODS = {"1M": 31, "3M": 92, "6M": 183, "YTD": None, "1Y": 365, "3Y": 1096, "5Y": 1826, "10Y": 3653, "MAX": None}
TABLE = ["1M", "3M", "6M", "YTD", "1Y", "3Y", "5Y", "10Y"]
MAX_TICKERS = 8


def chain(closes: list[float], divs: dict[int, float], splits: dict[int, float]) -> tuple[list[float], list[float]]:
    """Price and total-return indices (1.0 on the first close); divs/splits are keyed by session index."""
    pr, tr = [1.0], [1.0]
    for i in range(1, len(closes)):
        p0, p1 = closes[i - 1], closes[i]
        s, d = splits.get(i, 1.0), divs.get(i, 0.0)
        pr.append(pr[-1] * s * p1 / p0 if p0 else pr[-1])
        tr.append(tr[-1] * s * (p1 + d) / p0 if p0 else tr[-1])
    return pr, tr


def current_unit_factors(dates: list[str], raw: list[bool], events: list[dict]) -> list[float]:
    """Per bar, the product of every share event (split, reverse split, bonus) whose last cum date is on or after it:
    a raw (pre-event) price divided by it is in today's shares. 1.0 for bars already in current units. Also used by
    app.h_prices, so CHART and TRA restate COTAHIST the same way."""
    from .sources.brapi import share_events
    evs = share_events(events)
    return [math.prod(k for dt, k in evs if dt >= d) if is_raw else 1.0 for d, is_raw in zip(dates, raw)]


def to_current_units(dates: list[str], closes: list[float], raw: list[bool], events: list[dict]) -> list[float]:
    """Raw (pre-event) closes divided by every share event (split, reverse split, bonus) whose last cum date is on
    or after the bar."""
    return [p / f if f else p for p, f in zip(closes, current_unit_factors(dates, raw, events))]


def base_index(dates: list[str], start: str) -> int | None:
    """Last session on or before start (the close a return over the period is measured from)."""
    i = bisect_right(dates, start) - 1
    return i if i >= 0 else None


def period_start(period: str, today: date) -> str | None:
    if period == "YTD":
        return f"{today.year - 1}-12-31"
    n = PERIODS.get(period)
    return (today - timedelta(days=n)).isoformat() if n else None


def annualise(total: float | None, days: int) -> float | None:
    if total is None or days < 365:
        return None
    return (1 + total) ** (365 / days) - 1


def risk(index: list[float], per_year: int) -> tuple[float | None, float]:
    rets = [b / a - 1 for a, b in zip(index, index[1:]) if a]
    vol = None
    if len(rets) > 2:
        m = sum(rets) / len(rets)
        vol = math.sqrt(sum((r - m) ** 2 for r in rets) / (len(rets) - 1) * per_year)
    peak, mdd = -math.inf, 0.0
    for x in index:
        peak = max(peak, x)
        mdd = min(mdd, x / peak - 1)
    return vol, mdd


def dy_12m(dates: list[str], closes: list[float], divs: dict[int, float], splits: dict[int, float], today: date) -> float | None:
    """Cash paid over the last 12 months per current share ÷ last close."""
    if not closes or not closes[-1]:
        return None
    since = (today - timedelta(days=365)).isoformat()
    total = 0.0
    for i, d in divs.items():
        if dates[i] > since:
            later = math.prod(s for j, s in splits.items() if j > i)  # restate older amounts in today's shares
            total += d / later
    return total / closes[-1]


def analyse(rec: dict, period: str, today: date) -> dict:
    dates, closes, divs, splits = rec["dates"], rec["closes"], rec["divs"], rec["splits"]
    pr, tr = chain(closes, divs, splits)
    per_year = rec.get("per_year") or (365 if rec["kind"] == "crypto" else 252)
    start = period_start(period, today)
    i0 = base_index(dates, start) if start else 0
    partial = i0 is None
    if partial:
        i0 = 0  # history shorter than the period: measured from the first close
    days = (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[i0])).days
    t_tr, t_pr = tr[-1] / tr[i0] - 1, pr[-1] / pr[i0] - 1
    vol, mdd = risk(tr[i0:], per_year)
    window_divs = [(dates[i], d) for i, d in sorted(divs.items()) if i > i0]
    periods = {}
    for k in TABLE:
        j = base_index(dates, period_start(k, today))
        if j is None:
            periods[k] = None
            continue
        span = (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[j])).days
        a, b = tr[-1] / tr[j] - 1, pr[-1] / pr[j] - 1
        long = k in ("3Y", "5Y", "10Y")  # multi-year periods are also shown per year
        periods[k] = {"tr": a, "pr": b, "tr_ann": annualise(a, span) if long else None, "pr_ann": annualise(b, span) if long else None}
    years = []
    for y in range(max(int(dates[0][:4]), today.year - 9), today.year + 1):
        j0, j1 = base_index(dates, f"{y - 1}-12-31"), base_index(dates, f"{y}-12-31")
        part = j0 is None or y == today.year
        j0 = 0 if j0 is None else j0
        if j1 is None or j1 <= j0:
            continue
        years.append({"year": y, "tr": tr[j1] / tr[j0] - 1, "pr": pr[j1] / pr[j0] - 1, "partial": part})
    return {
        "ticker": rec["ticker"], "name": rec.get("name"), "kind": rec["kind"], "basis": rec["basis"], "sources": rec["sources"],
        "notes": rec["notes"], "currency": rec.get("currency"), "errors": rec.get("errors") or [],  # contract tra.v1
        "ingested_at": rec.get("ingested_at"), "dividends_status": rec.get("dividends_status"),
        "stale_reason": rec.get("stale_reason"), "dates": dates[i0:], "tr": [round(x / tr[i0], 6) for x in tr[i0:]],
        "pr": [round(x / pr[i0], 6) for x in pr[i0:]], "last": closes[-1], "last_date": dates[-1], "partial": partial,
        "metrics": {"tr": t_tr, "pr": t_pr, "div_contrib": t_tr - t_pr, "tr_ann": annualise(t_tr, days), "pr_ann": annualise(t_pr, days),
                    "vol": vol, "max_drawdown": mdd, "since": dates[i0], "days": days, "n_divs": len(window_divs),
                    "dy_12m": dy_12m(dates, closes, divs, splits, today)
                    if rec["kind"] in ("br", "us") or rec.get("pays_dividends") else None},
        "periods": periods, "years": years,
        "divs": [{"date": d, "amount": a} for d, a in window_divs[-40:]],
    }


# ------------------------------------------------------------------ data per market

def _brazil(t: str) -> dict:
    from . import stats_api
    from .app import h_prices                 # lazy: app imports this module's routes
    from .sources import cotahist
    p = h_prices({}, t)
    bars = [b for b in p["bars"] if b.get("close")]
    dates, closes = [b["date"] for b in bars], [b["close"] for b in bars]
    notes = list(p.get("errors") or [])
    # h_prices already restated COTAHIST with brapi's share events (cotahist_units "current"); else convert here
    restated = p.get("cotahist_units") == "current"
    raw = [b.get("source") == cotahist.SOURCE and not restated for b in bars]
    if restated:
        notes.append("COTAHIST (bruto) convertido para ações atuais com os eventos da brapi")
    if any(raw):
        try:
            closes = to_current_units(dates, closes, raw, stats_api.h_events({}, t)["items"])
            notes.append("COTAHIST (bruto) convertido para ações atuais com os eventos da brapi")
        except Exception as e:
            notes.append(f"COTAHIST sem ajuste de desdobramentos: {e}")
    divs: dict[int, float] = {}
    for d in p.get("dividends") or []:
        if d.get("ex_date") and d.get("rate"):
            i = bisect_right(dates, d["ex_date"])  # first session after the last cum date
            if 0 < i < len(dates):
                divs[i] = divs.get(i, 0.0) + float(d["rate"])
    return {"dates": dates, "closes": closes, "divs": divs, "splits": {}, "sources": p.get("sources") or [], "notes": notes,
            "name": (p.get("security") or {}).get("name"), "kind": "br", "divs_current_units": True,
            "currency": "BRL", "errors": list(p.get("errors") or []), "ingested_at": p.get("ingested_at"),
            "dividends_status": p.get("dividends_status"), "stale_reason": p.get("stale_reason"),
            "basis": "proventos brutos (dividendos, JCP, rendimentos) em ações atuais, reinvestidos no fechamento da data ex"}


def _us(r) -> dict:
    from . import markets
    from .sources import tiingo
    p = markets.prices(r)
    bars = [b for b in p["bars"] if b.get("close")]
    dates, closes = [b["date"] for b in bars], [b["close"] for b in bars]
    ix = {d: i for i, d in enumerate(dates)}
    divs, splits = {}, {}
    for d, e in tiingo.extras(r.id).items():
        i = ix.get(d)
        if not i:
            continue
        if e.get("div_cash"):
            divs[i] = float(e["div_cash"])
        if e.get("split_factor") and abs(e["split_factor"] - 1) > 1e-9:
            splits[i] = float(e["split_factor"])
    return {"dates": dates, "closes": closes, "divs": divs, "splits": splits, "sources": p.get("sources") or [],
            "notes": list(p.get("errors") or []), "name": (p.get("security") or {}).get("name"), "kind": "us",
            "currency": "USD", "errors": list(p.get("errors") or []), "ingested_at": p.get("ingested_at"),
            "basis": "dividendos em dinheiro (Tiingo divCash) reinvestidos na data ex; desdobramentos pelo splitFactor"}


def _crypto(r) -> dict:
    from . import markets
    p = markets.prices(r)
    bars = [b for b in p["bars"] if b.get("close")]
    return {"dates": [b["date"] for b in bars], "closes": [b["close"] for b in bars], "divs": {}, "splits": {},
            "sources": p.get("sources") or [], "notes": list(p.get("errors") or []), "name": (p.get("security") or {}).get("name"),
            "kind": "crypto", "basis": "sem proventos: retorno total = preço", "currency": (p.get("security") or {}).get("currency"),
            "errors": list(p.get("errors") or []), "ingested_at": p.get("ingested_at")}


def _yf(r) -> dict:
    """Any Yahoo id (SAP.DE.YF, ^N225.YF, EURUSD=X): sessions of the listing exchange (days_per_year of the security:
    252, or 260 for FX), closes already split-adjusted; equities, ETFs and funds reinvest Yahoo's cash dividends at
    the close of the ex date (Yahoo dates them on the ex date itself)."""
    from . import markets
    p = markets.prices(r)
    sec = p.get("security") or {}
    bars = [b for b in p["bars"] if b.get("close")]
    dates = [b["date"] for b in bars]
    ix = {d: i for i, d in enumerate(dates)}
    pays = sec.get("class") in ("EQ", "ETF", "FUND") and not sec.get("unresolved")
    divs: dict[int, float] = {}
    for d in (p.get("dividends") or []) if pays else []:
        i = ix.get(d.get("ex_date"))
        if i and d.get("rate"):
            divs[i] = divs.get(i, 0.0) + float(d["rate"])
    return {"dates": dates, "closes": [b["close"] for b in bars], "divs": divs, "splits": {},
            "sources": p.get("sources") or [], "notes": list(p.get("errors") or []), "name": sec.get("name"), "kind": "yf",
            "per_year": sec.get("days_per_year") or 252, "currency": sec.get("currency"), "pays_dividends": pays,
            "errors": list(p.get("errors") or []), "ingested_at": p.get("ingested_at"),
            "basis": "Yahoo: fechamento ajustado por desdobramentos; dividendos em dinheiro reinvestidos na data ex" if pays
            else "Yahoo: como publicado, sem proventos (retorno total = preço)"}


_MACRO_BASIS = {"INDEX": "índice como publicado (CDI/Selic/IPCA: retorno acumulado, base 100; Ibovespa já é de retorno total)",
                "CMDTY": "preço da commodity (US$), sem proventos: retorno total = preço",
                "FX": "cotação PTAX de venda (R$), sem carrego: retorno total = variação cambial"}


def _macro(r) -> dict:
    from . import markets
    p = markets.prices(r)
    bars = [b for b in p["bars"] if b.get("close")]
    sec = p.get("security") or {}
    return {"dates": [b["date"] for b in bars], "closes": [b["close"] for b in bars], "divs": {}, "splits": {},
            "sources": p.get("sources") or [], "notes": list(p.get("errors") or []), "name": sec.get("name"),
            "kind": {"INDEX": "index", "CMDTY": "cmdty", "FX": "fx"}[r.market], "per_year": sec.get("days_per_year") or 252,
            "currency": sec.get("currency"), "errors": list(p.get("errors") or []), "ingested_at": p.get("ingested_at"),
            "basis": _MACRO_BASIS[r.market]}


def _index(t: str) -> dict:
    from . import stats_api
    c, src = stats_api.closes(t)
    ds = sorted(c)
    return {"dates": ds, "closes": [c[d] for d in ds], "divs": {}, "splits": {}, "sources": [src], "notes": [],
            "name": stats_api.label(t), "kind": "index",
            "basis": "índice como publicado" + (" (Ibovespa já é de retorno total)" if t == "^BVSP" else "")}


def record(ticker: str) -> dict:
    from . import markets
    t = ticker.upper()
    if t.startswith("^"):
        rec = _index(t)
    elif (r := markets.route(t)) is not None and r.market == "CIX":
        from . import customindex
        rec = customindex.record(r.symbol)
    elif r is not None:
        rec = (_us(r) if r.market == "US" else _yf(r) if r.market == "YF" else _macro(r) if markets.is_macro(r)
               else _crypto(r))
    else:
        rec = _brazil(t)
    if len(rec["dates"]) < 2:
        raise LookupError(f"{t}: sem histórico de preços / {t}: no price history")
    return {**rec, "ticker": t}


# ------------------------------------------------------------------ HTTP handlers

def _period(q) -> str:
    p = (q.get("period") or "1Y").upper()
    if p not in PERIODS:
        raise ValueError(f"period ∈ {list(PERIODS)}")
    return p


def h_tr(q, ticker):
    from . import manifest
    rec, period, today = record(ticker), _period(q), date.today()
    # C12: the whole record analyse() read (not only the window it returns) and the day it took as today
    return manifest.with_recipe(analyse(rec, period, today), lambda: manifest.recipe(
        "total_return", "totalreturn", params={"period": period}, inputs=[manifest.tr_record_input(rec)], clock=today))


def h_tra(q):
    tickers = list(dict.fromkeys(t.strip().upper() for t in (q.get("tickers") or "").replace(" ", ",").split(",") if t.strip()))
    if not tickers:
        raise ValueError("informe ao menos um ticker / provide at least one ticker")
    tickers, period, today = tickers[:MAX_TICKERS], _period(q), date.today()

    recs = {}

    def one(t):
        try:
            recs[t] = record(t)
            return t, analyse(recs[t], period, today), None
        except Exception as e:
            return t, None, str(e)
    with ThreadPoolExecutor(max_workers=4) as pool:
        out = list(pool.map(one, tickers))
    from . import manifest
    return manifest.with_recipe(  # C12: every record read, in request order, and the day taken as today
        {"period": period, "items": [a for _, a, _ in out if a], "errors": {t: e for t, _, e in out if e}},
        lambda: manifest.recipe("tra", "totalreturn", params={"period": period, "tickers": tickers},
                                inputs=[manifest.tr_record_input(recs[t]) for t in tickers if t in recs], clock=today))


ROUTES_GET = [
    (r"^/api/tr/([A-Za-z0-9.\-^]+)$", h_tr),
    (r"^/api/tra$", h_tra),
]
