"""DOM (market depth) and TAS (time & sales): the live order book and the tape of a perpetual contract.

Source: Hyperliquid's keyless public info API (sources/hyperliquid.py: l2Book, recentTrades) for every perp it lists —
the main (crypto) DEX and the HIP-3 DEXes with synthetic stocks, indices and commodities. No other source of the worker
publishes an order book or trade prints (brapi, Yahoo, Kraken, Polymarket Perps serve quotes and candles only), so any
other symbol gets a plain refusal: a book or a tape is never synthesised for a real symbol.

Symbols, as the command line passes them:
  HL-BTC.PERP                → Hyperliquid main DEX, coin BTC
  XYZ-NVDA.PERP              → HIP-3 DEX xyz, coin xyz:NVDA (any DEX name works as the prefix)
  BTC.PERP, BTC, NVDA        → the main DEX first, else the most traded HIP-3 listing of that symbol
  BTC-USD.CRYPTO, BTC.CR     → the Hyperliquid perp of the base on the main DEX (a perp book, not a spot book)
  PM-ANT.PERP                → refused: Polymarket Perps' book is not available here

The tape: recentTrades carries only the last 10 prints, so the worker keeps a rolling tape per coin in memory (TAPE_MAX
prints, TAPES_MAX coins), merged while something polls it; when a refresh finds none of the 10 prints already on the
tape, the oldest new print is flagged gap_before (prints may be missing in between). Nothing is persisted.

Fixtures: DEMO3 (fixtures.TICKER) is a deterministic synthetic book and tape (a pure function of the clock second),
labelled FIXTURE in every mode; in fixtures mode it is the only symbol served.
"""

import math
import random
import threading
import time
from datetime import date

from . import config, fixtures
from .net import now_iso
from .sources import hyperliquid as hl

DEPTH_MAX = 20            # Hyperliquid's l2Book answers 20 levels a side
TAPE_MAX = 500            # prints kept per coin
TAPES_MAX = 12            # coins with a tape in memory (least recently read dropped first)
FULL_PAGE = 10            # prints in one recentTrades answer
RESOLVE_TTL = 600         # seconds a symbol → coin resolution is reused
VENUE = "Hyperliquid"
SOURCE = "Hyperliquid (API pública, api.hyperliquid.xyz)"
FIX_VENUE = "FIXTURE"
FIX_TICK = 0.01
SUPPORTED = ("perpétuos da Hyperliquid (DEX principal e HIP-3): HL-BTC.PERP, BTC, XYZ-NVDA.PERP, ETH CRYPTO; "
             "DEMO3 = livro sintético (FIXTURE)")
SUPPORTED_EN = ("Hyperliquid perpetuals (main DEX and HIP-3): HL-BTC.PERP, BTC, XYZ-NVDA.PERP, ETH CRYPTO; "
                "DEMO3 = synthetic book (FIXTURE)")


# ------------------------------------------------------------------ symbols

_resolved: dict = {}
_lock = threading.Lock()


def is_fixture(sym: str) -> bool:
    return sym.strip().upper() == fixtures.TICKER


def _find(name: str, dex: str | None) -> dict | None:
    """The listed (not delisted) market `name` on `dex`, or for dex None the main DEX first, then the most traded
    HIP-3 listing."""
    def pick(rows):
        hits = [r for r in rows if r["symbol"].upper() == name and not r["delisted"]]
        hits.sort(key=lambda r: (r["dex"] != "", -(r.get("vol_usd") or 0)))
        return hits[0] if hits else None
    if dex is not None:
        return pick(hl.markets(dex)["rows"])
    r = pick(hl.markets("")["rows"])
    if r:
        return r
    rows, _, _ = hl.all_markets()
    return pick(rows)


