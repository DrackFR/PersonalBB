"""Finnhub (FINNHUB_API_KEY): live US quotes, company profile, key metrics,
analyst recommendation trends and company/market news.

The token is sent in the X-Finnhub-Token header, never in the URL. Free-tier
scope and limits change over time (the blueprint could not verify Finnhub's
terms); every call is cached and failures degrade to the other US sources.
"""

import json
import time
import urllib.parse
from datetime import date, timedelta

from .. import config, store
from ..net import SourceError, get_json, now_iso

SOURCE = "Finnhub"
BASE = "https://finnhub.io/api/v1"


def _get(path: str, params: dict, ttl: float):
    key = config.FINNHUB_API_KEY
    if not key:
        raise SourceError(SOURCE, "FINNHUB_API_KEY não definido — salve sua chave em SOURCES / FINNHUB_API_KEY is not set — save your key in SOURCES")
    url = f"{BASE}{path}?{urllib.parse.urlencode(params)}"
    ck = f"finnhub:{path}:{urllib.parse.urlencode(sorted(params.items()))}"
    cached = store.kv_get(ck)
    if cached:
        c = json.loads(cached)
        if time.time() - c["epoch"] < ttl:
            return c["data"]
    try:
        data = get_json(url, SOURCE, headers={"X-Finnhub-Token": key})
    except SourceError:
        if cached:
            return json.loads(cached)["data"]
        raise
    store.kv_set(ck, json.dumps({"epoch": time.time(), "data": data}))
    return data


def test() -> str:
    q = quote("AAPL")
    return f"AAPL {q['price']} ({q['time'][:16]} UTC)"


def quote(symbol: str) -> dict:
    d = _get("/quote", {"symbol": symbol}, 15)
    if not d or not d.get("t"):
        raise SourceError(SOURCE, f"sem cotação para {symbol} / no quote for {symbol}")
    t = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(d["t"]))
    return {"price": d.get("c"), "change": d.get("d"), "change_pct": d.get("dp"), "open": d.get("o"), "high": d.get("h"),
            "low": d.get("l"), "prev_close": d.get("pc"), "time": t, "date": t[:10], "source": SOURCE, "ingested_at": now_iso()}


def profile(symbol: str) -> dict:
    return _get("/stock/profile2", {"symbol": symbol}, 7 * 86400) or {}


def metrics(symbol: str) -> dict:
    m = (_get("/stock/metric", {"symbol": symbol, "metric": "all"}, 6 * 3600) or {}).get("metric") or {}
    pick = lambda *ks: next((m[k] for k in ks if m.get(k) is not None), None)
    return {
        "pe": pick("peTTM", "peBasicExclExtraTTM", "peNormalizedAnnual"),
        "pb": pick("pbQuarterly", "pbAnnual"),
        "ps": pick("psTTM", "psAnnual"),
        "ev_ebitda": pick("evEbitdaTTM"),
        "beta": pick("beta"),
        "div_yield": pick("dividendYieldIndicatedAnnual", "currentDividendYieldTTM"),
        "roe": pick("roeTTM", "roeRfy"),
        "net_margin": pick("netProfitMarginTTM", "netProfitMarginAnnual"),
        "high52": pick("52WeekHigh"), "low52": pick("52WeekLow"),
        "eps_ttm": pick("epsTTM", "epsBasicExclExtraItemsTTM"),
    }


def recommendations(symbol: str) -> list[dict]:
    return _get("/stock/recommendation", {"symbol": symbol}, 12 * 3600) or []


def company_news(symbol: str, days: int = 30) -> list[dict]:
    to = date.today()
    rows = _get("/company-news", {"symbol": symbol, "from": (to - timedelta(days=days)).isoformat(), "to": to.isoformat()}, 600) or []
    return [_news(r) for r in rows]


def market_news(category: str = "general") -> list[dict]:
    return [_news(r) for r in (_get("/news", {"category": category}, 600) or [])]


def _news(r: dict) -> dict:
    ts = r.get("datetime") or 0
    return {"time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts)), "delivered": time.strftime("%Y-%m-%d", time.gmtime(ts)),
            "headline": r.get("headline"), "source": r.get("source"), "summary": r.get("summary"), "link": r.get("url"),
            "related": r.get("related"), "category": r.get("category")}
