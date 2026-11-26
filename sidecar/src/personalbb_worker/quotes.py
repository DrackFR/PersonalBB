"""COT: compact multi-asset quote table ("Tabela de Cotações") — one batch call for a list of security ids.

GET /api/quotes?ids=USDBRL.FX,BOVA11,BTC-USD.CRYPTO,…   (no ids: the default sections and their rows)
GET /api/quotes?defaults=1                                (the default sections only, no fetch)

Every row comes from the same price path as CHART / W (app.h_prices: B3 via brapi / COTAHIST, .US via Tiingo +
Finnhub live bar, .CRYPTO via Coinbase / Binance, .FX / .CMD / .IDX via macroseries), so the table never shows a
number those screens would not. Columns: last = close of the latest bar, chg / pct vs the previous bar's close,
high / low of the latest bar (None for single-value series — PTAX, EIA spot — whose bars are open = high = low =
close), date of that bar and, when the source gives one, the quote time (brapi regularMarketTime for B3 tickers and
the Ibovespa). Ids that only exist as a live brapi quote (DXY, VIX) come from worldmarkets.quotes (the WEI source; paid
token) and have no high / low. Nothing is filled in: a source with no data leaves the row with an "error" and the
UI shows "—".

Rows are memoised in-process for ROW_TTL seconds so several COT panels refreshing every 60 s share one fetch;
the sources keep their own caches underneath (brapi 15 min, crypto, Tiingo, SGS 6 h).
"""

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import config
from .net import now_iso

MAX_IDS = 40
ROW_TTL = 20.0
ID_RE = re.compile(r"^[A-Za-z0-9._\-=^]{1,32}$")  # "_" for Yahoo ids such as EURUSD_X.YF

# Ids that are not securities of the price path but a live brapi quote (WEI): id -> (brapi symbol, pt name, en name, unit)
LIVE_ONLY = {"DXY": ("DX-Y.NYB", "Índice dólar (DXY)", "US dollar index (DXY)", "pts"),
             "VIX": ("^VIX", "Volatilidade do S&P 500 (VIX)", "S&P 500 volatility (VIX)", "pts")}  # MKT macro tiles

# Default table (ref "Tabela de Cotações"): section id, pt, en, ids.
SECTIONS = [
    {"id": "fx", "pt": "Câmbio", "en": "FX", "ids": ["USDBRL.FX", "EURBRL.FX", "DXY"]},
    {"id": "etf", "pt": "ETFs", "en": "ETFs", "ids": ["BOVA11", "IVVB11", "SMAL11", "HASH11", "GOLD11"]},
    {"id": "cmd", "pt": "Commodities", "en": "Commodities", "ids": ["BRENT.CMD", "WTI.CMD", "GOLD.CMD"]},
    {"id": "crypto", "pt": "Cripto", "en": "Crypto", "ids": ["BTC-USD.CRYPTO", "ETH-USD.CRYPTO"]},
    {"id": "idx", "pt": "Índices", "en": "Indices", "ids": ["IBOV.IDX", "SPY.US"]},
]

_memo: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()


def parse_ids(raw: str | None) -> list[str]:
    """Comma/space separated ids, upper-cased, de-duplicated in order, invalid tokens dropped, at most MAX_IDS."""
    out: list[str] = []
    for tok in re.split(r"[,\s]+", (raw or "").strip()):
        tok = tok.upper()
        if tok and ID_RE.match(tok) and tok not in out:
            out.append(tok)
    return out[:MAX_IDS]


def _single_value(b: dict) -> bool:
    """Bars of single-value series (PTAX, EIA spot, SGS) carry open = high = low = close: no intraday range."""
    c = b.get("close")
    return all(b.get(k) in (None, c) for k in ("open", "high", "low"))


