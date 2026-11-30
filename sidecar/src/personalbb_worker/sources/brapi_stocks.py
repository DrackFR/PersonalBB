"""brapi v2 company data: fundamentals, shareholders, ownership network and revenue sources.

Endpoints (brapi.dev/openapi.json, checked 2026-11-29 against public-ticker answers for PETR4/VALE3/ITUB4/MGLU3):

  GET /api/v2/stocks/{profile,statistics,financial-data,balance-sheet,income-statement,cash-flow,value-added}
      ?symbols=A,B (max 20) [&period=annual|quarterly&startDate=YYYY-MM-DD&endDate=YYYY-MM-DD]
      [&mode=current|history: statistics and financial-data only]
      -> {"results": [{"requestedSymbol", "symbol", "changed", "data"}], "requestedAt", "took"}
      `data` is the same object v1 returned for the matching `modules=` entry: profile = summaryProfile,
      statistics = defaultKeyStatistics (mode=history: the defaultKeyStatisticsHistory[Quarterly] rows),
      financial-data = financialData (…History[Quarterly]), the statements = balanceSheetHistory /
      incomeStatementHistory / cashflowHistory / valueAddedHistory (period=quarterly: the …Quarterly rows, 3-month
      flows). Field names are identical; ratios are fractions (0.0867 = 8.67%), money in currency units, newest first.
      Banks and insurers fill another chart of accounts (industrial fields null).
  GET /api/v2/stocks/quote?symbols=      price, names, marketCap, logourl (the v1 quote's top-level fields)
  GET /api/v2/stocks/shareholders?symbols=   CVM Formulário de Referência via brapi: holders (percent, 0-100),
      treasury, others, freeFloat, holderCounts, ultimateControllers, chain, stakes, filing {referenceDate, version,
      filedAt, sourceUrl}. Pro plan.
  GET /api/v2/stocks/ownership-network?symbol=&depth=1-4&minPercent=0-100&includePersons=&listedOnly=&limit=1-5000
      -> {root, nodes, edges (from = holder, to = held), cycles, controls, topControllers, truncated}. Pro plan.
  GET /api/v2/revenue-sources?symbols=|cnpjs=&startYear=&endYear=&period=annual|quarterly
      -> results[] with years[] {fiscalYear, segments[], activities[] {activity, share (fraction of the segment sum),
      value, growth}}, quarters[] (quarterly) and lookThrough (funds). Startup/Pro.
  GET /api/v2/revenue-sources/compare?activity=&startYear=&endYear=  -> {activity, issuers[]}. Startup/Pro; banks 400.
  GET /api/v2/revenue-sources/activities[?activity=]  -> {activities[] {code, label, cnae, parent, comparable}}. Public.

Without a token brapi answers only its four public test tickers; this client still requires BRAPI_TOKEN (like
brapi_pro) except for the activity list. Raw answers are cached in sqlite (own tables, created lazily) with source +
ingested_at, the stale copy is served after a failed refresh, and fixtures mode never touches the network. The token
travels via brapi_pro._get; it is never logged and SourceError messages carry no URL.
"""

import hashlib
import json
import re
import threading
import time

from .. import config, store
from ..net import SourceError, now_iso
from .brapi_pro import TOKEN_MISSING, TokenMissing, _get

SOURCE = "brapi v2"
MAX_SYMBOLS = 20
TTL = 12 * 3600                 # statements / TTM statistics move at most daily (same as brapi_pro.TTL)
PROFILE_TTL = 7 * 86400         # registry data barely changes (brapi: "consulte de novo poucas vezes")
QUOTE_TTL = 12 * 3600           # only feeds the v1-shaped fundamentals record (same TTL as brapi_pro)
OWNERSHIP_TTL = 24 * 3600       # a new FRE version shows up at brapi within a week
REVENUE_TTL = 24 * 3600         # annual / quarterly filings
ACTIVITIES_TTL = 7 * 86400

STOCK_ENDPOINTS = ("profile", "statistics", "financial-data", "balance-sheet", "income-statement", "cash-flow",
                   "value-added")
PERIODIC = set(STOCK_ENDPOINTS) - {"profile"}
HISTORY_MODE = {"statistics", "financial-data"}
_TTL = {"profile": PROFILE_TTL, "quote": QUOTE_TTL, "shareholders": OWNERSHIP_TTL}

