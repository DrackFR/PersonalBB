"""Hyperliquid perpetuals: the keyless public info API (POST https://api.hyperliquid.xyz/info).

Request shapes (each checked with one live call on 2026-10-30):
  {"type": "perpDexs"}                                   → [null, {"name": "xyz", …}, …]; null is the main (crypto) DEX
  {"type": "metaAndAssetCtxs", "dex": "xyz"}             → [{"universe": [{"name": "xyz:NVDA", "isDelisted"?, …}]},
                                                             [{"markPx", "oraclePx", "prevDayPx", "funding", "openInterest",
                                                               "dayNtlVlm", "premium", "midPx", …}]]   ("" = main DEX)
  {"type": "candleSnapshot", "req": {"coin": "xyz:NVDA", "interval": "1h"|"1d", "startTime": ms, "endTime": ms}}
                                                         → [{"t": open ms, "T": close ms, "o", "h", "l", "c", "v", …}]
  {"type": "l2Book", "coin": "BTC"|"xyz:NVDA", "nSigFigs"?: 2..5}   (checked 2026-11-11)
                                                         → {"coin", "time": ms, "levels": [[bids best first], [asks best
                                                             first]]}, each level {"px", "sz", "n": orders}; 20 levels a
                                                             side; nSigFigs groups prices; null for an unknown coin
  {"type": "recentTrades", "coin": "BTC"}                 (checked 2026-11-11)
                                                         → [{"coin", "side": "B" (buyer aggressed) | "A" (seller),
                                                             "px", "sz", "time": ms, "hash", "tid", "users"}] newest
                                                             first, the last 10 prints; null for an unknown coin. The
                                                             wallet addresses ("users") and hashes are dropped here.
All numbers come as strings. `funding` is the HOURLY rate (Hyperliquid settles funding every hour); `openInterest`
is in contracts (units of the underlying); `dayNtlVlm` is the 24 h notional volume in USD(C); `prevDayPx` is the
price 24 h ago. HIP-3 DEXes (xyz, para, io, …) list synthetic perps on stocks, indices, commodities, FX and rates:
outside the underlying's session their price is set by perp traders, not by the exchange.

Rate limits: Hyperliquid allows 1200 request-weight per minute per IP; info requests weigh 20 and candle snapshots
add 1 per 60 candles returned. This module spends at most BUDGET per rolling minute and raises Busy instead of sending
more; callers then use a cached copy or leave the item out. Candles stop earlier (candle_cap(): BUDGET minus one
refresh of every DEX's snapshot, and at most CANDLE_BUDGET), so a candle-heavy minute never starves the next market
refresh. Snapshots are cached MARKETS_TTL (DEAD_TTL for a DEX whose markets are all delisted), candles per interval.
When a snapshot refresh fails, the cached copy is served flagged stale only while it is at most STALE_MAX old.
The live order book (W_BOOK) and recent trades (W_TRADES) for DOM / TAS are held in memory only (BOOK_TTL /
TRADES_TTL, one request per coin however many panels poll), inside the same candle_cap() reserve.
"""

import json
import math
import threading
import time
from collections import deque
from datetime import datetime, timezone

from .. import store
from ..net import SingleFlight, SourceError, now_iso, post_json

