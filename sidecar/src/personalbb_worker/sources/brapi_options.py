"""B3 listed options from brapi Pro (paid token): expiries, chains, per-series history.

Endpoints, checked against brapi's OpenAPI spec (brapi.dev/swagger/latest.json)
and live PETR4 responses (2026-10-27):

  GET /api/v2/options/expirations?underlying=   future expiries (YYYY-MM-DD),
      ascending; includeExpired=true adds past ones. Weeklies included.
  GET /api/v2/options/chain?underlying=&expirationDate=[&date=]
      `date` (top level) = last session with data up to the requested date.
      `series[]`: symbol, underlyingSymbol, side (call|put), market,
      optionStyle (american|european|null), strike, allocationRoundLot,
      expirationDate, firstTradeDate, lastTradeDate, date (unix seconds of the
      series' own last session, midnight BRT), open, high, low, average, close,
      referencePrice, bid, ask (closing book; 0 = no offer), trades, volume,
      financialVolume, openInterest, openInterestChange, openInterestDate.
      Only series quoted in the 10 sessions up to `date`, so a series' quote
      can be older than the chain date (flagged here as a stale quote).
  GET /api/v2/options/analytics?underlying=&expirationDate=
      brapi's own IV/greeks per series on the close: underlyingPrice,
      optionPrice, riskFreeRate, dividendYield, timeToExpirationYears
      (calendar days / 365), impliedVolatility, delta, gamma, theta (per year),
      vega, rho (per 1.00), model (black-scholes-merton | cox-ross-rubinstein
      | ...), confidence, nullReason. Series without a trade that day are
      absent or null. Used here as the spot source and as a cross-check only.
  GET /api/v2/options/historical?symbol=&expirationDate=[&strike=]
      option{..., history[]}: one bar per session WITH trades (date = unix s).
  GET /api/v2/options/analytics/history?symbol=&expirationDate=
      option{..., analytics[]}: daily underlyingPrice + brapi IV/greeks.

Without a token brapi serves only PETR4 / PETR* symbols; anything else needs
BRAPI_TOKEN (TokenMissing -> HTTP 400 through app._run).

Raw payloads are cached in sqlite (own tables, created lazily) with source +
ingested_at. Each chain view is also stored per series and session in
brapi_opt_capture (with the IV computed in options.py), so a local IV record
accumulates on top of brapi's daily per-series history. Fixtures mode never
touches the network: options.py serves a synthetic DEMO3 chain instead.
"""

import json
import math
import threading
import time
from datetime import datetime, timedelta, timezone

from .. import config, store
from ..net import SourceError, now_iso
from .brapi_pro import TOKEN_MISSING, TokenMissing, _get

SOURCE = "brapi Pro (opções)"
EXP_TTL = 6 * 3600            # expiry list changes when a new series is listed
CHAIN_TTL = 3600              # end-of-day data; brapi refreshes after the close
HIST_TTL = 6 * 3600
PAST_TTL = 30 * 86400         # a chain for an explicit past date does not change
FREE_UNDERLYING = "PETR4"     # brapi's token-free sample
BRT = timezone(timedelta(hours=-3))  # B3 sessions; brapi stamps bars at 00:00 BRT

SCHEMA = """
CREATE TABLE IF NOT EXISTS brapi_opt_raw (
  kind TEXT NOT NULL, k TEXT NOT NULL,
  payload_json TEXT NOT NULL, fetched_epoch REAL NOT NULL,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL,
  PRIMARY KEY (kind, k)
);
CREATE TABLE IF NOT EXISTS brapi_opt_capture (
  underlying TEXT NOT NULL, expiration TEXT NOT NULL, trade_date TEXT NOT NULL,
  symbol TEXT NOT NULL, side TEXT, style TEXT, strike REAL NOT NULL,
  quote_date TEXT, close REAL, bid REAL, ask REAL, volume REAL, open_interest REAL,
  spot REAL, r_cont REAL, du INTEGER, price_used REAL, price_basis TEXT,
  iv REAL, iv_brapi REAL, delta REAL,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL,
  PRIMARY KEY (symbol, expiration, strike, trade_date)
);
CREATE INDEX IF NOT EXISTS ix_brapi_opt_capture_u ON brapi_opt_capture(underlying, trade_date);
"""

_local = threading.local()


def _now() -> float:  # patched in tests for TTL checks
    return time.time()


def _db():
    conn = store.db()
    if getattr(_local, "ready", None) is not conn:
        conn.executescript(SCHEMA)
        _local.ready = conn
    return conn