def resolve(sym: str) -> dict:
    """{"coin", "dex", "symbol"} of the Hyperliquid perp behind a typed id; LookupError when none."""
    s = sym.strip().upper()
    if not s:
        raise ValueError("informe um símbolo (ex.: HL-BTC.PERP DOM) / enter a symbol (e.g. HL-BTC.PERP DOM)")
    if config.MODE == "fixtures":
        raise LookupError(f"{s}: modo fixtures — só {fixtures.TICKER} (livro sintético) é servido; a Hyperliquid não é chamada / {s}: fixtures mode — only {fixtures.TICKER} (synthetic book) is served; Hyperliquid is not called")
    with _lock:
        hit = _resolved.get(s)
    if hit and time.time() - hit[0] < RESOLVE_TTL:
        return hit[1]
    body, crypto = s, False
    for suffix in (".PERP", ".CRYPTO", ".CR"):
        if body.endswith(suffix):
            body, crypto = body[: -len(suffix)], suffix != ".PERP"
            break
    head, _, rest = body.partition("-")
    if crypto:
        name, dex = head, ""  # BTC-USD.CRYPTO → the main DEX perp of BTC
    elif rest and head == "PM":
        raise LookupError(f"{s}: o livro da Polymarket Perps não está disponível aqui — DOM/TAS cobrem {SUPPORTED} / {s}: the Polymarket Perps book is not available here — DOM/TAS cover {SUPPORTED_EN}")
    elif rest and head == "HL":
        name, dex = rest, ""
    elif rest and head.lower() in hl.perp_dexs():
        name, dex = rest, head.lower()
    else:
        name, dex = (head if rest in ("USD", "USDT", "USDC") else body), None
    r = _find(name, dex)
    if not r:
        where = "na Hyperliquid" if dex is None else f"no DEX {dex or 'principal'} da Hyperliquid"
        where_en = "on Hyperliquid" if dex is None else f"on the {dex or 'main'} DEX of Hyperliquid"
        raise LookupError(f"{s}: nenhum perpétuo listado {where} — DOM/TAS cobrem {SUPPORTED}"
                          f" / {s}: no perpetual listed {where_en} — DOM/TAS cover {SUPPORTED_EN}")
    out = {"coin": r["coin"], "dex": r["dex"], "symbol": r["symbol"]}
    with _lock:
        _resolved[s] = (time.time(), out)
    return out


def _meta(sym: str, c: dict) -> dict:
    return {"symbol": sym.strip().upper(), "coin": c["coin"], "contract": c["coin"], "venue": VENUE,
            "dex": c["dex"] or "principal", "hip3": bool(c["dex"]), "source": SOURCE, "fixture": False,
            # the PERP security id of the same contract (perps.py), for CHART / DES / PERP links
            "perp_id": f"{c['dex'].upper()}-{c['symbol']}.PERP" if c["dex"] else f"HL-{c['symbol']}.PERP"}


# ------------------------------------------------------------------ book

def decimals(values) -> int:
    """Decimal places that show every value exactly (trailing zeros dropped), at most 8."""
    d = 0
    for v in values:
        s = f"{v:.8f}".rstrip("0")
        d = max(d, len(s.split(".")[1]) if "." in s else 0)
    return d


def book_view(book: dict, depth: int = DEPTH_MAX) -> dict:
    """Ladder figures of a parsed book: levels cut to `depth` a side with their cumulative size and their size as a
    percentage of the largest level shown on either side (the bars), best bid/ask, spread (absolute and in basis
    points of the mid), total size per side and the imbalance (bid − ask) / (bid + ask) of the levels shown."""
    bids, asks = book.get("bids", [])[:depth], book.get("asks", [])[:depth]
    biggest = max([lv["sz"] for lv in bids + asks] or [0])

    def side(levels):
        out, cum = [], 0.0
        for lv in levels:
            cum += lv["sz"]
            out.append({**lv, "cum": cum, "notional": lv["px"] * lv["sz"],
                        "pct": lv["sz"] / biggest * 100 if biggest > 0 else 0.0})
        return out

    bb = bids[0]["px"] if bids else None
    ba = asks[0]["px"] if asks else None
    spread = ba - bb if bb is not None and ba is not None else None
    mid = (ba + bb) / 2 if spread is not None else None
    bt, at = sum(lv["sz"] for lv in bids), sum(lv["sz"] for lv in asks)
    pxs = [lv["px"] for lv in bids + asks]
    return {"bids": side(bids), "asks": side(asks), "best_bid": bb, "best_ask": ba,
            "spread": round(spread, 10) if spread is not None else None, "mid": mid,
            "spread_bps": spread / mid * 1e4 if spread is not None and mid else None,
            "crossed": spread is not None and spread < 0,
            "bid_total": bt, "ask_total": at, "imbalance": (bt - at) / (bt + at) if bt + at > 0 else None,
            "max_size": biggest, "px_decimals": decimals(pxs),
            "sz_decimals": decimals([lv["sz"] for lv in bids + asks]), "time": book.get("time")}


