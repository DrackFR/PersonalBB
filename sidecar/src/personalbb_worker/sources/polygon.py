"""Polygon.io (renamed Massive in 2025) US stock aggregates and corporate actions; key POLYGON_API_KEY required.

Both api.massive.com (the new name) and api.polygon.io answer the same API (checked 2026-11-09: both return the
same 401 JSON without a key); requests go to BASES[0] and move to the next only on a network failure.
The key travels in an "Authorization: Bearer" header, never in a URL (so it never reaches logs or errors).

Free ("Basic") plan: 5 requests per minute, ~2 years of daily history, end-of-day data. A sliding window keeps
this module under RPM calls a minute: a call that would exceed it raises SourceError at once (with
retry_after) instead of blocking a worker thread, so a caller's fallback (Yahoo) runs immediately. Paid plans
can raise the cap with PERSONALBB_POLYGON_RPM (0 = no cap).

Aggregates are requested with adjusted=false (raw closes, like Tiingo's close); splits and dividends come from
/v3/reference/splits and /v3/reference/dividends. Daily bar timestamps are midnight America/New_York, i.e.
04:00/05:00 UTC of the same calendar day, so the UTC date is the trading date.
"""

import os
import threading
import time
import urllib.parse
from datetime import date, datetime, timedelta, timezone

from .. import config, kvcache
from ..net import SourceError, get_json

SOURCE = "Polygon"
LABEL = "Polygon.io (Massive)"
BASES = ("https://api.massive.com", "https://api.polygon.io")
RPM = int(os.environ.get("PERSONALBB_POLYGON_RPM", "5"))
BLOCK_UP_TO = 2.0  # seconds a call may wait for a free slot before giving up
DAILY_TTL = 6 * 3600
REF_TTL = 24 * 3600
_calls: list[float] = []
_lock = threading.Lock()


def _key() -> str:
    k = config.POLYGON_API_KEY
    if not k:
        raise SourceError(SOURCE, "POLYGON_API_KEY não definido — crie uma chave gratuita em massive.com (Polygon.io) "
                                  "e salve em SOURCES / POLYGON_API_KEY not set — create a free key at massive.com (Polygon.io) and save it in SOURCES")
    return k


def _slot() -> None:
    """Sliding-window rate limit (RPM calls per 60 s)."""
    if RPM <= 0:
        return
    while True:
        with _lock:
            now = time.monotonic()
            while _calls and now - _calls[0] >= 60:
                _calls.pop(0)
            if len(_calls) < RPM:
                _calls.append(now)
                return
            wait = 60 - (now - _calls[0])
        if wait > BLOCK_UP_TO:
            err = SourceError(SOURCE, f"limite do plano gratuito ({RPM} requisições/min) — tente em {wait:.0f} s / free-plan limit ({RPM} requests/min) — try again in {wait:.0f} s")
            err.retry_after = wait
            raise err
        time.sleep(wait)


def _get(path: str, params: dict | None = None):
    """GET BASES[i] + path; path may be a full next_url from a previous page. Raises SourceError with the
    API's own message for {"status": "ERROR"} answers."""
    headers = {"Authorization": f"Bearer {_key()}"}
    last = None
    for base in BASES:
        url = path if path.startswith("http") else f"{base}{path}"
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        _slot()
        try:
            d = get_json(url, SOURCE, headers=headers)
        except SourceError as e:
            if e.status is None and not path.startswith("http"):  # network failure: try the other host
                last = e
                continue
            if e.detail:
                err = SourceError(SOURCE, f"HTTP {e.status}: {e.detail}", e.status)
                err.retry_after = e.retry_after
                raise err from e
            raise
        if isinstance(d, dict) and d.get("status") in ("ERROR", "NOT_AUTHORIZED"):
            raise SourceError(SOURCE, str(d.get("error") or d.get("message") or d["status"])[:300])
        return d
    raise last or SourceError(SOURCE, "sem resposta / no response")


