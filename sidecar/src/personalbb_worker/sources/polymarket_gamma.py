"""Polymarket prediction markets: the keyless public Gamma API (listing, search, events) and the CLOB's public read
endpoints (price history, order book). Read only — no wallet, no orders. Not Polymarket Perps (sources/pmperps.py).

Endpoints (each checked with one live call on 2026-11-09):
  Gamma https://gamma-api.polymarket.com
    GET /events?closed=false&active=true&tag_slug=&order=volume24hr&ascending=false&limit=
        → [event]; an event: {"id", "slug", "title", "description", "endDate", "negRisk", "volume", "volume24hr",
          "liquidity", "openInterest", "restricted", "tags": [{"slug", "label"}], "markets": [market]}
    GET /events/{id} → event
    GET /public-search?q=&events_status=active&limit_per_type= → {"events": [event], "pagination": {…}}
    A market: {"id", "question", "groupItemTitle", "outcomes": '["Yes","No"]', "outcomePrices": '["0.18","0.82"]',
      "clobTokenIds": '["<yes token>","<no token>"]', "bestBid", "bestAsk", "lastTradePrice", "oneDayPriceChange",
      "volumeNum", "volume24hr", "liquidityNum", "endDate", "active", "closed", "description"} — the three list fields
      are JSON inside strings; outcomePrices is the midpoint (last trade when the spread is over 10 cents).
  CLOB https://clob.polymarket.com
    GET /prices-history?market=<token>&interval=1d|1w|1m|max&fidelity=<minutes> → {"history": [{"t", "p"}]}
    GET /book?token_id=<token> → {"bids": [{"price", "size"}] (ascending), "asks": [...] (descending)}
Prices are US$ per share paying US$1 = the market's implied probability. Volume and liquidity are in US$ (USDC).
Trading is closed to some jurisdictions (events flagged "restricted"); the read API answers without an account.
"""

import json
import math
import time
import urllib.parse

from .. import kvcache
from ..net import SourceError, get_json

GAMMA = "https://gamma-api.polymarket.com"
CLOB = "https://clob.polymarket.com"
SOURCE = "Polymarket"
SITE = "https://polymarket.com/event/"
LIST_TTL = 120
EVENT_TTL = 60
HIST_TTL = 300
BOOK_TTL = 60
# range → (interval, fidelity in minutes)
RANGES = {"1D": ("1d", 5), "1W": ("1w", 60), "1M": ("1m", 240), "3M": ("max", 1440), "MAX": ("max", 1440)}