def dom(sym: str, depth: int = DEPTH_MAX, sig: int | None = None, now: float | None = None) -> dict:
    if is_fixture(sym):
        return {"symbol": fixtures.TICKER, "coin": fixtures.TICKER, "contract": fixtures.SECURITY["name"], "venue": FIX_VENUE,
                "dex": None, "hip3": False, "perp_id": None, "source": fixtures.SOURCE, "fixture": True, "ingested_at": None, "stale": False,
                "error": None, "sig": None, "refresh_s": 1, **book_view(fixture_book(now), depth)}
    c = resolve(sym)
    b = hl.l2_book(c["coin"], sig)
    return {**_meta(sym, c), "ingested_at": b["ingested_at"], "stale": b["stale"], "error": b["error"], "sig": sig,
            "refresh_s": hl.BOOK_TTL, **book_view(b["data"], depth)}


# ------------------------------------------------------------------ tape

_tapes: dict = {}         # coin -> {"trades": newest first, "read": epoch, "since": iso}


def _tkey(x: dict) -> tuple:
    return (x.get("tid"), x["time"], x["px"], x["sz"], x["side"])


def merge(tape: list[dict], batch: list[dict]) -> list[dict]:
    """The tape (newest first) with the prints of `batch` (newest first) it does not hold yet; when a full batch has
    nothing in common with a non-empty tape, its oldest print is flagged gap_before. At most TAPE_MAX prints."""
    known = {_tkey(x) for x in tape}
    new = [dict(x) for x in batch if _tkey(x) not in known]
    if not new:
        return tape
    if tape and len(new) == len(batch) and len(batch) >= FULL_PAGE:
        new[-1]["gap_before"] = True
    merged = new + tape
    merged.sort(key=lambda r: r["time"], reverse=True)  # stable: same-ms prints keep the API's order
    return merged[:TAPE_MAX]


def _tape(coin: str, batch: list[dict]) -> dict:
    with _lock:
        t = _tapes.get(coin) or {"trades": [], "since": now_iso()}
        t["trades"] = merge(t["trades"], batch)
        t["read"] = time.time()
        _tapes[coin] = t
        while len(_tapes) > TAPES_MAX:
            del _tapes[min(_tapes, key=lambda k: _tapes[k]["read"])]
        return {"trades": list(t["trades"]), "since": t["since"]}


def _reset() -> None:  # tests
    with _lock:
        _tapes.clear()
        _resolved.clear()


def tape_view(trades: list[dict], limit: int, venue: str) -> dict:
    """The newest `limit` prints with the venue, last price, buy/sell size and their count."""
    rows = [{**x, "venue": venue, "notional": x["px"] * x["sz"]} for x in trades[:limit]]
    buy = sum(x["sz"] for x in rows if x["side"] == "buy")
    sell = sum(x["sz"] for x in rows if x["side"] == "sell")
    return {"trades": rows, "last": rows[0]["px"] if rows else None, "last_side": rows[0]["side"] if rows else None,
            "last_time": rows[0]["time"] if rows else None, "shown": len(rows), "buy_size": buy, "sell_size": sell,
            "buys": sum(1 for x in rows if x["side"] == "buy"), "sells": sum(1 for x in rows if x["side"] == "sell"),
            "gaps": sum(1 for x in rows if x.get("gap_before")),
            "px_decimals": decimals([x["px"] for x in rows]), "sz_decimals": decimals([x["sz"] for x in rows])}


def tas(sym: str, limit: int = 200, now: float | None = None) -> dict:
    if is_fixture(sym):
        trades = fixture_trades(now, TAPE_MAX)
        return {"symbol": fixtures.TICKER, "coin": fixtures.TICKER, "contract": fixtures.SECURITY["name"], "venue": FIX_VENUE,
                "dex": None, "hip3": False, "perp_id": None, "source": fixtures.SOURCE, "fixture": True, "ingested_at": None, "stale": False,
                "error": None, "prints": len(trades), "since": None, "refresh_s": 1, **tape_view(trades, limit, FIX_VENUE)}
    c = resolve(sym)
    r = hl.recent_trades(c["coin"])
    t = _tape(c["coin"], r["data"])
    return {**_meta(sym, c), "ingested_at": r["ingested_at"], "stale": r["stale"], "error": r["error"],
            "prints": len(t["trades"]), "since": t["since"], "refresh_s": hl.TRADES_TTL,
            **tape_view(t["trades"], limit, VENUE)}


# ------------------------------------------------------------------ fixtures (FICTIONAL, deterministic)

_fix_base: dict = {}