INFO_URL = "https://api.hyperliquid.xyz/info"
SOURCE = "Hyperliquid"
DEXS_TTL = 3600
MARKETS_TTL = 40          # live DEX snapshot (the GMM payload polls every 60 s)
DEAD_TTL = 3600           # a DEX whose markets are all delisted
CANDLE_TTL = {"15m": 300, "1h": 600, "1d": 3 * 3600}
CANDLE_SPAN = {"15m": 26 * 3600, "1h": 26 * 3600, "1d": 400 * 86400}  # seconds of history fetched per interval
CANDLE_SECONDS = {"15m": 900, "1h": 3600, "1d": 86400}
W_INFO = 20
LIMIT_PER_MIN = 1200      # Hyperliquid's documented per-IP weight limit
BUDGET = 900              # what this module allows itself per rolling minute
CANDLE_BUDGET = 700       # upper bound for candles; candle_cap() lowers it to leave room for a full market refresh
STALE_MAX = 600           # seconds a failed snapshot refresh may fall back on the cached copy
DEXS_GUESS = 16           # DEX count assumed for the market reserve before the DEX list is cached
W_BOOK = 2                # l2Book weighs 2 (Hyperliquid docs: l2Book, allMids… weigh 2, other info requests 20)
W_TRADES = 20             # recentTrades: the default info weight
BOOK_TTL = 1.0            # live order book held in memory: at most one request per coin (and grouping) a second
TRADES_TTL = 4.0          # recent trades: at most one request per coin every 4 s (weight 20 → 300 a minute)
LIVE_STALE_MAX = 120      # seconds a failed book / trades refresh may fall back on the copy in memory
SIG_FIGS = (2, 3, 4, 5)   # l2Book price grouping (nSigFigs); None = full precision


class Busy(LookupError):
    """This module's request-weight budget for the current minute is spent."""


_spent: deque = deque()
_lock = threading.Lock()


def _reserve(weight: float, cap: float) -> bool:
    now = time.time()
    with _lock:
        while _spent and now - _spent[0][0] > 60:
            _spent.popleft()
        if sum(w for _, w in _spent) + weight > cap:
            return False
        _spent.append((now, weight))
        return True


def spent() -> float:
    """Weight used in the last minute (for tests and the notes)."""
    now = time.time()
    with _lock:
        return sum(w for t, w in _spent if now - t <= 60)


def _reset_budget() -> None:  # tests
    with _lock:
        _spent.clear()


def _info(body: dict, weight: float = W_INFO, cap: float = BUDGET):
    if not _reserve(weight, cap):
        raise Busy(f"{SOURCE}: limite de requisições do minuto atingido (orçamento {cap:g} de {LIMIT_PER_MIN}) / {SOURCE}: per-minute request limit reached (budget {cap:g} of {LIMIT_PER_MIN})")
    return post_json(INFO_URL, body, SOURCE, timeout=20)


