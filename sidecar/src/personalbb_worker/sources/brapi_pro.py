"""brapi Pro fundamentals (paid token) and the brapi asset list.

Endpoints, checked against brapi's OpenAPI spec (brapi.dev/swagger/latest.json)
and a public-ticker sample response:

  GET /api/quote/{tickers}?modules=...   v1 quote; comma-separated tickers
      (Pro plan: up to 20 per request). Modules: summaryProfile,
      defaultKeyStatistics, financialData, balanceSheetHistory,
      incomeStatementHistory, cashflowHistory (+ ...Quarterly variants).
      Tickers without a quote are omitted from `results`; none -> HTTP 404.
  GET /api/quote/list                    stocks with sector, subsector,
      market_cap, volume; no token required; paginated with limit/page.
      Now the fallback of GET /api/v2/tickers (same rows, v2 field names:
      symbol, quote.lastPrice, assetType, logoUrl…; see v2_list_item).

Ratios in defaultKeyStatistics / financialData are fractions (0.07 = 7%).
Analyst fields (targetMeanPrice, recommendationKey, numberOfAnalystOpinions)
exist in financialData but are often null.

v2 first (user decision 2026-11-29): fundamentals() builds the same v1 record
from the /api/v2/stocks/* endpoints (brapi_stocks.v1_records: quote, profile,
statistics, financial-data, statements; identical field names) and asks v1
`modules=` only for the tickers v2 did not answer (record "api": "v1", the v2
reason in the result's "v2_error"). Consumers (COMP, sector panel, W fields,
DES/tear sheet, FFLD via COMP) keep reading the v1 shape.

Raw payloads are cached per ticker in sqlite (own tables, created lazily) with
source + ingested_at. The token goes in the query string like brapi.py; it is
never logged and SourceError messages carry no URL.
"""

import json
import threading
import time
import urllib.parse

from .. import config, net, store
from ..net import SourceError, now_iso

SOURCE = "brapi Pro"
SOURCE_V2 = "brapi v2"
V2_FIRST = True               # False pins the v1 `modules=` path (its own tests)
LIST_SOURCE = "brapi (lista de ativos)"
BASE = "https://brapi.dev/api"
MAX_PER_REQUEST = 20          # Pro plan limit (brapi.dev/pricing)
TTL = 12 * 3600               # statements/TTM stats move at most daily
LIST_TTL = 6 * 3600
LIST_PAGE = 2000              # documented max `limit`
LIST_MAX_PAGES = 5
MODULES = ("summaryProfile", "defaultKeyStatistics", "financialData", "balanceSheetHistory",
           "incomeStatementHistory", "cashflowHistory")
KNOWN_MODULES = set(MODULES) | {"valueAddedHistory", "balanceSheetHistoryQuarterly",
                                "incomeStatementHistoryQuarterly", "cashflowHistoryQuarterly",
                                "valueAddedHistoryQuarterly", "defaultKeyStatisticsHistory",
                                "defaultKeyStatisticsHistoryQuarterly", "financialDataHistory",
                                "financialDataHistoryQuarterly"}

TOKEN_MISSING = "brapi Pro token ausente (defina BRAPI_TOKEN)"

SCHEMA = """
CREATE TABLE IF NOT EXISTS brapi_pro_quote (
  ticker TEXT NOT NULL, modules TEXT NOT NULL,
  payload_json TEXT NOT NULL, fetched_epoch REAL NOT NULL,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL,
  PRIMARY KEY (ticker, modules)
);
CREATE TABLE IF NOT EXISTS brapi_pro_list (
  k TEXT PRIMARY KEY, payload_json TEXT NOT NULL, fetched_epoch REAL NOT NULL,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL
);
"""

_local = threading.local()


class TokenMissing(LookupError):
    """No BRAPI_TOKEN configured (HTTP 400 through app._run, not a provider failure)."""


def _now() -> float:  # patched in tests for TTL checks
    return time.time()


def _db():
    conn = store.db()
    if getattr(_local, "ready", None) is not conn:
        conn.executescript(SCHEMA)
        _local.ready = conn
    return conn


def _modules(modules) -> str:
    mods = [m.strip() for m in (modules.split(",") if isinstance(modules, str) else modules or MODULES) if m.strip()]
    bad = [m for m in mods if m not in KNOWN_MODULES]
    if bad:
        raise ValueError(f"módulo brapi desconhecido: {', '.join(bad)} / unknown brapi module: {', '.join(bad)}")
    return ",".join(sorted(set(mods)))


def _get(path: str, params: dict, source: str):
    if config.BRAPI_TOKEN:
        params = {**params, "token": config.BRAPI_TOKEN}
    return net.get_json(f"{BASE}/{path}?{urllib.parse.urlencode(params)}", source)