def _base() -> float:
    """DEMO3's last fixture close (so DOM/TAS sit where CHART ends), computed once a day."""
    d = date.today().isoformat()
    if d not in _fix_base:
        _fix_base.clear()
        _fix_base[d] = fixtures.bars()[-1]["close"]
    return _fix_base[d]


def _fix_bid(sec: int, base: float) -> float:
    """Best bid of second `sec`: a slow deterministic drift around the base, on the tick grid."""
    mid = base * (1 + 0.004 * math.sin(sec / 47) + 0.0008 * math.sin(sec / 13))
    return round(math.floor(mid / FIX_TICK) * FIX_TICK, 2)


def fixture_book(now: float | None = None, base: float | None = None) -> dict:
    """A synthetic 20-level book for second `now` (same second → same book). Each price level keeps its size for a few
    seconds (its own period), so only some levels change from one second to the next, as in a real book; a level whose
    cents fall on the minute's wall slot carries a wall (7× size)."""
    sec = int(time.time() if now is None else now)
    base = _base() if base is None else base
    bb = _fix_bid(sec, base)
    slot = (sec // 60) % 17
    side = []
    for flag, start, step in ((1, bb, -FIX_TICK), (2, bb + FIX_TICK, FIX_TICK)):
        levels = []
        for i in range(DEPTH_MAX):
            px = round(start + i * step, 2)
            cents = int(round(px * 100))
            period = 2 + cents % 6
            rng = random.Random(cents * 1009 + (sec // period) * 7 + flag)
            lots = max(1, round(rng.lognormvariate(1.6, 0.7)))
            if cents % 17 == slot:
                lots *= 7
            levels.append({"px": px, "sz": float(lots * 100), "n": rng.randint(1, 4 + lots // 3)})
        side.append(levels)
    return {"time": sec * 1000, "bids": side[0], "asks": side[1]}


def fixture_trades(now: float | None = None, limit: int = TAPE_MAX, base: float | None = None) -> list[dict]:
    """Synthetic prints up to second `now`, newest first (same second → same tape): buys at the ask, sells at the bid."""
    sec = int(time.time() if now is None else now)
    base = _base() if base is None else base
    out: list[dict] = []
    s = sec
    while len(out) < limit and s > sec - 3600:
        rng = random.Random(s * 7919 + 17)
        batch = []
        for i in range(rng.choice((0, 0, 0, 1, 1, 2, 3))):
            buy = rng.random() < 0.5 + 0.25 * math.sin(s / 23)
            bid = _fix_bid(s, base)
            batch.append({"time": s * 1000 + rng.randrange(1000), "px": round(bid + FIX_TICK, 2) if buy else bid,
                          "sz": float(100 * max(1, round(rng.lognormvariate(0.6, 0.9)))), "side": "buy" if buy else "sell",
                          "tid": s * 10 + i})
        batch.sort(key=lambda r: r["time"], reverse=True)
        out.extend(batch)
        s -= 1
    return out[:limit]


# ------------------------------------------------------------------ routes

def _int(raw, default: int, lo: int, hi: int) -> int:
    if raw in (None, ""):
        return default
    try:
        v = int(raw)
    except (TypeError, ValueError):
        raise ValueError(f"número inteiro esperado: {raw!r} / integer expected: {raw!r}") from None
    return max(lo, min(hi, v))


def h_dom(q, sym):
    g = (q.get("group") or "").strip()
    sig = None if g in ("", "0", "full") else _int(g, 0, 0, 99)
    from . import mt5feed  # B3 symbols: the book of the user's MetaTrader 5 when it is open and logged in
    if not is_fixture(sym) and mt5feed.serves(sym):
        return mt5feed.book(sym, _int(q.get("depth"), DEPTH_MAX, 1, DEPTH_MAX), strict=True)
    return dom(sym, _int(q.get("depth"), DEPTH_MAX, 1, DEPTH_MAX), sig)


def h_tas(q, sym):
    from . import mt5feed  # B3 symbols: the prints of the user's MetaTrader 5 when it is open and logged in
    if not is_fixture(sym) and mt5feed.serves(sym):
        return mt5feed.tas(sym, _int(q.get("limit"), 200, 1, TAPE_MAX), strict=True)
    return tas(sym, _int(q.get("limit"), 200, 1, TAPE_MAX))


ROUTES_GET = [
    (r"^/api/dom/([A-Za-z0-9._\-]+)$", h_dom),
    (r"^/api/tas/([A-Za-z0-9._\-]+)$", h_tas),
]
