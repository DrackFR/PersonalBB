"""B3 futures from brapi Pro (v2 futures API): contracts, settlements, history.

Endpoints, from brapi.dev/docs/futuros and confirmed with live calls (2026-10-27):

  GET /api/v2/futures/term-structure?asset=DI1[&includeExpired=true]
      {asset, contracts: [FutureQuote], requestedAt, took} — every listed maturity
      of one root with its last session, in a single call.
  GET /api/v2/futures/historical?symbol=DI1F27[&startDate&endDate&sortOrder]
      {future: {...FutureSpecs, history: [FuturePricePoint]}, requestedAt, took};
      default window = last 12 months, newest first. Works for expired contracts.
  GET /api/v2/futures/quote?symbols=A,B  (≤ 20)  {quotes: [FutureQuote], ...}
  GET /api/v2/futures/list?asset=&segment=&includeExpired=&page=&limit=  (limit ≤ 100)
      {futures: [FutureSpecs], pagination: {page, limit, total, totalPages}, ...}

FutureSpecs: symbol, underlyingAsset, assetDescription, segment (financial |
agribusiness), quotationType (price | rate), expirationDate, firstTradeDate,
lastTradeDate, contractMultiplier, allocationRoundLot, tradingCurrency,
deliveryType, exerciseType, isin, cficCode. FutureQuote / FuturePricePoint add
date (unix seconds, session date at 00:00 UTC), open (always null), high, low,
average, close, settlement, settlementRate (rate contracts only), referencePrice,
oscillationPct, trades, volume (contracts), financialVolume (BRL).

Units: for quotationType=rate (DI1, DAP, DDI…) high/low/average/close and
settlementRate are % a.a. and settlement is the PU in reais. Parsed records turn
those rates into fractions (0.1366 = 13,66% a.a.), like the rest of the worker.
Not provided by brapi (docs nor live response): open interest, opening price.
Data are end-of-day, refreshed nightly; history ≈ 1 year. Without a token only
WIN and WDO are accepted.

Parsed rows are cached in own sqlite tables (created lazily) with source +
ingested_at: the latest snapshot per request key, and every daily bar seen
(term-structure sessions and history points), so the local history keeps
growing past brapi's one-year window. Fixtures mode: no network, deterministic
synthetic DI1 / DOL / WIN contracts labelled FIXTURE.
"""

import json
import math
import random
import threading
import time
import zlib
from datetime import date, datetime, timedelta, timezone

from .. import config, fixtures, store
from ..calendar_br import business_days, is_business_day
from ..net import SourceError, now_iso
from .brapi_pro import TOKEN_MISSING, TokenMissing, _get

SOURCE = "brapi Pro (futuros)"
TTL = 6 * 3600                # EOD data, refreshed by brapi once a night
LIST_PAGE = 100               # documented/enforced max `limit` (HTTP 400 above it)
LIST_MAX_PAGES = 10
FREE_ROOTS = {"WIN", "WDO"}   # accepted without a token (brapi docs)
FIXTURE_ROOTS = ("DI1", "DOL", "WIN")

SCHEMA = """
CREATE TABLE IF NOT EXISTS brapi_fut_snapshot (
  k TEXT PRIMARY KEY, payload_json TEXT NOT NULL, fetched_epoch REAL NOT NULL,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS brapi_fut_bar (
  symbol TEXT NOT NULL, date TEXT NOT NULL, root TEXT, quotation_type TEXT,
  high REAL, low REAL, average REAL, close REAL, settle REAL, settle_rate REAL,
  change_pct REAL, trades REAL, volume REAL, financial_volume REAL,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL,
  PRIMARY KEY (symbol, date)
);
"""
BAR_FIELDS = ("high", "low", "average", "close", "settle", "settle_rate", "change_pct", "trades", "volume",
              "financial_volume")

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
    """Numeric or None (brapi uses null; never treat a missing value as 0)."""
    if isinstance(v, bool) or v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _pct(v):
    x = _num(v)
    return None if x is None else x / 100


def _day(ts) -> str | None:
    """brapi `date` (unix seconds at 00:00 UTC of the session) -> ISO date."""
    x = _num(ts)
    return datetime.fromtimestamp(x, tz=timezone.utc).date().isoformat() if x is not None else None


