"""WEI: world markets monitor — equity indices by region, rates and volatility, FX, commodities and crypto.

Quotes come from brapi in batches (international indices and futures need the paid token; without it
only Ibovespa and crypto are available and the payload says so). %1M / %YTD / %1Y and the 60-session
sparkline come from each instrument's daily history (brapi range=2y, so %1Y has a base close even when the day a
year back was a weekend or holiday), cached six hours; the live quote
is cached one minute. brapi labels some foreign indices with a wrong currency, so the currency here comes
from this module's own table.
"""

import hashlib
import json
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import config, store
from .net import get_json, now_iso

# (symbol, pt label, en label, currency)
GROUPS: list[tuple[str, str, str, list[tuple[str, str, str, str]]]] = [
    ("br", "Brasil", "Brazil", [("^BVSP", "Ibovespa", "Ibovespa", "BRL"), ("^IBX50", "IBrX 50", "IBrX 50", "BRL")]),
    ("am", "Américas", "Americas", [("^GSPC", "S&P 500", "S&P 500", "USD"), ("^DJI", "Dow Jones", "Dow Jones", "USD"),
                                    ("^IXIC", "Nasdaq Composite", "Nasdaq Composite", "USD"), ("^RUT", "Russell 2000", "Russell 2000", "USD"),
                                    ("^GSPTSE", "S&P/TSX (Canadá)", "S&P/TSX (Canada)", "CAD"), ("^MXX", "IPC (México)", "IPC (Mexico)", "MXN"),
                                    ("^MERV", "Merval (Argentina)", "Merval (Argentina)", "ARS")]),
    ("eu", "Europa", "Europe", [("^STOXX50E", "Euro Stoxx 50", "Euro Stoxx 50", "EUR"), ("^GDAXI", "DAX (Alemanha)", "DAX (Germany)", "EUR"),
                                ("^FTSE", "FTSE 100 (Reino Unido)", "FTSE 100 (UK)", "GBP"), ("^FCHI", "CAC 40 (França)", "CAC 40 (France)", "EUR"),
                                ("^IBEX", "IBEX 35 (Espanha)", "IBEX 35 (Spain)", "EUR"), ("^AEX", "AEX (Holanda)", "AEX (Netherlands)", "EUR"),
                                ("^SSMI", "SMI (Suíça)", "SMI (Switzerland)", "CHF")]),
    ("as", "Ásia-Pacífico", "Asia-Pacific", [("^N225", "Nikkei 225 (Japão)", "Nikkei 225 (Japan)", "JPY"),
                                             ("^HSI", "Hang Seng (Hong Kong)", "Hang Seng (Hong Kong)", "HKD"),
                                             ("000001.SS", "Xangai Composto (China)", "Shanghai Composite (China)", "CNY"),
                                             ("^KS11", "KOSPI (Coreia)", "KOSPI (Korea)", "KRW"), ("^TWII", "TAIEX (Taiwan)", "TAIEX (Taiwan)", "TWD"),
                                             ("^BSESN", "Sensex (Índia)", "Sensex (India)", "INR"), ("^AXJO", "S&P/ASX 200 (Austrália)", "S&P/ASX 200 (Australia)", "AUD")]),
    ("rv", "Juros e volatilidade", "Rates and volatility", [("^TNX", "Treasury 10 anos (% a.a.)", "10-year Treasury (% p.a.)", "%"),
                                                           ("^IRX", "T-Bill 13 semanas (% a.a.)", "13-week T-Bill (% p.a.)", "%"),
                                                           ("^VIX", "VIX", "VIX", "pts")]),
    ("fx", "Moedas", "Currencies", [("USDBRL=X", "Dólar / Real", "USD / BRL", "BRL"), ("EURBRL=X", "Euro / Real", "EUR / BRL", "BRL"),
                                    ("DX-Y.NYB", "Índice dólar (DXY)", "US dollar index (DXY)", "pts")]),
    ("cm", "Commodities", "Commodities", [("CL=F", "Petróleo WTI", "WTI crude", "USD"), ("BZ=F", "Petróleo Brent", "Brent crude", "USD"),
                                          ("GC=F", "Ouro", "Gold", "USD"), ("SI=F", "Prata", "Silver", "USD"),
                                          ("HG=F", "Cobre", "Copper", "USD"), ("KC=F", "Café", "Coffee", "USc")]),
    ("cr", "Cripto", "Crypto", [("BTC-USD", "Bitcoin", "Bitcoin", "USD")]),
]
QUOTE_TTL, HIST_TTL = 60, 6 * 3600
FREE = {"^BVSP", "BTC-USD"}  # what brapi serves without a token


