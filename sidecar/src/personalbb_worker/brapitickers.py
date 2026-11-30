"""brapi v2 tickers and field dictionary, the v2 stocks routes with their full parameters, and the LEDGER ticker check.

Endpoints (brapi OpenAPI, https://brapi.dev/openapi.json, checked 2026-11-29 with live public answers):

  GET /api/v2/tickers           search, sortBy (symbol name close change volume marketCap), sortOrder, page, limit
                                (max 2000), sector, subsector, type (stock fund bdr), subType (stock unit fii etf fi-infra
                                fi-agro fip fidc bdr). No token. Rows: symbol, name, longName, assetType, subType,
                                sector, subsector, isActive, logoUrl, quote {lastPrice, changePercent, volume,
                                marketCap}; plus indexes, facets, pagination. Fallback: v1 /api/quote/list.
  GET /api/v2/tickers/resolve   symbols (up to 20). status active | renamed | unknown, symbol = the current ticker,
                                effectiveDate, conversionRatio (new shares per old share, conversions only). No token.
  GET /api/v2/tickers/renames   symbols (up to 20), search, startDate, endDate (effective date). oldSymbol, newSymbol,
                                canonicalSymbol, effectiveDate, conversionRatio. No token.
  GET /api/v2/tickers/coverage  symbols (up to 20). status available | renamed | unknown | wrong_endpoint, assetType,
                                subType, availableData {quote, historical, stockDividends, fiiDividends, profile,
                                statistics, financialStatements, fii*, fund*}, recommendedEndpoints. No token.
  GET /api/v2/dictionary        search, category. key, label (pt), description, calculation, type, unit, category,
                                endpoints. No token. Read once in full (~360 fields, cached a week) and filtered here
                                with brapi's documented semantics (search: case-insensitive in key, label, description,
                                category and endpoints; category: exact).
  GET /api/v2/stocks/quote, /historical, /dividends   the price path's routes (sources/brapi.py), here with every
                                documented parameter for the UI; v1 /api/quote/{tickers} is the fallback.

The resolution never rewrites anything: the LEDGER keeps the codes the user typed, and a price request for an old code
is redirected to the current one only for a plain rename (no conversion ratio), only when the old code is not in the
CVM registry and has no bars of its own, and the answer says so (resolved_from). A conversion (BRFS3 -> MBRF3, ratio
0.8521) keeps its own history at brapi, so it is reported, never followed.

Answers are cached in brapi_ticker_cache (source + ingested_at; stale copy on failure; fixtures mode never fetches).
The cache is personal for ASK: the tickers it holds include the ones the LEDGER check looked up.
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.parse

from . import brapifirst, config, store
from .net import SourceError, now_iso
from .sources import brapi, brapi_pro

SOURCE = "brapi (tickers)"
STOCKS_SOURCE = "brapi"
RESOLVE_TTL = 24 * 3600
RENAMES_TTL = 24 * 3600
COVERAGE_TTL = 24 * 3600
DICT_TTL = 7 * 24 * 3600
LIST_TTL = 15 * 60
STOCKS_TTL = 15 * 60
MAX_SYMBOLS = 20  # documented per-request limit of resolve / renames / coverage
MAX_PORTFOLIO = 100
B3_RE = re.compile(r"^[A-Z]{4}\d{1,2}[A-Z]?$")  # B3 cash-market codes (PETR4, BOVA11, AXIA6, KLBN11, ...)
SYM_RE = re.compile(r"^[A-Z0-9^.]{2,16}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

LIST_SORT = ("symbol", "name", "close", "change", "volume", "marketCap")
TYPES = ("stock", "fund", "bdr")
SUBTYPES = ("stock", "unit", "fii", "etf", "fi-infra", "fi-agro", "fip", "fidc", "bdr")
INTERVALS = ("1m", "2m", "5m", "15m", "30m", "60m", "90m", "1h", "1d", "5d", "1wk", "1mo", "3mo")
DIV_SORT = ("paymentDate", "lastDatePrior", "approvedOn", "rate")
ORDERS = ("asc", "desc")

SCHEMA = """
CREATE TABLE IF NOT EXISTS brapi_ticker_cache (
  kind TEXT NOT NULL, k TEXT NOT NULL,
  payload_json TEXT NOT NULL, fetched_epoch REAL NOT NULL,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL,
  PRIMARY KEY (kind, k)
);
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


def _get_cached(kind: str, k: str):
    return _db().execute("SELECT * FROM brapi_ticker_cache WHERE kind=? AND k=?", (kind, k)).fetchone()


def _put(kind: str, k: str, payload, source: str = SOURCE) -> str:
    ingested = now_iso()
    conn = _db()
    conn.execute("INSERT OR REPLACE INTO brapi_ticker_cache VALUES (?,?,?,?,?,?)",
                 (kind, k, json.dumps(payload), _now(), source, ingested))
    conn.commit()
    return ingested


