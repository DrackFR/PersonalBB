"""MOST: market movers — top gainers, losers and most traded on B3 (stocks, FIIs, BDRs) and in crypto.

B3 comes from brapi's ranked list (/api/v2/tickers with a token, else /api/quote/list: ~780 stocks in pages of 100 with the day's % change,
volume, market cap, sector), fetched in full and cached for three minutes. Rankings are taken only among
liquid names — fractional lots ("…F" tickers) are dropped and a minimum traded value and market cap
apply — otherwise a 3-share trade in an illiquid stock tops the list. Crypto comes from CoinGecko's top
100 by market cap. Delayed data (brapi ~15 min); the payload says so.

The other markets (US, UK, Germany… and the members of a WEI index) come from one TradingView scanner call per market:
primary listings above a market cap and a traded value floor, both in US$; prices stay in the listing currency.
"""

import json
import time
import urllib.parse

from . import config, store
from .net import SourceError, get_json, now_iso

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
    from . import brapifirst
    # brapi v2 /api/v2/tickers first (same rows and sort as /api/quote/list, v2 field names), v1 when it fails; without
    # a token v1 only, as before (brapifirst.brapi_ready)
    rows = brapifirst.prefer(lambda: {"rows": _pages(kind, "v2")}, lambda: {"rows": _pages(kind, "v1")},
                             what=f"MOST {kind}", usable=lambda d: bool(d["rows"]))["rows"]
    store.kv_set(key, json.dumps({"epoch": time.time(), "at": now_iso(), "rows": rows}))
    return rows


def _pages(kind: str, api: str) -> list[dict]:
    from .sources import brapi_pro
    rows, page = [], 1
    while True:
        q = {"type": kind, "limit": "100", "page": str(page), "sortBy": "volume", "sortOrder": "desc"}
        if config.BRAPI_TOKEN:
            q["token"] = config.BRAPI_TOKEN
        if api == "v2":
            try:
                d = get_json(f"https://brapi.dev/api/v2/tickers?{urllib.parse.urlencode(q)}", "brapi")
            except ValueError as e:  # not JSON: a brapi failure (fallback), not bad input
                raise SourceError("brapi", "v2/tickers: resposta não é JSON / response is not JSON") from e
            items, more = brapi_pro.v2_list_page(d)
        else:
            d = get_json(f"https://brapi.dev/api/quote/list?{urllib.parse.urlencode(q)}", "brapi")
            items, more = d.get("stocks") or [], d.get("hasNextPage")
        for s in items:
            rows.append({"ticker": s.get("stock"), "name": s.get("name"), "close": s.get("close"),
                         "change_pct": (s["change"] / 100) if s.get("change") is not None else None,
                         "volume": s.get("volume"), "market_cap": s.get("market_cap"),
                         "sector": s.get("sector"), "subsector": s.get("subsector"), "type": s.get("type") or kind,
                         "sub_type": s.get("subType")})
        if not more or page >= 20:
            break
        page += 1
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


# market code -> (scanner path, pt, en, minimum market cap, minimum traded value: US$)
WORLD = {
    "US": ("america", "EUA", "US", 2e9, 1e7), "CA": ("canada", "Canadá", "Canada", 1e9, 2e6), "MX": ("mexico", "México", "Mexico", 1e9, 1e6),
    "UK": ("uk", "Reino Unido", "UK", 1e9, 2e6), "DE": ("germany", "Alemanha", "Germany", 1e9, 2e6), "FR": ("france", "França", "France", 1e9, 2e6),
    "IT": ("italy", "Itália", "Italy", 1e9, 2e6), "ES": ("spain", "Espanha", "Spain", 1e9, 2e6), "NL": ("netherlands", "Holanda", "Netherlands", 1e9, 2e6),
    "CH": ("switzerland", "Suíça", "Switzerland", 1e9, 2e6), "SE": ("sweden", "Suécia", "Sweden", 1e9, 2e6),
    "JP": ("japan", "Japão", "Japan", 1e9, 5e6), "HK": ("hongkong", "Hong Kong", "Hong Kong", 1e9, 3e6), "CN": ("china", "China", "China", 2e9, 1e7),
    "IN": ("india", "Índia", "India", 1e9, 3e6), "KR": ("korea", "Coreia", "Korea", 1e9, 5e6), "TW": ("taiwan", "Taiwan", "Taiwan", 1e9, 5e6),
    "AU": ("australia", "Austrália", "Australia", 1e9, 2e6),
}
US_LISTINGS = ["NASDAQ", "NYSE", "AMEX"]
TV_COLUMNS = ["name", "description", "close", "change", "volume", "Value.Traded", "market_cap_basic", "currency", "sector", "country"]


