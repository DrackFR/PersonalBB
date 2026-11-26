"""Cboe public delayed data, keyless: US listed option chains and VIX (VX) futures settlements.

Option chains — https://cdn.cboe.com/api/global/delayed_quotes/options/<SYM>.json (307 → cdn-api.cboe.com; index
underlyings take a leading "_": _SPX, _VIX, _NDX, _RUT). Checked live 2026-11-10 (SPY 5.8 MB / 13,096 series,
_SPX 14 MB, AAPL 1.5 MB):
  {"timestamp": "2026-11-10 01:04:32" (UTC — equals the HTTP Last-Modified), "symbol",
   "data": {underlying: current_price, bid, ask, open, high, low, close, prev_day_close, volume, iv30 (%),
            last_trade_time (US/Eastern, no zone), options: [...]}}
  each option: "option" = OCC symbol ROOT + YYMMDD + C|P + strike × 1000 (8 digits) — roots seen: SPY and B1SPY
  (non-standard/adjusted) for SPY; SPX, SPXW, SPXO for _SPX — plus bid/ask (0 = no quote), sizes, iv (decimal; 0 =
  none), open_interest, volume, Cboe's own delta/gamma/vega/theta/rho/theo, last_trade_price, last_trade_time,
  prev_day_close. Quotes are delayed at least 15 minutes; outside the session the file is the last snapshot.
  Cboe's terms allow personal, non-commercial use of this delayed data — the UI says so.

`expirations(sym)` and `chain(sym, expiration)` return the same shape as sources.brapi_options (see BACKLOG W2-4 for
the hook into OPT/OPTA): {"underlying", "expiration", "date", "series": [...], "source", "ingested_at", "stale",
"error"}, every series with symbol, underlying, side, style, market, strike, lot, expiration, open/high/low/close,
reference, bid, ask, volume, quote_date, open_interest (+ None for the brapi-only fields) and Cboe extras (root,
bid_size, ask_size, iv_cboe, delta_cboe…, theo_cboe, last_trade_time).

VX futures — one CSV per monthly contract, https://cdn.cboe.com/data/us/futures/market_statistics/historical_data/VX/
VX_<expiry YYYY-MM-DD>.csv: "Trade Date,Futures,Open,High,Low,Close,Settle,Change,Total Volume,EFP,Open Interest",
every session since listing (checked: VX_2026-11-18.csv from 2026-02-23). A missing file is HTTP 403 (S3). The
www.cboe.com product list and settlement CSV were down (Cloudflare 521) on 2026-11-10, so expiries are computed:
the Wednesday 30 days before the third Friday of the next month (if that Friday is an exchange holiday, 30 days
before the business day before it; a holiday Wednesday moves to the business day before).
"""

import csv
import io
import json
import math
import re
import time
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

from .. import config
from ..markethours import nyse_holidays
from ..net import SourceError, cached_file, get_bytes

SOURCE = "Cboe"
CHAIN_URL = "https://cdn.cboe.com/api/global/delayed_quotes/options/{sym}.json"
VX_URL = "https://cdn.cboe.com/data/us/futures/market_statistics/historical_data/VX/VX_{exp}.csv"
PAGE_OPT = "https://www.cboe.com/delayed_quotes/"
PAGE_VX = "https://www.cboe.com/us/futures/market_statistics/historical_data/"
CHAIN_TTL = 15 * 60
VX_LIVE_TTL = 3 * 3600
VX_DONE_TTL = 365 * 24 * 3600
INDEX_UNDERLYINGS = {"SPX", "VIX", "NDX", "RUT", "XSP", "OEX", "XEO", "DJX", "MRUT", "MXEA", "MXEF"}
OCC = re.compile(r"^([A-Z0-9]+?)(\d{6})([CP])(\d{8})$")
SYMBOL = re.compile(r"^_?[A-Z][A-Z0-9.]{0,9}$")
DELAY_NOTE = ("Cotações com atraso mínimo de 15 min (Cboe, dados públicos); uso pessoal e não comercial.|"
              "Quotes delayed at least 15 min (Cboe public data); personal, non-commercial use only.")


def _num(v) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _px(v) -> float | None:
    """Bid/ask/last: 0 means no quote."""
    x = _num(v)
    return x if x is not None and x > 0 else None


def cboe_symbol(sym: str) -> str:
    """SPY -> SPY; SPX, ^SPX, _SPX -> _SPX (Cboe's prefix for index underlyings); AAPL.US -> AAPL."""
    s = sym.strip().upper().removesuffix(".US")
    caret = s.startswith("^")
    s = s.lstrip("^")
    if not SYMBOL.match(s):
        raise ValueError(f"símbolo inválido: {sym!r} / invalid symbol: {sym!r}")
    if s.startswith("_"):
        return s
    return f"_{s}" if caret or s in INDEX_UNDERLYINGS else s


