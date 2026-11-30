"""Crypto daily candles from exchanges' public market-data APIs (no key).

Routing by quote currency: USD/EUR/GBP/USDC pairs -> Coinbase Exchange
(fallback Kraken, then Binance); USDT/CAD/JPY/CHF/AUD -> Binance (fallback Kraken, then Coinbase);
BRL/other -> Binance (fallback Coinbase). Kraken serves at most the last 720 daily candles.
Candles are UTC calendar days and markets trade 24/7, so returns are
annualised with 365 periods. The current day's candle is partial.
Exchange terms for storing public market data were not reviewed here; data stays
local and is labelled with its exchange.
"""

import time
from datetime import datetime, timedelta, timezone

from .. import store
from ..net import SourceError, get_json, now_iso
from . import kraken

TTL = 120  # seconds between refreshes of the latest candles
NAMES = {
    "BTC": "Bitcoin", "ETH": "Ethereum", "SOL": "Solana", "XRP": "XRP", "ADA": "Cardano", "DOGE": "Dogecoin",
    "BNB": "BNB", "AVAX": "Avalanche", "LINK": "Chainlink", "DOT": "Polkadot", "LTC": "Litecoin", "MATIC": "Polygon",
    "TRX": "TRON", "TON": "Toncoin", "SHIB": "Shiba Inu", "USDT": "Tether", "USDC": "USD Coin",
}
COINBASE_QUOTES = {"USD", "EUR", "GBP", "USDC"}


def normalize(sym: str) -> str:
    """'BTC' -> 'BTC-USD'; 'btcbrl' / 'BTC-BRL' -> 'BTC-BRL'."""
    s = sym.upper().replace("/", "-")
    if "-" in s:
        return s
    for q in ("USDT", "USDC", "BRL", "USD", "EUR", "GBP"):
        if s.endswith(q) and len(s) > len(q):
            return f"{s[:-len(q)]}-{q}"
    return f"{s}-USD"


def _coinbase(pair: str, since: datetime) -> list[tuple]:
    out = []
    end = datetime.now(timezone.utc)
    while end > since:
        start = max(since, end - timedelta(days=299))
        url = (f"https://api.exchange.coinbase.com/products/{pair}/candles?granularity=86400"
               f"&start={start.strftime('%Y-%m-%dT%H:%M:%SZ')}&end={end.strftime('%Y-%m-%dT%H:%M:%SZ')}")
        rows = get_json(url, "Coinbase")
        if not rows:
            break
        for t, low, high, op, close, vol in rows:
            out.append((datetime.fromtimestamp(t, timezone.utc).date().isoformat(), op, high, low, close, vol))
        end = start
    return out


def _binance(pair: str, since: datetime) -> list[tuple]:
    base, quote = pair.split("-")
    days = min(1000, (datetime.now(timezone.utc) - since).days + 2)
    rows = get_json(f"https://api.binance.com/api/v3/klines?symbol={base}{quote}&interval=1d&limit={days}", "Binance")
    return [(datetime.fromtimestamp(r[0] / 1000, timezone.utc).date().isoformat(), float(r[1]), float(r[2]),
             float(r[3]), float(r[4]), float(r[5])) for r in rows]


def refresh(sec_id: str, pair: str, years: int = 3) -> str:
    """Upsert daily candles for pair under sec_id; returns the exchange used."""
    key = f"crypto:{pair}"
    cached = store.kv_get(key)
    if cached:
        epoch, venue = cached.split("|")
        if time.time() - float(epoch) < TTL:
            return venue
    last = store.one("SELECT MAX(date) AS d FROM price_bar WHERE ticker=?", (sec_id,))["d"]
    since = (datetime.fromisoformat(last).replace(tzinfo=timezone.utc) - timedelta(days=3)) if last \
        else datetime.now(timezone.utc) - timedelta(days=365 * years)
    quote = pair.split("-")[1]
    if quote in COINBASE_QUOTES:
        order = [("Coinbase", _coinbase), ("Kraken", kraken.candles), ("Binance", _binance)]
    elif quote in kraken.QUOTES:  # USDT, CAD, JPY, CHF, AUD
        order = [("Binance", _binance), ("Kraken", kraken.candles), ("Coinbase", _coinbase)]
    else:  # BRL and the rest: Kraken lists no BRL pairs
        order = [("Binance", _binance), ("Coinbase", _coinbase)]
    errors = []
    for venue, fn in order:
        try:
            rows = fn(pair, since)
        except SourceError as e:
            errors.append(str(e))
            continue
        if not rows:
            errors.append(f"{venue}: par {pair} sem dados")
            continue
        ingested = now_iso()
        conn = store.db()
        conn.executemany("INSERT OR REPLACE INTO price_bar VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                         [(sec_id, d, o, h, l, c, v, None, None, venue, ingested) for d, o, h, l, c, v in rows])
        conn.commit()
        store.kv_set(key, f"{time.time()}|{venue}")
        return venue
    raise SourceError(order[0][0], "; ".join(errors))


def search(term: str) -> list[dict]:
    t = term.upper()
    return [{"ticker": f"{sym}-USD.CRYPTO", "name": f"{name} (cripto, USD)"} for sym, name in NAMES.items()
            if sym.startswith(t) or name.upper().startswith(t)][:6]


def brapi_bars(pair: str, years: int) -> list[dict]:
    from . import brapi_mfx

    coin, currency = pair.split("-")
    now = datetime.now(timezone.utc)
    start = (now - timedelta(days=365 * years)).date().isoformat()
    data = brapi_mfx.coin_data(coin, currency, startDate=start, endDate=now.date().isoformat(), interval="1d")
    output = {}
    for row in data.get("historicalDataPrice") or []:
        try:
            day = datetime.fromtimestamp(row["date"], timezone.utc).date().isoformat()
        except (ValueError, OverflowError, OSError, TypeError):
            continue
        close = brapi_mfx.positive(row.get("close"))
        if close and start <= day <= now.date().isoformat():
            output[day] = {**{k: row.get(k) for k in ("open", "high", "low", "volume")},
                           "date": day, "close": close, "adj_close": close, "source": "brapi",
                           "ingested_at": data["ingested_at"]}
    return [output[d] for d in sorted(output)]


def quote(pair: str, fallback=None) -> dict:
    from .. import brapifirst
    from . import brapi_mfx, coingecko

    coin, currency = pair.split("-")

    def primary():
        row = brapi_mfx.coin_data(coin, currency)
        return {"price": brapi_mfx.positive(row.get("regularMarketPrice")), "time": row["regularMarketTime"],
                "change_pct": row.get("regularMarketChangePercent"), "market_cap": row.get("marketCap"),
                "volume": row.get("regularMarketVolume"), "source": "brapi", "ingested_at": row["ingested_at"]}

    def secondary():
        try:
            row = coingecko.profile(coin, currency) or {}
        except SourceError:
            row = {}
        if price := brapi_mfx.positive(row.get("price")):
            return {"price": price, "source": "CoinGecko", "market_cap": row.get("mcap"), "volume": row.get("volume")}
        return fallback() if fallback else {"price": None, "source": "CoinGecko"}

    return brapifirst.prefer(primary, secondary, what=pair, usable=lambda q: bool(q["price"]))
