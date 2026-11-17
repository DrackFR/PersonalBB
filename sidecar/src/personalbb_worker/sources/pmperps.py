"""Polymarket Perps: the keyless public REST API (https://api.perpetuals.polymarket.com/v1).

Endpoints (each checked with one live call on 2026-11-07):
  GET /info/instruments                 → [{"instrument_id", "symbol": "ANT-USD", "display_symbol"?, "category":
                                            "crypto"|"equity"|"index"|"commodity"|"pre_ipo", "base_asset",
                                            "quote_asset": "pUSD", "funding_interval": "1h", "max_leverage",
                                            "price_decimals", "ui_live_time" (ms), "close_only", …}]
  GET /info/tickers                     → [{"instrument_id", "symbol", "index_price", "mark_price", "last_price",
                                            "mid_price", "open_interest" (contracts), "long_count", "short_count",
                                            "funding_rate" (per funding interval), "next_funding" (ms), "timestamp"}]
  GET /info/markets                     → {"markets": [{"instrument_id", "symbol", "mark_price", "open_price"
                                            (24 h ago), "volume" (24 h notional, pUSD), "max_leverage"}]}
  GET /info/klines?instrument_id=&interval=1m|5m|15m|30m|1h|4h|6h|12h|1d|1w&start_timestamp=&end_timestamp= (ms)
                                        → {"data": [[open ms, "o", "h", "l", "c", "volume" (contracts), trades]]}
Numbers come as strings. Prices are the perp's own (pUSD ≈ USD); the "index"/oracle price is Polymarket's reference
for the underlying — for a pre-IPO company there is no listed share, so the reference is Polymarket's own estimate
and the contract's unit is whatever Polymarket defines (not a per-share price of the company). The site is closed to
some regions for trading; the market-data API answers without an account. Data stays local, labelled with its source.
"""

import json
import math
import time
from datetime import datetime, timezone

from .. import store
from ..net import SourceError, get_json, now_iso

BASE = "https://api.perpetuals.polymarket.com/v1"
SOURCE = "Polymarket Perps"
INSTR_TTL = 3600
TICK_TTL = 20
BARS_TTL = 120
INTERVAL_MS = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000, "1h": 3_600_000, "4h": 14_400_000,
               "6h": 21_600_000, "12h": 43_200_000, "1d": 86_400_000, "1w": 604_800_000}
CATEGORY = {"crypto": ("Cripto", "Crypto"), "equity": ("Ações", "Equities"), "index": ("Índices", "Indices"),
            "commodity": ("Commodities", "Commodities"), "pre_ipo": ("Pré-IPO", "Pre-IPO")}
# Company names only where the underlying is stated by Polymarket itself (the asset page names ANT "Anthropic").
NAMES = {"ANT": "Anthropic"}