def _cached_call(kind: str, k: str, ttl: float, fetch, force: bool = False, source: str = SOURCE) -> dict:
    """{"data", "source", "ingested_at", "stale"[, "stale_error"]}: a fresh cache row, else fetch() (stored), else
    the stale row after a failure. Fixtures mode never fetches."""
    row = _get_cached(kind, k)
    if row and not force and _now() - row["fetched_epoch"] < ttl:
        return {"data": json.loads(row["payload_json"]), "source": row["source"], "ingested_at": row["ingested_at"],
                "stale": False}
    try:
        if config.MODE == "fixtures":
            raise SourceError(source, "offline (fixtures mode)")
        data = fetch()
    except SourceError as e:
        if row:
            return {"data": json.loads(row["payload_json"]), "source": row["source"], "ingested_at": row["ingested_at"],
                    "stale": True, "stale_error": str(e)}
        raise
    return {"data": data, "source": source, "ingested_at": _put(kind, k, data, source), "stale": False}


# ------------------------------------------------------------------ input

def _one_of(q: dict, key: str, allowed: tuple, default=None):
    v = (q.get(key) or "").strip()
    if not v:
        return default
    for a in allowed:
        if v.lower() == a.lower():
            return a
    raise ValueError(f"{key} deve ser um de {', '.join(allowed)} / {key} must be one of {', '.join(allowed)}")


def _date(q: dict, key: str) -> str | None:
    v = (q.get(key) or "").strip()
    if v and not DATE_RE.match(v):
        raise ValueError(f"{key} no formato AAAA-MM-DD / {key} as YYYY-MM-DD")
    return v or None


def _int(q: dict, key: str, lo: int, hi: int) -> int | None:
    v = (q.get(key) or "").strip()
    if not v:
        return None
    if not v.isdigit() or not lo <= int(v) <= hi:
        raise ValueError(f"{key} entre {lo} e {hi} / {key} between {lo} and {hi}")
    return int(v)


def symbols_of(q: dict, max_n: int = MAX_SYMBOLS) -> tuple[list[str], str, list[str]]:
    """(B3 tickers, scope, skipped) from symbols= / tickers= or scope=portfolio (the LEDGER's open positions; codes of
    other markets — .US, crypto — are skipped, not sent to brapi)."""
    key = "symbols" if (q.get("symbols") or "").strip() else "tickers"
    tickers, scope = brapifirst.scope_tickers(q, key)
    skipped = []
    if scope == "portfolio":
        keep = [t for t in tickers if B3_RE.match(t)]
        skipped = [t for t in tickers if not B3_RE.match(t)]
        tickers = keep[:MAX_PORTFOLIO]
    else:
        bad = [t for t in tickers if not SYM_RE.match(t)]
        if bad:
            raise ValueError(f"ticker inválido: {', '.join(bad[:5])} / invalid ticker")
        if len(tickers) > max_n:
            raise ValueError(f"até {max_n} tickers por consulta / at most {max_n} tickers per request")
    return tickers, scope, skipped


# ------------------------------------------------------------------ per-ticker answers (resolve, coverage)

def _per_ticker(kind: str, path: str, tickers: list[str], ttl: float, force: bool = False) -> dict:
    """{ticker: raw result} for resolve / coverage: fresh rows from the cache, the rest asked in batches of 20, a stale
    row when its batch fails. Also {"errors", "stale", "ingested_at"}."""
    tickers = list(dict.fromkeys(tickers))
    rows = {}
    if tickers:
        marks = ",".join("?" * len(tickers))
        rows = {r["k"]: r for r in _db().execute(f"SELECT * FROM brapi_ticker_cache WHERE kind=? AND k IN ({marks})",
                                                  (kind, *tickers)).fetchall()}
    now = _now()
    out, errors, stamps = {}, [], []
    need = []
    for t in tickers:
        r = rows.get(t)
        if r and not force and now - r["fetched_epoch"] < ttl:
            out[t] = json.loads(r["payload_json"])
            stamps.append(r["ingested_at"])
        else:
            need.append(t)
    stale = False
    if need and config.MODE == "fixtures":
        errors.append(f"{SOURCE}: offline (fixtures mode)")
    elif need:
        for i in range(0, len(need), MAX_SYMBOLS):
            batch = need[i:i + MAX_SYMBOLS]
            try:
                p = brapi_pro.get_v2(path, {"symbols": ",".join(batch)}, SOURCE)
            except SourceError as e:
                errors.append(str(e))
                continue
            got = [r for r in (p.get("results") if isinstance(p, dict) else None) or [] if isinstance(r, dict)]
            if not got:
                errors.append(f"{SOURCE}: resposta sem results / answer without results")
                continue
            ingested = now_iso()
            conn = _db()
            for r in got:
                t = str(r.get("requestedSymbol") or r.get("symbol") or "").upper()
                if t in batch:
                    conn.execute("INSERT OR REPLACE INTO brapi_ticker_cache VALUES (?,?,?,?,?,?)",
                                 (kind, t, json.dumps(r), now, SOURCE, ingested))
                    out[t] = r
                    stamps.append(ingested)
            conn.commit()
    for t in need:
        if t not in out and t in rows:
            out[t] = json.loads(rows[t]["payload_json"])
            stamps.append(rows[t]["ingested_at"])
            stale = True
    return {"results": out, "errors": errors, "stale": stale, "ingested_at": max(stamps, default=None)}