# ------------------------------------------------------------------ fundamentals

def _cached(tickers: list[str], mods: str) -> dict:
    if not tickers:
        return {}
    marks = ",".join("?" * len(tickers))
    rows = _db().execute(f"SELECT * FROM brapi_pro_quote WHERE modules=? AND ticker IN ({marks})",
                         (mods, *tickers)).fetchall()
    return {r["ticker"]: dict(r) for r in rows}


def _record(row: dict, stale: bool) -> dict:
    return {"ticker": row["ticker"], "data": json.loads(row["payload_json"]), "modules": row["modules"].split(","),
            "source": row["source"], "ingested_at": row["ingested_at"], "stale": stale,
            "api": "v2" if row["source"] == SOURCE_V2 else "v1"}


def fundamentals(tickers, modules=None, force: bool = False) -> dict:
    """Fetch quote + modules for many tickers (batches of MAX_PER_REQUEST).

    Returns {"records": {ticker: record}, "missing": [...], "errors": [...]}.
    Fresh cache rows are used as-is; on a failed refresh the stale copy is
    served with stale=True. No network in fixtures mode; no token -> TokenMissing
    unless everything needed is already cached.
    """
    tickers = list(dict.fromkeys(t.upper().strip() for t in tickers if t and t.strip()))
    mods = _modules(modules)
    cache = _cached(tickers, mods)
    now = _now()
    records, errors, errors_v2 = {}, [], None
    need = []
    for t in tickers:
        row = cache.get(t)
        if row and not force and now - row["fetched_epoch"] < TTL:
            records[t] = _record(row, False)
        else:
            need.append(t)
    if need and config.MODE == "fixtures":
        errors.append(f"{SOURCE}: offline (fixtures mode)")
    elif need and not config.BRAPI_TOKEN:
        if any(t not in cache for t in need):
            raise TokenMissing(TOKEN_MISSING)
        errors.append(TOKEN_MISSING)
    elif need:
        if V2_FIRST:
            need, errors_v2 = _v2_first(need, mods, now, records, force)
        for i in range(0, len(need), MAX_PER_REQUEST):
            batch = need[i:i + MAX_PER_REQUEST]
            try:
                payload = _get(f"quote/{urllib.parse.quote(','.join(batch), safe=',')}", {"modules": mods}, SOURCE)
            except SourceError as e:
                if e.status == 404:  # brapi: none of the tickers has a quote
                    continue
                errors.append(str(e))
                continue
            ingested = now_iso()
            conn = _db()
            for res in payload.get("results") or []:
                t = (res.get("requestedSymbol") or res.get("symbol") or "").upper()
                if t not in batch:
                    continue
                conn.execute("INSERT OR REPLACE INTO brapi_pro_quote VALUES (?,?,?,?,?,?)",
                             (t, mods, json.dumps(res), now, SOURCE, ingested))
                records[t] = {"ticker": t, "data": res, "modules": mods.split(","), "source": SOURCE,
                              "ingested_at": ingested, "stale": False, "api": "v1"}
            conn.commit()
    need = [t for t in tickers if t not in records]
    for t in need:  # fall back to stale cache for anything not refreshed
        if t in cache:
            records[t] = _record(cache[t], True)
    out = {"records": records, "missing": [t for t in tickers if t not in records], "errors": errors}
    out["source"] = SOURCE_V2 if records and all(r["api"] == "v2" for r in records.values()) else SOURCE
    if errors_v2:
        out["v2_error"] = errors_v2
    return out


def _v2_first(need: list[str], mods: str, now: float, records: dict, force: bool) -> tuple[list[str], str | None]:
    """Fill `records` from brapi v2 (v1-shaped); returns the tickers v2 did not answer and the reason, if any."""
    from . import brapi_stocks  # lazy: brapi_stocks imports this module
    got, missing, reason = {}, list(need), None
    for i in range(0, len(need), MAX_PER_REQUEST):
        batch = need[i:i + MAX_PER_REQUEST]
        try:
            res = brapi_stocks.v1_records(batch, mods.split(","), force=force)
        except (SourceError, LookupError, ValueError) as e:  # LookupError: TokenMissing; ValueError: a symbol v2 refuses
            reason = str(e) or type(e).__name__
            continue
        got.update(res["records"])
    if got:
        ingested = now_iso()
        conn = _db()
        for t, data in got.items():
            conn.execute("INSERT OR REPLACE INTO brapi_pro_quote VALUES (?,?,?,?,?,?)",
                         (t, mods, json.dumps(data), now, SOURCE_V2, ingested))
            records[t] = {"ticker": t, "data": data, "modules": mods.split(","), "source": SOURCE_V2,
                          "ingested_at": ingested, "stale": False, "api": "v2"}
        conn.commit()
    missing = [t for t in need if t not in got]
    if missing and reason is None:
        reason = f"{SOURCE_V2}: sem dados para {', '.join(missing)} / no data for {', '.join(missing)}"
    return missing, (reason if missing else None)