def _f(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _cached(key: str, ttl: float, fetch):
    raw = store.kv_get(key)
    hit = json.loads(raw) if raw else None
    if hit and time.time() - hit["epoch"] < ttl:
        return hit["data"], hit["ingested_at"]
    try:
        data = fetch()
    except SourceError:
        if hit:  # serve the last copy rather than nothing; callers show its time
            return hit["data"], hit["ingested_at"]
        raise
    at = now_iso()
    store.kv_set(key, json.dumps({"epoch": time.time(), "ingested_at": at, "data": data}))
    return data, at


def instruments() -> list[dict]:
    def fetch():
        rows = get_json(f"{BASE}/info/instruments", SOURCE, timeout=20)
        if not isinstance(rows, list):
            raise SourceError(SOURCE, "instruments: formato inesperado / instruments: unexpected format")
        return [{"id": r.get("instrument_id"), "symbol": r.get("symbol"), "display": r.get("display_symbol") or r.get("symbol"),
                 "category": r.get("category"), "base": r.get("base_asset"), "quote": r.get("quote_asset"),
                 "max_leverage": r.get("max_leverage"), "funding_interval": r.get("funding_interval"),
                 "decimals": r.get("price_decimals"), "live_since": r.get("ui_live_time"), "close_only": bool(r.get("close_only"))}
                for r in rows if isinstance(r, dict) and r.get("symbol") and r.get("instrument_id") is not None]
    return _cached("pmp:instr", INSTR_TTL, fetch)[0]


def find(sym: str) -> dict | None:
    """'ANT', 'ANT-USD' or a display symbol ('USA500-USD', 'USA500') → instrument."""
    s = sym.upper()
    for i in instruments():
        names = {i["symbol"], i["display"], i["symbol"].split("-")[0], (i["display"] or "").split("-")[0], i["base"]}
        if s in {n.upper() for n in names if n}:
            return i
    return None


def tickers() -> tuple[dict, str]:
    """({symbol: live ticker + 24 h open/volume}, ingested_at)."""
    def fetch():
        tk = get_json(f"{BASE}/info/tickers", SOURCE, timeout=20)
        mk = get_json(f"{BASE}/info/markets", SOURCE, timeout=20)
        m = {x.get("symbol"): x for x in (mk or {}).get("markets") or [] if isinstance(x, dict)}
        out = {}
        for x in tk if isinstance(tk, list) else []:
            if not isinstance(x, dict) or not x.get("symbol"):
                continue
            y = m.get(x["symbol"]) or {}
            out[x["symbol"]] = {"mark": _f(x.get("mark_price")), "index": _f(x.get("index_price")), "last": _f(x.get("last_price")),
                                "mid": _f(x.get("mid_price")), "oi": _f(x.get("open_interest")), "longs": x.get("long_count"),
                                "shorts": x.get("short_count"), "funding": _f(x.get("funding_rate")), "next_funding": x.get("next_funding"),
                                "open24": _f(y.get("open_price")), "vol_usd": _f(y.get("volume")), "time": x.get("timestamp")}
        return out
    return _cached("pmp:tick", TICK_TTL, fetch)


def klines(instrument_id: int, interval: str, start_ms: int, end_ms: int | None = None) -> list[tuple]:
    """[(open ms, o, h, l, c, volume)] ascending."""
    if interval not in INTERVAL_MS:
        raise ValueError(f"intervalo deve ser um de {', '.join(INTERVAL_MS)} / interval must be one of {', '.join(INTERVAL_MS)}")
    end_ms = end_ms or int(time.time() * 1000)
    d = get_json(f"{BASE}/info/klines?instrument_id={instrument_id}&interval={interval}&start_timestamp={start_ms}"
                 f"&end_timestamp={end_ms}", SOURCE, timeout=30)
    out = []
    for r in (d or {}).get("data") or [] if isinstance(d, dict) else []:
        if not isinstance(r, list) or len(r) < 6:
            continue
        o, h, lo, c = (_f(x) for x in r[1:5])
        if c is None or c <= 0:
            continue
        out.append((int(r[0]), o, h, lo, c, _f(r[5])))
    out.sort(key=lambda x: x[0])
    return out


def refresh_daily(sec_id: str, inst: dict) -> None:
    """Upsert the daily candles (UTC days; today's is partial) into price_bar under sec_id."""
    key = f"pmp:bars:{sec_id}"
    raw = store.kv_get(key)
    if raw and time.time() - float(raw) < BARS_TTL:
        return
    last = store.one("SELECT MAX(date) AS d FROM price_bar WHERE ticker=?", (sec_id,))["d"]
    since = int((datetime.fromisoformat(last).replace(tzinfo=timezone.utc).timestamp() - 3 * 86400) * 1000) if last \
        else int(inst.get("live_since") or (time.time() - 3 * 365 * 86400) * 1000) - 86_400_000
    rows = klines(inst["id"], "1d", since)
    at = now_iso()
    conn = store.db()
    conn.executemany("INSERT OR REPLACE INTO price_bar VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     [(sec_id, datetime.fromtimestamp(t / 1000, timezone.utc).date().isoformat(), o, h, lo, c, v, None, None, SOURCE, at)
                      for t, o, h, lo, c, v in rows])
    conn.commit()
    store.kv_set(key, str(time.time()))
