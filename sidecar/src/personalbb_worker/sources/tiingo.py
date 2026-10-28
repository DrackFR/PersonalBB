"""Tiingo end-of-day US prices (free key: TIINGO_API_KEY).

Free tier (blueprint, checked 2026-10-27): 1,000 requests/day, 500 unique
symbols/month, split/dividend-adjusted closes. History is fetched once and then
refreshed incrementally, so a symbol costs about one request per refresh window.
"""

import json
import time
import urllib.parse
from datetime import date, timedelta

from .. import config, store
from ..net import SourceError, get_json, now_iso

SOURCE = "Tiingo"
TTL = 6 * 3600
BASE = "https://api.tiingo.com"


def _key() -> str:
    k = config.TIINGO_API_KEY
    if not k:
        raise SourceError(SOURCE, "TIINGO_API_KEY não definido — crie uma chave gratuita em tiingo.com e salve em SOURCES")
    return k


def _headers() -> dict:
    # Tiingo wants JSON content type and accepts the key as "Authorization: Token <key>",
    # which keeps it out of URLs.
    return {"Content-Type": "application/json", "Authorization": f"Token {_key()}"}


def test() -> str:
    # /api/test only echoes a greeting; fetch real data so a bad key or plan shows up here.
    d = get_json(f"{BASE}/tiingo/daily/aapl/prices", SOURCE, headers=_headers())
    if not isinstance(d, list) or not d:
        raise SourceError(SOURCE, f"resposta inesperada: {str(d)[:120]}")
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
        raise SourceError(SOURCE, f"resposta inesperada: {str(rows)[:120]}")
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


def extras(sec_id: str) -> dict[str, dict]:
    store.db().execute("CREATE TABLE IF NOT EXISTS tiingo_extra (ticker TEXT, date TEXT, adj_close REAL, div_cash REAL, "
                       "split_factor REAL, PRIMARY KEY (ticker, date))")
    return {r["date"]: r for r in store.rows("SELECT * FROM tiingo_extra WHERE ticker=?", (sec_id,))}