# ------------------------------------------------------------------ asset list

def v2_list_item(s: dict) -> dict:
    """One /api/v2/tickers row in the /api/quote/list shape (stock, name, close, change, volume, market_cap, sector,
    subsector, type, subType, logo). Checked on 2026-11-29: the 781 stocks of both lists agree on every field."""
    q = s.get("quote") if isinstance(s.get("quote"), dict) else {}
    return {"stock": s.get("symbol"), "name": s.get("name"), "close": q.get("lastPrice"), "change": q.get("changePercent"),
            "volume": q.get("volume"), "market_cap": q.get("marketCap"), "sector": s.get("sector"),
            "subsector": s.get("subsector"), "type": s.get("assetType"), "subType": s.get("subType"), "logo": s.get("logoUrl")}


def v2_list_page(payload) -> tuple[list[dict], bool]:
    """(rows in the v1 shape, has next page) of one /api/v2/tickers answer; BrapiUnusable when it is not one."""
    from ..brapifirst import BrapiUnusable
    rows = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise BrapiUnusable("brapi v2 tickers: resposta sem results / answer without results")
    return ([v2_list_item(s) for s in rows if isinstance(s, dict) and s.get("isActive") is not False],
            bool((payload.get("pagination") or {}).get("hasNextPage")))


def get_v2(path: str, params: dict, source: str):
    """_get for a v2 path: a body that is not JSON is a SourceError (brapifirst then falls back) instead of the
    ValueError json raises, which brapifirst would read as bad user input."""
    try:
        return _get(path, params, source)
    except ValueError as e:
        raise SourceError(source, f"{path}: resposta não é JSON / response is not JSON") from e


def _list_pages(path: str, params: dict) -> list[dict]:
    stocks = []
    for page in range(1, LIST_MAX_PAGES + 1):
        if path == "v2/tickers":
            rows, more = v2_list_page(get_v2(path, {**params, "page": page}, LIST_SOURCE))
        else:
            p = _get(path, {**params, "page": page}, LIST_SOURCE)
            rows, more = p.get("stocks") or [], p.get("hasNextPage")
        stocks += rows
        if not more:
            break
    return stocks


def quote_list(force: bool = False) -> dict:
    """All B3 stocks with sector / market cap / volume (paginated, cached). brapi v2 /api/v2/tickers first, the v1
    /api/quote/list when it fails (brapifirst; with a token, like the price path — without one v1 only, as before)."""
    from .. import brapifirst
    row = _db().execute("SELECT * FROM brapi_pro_list WHERE k='stocks'").fetchone()
    if row and not force and _now() - row["fetched_epoch"] < LIST_TTL:
        return {"stocks": json.loads(row["payload_json"]), "source": row["source"],
                "ingested_at": row["ingested_at"], "stale": False}
    try:
        if config.MODE == "fixtures":
            raise SourceError(LIST_SOURCE, "offline (fixtures mode)")
        got = brapifirst.prefer(
            lambda: {"stocks": _list_pages("v2/tickers", {"type": "stock", "limit": LIST_PAGE})},
            lambda: {"stocks": _list_pages("quote/list", {"type": "stock", "limit": LIST_PAGE})},
            what="lista de ativos", usable=lambda d: bool(d["stocks"]))
        stocks = got["stocks"]
    except SourceError:
        if row:
            return {"stocks": json.loads(row["payload_json"]), "source": row["source"],
                    "ingested_at": row["ingested_at"], "stale": True}
        raise
    # logo: brapi's icon URL (https://icons.brapi.dev/icons/<TICKER>.svg), read by logos.py for GET /api/logo/<ticker>
    keep = ("stock", "name", "close", "change", "volume", "market_cap", "sector", "subsector", "type", "subType", "logo")
    stocks = [{k: s.get(k) for k in keep} for s in stocks if s.get("stock")]
    ingested = now_iso()
    conn = _db()
    conn.execute("INSERT OR REPLACE INTO brapi_pro_list VALUES ('stocks',?,?,?,?)",
                 (json.dumps(stocks), _now(), LIST_SOURCE, ingested))
    conn.commit()
    api = {"brapi_api": "v2" if got["source_used"] == "brapi" else "v1"}
    if got.get("brapi_error") and brapifirst.brapi_ready() is None:
        api["brapi_v2_error"] = got["brapi_error"]  # v2 was tried and failed (not merely skipped without a token)
    return {"stocks": stocks, "source": LIST_SOURCE, "ingested_at": ingested, "stale": False, **api}
