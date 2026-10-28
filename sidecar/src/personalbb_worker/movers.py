"""MOST: market movers — top gainers, losers and most traded on B3 (stocks, FIIs, BDRs) and in crypto.

B3 comes from brapi's ranked list (/api/quote/list: ~780 stocks in pages of 100 with the day's % change,
volume, market cap, sector), fetched in full and cached for three minutes. Rankings are taken only among
liquid names — fractional lots ("…F" tickers) are dropped and a minimum traded value and market cap
apply — otherwise a 3-share trade in an illiquid stock tops the list. Crypto comes from CoinGecko's top
100 by market cap. Delayed data (brapi ~15 min); the payload says so.
"""

import json
import time
import urllib.parse

from . import config, store
from .net import get_json, now_iso

TTL = 180
TYPES = {"stock", "fund", "bdr"}
# Liquidity floor for the rankings (R$): traded value of the day and market cap.
MIN_TRADED = {"stock": 5e6, "fund": 1e6, "bdr": 5e5}
MIN_MCAP = {"stock": 3e8, "fund": 0, "bdr": 0}  # brapi has no market cap for funds (FII/ETF)


def universe(kind: str = "stock") -> list[dict]:
    """Every listed B3 security of a type with the day's numbers (cached TTL seconds)."""
    if kind not in TYPES:
        raise ValueError(f"type ∈ {sorted(TYPES)}")
    key = f"movers:list:{kind}"
    cached = json.loads(store.kv_get(key) or "null")
    if cached and time.time() - cached["epoch"] < TTL:
        return cached["rows"]
    rows, page = [], 1
    while True:
        q = {"type": kind, "limit": "100", "page": str(page), "sortBy": "volume", "sortOrder": "desc"}
        if config.BRAPI_TOKEN:
            q["token"] = config.BRAPI_TOKEN
        d = get_json(f"https://brapi.dev/api/quote/list?{urllib.parse.urlencode(q)}", "brapi")
        for s in d.get("stocks") or []:
            rows.append({"ticker": s.get("stock"), "name": s.get("name"), "close": s.get("close"),
                         "change_pct": (s["change"] / 100) if s.get("change") is not None else None,
                         "volume": s.get("volume"), "market_cap": s.get("market_cap"),
                         "sector": s.get("sector"), "subsector": s.get("subsector"), "type": s.get("type") or kind})
        if not d.get("hasNextPage") or page >= 20:
            break
        page += 1
    store.kv_set(key, json.dumps({"epoch": time.time(), "at": now_iso(), "rows": rows}))
    return rows


def liquid(rows: list[dict], kind: str) -> list[dict]:
    out = []
    for r in rows:
        t = r.get("ticker") or ""
        if not t or t.endswith("F") or r.get("close") is None or r.get("change_pct") is None:
            continue  # fractional lot or no trade today
        traded = (r.get("volume") or 0) * r["close"]
        if traded < MIN_TRADED[kind] or (r.get("market_cap") or 0) < MIN_MCAP[kind]:
            continue
        out.append({**r, "traded": traded})
    return out


def rank(rows: list[dict], n: int = 25) -> dict:
    return {
        "gainers": sorted((r for r in rows if r["change_pct"] > 0), key=lambda r: -r["change_pct"])[:n],
        "losers": sorted((r for r in rows if r["change_pct"] < 0), key=lambda r: r["change_pct"])[:n],
        "active": sorted(rows, key=lambda r: -r["traded"])[:n],
    }


def h_movers(q):
    market = (q.get("market") or "B3").upper()
    n = max(5, min(int(q.get("n") or 25), 100))
    if market == "CRYPTO":
        from .sources import coingecko
        coins = coingecko.markets("usd", 100)
        rows = [{"ticker": f"{c['symbol']}-USD.CRYPTO", "name": c["name"], "close": c["price"], "change_pct": c["r24h"],
                 "volume": None, "traded": c["volume"], "market_cap": c["mcap"], "sector": None, "type": "crypto"}
                for c in coins if c.get("r24h") is not None and c.get("price")]
        return {"market": market, "currency": "USD", "source": "CoinGecko (top 100 por valor de mercado, variação 24 h)",
                "universe": len(rows), **rank(rows, n)}
    kind = (q.get("type") or "stock").lower()
    rows = universe(kind)
    pool = liquid(rows, kind)
    if (q.get("universe") or "").upper() == "IBOV":
        try:
            from . import members  # Ibovespa theoretical portfolio (members.py), when available
            ibov = set(members.weights("IBOV"))
            pool = [r for r in pool if r["ticker"] in ibov] if ibov else pool
        except Exception:
            pass
    cached = json.loads(store.kv_get(f"movers:list:{kind}") or "null") or {}
    return {"market": "B3", "type": kind, "currency": "BRL", "source": "brapi (ranking da B3, atraso ~15 min)",
            "as_of": cached.get("at"), "universe": len(pool), "listed": len(rows),
            "filter": {"min_traded": MIN_TRADED[kind], "min_mcap": MIN_MCAP[kind]}, **rank(pool, n)}


ROUTES_GET = [(r"^/api/movers$", h_movers)]
