"""Quote fields of a W row beyond last and change, merged into every /api/monitor row by app._monitor_row.

* ``open`` / ``high`` / ``low`` — of the row's latest session; None for single-value series (PTAX, EIA spot, SGS),
  whose bars carry open = high = low = close.
* ``prev`` — the previous session's close (what the day's change is measured against).
* ``high52`` / ``low52`` — highest high and lowest low of the last 365 days, from the bars when they reach that far
  back (within WEEK_MARGIN); with a shorter history, brapi's own 52-week range from its cached quote (B3 without a
  token keeps ~3 months of bars). None when neither covers the year: a 3-month range is never called 52 weeks.
* ``time`` — UTC ISO time of the quote when the source gives one for the latest bar's day: brapi's
  regularMarketTime (B3 and the Ibovespa), or the fetch time of a live feed (Finnhub, crypto exchanges). None
  otherwise: W then shows the session's date, as the terminal does for a closed market.
"""

from datetime import date, timedelta

from . import monitorflags

YEAR = timedelta(days=365)
WEEK_MARGIN = timedelta(days=10)


def range52(bars: list[dict], last_date: str, cached: dict | None = None) -> tuple[float | None, float | None]:
    """(high, low) of the 365 days that end on last_date, or the cached quote's when the bars start later than that."""
    try:
        start = date.fromisoformat(last_date[:10]) - YEAR
        first = date.fromisoformat(bars[0]["date"][:10])
    except (ValueError, IndexError, TypeError):
        return None, None
    if first > start + WEEK_MARGIN:
        hi, lo = (cached or {}).get("high52"), (cached or {}).get("low52")
        ok = isinstance(hi, (int, float)) and isinstance(lo, (int, float)) and 0 < lo <= hi
        return (float(hi), float(lo)) if ok else (None, None)
    span = [b for b in bars if b["date"] > start.isoformat()]
    if not span:
        return None, None
    return (max(b.get("high") or b["close"] for b in span), min(b.get("low") or b["close"] for b in span))


def quote_time(sec_id: str, native: bool, last: dict) -> str | None:
    """When the latest price was quoted (see the module doc). ``native`` = a B3 ticker (no market route)."""
    src = last.get("source") or ""
    if any(m in src for m in monitorflags.LIVE_MARKERS):
        return last.get("ingested_at")
    sym = "^BVSP" if sec_id == "IBOV.IDX" else sec_id if native else None
    if sym and "brapi" in src:
        from . import quotes  # lazy: quotes imports the app lazily too
        return quotes._brapi_time(sym, last.get("date") or "")
    return None


def extra(d: dict, bars: list[dict]) -> dict:
    """Extra fields of one /api/monitor row (d = h_prices payload, bars = bars with a close)."""
    if not bars:
        return {}
    from . import quotes
    from .sources import brapi
    last, prev = bars[-1], bars[-2] if len(bars) > 1 else None
    sec = d.get("security") or {}
    tk = sec.get("ticker") or ""
    native = sec.get("mic") == "BVMF" and not sec.get("market")
    ranged = not quotes._single_value(last)
    hit = brapi.cached_quote(tk) if native and tk else None
    hi, lo = range52(bars, last.get("date") or "", hit[0] if hit else None)
    return {"open": last.get("open") if ranged else None, "high": last.get("high") if ranged else None,
            "low": last.get("low") if ranged else None, "prev": prev["close"] if prev else None,
            "high52": hi, "low52": lo, "time": quote_time(tk, native, last)}
