"""Tiingo end-of-day US prices (free key: TIINGO_API_KEY).

Free tier (blueprint, checked 2026-10-27): 1,000 requests/day, 500 unique
symbols/month, split/dividend-adjusted closes. History is fetched once and then
refreshed incrementally, so a symbol costs about one request per refresh window.
"""

import json
import time
import urllib.parse
from datetime import date, datetime, timedelta, timezone

from .. import config, store
from ..net import SourceError, get_json, now_iso

SOURCE = "Tiingo"
TTL = 6 * 3600
BASE = "https://api.tiingo.com"


def _key() -> str:
    k = config.TIINGO_API_KEY
    if not k:
        raise SourceError(SOURCE, "TIINGO_API_KEY não definido — crie uma chave gratuita em tiingo.com e salve em SOURCES / TIINGO_API_KEY is not set — create a free key at tiingo.com and save it in SOURCES")
    return k


def _headers() -> dict:
    # Tiingo wants JSON content type and accepts the key as "Authorization: Token <key>",
    # which keeps it out of URLs.
    return {"Content-Type": "application/json", "Authorization": f"Token {_key()}"}


def test() -> str:
    # /api/test only echoes a greeting; fetch real data so a bad key or plan shows up here.
    d = get_json(f"{BASE}/tiingo/daily/aapl/prices", SOURCE, headers=_headers())
    if not isinstance(d, list) or not d:
        raise SourceError(SOURCE, f"resposta inesperada: {str(d)[:120]} / unexpected response: {str(d)[:120]}")
    return f"AAPL {d[-1].get('close')} em {d[-1].get('date', '')[:10]}"


def meta(ticker: str) -> dict:
    cache = store.kv_get(f"tiingo:meta:{ticker}")
    if cache:
        return json.loads(cache)
    d = get_json(f"{BASE}/tiingo/daily/{urllib.parse.quote(ticker.lower())}", SOURCE, headers=_headers())
    out = {"name": d.get("name"), "description": d.get("description"), "exchange": d.get("exchangeCode"),
           "start": d.get("startDate"), "end": d.get("endDate")}
    store.kv_set(f"tiingo:meta:{ticker}", json.dumps(out))
    return out


def refresh(ticker: str, sec_id: str, years: int = 10) -> None:
    """Upsert daily bars into price_bar under sec_id (e.g. AAPL.US)."""
    stamp = store.kv_get(f"tiingo:{ticker}")
    if stamp and time.time() - float(stamp) < TTL:
        return
    last = store.one("SELECT MAX(date) AS d FROM price_bar WHERE ticker=? AND source=?", (sec_id, SOURCE))["d"]
    start = (date.fromisoformat(last) - timedelta(days=7)) if last else date.today() - timedelta(days=365 * years)
    params = urllib.parse.urlencode({"startDate": start.isoformat()})
    rows = get_json(f"{BASE}/tiingo/daily/{urllib.parse.quote(ticker.lower())}/prices?{params}", SOURCE, headers=_headers())
    if not isinstance(rows, list):
        raise SourceError(SOURCE, f"resposta inesperada: {str(rows)[:120]} / unexpected response: {str(rows)[:120]}")
    ingested = now_iso()
    conn = store.db()
    conn.executemany("INSERT OR REPLACE INTO price_bar VALUES (?,?,?,?,?,?,?,?,?,?,?)", [
        (sec_id, r["date"][:10], r.get("open"), r.get("high"), r.get("low"), r.get("close"), r.get("volume"), None,
         None, SOURCE, ingested) for r in rows if r.get("close") is not None])
    # adjusted closes and cash dividends live in their own table (Tiingo-specific fields)
    conn.execute("CREATE TABLE IF NOT EXISTS tiingo_extra (ticker TEXT, date TEXT, adj_close REAL, div_cash REAL, "
                 "split_factor REAL, PRIMARY KEY (ticker, date))")
    conn.executemany("INSERT OR REPLACE INTO tiingo_extra VALUES (?,?,?,?,?)", [
        (sec_id, r["date"][:10], r.get("adjClose"), r.get("divCash"), r.get("splitFactor")) for r in rows])
    conn.commit()
    store.kv_set(f"tiingo:{ticker}", str(time.time()))


