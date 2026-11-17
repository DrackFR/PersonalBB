"""Kalshi: the keyless public market-data endpoints of the trade API (read only — no account, no orders).

Base https://api.elections.kalshi.com/trade-api/v2 (serves every Kalshi category, not only elections). Endpoints used,
each checked with one live call on 2026-11-09:
  GET /series?category=           → {"series": [{"ticker", "title", "category", "frequency", "tags", …}]} (all ~16k
                                     series when no category: ~20 MB, so only a trimmed copy is kept, for a day)
  GET /events?series_ticker=&status=open&with_nested_markets=true&limit=
                                  → {"events": [{"event_ticker", "series_ticker", "title", "sub_title", "category",
                                     "mutually_exclusive", "strike_date"?, "markets": [market]}], "cursor"}
  GET /events/{event_ticker}?with_nested_markets=true → {"event": {…, "markets": [market]}, "markets": [market]}
  GET /series/{s}/markets/{ticker}/candlesticks?start_ts=&end_ts=&period_interval=1|60|1440
                                  → {"candlesticks": [{"end_period_ts", "price": {"close_dollars"?, "previous_dollars"},
                                     "yes_bid": {"close_dollars"}, "yes_ask": {"close_dollars"}, "volume_fp",
                                     "open_interest_fp"}]} (no "close_dollars" in a period without trades)
  GET /markets/{ticker}/orderbook?depth= → {"orderbook_fp": {"yes_dollars": [[price, size]], "no_dollars": [...]}}
                                     (bids only, ascending: a NO bid at p is a YES ask at 1 − p)
A market: {"ticker", "yes_sub_title", "title", "status": "active"|…, "strike_type": "greater"|"less"|"between"|
"custom"…, "floor_strike", "cap_strike", "yes_bid_dollars", "yes_ask_dollars", "last_price_dollars",
"previous_price_dollars" (last price a day ago), "volume_fp", "volume_24h_fp", "open_interest_fp" (contracts of US$1
notional), "close_time", "rules_primary", "rules_secondary"}. Numbers come as strings. The public read limit is 20
requests/s on the basic tier. Trading on Kalshi is for US residents; market data answers anywhere.
"""

import math
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from .. import kvcache
from ..net import SourceError, get_json

BASE = "https://api.elections.kalshi.com/trade-api/v2"
SOURCE = "Kalshi"
SITE = "https://kalshi.com/markets/"
EVENTS_TTL = 120
EVENT_TTL = 60
CATALOG_TTL = 24 * 3600
HIST_TTL = 300
BOOK_TTL = 60
WORKERS = 4


def _f(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _q(params: dict) -> str:
    return urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})


def _get(path: str, **params):
    d = get_json(f"{BASE}{path}{'?' + _q(params) if params else ''}", SOURCE, timeout=30)
    if not isinstance(d, dict):
        raise SourceError(SOURCE, "resposta em formato inesperado / response in an unexpected format")
    return d


def _price(bid: float | None, ask: float | None, last: float | None) -> float | None:
    """The displayed probability: the bid/ask midpoint while the spread is at most 10 cents, else the last trade
    (the rule Polymarket uses on its own site, applied to both venues)."""
    if bid is not None and ask is not None and 0 < ask and ask - bid <= 0.10:
        return round((bid + ask) / 2, 4)
    if last is not None and last > 0:
        return last
    if bid is not None and ask is not None and ask > 0:
        return round((bid + ask) / 2, 4)
    return None


def market(m: dict) -> dict:
    """One Kalshi market → an outcome of the unified model (probabilities 0–1, contracts of US$1)."""
    bid, ask, last = _f(m.get("yes_bid_dollars")), _f(m.get("yes_ask_dollars")), _f(m.get("last_price_dollars"))
    prev = _f(m.get("previous_price_dollars"))
    if ask is not None and ask <= 0:
        ask = None  # no YES offers
    return {"id": m.get("ticker"), "name": m.get("yes_sub_title") or m.get("subtitle") or m.get("title") or m.get("ticker"),
            "question": m.get("title"), "price": _price(bid, ask, last), "bid": bid, "ask": ask, "last": last,
            "change24": round(last - prev, 4) if last is not None and prev else None,
            "volume": _f(m.get("volume_fp")), "volume24": _f(m.get("volume_24h_fp")), "open_interest": _f(m.get("open_interest_fp")),
            "close_time": m.get("close_time"), "status": m.get("status"), "strike_type": m.get("strike_type"),
            "floor": _f(m.get("floor_strike")), "cap": _f(m.get("cap_strike")),
            "rules": "\n\n".join(x for x in (m.get("rules_primary"), m.get("rules_secondary")) if x) or None}


def _kind(e: dict, outs: list[dict]) -> str:
    if len(outs) <= 1:
        return "binary"
    if e.get("mutually_exclusive"):
        return "exclusive"
    return "ladder" if all(o.get("strike_type") in ("greater", "less", "greater_or_equal", "less_or_equal") for o in outs) else "set"