def parse_spec(raw: dict) -> dict:
    return {
        "symbol": (raw.get("symbol") or "").upper(), "root": (raw.get("underlyingAsset") or "").upper(),
        "description": raw.get("assetDescription"), "segment": raw.get("segment"),
        "quotation_type": raw.get("quotationType") or "price",
        "expiry": raw.get("expirationDate"), "first_trade": raw.get("firstTradeDate"),
        "last_trade": raw.get("lastTradeDate"), "multiplier": _num(raw.get("contractMultiplier")),
        "lot": _num(raw.get("allocationRoundLot")), "currency": raw.get("tradingCurrency"),
        "delivery": raw.get("deliveryType"), "isin": raw.get("isin"),
    }


def parse_point(raw: dict, quotation_type: str) -> dict:
    """One session (FutureQuote / FuturePricePoint). Rates -> fractions; settle stays a price/PU."""
    rate = quotation_type == "rate"
    lvl = _pct if rate else _num
    return {
        "date": _day(raw.get("date")),
        "high": lvl(raw.get("high")), "low": lvl(raw.get("low")), "average": lvl(raw.get("average")),
        "close": lvl(raw.get("close")), "settle": _num(raw.get("settlement")),
        "settle_rate": _pct(raw.get("settlementRate")) if rate else None,
        "reference_price": _num(raw.get("referencePrice")), "change_pct": _num(raw.get("oscillationPct")),
        "trades": _num(raw.get("trades")), "volume": _num(raw.get("volume")),
        "financial_volume": _num(raw.get("financialVolume")),
        "open_interest": None,  # not provided by brapi (docs nor response)
    }


def parse_contract(raw: dict) -> dict:
    spec = parse_spec(raw)
    return {**spec, **parse_point(raw, spec["quotation_type"])}


def parse_term_structure(payload: dict) -> list[dict]:
    out = [parse_contract(c) for c in payload.get("contracts") or [] if c.get("symbol")]
    return sorted(out, key=lambda c: (c["expiry"] or "9999", c["symbol"]))


def parse_history(payload: dict) -> tuple[dict, list[dict]]:
    """-> (spec, bars ascending by date)."""
    fut = payload.get("future") or {}
    spec = parse_spec(fut)
    bars = [parse_point(p, spec["quotation_type"]) for p in fut.get("history") or []]
    bars = sorted((b for b in bars if b["date"]), key=lambda b: b["date"])
    return spec, bars


# ------------------------------------------------------------------ cache

def _snap_get(k: str):
    return _db().execute("SELECT * FROM brapi_fut_snapshot WHERE k=?", (k,)).fetchone()


def _snap_put(k: str, payload, ingested: str) -> None:
    conn = _db()
    conn.execute("INSERT OR REPLACE INTO brapi_fut_snapshot VALUES (?,?,?,?,?)",
                 (k, json.dumps(payload), _now(), SOURCE, ingested))
    conn.commit()


def _put_bars(symbol: str, root: str, qtype: str, bars: list[dict], ingested: str) -> None:
    conn = _db()
    conn.executemany(
        f"INSERT OR REPLACE INTO brapi_fut_bar VALUES (?,?,?,?,{','.join('?' * len(BAR_FIELDS))},?,?)",
        [(symbol, b["date"], root, qtype, *(b.get(f) for f in BAR_FIELDS), SOURCE, ingested)
         for b in bars if b.get("date")])
    conn.commit()


def stored_bars(symbol: str) -> list[dict]:
    _db()  # ensure the table exists before the first query on a fresh database
    return store.rows("SELECT * FROM brapi_fut_bar WHERE symbol=? ORDER BY date", (symbol.upper(),))


def previous_bar(symbol: str, before: str) -> dict | None:
    """Latest stored session strictly before `before` (for day-on-day changes)."""
    _db()
    return store.one("SELECT * FROM brapi_fut_bar WHERE symbol=? AND date<? ORDER BY date DESC LIMIT 1",
                     (symbol.upper(), before))


def _need_token(root: str, cached: bool) -> bool:
    """True if we may call brapi; raises TokenMissing when nothing cached can stand in."""
    if config.BRAPI_TOKEN or root in FREE_ROOTS:
        return True
    if not cached:
        raise TokenMissing(TOKEN_MISSING)
    return False


def _cached_or_fetch(k: str, root: str, force: bool, fetch):
    """Snapshot cache with TTL; on failure serve the stale copy. fetch() -> payload to store."""
    row = _snap_get(k)
    if row and not force and _now() - row["fetched_epoch"] < TTL:
        return json.loads(row["payload_json"]), row["source"], row["ingested_at"], False, []
    if not _need_token(root, row is not None):
        return json.loads(row["payload_json"]), row["source"], row["ingested_at"], True, [TOKEN_MISSING]
    try:
        payload = fetch()
    except SourceError as e:
        if e.status == 404:
            raise LookupError(f"{SOURCE}: sem dados para {k.split(':', 1)[1]} / {SOURCE}: no data for {k.split(':', 1)[1]}") from e
        if row:
            return json.loads(row["payload_json"]), row["source"], row["ingested_at"], True, [str(e)]
        raise
    ingested = now_iso()
    _snap_put(k, payload, ingested)
    return payload, SOURCE, ingested, False, []


