"""StockTwits public API (api.stocktwits.com/api/2; keyless, unofficial use — personal use only, never redistributed).

Endpoints (JSON):
  GET /api/2/streams/symbol/<SYMBOL>.json[?max=<id>]   the latest 30 messages of a symbol's stream, newest first;
                                                       max= pages back (messages with id < max). cursor.max is the
                                                       next page's value, cursor.more whether there is one.
  GET /api/2/trending/symbols.json                     the symbols trending now (trending_score, watchlist_count).

What is kept: for a message only its id, the symbol of the stream, created_at and the author's own Bullish / Bearish
label (entities.sentiment.basic; most messages carry none). The message body, the user, the links and the trending
summaries (StockTwits' editorial text) are dropped here, in the parser, and are never stored or shown.

US listings and ADRs only (a B3 symbol such as PETR4.SA answers 404). No documented rate limit and no limit headers:
calls are paced (net.MIN_INTERVAL) and the caller (socialfeed.py) keeps an hourly budget. The default worker User-Agent
is sent (a browser one gets the Cloudflare challenge page).
"""

import re
import urllib.parse

from .. import net
from ..net import SourceError

SOURCE = "StockTwits"
URL = "https://stocktwits.com/"
BASE = "https://api.stocktwits.com/api/2"
PER_PAGE = 30

net.MIN_INTERVAL.setdefault(SOURCE, 2.0)

LABELS = {"Bullish": 1, "Bearish": -1}
_SYMBOL = re.compile(r"^[A-Z][A-Z0-9]{0,5}(\.[A-Z])?$")  # AAPL, BRK.B, PBR.A (class after a dot)


def valid_symbol(symbol: str) -> bool:
    """A US-style symbol the stream endpoint takes (crypto pairs such as BTC.X are left out: no equity behind them)."""
    s = (symbol or "").upper()
    return bool(_SYMBOL.match(s)) and not s.endswith(".X")


def _check(payload) -> dict:
    if not isinstance(payload, dict):
        raise SourceError(SOURCE, "resposta não é um objeto JSON / response is not a JSON object")
    resp = payload.get("response") or {}
    status = resp.get("status") if isinstance(resp, dict) else None
    if status not in (None, 200):
        errs = payload.get("errors") or []
        msg = "; ".join(str(e.get("message")) for e in errs if isinstance(e, dict) and e.get("message")) or f"status {status}"
        raise SourceError(SOURCE, f"StockTwits recusou: {msg} / StockTwits refused: {msg}", status if isinstance(status, int) else None)
    return payload


def parse_stream(payload, symbol: str | None = None) -> dict:
    """{symbol, messages: [{id, symbol, at, label}], cursor: {more, max}} — the body is dropped. label: 1 Bullish, -1
    Bearish, 0 none. SourceError when the shape changed."""
    d = _check(payload)
    msgs = d.get("messages")
    if not isinstance(msgs, list):
        raise SourceError(SOURCE, "formato do stream mudou (sem 'messages') / stream format changed (no 'messages')")
    sym = ((d.get("symbol") or {}).get("symbol") if isinstance(d.get("symbol"), dict) else None) or symbol or ""
    sym = sym.upper()
    out = []
    for m in msgs:
        if not isinstance(m, dict) or not isinstance(m.get("id"), int) or not isinstance(m.get("created_at"), str):
            raise SourceError(SOURCE, "formato do stream mudou (mensagem sem id/created_at) / stream format changed (message without id/created_at)")
        ent = m.get("entities") if isinstance(m.get("entities"), dict) else {}
        sent = ent.get("sentiment") if isinstance(ent.get("sentiment"), dict) else {}
        out.append({"id": m["id"], "symbol": sym, "at": m["created_at"], "label": LABELS.get(sent.get("basic"), 0)})
    cur = d.get("cursor") if isinstance(d.get("cursor"), dict) else {}
    return {"symbol": sym, "messages": out, "cursor": {"more": bool(cur.get("more")), "max": cur.get("max")}}


def parse_trending(payload) -> list[dict]:
    """[{symbol, title, score, watchlist, kind}] in the order given — the trending summaries are dropped."""
    d = _check(payload)
    syms = d.get("symbols")
    if not isinstance(syms, list):
        raise SourceError(SOURCE, "formato de trending mudou (sem 'symbols') / trending format changed (no 'symbols')")
    out = []
    for s in syms:
        if not isinstance(s, dict) or not isinstance(s.get("symbol"), str):
            continue
        score = s.get("trending_score")
        wl = s.get("watchlist_count")
        out.append({"symbol": s["symbol"].upper(), "title": s.get("title") if isinstance(s.get("title"), str) else None,
                    "score": float(score) if isinstance(score, (int, float)) and not isinstance(score, bool) else None,
                    "watchlist": int(wl) if isinstance(wl, int) and not isinstance(wl, bool) else None,
                    "kind": s.get("instrument_class") if isinstance(s.get("instrument_class"), str) else None})
    return out


def stream(symbol: str, max_id: int | None = None) -> dict:
    """One page (30 messages) of a symbol's stream, newest first; max_id pages back. LookupError for an unknown symbol."""
    sym = (symbol or "").upper()
    if not valid_symbol(sym):
        raise ValueError(f"símbolo inválido para o StockTwits: {symbol} / invalid StockTwits symbol: {symbol}")
    url = f"{BASE}/streams/symbol/{urllib.parse.quote(sym, safe='.-')}.json"
    if max_id:
        url += f"?max={int(max_id)}"
    try:
        payload = net.get_json(url, SOURCE, timeout=20, headers={"Accept": "application/json"})
    except SourceError as e:
        if e.status == 404:
            raise LookupError(f"{sym}: símbolo sem stream no StockTwits / {sym}: no StockTwits stream for this symbol") from None
        raise
    return parse_stream(payload, sym)


def trending() -> list[dict]:
    return parse_trending(net.get_json(f"{BASE}/trending/symbols.json", SOURCE, timeout=20, headers={"Accept": "application/json"}))


def test() -> str:
    """Small live check for SOURCES and the canary: one stream page and the trending list."""
    d = stream("AAPL")
    if not d["messages"]:
        raise SourceError(SOURCE, "stream de AAPL sem mensagens / AAPL stream has no messages")
    labelled = sum(1 for m in d["messages"] if m["label"])
    tr = trending()
    return f"AAPL: {len(d['messages'])} mensagens ({labelled} com rótulo), última {d['messages'][0]['at']} · {len(tr)} em alta"