def resolve_item(t: str, r: dict | None) -> dict:
    r = r or {}
    cur = str(r.get("symbol") or t).upper()
    return {"ticker": t, "current": cur, "changed": bool(r.get("changed")) or cur != t,
            "status": r.get("status") or ("unknown" if not r else "active"),
            "effective_date": r.get("effectiveDate"), "conversion_ratio": r.get("conversionRatio")}


def coverage_item(t: str, r: dict | None) -> dict:
    r = r or {}
    avail = r.get("availableData") if isinstance(r.get("availableData"), dict) else {}
    return {"ticker": t, "current": str(r.get("symbol") or t).upper(), "changed": bool(r.get("changed")),
            "status": r.get("status") or "unknown", "asset_type": r.get("assetType"), "sub_type": r.get("subType"),
            "available": {k: bool(v) for k, v in avail.items()},
            "endpoints": r.get("recommendedEndpoints") if isinstance(r.get("recommendedEndpoints"), dict) else {}}


def resolve(tickers: list[str], force: bool = False) -> dict:
    got = _per_ticker("resolve", "v2/tickers/resolve", tickers, RESOLVE_TTL, force)
    items = [resolve_item(t, got["results"].get(t)) for t in tickers if t in got["results"]]
    missing = [t for t in tickers if t not in got["results"]]
    if missing and not items and got["errors"]:
        raise SourceError(SOURCE, "; ".join(got["errors"]))
    return {"items": items, "missing": missing, "errors": got["errors"], "stale": got["stale"],
            "source": SOURCE, "ingested_at": got["ingested_at"], "source_used": "brapi"}


def coverage(tickers: list[str], force: bool = False) -> dict:
    got = _per_ticker("coverage", "v2/tickers/coverage", tickers, COVERAGE_TTL, force)
    items = [coverage_item(t, got["results"].get(t)) for t in tickers if t in got["results"]]
    missing = [t for t in tickers if t not in got["results"]]
    if missing and not items and got["errors"]:
        raise SourceError(SOURCE, "; ".join(got["errors"]))
    return {"items": items, "missing": missing, "errors": got["errors"], "stale": got["stale"],
            "source": SOURCE, "ingested_at": got["ingested_at"], "source_used": "brapi"}


def renames(symbols: list[str] | None = None, search: str | None = None, start: str | None = None,
            end: str | None = None, force: bool = False) -> dict:
    params = {k: v for k, v in (("symbols", ",".join(symbols or [])), ("search", search), ("startDate", start),
                                ("endDate", end)) if v}
    got = _cached_call("renames", json.dumps(params, sort_keys=True), RENAMES_TTL,
                       lambda: brapi_pro.get_v2("v2/tickers/renames", params, SOURCE), force)
    rows = (got["data"].get("results") if isinstance(got["data"], dict) else None) or []
    items = [{"old": x.get("oldSymbol"), "new": x.get("newSymbol"), "current": x.get("canonicalSymbol"),
              "effective_date": x.get("effectiveDate"), "conversion_ratio": x.get("conversionRatio")}
             for x in rows if isinstance(x, dict)]
    return {"items": items, "count": len(items), "params": params, "source": got["source"],
            "ingested_at": got["ingested_at"], "stale": got["stale"], "source_used": "brapi",
            **({"stale_error": got["stale_error"]} if got.get("stale_error") else {})}


# ------------------------------------------------------------------ dictionary

