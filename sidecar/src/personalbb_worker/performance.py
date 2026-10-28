"""Portfolio performance from the manual ledger: daily valuation, time-weighted return (TWR)
and benchmarks (CDI, Ibovespa or any security), plus risk statistics.

Valuation: every B3 business day from the first trade, holdings (rebuilt by replaying the
append-only ledger) × that day's plain close, carrying the last close forward; before any price exists a
holding is valued at its trade price. Closes are in today's share units and not dividend-adjusted
(dividends/JCP enter as cash, so they count once); trades before a recorded SPLIT are restated to match.

External flows, so TWR measures the investments and not the money moved in and out:
  - "conta" mode — the ledger has DEPOSIT/WITHDRAW: those are the flows; value = positions + cash.
  - "carteira" mode — trades only: each BUY is new money; sale proceeds, dividends/JCP (net
    of fees) stay in the book as cash.
TWR chain-links daily returns with flows at the start of the day: r = V_t / (V_{t-1} + F_t) − 1.
Only BRL entries are included (foreign-currency entries need FX conversion and are listed as excluded).
"""

import math
from bisect import bisect_left, bisect_right
from datetime import date, timedelta

from .calendar_br import is_business_day

PERIODS = {"1M": 31, "3M": 92, "6M": 183, "12M": 365, "YTD": None, "ALL": None}


def business_days(start: date, end: date) -> list[date]:
    out, d = [], start
    while d <= end:
        if is_business_day(d):
            out.append(d)
        d += timedelta(days=1)
    return out


def chain(values: list[float], flows: list[float]) -> list[float]:
    """Cumulative TWR index (1.0 = start) from end-of-day values and start-of-day external flows."""
    idx, out, prev = 1.0, [], 0.0
    for v, f in zip(values, flows):
        base = prev + f
        if base > 1e-9:
            idx *= v / base
        out.append(idx)
        prev = v
    return out


def stats(index: list[float], per_year: int = 252) -> dict:
    rets = [b / a - 1 for a, b in zip(index, index[1:]) if a]
    peak, mdd = -math.inf, 0.0
    for x in index:
        peak = max(peak, x)
        mdd = min(mdd, x / peak - 1)
    vol = (math.sqrt(sum((r - sum(rets) / len(rets)) ** 2 for r in rets) / (len(rets) - 1)) * math.sqrt(per_year)
           if len(rets) > 2 else None)
    return {"total": index[-1] / index[0] - 1 if index else None, "vol": vol, "max_drawdown": mdd}


def annualise(total: float | None, days: int) -> float | None:
    if total is None or days < 365:
        return None  # annualising less than a year exaggerates; show the period return instead
    return (1 + total) ** (365 / days) - 1


def monthly(dates: list[date], series: dict[str, list[float]]) -> list[dict]:
    """Calendar-month returns of each index (first month measured from the first day)."""
    ends: dict[str, int] = {}
    for i, d in enumerate(dates):
        ends[d.strftime("%Y-%m")] = i
    out, prev = [], 0
    for m, i in ends.items():
        row = {"month": m}
        for k, s in series.items():
            row[k] = s[i] / s[prev] - 1 if s[prev] else None
        out.append(row)
        prev = i
    return out


def book(entries: list[dict], days: list[date], close_on) -> dict:
    """Daily values and flows for BRL entries. close_on(ticker, day) -> close or None.
    Entries dated on a weekend/holiday (or before the first day) count on the next business day."""
    brl = [e for e in entries if (e.get("currency") or "BRL") == "BRL"]
    excluded = sorted({e["ticker"] or e["kind"] for e in entries if (e.get("currency") or "BRL") != "BRL"})
    account_mode = any(e["kind"] in ("DEPOSIT", "WITHDRAW") for e in brl)
    iso = [d.isoformat() for d in days]
    by_day: dict[int, list[dict]] = {}
    for e in sorted(brl, key=lambda e: (e["trade_date"], e.get("id") or 0)):
        i = bisect_left(iso, e["trade_date"])
        if i < len(days):  # future-dated entries are ignored until their day comes
            by_day.setdefault(i, []).append(e)
    # Prices are in today's share units (the sources fold splits in), so a trade made before a recorded
    # SPLIT is restated into current units (qty × later ratios, price ÷ them) and the SPLIT itself is a no-op.
    later = lambda e: math.prod(float(s["price"] or 1) for s in brl
                                if s["kind"] == "SPLIT" and s["ticker"] == e["ticker"] and s["trade_date"] > e["trade_date"])
    qty: dict[str, float] = {}
    last_trade_px: dict[str, float] = {}
    cash = 0.0
    values, flows = [], []
    for i, d in enumerate(days):
        flow = 0.0
        for e in by_day.get(i, []):
            kind, amt, t = e["kind"], float(e["amount"] or 0), e["ticker"]
            if kind in ("BUY", "SELL"):
                f = later(e)
                qty[t] = qty.get(t, 0.0) + float(e["qty"]) * f * (1 if kind == "BUY" else -1)
                last_trade_px[t] = float(e["price"]) / f
            if account_mode:
                cash += amt
                if kind in ("DEPOSIT", "WITHDRAW"):
                    flow += amt
            elif kind == "BUY":
                flow += -amt  # BUY amount is negative: the money put in
            else:
                cash += amt   # sale proceeds, dividends, JCP, fees stay in the book
        mv = 0.0
        for t, q in qty.items():
            if abs(q) > 1e-12:
                px = close_on(t, d)
                mv += q * (px if px is not None else last_trade_px.get(t, 0.0))
        values.append(mv + cash)
        flows.append(flow)
    return {"values": values, "flows": flows, "mode": "conta" if account_mode else "carteira", "excluded": excluded}