# v1 `modules=` entry -> (v2 endpoint, params): the adapter that keeps the v1 record shape for every consumer.
MODULE_MAP = {
    "summaryProfile": ("profile", {}),
    "defaultKeyStatistics": ("statistics", {}),
    "defaultKeyStatisticsHistory": ("statistics", {"mode": "history", "period": "annual"}),
    "defaultKeyStatisticsHistoryQuarterly": ("statistics", {"mode": "history", "period": "quarterly"}),
    "financialData": ("financial-data", {}),
    "financialDataHistory": ("financial-data", {"mode": "history", "period": "annual"}),
    "financialDataHistoryQuarterly": ("financial-data", {"mode": "history", "period": "quarterly"}),
    "balanceSheetHistory": ("balance-sheet", {}),
    "balanceSheetHistoryQuarterly": ("balance-sheet", {"period": "quarterly"}),
    "incomeStatementHistory": ("income-statement", {}),
    "incomeStatementHistoryQuarterly": ("income-statement", {"period": "quarterly"}),
    "cashflowHistory": ("cash-flow", {}),
    "cashflowHistoryQuarterly": ("cash-flow", {"period": "quarterly"}),
    "valueAddedHistory": ("value-added", {}),
    "valueAddedHistoryQuarterly": ("value-added", {"period": "quarterly"}),
}
# Top-level fields of the v1 quote that /api/v2/stocks/quote carries.
QUOTE_KEYS = ("shortName", "longName", "currency", "regularMarketPrice", "regularMarketDayHigh", "regularMarketDayLow",
              "regularMarketDayRange", "regularMarketChange", "regularMarketChangePercent", "regularMarketTime",
              "marketCap", "regularMarketVolume", "regularMarketPreviousClose", "regularMarketOpen",
              "fiftyTwoWeekRange", "fiftyTwoWeekLow", "fiftyTwoWeekHigh", "logourl")

SCHEMA = """
CREATE TABLE IF NOT EXISTS brapi_v2_stock (
  endpoint TEXT NOT NULL, symbol TEXT NOT NULL, params TEXT NOT NULL,
  payload_json TEXT NOT NULL, fetched_epoch REAL NOT NULL,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL,
  PRIMARY KEY (endpoint, symbol, params)
);
CREATE TABLE IF NOT EXISTS brapi_v2_doc (
  k TEXT PRIMARY KEY, payload_json TEXT NOT NULL, fetched_epoch REAL NOT NULL,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL
);
"""

_local = threading.local()
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SYMBOL = re.compile(r"^[A-Z0-9]{4,6}[0-9]{1,2}[A-Z]?$")
_ACTIVITY = re.compile(r"^[a-z0-9_]+(\.[a-z0-9_]+)*$")


def _now() -> float:  # patched in tests for TTL checks
    return time.time()


def _db():
    conn = store.db()
    if getattr(_local, "ready", None) is not conn:
        conn.executescript(SCHEMA)
        _local.ready = conn
    return conn


# ------------------------------------------------------------------ parameter checks (ValueError = user mistake)

def symbols_of(raw) -> list[str]:
    items = raw if isinstance(raw, (list, tuple)) else re.split(r"[,\s;]+", str(raw or ""))
    out = []
    for x in items:
        x = str(x).strip().upper()
        if not x:
            continue
        if not _SYMBOL.match(x):
            raise ValueError(f"ticker inválido: {x} / invalid ticker: {x}")
        if x not in out:
            out.append(x)
    return out


def stock_params(endpoint: str, period=None, start=None, end=None, mode=None) -> dict:
    """The documented query surface of one /api/v2/stocks/<endpoint>, validated; defaults left out."""
    if endpoint not in STOCK_ENDPOINTS and endpoint != "quote":
        raise ValueError(f"endpoint brapi v2 desconhecido: {endpoint} / unknown brapi v2 endpoint: {endpoint}")
    p = {}
    if endpoint in PERIODIC:
        if period not in (None, "", "annual", "quarterly"):
            raise ValueError("period deve ser annual ou quarterly / period must be annual or quarterly")
        if period == "quarterly":
            p["period"] = "quarterly"
        for k, v in (("startDate", start), ("endDate", end)):
            if v:
                if not _DATE.match(str(v)):
                    raise ValueError(f"{k} no formato AAAA-MM-DD / {k} as YYYY-MM-DD")
                p[k] = str(v)
    if endpoint in HISTORY_MODE:
        if mode not in (None, "", "current", "history"):
            raise ValueError("mode deve ser current ou history / mode must be current or history")
        if mode == "history":
            p["mode"] = "history"
            p.setdefault("period", period or "annual")
    return p