def dictionary(search: str | None = None, category: str | None = None, force: bool = False) -> dict:
    """brapi's field dictionary, filtered here (search: case-insensitive in key, label, description, category and
    endpoints, also without accents; category: exact)."""
    import unicodedata
    got = _cached_call("dictionary", "all", DICT_TTL, lambda: brapi_pro.get_v2("v2/dictionary", {}, SOURCE), force)
    fields = [f for f in ((got["data"] or {}).get("fields") or []) if isinstance(f, dict) and f.get("key")]

    def fold(s) -> str:
        return "".join(c for c in unicodedata.normalize("NFD", str(s or "").lower()) if not unicodedata.combining(c))

    cats: dict[str, int] = {}
    for f in fields:
        cats[f.get("category") or ""] = cats.get(f.get("category") or "", 0) + 1
    out = fields
    if category:
        out = [f for f in out if (f.get("category") or "") == category]
    if search:
        s = fold(search)
        out = [f for f in out if s in fold(" ".join([str(f.get("key")), str(f.get("label")), str(f.get("description")),
                                                     str(f.get("category")), " ".join(f.get("endpoints") or [])]))]
    items = [{"key": f.get("key"), "label": f.get("label"), "description": f.get("description"),
              "calculation": f.get("calculation"), "type": f.get("type"), "unit": f.get("unit"),
              "category": f.get("category"), "endpoints": f.get("endpoints") or []} for f in out]
    return {"fields": items, "total": len(fields), "categories": [{"key": k, "n": n} for k, n in sorted(cats.items()) if k],
            "source": got["source"], "ingested_at": got["ingested_at"], "stale": got["stale"], "source_used": "brapi"}


# ------------------------------------------------------------------ ticker list (full parameters)

V1_LIST_SORT = {"name": "name", "close": "close", "change": "change", "volume": "volume", "marketCap": "market_cap_basic"}


def ticker_list(q: dict) -> dict:
    """GET /api/v2/tickers with every documented parameter; the v1 /api/quote/list on failure (rows in one shape)."""
    params = {"search": (q.get("search") or "").strip() or None, "sortBy": _one_of(q, "sortBy", LIST_SORT),
              "sortOrder": _one_of(q, "sortOrder", ORDERS), "page": _int(q, "page", 1, 10000),
              "limit": _int(q, "limit", 1, 2000), "sector": (q.get("sector") or "").strip() or None,
              "subsector": (q.get("subsector") or "").strip() or None, "type": _one_of(q, "type", TYPES),
              "subType": _one_of(q, "subType", SUBTYPES)}
    params = {k: v for k, v in params.items() if v is not None}

    def v2():
        p = brapi_pro.get_v2("v2/tickers", params, SOURCE)
        rows, more = brapi_pro.v2_list_page(p)
        pag = p.get("pagination") or {}
        return {"rows": rows, "indexes": p.get("indexes") or [], "facets": p.get("facets") or {},
                "pagination": {"page": pag.get("page"), "limit": pag.get("limit"), "total": pag.get("totalItems"),
                               "pages": pag.get("totalPages"), "has_next": more}}

    def v1():
        v1p = {k: v for k, v in params.items() if k != "sortBy"}
        if params.get("sortBy") in V1_LIST_SORT:
            v1p["sortBy"] = V1_LIST_SORT[params["sortBy"]]
        p = brapi_pro._get("quote/list", v1p, brapi_pro.LIST_SOURCE)
        rows = [{k: s.get(k) for k in ("stock", "name", "close", "change", "volume", "market_cap", "sector",
                                       "subsector", "type", "subType", "logo")} for s in p.get("stocks") or []]
        if params.get("sortBy") == "symbol":
            rows.sort(key=lambda r: r.get("stock") or "", reverse=params.get("sortOrder") == "desc")
        return {"rows": rows, "indexes": p.get("indexes") or [], "facets": {},
                "pagination": {"page": p.get("currentPage"), "limit": p.get("itemsPerPage"), "total": p.get("totalCount"),
                               "pages": p.get("totalPages"), "has_next": bool(p.get("hasNextPage"))}}

    k = json.dumps(params, sort_keys=True)
    row = _get_cached("tickers", k)
    if row and _now() - row["fetched_epoch"] < LIST_TTL and q.get("refresh") != "1":
        return {**json.loads(row["payload_json"]), "ingested_at": row["ingested_at"], "stale": False}
    try:
        out = brapifirst.prefer(v2, v1, what="lista de tickers", needs_token=False)
    except SourceError as e:
        if row:
            return {**json.loads(row["payload_json"]), "ingested_at": row["ingested_at"], "stale": True,
                    "stale_error": str(e)}
        raise
    out = {**out, "params": params, "source": SOURCE if out["source_used"] == "brapi" else brapi_pro.LIST_SOURCE}
    return {**out, "ingested_at": _put("tickers", k, out), "stale": False}


# ------------------------------------------------------------------ v2 stocks routes (full parameters)

def _day(epoch) -> str | None:
    try:
        return time.strftime("%Y-%m-%d", time.gmtime(int(epoch)))
    except (TypeError, ValueError, OverflowError):
        return None