def event(e: dict, markets: list | None = None) -> dict:
    """A Kalshi event (with its markets) → the unified row: venue, id, question, outcomes, totals, close time, url."""
    ms = [m for m in (markets if markets is not None else e.get("markets") or []) if isinstance(m, dict)]
    outs = [market(m) for m in ms if (m.get("status") or "active") == "active"]
    series = e.get("series_ticker") or (e.get("event_ticker") or "").split("-")[0]
    closes = sorted(o["close_time"] for o in outs if o.get("close_time"))
    tot = lambda k: round(sum(o[k] for o in outs if o.get(k) is not None), 2) if any(o.get(k) is not None for o in outs) else None  # noqa: E731
    return {"venue": "kalshi", "id": e.get("event_ticker"), "series": series, "event": e.get("sub_title") or None,
            "question": e.get("title") or e.get("event_ticker"), "category": e.get("category"), "kind": _kind(e, outs),
            "outcomes": outs, "volume": tot("volume"), "volume24": tot("volume24"), "liquidity": None,
            "open_interest": tot("open_interest"), "volume_unit": "contracts",
            "close_time": closes[0] if closes else None, "strike_date": e.get("strike_date"),
            "url": f"{SITE}{series.lower()}" if series else None,
            "sources": [s.get("name") for s in e.get("settlement_sources") or [] if isinstance(s, dict) and s.get("name")]}


def series_events(series: str) -> tuple[list[dict], str, bool]:
    """Open events of one series, unified (cached EVENTS_TTL)."""
    def fetch():
        d = _get("/events", series_ticker=series, status="open", with_nested_markets="true", limit=50)
        return [event(e) for e in d.get("events") or [] if isinstance(e, dict)]
    return kvcache.cached(f"pred:k:ev:{series}", EVENTS_TTL, fetch)


def many_series(series: list[str]) -> tuple[list[dict], dict, str | None, bool]:
    """Open events of several series (a few at a time): (rows, {series: error}, oldest ingested_at, any stale)."""
    rows, errors, ats, stale = [], {}, [], False

    def one(s):
        try:
            return s, series_events(s), None
        except SourceError as e:
            return s, None, str(e)
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for s, hit, err in ex.map(one, series):
            if err:
                errors[s] = err
                continue
            data, at, st = hit
            rows.extend(data)
            ats.append(at)
            stale = stale or st
    return rows, errors, min(ats) if ats else None, stale


def get_event(ticker: str) -> tuple[dict, str, bool]:
    def fetch():
        d = _get(f"/events/{urllib.parse.quote(ticker)}", with_nested_markets="true")
        e = d.get("event") or {}
        if not e:
            raise LookupError(f"{ticker}: evento não encontrado na Kalshi / {ticker}: event not found on Kalshi")
        return event(e, e.get("markets") or d.get("markets") or [])
    return kvcache.cached(f"pred:k:event:{ticker}", EVENT_TTL, fetch)


def catalog() -> tuple[list[list], str, bool]:
    """[[ticker, title, category, frequency]] of every Kalshi series (trimmed; cached a day)."""
    def fetch():
        d = get_json(f"{BASE}/series", SOURCE, timeout=90)
        return [[s.get("ticker"), s.get("title") or "", s.get("category") or "", s.get("frequency") or ""]
                for s in (d or {}).get("series") or [] if isinstance(s, dict) and s.get("ticker")]
    return kvcache.cached("pred:k:catalog", CATALOG_TTL, fetch)


PERIOD = {"1D": (1, 86400), "1W": (60, 7 * 86400), "1M": (60, 30 * 86400), "3M": (1440, 92 * 86400), "MAX": (1440, 4 * 365 * 86400)}


def history(series: str, ticker: str, rng: str = "1M") -> tuple[list[list], str, bool]:
    """[[unix s, probability]]: candle close (last trade of the period), else the bid/ask midpoint of the period."""
    interval, span = PERIOD.get(rng, PERIOD["1M"])

    def fetch():
        now = int(time.time())
        start = now - span
        # Kalshi refuses windows over 5000 candles: hourly at most ~200 days, daily years
        d = _get(f"/series/{urllib.parse.quote(series)}/markets/{urllib.parse.quote(ticker)}/candlesticks",
                 start_ts=start, end_ts=now, period_interval=interval)
        out = []
        for c in d.get("candlesticks") or []:
            if not isinstance(c, dict) or not c.get("end_period_ts"):
                continue
            p = _f((c.get("price") or {}).get("close_dollars"))
            if p is None:
                b, a = _f((c.get("yes_bid") or {}).get("close_dollars")), _f((c.get("yes_ask") or {}).get("close_dollars"))
                p = round((b + a) / 2, 4) if b is not None and a is not None and a > 0 else None
            if p is not None:
                out.append([int(c["end_period_ts"]), p])
        out.sort()
        return out
    return kvcache.cached(f"pred:k:hist:{ticker}:{rng}", HIST_TTL, fetch)


def book(ticker: str, depth: int = 12) -> tuple[dict, str, bool]:
    """{"bids": [[price, size]] best first, "asks": [[price, size]] best first} for YES (asks from the NO bids)."""
    def fetch():
        d = _get(f"/markets/{urllib.parse.quote(ticker)}/orderbook", depth=depth)
        ob = d.get("orderbook_fp") or d.get("orderbook") or {}
        rows = lambda k: [(_f(p), _f(s)) for p, s in (ob.get(k) or []) if _f(p) is not None and _f(s)]  # noqa: E731
        bids = sorted(rows("yes_dollars"), key=lambda x: -x[0])
        asks = sorted(((round(1 - p, 4), s) for p, s in rows("no_dollars")), key=lambda x: x[0])
        return {"bids": [list(x) for x in bids[:depth]], "asks": [list(x) for x in asks[:depth]], "unit": "contracts"}
    return kvcache.cached(f"pred:k:book:{ticker}", BOOK_TTL, fetch)