def _sig(params: dict) -> str:
    return "&".join(f"{k}={params[k]}" for k in sorted(params))


def _ready():
    """None when the network may be used, else the reason (fixtures mode / no token)."""
    if config.MODE == "fixtures":
        return f"{SOURCE}: offline (fixtures mode)"
    if not config.BRAPI_TOKEN:
        return TOKEN_MISSING
    return None


# ------------------------------------------------------------------ per-symbol endpoints

def series(endpoint: str, symbols, params: dict | None = None, force: bool = False) -> dict:
    """One /api/v2/stocks/<endpoint> for many symbols (batches of MAX_SYMBOLS), cached per (endpoint, symbol, params).

    Returns {"records": {SYMBOL: {"ticker", "symbol", "changed", "data", "source", "ingested_at", "stale"}},
    "missing": [...], "errors": [...], "params": {...}}. A symbol brapi omits is missing; `data` may be None (brapi has
    no such data for it). No token and nothing cached -> TokenMissing; a failed refresh serves the stale copy."""
    syms = symbols_of(symbols)
    params = dict(params or {})
    sig = _sig(params)
    ttl = _TTL.get(endpoint, TTL)
    cache = {}
    if syms:
        marks = ",".join("?" * len(syms))
        for r in _db().execute(f"SELECT * FROM brapi_v2_stock WHERE endpoint=? AND params=? AND symbol IN ({marks})",
                               (endpoint, sig, *syms)).fetchall():
            cache[r["symbol"]] = dict(r)
    now = _now()
    records, errors, need = {}, [], []
    for s in syms:
        row = cache.get(s)
        if row and not force and now - row["fetched_epoch"] < ttl:
            records[s] = _rec(row, False)
        else:
            need.append(s)
    why = _ready() if need else None
    if why == TOKEN_MISSING and any(s not in cache for s in need):
        raise TokenMissing(TOKEN_MISSING)
    if why:
        errors.append(why)
    elif need:
        for i in range(0, len(need), MAX_SYMBOLS):
            batch = need[i:i + MAX_SYMBOLS]
            try:
                payload = _get(f"v2/stocks/{endpoint}", {"symbols": ",".join(batch), **params}, SOURCE)
            except SourceError as e:
                if e.status == 404:
                    continue
                errors.append(str(e))
                continue
            ingested = now_iso()
            conn = _db()
            for res in (payload or {}).get("results") or []:
                t = (res.get("requestedSymbol") or res.get("symbol") or "").upper()
                if t not in batch:
                    continue
                body = {"symbol": res.get("symbol"), "changed": bool(res.get("changed")), "data": res.get("data")}
                conn.execute("INSERT OR REPLACE INTO brapi_v2_stock VALUES (?,?,?,?,?,?,?)",
                             (endpoint, t, sig, json.dumps(body), now, SOURCE, ingested))
                records[t] = {"ticker": t, **body, "source": SOURCE, "ingested_at": ingested, "stale": False}
            conn.commit()
    for s in need:
        if s not in records and s in cache:
            records[s] = _rec(cache[s], True)
    return {"records": records, "missing": [s for s in syms if s not in records], "errors": errors,
            "params": params, "endpoint": endpoint}


def _rec(row: dict, stale: bool) -> dict:
    body = json.loads(row["payload_json"])
    return {"ticker": row["symbol"], **body, "source": row["source"], "ingested_at": row["ingested_at"], "stale": stale}


def stock(endpoint: str, symbols, period=None, start=None, end=None, mode=None, force=False) -> dict:
    """series() with the documented parameters validated (routes use this)."""
    return series(endpoint, symbols, stock_params(endpoint, period, start, end, mode), force=force)


def shareholders(symbols, force: bool = False) -> dict:
    return series("shareholders", symbols, {}, force=force)


# ------------------------------------------------------------------ whole-answer endpoints