def _v2_results(payload, what: str) -> list[dict]:
    res = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(res, list) or not res:
        raise brapifirst.BrapiUnusable(f"brapi v2 {what}: sem resultados / no results")
    return [{"ticker": str(r.get("requestedSymbol") or r.get("symbol") or "").upper(),
             "symbol": str(r.get("symbol") or "").upper(), "changed": bool(r.get("changed")),
             "data": r.get("data") if isinstance(r.get("data"), dict) else {}} for r in res if isinstance(r, dict)]


def _v1_quote(tickers: list[str], params: dict) -> list[dict]:
    """The v1 /api/quote/{tickers} results (the fallback of the three stocks routes)."""
    p = {**params}
    if config.BRAPI_TOKEN:
        p["token"] = config.BRAPI_TOKEN  # never logged: SourceError messages carry no URL
    url = f"{brapi.V1_BASE}/{urllib.parse.quote(','.join(tickers), safe=',')}?{urllib.parse.urlencode(p)}"
    payload = brapi.get_json(url, STOCKS_SOURCE)
    return [r for r in (payload.get("results") if isinstance(payload, dict) else None) or [] if isinstance(r, dict)]


SNAP_KEYS = ("shortName", "longName", "currency", "regularMarketPrice", "regularMarketDayHigh", "regularMarketDayLow",
             "regularMarketDayRange", "regularMarketChange", "regularMarketChangePercent", "regularMarketTime",
             "marketCap", "regularMarketVolume", "regularMarketPreviousClose", "regularMarketOpen", "fiftyTwoWeekRange",
             "fiftyTwoWeekLow", "fiftyTwoWeekHigh", "logourl")


def _stocks(kind: str, tickers: list[str], v2_params: dict, v2_fn, v1_fn, force: bool) -> dict:
    k = json.dumps({"t": tickers, **v2_params}, sort_keys=True)
    row = _get_cached(f"stocks/{kind}", k)
    if row and not force and _now() - row["fetched_epoch"] < STOCKS_TTL:
        return {**json.loads(row["payload_json"]), "ingested_at": row["ingested_at"], "stale": False}
    try:
        if config.MODE == "fixtures":
            raise SourceError(STOCKS_SOURCE, "offline (fixtures mode)")
        out = brapifirst.prefer(v2_fn, v1_fn, what=f"stocks/{kind}", needs_token=False,
                                usable=lambda d: bool(d.get("results")))
    except SourceError as e:
        if row:
            return {**json.loads(row["payload_json"]), "ingested_at": row["ingested_at"], "stale": True,
                    "stale_error": str(e)}
        raise
    out = {**out, "params": v2_params, "source": STOCKS_SOURCE,
           "brapi_api": "v2" if out["source_used"] == "brapi" else "v1"}
    return {**out, "ingested_at": _put(f"stocks/{kind}", k, out, STOCKS_SOURCE), "stale": False}


def stocks_quote(tickers: list[str], force: bool = False) -> dict:
    def v2():
        return {"results": _v2_results(brapi.v2_get("quote", {"symbols": ",".join(tickers)}), "quote")}

    def v1():
        return {"results": [{"ticker": str(r.get("requestedSymbol") or r.get("symbol") or "").upper(),
                             "symbol": str(r.get("symbol") or "").upper(), "changed": False,
                             "data": {k: r.get(k) for k in SNAP_KEYS if k in r}} for r in _v1_quote(tickers, {})]}
    return _stocks("quote", tickers, {}, v2, v1, force)


def _bars(rows) -> list[dict]:
    return [{**b, "day": _day(b.get("date"))} for b in rows or [] if isinstance(b, dict)]


def stocks_historical(tickers: list[str], q: dict, force: bool = False) -> dict:
    """Every documented parameter: range, interval, startDate, endDate, sortOrder, includeRaw (Pro). Bars keep brapi's
    fields (open/high/low/close as brapi adjusts them, adjustedClose with proceeds, raw* as traded) plus `day`."""
    rng = (q.get("range") or "").strip().lower() or None
    if rng and rng not in brapi.RANGES:
        raise ValueError(f"range deve ser um de {', '.join(brapi.RANGES)} / range must be one of {', '.join(brapi.RANGES)}")
    params = {"range": rng, "interval": _one_of(q, "interval", INTERVALS), "startDate": _date(q, "startDate"),
              "endDate": _date(q, "endDate"), "sortOrder": _one_of(q, "sortOrder", ORDERS),
              "includeRaw": "true" if (q.get("includeRaw") or "").lower() in ("1", "true", "sim") else None}
    params = {k: v for k, v in params.items() if v is not None}

    def v2():
        res = _v2_results(brapi.v2_get("historical", {"symbols": ",".join(tickers), **params}), "historical")
        return {"results": [{**r, "data": {**r["data"], "historicalDataPrice": _bars(r["data"].get("historicalDataPrice"))}}
                            for r in res]}

    def v1():
        p = {k: v for k, v in params.items() if k != "sortOrder"}
        out = []
        for r in _v1_quote(tickers, p):
            bars = _bars(r.get("historicalDataPrice"))
            bars.sort(key=lambda b: b.get("date") or 0, reverse=params.get("sortOrder", "desc") == "desc")
            out.append({"ticker": str(r.get("requestedSymbol") or r.get("symbol") or "").upper(),
                        "symbol": str(r.get("symbol") or "").upper(), "changed": False,
                        "data": {"usedInterval": r.get("usedInterval"), "usedRange": r.get("usedRange"),
                                 "historicalDataPrice": bars}})
        return {"results": out}
    return _stocks("historical", tickers, params, v2, v1, force)