def carry_forward(closes: dict[str, float]):
    """close_on(day) using the last close on or before the day (None before the first)."""
    ds = sorted(closes)

    def on(d: date):
        i = bisect_right(ds, d.isoformat()) - 1
        return closes[ds[i]] if i >= 0 else None
    return on


def period_start(period: str, first: date, today: date) -> date:
    if period == "YTD":
        return max(first, date(today.year, 1, 1))
    n = PERIODS.get(period)
    return max(first, today - timedelta(days=n)) if n else first


# ---------------------------------------------------------------- HTTP handler

def h_perf(q):
    from . import ledger, stats_api, totalreturn  # lazy: these import app, which imports this module's routes
    from .sources import bcb
    entries = ledger._active()
    if not entries:
        return {"empty": True}
    today = date.today()
    first = date.fromisoformat(min(e["trade_date"] for e in entries))
    days = business_days(first, today)
    if not days:
        return {"empty": True}
    tickers = sorted({e["ticker"] for e in entries if e["ticker"] and (e.get("currency") or "BRL") == "BRL"})
    prices, errors = {}, {}
    for t in tickers:
        try:
            # Plain closes in current share units — not dividend-adjusted: dividends and JCP already enter as cash.
            rec = totalreturn.record(t)
            prices[t] = carry_forward(dict(zip(rec["dates"], rec["closes"])))
        except Exception as e:  # a missing price history values that holding at its last trade price
            errors[t] = str(e)
    b = book(entries, days, lambda t, d: prices[t](d) if t in prices else None)
    port = chain(b["values"], b["flows"])

    # CDI: SGS 12 is the daily rate (% a.d.) of each business day; it accrues into the next day.
    cdi_rate = {o["date"]: o["value"] for o in bcb.series("12", max(1, (today - first).days // 365 + 1))["obs"] if o["value"] is not None}
    cdi, x = [], 1.0
    for i, d in enumerate(days):
        if i:
            x *= 1 + (cdi_rate.get(days[i - 1].isoformat()) or 0.0) / 100
        cdi.append(x)
    bench_id = (q.get("bench") or "^BVSP").upper()
    try:
        bon = carry_forward(stats_api.closes(bench_id)[0])
        braw = [bon(d) for d in days]
        b0 = next((v for v in braw if v), None)
        bench = [(v or b0) / b0 if b0 else None for v in braw]
    except Exception as e:
        bench, errors[bench_id] = [None] * len(days), str(e)

    period = (q.get("period") or "ALL").upper()
    i0 = bisect_left([d.isoformat() for d in days], period_start(period, first, today).isoformat())
    sl = slice(i0, len(days))
    rebase = lambda s: [v / s[i0] if (v is not None and s[i0]) else None for v in s[sl]] if s[i0] else [None] * (len(days) - i0)
    P, C, B = rebase(port), rebase(cdi), (rebase(bench) if bench[i0] else [None] * (len(days) - i0))
    dd = days[sl]
    span = (dd[-1] - dd[0]).days if len(dd) > 1 else 0
    sp, sc = stats(P), stats(C)
    sb = stats(B) if all(v is not None for v in B) else {"total": None, "vol": None, "max_drawdown": None}
    pos = ledger.positions()
    series = {"port": P, "cdi": C} | ({"bench": B} if sb["total"] is not None else {})
    return {
        "dates": [d.isoformat() for d in dd], "port": P, "cdi": C, "bench": B, "bench_id": bench_id,
        "bench_label": stats_api.label(bench_id), "period": period, "mode": b["mode"], "excluded": b["excluded"], "errors": errors,
        "value": b["values"][-1], "metrics": {
            "twr": sp["total"], "twr_ann": annualise(sp["total"], span), "cdi": sc["total"], "bench": sb["total"],
            "pct_cdi": sp["total"] / sc["total"] if sp["total"] is not None and sc["total"] else None,
            "vol": sp["vol"], "max_drawdown": sp["max_drawdown"], "bench_vol": sb["vol"], "bench_max_drawdown": sb["max_drawdown"],
            "mwr": pos.get("mwr"), "days": len(dd), "since": dd[0].isoformat()},
        "monthly": monthly(dd, series),
    }


ROUTES_GET = [(r"^/api/perf$", h_perf)]
