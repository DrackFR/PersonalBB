"""Per-row flags for the W monitor, merged into every /api/monitor row by app._monitor_row.

* ``delayed`` / ``delay_kind`` — the latest bar does not come from a live feed. brapi quotes are delayed
  (and cached 15 min here), B3 COTAHIST and Tiingo are end-of-day files, BCB/FRED/IPEA series are daily.
  Live: the Finnhub quote ("Finnhub (ao vivo)") and crypto exchange candles (Coinbase/Binance, refreshed
  every 2 min). delay_kind: "delayed" | "eod" | "daily" | None (live). A B3 brapi bar stops being "delayed"
  once it is the session's close (kind "close": an earlier session, or fetched 20 min after the B3 close).
* ``as_of`` — when the latest bar was fetched (its ingested_at), so W can say how old a delayed quote is.
* ``xd`` / ``xd_pending`` / ``xd_info`` — the ex-date of a cash distribution (dividend, JCP, rendimento…).
  brapi's ``ex_date`` field is the data-com (lastDatePrior, the last day with rights): the ex-date is the next
  B3 *session* (futures.add_trading_days — B3 does not trade on Dec 24 or on the year's last business day,
  though ANBIMA counts both as business days). Tiingo (US) books divCash on the ex-date itself.
  xd with xd_pending false: the row's latest session is the ex-date, so its change vs the previous close
  includes the payout drop. xd with xd_pending true: today (BRT) is the ex-date but today's first bar does not
  exist yet (pre-open, or an end-of-day file), so the change shown is still the last session's, with rights.
  B3 dividends come from h_prices; when it skipped brapi (a recent COTAHIST import) they are read from the
  brapi quote cache, without a network call.
* ``rvol`` / ``avg_volume20`` — volume of the latest session over the mean volume of the previous 20
  sessions that have a volume from the same source as the latest bar (COTAHIST stores the financial volume
  in R$, brapi and Tiingo count shares, crypto exchanges differ). None with fewer than 5 such sessions or no
  volume today. An intraday bar holds the volume traded so far, so rvol grows through the session.
"""

import json
from datetime import date, datetime, timedelta, timezone

from .futures import add_trading_days  # B3 session calendar (no session on Dec 24 / the year's last business day)

LIVE_MARKERS = ("ao vivo", "Coinbase", "Binance")
RVOL_WINDOW = 20
RVOL_MIN_SESSIONS = 5


def _today_brt() -> date:
    return datetime.now(timezone(timedelta(hours=-3))).date()  # Brasília: UTC-3 all year since 2019


def delay(source: str | None) -> tuple[bool, str | None]:
    """(delayed, kind) for the source of the latest bar."""
    s = source or ""
    if any(m in s for m in LIVE_MARKERS):
        return False, None
    if "COTAHIST" in s or "Tiingo" in s:
        return True, "eod"
    if s.startswith("brapi") or "brapi" in s:
        return True, "delayed"
    if not s:
        return True, None
    return True, "daily"


BRT = timezone(timedelta(hours=-3))
FINAL_MARGIN = timedelta(minutes=20)  # closing call + brapi's ~15 min delay (brapi.quote refetches once after it)


def _us_dst(d: date) -> bool:
    """US daylight time: second Sunday of March to first Sunday of November."""
    start = date(d.year, 3, 8) + timedelta(days=(6 - date(d.year, 3, 8).weekday()) % 7)
    end = date(d.year, 11, 1) + timedelta(days=(6 - date(d.year, 11, 1).weekday()) % 7)
    return start <= d < end


def b3_close(d: date) -> datetime:
    """End of B3's regular equity session (BRT): 17:00 while the US is on daylight time, 18:00 otherwise."""
    return datetime(d.year, d.month, d.day, 17 if _us_dst(d) else 18, tzinfo=BRT)


def closing_refresh_due(fetched_epoch: float, now: datetime | None = None) -> bool:
    """A quote cached before today's close + FINAL_MARGIN while it is already past that: fetch once more so the
    closing price (and the end of the "d" flag) does not wait for the cache to expire."""
    now = now or datetime.now(BRT)
    today = now.astimezone(BRT).date()
    from .futures import is_trading_day
    if not is_trading_day(today):
        return False
    final_at = b3_close(today) + FINAL_MARGIN
    return now >= final_at and datetime.fromtimestamp(fetched_epoch, timezone.utc) < final_at


