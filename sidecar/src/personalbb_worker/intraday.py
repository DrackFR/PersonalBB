"""Intraday bars (not stored: refetched with a short cache).

  Brazil  -> brapi quote endpoint, `interval` 1m 2m 5m 15m 30m 60m 90m 1h
             (brapi OpenAPI enum; intraday needs a paid token); without the token, or when brapi fails,
             Yahoo (PETR4.SA), delayed
  Crypto  -> Coinbase candles (1m 5m 15m 1h) for USD/EUR/GBP pairs, else Binance klines
             (any interval; USD pairs are quoted against USDT there and labelled so)
  US      -> Tiingo IEX (TIINGO_API_KEY): regular session, IEX-only volume; refreshed every
             US_TTL while trading (the free plan's hourly budget is small), US_CLOSED_TTL after;
             Yahoo when Tiingo fails (no key, budget, unknown symbol)
  YF      -> Yahoo Finance chart (SAP.DE, PPT.AX, ^N225…): Tiingo is US-only, so other exchanges never go there
  INDEX / CMDTY / FX (macroseries) -> Yahoo's symbol of the same thing (YAHOO_MACRO: IBOV ^BVSP, USDBRL BRL=X, Brent
             BZ=F…), labelled; an accumulated rate or a monthly series (CDI, Selic, IPCA) has no intraday: refused
A range ending in "x" (1dx, 5dx) asks for the extended session too (US, Yahoo only: pre-market and after hours).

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
# macroseries ids with an intraday market on Yahoo (the continuous future or the spot rate, not the daily fixing the
# daily chart draws: the note says so)
YAHOO_MACRO = {"IBOV.IDX": ("^BVSP", None), "USDBRL.FX": ("BRL=X", "dólar à vista (Yahoo), não a PTAX / spot dollar (Yahoo), not the PTAX fixing"),
               "EURBRL.FX": ("EURBRL=X", "euro à vista (Yahoo), não a PTAX / spot euro (Yahoo), not the PTAX fixing"),
               "BRENT.CMD": ("BZ=F", "futuro contínuo BZ=F / continuous future BZ=F"),
               "WTI.CMD": ("CL=F", "futuro contínuo CL=F / continuous future CL=F"),
               "GOLD.CMD": ("GC=F", "futuro contínuo GC=F / continuous future GC=F")}
DELAYED = "Yahoo, atraso de ~15 min / Yahoo, ~15 min delayed"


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


def _extended(symbol: str, interval: str, range_: str) -> list[dict]:
    """Yahoo bars with the pre-market and after-hours sessions (US symbols)."""
    iv, rng = yahoo.INTRADAY[interval], yahoo._INTRADAY_RANGE[RANGES[range_]]
    d = yahoo._get(f"/v8/finance/chart/{urllib.parse.quote(symbol, safe='')}",
                   {"range": rng, "interval": iv, "includePrePost": "true"}, symbol)
    return yahoo.parse_intraday(d, symbol)


def _brazil(sec: str, interval: str, range_: str) -> tuple[list, str, str | None]:
    """(bars, source, note): brapi when its paid token answers, else Yahoo's delayed bars of the same security."""
    sym = sec if sec.startswith("^") else f"{sec}.SA"
    if config.MODE == "fixtures":
        data, source = _brapi(sec, interval, range_)
        return data, source, None
    err = None
    if config.BRAPI_TOKEN:
        try:
            data, source = _brapi(sec, interval, range_)
            if data:
                return data, source, None
            err = "brapi sem barras / brapi has no bars"
        except SourceError as e:
            err = str(e)
    try:
        data = yahoo.intraday(sym, interval, RANGES[range_])
    except (SourceError, ValueError) as e:
        raise SourceError("brapi / Yahoo", f"{err or 'sem token brapi / no brapi token'}; Yahoo: {e}") from e
    return data, yahoo.LABEL, DELAYED + (f" (brapi: {err})" if err else "")


# TSSTORE (PL-1) read hook: with `stored=True` (GET /api/bars/<id>?stored=1) the source's bars are extended with older
# bars kept by the local time-series store (tsstore.extend_intraday: source first, store only for what the source no
# longer serves, each bar labelled `origin`). STORE_HOOK = False, or the TSSTORE setting read_hook off, disables it.
STORE_HOOK = True


def bars(sec_id: str, interval: str, range_: str, stored: bool = False) -> dict:
    out = fetch(sec_id, interval, range_)
    if stored and STORE_HOOK:
        from . import tsstore
        if tsstore.settings().get("read_hook", True):
            ext = out.get("range", range_).lower().rstrip("x")
            return tsstore.extend_intraday(out, RANGES.get(ext, 86400))
    return out


def fetch(sec_id: str, interval: str, range_: str, mt5: bool = True, keep: bool = True) -> dict:
    """The source's bars. mt5=False skips the user's MetaTrader 5 terminal; keep=False reads the kv cache but never
    writes it (the TSSTORE collector: its answers go to the store, not into personalbb.sqlite)."""
    range_ = range_.lower()
    ext = range_.endswith("x")
    range_ = range_[:-1] if ext else range_
    if interval not in INTERVALS:
        raise ValueError(f"interval deve ser um de {', '.join(INTERVALS)} / interval must be one of {', '.join(INTERVALS)}")
    if range_ not in RANGES:
        raise ValueError(f"range intraday deve ser um de {', '.join(RANGES)} / intraday range must be one of {', '.join(RANGES)}")
    from . import mt5feed  # B3: the user's MetaTrader 5 first (real time, longer history); never stored in kv
    mt = None if ext or not mt5 else mt5feed.intraday(sec_id, interval, RANGES[range_])
    if mt:
        return {**mt, "range": range_}
    key = f"intraday:{sec_id}:{interval}:{range_}{'x' if ext else ''}"
    cached = store.kv_get(key)
    if cached:
        c = json.loads(cached)
        if time.time() - c["epoch"] < c.get("ttl", TTL):
            return c["data"]
    r = markets.route(sec_id)
    macro = YAHOO_MACRO.get(r.id) if markets.is_macro(r) else None
    if markets.is_macro(r) and not macro:  # CDI, Selic, IPCA: daily or monthly series only
        raise LookupError(f"intraday não disponível para {r.id}: série {'mensal' if r.id == 'IPCA.IDX' else 'diária'} "
                          f"— use o gráfico diário ({r.id} CHART) / "
                          f"intraday not available for {r.id}: {'monthly' if r.id == 'IPCA.IDX' else 'daily'} series "
                          f"— use the daily chart ({r.id} CHART)")
    note, ttl = None, TTL
    if macro:
        data, source, note, ttl = yahoo.intraday(macro[0], interval, RANGES[range_]), yahoo.LABEL, macro[1], US_TTL
    elif r is None:
        data, source, note = _brazil(sec_id.upper(), interval, range_)
        ttl = TTL if source == "brapi" else US_TTL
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
    elif r.market == "US" and ext:
        data, source = _extended(r.symbol.replace(".", "-"), interval, range_), yahoo.LABEL
        note = "inclui pré-mercado e after-market / includes pre-market and after hours"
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
    if keep:
        store.kv_set(key, json.dumps({"epoch": time.time(), "ttl": ttl, "data": out}))
    return out
