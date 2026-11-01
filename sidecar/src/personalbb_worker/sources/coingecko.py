"""CoinGecko: coin profiles, market caps, crypto market monitor and global stats.

Works keyless at a low rate; COINGECKO_API_KEY raises the limit. Demo keys use
api.coingecko.com with x-cg-demo-api-key, paid keys pro-api.coingecko.com with
x-cg-pro-api-key; the first successful variant is remembered. CoinGecko asks
free/demo users to attribute the data ("Data by CoinGecko"), which the UI shows.
"""

import json
import re
import time
import urllib.parse

from .. import config, store
from ..net import SourceError, get_json

SOURCE = "CoinGecko"
ATTRIBUTION = "Data by CoinGecko"


def _variants():
    key = config.COINGECKO_API_KEY
    if not key:
        return [("https://api.coingecko.com/api/v3", {})]
    pref = store.kv_get("coingecko:variant")
    demo = ("https://api.coingecko.com/api/v3", {"x-cg-demo-api-key": key})
    pro = ("https://pro-api.coingecko.com/api/v3", {"x-cg-pro-api-key": key})
    return [pro, demo] if pref == "pro" else [demo, pro]


def _get(path: str, params: dict, ttl: float):
    ck = f"coingecko:{path}:{urllib.parse.urlencode(sorted(params.items()))}"
    cached = store.kv_get(ck)
    if cached:
        c = json.loads(cached)
        if time.time() - c["epoch"] < ttl:
            return c["data"]
    last = None
    for base, headers in _variants():
        try:
            data = get_json(f"{base}{path}?{urllib.parse.urlencode(params)}", SOURCE, headers=headers)
        except SourceError as e:
            last = e
            if e.status in (400, 401, 403) and headers:
                continue  # wrong key type for this host: try the other variant
            break
        if headers:
            store.kv_set("coingecko:variant", "pro" if "pro-api" in base else "demo")
        store.kv_set(ck, json.dumps({"epoch": time.time(), "data": data}))
        return data
    if cached:
        return json.loads(cached)["data"]
    raise last or SourceError(SOURCE, "falha")


def test() -> str:
    g = global_stats(ttl=0)  # always hit the API so the key (and its plan) is really exercised
    plan = store.kv_get("coingecko:variant") if config.COINGECKO_API_KEY else "sem chave"
    return f"cap. total US$ {g['total_mcap_usd'] / 1e12:.2f} tri · BTC {g['btc_dominance']:.1f}% ({plan})"


def global_stats(ttl: float = 300) -> dict:
    d = (_get("/global", {}, ttl) or {}).get("data") or {}
    return {"total_mcap_usd": (d.get("total_market_cap") or {}).get("usd") or 0,
            "total_volume_usd": (d.get("total_volume") or {}).get("usd"),
            "btc_dominance": (d.get("market_cap_percentage") or {}).get("btc") or 0,
            "eth_dominance": (d.get("market_cap_percentage") or {}).get("eth"),
            "mcap_change_24h": d.get("market_cap_change_percentage_24h_usd"),
            "coins": d.get("active_cryptocurrencies")}


def markets(vs: str = "usd", n: int = 100) -> list[dict]:
    rows = _get("/coins/markets", {"vs_currency": vs.lower(), "order": "market_cap_desc", "per_page": min(n, 250), "page": 1,
                                   "sparkline": "true", "price_change_percentage": "1h,24h,7d,30d,1y"}, 120) or []
    out = []
    for r in rows:
        out.append({
            "id": r["id"], "symbol": r["symbol"].upper(), "name": r["name"], "rank": r.get("market_cap_rank"),
            "price": r.get("current_price"), "mcap": r.get("market_cap"), "volume": r.get("total_volume"),
            "r1h": _pct(r.get("price_change_percentage_1h_in_currency")),
            "r24h": _pct(r.get("price_change_percentage_24h_in_currency")),
            "r7d": _pct(r.get("price_change_percentage_7d_in_currency")),
            "r30d": _pct(r.get("price_change_percentage_30d_in_currency")),
            "r1y": _pct(r.get("price_change_percentage_1y_in_currency")),
            "ath": r.get("ath"), "ath_chg": _pct(r.get("ath_change_percentage")),
            "spark": ((r.get("sparkline_in_7d") or {}).get("price") or [])[::4],
            "updated": r.get("last_updated"),  # CoinGecko's own quote time (GMM tile as-of)
        })
    # Remember symbol -> id for profile lookups (largest market cap wins).
    ids = json.loads(store.kv_get("coingecko:ids") or "{}")
    for r in reversed(out):
        ids[r["symbol"]] = r["id"]
    store.kv_set("coingecko:ids", json.dumps(ids))
    return out


def _pct(v):
    return v / 100 if v is not None else None


def coin_id(symbol: str) -> str | None:
    ids = json.loads(store.kv_get("coingecko:ids") or "{}")
    if symbol.upper() not in ids:
        try:
            markets("usd", 250)
            ids = json.loads(store.kv_get("coingecko:ids") or "{}")
        except SourceError:
            pass
    return ids.get(symbol.upper())


def profile(symbol: str, vs: str = "usd") -> dict | None:
    cid = coin_id(symbol)
    if not cid:
        return None
    d = _get(f"/coins/{cid}", {"localization": "false", "tickers": "false", "community_data": "false",
                               "developer_data": "false", "sparkline": "false"}, 3600)
    md = d.get("market_data") or {}
    v = vs.lower()
    desc = re.sub(r"<[^>]+>", "", ((d.get("description") or {}).get("en") or "")).strip()
    return {
        "id": cid, "name": d.get("name"), "symbol": (d.get("symbol") or "").upper(), "rank": d.get("market_cap_rank"),
        "categories": [c for c in (d.get("categories") or []) if c][:4], "homepage": ((d.get("links") or {}).get("homepage") or [""])[0],
        "genesis": d.get("genesis_date"), "hashing": d.get("hashing_algorithm"),
        "price": (md.get("current_price") or {}).get(v), "mcap": (md.get("market_cap") or {}).get(v),
        "fdv": (md.get("fully_diluted_valuation") or {}).get(v), "volume": (md.get("total_volume") or {}).get(v),
        "ath": (md.get("ath") or {}).get(v), "ath_date": ((md.get("ath_date") or {}).get(v) or "")[:10],
        "atl": (md.get("atl") or {}).get(v), "circulating": md.get("circulating_supply"), "total_supply": md.get("total_supply"),
        "max_supply": md.get("max_supply"), "description": desc.split("\n")[0][:600],
    }
