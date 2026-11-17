"""Intraday bars (not stored: refetched with a short cache).

  Brazil  -> brapi quote endpoint, `interval` 1m 2m 5m 15m 30m 60m 90m 1h
             (brapi OpenAPI enum; intraday needs a paid token)
  Crypto  -> Coinbase candles (1m 5m 15m 1h) for USD/EUR/GBP pairs, else Binance klines
             (any interval; USD pairs are quoted against USDT there and labelled so)
  US      -> Tiingo IEX (TIINGO_API_KEY): regular session, IEX-only volume; refreshed every
             US_TTL while trading (the free plan's hourly budget is small), US_CLOSED_TTL after;
             Yahoo when Tiingo fails (no key, budget, unknown symbol)
  YF      -> Yahoo Finance chart (SAP.DE, PPT.AX, ^N225…): Tiingo is US-only, so other exchanges never go there
  INDEX / CMDTY / FX (macroseries) -> refused with a message pointing to the daily chart

Times are Unix seconds (UTC); the UI shifts them to the display time zone.
"""

import json
import time
import urllib.parse

from . import config, markets, perps, store
from .net import SourceError, get_json
from .sources import tiingo, yahoo

INTERVALS = ("1m", "2m", "5m", "15m", "30m", "1h", "90m")
RANGES = {"1d": 86400, "5d": 5 * 86400, "1mo": 31 * 86400, "3mo": 92 * 86400}
TTL = 45
US_TTL, US_CLOSED_TTL = 150, 1800
_SECONDS = {"1m": 60, "2m": 120, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "90m": 5400}
_COINBASE = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600}


def _brapi(ticker: str, interval: str, range_: str) -> tuple[list, str]:
    if not config.BRAPI_TOKEN:
        raise SourceError("brapi", "intraday exige token brapi (plano pago) — salve em SOURCES / intraday requires a brapi token (paid plan) — save it in SOURCES")
    iv = "60m" if interval == "1h" else interval
    params = urllib.parse.urlencode({"range": range_, "interval": iv, "token": config.BRAPI_TOKEN})
    d = get_json(f"https://brapi.dev/api/quote/{urllib.parse.quote(ticker)}?{params}", "brapi")
    res = (d.get("results") or [{}])[0]
    bars = [{"time": b["date"], "open": b.get("open"), "high": b.get("high"), "low": b.get("low"), "close": b.get("close"),
             "volume": b.get("volume")} for b in res.get("historicalDataPrice") or [] if b.get("close") is not None]
    return bars, "brapi"


def _coinbase(pair: str, interval: str, seconds: int) -> list:
    g = _COINBASE[interval]
    end = int(time.time())
    start = end - seconds
    out = {}
    while end > start:
        s = max(start, end - g * 299)
        rows = get_json(f"https://api.exchange.coinbase.com/products/{pair}/candles?granularity={g}&start={s}&end={end}",
                        "Coinbase")
        if not rows:
            break
        for t, low, high, op, close, vol in rows:
            out[t] = {"time": t, "open": op, "high": high, "low": low, "close": close, "volume": vol}
        end = s
    return [out[t] for t in sorted(out)]


def _binance(symbol: str, interval: str, seconds: int) -> list:
    bi = {"2m": "1m", "90m": "1h"}.get(interval, interval)  # Binance has no 2m/90m: use the next finer step
    start = int((time.time() - seconds) * 1000)
    out = {}
    while True:
        rows = get_json(f"https://api.binance.com/api/v3/klines?symbol={symbol}&interval={bi}&startTime={start}&limit=1000",
                        "Binance")
        for r in rows:
            t = r[0] // 1000
            out[t] = {"time": t, "open": float(r[1]), "high": float(r[2]), "low": float(r[3]), "close": float(r[4]),
                      "volume": float(r[5])}
        if len(rows) < 1000:
            break
        start = rows[-1][0] + 1
    return [out[t] for t in sorted(out)]


def bars(sec_id: str, interval: str, range_: str) -> dict:
    if interval not in INTERVALS:
        raise ValueError(f"interval deve ser um de {', '.join(INTERVALS)} / interval must be one of {', '.join(INTERVALS)}")
    if range_ not in RANGES:
        raise ValueError(f"range intraday deve ser um de {', '.join(RANGES)} / intraday range must be one of {', '.join(RANGES)}")
    key = f"intraday:{sec_id}:{interval}:{range_}"
    cached = store.kv_get(key)
    if cached:
        c = json.loads(cached)
        if time.time() - c["epoch"] < c.get("ttl", TTL):
            return c["data"]
    r = markets.route(sec_id)
    if markets.is_macro(r):  # CDI, Brent, PTAX…: daily/monthly series only
        raise LookupError(f"intraday não disponível para {r.id}: série {'mensal' if r.id == 'IPCA.IDX' else 'diária'} "
                          f"— use o gráfico diário ({r.id} CHART) / "
                          f"intraday not available for {r.id}: {'monthly' if r.id == 'IPCA.IDX' else 'daily'} series "
                          f"— use the daily chart ({r.id} CHART)")
    note, ttl = None, TTL
    if r is None:
        data, source = _brapi(sec_id.upper(), interval, range_)
    elif r.market == "PERP":
        iv = {"1m": "1m", "5m": "5m", "15m": "15m", "30m": "30m", "60m": "1h", "1h": "1h"}.get(interval)
        if not iv:
            raise ValueError(f"intervalo {interval} não disponível para perpétuos / interval {interval} not available for perpetuals")
        data, source = perps.intraday(r.symbol, iv, RANGES[range_])
        note = "preço do próprio contrato (mark/negócios do perpétuo), 24 h"
    elif r.market == "CRYPTO":
        base, quote = r.symbol.split("-")
        if quote in ("USD", "EUR", "GBP") and interval in _COINBASE:
            data, source = _coinbase(r.symbol, interval, RANGES[range_]), "Coinbase"
        else:
            sym = base + ("USDT" if quote == "USD" else quote)
            data, source = _binance(sym, interval, RANGES[range_]), "Binance"
            if quote == "USD":
                note = "cotado em USDT na Binance"
    elif r.market == "YF":  # SAP.DE, PPT.AX, 7203.T, ^N225…: never Tiingo (US only — it answers HTTP 404)
        data, source = yahoo.intraday(r.symbol, interval, RANGES[range_]), yahoo.LABEL
        ttl = US_TTL
    elif r.market == "US":
        try:
            data, source = tiingo.intraday(r.symbol, interval, RANGES[range_]), "Tiingo IEX"
            note = "volume só da IEX (parcela do volume total dos EUA)"
        except SourceError as e:  # no key, budget spent, symbol Tiingo lacks: Yahoo, as the daily US fallback does
            try:
                data, source = yahoo.intraday(r.symbol.replace(".", "-"), interval, RANGES[range_]), yahoo.LABEL
            except (SourceError, ValueError) as e2:
                raise SourceError("Tiingo", f"{e}; Yahoo: {e2}") from e
            note = f"Tiingo indisponível ({e})"
        live = data and time.time() - data[-1]["time"] < 1800
        ttl = US_TTL if live else US_CLOSED_TTL
    else:
        raise LookupError(f"intraday não disponível para {r.id} ({r.market}) — use o gráfico diário ({r.id} CHART) / intraday not available for {r.id} ({r.market}) — use the daily chart ({r.id} CHART)")
    out = {"security": sec_id, "interval": interval, "range": range_, "bars": data, "source": source, "note": note,
           "fetched_at": time.time()}
    store.kv_set(key, json.dumps({"epoch": time.time(), "ttl": ttl, "data": out}))
    return out
