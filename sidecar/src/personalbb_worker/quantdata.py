"""Shared inputs for the quant functions (PORTOPT, BTST, FACT): total-return series, CDI, PTAX, the liquid B3
universe, the candidate pool and other share classes for the point-in-time universe (pitshares), and the current
LEDGER weights.

Series come from totalreturn.record (the TRA engine): plain closes in current-share units plus a total-return index
with every cash proceed reinvested at the ex-date close (Brazil: gross brapi proceeds, restated here into current-share
units with brapi's stock events — brapi quotes them as declared; US: Tiingo divCash and splits; indices as published). Each series is cached in the kv table for TTL seconds (a stale copy is served when the
provider fails), so a factor run over 100 stocks only downloads histories once. USD series (".US", crypto) can be
converted to BRL at PTAX (sell, closing; the last fixing carried forward); dates before the first fixing are dropped.
"""

import math
from bisect import bisect_left, bisect_right
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from . import kvcache

TTL = 12 * 3600
WORKERS = 6


def restate_divs(dates: list[str], divs: dict[int, float], events: list[dict]) -> dict[int, float]:
    """Proceeds in current-share units: each amount ÷ the product of the share events (splits, reverse splits,
    bonuses; factor = new shares per old share) whose last cum date is on or after the proceed's last cum date.
    The amounts must be as declared (per share at the time; brapi's own proceeds already come in current units —
    totalreturn flags them divs_current_units and they skip this) while closes are restated for every later
    event — e.g. BBAS3's 2:1 split of 2024 doubles every earlier yield if left as is."""
    from .sources.brapi import share_events
    evs = share_events(events)
    out = {}
    for i, a in divs.items():
        cum = dates[i - 1] if i > 0 else dates[i]
        f = math.prod(k for d, k in evs if d >= cum)
        out[i] = a / f if f else a
    return out


def series(ticker: str) -> dict:
    """{ticker, kind, currency, dates, close, tr, divs: [[ex date, amount]], sources, notes, name} (cached)."""
    t = ticker.upper()

    def fetch():
        from . import stats_api, totalreturn
        rec = totalreturn.record(t)
        divs, notes = rec["divs"], list(rec["notes"])
        if rec["kind"] == "br" and divs and not rec.get("divs_current_units"):
            try:
                divs = restate_divs(rec["dates"], divs, stats_api.h_events({}, t)["items"])
                notes.append("proventos reexpressos em ações atuais (÷ desdobramentos/grupamentos/bonificações posteriores)")
            except Exception as e:
                notes.append(f"proventos sem ajuste por eventos societários ({e}): retorno total pode estar superestimado")
        _, tr = totalreturn.chain(rec["closes"], divs, rec["splits"])
        cur = rec.get("currency") or ("USD" if rec["kind"] in ("us", "crypto") else "BRL")  # Brent/WTI/ouro: USD
        return {"ticker": t, "kind": rec["kind"], "currency": cur, "name": rec.get("name"), "dates": rec["dates"],
                "close": rec["closes"], "tr": tr, "divs": [[rec["dates"][i], a] for i, a in sorted(divs.items())],
                "sources": rec["sources"], "notes": notes}
    data, _, stale = kvcache.cached(f"quant:series2:{t}", TTL, fetch)
    return data | ({"stale": True} if stale else {})


def carry(obs: dict[str, float]):
    """value_on(iso date): last value on or before the date (None before the first)."""
    ds = sorted(obs)
    return lambda d: obs[ds[i]] if (i := bisect_right(ds, d) - 1) >= 0 else None


def ptax(years: int):
    from . import fx
    obs = {o["date"]: o["value"] for o in fx.series("PTAX", "USD", min(30, max(1, years)))["obs"] if o["value"]}
    if not obs:
        raise LookupError("PTAX indisponível / PTAX unavailable")
    return carry(obs)


def to_brl(s: dict, rate_on) -> dict:
    """USD series in BRL: closes, total-return index and proceeds × that day's PTAX."""
    keep = [(i, r) for i, d in enumerate(s["dates"]) if (r := rate_on(d))]
    rate = {s["dates"][i]: r for i, r in keep}
    return {**s, "currency": "BRL", "dates": [s["dates"][i] for i, _ in keep], "close": [s["close"][i] * r for i, r in keep],
            "tr": [s["tr"][i] * r for i, r in keep], "divs": [[d, a * rate[d]] for d, a in s["divs"] if d in rate],
            "fx": "PTAX"}


def load(tickers: list[str], fx: str = "BRL") -> tuple[dict[str, dict], dict[str, str], list[str]]:
    """Series for many tickers in parallel: ({ticker: series}, {ticker: error}, notes). fx BRL converts USD at PTAX."""
    def one(t):
        try:
            return t, series(t), None
        except Exception as e:
            return t, None, str(e)
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        got = list(pool.map(one, tickers))
    out = {t: s for t, s, _ in got if s}
    errors = {t: e for t, _, e in got if e}
    notes: list[str] = []
    usd = [t for t, s in out.items() if s["currency"] == "USD"]
    if usd and fx == "BRL":
        try:
            first = min(out[t]["dates"][0] for t in usd)
            rate_on = ptax(date.today().year - int(first[:4]) + 1)
            for t in usd:
                out[t] = to_brl(out[t], rate_on)
            notes.append(f"convertidos para BRL pela PTAX de venda (fechamento): {', '.join(usd)}")
        except Exception as e:
            for t in usd:
                errors[t] = f"sem PTAX para converter: {e}"
                out.pop(t, None)
    elif usd:
        notes.append(f"em USD, sem conversão cambial: {', '.join(usd)}")
    stale = [t for t, s in out.items() if s.get("stale")]
    if stale:
        notes.append(f"histórico em cache (fonte indisponível agora): {', '.join(stale)}")
    return out, errors, notes


