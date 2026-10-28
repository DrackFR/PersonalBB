"""Historical B3 option data from brapi Pro for back-tests (OBT market mode, HIVG daily backfill).

Endpoints (brapi.dev/swagger/latest.json; checked with the paid token on 2026-10-28, PETR4):

  GET /api/v2/options/expirations?underlying=&includeExpired=true
      every listed expiry, weeklies included; PETR4 starts at 2009-01-19 (353 dates up to 2028).
      Until April 2021 equity options expired on the third MONDAY, from May 2021 on the third Friday.
  GET /api/v2/options/chain?underlying=&expirationDate=&date=
      `date` = the session wanted (top-level `date` = last session with data up to it). The
      archive is `tradedOnly`: only series with a trade in the 10 sessions up to `date`, each with
      its own last-session OHLC, closing bid/ask (0 = empty side), trades, volume. openInterest
      is null in the archive (2021 sample), so liquidity = traded volume on the session.
      PETR4 2021-10-15 / Nov-2021 expiry: 160 series (82 calls); 2009-06-15: 25 series.
  GET /api/v2/options/historical?symbol=&expirationDate=[&strike=]&startDate=&endDate=&sortOrder=asc
      one bar per session WITH trades (OHLC, average, bid, ask, trades, volume).
  GET /api/v2/options/analytics/history?(same parameters)
      per traded session: optionPrice, underlyingPrice (NOMINAL spot of that day), riskFreeRate,
      and brapi IV/greeks — null with nullReason=unsupported_model for archive series whose
      optionStyle is null, so IV is computed here (options.implied_vol) instead.
      startDate defaults to 12 months ago on both history endpoints: past series must pass it.

Strikes in the archive are the listed (dividend-adjusted, nominal) strikes of that session.

Caching: every payload is stored once in sqlite (brapi_opt_hist, zlib-compressed JSON). Data that cannot change any
more — a chain for a past session, a series history whose expiry has passed — is kept forever
(immutable=1) and never refetched; anything touching today keeps a short TTL. A 404 for a past
query is stored too, so a missing chain costs one request, once. Chains already cached by OPT /
HIVG (brapi_opt_raw) are reused before asking the network.

Requests: each network call is counted in-process (`STATS`) and per day in sqlite
(brapi_opt_hist_usage); callers pass a Budget to cap a run. Rate limits (brapi.dev/pricing):
Pro has no per-second limit but at most 16 concurrent requests (HTTP 429 beyond); the keyless
sandbox allows 20 requests/min per IP and only PETR4/PETR* symbols. Calls here are serial, spaced
by net.MIN_INTERVAL, with one retry after a 429. The token travels only inside brapi_pro._get's
query string and never appears in errors, logs or the cache.
"""

import json
import threading
import time
import zlib
from datetime import date

from .. import config, net, store
from ..net import SourceError, now_iso
from . import brapi_options as live
from .brapi_pro import TOKEN_MISSING, TokenMissing, _get

SOURCE = "brapi Pro (opções, histórico)"
SANDBOX = "brapi sandbox (opções)"
TTL_RECENT = 6 * 3600         # anything that touches the current session
EXP_TTL = 24 * 3600           # the expiry list grows when B3 lists new months
RETRY_429 = 2.0               # seconds before the single retry after HTTP 429
net.MIN_INTERVAL.setdefault(SOURCE, 0.05)
net.MIN_INTERVAL.setdefault(SANDBOX, 3.1)  # 20 requests/min per IP without a token

SCHEMA = """
CREATE TABLE IF NOT EXISTS brapi_opt_hist (
  kind TEXT NOT NULL, k TEXT NOT NULL, payload_json BLOB NOT NULL, status INTEGER NOT NULL DEFAULT 200,
  immutable INTEGER NOT NULL DEFAULT 0, fetched_epoch REAL NOT NULL,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL,
  PRIMARY KEY (kind, k)
);
CREATE TABLE IF NOT EXISTS brapi_opt_hist_usage (day TEXT PRIMARY KEY, requests INTEGER NOT NULL);
"""

_local = threading.local()
_lock = threading.Lock()
STATS = {"requests": 0, "cache_hits": 0, "errors": 0, "since": now_iso()}


class BudgetExceeded(LookupError):
    """The run's request budget is spent; callers fall back to the model."""