def _f(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


# ------------------------------------------------------------------ cache (sqlite kv)

def _get_kv(key: str) -> dict | None:
    raw = store.kv_get(key)
    return json.loads(raw) if raw else None


def _put_kv(key: str, data, ttl: float) -> dict:
    hit = {"epoch": time.time(), "ttl": ttl, "ingested_at": now_iso(), "data": data}
    store.kv_set(key, json.dumps(hit))
    return hit


def _fresh(hit: dict | None) -> bool:
    return bool(hit) and time.time() - hit["epoch"] < hit.get("ttl", 0)


# ------------------------------------------------------------------ DEXes and markets

def parse_dexs(payload) -> list[str]:
    """[""] (the main DEX) + the HIP-3 DEX names, in Hyperliquid's order."""
    names = [d.get("name") for d in payload or [] if isinstance(d, dict) and d.get("name")]
    return [""] + [n for n in names if isinstance(n, str)]


def perp_dexs() -> list[str]:
    key = "hl:dexs"
    hit = _get_kv(key)
    if _fresh(hit):
        return hit["data"]
    try:
        names = parse_dexs(_info({"type": "perpDexs"}))
    except (SourceError, Busy):
        if hit:
            return hit["data"]
        raise
    _put_kv(key, names, DEXS_TTL)
    return names


def parse_markets(dex: str, payload) -> list[dict]:
    """One row per listed perp of a metaAndAssetCtxs answer."""
    if not isinstance(payload, list) or len(payload) < 2 or not isinstance(payload[0], dict):
        raise SourceError(SOURCE, f"metaAndAssetCtxs ({dex or 'principal'}): formato inesperado / metaAndAssetCtxs ({dex or 'main'}): unexpected format")
    meta, ctxs = payload[0], payload[1] or []
    out = []
    for u, c in zip(meta.get("universe") or [], ctxs if isinstance(ctxs, list) else []):
        if not isinstance(u, dict) or not isinstance(c, dict):
            continue  # HIP-3 DEXes are third-party deployments: skip a malformed entry, keep the rest
        coin = u.get("name")
        if not coin or not isinstance(coin, str):
            continue
        mark, oi = _f(c.get("markPx")), _f(c.get("openInterest"))
        out.append({"coin": coin, "dex": dex, "symbol": coin.split(":", 1)[-1], "mark": mark,
                    "oracle": _f(c.get("oraclePx")), "prev": _f(c.get("prevDayPx")), "mid": _f(c.get("midPx")),
                    "funding_1h": _f(c.get("funding")), "premium": _f(c.get("premium")), "oi": oi,
                    "oi_usd": oi * mark if oi is not None and mark is not None else None,
                    "vol_usd": _f(c.get("dayNtlVlm")), "delisted": bool(u.get("isDelisted")),
                    "max_leverage": u.get("maxLeverage"), "only_isolated": bool(u.get("onlyIsolated"))})
    return out


def markets(dex: str) -> dict:
    """{"rows", "ingested_at", "stale", "age", "error"} for one DEX (cached MARKETS_TTL). When the refresh fails the
    cached copy is served flagged stale (with its age and the failure) if it is at most STALE_MAX old; an older copy
    is not served: the failure is raised."""
    key = f"hl:mkts:{dex}"
    hit = _get_kv(key)
    if _fresh(hit):
        return {"rows": hit["data"], "ingested_at": hit["ingested_at"], "stale": False, "age": time.time() - hit["epoch"],
                "error": None}
    try:
        rows = parse_markets(dex, _info({"type": "metaAndAssetCtxs", "dex": dex}))
    except (SourceError, Busy) as e:
        age = time.time() - hit["epoch"] if hit else None
        if hit and age <= STALE_MAX:
            return {"rows": hit["data"], "ingested_at": hit["ingested_at"], "stale": True, "age": age, "error": str(e)}
        raise
    live = any(not r["delisted"] for r in rows)
    hit = _put_kv(key, rows, MARKETS_TTL if live else DEAD_TTL)
    return {"rows": rows, "ingested_at": hit["ingested_at"], "stale": False, "age": 0.0, "error": None}


def stale_text(m: dict) -> str:
    """'instantâneo de HH:MM (há N min) — atualização falhou: …' for a stale markets() answer."""
    ts = time.strftime("%H:%M", time.localtime(time.time() - (m.get("age") or 0)))
    return f"instantâneo de {ts} (há {round((m.get('age') or 0) / 60)} min) — atualização falhou: {m.get('error') or '?'}"


def all_markets() -> tuple[list[dict], dict, dict]:
    """(rows of every DEX, {dex: error}, {dex: ingested_at}). One DEX failing — for any reason, including a malformed
    third-party answer — leaves the others; a DEX served from a stale copy keeps its rows and is reported in errors."""
    from concurrent.futures import ThreadPoolExecutor
    rows, errors, asof = [], {}, {}
    dexs = perp_dexs()

    def one(dex):
        try:
            return dex, markets(dex), None
        except Exception as e:  # noqa: BLE001 — one DEX must never fail the others
            return dex, None, str(e) or type(e).__name__

    with ThreadPoolExecutor(max_workers=4) as pool:
        for dex, m, err in pool.map(one, dexs):
            if err:
                errors[dex or "principal"] = err
                continue
            if m.get("stale"):
                errors[dex or "principal"] = stale_text(m)
            rows.extend(m["rows"])
            asof[dex] = m["ingested_at"]
    return rows, errors, asof


def parse_spot_pair(payload, base: str, quote: str) -> dict | None:
    """The base/quote pair of a spotMetaAndAssetCtxs answer: {"coin" (the name candles take, e.g. "@107"), "mark",
    "prev", "mid"}; None when the pair is not listed."""
    if not isinstance(payload, list) or len(payload) < 2 or not isinstance(payload[0], dict):
        raise SourceError(SOURCE, "spotMetaAndAssetCtxs: formato inesperado / spotMetaAndAssetCtxs: unexpected format")
    meta, ctxs = payload[0], payload[1] if isinstance(payload[1], list) else []
    names = {t.get("index"): t.get("name") for t in meta.get("tokens") or [] if isinstance(t, dict)}
    pair = next((u for u in meta.get("universe") or [] if isinstance(u, dict) and len(u.get("tokens") or []) == 2
                 and [names.get(i) for i in u["tokens"]] == [base, quote]), None)
    if not pair or not pair.get("name"):
        return None
    c = next((x for x in ctxs if isinstance(x, dict) and x.get("coin") == pair["name"]), None)
    if c is None and isinstance(pair.get("index"), int) and pair["index"] < len(ctxs):
        c = ctxs[pair["index"]]
    c = c if isinstance(c, dict) else {}
    return {"coin": pair["name"], "mark": _f(c.get("markPx")), "prev": _f(c.get("prevDayPx")), "mid": _f(c.get("midPx"))}


def spot_pair(base: str = "HYPE", quote: str = "USDC") -> dict | None:
    """Live spot pair (HYPE/USDC for the PERP board's token row), cached MARKETS_TTL; a failed refresh falls back on a
    copy up to STALE_MAX old. Raises SourceError / Busy when there is nothing to serve."""
    key = f"hl:spot:{base}/{quote}"
    hit = _get_kv(key)
    if _fresh(hit):
        return hit["data"]
    try:
        data = parse_spot_pair(_info({"type": "spotMetaAndAssetCtxs"}), base, quote)
    except (SourceError, Busy):
        if hit and time.time() - hit["epoch"] <= STALE_MAX:
            return hit["data"]
        raise
    _put_kv(key, data, MARKETS_TTL)
    return data


# ------------------------------------------------------------------ candles

def parse_candles(payload) -> list[list]:
    """[[open time ms, close]] ascending, skipping malformed bars."""
    out = []
    for b in payload or []:
        if not isinstance(b, dict):
            continue
        t, c = b.get("t"), _f(b.get("c"))
        if isinstance(t, (int, float)) and c is not None and c > 0:
            out.append([int(t), c])
    out.sort(key=lambda x: x[0])
    return out


def candle_weight(interval: str) -> float:
    return W_INFO + math.ceil(CANDLE_SPAN[interval] / CANDLE_SECONDS[interval] / 60)


def candle_cap() -> float:
    """What candles may bring the rolling minute's spend up to: BUDGET minus one snapshot of every DEX (plus the DEX
    list), so the next market refresh always fits, and never above CANDLE_BUDGET."""
    hit = _get_kv("hl:dexs")
    n = len(hit["data"]) if hit and isinstance(hit.get("data"), list) else DEXS_GUESS
    return min(CANDLE_BUDGET, BUDGET - (n + 1) * W_INFO)


def candles(coin: str, interval: str, fetch: bool = True, span: int | None = None) -> dict | None:
    """{"bars": [[t ms, close]], "ingested_at", "stale"} for the last CANDLE_SPAN of `interval` (or `span` seconds:
    the PERP board asks for ~2 days of 1 h bars, cached under its own key); None when nothing is cached and the
    request cannot be made now (budget spent, `fetch` False) or fails."""
    span = span or CANDLE_SPAN[interval]
    key = f"hl:c:{interval}:{coin}" if span == CANDLE_SPAN[interval] else f"hl:c:{interval}:{span}:{coin}"
    hit = _get_kv(key)
    if _fresh(hit):
        return {"bars": hit["data"], "ingested_at": hit["ingested_at"], "stale": False}
    if fetch:
        end = int(time.time() * 1000)
        body = {"type": "candleSnapshot", "req": {"coin": coin, "interval": interval,
                                                  "startTime": end - span * 1000, "endTime": end}}
        weight = W_INFO + math.ceil(span / CANDLE_SECONDS[interval] / 60)
        try:
            bars = parse_candles(_info(body, weight, candle_cap()))
        except (SourceError, Busy):
            bars = None
        if bars is not None:
            hit = _put_kv(key, bars, CANDLE_TTL[interval])
            return {"bars": bars, "ingested_at": hit["ingested_at"], "stale": False}
    if hit:
        return {"bars": hit["data"], "ingested_at": hit["ingested_at"], "stale": True}
    return None


def day(t_ms: int) -> str:
    """UTC date of a candle's open time (daily candles open at 00:00 UTC)."""
    return datetime.fromtimestamp(t_ms / 1000, tz=timezone.utc).date().isoformat()


def ohlc(coin: str, interval: str, start_ms: int, end_ms: int | None = None) -> list[tuple]:
    """[(open ms, o, h, l, c, volume)] ascending for one perp (PERP charts / price history), inside this module's
    request budget (candle_cap); raises Busy when the minute's budget is spent."""
    if interval not in ("1m", "5m", "15m", "30m", "1h", "4h", "1d", "1w"):
        raise ValueError("intervalo Hyperliquid: 1m, 5m, 15m, 30m, 1h, 4h, 1d ou 1w / Hyperliquid interval: 1m, 5m, 15m, 30m, 1h, 4h, 1d or 1w")
    end_ms = end_ms or int(time.time() * 1000)
    step = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400, "1w": 604800}[interval]
    weight = W_INFO + math.ceil((end_ms - start_ms) / 1000 / step / 60)
    payload = _info({"type": "candleSnapshot", "req": {"coin": coin, "interval": interval, "startTime": start_ms, "endTime": end_ms}},
                    weight, candle_cap())
    out = []
    for b in payload or []:
        if not isinstance(b, dict) or not isinstance(b.get("t"), (int, float)):
            continue
        c = _f(b.get("c"))
        if c is None or c <= 0:
            continue
        out.append((int(b["t"]), _f(b.get("o")), _f(b.get("h")), _f(b.get("l")), c, _f(b.get("v"))))
    out.sort(key=lambda x: x[0])
    return out


