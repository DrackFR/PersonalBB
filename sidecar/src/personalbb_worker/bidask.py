"""Best bid / ask of a security for the security header (shell/sechead.ts), where a free, keyless source publishes one.

  crypto  BTC-USD.CRYPTO, BTC.CR  → Coinbase Exchange ticker (api.exchange.coinbase.com/products/<BASE>-<QUOTE>/ticker)
  perps   HL-BTC.PERP, XYZ-NVDA…  → Hyperliquid's book, top level (orderbook.py, the book behind DOM)
  FX      USDBRL, EURUSD_X.YF…    → AwesomeAPI (economia.awesomeapi.com.br/last/<B>-<Q>): contributors' bid / ask
  US      AAPL.US, BRK-B.US       → Alpaca's free IEX feed (sources/alpaca.py; needs the user's free Alpaca key): IEX's own
                                    top of book, not the consolidated NBBO — the source says "Alpaca (IEX)". Without a key the
                                    answer carries no prices and a note saying where to save one.
Any other security (B3, the other exchanges, macro series) is refused: no free source the worker can read gives its book,
and nothing is ever estimated. (Keyless US sources were tried: Nasdaq's quote data refuses Python's HTTP client with 403,
checked 2026-11-26; Cboe's delayed quotes sit behind a bot wall.) Answers are kept 15 s per security (the header asks every 20 s while it is on screen). Read-only, no state.
"""

import re
import threading
import time
from datetime import datetime, timezone

from .net import get_json, now_iso

MEMO_S = 15
MEMO_MAX = 200
COINBASE = "Coinbase Exchange"
AWESOME = "AwesomeAPI (economia.awesomeapi.com.br)"
HL = "Hyperliquid"
FX_ALIASES = {"DOLAR": "USDBRL", "PTAX": "USDBRL", "EURO": "EURBRL"}

_memo: dict = {}
_lock = threading.Lock()


class Unsupported(ValueError):
    """No free source publishes this security's book."""


# ------------------------------------------------------------------ the security

def kind_of(sec: str) -> tuple[str, str]:
    """(kind, symbol) of a security id: ("crypto", "BTC-USD"), ("perp", "HL-BTC.PERP"), ("fx", "USDBRL").
    Raises Unsupported for any other."""
    s = sec.strip().upper()
    if s.endswith(".PERP"):
        return "perp", s
    m = re.fullmatch(r"([A-Z0-9]{2,10})(?:-([A-Z]{3,4}))?\.(?:CRYPTO|CR)", s)
    if m:
        return "crypto", f"{m.group(1)}-{m.group(2) or 'USD'}"
    m = re.fullmatch(r"([A-Z]{6})(?:_X\.YF|\.FX)?", s)
    if m and re.fullmatch(r"[A-Z]{3}[A-Z]{3}", m.group(1)) and (s.endswith((".FX", "_X.YF")) or m.group(1)[3:] in ("BRL", "USD", "EUR")):
        return "fx", m.group(1)
    if s in FX_ALIASES:
        return "fx", FX_ALIASES[s]
    if re.fullmatch(r"[A-Z][A-Z0-9-]{0,9}\.US", s):
        return "us", s
    raise Unsupported(f"sem fonte gratuita de compra / venda para {sec} / no free bid / ask source for {sec}")


# ------------------------------------------------------------------ parsers (pure)

def _num(x) -> float | None:
    if x is None:
        return None
    if isinstance(x, (int, float)):
        return float(x) if x == x else None
    t = str(x).replace("$", "").replace(",", "").strip()
    if not t or t.upper() in ("N/A", "NA", "--"):
        return None
    try:
        return float(t)
    except ValueError:
        return None


def parse_coinbase(d: dict) -> dict:
    return {"bid": _num(d.get("bid")), "ask": _num(d.get("ask")), "bid_size": None, "ask_size": None,
            "time": d.get("time"), "source": COINBASE, "note": None}


def parse_awesome(d: dict, pair: str) -> dict:
    row = d.get(pair) or {}
    ts = _num(row.get("timestamp"))
    at = datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z") if ts else None
    if not row:
        return {"bid": None, "ask": None, "time": None, "source": AWESOME, "note": "par não cotado pela fonte / pair not quoted by the source"}
    return {"bid": _num(row.get("bid")), "ask": _num(row.get("ask")), "bid_size": None, "ask_size": None, "time": at, "source": AWESOME, "note": None}


# ------------------------------------------------------------------ fetch

def _fetch(kind: str, sym: str) -> dict:
    if kind == "us":
        from .sources import alpaca
        if not alpaca.has_key():
            return {"bid": None, "ask": None, "bid_size": None, "ask_size": None, "time": None, "source": alpaca.LABEL, "note": alpaca.NO_KEY}
        return alpaca.latest_quote(sym)
    if kind == "crypto":
        return parse_coinbase(get_json(f"https://api.exchange.coinbase.com/products/{sym}/ticker", "Coinbase", timeout=10))
    if kind == "fx":
        b, q = sym[:3], sym[3:]
        return parse_awesome(get_json(f"https://economia.awesomeapi.com.br/last/{b}-{q}", "AwesomeAPI", timeout=10), sym)
    from . import orderbook  # the DOM's book (Hyperliquid); its own cache paces the requests
    d = orderbook.dom(sym, depth=1)
    bids, asks = d.get("bids") or [], d.get("asks") or []
    return {"bid": d.get("best_bid"), "ask": d.get("best_ask"), "bid_size": bids[0]["sz"] if bids else None, "ask_size": asks[0]["sz"] if asks else None,
            "time": _iso_ms(d.get("time")) or d.get("ingested_at"), "source": d.get("source") or HL, "note": d.get("error")}


def _iso_ms(x) -> str | None:
    """An epoch in milliseconds (Hyperliquid's book time) as ISO UTC; strings pass."""
    if isinstance(x, (int, float)) and x > 0:
        return datetime.fromtimestamp(x / 1000, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    return x if isinstance(x, str) else None


def bidask(sec: str, now: float | None = None) -> dict:
    from . import mt5feed  # B3 symbols from the user's MetaTrader 5 first, when it is open and logged in
    mt = mt5feed.bidask(sec)
    if mt:
        return mt
    kind, sym = kind_of(sec)
    t0 = time.time() if now is None else now
    key = sec.strip().upper()
    with _lock:
        hit = _memo.get(key)
        if hit and t0 - hit[0] < MEMO_S:
            return hit[1]
    out = {"security": key, "kind": kind, **_fetch(kind, sym), "ingested_at": now_iso()}
    with _lock:
        _memo[key] = (t0, out)
        if len(_memo) > MEMO_MAX:
            _memo.pop(next(iter(_memo)))
    return out


def h_bidask(q, sec):
    return bidask(sec)


ROUTES_GET = [
    (r"^/api/bidask/([A-Za-z0-9._\-=^]{1,40})$", h_bidask),
]