class Budget:
    """Request cap for one run (cache hits are free). limit=None = unlimited."""

    def __init__(self, limit: int | None = 400):
        self.limit = limit
        self.used = 0
        self.hits = 0
        self.errors = 0

    def take(self) -> None:
        if self.limit is not None and self.used >= self.limit:
            raise BudgetExceeded(f"orçamento de {self.limit} requisições brapi esgotado nesta execução")
        self.used += 1

    def as_dict(self) -> dict:
        return {"requests": self.used, "cache_hits": self.hits, "errors": self.errors, "limit": self.limit}


def _now() -> float:  # patched in tests
    return time.time()


def _today() -> str:  # patched in tests
    return date.today().isoformat()


def _db():
    conn = store.db()
    if getattr(_local, "ready", None) is not conn:
        conn.executescript(SCHEMA)
        _local.ready = conn
    return conn


def _count_request() -> None:
    with _lock:
        STATS["requests"] += 1
    conn = _db()
    conn.execute("INSERT INTO brapi_opt_hist_usage VALUES (?, 1) ON CONFLICT(day) DO UPDATE SET requests = requests + 1",
                 (_today(),))
    conn.commit()


def usage(days: int = 31) -> dict:
    rows = _db().execute("SELECT day, requests FROM brapi_opt_hist_usage ORDER BY day DESC LIMIT ?", (days,)).fetchall()
    return {"process": dict(STATS), "daily": [dict(r) for r in rows]}


def _sandbox_ok(name: str) -> bool:
    return name.upper().startswith(live.FREE_UNDERLYING[:4])


def _network(path: str, params: dict, gate: str, budget: Budget | None):
    """One brapi GET (token added by brapi_pro._get), counted, with one retry after HTTP 429."""
    if config.MODE == "fixtures":
        raise SourceError(SOURCE, "offline (fixtures mode)")
    token = bool(config.BRAPI_TOKEN)
    if not token and not _sandbox_ok(gate):
        raise TokenMissing(TOKEN_MISSING)
    if budget is not None:
        budget.take()
    src = SOURCE if token else SANDBOX
    for attempt in (0, 1):
        _count_request()
        try:
            return _get(path, params, src)
        except SourceError as e:
            if e.status == 429 and attempt == 0:
                time.sleep(RETRY_429)
                continue
            raise


def _fetch(kind: str, key: str, path: str, params: dict, *, immutable: bool, ttl: float, gate: str,
           budget: Budget | None, seed=None) -> dict:
    """Cached GET -> {"payload", "status", "cached", "ingested_at", "stale", "error"}.

    Immutable rows are served forever; mutable ones until `ttl`. A failed refresh serves the stale
    copy. A 404 on an immutable query is cached as an empty answer (status 404)."""
    conn = _db()
    row = conn.execute("SELECT * FROM brapi_opt_hist WHERE kind=? AND k=?", (kind, key)).fetchone()
    if row and (row["immutable"] or _now() - row["fetched_epoch"] < ttl):
        STATS["cache_hits"] += 1
        if budget is not None:
            budget.hits += 1
        return {"payload": _load(row["payload_json"]), "status": row["status"], "cached": True,
                "ingested_at": row["ingested_at"], "stale": False, "error": None}
    if seed is not None and row is None:
        payload, ingested = seed
        _store(kind, key, payload, 200, immutable, ingested)
        if budget is not None:
            budget.hits += 1
        return {"payload": payload, "status": 200, "cached": True, "ingested_at": ingested, "stale": False, "error": None}
    try:
        payload, status = _network(path, params, gate, budget), 200
    except SourceError as e:
        STATS["errors"] += 1
        if budget is not None:
            budget.errors += 1
        if e.status == 404 and immutable:
            payload, status = {}, 404
        elif row:
            return {"payload": _load(row["payload_json"]), "status": row["status"], "cached": True,
                    "ingested_at": row["ingested_at"], "stale": True, "error": str(e)}
        else:
            raise
    ingested = now_iso()
    _store(kind, key, payload, status, immutable, ingested)
    return {"payload": payload, "status": status, "cached": False, "ingested_at": ingested, "stale": False, "error": None}


def _load(blob):
    """Cached payload: zlib-compressed JSON (a past chain is ~115 kB raw, ~10x smaller packed)."""
    if isinstance(blob, (bytes, bytearray, memoryview)):
        blob = zlib.decompress(bytes(blob)).decode("utf-8")
    return json.loads(blob)