def _paged(path: str, params: dict, max_pages: int = 5) -> list[dict]:
    out, d = [], _get(path, params)
    for _ in range(max_pages):
        out += d.get("results") or []
        nxt = d.get("next_url")
        if not nxt:
            break
        d = _get(nxt)
    return out


def parse_aggs(d: dict) -> list[tuple]:
    """/v2/aggs payload -> [(iso date, o, h, l, c, v)], oldest first."""
    rows = []
    for r in (d or {}).get("results") or []:
        if r.get("c") is None:
            continue
        day = datetime.fromtimestamp(r["t"] / 1000, timezone.utc).date().isoformat()
        rows.append((day, r.get("o"), r.get("h"), r.get("l"), r["c"], r.get("v")))
    return sorted(rows)


def daily(symbol: str, since: date) -> list[tuple]:
    """Unadjusted daily bars (date, o, h, l, c, v) from `since` to today. Free plan: ~2 years back at most
    (older dates are silently cut by Polygon). Cached DAILY_TTL per (symbol, since)."""
    sym = symbol.strip().upper()
    if isinstance(since, datetime):
        since = since.date()

    def fetch():
        out, d = [], _get(f"/v2/aggs/ticker/{urllib.parse.quote(sym, safe='')}/range/1/day/"
                          f"{since.isoformat()}/{date.today().isoformat()}",
                          {"adjusted": "false", "sort": "asc", "limit": 50000})
        for _ in range(5):
            out += parse_aggs(d)
            if not d.get("next_url"):
                break
            d = _get(d["next_url"])
        return sorted(set(out))

    data, _, _ = kvcache.cached(f"polygon:daily:{sym}:{since.isoformat()}", DAILY_TTL, fetch)
    return [tuple(r) for r in data]


def parse_dividends(results: list[dict]) -> list[dict]:
    return sorted(({"ex_date": r.get("ex_dividend_date"), "pay_date": r.get("pay_date") or "",
                    "record_date": r.get("record_date") or "", "declared": r.get("declaration_date") or "",
                    "amount": r.get("cash_amount"), "currency": r.get("currency"), "type": r.get("dividend_type"),
                    "frequency": r.get("frequency")}
                   for r in results if r.get("ex_dividend_date") and r.get("cash_amount") is not None),
                  key=lambda x: x["ex_date"], reverse=True)


def dividends(symbol: str) -> list[dict]:
    """Cash dividends, newest first: {ex_date, pay_date, record_date, declared, amount, currency, type
    (CD regular, SC special, LT/ST capital gains), frequency}."""
    sym = symbol.strip().upper()
    data, _, _ = kvcache.cached(f"polygon:div:{sym}", REF_TTL, lambda: parse_dividends(
        _paged("/v3/reference/dividends", {"ticker": sym, "limit": 1000, "order": "desc", "sort": "ex_dividend_date"})))
    return data


def parse_splits(results: list[dict]) -> list[tuple]:
    """-> [(execution date, factor)] with factor = split_to / split_from (4.0 for a 4-for-1, like Tiingo's)."""
    return sorted((r["execution_date"], float(r["split_to"]) / float(r["split_from"]))
                  for r in results if r.get("execution_date") and r.get("split_from"))


def splits(symbol: str) -> list[tuple]:
    sym = symbol.strip().upper()
    data, _, _ = kvcache.cached(f"polygon:splits:{sym}", REF_TTL, lambda: parse_splits(
        _paged("/v3/reference/splits", {"ticker": sym, "limit": 1000})))
    return [tuple(r) for r in data]


def test() -> str:
    rows = daily("AAPL", date.today() - timedelta(days=10))
    if not rows:
        raise SourceError(SOURCE, "AAPL sem barras nos últimos 10 dias / AAPL has no bars in the last 10 days")
    return f"AAPL {rows[-1][4]} em {rows[-1][0]} · plano gratuito: {RPM} req/min"