# ---------------------------------------------------------------- CDI

def cdi_rates(since: str) -> dict[str, float]:
    """{business day: daily CDI rate (decimal)} from BCB SGS 12 (% a.d.), from `since` on."""
    from .sources import bcb
    years = max(1, date.today().year - int(since[:4]) + 1)
    return {o["date"]: o["value"] / 100 for o in bcb.series("12", years)["obs"] if o["value"] is not None and o["date"] >= since[:10]}


def cdi_index(dates: list[str], rates: dict[str, float] | None = None) -> list[float]:
    """CDI accrued to each date, 1.0 on dates[0]: idx(d) = Π (1 + r_s) over SGS days dates[0] ≤ s < d (the rate of a
    business day accrues into the next one, as in PERF)."""
    if not dates:
        return []
    rates = rates if rates is not None else cdi_rates(dates[0])
    ds = sorted(rates)
    out, acc, k = [], 1.0, bisect_left(ds, dates[0])
    for d in dates:
        while k < len(ds) and ds[k] < d:
            acc *= 1 + rates[ds[k]]
            k += 1
        out.append(acc)
    return out


def cdi_annual_mean(since: str, until: str) -> float:
    """Mean daily CDI rate over [since, until] × 252 (arithmetic, the convention of an annualised mean return)."""
    r = [v for d, v in cdi_rates(since).items() if d <= until]
    if not r:
        raise LookupError("CDI (SGS 12) indisponível na janela / CDI (SGS 12) unavailable in the window")
    return sum(r) / len(r) * 252


# ---------------------------------------------------------------- universe and ledger

def universe(n: int = 100) -> list[dict]:
    """Today's liquid B3 stocks (movers.liquid filter), one share class per company (the most traded of each
    four-letter root), top n by traded value. Current listings only: survivorship bias by construction."""
    from . import movers
    rows = sorted(movers.liquid(movers.universe("stock"), "stock"), key=lambda r: -r["traded"])
    seen, out = set(), []
    for r in rows:
        root = r["ticker"][:4]
        if root in seen:
            continue
        seen.add(root)
        out.append(r)
        if len(out) >= n:
            break
    return out


def pit_pool(limit: int = 300) -> list[dict]:
    """Candidate stocks for the point-in-time universe: every stock in today's brapi list (no liquidity floor — a
    name that was liquid years ago may be illiquid now), one share class per company (the most traded today), up to
    `limit` by today's traded value. Delisted names come only from imported COTAHIST (pitshares.cotahist_series)."""
    from . import movers
    rows = [r | {"traded": (r.get("volume") or 0) * (r.get("close") or 0)} for r in movers.universe("stock")
            if r.get("ticker") and not r["ticker"].endswith("F") and r.get("close")]
    rows.sort(key=lambda r: -r["traded"])
    seen, out = set(), []
    for r in rows:
        if r["ticker"][:4] in seen:
            continue
        seen.add(r["ticker"][:4])
        out.append(r)
        if len(out) >= limit:
            break
    return out


def class_tickers(tickers: list[str], book, day: str) -> list[str]:
    """The other listed share classes (ON/PN) of these companies, for class-level market caps: only for companies
    with both classes outstanding in the latest filing, and only tickers in today's brapi list."""
    from . import movers
    listed = {r.get("ticker") for r in movers.universe("stock")}
    out, done = [], set()
    for t in tickers:
        cd = book.cd_of(t)
        if not cd or cd in done:
            continue
        done.add(cd)
        sh = book.shares_asof(cd, day)
        if not sh or not (sh["out_on"] and sh["out_pn"]):
            continue
        valid = book.tickers_of(cd, day)
        kinds = {e["kind"] for e in valid if e["ticker"] in tickers}
        for kind in ("ON", "PN"):
            if kind not in kinds:
                e = next((e for e in valid if e["kind"] == kind and e["ticker"] in listed), None)
                if e:
                    out.append(e["ticker"])
    return out


def ledger_weights() -> dict:
    """Current LEDGER holdings (accounts summed) by market value at the last close; USD at PTAX; cash left out."""
    from . import risk
    holdings, excluded = risk._holdings()
    if not holdings:
        return {"weights": {}, "values": {}, "excluded": excluded, "errors": {}}
    data, errors, _ = load(sorted({h["ticker"] for h in holdings}), "BRL")
    values: dict[str, float] = {}
    for h in holdings:
        s = data.get(h["ticker"])
        if s and s["close"]:
            values[h["ticker"]] = values.get(h["ticker"], 0.0) + h["qty"] * s["close"][-1]
    tot = sum(v for v in values.values() if v > 0)
    return {"weights": {t: v / tot for t, v in values.items() if v > 0} if tot else {}, "values": values,
            "excluded": excluded, "errors": errors}