def parse_occ(code: str) -> dict | None:
    m = OCC.match(code or "")
    if not m:
        return None
    root, ymd, cp, k = m.groups()
    try:
        exp = date(2000 + int(ymd[:2]), int(ymd[2:4]), int(ymd[4:6])).isoformat()
    except ValueError:
        return None
    return {"root": root, "expiration": exp, "side": "call" if cp == "C" else "put", "strike": int(k) / 1000}


def parse_series(o: dict, underlying: str, index: bool) -> dict | None:
    occ = parse_occ(o.get("option"))
    if not occ:
        return None
    iv = _num(o.get("iv"))
    ltt = o.get("last_trade_time") or None
    return {
        "symbol": o["option"], "underlying": underlying, "side": occ["side"], "style": "european" if index else "american",
        "market": "Cboe", "strike": occ["strike"], "lot": 100, "expiration": occ["expiration"],
        "first_trade": None, "last_trade": None,
        "open": _px(o.get("open")), "high": _px(o.get("high")), "low": _px(o.get("low")), "average": None,
        "close": _px(o.get("last_trade_price")), "reference": _px(o.get("prev_day_close")),
        "bid": _px(o.get("bid")), "ask": _px(o.get("ask")), "trades": None, "volume": _num(o.get("volume")),
        "financial_volume": None, "quote_date": ltt[:10] if ltt else None,
        "open_interest": _num(o.get("open_interest")), "oi_change": None, "oi_date": None,
        # Cboe extras
        "root": occ["root"], "bid_size": _num(o.get("bid_size")), "ask_size": _num(o.get("ask_size")),
        "iv_cboe": iv if iv and iv > 0 else None, "delta_cboe": _num(o.get("delta")), "gamma_cboe": _num(o.get("gamma")),
        "vega_cboe": _num(o.get("vega")), "theta_cboe": _num(o.get("theta")), "rho_cboe": _num(o.get("rho")),
        "theo_cboe": _num(o.get("theo")), "last_trade_time": ltt,
    }


def parse_chain(payload: dict) -> dict:
    """Whole file → {"underlying", "timestamp", "quote": {...}, "series": [...], "skipped"}."""
    data = (payload or {}).get("data")
    if not isinstance(data, dict) or not isinstance(data.get("options"), list):
        raise SourceError(SOURCE, "formato da cadeia de opções mudou (sem data.options) / option chain format changed (no data.options)")
    und = (data.get("symbol") or payload.get("symbol") or "").lstrip("_^").upper()  # "SPY", "^SPX" (index)
    index = und in INDEX_UNDERLYINGS or (data.get("security_type") or "").lower() == "index"
    series, skipped = [], 0
    for o in data["options"]:
        s = parse_series(o, und, index)
        if s is None:
            skipped += 1
        else:
            series.append(s)
    ltt = data.get("last_trade_time") or None
    quote = {k: _num(data.get(k)) for k in ("current_price", "bid", "ask", "open", "high", "low", "close",
                                            "prev_day_close", "volume", "iv30", "price_change_percent")}
    return {"underlying": und, "index": index, "timestamp": payload.get("timestamp"), "session": ltt[:10] if ltt else None,
            "last_trade_time": ltt, "quote": quote, "series": series, "skipped": skipped,
            "security_type": data.get("security_type")}


@lru_cache(maxsize=4)
def _parsed(path: str, fetched_at: str) -> dict:
    return parse_chain(json.loads(Path(path).read_bytes()))


PROBE = "FXE"           # a small chain that exists: a 403 for it too means the site refuses us
PROBE_TTL = 600
_probe: dict = {"at": 0.0, "blocked": False}


def _blocked(cs: str) -> bool:
    """Whether a 403 is a refusal of every request (asked once every PROBE_TTL seconds) rather than an unknown symbol."""
    if cs == PROBE:
        _probe.update(at=time.time(), blocked=True)
        return True
    if time.time() - _probe["at"] > PROBE_TTL:
        try:
            get_bytes(CHAIN_URL.format(sym=PROBE), SOURCE, timeout=20)
            _probe.update(at=time.time(), blocked=False)
        except SourceError as e:
            _probe.update(at=time.time(), blocked=e.status == 403)
    return _probe["blocked"]


def raw_chain(sym: str) -> dict:
    """Parsed chain file + provenance (cached on disk for CHAIN_TTL, parsed once per download)."""
    if config.MODE == "fixtures":
        raise LookupError("modo fixtures não tem cadeias da Cboe (fonte online) / fixtures mode has no Cboe chains (online source)")
    cs = cboe_symbol(sym)
    try:
        path, meta = cached_file(CHAIN_URL.format(sym=cs), SOURCE, f"options_{cs}.json", CHAIN_TTL)
    except SourceError as e:
        if e.status == 403 and _blocked(cs):
            raise SourceError(SOURCE, "a Cboe recusou o pedido (HTTP 403 para todos os símbolos): bloqueio temporário do site, não falta de opções deste símbolo / "
                                      "Cboe refused the request (HTTP 403 for every symbol): a temporary block by the site, not a symbol without options", 403) from None
        if e.status in (403, 404):
            raise LookupError(f"{sym}: Cboe não tem cadeia de opções para este símbolo / {sym}: Cboe has no option chain for this symbol") from None
        raise
    p = _parsed(str(path), meta.get("fetched_at") or "")
    return {**p, "cboe_symbol": cs, "source": SOURCE, "ingested_at": meta.get("fetched_at"), "stale": bool(meta.get("stale"))}


