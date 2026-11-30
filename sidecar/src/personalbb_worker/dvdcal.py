"""DVDCAL: dividend/JCP calendar for a W list or the members of a B3 index.

Per ticker the cash proceeds are the ones DIV shows (app.h_div: brapi for B3, Tiingo for US), fetched on a small
thread pool and kept in the kv cache for TTL (a failed refresh serves the last copy, marked stale). The calendar
keeps proceeds whose data-com (last day with rights) or payment date falls in [today - back, today + ahead]
and tags each one: "com_futura" (data-com still ahead), "a_pagar" (data-com passed, payment ahead), "pago".

Yield on price = amount per share / last close in price_bar (the bar DIV's brapi call just stored). Yield on cost
uses the ledger's weighted average cost over every account holding the ticker (ledger.positions); "receivable"
is amount per share x quantity held, for proceeds not yet paid. Amounts are per current share (restated once for
later splits and bonus shares, sources/brapi.py proceeds_current_units); `rate_declared` is the amount as declared
when it differs (`rate_basis` "brapi": estimated from brapi's factors) and JCP is gross. A FII whose DIV answer has no
proceeds gets them from brapi v2 /fii/dividends. scope=portfolio uses the open LEDGER positions.

Routes are exposed via ROUTES_GET for app.py to mount.
"""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import config, fixtures, ledger, members, store
from .kvcache import cached
from .net import now_iso

TTL = 6 * 3600
_FII = re.compile(r"^[A-Z]{4}11[A-Z]?$")  # fii._FII without the 12–15 classes; units (TAEE11) have DIV proceeds
MAX_TICKERS = 120  # IBrA-sized universes stay out: one brapi request per ticker on a cold cache
WORKERS = 4
DEFAULT_BACK, DEFAULT_AHEAD = 60, 180


def _fetch(ticker: str) -> dict:
    from .app import h_div  # lazy: app imports this module
    try:
        d = h_div({}, ticker)
    except Exception as e:
        if not _FII.fullmatch(ticker):
            raise
        return _fii_income(ticker, e)
    sec = d.get("security") or {}
    if not d.get("items") and _FII.fullmatch(ticker):
        return _fii_income(ticker, None, sec.get("name"))
    return {"items": d.get("items") or [], "source": d.get("source"), "name": sec.get("name"),
            "currency": sec.get("currency") or "BRL", "stale": bool(d.get("stale"))}


def _fii_income(ticker: str, err: Exception | None, name: str | None = None) -> dict:
    """A FII without proceeds in DIV's answer: its rendimentos / amortizações from brapi v2 /fii/dividends (R$ per
    unit as declared; FIIs have no share events, so declared = current). Re-raises DIV's error when that fails too."""
    from .sources import brapi_fii
    try:
        d = brapi_fii.dividends(ticker)
    except Exception:
        if err is not None:
            raise err
        return {"items": [], "source": "brapi", "name": name, "currency": "BRL", "stale": False}
    items = [{"ex_date": x["ex_date"], "pay_date": x["pay_date"], "label": x["label"], "rate": x["rate"],
              "related": x.get("related"), "approved": x.get("approved")} for x in d["items"] if x.get("rate") is not None]
    return {"items": items, "source": "brapi v2 FII", "name": name, "currency": "BRL", "stale": bool(d.get("stale"))}


def _dividends(ticker: str) -> dict:
    data, ingested, stale = cached(f"dvdcal:{ticker}", TTL, lambda: _fetch(ticker))
    return {**data, "ingested_at": ingested, "stale": stale or data.get("stale", False)}


def _last_close(ticker: str) -> dict | None:
    if ticker == fixtures.TICKER:
        b = fixtures.bars()[-1]
        return {"date": b["date"], "close": b["close"]}
    return store.one("SELECT date, close FROM price_bar WHERE ticker=? ORDER BY date DESC LIMIT 1", (ticker,))