def _doc(key: str, path: str, params: dict, ttl: float, force: bool, needs_token: bool = True) -> dict:
    """GET one v2 document, cached whole under `key`: {"data", "source", "ingested_at", "stale"}."""
    k = hashlib.sha1(f"{path}?{_sig(params)}".encode()).hexdigest()[:24]
    key = f"{key}:{k}"
    row = _db().execute("SELECT * FROM brapi_v2_doc WHERE k=?", (key,)).fetchone()
    if row and not force and _now() - row["fetched_epoch"] < ttl:
        return {"data": json.loads(row["payload_json"]), "source": row["source"], "ingested_at": row["ingested_at"],
                "stale": False}
    why = _ready() if needs_token else (f"{SOURCE}: offline (fixtures mode)" if config.MODE == "fixtures" else None)
    try:
        if why == TOKEN_MISSING:
            raise TokenMissing(TOKEN_MISSING)
        if why:
            raise SourceError(SOURCE, "offline (fixtures mode)")
        data = _get(path, params, SOURCE)
    except (SourceError, TokenMissing) as e:
        if row:
            return {"data": json.loads(row["payload_json"]), "source": row["source"], "ingested_at": row["ingested_at"],
                    "stale": True, "stale_error": str(e)}
        raise
    ingested = now_iso()
    conn = _db()
    conn.execute("INSERT OR REPLACE INTO brapi_v2_doc VALUES (?,?,?,?,?)", (key, json.dumps(data), _now(), SOURCE, ingested))
    conn.commit()
    return {"data": data, "source": SOURCE, "ingested_at": ingested, "stale": False}


def _bool(v, name: str):
    if v in (None, ""):
        return None
    s = str(v).strip().lower()
    if s in ("true", "1", "yes", "sim"):
        return "true"
    if s in ("false", "0", "no", "nao", "não"):
        return "false"
    raise ValueError(f"{name} deve ser true ou false / {name} must be true or false")


def _int(v, name: str, lo: int, hi: int):
    if v in (None, ""):
        return None
    try:
        x = int(str(v))
    except ValueError:
        raise ValueError(f"{name} deve ser inteiro / {name} must be an integer") from None
    if not lo <= x <= hi:
        raise ValueError(f"{name} entre {lo} e {hi} / {name} between {lo} and {hi}")
    return x


def network_params(symbol=None, depth=None, min_percent=None, include_persons=None, listed_only=None, limit=None) -> dict:
    p = {}
    if symbol:
        p["symbol"] = symbols_of(symbol)[0]
    if (d := _int(depth, "depth", 1, 4)) is not None:
        p["depth"] = d
    if min_percent not in (None, ""):
        try:
            m = float(str(min_percent).replace(",", "."))
        except ValueError:
            raise ValueError("minPercent deve ser número / minPercent must be a number") from None
        if not 0 <= m <= 100:
            raise ValueError("minPercent entre 0 e 100 / minPercent between 0 and 100")
        p["minPercent"] = m
    if (b := _bool(include_persons, "includePersons")) is not None:
        p["includePersons"] = b
    if (b := _bool(listed_only, "listedOnly")) is not None:
        p["listedOnly"] = b
    if (n := _int(limit, "limit", 1, 5000)) is not None:
        p["limit"] = n
    return p


def ownership_network(force: bool = False, **kw) -> dict:
    return _doc("net", "v2/stocks/ownership-network", network_params(**kw), OWNERSHIP_TTL, force)


def year_params(start_year=None, end_year=None) -> dict:
    p = {}
    if (a := _int(start_year, "startYear", 2000, 2100)) is not None:
        p["startYear"] = a
    if (b := _int(end_year, "endYear", 2000, 2100)) is not None:
        p["endYear"] = b
    if a is not None and b is not None and a > b:
        raise ValueError("startYear depois de endYear / startYear after endYear")
    return p


def activity_code(v, required: bool = True) -> str | None:
    s = str(v or "").strip().lower()
    if not s:
        if required:
            raise ValueError("informe activity=<código> (veja /api/revenue-sources/activities) / enter activity=<code>")
        return None
    if not _ACTIVITY.match(s) or len(s) > 100:
        raise ValueError(f"código de atividade inválido: {s} / invalid activity code: {s}")
    return s