IEX_FREQ = {"1m": "1min", "2m": "2min", "5m": "5min", "15m": "15min", "30m": "30min", "1h": "1hour", "90m": "90min"}
IEX_CAP = 9000      # Tiingo returns at most 10,000 bars per call and keeps the newest: stay under it per chunk
IEX_HIST_TTL = 6 * 3600
SESSION_SECONDS = 23400  # 09:30–16:00 ET


def _iso_epoch(s: str) -> int:
    return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())


def _iex(ticker: str, freq: str, start: date, end: date | None = None) -> list[dict]:
    q = {"startDate": start.isoformat(), "resampleFreq": freq, "columns": "open,high,low,close,volume"}
    if end:
        q["endDate"] = end.isoformat()
    rows = get_json(f"{BASE}/iex/{urllib.parse.quote(ticker.lower())}/prices?{urllib.parse.urlencode(q)}", SOURCE,
                    headers=_headers())
    if not isinstance(rows, list):
        raise SourceError(SOURCE, f"resposta inesperada: {str(rows)[:120]} / unexpected response: {str(rows)[:120]}")
    return [{"time": _iso_epoch(r["date"]), "open": r.get("open"), "high": r.get("high"), "low": r.get("low"),
             "close": r.get("close"), "volume": r.get("volume")} for r in rows if r.get("close") is not None]


def chunks(start: date, end: date, interval: str) -> list[tuple[date, date]]:
    """Date windows small enough that one regular-session call stays under the 10,000-bar cap."""
    per_day = SESSION_SECONDS // {"1m": 60, "2m": 120, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "90m": 5400}[interval]
    span = max(1, IEX_CAP // per_day)  # trading days per call; calendar days are never fewer
    out, s = [], start
    while s <= end:
        e = min(end, s + timedelta(days=span - 1))
        out.append((s, e))
        s = e + timedelta(days=1)
    return out


def intraday(ticker: str, interval: str, seconds: int) -> list[dict]:
    """IEX intraday bars (regular session, IEX-only volume), oldest first.

    1d / 5d mean the last 1 / 5 sessions (a Monday 1D shows Friday), longer ranges are calendar windows.
    Free plan: the hourly request budget is small, so days before the recent window are fetched once (in chunks
    under the bar cap) and kept IEX_HIST_TTL; each refresh asks only for the last few days and merges them in."""
    if interval not in IEX_FREQ:
        raise ValueError(f"intervalo intraday EUA deve ser um de {', '.join(IEX_FREQ)} / US intraday interval must be one of {', '.join(IEX_FREQ)}")
    freq = IEX_FREQ[interval]
    now = datetime.now(timezone.utc)
    sessions = {86400: 1, 5 * 86400: 5}.get(seconds)
    recent = now.date() - timedelta(days=(sessions or 1) + 4 if sessions else 1)  # weekend/holiday slack
    start = recent if sessions else (now - timedelta(seconds=seconds)).date()
    key = f"tiingo:iex:{ticker}:{interval}:{start.isoformat()}"
    hit = json.loads(store.kv_get(key) or "null")
    if hit and time.time() - hit["epoch"] < IEX_HIST_TTL:
        hist = hit["bars"]
    else:
        hist = [b for s, e in chunks(start, recent - timedelta(days=1), interval) for b in _iex(ticker, freq, s, e)]
        store.kv_set(key, json.dumps({"epoch": time.time(), "bars": hist}))
    merged = {b["time"]: b for b in hist}
    merged.update({b["time"]: b for b in _iex(ticker, freq, recent)})
    bars = [merged[t] for t in sorted(merged)]
    if sessions:  # a US regular session never crosses a UTC midnight
        days = sorted({time.strftime("%Y-%m-%d", time.gmtime(b["time"])) for b in bars})[-sessions:]
        return [b for b in bars if time.strftime("%Y-%m-%d", time.gmtime(b["time"])) in days]
    return [b for b in bars if b["time"] >= now.timestamp() - seconds]


def extras(sec_id: str) -> dict[str, dict]:
    store.db().execute("CREATE TABLE IF NOT EXISTS tiingo_extra (ticker TEXT, date TEXT, adj_close REAL, div_cash REAL, "
                       "split_factor REAL, PRIMARY KEY (ticker, date))")
    return {r["date"]: r for r in store.rows("SELECT * FROM tiingo_extra WHERE ticker=?", (sec_id,))}