def holdings() -> dict[str, dict]:
    """{ticker: {"qty", "avg"}} summed over accounts (open positions only)."""
    out: dict[str, dict] = {}
    for p in ledger.positions()["positions"]:
        if p["qty"] <= 0:
            continue
        h = out.setdefault(p["ticker"], {"qty": 0.0, "cost": 0.0})
        h["qty"] += p["qty"]
        h["cost"] += p["qty"] * p["avg"]
    return {t: {"qty": h["qty"], "avg": h["cost"] / h["qty"]} for t, h in out.items()}


def status(item: dict, today: str) -> str:
    if (item.get("ex_date") or "") >= today:
        return "com_futura"
    return "a_pagar" if (item.get("pay_date") or "") >= today else "pago"


def _ratio(a, b):
    return a / b if a is not None and b else None


def ticker_rows(ticker: str, items: list[dict], last: dict | None, hold: dict | None,
                today: date, back: int, ahead: int) -> tuple[list[dict], dict]:
    """Calendar rows in the window and the ticker's summary (next dates, trailing-12-month sum and yields)."""
    t0, t1, iso = (today - timedelta(days=back)).isoformat(), (today + timedelta(days=ahead)).isoformat(), today.isoformat()
    price = last["close"] if last else None
    rows = []
    for it in items:
        com, pay = it.get("ex_date") or "", it.get("pay_date") or ""
        if not (t0 <= com <= t1 or t0 <= pay <= t1) or it.get("rate") is None:
            continue
        st = status(it, iso)
        rows.append({"ticker": ticker, "ex_date": com or None, "pay_date": pay or None, "label": it.get("label"),
                     "related": it.get("related"), "approved": it.get("approved") or None, "rate": it["rate"],
                     # declared amount when later share events restate it (rate is per current share); rate_basis
                     # "brapi" = the declared figure is estimated from brapi's own factors (sources/brapi.py)
                     "rate_declared": it.get("rate_declared"), "share_factor": it.get("share_factor"),
                     "rate_basis": it.get("rate_basis"),
                     "status": st, "yield": _ratio(it["rate"], price),
                     "yoc": _ratio(it["rate"], hold["avg"]) if hold else None,
                     "receivable": it["rate"] * hold["qty"] if hold and st != "pago" else None})
    year_ago = (today - timedelta(days=365)).isoformat()
    ttm = sum(it["rate"] for it in items if it.get("rate") is not None and year_ago < (it.get("ex_date") or "") <= iso)
    upcoming_com = sorted(it["ex_date"] for it in items if (it.get("ex_date") or "") >= iso)
    upcoming_pay = sorted(it["pay_date"] for it in items if (it.get("pay_date") or "") >= iso)
    summary = {"ticker": ticker, "last": price, "last_date": last["date"] if last else None,
               "next_com": upcoming_com[0] if upcoming_com else None, "next_pay": upcoming_pay[0] if upcoming_pay else None,
               "ttm": ttm, "ttm_yield": _ratio(ttm, price), "qty": hold["qty"] if hold else None,
               "avg_cost": hold["avg"] if hold else None, "ttm_yoc": _ratio(ttm, hold["avg"]) if hold else None}
    return rows, summary


def _one(ticker: str):
    try:
        return ticker, _dividends(ticker), None
    except Exception as e:  # one bad ticker must not sink the calendar
        return ticker, None, str(e) or type(e).__name__


def universe(tickers: str | None, index: str | None) -> tuple[list[str], str | None]:
    """(tickers, note): the typed list, or an index's members (DEMO3 in fixtures mode, B3 being offline)."""
    if index:
        if config.MODE == "fixtures":
            return [fixtures.TICKER], "modo fixtures: índice substituído por DEMO3"
        return [r["ticker"] for r in members.members(index)["rows"]], None
    out = list(dict.fromkeys(t for t in re.split(r"[,\s]+", (tickers or "").upper()) if t))
    if not out:
        raise ValueError("informe tickers=… ou index=IBOV / enter tickers=… or index=IBOV")
    return out, None