def world_rows(rows: list[dict], market: str) -> list[dict]:
    """Scanner rows as movers rows; a listing with no PersonalBB id or no trade today is left out."""
    from . import wsboards
    out, seen = [], set()
    for r in rows:
        tid, close, chg, traded = wsboards.to_id(r, market), r.get("close"), r.get("change"), r.get("Value.Traded")
        if not tid or tid in seen or close is None or chg is None or not traded:
            continue
        seen.add(tid)
        out.append({"ticker": tid, "name": r.get("description") or r.get("name"), "close": close, "change_pct": chg / 100, "volume": r.get("volume"),
                    "traded": traded, "market_cap": r.get("market_cap_basic"), "sector": r.get("sector"), "currency": r.get("currency"), "type": "stock"})
    return out


def world(code: str) -> tuple[list[dict], int, str, bool]:
    """(liquid rows of a market, listings found, fetched at, stale)."""
    from .kvcache import cached
    from .sources import tradingview_scanner as tvs
    path, _, _, mcap, traded = WORLD[code]
    filters = [{"left": "type", "operation": "in_range", "right": ["stock", "dr"]}, {"left": "is_primary", "operation": "equal", "right": True},
               {"left": "market_cap_basic", "operation": "egreater", "right": mcap}, {"left": "Value.Traded", "operation": "egreater", "right": traded}]
    if code == "US":
        filters.append({"left": "exchange", "operation": "in_range", "right": US_LISTINGS})

    def fetch():
        total, rows = tvs.scan(path, TV_COLUMNS, filters, sort="Value.Traded", desc=True, limit=3000)
        return {"rows": world_rows(rows, path), "total": total}

    data, at, stale = cached(f"movers:tv:{code}", TTL, fetch)
    return data["rows"], data["total"], at, stale


def index_rows(sym: str) -> tuple[list[dict], int, str, bool]:
    """Members of a WEI index, no liquidity floor (wsboards.INDEXES)."""
    from . import wsboards
    from .kvcache import cached

    def fetch():
        rows = wsboards._scan(sym, TV_COLUMNS)
        return {"rows": world_rows(rows, wsboards.INDEXES[sym][0]), "total": len(rows)}

    data, at, stale = cached(f"movers:idx:{sym}", TTL, fetch)
    return data["rows"], data["total"], at, stale


def h_movers_world(q, market: str, n: int):
    from . import wsboards
    sym = (q.get("universe") or "").upper()
    if sym and sym not in wsboards.INDEXES:
        raise ValueError(f"índice desconhecido: {sym} / unknown index: {sym}")
    rows, total, at, stale = index_rows(sym) if sym else world(market)
    floor = {"min_traded": 0, "min_mcap": 0} if sym else {"min_traded": WORLD[market][4], "min_mcap": WORLD[market][3]}
    return {"market": market, "currency": "USD", "type": "stock", "universe": len(rows), "listed": total, "filter": floor, "as_of": at, "stale": stale,
            "index": sym or None, "index_name": wsboards.INDEXES[sym][2] if sym else None,
            "source": "TradingView (atraso ~15 min; valor negociado em US$)", **rank(rows, n)}


def h_markets(q):
    from . import wsboards
    home = {v[0]: k for k, v in WORLD.items()}
    idx: dict[str, list] = {}
    for sym, (path, _, name, _) in wsboards.INDEXES.items():
        if path in home and sym not in ("000001.SS", "^TWII"):  # the whole exchange: the market itself says it
            idx.setdefault(home[path], []).append({"id": sym, "name": name})
    return {"markets": [{"id": k, "pt": v[1], "en": v[2], "min_mcap": v[3], "min_traded": v[4], "indexes": idx.get(k, [])} for k, v in WORLD.items()]}


def h_movers(q):
    market = (q.get("market") or "B3").upper()
    n = max(5, min(int(q.get("n") or 25), 100))
    if market in WORLD:
        return h_movers_world(q, market, n)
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
    sectors = sorted({r["sector"] for r in pool if r.get("sector")})
    sector = q.get("sector")
    subtype = q.get("subType")
    if sector:
        pool = [r for r in pool if r.get("sector") == sector]
    if subtype:
        pool = [r for r in pool if r.get("sub_type") == subtype]
    ranking = rank(pool, n)
    field = {"volume": "volume", "change": "change_pct", "marketCap": "market_cap"}.get(q.get("sortBy"))
    if field:
        ranking["active"] = sorted((r for r in pool if r.get(field) is not None),
                                   key=lambda r: r[field], reverse=True)[:n]
    cached = json.loads(store.kv_get(f"movers:list:{kind}") or "null") or {}
    return {"market": "B3", "type": kind, "currency": "BRL", "source": "brapi (ranking da B3, atraso ~15 min)",
            "as_of": cached.get("at"), "universe": len(pool), "listed": len(rows), "sectors": sectors,
            "filter": {"min_traded": MIN_TRADED[kind], "min_mcap": MIN_MCAP[kind]}, **ranking}


ROUTES_GET = [(r"^/api/movers$", h_movers), (r"^/api/movers/markets$", h_markets)]