# ------------------------------------------------------------------ parsing

def _num(v):
    """Finite float or None (brapi uses null; never turn a missing value into 0)."""
    if isinstance(v, bool) or v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _px(v):
    """A price: brapi sends 0 for an empty side of the book, which means 'no quote'."""
    x = _num(v)
    return x if x is not None and x > 0 else None


def day(v) -> str | None:
    """brapi session stamp (unix seconds at 00:00 BRT, or YYYY-MM-DD) -> YYYY-MM-DD."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, str):
        return v[:10] or None
    try:
        return datetime.fromtimestamp(float(v), BRT).date().isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def _meta(s: dict) -> dict:
    """Contract fields shared by chain series and history payloads."""
    return {"symbol": (s.get("symbol") or "").upper(), "underlying": s.get("underlyingSymbol"),
            "side": s.get("side") if s.get("side") in ("call", "put") else None,
            "style": s.get("optionStyle"), "market": s.get("market"), "strike": _num(s.get("strike")),
            "lot": s.get("allocationRoundLot"), "expiration": (s.get("expirationDate") or "")[:10] or None,
            "first_trade": s.get("firstTradeDate"), "last_trade": s.get("lastTradeDate")}


def _bar(b: dict) -> dict:
    return {"date": day(b.get("date")), "open": _px(b.get("open")), "high": _px(b.get("high")),
            "low": _px(b.get("low")), "average": _px(b.get("average")), "close": _px(b.get("close")),
            "reference": _px(b.get("referencePrice")), "bid": _px(b.get("bid")), "ask": _px(b.get("ask")),
            "trades": _num(b.get("trades")), "volume": _num(b.get("volume")),
            "financial_volume": _num(b.get("financialVolume"))}


def parse_series(s: dict) -> dict:
    """One chain series -> flat record (quote_date = the series' own last session)."""
    bar = _bar(s)
    return {**_meta(s), **{k: v for k, v in bar.items() if k != "date"}, "quote_date": bar["date"],
            "open_interest": _num(s.get("openInterest")), "oi_change": _num(s.get("openInterestChange")),
            "oi_date": s.get("openInterestDate")}


def parse_chain(payload: dict) -> dict:
    return {"underlying": (payload.get("underlying") or "").upper(),
            "expiration": (payload.get("expirationDate") or "")[:10] or None,
            "date": (payload.get("date") or "")[:10] or None,
            "series": [parse_series(s) for s in payload.get("series") or [] if s.get("symbol")]}


def _greeks_row(a: dict) -> dict:
    return {"date": day(a.get("date")), "model": a.get("model"), "price_source": a.get("priceSource"),
            "underlying_price": _px(a.get("underlyingPrice")), "option_price": _px(a.get("optionPrice")),
            "risk_free": _num(a.get("riskFreeRate")), "dividend_yield": _num(a.get("dividendYield")),
            "t_years": _num(a.get("timeToExpirationYears")), "iv": _num(a.get("impliedVolatility")),
            "delta": _num(a.get("delta")), "gamma": _num(a.get("gamma")), "theta": _num(a.get("theta")),
            "vega": _num(a.get("vega")), "rho": _num(a.get("rho")), "confidence": a.get("confidence"),
            "null_reason": a.get("nullReason"), "open_interest": _num(a.get("openInterest"))}


def parse_analytics(payload: dict) -> dict:
    """brapi analytics -> {"date", "rows": {(symbol, strike): greeks}}."""
    rows = {}
    for a in payload.get("analytics") or []:
        if a.get("symbol"):
            rows[((a["symbol"] or "").upper(), _num(a.get("strike")))] = _greeks_row(a)
    return {"date": (payload.get("date") or "")[:10] or None, "rows": rows}


def parse_history(hist: dict | None, analytics: dict | None) -> dict:
    """Merge /historical bars with /analytics/history points by session date."""
    opt = (hist or {}).get("option") or (analytics or {}).get("option") or {}
    by_date: dict[str, dict] = {}
    for b in ((hist or {}).get("option") or {}).get("history") or []:
        r = _bar(b)
        if r["date"]:
            by_date[r["date"]] = r
    for a in ((analytics or {}).get("option") or {}).get("analytics") or []:
        g = _greeks_row(a)
        if g["date"]:
            row = by_date.setdefault(g["date"], {"date": g["date"]})
            row.update({"underlying_price": g["underlying_price"], "iv_brapi": g["iv"], "delta_brapi": g["delta"],
                        "risk_free_brapi": g["risk_free"], "model": g["model"], "confidence": g["confidence"],
                        "null_reason": g["null_reason"], "open_interest": g["open_interest"]})
            if row.get("close") is None and g["option_price"] is not None:
                row["close"] = g["option_price"]
    return {"option": _meta(opt) if opt else None, "bars": [by_date[d] for d in sorted(by_date)]}


# ------------------------------------------------------------------ fetching

def _needs_token(name: str) -> bool:
    return not config.BRAPI_TOKEN and not name.upper().startswith(FREE_UNDERLYING[:4])


def _fetch(kind: str, key: str, path: str, params: dict, ttl: float, force: bool, gate: str) -> dict:
    """Cached GET -> {"payload", "source", "ingested_at", "stale", "error"}.

    Fresh cache rows are served as-is; a failed refresh falls back to the stale
    copy. Fixtures mode never reaches the network (options.py does not call this
    for DEMO3, so here it can only serve what an earlier live session cached).
    """
    conn = _db()
    row = conn.execute("SELECT * FROM brapi_opt_raw WHERE kind=? AND k=?", (kind, key)).fetchone()
    if row and not force and _now() - row["fetched_epoch"] < ttl:
        return {"payload": json.loads(row["payload_json"]), "source": row["source"],
                "ingested_at": row["ingested_at"], "stale": False, "error": None}
    try:
        if config.MODE == "fixtures":
            raise SourceError(SOURCE, "offline (fixtures mode)")
        if _needs_token(gate):
            raise TokenMissing(TOKEN_MISSING)
        payload = _get(path, params, SOURCE)
    except (SourceError, TokenMissing) as e:
        if row:
            return {"payload": json.loads(row["payload_json"]), "source": row["source"],
                    "ingested_at": row["ingested_at"], "stale": True, "error": str(e)}
        raise
    ingested = now_iso()
    conn.execute("INSERT OR REPLACE INTO brapi_opt_raw VALUES (?,?,?,?,?,?)",
                 (kind, key, json.dumps(payload), _now(), SOURCE, ingested))
    conn.commit()
    return {"payload": payload, "source": SOURCE, "ingested_at": ingested, "stale": False, "error": None}


def _wrap(res: dict, data: dict) -> dict:
    return {**data, "source": res["source"], "ingested_at": res["ingested_at"], "stale": res["stale"],
            "error": res["error"]}


def expirations(underlying: str, force: bool = False) -> dict:
    u = underlying.upper()
    res = _fetch("exp", u, "v2/options/expirations", {"underlying": u}, EXP_TTL, force, u)
    exps = sorted({str(x)[:10] for x in res["payload"].get("expirations") or [] if x})
    return _wrap(res, {"underlying": u, "expirations": exps})


def chain(underlying: str, expiration: str, on: str | None = None, force: bool = False, *, filters: dict | None = None) -> dict:
    """One expiry's series; `on` (YYYY-MM-DD) asks for a past session."""
    u = underlying.upper()
    params = {"underlying": u, "expirationDate": expiration, **({"date": on} if on else {})}
    selected = option_filters(filters, analytics=False)
    params.update(selected)
    suffix = json.dumps(selected, sort_keys=True) if selected else ""
    res = _fetch("chain", f"{u}|{expiration}|{on or ''}{suffix}", "v2/options/chain", params,
                 PAST_TTL if on else CHAIN_TTL, force, u)
    return _wrap(res, parse_chain(res["payload"]))


def analytics(underlying: str, expiration: str, on: str | None = None, force: bool = False, *, filters: dict | None = None) -> dict:
    u = underlying.upper()
    params = {"underlying": u, "expirationDate": expiration, **({"date": on} if on else {})}
    selected = option_filters(filters, analytics=True)
    params.update(selected)
    suffix = json.dumps(selected, sort_keys=True) if selected else ""
    res = _fetch("analytics", f"{u}|{expiration}|{on or ''}{suffix}", "v2/options/analytics", params,
                 PAST_TTL if on else CHAIN_TTL, force, u)
    return _wrap(res, parse_analytics(res["payload"]))


def history(symbol: str, expiration: str, strike: float | None = None, force: bool = False, *, filters: dict | None = None, positions: bool = False) -> dict:
    """Daily bars (sessions with trades) + brapi's daily IV/underlying for one series."""
    s = symbol.upper()
    params = {"symbol": s, "expirationDate": expiration, "sortOrder": "asc",
              **({"strike": strike} if strike is not None else {})}
    key = f"{s}|{expiration}|{strike if strike is not None else ''}"
    selected = {k: filters[k] for k in ("startDate", "endDate", "sortOrder") if filters and filters.get(k)}
    if selected:
        params.update(selected)
        key += json.dumps(selected, sort_keys=True)
    h = _fetch("hist", key, "v2/options/historical", params, HIST_TTL, force, s)
    errors = [h["error"]] if h["error"] else []
    try:
        a = _fetch("ahist", key, "v2/options/analytics/history", params, HIST_TTL, force, s)
        if a["error"]:
            errors.append(a["error"])
    except (SourceError, TokenMissing) as e:  # IV history is a bonus; bars alone still work
        a = None
        errors.append(str(e))
    out = parse_history(h["payload"], a["payload"] if a else None)
    oi = None
    if positions:
        try:
            oi = endpoint("positions/history", params, s, force)
            if oi.get("error"):
                errors.append(oi["error"])
        except (SourceError, TokenMissing) as e:
            errors.append(str(e))
    if selected.get("sortOrder") == "desc":
        out["bars"].reverse()
    return {**out, "source": SOURCE, "ingested_at": h["ingested_at"], "stale": h["stale"] or bool(a and a["stale"]),
            "errors": errors, "positions": (oi or {}).get("option", {}).get("positions", []),
            "positions_source": (oi or {}).get("source")}


# ------------------------------------------------------------------ local captures

CAPTURE_COLS = ("underlying", "expiration", "trade_date", "symbol", "side", "style", "strike", "quote_date", "close",
                "bid", "ask", "volume", "open_interest", "spot", "r_cont", "du", "price_used", "price_basis", "iv",
                "iv_brapi", "delta", "source", "ingested_at")


def save_capture(rows: list[dict]) -> int:
    """Upsert one row per series per session (re-viewing the same session overwrites it)."""
    rows = [r for r in rows if r.get("symbol") and r.get("strike") is not None and r.get("trade_date")]
    if not rows:
        return 0
    conn = _db()
    conn.executemany(f"INSERT OR REPLACE INTO brapi_opt_capture ({','.join(CAPTURE_COLS)}) "
                     f"VALUES ({','.join('?' * len(CAPTURE_COLS))})",
                     [tuple(r.get(c) for c in CAPTURE_COLS) for r in rows])
    conn.commit()
    return len(rows)


def captures(symbol: str, expiration: str | None = None) -> list[dict]:
    sql = "SELECT * FROM brapi_opt_capture WHERE symbol=?" + (" AND expiration=?" if expiration else "")
    return [dict(r) for r in _db().execute(sql + " ORDER BY trade_date",
                                           (symbol.upper(), *([expiration] if expiration else []))).fetchall()]


def first_capture(underlying: str) -> str | None:
    r = _db().execute("SELECT MIN(trade_date) AS d FROM brapi_opt_capture WHERE underlying=?",
                      (underlying.upper(),)).fetchone()
    return r["d"] if r else None


def option_filters(q: dict | None, *, analytics: bool = False) -> dict:
    keys = ("side", "minStrike", "maxStrike", "limit") if analytics else ("side", "minStrike", "maxStrike")
    return {key: q[key] for key in keys if q and q.get(key) not in (None, "")}


def endpoint(path: str, params: dict, gate: str, force: bool = False, *, family: str = "options") -> dict:
    """Return the provider's v2 envelope with local provenance."""
    key = json.dumps(params, sort_keys=True)
    result = _fetch(f"{family}/{path}", key, f"v2/{family}/{path}", params, HIST_TTL if path.endswith("history")
                    else CHAIN_TTL, force, gate)
    return {**_wrap(result, result["payload"]), "source_used": "brapi"}


def enrich_positions(chain_data: dict, underlying: str, expiration: str, force: bool = False) -> dict:
    params = {"underlying": underlying, "expirationDate": expiration}
    if chain_data.get("date"):
        params["date"] = chain_data["date"]
    snapshot = endpoint("positions", params, underlying, force)
    positions = {(row["symbol"], _num(row.get("strike"))): row for row in snapshot.get("positions", [])}
    for series in chain_data["series"]:
        row = positions.get((series["symbol"], series.get("strike")))
        if not row or row.get("openInterest") is None:
            continue
        if series.get("oi_date") and (row.get("openInterestDate") or "") < series["oi_date"]:
            continue
        series.update(open_interest=_num(row["openInterest"]), oi_change=_num(row.get("openInterestChange")),
                      oi_date=row.get("openInterestDate"), oi_source=snapshot["source"])
    return snapshot