def stocks_dividends(tickers: list[str], q: dict, force: bool = False) -> dict:
    """Every documented parameter: startDate / endDate (cash by paymentDate, share events by lastDatePrior), sortBy,
    sortOrder, includeRaw (Pro: rawRate, the declared amount). The rows are brapi's own: no restatement here (the
    price path's corrections live in sources/brapi.py)."""
    params = {"startDate": _date(q, "startDate"), "endDate": _date(q, "endDate"), "sortBy": _one_of(q, "sortBy", DIV_SORT),
              "sortOrder": _one_of(q, "sortOrder", ORDERS),
              "includeRaw": "true" if (q.get("includeRaw") or "").lower() in ("1", "true", "sim") else None}
    params = {k: v for k, v in params.items() if v is not None}

    def v2():
        return {"results": _v2_results(brapi.v2_get("dividends", {"symbols": ",".join(tickers), **params}), "dividends")}

    def v1():
        p = {"dividends": "true", **({"includeRaw": "true"} if params.get("includeRaw") else {})}
        lo, hi = params.get("startDate") or "", params.get("endDate") or "9999"
        key, rev = params.get("sortBy", "paymentDate"), params.get("sortOrder", "desc") == "desc"

        def keep(x, field):
            d = str(x.get(field) or "")[:10]
            return (not lo or d >= lo) and (not params.get("endDate") or (d and d <= hi))

        def order(xs):
            return sorted(xs, key=lambda x: (x.get(key) is not None, x.get(key) or ""), reverse=rev)
        out = []
        for r in _v1_quote(tickers, p):
            dd = r.get("dividendsData") or {}
            out.append({"ticker": str(r.get("requestedSymbol") or r.get("symbol") or "").upper(),
                        "symbol": str(r.get("symbol") or "").upper(), "changed": False,
                        "data": {"cashDividends": order([x for x in dd.get("cashDividends") or [] if keep(x, "paymentDate")]),
                                 "stockDividends": order([x for x in dd.get("stockDividends") or [] if keep(x, "lastDatePrior")]),
                                 "subscriptions": dd.get("subscriptions") or []}})
        return {"results": out}
    return _stocks("dividends", tickers, params, v2, v1, force)


# ------------------------------------------------------------------ resolution in the price path and the search

def lookup(ticker: str) -> dict | None:
    """brapi's resolution of one B3 code (cached a day), or None. Implicit calls (price path, search) only with a
    token, as the rest of the v2 price path (without one nothing changes), and never in fixtures mode."""
    t = (ticker or "").upper()
    if not B3_RE.match(t) or brapifirst.brapi_ready() is not None:
        return None
    try:
        got = _per_ticker("resolve", "v2/tickers/resolve", [t], RESOLVE_TTL)
    except Exception:  # the lookup is a convenience: the price path goes on without it
        return None
    r = got["results"].get(t)
    return resolve_item(t, r) if r else None


def redirect(ticker: str) -> dict | None:
    """The current code to serve instead of an old one: only a plain rename (status renamed, no conversion ratio), and
    only when the old code has no bars of its own in price_bar (an imported COTAHIST under the old code wins)."""
    t = (ticker or "").upper()
    if not B3_RE.match(t) or store.one("SELECT 1 FROM price_bar WHERE ticker=? LIMIT 1", (t,)):
        return None
    r = lookup(t)
    if not r or r["status"] != "renamed" or r["current"] == t:
        return None
    note = (f"{t} foi renomeado para {r['current']}" + (f" em {r['effective_date']}" if r.get("effective_date") else "")
            + f"; dados de {r['current']} / {t} was renamed {r['current']}; showing {r['current']}")
    if r.get("conversion_ratio") is not None:
        return {**r, "followed": False,
                "note": (f"{t} foi convertido em {r['current']} ({r['conversion_ratio']} nova por antiga"
                         + (f", em {r['effective_date']}" if r.get("effective_date") else "")
                         + f"); o histórico de {t} é próprio e não foi trocado / converted into {r['current']}; "
                         f"{t} keeps its own history")}
    return {**r, "followed": True, "note": note}


