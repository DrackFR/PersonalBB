"""Alpaca Market Data (ALPACA_API_KEY_ID + ALPACA_API_SECRET_KEY): latest bid / ask of a US stock for the security header.

The free Basic plan reads the IEX feed only: IEX's own top of book, not the consolidated NBBO of every US exchange (that is
the paid SIP feed). IEX carries a small share of US volume, so its quote can sit wider than the national best bid / offer,
and outside IEX's session (09:30-16:00 New York) the last quote of the day stays. The header says "Alpaca (IEX)" so the
quote is never read as the consolidated one. Keys go in the APCA-API-KEY-ID / APCA-API-SECRET-KEY headers, never in the URL.
Free plan limit: 200 calls a minute (Alpaca docs); bidask.py keeps each answer 15 s.
"""

import urllib.parse

from .. import config
from ..net import SourceError, get_json

SOURCE = "Alpaca"
LABEL = "Alpaca (IEX)"
BASE = "https://data.alpaca.markets/v2"
FEED = "iex"
NO_KEY = ("sem chave Alpaca — salve ALPACA_API_KEY_ID e ALPACA_API_SECRET_KEY em SOURCES (plano gratuito) / "
          "no Alpaca key — save ALPACA_API_KEY_ID and ALPACA_API_SECRET_KEY in SOURCES (free plan)")


def has_key() -> bool:
    return bool(config.ALPACA_API_KEY_ID and config.ALPACA_API_SECRET_KEY)


def symbol_of(sec: str) -> str:
    """PersonalBB id -> Alpaca symbol: 'AAPL.US' -> 'AAPL', 'BRK-B.US' -> 'BRK.B'."""
    s = sec.strip().upper()
    if s.endswith(".US"):
        s = s[:-3]
    return s.replace("-", ".")


def _num(x) -> float | None:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and x == x else None


def parse_quote(d: dict) -> dict:
    """{"symbol": "AAPL", "quote": {"bp": 1.0, "bs": 2, "ap": 1.1, "as": 3, "t": "2026-11-26T15:00:00.1Z", ...}} -> header shape.
    A zero price is Alpaca's "no side" (an empty book outside the session): shown as missing, never as 0."""
    q = d.get("quote") or {}
    bid, ask = _num(q.get("bp")), _num(q.get("ap"))
    t = q.get("t") if isinstance(q.get("t"), str) else None
    if t and "." in t:
        t = t.split(".")[0] + "Z"
    note = None if (bid or ask) else "sem cotação IEX agora / no IEX quote right now"
    return {"bid": bid or None, "ask": ask or None, "bid_size": _num(q.get("bs")) if bid else None, "ask_size": _num(q.get("as")) if ask else None,
            "time": t, "source": LABEL, "note": note}


def latest_quote(sec: str) -> dict:
    if not has_key():
        raise SourceError(SOURCE, NO_KEY)
    sym = symbol_of(sec)
    url = f"{BASE}/stocks/{urllib.parse.quote(sym, safe='.')}/quotes/latest?feed={FEED}"
    try:
        d = get_json(url, SOURCE, timeout=10, headers={"APCA-API-KEY-ID": config.ALPACA_API_KEY_ID,
                                                       "APCA-API-SECRET-KEY": config.ALPACA_API_SECRET_KEY})
    except SourceError as e:
        if e.status in (401, 403):
            raise SourceError(SOURCE, "chave Alpaca recusada (confira Key ID e Secret) / Alpaca key refused (check the Key ID and Secret)", e.status) from e
        raise
    return parse_quote(d if isinstance(d, dict) else {})


def test() -> str:
    q = latest_quote("AAPL.US")
    return f"AAPL bid {q['bid']} / ask {q['ask']} ({LABEL}, {q['time'] or '?'})"