def revenue_sources(symbols=(), cnpjs=(), start_year=None, end_year=None, period=None, force: bool = False) -> dict:
    """/api/v2/revenue-sources for up to 20 symbols / CNPJs (batched), cached per batch."""
    syms = symbols_of(symbols)
    cn = [re.sub(r"\D", "", c) for c in (cnpjs if isinstance(cnpjs, (list, tuple)) else str(cnpjs or "").split(","))]
    cn = [c for c in cn if c]
    if any(len(c) != 14 for c in cn):
        raise ValueError("CNPJ com 14 dígitos / CNPJ must have 14 digits")
    if not syms and not cn:
        raise ValueError("informe symbols=… ou cnpjs=… / enter symbols=… or cnpjs=…")
    if period not in (None, "", "annual", "quarterly"):
        raise ValueError("period deve ser annual ou quarterly / period must be annual or quarterly")
    base = year_params(start_year, end_year) | ({"period": "quarterly"} if period == "quarterly" else {})
    results, errors, ingested, stale = [], [], [], False
    jobs = [("symbols", syms[i:i + MAX_SYMBOLS]) for i in range(0, len(syms), MAX_SYMBOLS)] + \
           [("cnpjs", cn[i:i + MAX_SYMBOLS]) for i in range(0, len(cn), MAX_SYMBOLS)]
    raised = None
    for key, batch in jobs:
        try:
            d = _doc("rev", "v2/revenue-sources", {key: ",".join(batch), **base}, REVENUE_TTL, force)
        except (SourceError, TokenMissing) as e:
            errors.append(str(e))
            raised = raised or e
            continue
        results += (d["data"] or {}).get("results") or []
        ingested.append(d["ingested_at"])
        stale = stale or d["stale"]
    if not results and raised is not None:
        raise raised
    got = {(r.get("requestedSymbol") or "").upper() for r in results} | {re.sub(r"\D", "", r.get("cnpj") or "") for r in results}
    return {"results": results, "missing": [s for s in syms + cn if s not in got], "errors": errors, "params": base,
            "source": SOURCE, "ingested_at": min(ingested) if ingested else None, "stale": stale}


def revenue_compare(activity, start_year=None, end_year=None, force: bool = False) -> dict:
    return _doc("cmp", "v2/revenue-sources/compare", {"activity": activity_code(activity), **year_params(start_year, end_year)},
                REVENUE_TTL, force)


def revenue_activities(activity=None, force: bool = False) -> dict:
    """Public (no token needed, per brapi's docs)."""
    a = activity_code(activity, required=False)
    return _doc("act", "v2/revenue-sources/activities", {"activity": a} if a else {}, ACTIVITIES_TTL, force,
                needs_token=False)


# ------------------------------------------------------------------ v1 adapter (fundamentals)

def v1_records(tickers, modules, force: bool = False) -> dict:
    """The v1 /api/quote/{tickers}?modules=… record built from the v2 endpoints, so consumers keep reading the same
    shape: top-level quote fields from /v2/stocks/quote, then one key per requested module (MODULE_MAP).

    Returns {"records": {TICKER: data}, "missing": [...], "ingested_at": oldest, "stale": bool}. Raises SourceError
    (or TokenMissing) when any endpoint failed for the batch, so the caller falls back to v1 as a whole: a record
    mixing fresh and failed parts would look complete while it is not. A ticker the v2 quote omits is missing."""
    syms = symbols_of(tickers)
    mods = [m for m in modules if m in MODULE_MAP]
    unknown = [m for m in modules if m not in MODULE_MAP]
    if unknown:
        raise ValueError(f"módulo sem equivalente v2: {', '.join(unknown)} / module without a v2 equivalent: {', '.join(unknown)}")
    parts = {"quote": series("quote", syms, {}, force=force)}
    for m in mods:
        ep, params = MODULE_MAP[m]
        parts[m] = series(ep, syms, params, force=force)
    for name, p in parts.items():
        if p["errors"]:
            raise SourceError(SOURCE, f"{name}: {'; '.join(p['errors'])}")
    out, ingested, stale = {}, [], False
    for t in syms:
        q = parts["quote"]["records"].get(t)
        if not q or not isinstance(q.get("data"), dict):
            continue
        data = {"symbol": q.get("symbol") or t, **{k: q["data"].get(k) for k in QUOTE_KEYS if k in q["data"]}}
        ingested.append(q["ingested_at"])
        stale = stale or q["stale"]
        for m in mods:
            r = parts[m]["records"].get(t)
            if r is None or r.get("data") is None:
                continue
            data[m] = r["data"]
            ingested.append(r["ingested_at"])
            stale = stale or r["stale"]
        ks = data.get("defaultKeyStatistics")
        if isinstance(ks, dict):  # v1 copies these two to the top level; the v2 quote does not carry them
            data.setdefault("priceEarnings", ks.get("trailingPE"))
            data.setdefault("earningsPerShare", ks.get("earningsPerShare"))
        out[t] = data
    return {"records": out, "missing": [t for t in syms if t not in out],
            "ingested_at": min(ingested) if ingested else None, "stale": stale}