def final_close(last: dict, now: datetime | None = None) -> bool:
    """A delayed brapi bar that is already the session's closing price: an earlier session's bar, or today's bar
    fetched after the close plus FINAL_MARGIN (a brapi quote fetched at 17:10 still shows ~16:55)."""
    try:
        d = date.fromisoformat((last.get("date") or "")[:10])
    except ValueError:
        return False
    now = now or datetime.now(BRT)
    if d < now.astimezone(BRT).date():
        return True
    try:
        fetched = datetime.fromisoformat(last.get("ingested_at") or "")
    except ValueError:
        return False
    if fetched.tzinfo is None:
        fetched = fetched.replace(tzinfo=timezone.utc)
    return fetched >= b3_close(d) + FINAL_MARGIN


def ex_date(div: dict, market: str | None) -> date | None:
    """Ex-date of one cash distribution (see module doc for the data-com convention)."""
    raw = (div.get("ex_date") or "")[:10]
    if not raw or not div.get("rate"):
        return None
    try:
        d = date.fromisoformat(raw)
    except ValueError:
        return None
    return d if market == "US" else add_trading_days(d, 1)


def xd(dividends: list[dict], market: str | None, last_date: str, today: date | None = None) -> dict | None:
    """The distribution(s) going ex on the row's latest session, else (pending) today's before its first bar."""
    today = today or _today_brt()
    try:
        last = date.fromisoformat(last_date[:10])
    except (TypeError, ValueError):
        return None
    dated = [(ex_date(div, market), div) for div in dividends or []]
    hits = [div for ex, div in dated if ex and ex == last]
    pending = False
    if not hits and last < today:
        hits = [div for ex, div in dated if ex and ex == today]
        pending = bool(hits)
    if not hits:
        return None
    first = hits[0]
    return {"ex_date": ex_date(first, market).isoformat(), "data_com": (first.get("ex_date") or "")[:10],
            "label": " + ".join(sorted({(h.get("label") or "").strip() or "?" for h in hits})),
            "rate": round(sum(h.get("rate") or 0 for h in hits), 8), "pay_date": first.get("pay_date") or None,
            "pending": pending}


def rvol(bars: list[dict]) -> tuple[float | None, float | None]:
    """(relative volume, mean volume of the previous RVOL_WINDOW sessions from the latest bar's source)."""
    if not bars:
        return None, None
    src = bars[-1].get("source")
    last = bars[-1].get("volume")
    prev = [b["volume"] for b in bars[-RVOL_WINDOW - 1:-1] if b.get("volume") and b.get("source") == src]
    if len(prev) < RVOL_MIN_SESSIONS:
        return None, None
    avg = sum(prev) / len(prev)
    if not last or not avg:
        return None, avg
    return round(last / avg, 4), round(avg, 2)


def cached_brapi_dividends(ticker: str) -> list[dict]:
    """Cash distributions of the newest brapi quote in the kv cache (any age; no network call). Keys follow
    sources/brapi.quote: brapi:<ticker>:<range>:v3 — 'max' with a token, DEFAULT_RANGE without."""
    from . import store
    from .sources import brapi
    best = None
    for rng in ("max", brapi.DEFAULT_RANGE):
        try:
            c = json.loads(store.kv_get(f"brapi:{ticker}:{rng}:v3") or "null")
            if c and (best is None or c["epoch"] > best["epoch"]):
                best = c
        except (ValueError, KeyError, TypeError):
            continue
    return list(((best or {}).get("data") or {}).get("dividends") or [])


def extra(d: dict, bars: list[dict]) -> dict:
    """Extra fields merged into one /api/monitor row (d = h_prices payload, bars = bars with a close)."""
    if not bars:
        return {}
    last = bars[-1]
    delayed, kind = delay(last.get("source"))
    sec = d.get("security") or {}
    if kind == "delayed" and sec.get("mic") == "BVMF" and final_close(last):
        delayed, kind = False, "close"  # the session is over: the price is the close, not a delayed quote
    divs = d.get("dividends") or []
    if not divs and sec.get("mic") == "BVMF" and not sec.get("market") and sec.get("ticker"):
        divs = cached_brapi_dividends(sec["ticker"])  # h_prices skips brapi while a COTAHIST import is recent
    info = xd(divs, sec.get("market"), last.get("date") or "")
    rv, avg = rvol(bars)
    return {"delayed": delayed, "delay_kind": kind, "as_of": last.get("ingested_at"),
            "xd": info is not None, "xd_pending": bool(info and info["pending"]), "xd_info": info,
            "rvol": rv, "avg_volume20": avg}