def search_item(term: str) -> dict | None:
    """A search-dropdown row for an old code (the current ticker, with the old one in resolved_from)."""
    r = lookup(term)
    if not r or r["status"] != "renamed" or r["current"] == r["ticker"]:
        return None
    when = f" ({r['effective_date']})" if r.get("effective_date") else ""
    conv = f", conversão {r['conversion_ratio']}" if r.get("conversion_ratio") is not None else ""
    return {"ticker": r["current"], "name": f"{r['ticker']} → {r['current']}{when}{conv}", "resolved_from": r["ticker"]}


# ------------------------------------------------------------------ LEDGER check

def check(q: dict) -> dict:
    """Carteira check: every held B3 code resolved (old codes / renames -> current) and its brapi coverage. Notices
    only: the LEDGER is never rewritten. Without tickers= it reads the LEDGER (scope=portfolio)."""
    if not (q.get("tickers") or q.get("symbols") or "").strip():
        q = {**q, "scope": "portfolio"}
    try:
        tickers, scope, skipped = symbols_of(q, MAX_PORTFOLIO)
    except ValueError as e:
        if "carteira vazia" in str(e):
            return {"scope": "portfolio", "items": [], "skipped": [], "summary": {"n": 0}, "notices": [],
                    "note": str(e), "ledger_unchanged": True}
        raise
    errors = []
    empty = {"items": [], "stale": False, "ingested_at": None}
    try:
        res = resolve(tickers)
    except SourceError as e:
        res = empty
        errors.append(str(e))
    try:
        cov = coverage(tickers)
    except SourceError as e:
        cov = empty
        errors.append(str(e))
    errors += res.get("errors") or []
    errors += cov.get("errors") or []
    rmap = {i["ticker"]: i for i in res["items"]}
    cmap = {i["ticker"]: i for i in cov["items"]}
    items, notices = [], []
    summary = {"n": len(tickers), "ok": 0, "renamed": 0, "unknown": 0, "uncovered": 0, "unchecked": 0}
    for t in tickers:
        r, c = rmap.get(t), cmap.get(t)
        av = (c or {}).get("available") or {}
        covered = None if c is None else (c["status"] in ("available", "renamed") and bool(av.get("quote") or av.get("historical")))
        if r is None and c is None:
            status = "unchecked"
        elif (r and r["status"] == "renamed") or (c and c["status"] == "renamed"):
            status = "renamed"
        elif (r and r["status"] == "unknown") or (c and c["status"] in ("unknown", "wrong_endpoint")):
            status = "unknown"
        elif covered is False:
            status = "uncovered"
        else:
            status = "ok"
        summary[status] += 1
        cur = (r or {}).get("current") or (c or {}).get("current") or t
        item = {"ticker": t, "status": status, "current": cur, "effective_date": (r or {}).get("effective_date"),
                "conversion_ratio": (r or {}).get("conversion_ratio"), "asset_type": (c or {}).get("asset_type"),
                "sub_type": (c or {}).get("sub_type"), "available": av, "covered": covered}
        if status == "renamed":
            conv = item["conversion_ratio"]
            item["notice"] = {
                "pt": f"{t} agora negocia como {cur}" + (f" desde {item['effective_date']}" if item["effective_date"] else "")
                      + (f" (conversão: {conv} ação nova por antiga; o histórico de {t} continua separado)" if conv is not None else "")
                      + ". O LEDGER não foi alterado: registre a troca se quiser seguir pelo código novo.",
                "en": f"{t} now trades as {cur}" + (f" since {item['effective_date']}" if item["effective_date"] else "")
                      + (f" (conversion: {conv} new share per old; {t} keeps its own history)" if conv is not None else "")
                      + ". The LEDGER was not changed: record the swap if you want to follow the new code."}
        elif status == "unknown":
            item["notice"] = {"pt": f"{t} não está na lista de tickers da brapi (código antigo, deslistado ou digitado errado?).",
                              "en": f"{t} is not in brapi's ticker list (old code, delisted or mistyped?)."}
        elif status == "uncovered":
            item["notice"] = {"pt": f"A brapi não tem cotação nem histórico de {t}: os preços dependem de COTAHIST importado.",
                              "en": f"brapi has no quote or history for {t}: prices depend on imported COTAHIST."}
        if item.get("notice"):
            notices.append(item["notice"])
        items.append(item)
    return {"scope": scope, "items": items, "skipped": skipped, "summary": summary, "notices": notices,
            "errors": errors, "stale": bool(res.get("stale") or cov.get("stale")),
            "ingested_at": max([x for x in (res.get("ingested_at"), cov.get("ingested_at")) if x], default=None),
            "source": SOURCE, "source_used": "brapi", "ledger_unchanged": True}


