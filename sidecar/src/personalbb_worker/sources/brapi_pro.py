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

Ratios in defaultKeyStatistics / financialData are fractions (0.07 = 7%).
Analyst fields (targetMeanPrice, recommendationKey, numberOfAnalystOpinions)
exist in financialData but are often null.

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
            "source": row["source"], "ingested_at": row["ingested_at"], "stale": stale}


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
    records, errors = {}, []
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
                              "ingested_at": ingested, "stale": False}
            conn.commit()
    for t in need:  # fall back to stale cache for anything not refreshed
        if t not in records and t in cache:
            records[t] = _record(cache[t], True)
    return {"records": records, "missing": [t for t in tickers if t not in records], "errors": errors}


# ------------------------------------------------------------------ asset list

def quote_list(force: bool = False) -> dict:
    """All B3 stocks with sector / market cap / volume (paginated, cached)."""
    row = _db().execute("SELECT * FROM brapi_pro_list WHERE k='stocks'").fetchone()
    if row and not force and _now() - row["fetched_epoch"] < LIST_TTL:
        return {"stocks": json.loads(row["payload_json"]), "source": row["source"],
                "ingested_at": row["ingested_at"], "stale": False}
    try:
        if config.MODE == "fixtures":
            raise SourceError(LIST_SOURCE, "offline (fixtures mode)")
        stocks = []
        for page in range(1, LIST_MAX_PAGES + 1):
            p = _get("quote/list", {"type": "stock", "limit": LIST_PAGE, "page": page}, LIST_SOURCE)
            stocks += p.get("stocks") or []
            if not p.get("hasNextPage"):
                break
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
    return {"stocks": stocks, "source": LIST_SOURCE, "ingested_at": ingested, "stale": False}