def _store(kind, key, payload, status, immutable, ingested) -> None:
    conn = _db()
    packed = zlib.compress(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8"), 6)
    conn.execute("INSERT OR REPLACE INTO brapi_opt_hist VALUES (?,?,?,?,?,?,?,?)",
                 (kind, key, packed, status, int(bool(immutable)), _now(), SOURCE, ingested))
    conn.commit()


def _live_seed(u: str, exp: str, on: str):
    """A chain OPT/HIVG already cached in brapi_opt_raw (same key format) -> (payload, ingested_at)."""
    try:
        r = store.one("SELECT payload_json, ingested_at FROM brapi_opt_raw WHERE kind='chain' AND k=?", (f"{u}|{exp}|{on}",))
    except Exception:  # noqa: BLE001 — OPT never ran: no table
        return None
    return (json.loads(r["payload_json"]), r["ingested_at"]) if r else None


# ------------------------------------------------------------------ public API

def expirations(underlying: str, budget: Budget | None = None) -> list[str]:
    """All listed expiries (past included), ascending ISO dates."""
    u = underlying.upper()
    res = _fetch("exp", u, "v2/options/expirations", {"underlying": u, "includeExpired": "true"},
                 immutable=False, ttl=EXP_TTL, gate=u, budget=budget)
    return sorted({str(x)[:10] for x in (res["payload"] or {}).get("expirations") or [] if x})


def chain(underlying: str, expiration: str, on: str, budget: Budget | None = None) -> dict:
    """Parsed chain (brapi_options.parse_chain shape) of one expiry as of session `on`, + cache info."""
    u = underlying.upper()
    final = on < _today()
    res = _fetch("chain", f"{u}|{expiration}|{on}", "v2/options/chain",
                 {"underlying": u, "expirationDate": expiration, "date": on},
                 immutable=final, ttl=TTL_RECENT, gate=u, budget=budget,
                 seed=_live_seed(u, expiration, on) if final else None)
    out = live.parse_chain(res["payload"] or {})
    return {**out, "status": res["status"], "cached": res["cached"], "ingested_at": res["ingested_at"],
            "stale": res["stale"], "error": res["error"]}


def series_history(symbol: str, expiration: str, start: str, end: str | None = None, strike: float | None = None,
                   budget: Budget | None = None, bars: bool = False) -> dict:
    """Daily history of one series between start and end (default: its expiry).

    analytics/history first (option close + the NOMINAL underlying of each traded session);
    /historical (bid/ask/volume) is added when bars=True or when analytics came back empty.
    Returns brapi_options.parse_history's shape: {"option", "bars": [{date, close, underlying_price, ...}]}."""
    s = symbol.upper()
    end = end or expiration
    params = {"symbol": s, "expirationDate": expiration, "sortOrder": "asc", "startDate": start, "endDate": end,
              **({"strike": strike} if strike is not None else {})}
    key = f"{s}|{expiration}|{strike if strike is not None else ''}|{start}|{end}"
    final = min(end, expiration) < _today()  # nothing can be added to a window that ended before today
    a = _fetch("ahist", key, "v2/options/analytics/history", params, immutable=final, ttl=TTL_RECENT, gate=s,
               budget=budget)
    h = None
    a_rows = ((a["payload"] or {}).get("option") or {}).get("analytics") or []
    if bars or not a_rows:
        h = _fetch("hist", key, "v2/options/historical", params, immutable=final, ttl=TTL_RECENT, gate=s, budget=budget)
    out = live.parse_history(h["payload"] if h else None, a["payload"])
    return {**out, "cached": a["cached"] and (h is None or h["cached"]), "ingested_at": a["ingested_at"],
            "stale": a["stale"] or bool(h and h["stale"]), "source": SOURCE}


def monthly_expiry(listed: list[str], year: int, month: int) -> str | None:
    """The monthly (non-weekly) expiry of a month among brapi's listed dates: the one in the third
    week (day 14..22), preferring a Friday from 2021-05 on and a Monday before (B3 moved equity
    options from the third Monday to the third Friday in May 2021; Feb-2021 fell on the 22nd)."""
    pref = 4 if (year, month) >= (2021, 5) else 0
    cands = [d for d in listed if d[:7] == f"{year:04d}-{month:02d}" and 14 <= int(d[8:10]) <= 22]
    if not cands:
        return None
    return min(cands, key=lambda d: (date.fromisoformat(d).weekday() != pref, abs(int(d[8:10]) - 18)))