# ------------------------------------------------------------------ routes

def h_tickers(q):
    return ticker_list(q)


def h_resolve(q):
    tickers, scope, skipped = symbols_of(q, MAX_SYMBOLS)
    return {**resolve(tickers, q.get("refresh") == "1"), "scope": scope, "skipped": skipped}


def h_coverage(q):
    tickers, scope, skipped = symbols_of(q, MAX_SYMBOLS)
    return {**coverage(tickers, q.get("refresh") == "1"), "scope": scope, "skipped": skipped}


def h_renames(q):
    raw = (q.get("symbols") or q.get("tickers") or "").strip()
    syms, scope, skipped = (symbols_of(q, MAX_SYMBOLS) if raw or (q.get("scope") or "").lower() in ("portfolio", "carteira")
                            else ([], "all", []))
    out = renames(syms[:MAX_SYMBOLS], (q.get("search") or "").strip() or None, _date(q, "startDate"), _date(q, "endDate"),
                  q.get("refresh") == "1")
    return {**out, "scope": scope, "skipped": skipped}


def h_dictionary(q):
    return dictionary((q.get("search") or "").strip() or None, (q.get("category") or "").strip() or None,
                      q.get("refresh") == "1")


def h_check(q):
    return check(q)


def h_stocks_quote(q):
    tickers, scope, skipped = symbols_of(q, MAX_SYMBOLS)
    return {**stocks_quote(tickers, q.get("refresh") == "1"), "scope": scope, "skipped": skipped}


def h_stocks_historical(q):
    tickers, scope, skipped = symbols_of(q, MAX_SYMBOLS)
    return {**stocks_historical(tickers, q, q.get("refresh") == "1"), "scope": scope, "skipped": skipped}


def h_stocks_dividends(q):
    tickers, scope, skipped = symbols_of(q, MAX_SYMBOLS)
    return {**stocks_dividends(tickers, q, q.get("refresh") == "1"), "scope": scope, "skipped": skipped}


def h_raw_bars(q, ticker):
    """GET /api/brapi/stocks/raw-bars/<ticker>?start=YYYY-MM-DD: the as-traded daily bars (no split / bonus / proceeds
    adjustment) that brapi v2 sent with includeRaw=true and sources/brapi.py stored (raw_bars()). Reads the store only:
    no request to brapi. Empty when the plan refused includeRaw or the ticker was never charted with a token. Not merged
    into /api/prices on purpose (close_raw there marks a restated COTAHIST bar)."""
    t = (ticker or "").upper()
    if not B3_RE.match(t):
        raise ValueError(f"{t}: barras sem ajuste só para códigos da B3 / as-traded bars only for B3 codes")
    start = q.get("start") or ""
    if start and not re.match(r"^\d{4}-\d{2}-\d{2}$", start):
        raise ValueError("start deve ser AAAA-MM-DD / start must be YYYY-MM-DD")
    raw = brapi.raw_bars(t)
    bars = [{"date": d, "open": r["open_raw"], "high": r["high_raw"], "low": r["low_raw"], "close": r["close_raw"]}
            for d, r in raw.items() if d >= start and r.get("close_raw") is not None]
    ing = [r["ingested_at"] for r in raw.values() if r.get("ingested_at")]
    return {"ticker": t, "bars": bars, "count": len(bars), "first": bars[0]["date"] if bars else None,
            "last": bars[-1]["date"] if bars else None, "adjustment": "none (as traded)",
            "source": "brapi v2 (includeRaw)", "ingested_at": max(ing) if ing else None,
            "note": None if bars else "sem barras sem ajuste armazenadas: o plano da brapi não enviou includeRaw ou o ativo "
                                      "ainda não foi lido com token / no as-traded bars stored: brapi's plan did not send "
                                      "includeRaw or the security was not read with a token yet"}


ROUTES_GET = [
    (r"^/api/brapi/stocks/raw-bars/([A-Za-z0-9]+)$", h_raw_bars),
    (r"^/api/brapi/tickers$", h_tickers),
    (r"^/api/brapi/tickers/resolve$", h_resolve),
    (r"^/api/brapi/tickers/renames$", h_renames),
    (r"^/api/brapi/tickers/coverage$", h_coverage),
    (r"^/api/brapi/tickers/check$", h_check),
    (r"^/api/brapi/dictionary$", h_dictionary),
    (r"^/api/brapi/stocks/quote$", h_stocks_quote),
    (r"^/api/brapi/stocks/historical$", h_stocks_historical),
    (r"^/api/brapi/stocks/dividends$", h_stocks_dividends),
]