def _f(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _jl(x) -> list:
    """Gamma's list-in-a-string fields ('["Yes", "No"]')."""
    if isinstance(x, list):
        return x
    try:
        v = json.loads(x) if isinstance(x, str) else []
    except ValueError:
        return []
    return v if isinstance(v, list) else []


def _get(url: str):
    return get_json(url, SOURCE, timeout=30)


def _outcomes(m: dict, single: bool) -> list[dict]:
    """A Gamma market → outcomes. A Yes/No market is one outcome (its YES token) named after the market; a market with
    named outcomes ("Lakers" / "Celtics") gives one outcome per name."""
    names, prices, tokens = _jl(m.get("outcomes")), _jl(m.get("outcomePrices")), _jl(m.get("clobTokenIds"))
    vol, vol24, liq = _f(m.get("volumeNum") or m.get("volume")), _f(m.get("volume24hr")), _f(m.get("liquidityNum") or m.get("liquidity"))
    rules = m.get("description") or None
    base = {"volume": vol, "volume24": vol24, "liquidity": liq, "close_time": m.get("endDate"), "status": "active",
            "question": m.get("question"), "rules": rules, "open_interest": None}
    if [str(n).lower() for n in names] == ["yes", "no"] or not names:
        p = _f(prices[0]) if prices else None
        if p is None:
            return []
        bid, ask = _f(m.get("bestBid")), _f(m.get("bestAsk"))
        return [{**base, "id": str(m.get("id")), "token": str(tokens[0]) if tokens else None,
                 "name": "Yes" if single else (m.get("groupItemTitle") or m.get("question") or "Yes"),
                 "price": p, "bid": bid if bid else None, "ask": ask if ask and ask < 1 else None,
                 "last": _f(m.get("lastTradePrice")), "change24": _f(m.get("oneDayPriceChange"))}]
    out = []
    for i, n in enumerate(names):
        p = _f(prices[i]) if i < len(prices) else None
        if p is None:
            continue
        out.append({**base, "id": f"{m.get('id')}:{i}", "token": str(tokens[i]) if i < len(tokens) else None,
                    "name": str(n), "price": p, "bid": None, "ask": None, "last": None,
                    "change24": (_f(m.get("oneDayPriceChange")) if i == 0 else None)})
    return out


def event(e: dict) -> dict:
    """A Gamma event → the unified row (venue, id, question, outcomes, totals, close time, url)."""
    ms = [m for m in e.get("markets") or [] if isinstance(m, dict) and not m.get("closed") and m.get("active", True) is not False]
    single = len(ms) == 1 and [str(n).lower() for n in _jl(ms[0].get("outcomes"))] in (["yes", "no"], [])
    outs = [o for m in ms for o in _outcomes(m, single)]
    named = len(ms) == 1 and not single
    kind = "binary" if single else "exclusive" if (e.get("negRisk") or named) else "set"
    closes = sorted(o["close_time"] for o in outs if o.get("close_time"))
    tags = [t for t in e.get("tags") or [] if isinstance(t, dict)]
    desc = e.get("description") or (ms[0].get("description") if ms else None)
    for o in outs:
        if o.get("rules") == desc:
            o["rules"] = None  # the event's text covers it
    return {"venue": "polymarket", "id": str(e.get("id")), "slug": e.get("slug"), "series": e.get("seriesSlug"),
            "event": None, "question": e.get("title") or (ms[0].get("question") if ms else ""), "kind": kind,
            "category": next((t.get("label") for t in tags if t.get("slug") not in ("recurring", "featured", "hide-from-new")), None),
            "tags": [t.get("slug") for t in tags if t.get("slug")], "outcomes": outs,
            "volume": _f(e.get("volume")), "volume24": _f(e.get("volume24hr")), "liquidity": _f(e.get("liquidity")),
            "open_interest": _f(e.get("openInterest")), "volume_unit": "USD",
            "close_time": closes[0] if closes else e.get("endDate"), "strike_date": None,
            "url": f"{SITE}{e.get('slug')}" if e.get("slug") else None, "restricted": bool(e.get("restricted")),
            "rules": desc, "sources": [e["resolutionSource"]] if e.get("resolutionSource") else []}


def _events(rows) -> list[dict]:
    if not isinstance(rows, list):
        raise SourceError(SOURCE, "resposta em formato inesperado / response in unexpected format")
    return [x for x in (event(e) for e in rows if isinstance(e, dict)) if x["outcomes"]]


def top_events(tag: str | None = None, limit: int = 60) -> tuple[list[dict], str, bool]:
    """Open events by 24 h volume, optionally of one tag slug (fed-rates, inflation, brazil, politics, crypto…)."""
    def fetch():
        q = {"closed": "false", "active": "true", "archived": "false", "order": "volume24hr", "ascending": "false", "limit": limit}
        if tag:
            q["tag_slug"] = tag
        return _events(_get(f"{GAMMA}/events?{urllib.parse.urlencode(q)}"))
    return kvcache.cached(f"pred:p:top:{tag or '-'}:{limit}", LIST_TTL, fetch)


def search(text: str, limit: int = 30) -> tuple[list[dict], str, bool]:
    """Open events matching words (Polymarket's own search)."""
    def fetch():
        q = {"q": text, "events_status": "active", "limit_per_type": limit, "search_tags": "false", "search_profiles": "false"}
        d = _get(f"{GAMMA}/public-search?{urllib.parse.urlencode(q)}")
        return _events((d or {}).get("events") or [] if isinstance(d, dict) else None)
    return kvcache.cached(f"pred:p:search:{text.lower()}:{limit}", LIST_TTL, fetch)


def get_event(eid: str) -> tuple[dict, str, bool]:
    def fetch():
        d = _get(f"{GAMMA}/events/{urllib.parse.quote(eid)}")
        if not isinstance(d, dict) or not d.get("id"):
            raise LookupError(f"{eid}: evento não encontrado na Polymarket / {eid}: event not found on Polymarket")
        return event(d)
    return kvcache.cached(f"pred:p:event:{eid}", EVENT_TTL, fetch)


def history(token: str, rng: str = "1M") -> tuple[list[list], str, bool]:
    """[[unix s, probability]] of one outcome token (CLOB prices-history)."""
    interval, fidelity = RANGES.get(rng, RANGES["1M"])

    def fetch():
        d = _get(f"{CLOB}/prices-history?{urllib.parse.urlencode({'market': token, 'interval': interval, 'fidelity': fidelity})}")
        pts = [[int(x["t"]), _f(x.get("p"))] for x in (d or {}).get("history") or [] if isinstance(x, dict) and x.get("t")]
        pts = sorted(p for p in pts if p[1] is not None)
        if rng == "3M":
            cut = time.time() - 92 * 86400
            pts = [p for p in pts if p[0] >= cut]
        return pts
    return kvcache.cached(f"pred:p:hist:{token}:{rng}", HIST_TTL, fetch)


def book(token: str, depth: int = 12) -> tuple[dict, str, bool]:
    """{"bids": [[price, size]] best first, "asks": [[price, size]] best first} of one outcome token."""
    def fetch():
        d = _get(f"{CLOB}/book?{urllib.parse.urlencode({'token_id': token})}")
        if not isinstance(d, dict):
            raise SourceError(SOURCE, "livro em formato inesperado / book in unexpected format")
        side = lambda k: [(_f(x.get("price")), _f(x.get("size"))) for x in d.get(k) or [] if isinstance(x, dict)]  # noqa: E731
        bids = sorted((x for x in side("bids") if x[0] is not None and x[1]), key=lambda x: -x[0])
        asks = sorted((x for x in side("asks") if x[0] is not None and x[1]), key=lambda x: x[0])
        return {"bids": [list(x) for x in bids[:depth]], "asks": [list(x) for x in asks[:depth]], "unit": "shares"}
    return kvcache.cached(f"pred:p:book:{token}", BOOK_TTL, fetch)
