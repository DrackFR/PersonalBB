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
Multi-currency entries are converted to BRL at each day's PTAX; BRL-only remains available.
"""

import math
import random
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


def invalid_twr_days(values: list[float], flows: list[float]) -> int:
    """Count active periods whose starting capital base (prior value + flow) is non-positive."""
    prev, bad = 0.0, 0
    for v, f in zip(values, flows):
        base = prev + f
        if base <= 1e-9 and (abs(prev) > 1e-9 or abs(f) > 1e-9):
            bad += 1
        prev = v
    return bad


def stats(index: list[float], per_year: int = 252, *, base: float | None = None) -> dict:
    rets = [b / a - 1 for a, b in zip(index, index[1:]) if a]
    peak, mdd = -math.inf, 0.0
    for x in index:
        peak = max(peak, x)
        if peak > 0:
            mdd = min(mdd, x / peak - 1)
    vol = (math.sqrt(sum((r - sum(rets) / len(rets)) ** 2 for r in rets) / (len(rets) - 1)) * math.sqrt(per_year)
           if len(rets) > 2 else None)
    denom = base if base is not None else (index[0] if index else None)
    total = index[-1] / denom - 1 if (index and denom and denom > 0) else None
    return {"total": total, "vol": vol, "max_drawdown": mdd}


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


def book(entries: list[dict], days: list[date], close_on, *, currency_mode: str = "multi", fx_on=None) -> dict:
    """Daily values and flows for BRL entries. close_on(ticker, day) -> close or None.
    Entries dated on a weekend/holiday (or before the first day) count on the next business day."""
    if currency_mode not in ("multi", "brl_only"):
        raise ValueError("modo de moeda inválido / invalid currency mode")
    if currency_mode == "multi" and fx_on is not None:
        return _multi_book(entries, days, close_on, fx_on)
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


def _multi_book(entries, days, close_on, fx_on, *, _account_mode=None):
    """Replay each currency independently; exclude an entire currency if a required fixing is missing."""
    iso = [d.isoformat() for d in days]
    currencies = sorted({(e.get("currency") or "BRL").upper() for e in entries})
    account_mode = (any(e["kind"] in ("DEPOSIT", "WITHDRAW") for e in entries)
                    if _account_mode is None else _account_mode)
    books, errors, excluded = {}, {}, set()
    for cur in currencies:
        rows = [e for e in entries if (e.get("currency") or "BRL").upper() == cur]
        by_day = {}
        for e in sorted(rows, key=lambda e: (e["trade_date"], e.get("id") or 0)):
            i = bisect_left(iso, e["trade_date"])
            if i < len(days):
                by_day.setdefault(i, []).append(e)
        later = lambda e: math.prod(float(s["price"] or 1) for s in rows if s["kind"] == "SPLIT"
                                    and s["ticker"] == e["ticker"] and s["trade_date"] > e["trade_date"])
        qty, last_trade_px, cash, values, flows, carried = {}, {}, 0.0, [], [], 0
        for i, d in enumerate(days):
            flow = 0.0
            todays = by_day.get(i, [])
            for e in todays:
                kind, amt, ticker = e["kind"], float(e["amount"] or 0), e["ticker"]
                if kind in ("BUY", "SELL"):
                    factor = later(e)
                    qty[ticker] = qty.get(ticker, 0.0) + float(e["qty"]) * factor * (1 if kind == "BUY" else -1)
                    last_trade_px[ticker] = float(e["price"]) / factor
                if account_mode:
                    cash += amt
                    if kind in ("DEPOSIT", "WITHDRAW"):
                        flow += amt
                elif kind == "BUY":
                    flow -= amt
                else:
                    cash += amt
            active = [t for t, q in qty.items() if abs(q) > 1e-12]
            needs_rate = bool(todays or active or abs(cash) > 1e-12)
            rate = (1.0, d.isoformat(), 0) if cur == "BRL" else (fx_on(cur, d) if needs_rate else None)
            if needs_rate and (rate is None or not math.isfinite(rate[0]) or rate[0] <= 0 or rate[1] > d.isoformat()):
                errors[cur] = f"PTAX {cur} indisponível em {d.isoformat()} / no PTAX fixing on or before {d.isoformat()}"
                excluded.update(e.get("ticker") or e["kind"] for e in rows)
                break
            if not needs_rate:
                values.append(0.0)
                flows.append(0.0)
                continue
            r, fixing, _ = rate
            if fixing < d.isoformat():
                carried += len(active) + (1 if abs(cash) > 1e-12 else 0)
            mv = sum(qty[t] * (px if (px := close_on(t, d)) is not None else last_trade_px[t]) for t in active)
            values.append((mv + cash) * r)
            flows.append(flow * r)
        else:
            books[cur] = {"values": values, "flows": flows, "cash": cash, "carried": carried}
    included_mode = any(e["kind"] in ("DEPOSIT", "WITHDRAW") and
                        (e.get("currency") or "BRL").upper() in books for e in entries)
    if included_mode != account_mode:
        return _multi_book(entries, days, close_on, fx_on, _account_mode=included_mode)
    return {"values": [sum(b["values"][i] for b in books.values()) for i in range(len(days))],
            "flows": [sum(b["flows"][i] for b in books.values()) for i in range(len(days))],
            "mode": "conta" if account_mode else "carteira", "excluded": sorted(excluded),
            "currencies": sorted(books), "cash_by_currency": {c: b["cash"] for c, b in books.items()},
            "fx_carried_days": sum(b["carried"] for b in books.values()), "fx_errors": errors}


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
    from . import ledger, portfx, stats_api, totalreturn  # lazy: these import app, which imports this module's routes
    from .sources import bcb
    currency_mode = (q.get("currency_mode") or "multi").lower()
    if currency_mode not in ("multi", "brl_only"):
        raise ValueError("modo de moeda inválido / invalid currency mode")
    entries = ledger._active()
    if not entries:
        return {"empty": True}
    today = date.today()
    first = date.fromisoformat(min(e["trade_date"] for e in entries))
    days = business_days(first, today)
    if not days:
        return {"empty": True}
    tickers = sorted({e["ticker"] for e in entries if e["ticker"] and (currency_mode == "multi" or (e.get("currency") or "BRL") == "BRL")})
    prices, errors, read = {}, {}, {}
    for t in tickers:
        try:
            # Plain closes in current share units — not dividend-adjusted: dividends and JCP already enter as cash.
            rec = totalreturn.record(t)
            read[t] = dict(zip(rec["dates"], rec["closes"]))
            prices[t] = carry_forward(read[t])
        except Exception as e:  # a missing price history values that holding at its last trade price
            errors[t] = str(e)
    currencies = {(e.get("currency") or "BRL").upper() for e in entries}
    fx_cache = portfx.fx_series_loader(currencies, first.isoformat()) if currency_mode == "multi" else {}
    b = book(entries, days, lambda t, d: prices[t](d) if t in prices else None,
             currency_mode=currency_mode, fx_on=lambda c, d: portfx.fx_on(fx_cache, c, d))
    if currency_mode == "brl_only":
        only_brl = [e for e in entries if (e.get("currency") or "BRL").upper() == "BRL"]
        b["cash_by_currency"] = _multi_book(only_brl, days, lambda t, d: prices[t](d) if t in prices else None,
                                            lambda c, d: None)["cash_by_currency"]
    fx_errors = b.get("fx_errors", {})
    for cur in fx_errors:
        if isinstance(fx_cache.get(cur), str):
            fx_errors[cur] += ": " + fx_cache[cur]
    used_currencies = b.get("currencies", ["BRL"] if "BRL" in currencies else [])
    fx_basis = ("BCB PTAX venda (fechamento), última cotação até cada dia / BCB PTAX closing sell, latest fixing on or before each day"
                if currency_mode == "multi" else "Somente BRL; outras moedas excluídas / BRL only; other currencies excluded")
    notes = portfx.reconcile_notes(currency_mode, used_currencies, fx_carried_days=b.get("fx_carried_days", 0))
    if not used_currencies:
        return {"empty": True, "currency_mode": currency_mode, "base_currency": "BRL", "currencies": [],
                "fx_basis": fx_basis, "fx_carried_days": 0, "fx_errors": fx_errors,
                "cash_by_currency": {}, "excluded": b["excluded"], "reconciliation_notes": notes}
    port = chain(b["values"], b["flows"])

    # CDI: SGS 12 is the daily rate (% a.d.) of each business day; it accrues into the next day.
    cdi_rate = {o["date"]: o["value"] for o in bcb.series("12", max(1, (today - first).days // 365 + 1))["obs"] if o["value"] is not None}
    cdi, x = [], 1.0
    for i, d in enumerate(days):
        if i:
            x *= 1 + (cdi_rate.get(days[i - 1].isoformat()) or 0.0) / 100
        cdi.append(x)
    bench_id = (q.get("bench") or "^BVSP").upper()
    bench_raw = None
    try:
        bench_raw = stats_api.closes(bench_id)[0]
        bon = carry_forward(bench_raw)
        braw = [bon(d) for d in days]
        b0 = next((v for v in braw if v), None)
        bench = [(v or b0) / b0 if b0 else None for v in braw]
    except Exception as e:
        bench, errors[bench_id] = [None] * len(days), str(e)

    period = (q.get("period") or "ALL").upper()
    p_start = period_start(period, first, today)
    i0 = bisect_left([d.isoformat() for d in days], p_start.isoformat())
    sl = slice(i0, len(days))
    if i0 == 0:
        P, C, B = list(port), list(cdi), list(bench)
        sp, sc = stats(P, base=1.0), stats(C, base=1.0)
        sb = stats(B, base=1.0) if all(v is not None for v in B) else {"total": None, "vol": None, "max_drawdown": None}
    else:
        rebase = lambda s: [v / s[i0] if (v is not None and s[i0]) else None for v in s[sl]] if s[i0] else [None] * (len(days) - i0)
        P, C, B = rebase(port), rebase(cdi), (rebase(bench) if bench[i0] else [None] * (len(days) - i0))
        sp, sc = stats(P), stats(C)
        sb = stats(B) if all(v is not None for v in B) else {"total": None, "vol": None, "max_drawdown": None}
    dd = days[sl]
    span = (dd[-1] - dd[0]).days if len(dd) > 1 else 0
    bad_twr = invalid_twr_days(b["values"], b["flows"])
    if bad_twr:
        notes.append({"id": "twr_invalid_base",
                      "pt": f"PERF: {bad_twr} dia(s) com base de capital não positiva (resgate acima do valor anterior); retorno diário mantido neutro.",
                      "en": f"PERF: {bad_twr} day(s) with non-positive starting capital (withdrawal exceeded prior value); daily step left neutral."})
    pos = ledger.positions()
    if b["excluded"] or fx_errors:
        mwr = None
        mwr_pt = "MWR omitido: moedas ou ativos excluídos nesta visão (veja excluded / fx_errors)"
        mwr_en = "MWR omitted: currencies or holdings excluded in this view (see excluded / fx_errors)"
        mwr_reason = pos.get("mwr_reason") if (pos.get("mwr") is None and pos.get("mwr_reason")) else f"{mwr_pt} / {mwr_en}"
        notes.append({"id": "mwr_excluded", "pt": mwr_pt, "en": mwr_en})
    else:
        mwr = pos.get("mwr")
        mwr_reason = pos.get("mwr_reason")
    series = {"port": P, "cdi": C} | ({"bench": B} if sb["total"] is not None else {})
    out = {
        "dates": [d.isoformat() for d in dd], "port": P, "cdi": C, "bench": B, "bench_id": bench_id,
        "bench_label": stats_api.label(bench_id), "period": period, "mode": b["mode"], "excluded": b["excluded"], "errors": errors,
        "value": b["values"][-1], "metrics": {
            "twr": sp["total"], "twr_ann": annualise(sp["total"], span), "cdi": sc["total"], "bench": sb["total"],
            "pct_cdi": sp["total"] / sc["total"] if sp["total"] is not None and sc["total"] else None,
            "vol": sp["vol"], "max_drawdown": sp["max_drawdown"], "bench_vol": sb["vol"], "bench_max_drawdown": sb["max_drawdown"],
            "mwr": mwr, "mwr_reason": mwr_reason, "days": len(dd), "since": dd[0].isoformat()},
        "monthly": monthly(dd, series), "currency_mode": currency_mode, "base_currency": "BRL", "currencies": used_currencies,
        "fx_basis": fx_basis, "fx_carried_days": b.get("fx_carried_days", 0), "fx_errors": fx_errors,
        "cash_by_currency": b.get("cash_by_currency", {}), "reconciliation_notes": notes,
    }
    from . import manifest
    return manifest.with_recipe(out, lambda: manifest.recipe(  # C12: what PERF read, the period resolved on today
        "perf", "performance", params={"period": period, "period_start": p_start.isoformat(), "bench": bench_id, "currency_mode": currency_mode},
        inputs=[manifest.mapping_input(t, read[t]) for t in sorted(read)]
        + [manifest.mapping_input("CDI", cdi_rate), manifest.mapping_input(f"bench:{bench_id}", bench_raw)]
        + [manifest.mapping_input(f"PTAX:{c}", v[1]) for c, v in sorted(fx_cache.items()) if isinstance(v, tuple)],
        not_fingerprinted=[MWR_GAP], clock=today))


MWR_GAP = ("metrics.mwr: último preço por posição e PTAX de cada fluxo (ledger.positions) / last price per position "
           "and PTAX of each flow (ledger.positions)")


# ---------------------------------------------------------------- Statistics page (QuantStats / ffn tear sheet)

def histogram(x: list[float], bins: int = 40, lo: float | None = None, hi: float | None = None) -> dict:
    """Counts on equal bins over [lo, hi] (default the 0.5–99.5 % range, tails folded into the end bins)."""
    if not x:
        return {"edges": [], "counts": []}
    s = sorted(x)
    q = lambda p: s[min(len(s) - 1, max(0, int(round(p * (len(s) - 1)))))]
    lo = q(0.005) if lo is None else lo
    hi = q(0.995) if hi is None else hi
    if hi <= lo:
        lo, hi = lo - 1e-4, hi + 1e-4
    w = (hi - lo) / bins
    counts = [0] * bins
    for v in x:
        counts[min(bins - 1, max(0, int((v - lo) / w)))] += 1
    return {"edges": [lo + i * w for i in range(bins + 1)], "counts": counts}


def monte_carlo(rets: list[float], horizon: int = 252, sims: int = 1000, seed: int = 7, points: int = 60) -> dict:
    """Bootstrap of future paths (QuantStats' montecarlo idea, i.i.d. resampling with replacement of the daily
    returns): percentile bands of the cumulative return at `points` steps, the terminal distribution, the probability
    of a loss and the distribution of each path's maximum drawdown."""
    if len(rets) < 20:
        return {"error": "poucos retornos para simular / too few returns to simulate"}
    rng = random.Random(seed)
    n = len(rets)
    marks = sorted({max(1, round(horizon * k / points)) for k in range(1, points + 1)})
    at = {m: [] for m in marks}
    finals, mdds = [], []
    for _ in range(sims):
        v, peak, mdd = 1.0, 1.0, 0.0
        for step in range(1, horizon + 1):
            v *= 1 + rets[rng.randrange(n)]
            if v > peak:
                peak = v
            elif v / peak - 1 < mdd:
                mdd = v / peak - 1
            if step in at:
                at[step].append(v - 1)
        finals.append(v - 1)
        mdds.append(mdd)
    pct = lambda xs, p: sorted(xs)[min(len(xs) - 1, max(0, int(round(p * (len(xs) - 1)))))]
    bands = {f"p{int(p * 100):02d}": [pct(at[m], p) for m in marks] for p in (0.05, 0.25, 0.5, 0.75, 0.95)}
    return {"horizon": horizon, "sims": sims, "steps": marks, **bands,
            "terminal": {f"p{int(p * 100):02d}": pct(finals, p) for p in (0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99)}
            | {"mean": sum(finals) / sims},
            "prob_loss": sum(1 for f in finals if f < 0) / sims,
            "max_drawdown": {"p50": pct(mdds, 0.5), "p05": pct(mdds, 0.05), "p01": pct(mdds, 0.01)},
            "hist": histogram(finals, 30)}