# ------------------------------------------------------------------ public API

def term_structure(root: str, include_expired: bool = False, force: bool = False, asof: date | None = None) -> dict:
    """Every maturity of one root with its last session (settlement, rate, volume…)."""
    root = root.upper()
    if config.MODE == "fixtures":
        return {"root": root, "contracts": fixture_term_structure(root, asof), "source": fixtures.SOURCE,
                "ingested_at": None, "stale": False, "errors": [], "fixture": True}

    def fetch():
        params = {"asset": root, **({"includeExpired": "true"} if include_expired else {})}
        contracts = parse_term_structure(_get("v2/futures/term-structure", params, SOURCE))
        ingested = now_iso()
        for c in contracts:  # each session also feeds the local daily history
            if c["date"]:
                _put_bars(c["symbol"], c["root"], c["quotation_type"], [c], ingested)
        return contracts

    contracts, src, ing, stale, errors = _cached_or_fetch(f"ts:{root}:{int(include_expired)}", root, force, fetch)
    if not contracts:
        raise LookupError(f"{SOURCE}: nenhum contrato para {root} / {SOURCE}: no contract for {root}")
    return {"root": root, "contracts": contracts, "source": src, "ingested_at": ing, "stale": stale, "errors": errors}


def history(symbol: str, force: bool = False, asof: date | None = None, *, filters: dict | None = None) -> dict:
    """Daily series of one contract: brapi's ≈1-year window merged with every bar stored locally."""
    filters = filters or {}
    params = {key: filters[key] for key in ("startDate", "endDate", "sortOrder") if filters.get(key)}
    for key in ("startDate", "endDate"):
        if key in params:
            date.fromisoformat(params[key])
    if params.get("sortOrder", "asc") not in ("asc", "desc"):
        raise ValueError("sortOrder deve ser asc ou desc")
    def select(bars):
        rows = [b for b in bars if params.get("startDate", "") <= b["date"] <= params.get("endDate", "9999")]
        return sorted(rows, key=lambda b: b["date"], reverse=params.get("sortOrder") == "desc")

    symbol = symbol.upper()
    if config.MODE == "fixtures":
        spec, bars = fixture_history(symbol, asof)
        return {"symbol": symbol, "spec": spec, "bars": select(bars), "source": fixtures.SOURCE, "ingested_at": None,
                "stale": False, "errors": [], "fixture": True}
    root = symbol[:3]

    def fetch():
        spec, bars = parse_history(_get("v2/futures/historical", {"symbol": symbol, **params}, SOURCE))
        _put_bars(symbol, spec["root"] or root, spec["quotation_type"], bars, now_iso())
        return spec

    spec, src, ing, stale, errors = _cached_or_fetch(f"hist:{symbol}" + (json.dumps(params, sort_keys=True) if params else ""), root, force, fetch)
    keep = ("date", *BAR_FIELDS)
    bars = [{k: r[k] for k in keep} for r in stored_bars(symbol)]
    return {"symbol": symbol, "spec": spec, "bars": select(bars), "source": src, "ingested_at": ing, "stale": stale,
            "errors": errors}


def quotes(symbols, force: bool = False) -> dict:
    """Last session for up to 20 contracts (no cache of its own: bars are stored)."""
    syms = list(dict.fromkeys(s.upper().strip() for s in symbols if s and s.strip()))[:20]
    if not syms:
        return {"quotes": [], "source": SOURCE}
    if config.MODE == "fixtures":
        by = {c["symbol"]: c for r in FIXTURE_ROOTS for c in fixture_term_structure(r)}
        return {"quotes": [by[s] for s in syms if s in by], "source": fixtures.SOURCE}
    if not config.BRAPI_TOKEN and any(s[:3] not in FREE_ROOTS for s in syms):
        raise TokenMissing(TOKEN_MISSING)
    payload = _get("v2/futures/quote", {"symbols": ",".join(syms)}, SOURCE)
    out = [parse_contract(q) for q in payload.get("quotes") or []]
    ingested = now_iso()
    for c in out:
        if c["date"]:
            _put_bars(c["symbol"], c["root"], c["quotation_type"], [c], ingested)
    return {"quotes": out, "source": SOURCE, "ingested_at": ingested}


