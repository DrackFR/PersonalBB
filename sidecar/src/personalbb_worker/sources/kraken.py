"""Kraken public market data (REST, no key): daily candles and the 24 h ticker.

Pairs use our crypto ids (BTC-USD, ETH-EUR, DOGE-USD); Kraken's own names differ (XBT for bitcoin, XDG for
dogecoin, XXBTZUSD as the canonical key), so /0/public/AssetPairs is cached for a week and indexed by wsname
("XBT/USD") with the aliases folded back to our symbols. Quotes Kraken lists include USD, EUR, GBP, USDT,
USDC, CAD, JPY, CHF and AUD (no BRL).

Limit: /0/public/OHLC returns at most the 720 most recent candles of an interval; `since` only trims that
window, it cannot page further back. Daily history is therefore ~720 days (about two years): ask Coinbase or
Binance for older history. Candles are UTC calendar days and the last one is the current, partial day (same
convention as crypto._coinbase). Kraken answers errors with HTTP 200 and {"error": [...]}: raised as SourceError.
Public endpoints allow roughly one call per second (the module registers a 1 s gap in net.MIN_INTERVAL).
"""

import urllib.parse
from datetime import datetime, timezone

from .. import kvcache, net
from ..net import SourceError, get_json, now_iso

SOURCE = "Kraken"
BASE = "https://api.kraken.com/0/public"
PAIRS_TTL = 7 * 86400
QUOTES = ("USD", "EUR", "GBP", "USDT", "USDC", "CAD", "JPY", "CHF", "AUD")
# Kraken asset code -> our symbol (and back): the only base/quote names that differ in wsname.
ALIASES = {"XBT": "BTC", "XDG": "DOGE"}
_REVERSE = {v: k for k, v in ALIASES.items()}
MAX_CANDLES = 720

net.MIN_INTERVAL.setdefault(SOURCE, 1.0)


def _result(d):
    """The payload's "result", or SourceError for Kraken's {"error": [...]} answers."""
    if not isinstance(d, dict):
        raise SourceError(SOURCE, f"resposta inesperada: {str(d)[:120]} / unexpected response: {str(d)[:120]}")
    errs = d.get("error") or []
    if errs:
        raise SourceError(SOURCE, "; ".join(str(e) for e in errs)[:300])
    res = d.get("result")
    if not isinstance(res, dict):
        raise SourceError(SOURCE, f"resposta sem 'result': {str(d)[:120]} / response without 'result': {str(d)[:120]}")
    return res


def _ours(asset: str) -> str:
    return ALIASES.get(asset, asset)


def index_pairs(result: dict) -> dict:
    """AssetPairs result -> {"BTC-USD": [kraken key, altname, status]}. Darkpool (.d) pairs are skipped; an
    online pair wins over a delisted/limited one with the same name."""
    out: dict[str, list] = {}
    for key, p in result.items():
        ws = p.get("wsname") or ""
        if key.endswith(".d") or "/" not in ws:
            continue
        base, quote = ws.split("/", 1)
        ours = f"{_ours(base)}-{_ours(quote)}"
        status = p.get("status") or "online"
        if ours not in out or (out[ours][2] != "online" and status == "online"):
            out[ours] = [key, p.get("altname") or key, status]
    return out


def _pairs() -> dict:
    def fetch():
        return index_pairs(_result(get_json(f"{BASE}/AssetPairs", SOURCE)))
    data, _, _ = kvcache.cached("kraken:assetpairs", PAIRS_TTL, fetch)
    return data


def kraken_pair(pair: str) -> str:
    """Our pair ('BTC-USD') -> Kraken's altname ('XBTUSD'). Falls back to the alias rule when AssetPairs is
    unreachable; an unknown pair raises SourceError (Kraken does not list it)."""
    pair = pair.upper()
    if "-" not in pair:
        raise SourceError(SOURCE, f"par inválido: {pair} (use BASE-COTAÇÃO, ex.: BTC-USD) / invalid pair: {pair} (use BASE-QUOTE, e.g. BTC-USD)")
    try:
        table = _pairs()
    except SourceError:
        base, quote = pair.split("-", 1)
        return f"{_REVERSE.get(base, base)}{_REVERSE.get(quote, quote)}"
    hit = table.get(pair)
    if not hit:
        raise SourceError(SOURCE, f"par {pair} não listado na Kraken / pair {pair} not listed on Kraken")
    return hit[1]


def parse_ohlc(d: dict) -> list[tuple]:
    """OHLC payload -> [(iso date, open, high, low, close, volume)]; rows are
    [time, open, high, low, close, vwap, volume, count] with prices as strings."""
    res = _result(d)
    rows = next((v for k, v in res.items() if k != "last" and isinstance(v, list)), None)
    if rows is None:
        raise SourceError(SOURCE, "resposta OHLC sem candles / OHLC response without candles")
    return [(datetime.fromtimestamp(int(r[0]), timezone.utc).date().isoformat(), float(r[1]), float(r[2]),
             float(r[3]), float(r[4]), float(r[6])) for r in rows]


def candles(pair: str, since: datetime) -> list[tuple]:
    """Daily UTC candles from `since` (at most the last 720 days; see the module docstring), oldest first, in
    crypto._coinbase's shape: (iso date, open, high, low, close, volume in base units)."""
    if since.tzinfo is None:
        since = since.replace(tzinfo=timezone.utc)
    q = urllib.parse.urlencode({"pair": kraken_pair(pair), "interval": 1440, "since": int(since.timestamp()) - 86400})
    first = since.date().isoformat()
    return [r for r in parse_ohlc(get_json(f"{BASE}/OHLC?{q}", SOURCE)) if r[0] >= first]


def parse_ticker(d: dict, pair: str) -> dict:
    res = _result(d)
    t = next(iter(res.values()), None)
    if not t:
        raise SourceError(SOURCE, f"ticker vazio para {pair} / empty ticker for {pair}")
    last, opened = float(t["c"][0]), float(t["o"])
    return {"pair": pair.upper(), "price": last, "bid": float(t["b"][0]), "ask": float(t["a"][0]),
            "open": opened, "high24": float(t["h"][1]), "low24": float(t["l"][1]), "volume24": float(t["v"][1]),
            "vwap24": float(t["p"][1]), "trades24": int(t["t"][1]),
            "change_pct": (last / opened - 1) * 100 if opened else None,  # vs. today's open (00:00 UTC)
            "source": SOURCE, "ingested_at": now_iso()}


def ticker(pair: str) -> dict:
    """Last trade, best bid/ask, 24 h high/low/volume/VWAP and change since today's 00:00 UTC open."""
    q = urllib.parse.urlencode({"pair": kraken_pair(pair)})
    return parse_ticker(get_json(f"{BASE}/Ticker?{q}", SOURCE), pair)


def test() -> str:
    t = ticker("BTC-USD")
    return f"BTC-USD {t['price']:,.1f} · {len(_pairs())} pares"