def h_perf_stats(q):
    """PERF Statistics page: perfstats' full metric set on the TWR curve of /api/perf (same period and benchmark),
    benchmark column, worst drawdowns, monthly table, rolling Sharpe / vol / beta, daily return histograms and a
    bootstrap Monte Carlo of the next `horizon` business days."""
    from . import perfstats
    base = h_perf(q)
    if base.get("empty"):
        return base
    dates, P, B, C = base["dates"], base["port"], base["bench"], base["cdi"]
    fx_defaults = {"currency_mode": "multi", "base_currency": "BRL", "currencies": ["BRL"], "fx_basis": None,
                   "fx_carried_days": 0, "fx_errors": {}, "cash_by_currency": {}, "reconciliation_notes": []}
    fx_fields = {k: base.get(k, d) for k, d in fx_defaults.items()}
    if len(dates) < 3:
        return {"short": True, "dates": dates, "bench_label": base["bench_label"], **fx_fields}
    bench_ok = base["metrics"]["bench"] is not None and all(v is not None for v in B)
    Bv = B if bench_ok else None
    rets = [b / a - 1 for a, b in zip(P, P[1:]) if a]
    brets = [b / a - 1 for a, b in zip(B, B[1:]) if a and b] if bench_ok else []
    n = len(rets)
    window = int(q["window"]) if (q.get("window") or "").isdigit() else (126 if n >= 300 else 63 if n >= 130 else max(10, n // 3))
    window = max(5, min(window, max(5, n - 1)))
    horizon = int(q["horizon"]) if (q.get("horizon") or "").isdigit() else 252
    horizon = max(5, min(horizon, 1260))
    sims = int(q["sims"]) if (q.get("sims") or "").isdigit() else 1000
    sims = max(100, min(sims, 5000))
    both = rets + brets
    s = sorted(both)
    lo, hi = (s[int(0.005 * (len(s) - 1))], s[int(0.995 * (len(s) - 1))]) if s else (None, None)
    hp = histogram(rets, 40, lo, hi)
    m = sum(rets) / n if n else 0.0
    sd = math.sqrt(sum((r - m) ** 2 for r in rets) / (n - 1)) if n > 2 else 0.0
    return {
        "dates": dates, "port": P, "bench": B if bench_ok else None, "cdi": C, "bench_id": base["bench_id"],
        "bench_label": base["bench_label"], "period": base["period"], "mode": base["mode"],
        "summary": {"port": perfstats.summary(dates, P, rf_index=C, bench=Bv),
                    "bench": perfstats.summary(dates, B, rf_index=C) if bench_ok else None,
                    "cdi": perfstats.summary(dates, C)},
        "drawdowns": perfstats.drawdowns(dates, P, top=10),
        "drawdowns_bench": perfstats.drawdowns(dates, B, top=5) if bench_ok else [],
        "monthly": perfstats.monthly(dates, P), "monthly_bench": perfstats.monthly(dates, B) if bench_ok else [],
        "rolling": perfstats.rolling(dates, P, window, bench=Bv) | {"window": window},
        "rolling_bench": perfstats.rolling(dates, B, window) if bench_ok else None,
        "hist": hp | {"bench": histogram(brets, 40, lo, hi)["counts"] if bench_ok else None, "mean": m, "sd": sd, "n": n},
        "montecarlo": monte_carlo(rets, horizon, sims),
        "excluded": base["excluded"], "errors": base["errors"], **fx_fields,
        **({"manifest": base["manifest"]} if base.get("manifest") else {}),  # C12: PERF's recipe (same inputs)
        "notes": ["Sharpe/Sortino sobre o excesso ao CDI; Sharpe móvel com rf = 0",
                  "Monte Carlo: reamostragem i.i.d. (com reposição) dos retornos diários do período — ignora "
                  "autocorrelação, mudanças de regime e de carteira; não é previsão"],
    }


ROUTES_GET = [(r"^/api/perf$", h_perf), (r"^/api/perf/stats$", h_perf_stats)]