def contract_list(root: str, include_expired: bool = False, force: bool = False, *, filters: dict | None = None) -> dict:
    """Contract specifications (no prices) for one root, all pages of /futures/list."""
    root = root.upper()
    filters = filters or {}
    params = {key: filters[key] for key in ("segment", "sortBy", "sortOrder", "page", "limit") if filters.get(key)}
    if config.MODE == "fixtures":
        keep = ("symbol", "root", "description", "segment", "quotation_type", "expiry", "first_trade",
                "last_trade", "multiplier", "lot", "currency", "delivery", "isin")
        return {"root": root, "contracts": [{k: c[k] for k in keep} for c in fixture_term_structure(root)],
                "source": fixtures.SOURCE, "ingested_at": None, "stale": False, "errors": [], "fixture": True}

    def fetch():
        out = []
        for page in range(1, LIST_MAX_PAGES + 1):
            p = _get("v2/futures/list", {"asset": root, "limit": LIST_PAGE, "page": page, **params,
                                         **({"includeExpired": "true"} if include_expired else {})}, SOURCE)
            out += [parse_spec(f) for f in p.get("futures") or []]
            if "page" in params or "limit" in params or page >= ((p.get("pagination") or {}).get("totalPages") or 1):
                break
        return out if params.get("sortBy") or params.get("sortOrder") else sorted(out, key=lambda c: (c["expiry"] or "9999", c["symbol"]))

    specs, src, ing, stale, errors = _cached_or_fetch(f"list:{root}:{int(include_expired)}" + (json.dumps(params, sort_keys=True) if params else ""), root, force, fetch)
    return {"root": root, "contracts": specs, "source": src, "ingested_at": ing, "stale": stale, "errors": errors}


# ------------------------------------------------------------------ fixtures (FICTIONAL)

def _last_bd(d: date) -> date:
    while not is_business_day(d):
        d -= timedelta(days=1)
    return d


def _fixture_rate(du: int) -> float:
    """Synthetic DI curve: humped, ~13,65% short end (smooth in DU/252)."""
    t = du / 252
    return 0.1365 + 0.013 * (1 - math.exp(-t / 1.2)) - 0.005 * (1 - math.exp(-t / 5))


def _fixture_level(root: str, du: int) -> float:
    t = du / 252
    if root == "DOL":
        return 5350.0 * ((1 + 0.1365) / (1 + 0.045)) ** t       # covered-parity forward points
    return 178000.0 * (1 + 0.1365 - 0.035) ** t                # WIN: carry minus dividend yield