# ------------------------------------------------------------------ live order book and recent trades (DOM / TAS)

_live: dict = {}            # (kind, coin, sig) -> {"epoch", "ingested_at", "data"}; memory only, never persisted
_live_lock = threading.Lock()
_live_flight = SingleFlight()
LIVE_KEYS_MAX = 64


def _unknown(coin: str) -> LookupError:
    return LookupError(f"{coin}: a Hyperliquid não lista esse contrato / {coin}: Hyperliquid does not list this contract")


def parse_book(payload, coin: str = "?") -> dict:
    """{"time": ms | None, "bids": [{"px", "sz", "n"}] best (highest) first, "asks": best (lowest) first}, skipping
    malformed levels. LookupError for the null answer of an unknown coin."""
    if payload is None:
        raise _unknown(coin)
    levels = payload.get("levels") if isinstance(payload, dict) else None
    if not isinstance(levels, list) or len(levels) != 2:
        raise SourceError(SOURCE, f"l2Book ({coin}): formato inesperado / l2Book ({coin}): unexpected format")
    sides = []
    for side in levels:
        out = []
        for lv in side if isinstance(side, list) else []:
            if not isinstance(lv, dict):
                continue
            px, sz, n = _f(lv.get("px")), _f(lv.get("sz")), lv.get("n")
            if px is None or sz is None or px <= 0 or sz < 0:
                continue
            out.append({"px": px, "sz": sz, "n": n if isinstance(n, int) and not isinstance(n, bool) else None})
        sides.append(out)
    t = payload.get("time")
    return {"time": int(t) if isinstance(t, (int, float)) and not isinstance(t, bool) else None,
            "bids": sorted(sides[0], key=lambda x: -x["px"]), "asks": sorted(sides[1], key=lambda x: x["px"])}