def _wrap(raw: dict, data: dict) -> dict:
    return {**data, "source": raw["source"], "ingested_at": raw["ingested_at"], "stale": raw["stale"], "error": None}


def expirations(sym: str) -> dict:
    """Same shape as brapi_options.expirations: expiries from the chain's session on, ascending."""
    raw = raw_chain(sym)
    floor = raw["session"] or ""
    exps = sorted({s["expiration"] for s in raw["series"] if s["expiration"] >= floor})
    return _wrap(raw, {"underlying": raw["underlying"], "expirations": exps})


def chain(sym: str, expiration: str, root: str | None = None) -> dict:
    """Same shape as brapi_options.chain for one expiry (all roots, or one root)."""
    raw = raw_chain(sym)
    rs = [s for s in raw["series"] if s["expiration"] == expiration and (not root or s["root"] == root.upper())]
    return _wrap(raw, {"underlying": raw["underlying"], "expiration": expiration, "date": raw["session"], "series": rs})


# ------------------------------------------------------------------ VX futures

def _third_friday(y: int, m: int) -> date:
    first = date(y, m, 1)
    return first + timedelta(days=(4 - first.weekday()) % 7 + 14)


def _business(d: date) -> bool:
    return d.weekday() < 5 and d not in nyse_holidays(d.year)


def vx_expiry(year: int, month: int) -> date:
    """Final settlement date of the monthly VX contract for (year, month)."""
    ny, nm = (year + 1, 1) if month == 12 else (year, month + 1)
    fri = _third_friday(ny, nm)
    if not _business(fri):
        fri -= timedelta(days=1)
        while not _business(fri):
            fri -= timedelta(days=1)
    wed = fri - timedelta(days=30)
    while not _business(wed):
        wed -= timedelta(days=1)
    return wed


def vx_expiries(start: date, end: date) -> list[date]:
    """Monthly VX expiries in [start, end]."""
    out, y, m = [], start.year, start.month
    for _ in range(400):
        e = vx_expiry(y, m)
        if e > end:
            break
        if e >= start:
            out.append(e)
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out  # a contract always expires inside its own month (mid-month), so starting at start's month is enough


def parse_vx(text: str) -> list[dict]:
    """VX contract CSV → [{date, settle, open, high, low, close, volume, oi}] ascending; settle 0 = none."""
    rows = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
    if not rows:
        return []
    head = [h.strip().lower() for h in rows[0]]
    need = ("trade date", "settle", "open interest")
    if any(h not in head for h in need):
        raise SourceError(SOURCE, "formato do CSV de futuros VX mudou / VX futures CSV format changed")
    ix = {h: head.index(h) for h in head}

    def col(r, h):
        i = ix.get(h)
        return _num(r[i]) if i is not None and i < len(r) else None
    out = []
    for r in rows[1:]:
        if len(r) <= ix["settle"] or not r[ix["trade date"]].strip():
            continue
        st = col(r, "settle")
        out.append({"date": r[ix["trade date"]].strip()[:10], "settle": st if st else None, "open": col(r, "open") or None,
                    "high": col(r, "high") or None, "low": col(r, "low") or None, "close": col(r, "close") or None,
                    "volume": col(r, "total volume"), "oi": col(r, "open interest")})
    out.sort(key=lambda x: x["date"])
    return out


@lru_cache(maxsize=64)
def _parsed_vx(path: str, fetched_at: str) -> tuple:
    return tuple(parse_vx(Path(path).read_text("utf-8", errors="replace")))


def vx_contract(expiry: date, today: date | None = None) -> dict | None:
    """One contract's history, or None when Cboe has no file for that date (403/404)."""
    if config.MODE == "fixtures":
        raise LookupError("modo fixtures não tem futuros VX da Cboe (fonte online) / fixtures mode has no Cboe VX futures (online source)")
    today = today or date.today()
    ttl = VX_DONE_TTL if expiry < today - timedelta(days=3) else VX_LIVE_TTL
    e = expiry.isoformat()
    try:
        path, meta = cached_file(VX_URL.format(exp=e), SOURCE, f"VX_{e}.csv", ttl)
    except SourceError as err:
        if err.status in (403, 404):
            return None
        raise
    return {"expiry": e, "rows": list(_parsed_vx(str(path), meta.get("fetched_at") or "")),
            "ingested_at": meta.get("fetched_at"), "stale": bool(meta.get("stale"))}