def _fixture_raw(root: str, sym: str, expiry: date, last_trade: date, session: date, level=None) -> dict:
    """A brapi-shaped FutureQuote for one synthetic contract on one session."""
    du = business_days(session, expiry)
    h = zlib.crc32(f"{sym}{session}".encode())
    vol = max(10, int(2_000_000 * math.exp(-du / 400)) + h % 997)
    base = {"symbol": sym, "underlyingAsset": root, "segment": "financial",
            "expirationDate": expiry.isoformat(), "firstTradeDate": (expiry - timedelta(days=720)).isoformat(),
            "lastTradeDate": last_trade.isoformat(), "allocationRoundLot": 1, "tradingCurrency": "BRL",
            "deliveryType": "Financial", "isin": None, "cficCode": None,
            "date": int(datetime(session.year, session.month, session.day, tzinfo=timezone.utc).timestamp()),
            "open": None, "referencePrice": None, "oscillationPct": round(((h % 400) - 200) / 100, 2),
            "trades": vol // 20, "volume": vol}
    if root == "DI1":
        r = round((level if level is not None else _fixture_rate(du)) * 100, 3)
        pu = round(100000 / (1 + r / 100) ** (du / 252), 2)
        return {**base, "assetDescription": "DI de um dia (FICTÍCIO)", "quotationType": "rate",
                "contractMultiplier": 1, "exerciseType": "Rate", "high": round(r + 0.04, 3),
                "low": round(r - 0.04, 3), "average": r, "close": round(r + 0.005, 3), "settlement": pu,
                "settlementRate": r, "financialVolume": round(vol * pu, 2)}
    px = level if level is not None else _fixture_level(root, du)
    tick = 5 if root == "WIN" else 0.5
    px = round(px / tick) * tick
    mult = 0.2 if root == "WIN" else 50
    return {**base, "assetDescription": ("Minicontrato de Ibovespa" if root == "WIN" else "Dólar comercial")
            + " (FICTÍCIO)", "quotationType": "price", "contractMultiplier": mult, "exerciseType": "Price",
            "high": px * 1.008, "low": px * 0.992, "average": px, "close": px + tick, "settlement": px,
            "settlementRate": None, "financialVolume": round(vol * px * mult, 2)}


def _fixture_symbols(root: str, asof: date) -> list[tuple[str, date, date]]:
    from .. import futures  # lazy: futures imports this module
    if root not in FIXTURE_ROOTS:
        raise LookupError(f"modo fixtures: FUT disponível só para {', '.join(FIXTURE_ROOTS)} / fixtures mode: FUT available only for {', '.join(FIXTURE_ROOTS)}")
    out = []
    y, m = asof.year, asof.month
    for i in range(0, 12 * 10 + 1):
        yy, mm = y + (m - 1 + i) // 12, (m - 1 + i) % 12 + 1
        if root == "DI1" and not (i <= 12 or (i <= 60 and mm in (1, 4, 7, 10)) or mm == 1):
            continue
        if root == "DOL" and i > 6:
            break
        if root == "WIN" and (mm % 2 or i > 12):
            continue
        sym = futures.symbol(root, yy, mm)
        exp = futures.expiry_for(sym)
        lt = futures.last_trade_for(sym)
        if lt >= asof:
            out.append((sym, exp, lt))
    return out


def fixture_term_structure(root: str, asof: date | None = None) -> list[dict]:
    """Deterministic synthetic contracts for DI1 / DOL / WIN on session `asof`."""
    asof = _last_bd(asof or date.today())
    return parse_term_structure({"contracts": [_fixture_raw(root.upper(), s, e, lt, asof)
                                               for s, e, lt in _fixture_symbols(root.upper(), asof)]})


def fixture_history(symbol: str, asof: date | None = None, days: int = 260) -> tuple[dict, list[dict]]:
    """Deterministic random walk ending at the fixture term-structure level (seeded by symbol)."""
    from .. import futures
    asof = _last_bd(asof or date.today())
    root = symbol[:3]
    if root not in FIXTURE_ROOTS:
        raise LookupError(f"modo fixtures: FUT disponível só para {', '.join(FIXTURE_ROOTS)} / fixtures mode: FUT available only for {', '.join(FIXTURE_ROOTS)}")
    exp, lt = futures.expiry_for(symbol), futures.last_trade_for(symbol)
    end = min(asof, lt)
    sessions = []
    d = end
    while len(sessions) < days:
        if is_business_day(d):
            sessions.append(d)
        d -= timedelta(days=1)
    rng = random.Random(zlib.crc32(symbol.encode()))
    du_end = business_days(end, exp)
    level = _fixture_rate(du_end) if root == "DI1" else _fixture_level(root, du_end)
    raws = []
    for s in sessions:  # walk backwards from the anchor so the last bar matches the curve
        raws.append(_fixture_raw(root, symbol, exp, lt, s, level))
        level = level - rng.gauss(0, 0.0006) if root == "DI1" else level * math.exp(-rng.gauss(0, 0.009))
    spec = parse_spec(raws[0])
    bars = sorted((parse_point(r, spec["quotation_type"]) for r in raws), key=lambda b: b["date"])
    return spec, bars


def fixture_raw_payload(root: str, asof: date) -> dict:
    """Raw term-structure payload (for parser tests that mimic the live shape)."""
    return {"asset": root, "contracts": [_fixture_raw(root, s, e, lt, asof) for s, e, lt in _fixture_symbols(root, asof)],
            "requestedAt": "1970-01-01T00:00:00Z", "took": 0}


def specs(symbols, force: bool = False) -> dict:
    syms = list(dict.fromkeys(s.strip().upper() for s in symbols if s.strip()))
    if not 1 <= len(syms) <= 20:
        raise ValueError("informe de 1 a 20 contratos")
    if config.MODE == "fixtures":
        return {"specs": [row for root in FIXTURE_ROOTS for row in contract_list(root)["contracts"]
                          if row["symbol"] in syms], "source": fixtures.SOURCE, "source_used": "fixtures"}
    key = ",".join(syms)

    def fetch():
        payload = _get("v2/futures/specs", {"symbols": key}, SOURCE)
        return [parse_spec(raw) for raw in payload.get("specs") or []]

    rows, source, ingested, stale, errors = _cached_or_fetch(f"specs:{key}", syms[0][:3], force, fetch)
    return {"specs": rows, "source": source, "ingested_at": ingested, "stale": stale, "errors": errors,
            "source_used": "brapi"}