def parse_trades(payload, coin: str = "?") -> list[dict]:
    """[{"time": ms, "px", "sz", "side": "buy" | "sell" (the aggressor), "tid"}] newest first (ties keep the API's
    order), skipping malformed prints; wallet addresses and hashes are not kept. LookupError for an unknown coin."""
    if payload is None:
        raise _unknown(coin)
    if not isinstance(payload, list):
        raise SourceError(SOURCE, f"recentTrades ({coin}): formato inesperado / recentTrades ({coin}): unexpected format")
    out = []
    for x in payload:
        if not isinstance(x, dict):
            continue
        px, sz, t, tid = _f(x.get("px")), _f(x.get("sz")), x.get("time"), x.get("tid")
        side = {"B": "buy", "A": "sell"}.get(x.get("side"))
        if px is None or sz is None or px <= 0 or sz <= 0 or side is None or isinstance(t, bool) or not isinstance(t, (int, float)):
            continue
        out.append({"time": int(t), "px": px, "sz": sz, "side": side,
                    "tid": tid if isinstance(tid, int) and not isinstance(tid, bool) else None})
    out.sort(key=lambda r: r["time"], reverse=True)
    return out


def _live_get(key: tuple, ttl: float, fetch) -> dict:
    """{"data", "ingested_at", "age", "stale", "error"}: the copy in memory while younger than ttl, else one request
    shared by every concurrent caller; a failed refresh (Busy included) serves the copy in memory flagged stale while
    it is at most LIVE_STALE_MAX old, else raises."""
    now = time.time()
    with _live_lock:
        hit = _live.get(key)
    if hit and now - hit["epoch"] < ttl:
        return {"data": hit["data"], "ingested_at": hit["ingested_at"], "age": now - hit["epoch"], "stale": False, "error": None}

    def run():
        with _live_lock:
            h = _live.get(key)
        if h and time.time() - h["epoch"] < ttl:  # refreshed by the caller this one waited for
            return h
        h = {"epoch": time.time(), "ingested_at": now_iso(), "data": fetch()}
        with _live_lock:
            _live[key] = h
            while len(_live) > LIVE_KEYS_MAX:
                del _live[min(_live, key=lambda k: _live[k]["epoch"])]
        return h

    try:
        h = _live_flight.do(key, run)
    except (SourceError, Busy) as e:
        if hit and time.time() - hit["epoch"] <= LIVE_STALE_MAX:
            return {"data": hit["data"], "ingested_at": hit["ingested_at"], "age": time.time() - hit["epoch"],
                    "stale": True, "error": str(e)}
        raise
    return {"data": h["data"], "ingested_at": h["ingested_at"], "age": time.time() - h["epoch"], "stale": False, "error": None}


def _reset_live() -> None:  # tests
    with _live_lock:
        _live.clear()


def l2_book(coin: str, sig: int | None = None) -> dict:
    """The live order book of one perp (parse_book in "data"), cached BOOK_TTL in memory; `sig` groups prices to
    that many significant figures (SIG_FIGS)."""
    if sig is not None and sig not in SIG_FIGS:
        raise ValueError("agrupamento de preço (nSigFigs): 2, 3, 4 ou 5 / price grouping (nSigFigs): 2, 3, 4 or 5")
    body = {"type": "l2Book", "coin": coin}
    if sig is not None:
        body["nSigFigs"] = sig
    return _live_get(("book", coin, sig), BOOK_TTL, lambda: parse_book(_info(body, W_BOOK, candle_cap()), coin))


def recent_trades(coin: str) -> dict:
    """The last prints of one perp (parse_trades in "data"), cached TRADES_TTL in memory."""
    return _live_get(("trades", coin, None), TRADES_TTL,
                     lambda: parse_trades(_info({"type": "recentTrades", "coin": coin}, W_TRADES, candle_cap()), coin))