def row_from_bars(sid: str, sec: dict, bars: list[dict], errors: list | None = None) -> dict:
    """Pure: one table row from a price payload (security + daily bars, oldest first)."""
    bars = [b for b in bars if b.get("close") is not None]
    base = {"id": sid, "ticker": sec.get("ticker") or sid, "name": sec.get("name"), "name_en": sec.get("name_en"),
            "currency": sec.get("currency"), "unit": sec.get("unit"), "market": sec.get("market") or sec.get("class"),
            "link": True}
    if not bars:
        return {**base, "error": (errors or [None])[0] or "sem preços / no prices"}
    last = bars[-1]
    prev = bars[-2] if len(bars) > 1 else None
    pc = prev["close"] if prev else None
    rng = not _single_value(last)
    return {**base, "last": last["close"], "prev": pc, "prev_date": prev["date"] if prev else None,
            "chg": last["close"] - pc if pc is not None else None,
            "pct": last["close"] / pc - 1 if pc else None,
            "open": last.get("open") if rng else None,
            "high": last.get("high") if rng else None, "low": last.get("low") if rng else None,
            "volume": last.get("volume") if rng else None,
            "date": last["date"], "time": None, "source": last.get("source"), "ingested_at": last.get("ingested_at"),
            "warnings": list(errors or []) or None}


def _brapi_time(symbol: str, bar_date: str) -> str | None:
    """regularMarketTime of the (already cached) brapi quote, when it belongs to the latest bar's day."""
    from .sources import brapi
    try:
        q = brapi.quote(symbol, "5d" if config.BRAPI_TOKEN else None)
    except Exception:
        return None
    tm = q.get("time")
    return tm if isinstance(tm, str) and tm[:10] == bar_date else None


def _live_row(sid: str) -> dict:
    from . import worldmarkets
    sym, pt, en, unit = LIVE_ONLY[sid]
    base = {"id": sid, "ticker": sid, "name": pt, "name_en": en, "currency": None, "unit": unit, "market": "INDEX",
            "link": False, "source": f"brapi {sym}"}
    if not config.BRAPI_TOKEN:
        return {**base, "error": "exige token brapi (SOURCES) / requires a brapi token (SOURCES)"}
    try:
        q = worldmarkets.quotes([sym]).get(sym) or {}
    except Exception as e:
        return {**base, "error": str(e)}
    if q.get("last") is None:
        return {**base, "error": "sem cotação / no quote"}
    tm = q.get("time") if isinstance(q.get("time"), str) else None
    return {**base, "last": q["last"], "prev": q.get("prev"), "chg": q.get("chg"), "pct": q.get("pct"),
            "open": None, "high": None, "low": None, "date": tm[:10] if tm else None, "time": tm, "ingested_at": now_iso()}


def _fetch_row(sid: str) -> dict:
    if sid in LIVE_ONLY:
        return _live_row(sid)
    from . import app, markets  # lazy: app imports every module
    try:
        d = app.h_prices({"years": "1"}, sid)
    except Exception as e:  # LookupError (no token), SourceError, unknown id
        return {"id": sid, "ticker": sid, "link": True, "error": str(e)}
    row = row_from_bars(sid, d.get("security") or {}, d.get("bars") or [], d.get("errors"))
    if row.get("last") is not None:
        r = markets.route(sid)
        sym = "^BVSP" if r and r.id == "IBOV.IDX" else (None if r else row["ticker"])
        if sym and "brapi" in (row.get("source") or ""):
            row["time"] = _brapi_time(sym, row["date"])
    return row


def row(sid: str) -> dict:
    now = time.time()
    with _lock:
        hit = _memo.get(sid)
    if hit and now - hit[0] < ROW_TTL:
        return hit[1]
    r = _fetch_row(sid)
    with _lock:
        _memo[sid] = (time.time(), r)
    return r


def h_quotes(q):
    if q.get("defaults"):  # ?defaults=1: the default sections only (the UI then asks per section, in parallel)
        return {"sections": SECTIONS, "rows": [], "time": now_iso()}
    ids = parse_ids(q.get("ids"))
    sections = None
    if not ids:
        sections = SECTIONS
        ids = [i for s in SECTIONS for i in s["ids"]]
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=6) as pool:
        rows = list(pool.map(row, ids))
    return {"rows": rows, "sections": sections, "time": now_iso(), "elapsed_ms": round((time.time() - t0) * 1000)}


ROUTES_GET = [(r"^/api/quotes$", h_quotes)]