def _tok() -> dict:
    return {"token": config.BRAPI_TOKEN} if config.BRAPI_TOKEN else {}


def quotes(symbols: list[str]) -> dict[str, dict]:
    key = "wei:quotes:" + hashlib.sha1(",".join(sorted(symbols)).encode()).hexdigest()[:12]  # per symbol set: callers don't overwrite each other
    cached = json.loads(store.kv_get(key) or "null")
    if cached and time.time() - cached["epoch"] < QUOTE_TTL and set(symbols) <= set(cached["q"]):
        return cached["q"]
    out: dict[str, dict] = {}
    for i in range(0, len(symbols), 20):
        batch = ",".join(symbols[i:i + 20])
        d = get_json(f"https://brapi.dev/api/quote/{urllib.parse.quote(batch, safe=',')}?{urllib.parse.urlencode(_tok())}", "brapi")
        for r in d.get("results") or []:
            out[r.get("symbol")] = {"last": r.get("regularMarketPrice"), "chg": r.get("regularMarketChange"),
                                    "pct": (r["regularMarketChangePercent"] / 100) if r.get("regularMarketChangePercent") is not None else None,
                                    "prev": r.get("regularMarketPreviousClose"), "time": r.get("regularMarketTime"),
                                    "high52": r.get("fiftyTwoWeekHigh"), "low52": r.get("fiftyTwoWeekLow")}
    store.kv_set(key, json.dumps({"epoch": time.time(), "q": out}))
    return out


def history(symbol: str) -> list[tuple[str, float]]:
    """[(date, close)] for the last year, oldest first (cached HIST_TTL)."""
    key = f"wei:hist:{symbol}"
    cached = json.loads(store.kv_get(key) or "null")
    if cached and time.time() - cached["epoch"] < HIST_TTL:
        return [tuple(x) for x in cached["h"]]
    q = {"range": "2y", "interval": "1d", **_tok()}
    r = (get_json(f"https://brapi.dev/api/quote/{urllib.parse.quote(symbol)}?{urllib.parse.urlencode(q)}", "brapi").get("results") or [{}])[0]
    h = sorted((time.strftime("%Y-%m-%d", time.gmtime(b["date"])), b["close"]) for b in r.get("historicalDataPrice") or [] if b.get("close"))
    store.kv_set(key, json.dumps({"epoch": time.time(), "h": h}))
    return h


def returns(h: list[tuple[str, float]], last: float | None, today: date) -> dict:
    """Change from the last close on or before each start date to the live price."""
    if not h or last is None:
        return {"r1m": None, "rytd": None, "r1y": None}
    def base(start: str):
        prior = [c for d, c in h if d <= start]
        return prior[-1] if prior else None
    out = {}
    for k, start in (("r1m", today - timedelta(days=31)), ("rytd", date(today.year - 1, 12, 31)), ("r1y", today - timedelta(days=365))):
        b = base(start.isoformat())
        out[k] = last / b - 1 if b else None
    return out


def h_wei(q):
    syms = [s for _, _, _, items in GROUPS for s, *_ in items]
    if not config.BRAPI_TOKEN:
        syms = [s for s in syms if s in FREE]
    qs = quotes(syms)
    today = date.today()
    with ThreadPoolExecutor(max_workers=4) as pool:
        hist = dict(zip(syms, pool.map(lambda s: _safe(history, s), syms)))
    groups = []
    for gid, pt, en, items in GROUPS:
        rows = []
        for sym, lpt, len_, cur in items:
            if sym not in syms:
                continue
            qq, h = qs.get(sym) or {}, hist.get(sym) or []
            rows.append({"symbol": sym, "name": lpt, "name_en": len_, "currency": cur, **qq, **returns(h, qq.get("last"), today),
                         "spark": [c for _, c in h[-60:]], "chart": sym.startswith("^") or sym == "BTC-USD"})
        if rows:
            groups.append({"id": gid, "name": pt, "name_en": en, "rows": rows})
    return {"groups": groups, "source": "brapi (índices internacionais, futuros e câmbio com atraso)", "fetched_at": now_iso(),
            "limited": not config.BRAPI_TOKEN}


def _safe(fn, *a):
    try:
        return fn(*a)
    except Exception:
        return []


ROUTES_GET = [(r"^/api/wei$", h_wei)]