def calendar(tickers: list[str], back: int = DEFAULT_BACK, ahead: int = DEFAULT_AHEAD, today: date | None = None) -> dict:
    if len(tickers) > MAX_TICKERS:
        raise ValueError(f"no máximo {MAX_TICKERS} tickers por consulta (recebidos {len(tickers)}) / at most {MAX_TICKERS} tickers per query (received {len(tickers)})")
    today = today or date.today()
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        fetched = list(pool.map(_one, tickers))
    hold = holdings()
    rows, summaries, errors, sources, ingested, stale = [], [], [], set(), [], False
    for t, d, err in fetched:
        if err:
            errors.append({"ticker": t, "error": err})
            continue
        r, s = ticker_rows(t, d["items"], _last_close(t), hold.get(t), today, back, ahead)
        rows += [{**x, "name": d["name"], "currency": d["currency"]} for x in r]
        summaries.append({**s, "name": d["name"], "currency": d["currency"], "count": len(r)})
        sources.add(d["source"])
        stale = stale or d["stale"]
        if d["ingested_at"]:
            ingested.append(d["ingested_at"])
    rows = _sorted(rows)
    return {"rows": rows, "tickers": summaries, "errors": errors,
            "window": {"from": (today - timedelta(days=back)).isoformat(), "to": (today + timedelta(days=ahead)).isoformat()},
            "receivable": sum(r["receivable"] or 0 for r in rows) or None,
            "source": " + ".join(sorted(s for s in sources if s and s != "—")) or None,
            "ingested_at": min(ingested) if ingested else None, "stale": stale, "time": now_iso(),
            "basis": "valor por ação atual (reexpresso por eventos posteriores); JCP bruto; yield sobre o último fechamento"}


def _sorted(rows: list[dict]) -> list[dict]:
    """Upcoming first by the next date that matters (data-com, then payment); paid ones after, most recent first."""
    ahead = [r for r in rows if r["status"] != "pago"]
    paid = [r for r in rows if r["status"] == "pago"]
    ahead.sort(key=lambda r: ((r["ex_date"] if r["status"] == "com_futura" else r["pay_date"]) or "", r["ticker"]))
    paid.sort(key=lambda r: (r["pay_date"] or r["ex_date"] or "", r["ticker"]), reverse=True)
    return ahead + paid


def _days(q: dict, key: str, default: int) -> int:
    v = q.get(key) or ""
    return min(int(v), 730) if v.isdigit() else default


def h_dvdcal(q):
    """DVDCAL dividend/JCP calendar with yields on price and on ledger cost.

    q: tickers= comma list (or index=, or scope=portfolio / tickers=PORT: the open LEDGER positions); index= B3 index
    code (IBOV, IDIV…); back= days (default 60); ahead= days (default 180)"""
    if (q.get("scope") or "").lower() in ("portfolio", "carteira") or (q.get("tickers") or "").strip().upper() in ("PORT", "CARTEIRA"):
        from . import brapifirst
        tickers, note = brapifirst.portfolio_tickers()[:MAX_TICKERS], None
        if not tickers:
            return {"rows": [], "tickers": [], "errors": [], "receivable": None, "source": None, "ingested_at": None,
                    "stale": False, "time": now_iso(), "index": None, "note": None, "scope": "portfolio", "empty": True,
                    "window": {"from": None, "to": None}}
        out = calendar(tickers, _days(q, "back", DEFAULT_BACK), _days(q, "ahead", DEFAULT_AHEAD))
        return {**out, "index": None, "note": note, "scope": "portfolio"}
    tickers, note = universe(q.get("tickers"), q.get("index"))
    out = calendar(tickers, _days(q, "back", DEFAULT_BACK), _days(q, "ahead", DEFAULT_AHEAD))
    return {**out, "index": (q.get("index") or "").upper() or None, "note": note}


ROUTES_GET = [(r"^/api/dvdcal$", h_dvdcal)]
