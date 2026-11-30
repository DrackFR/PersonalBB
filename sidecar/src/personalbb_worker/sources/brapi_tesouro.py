"""Tesouro Direto titles, rates and prices from brapi Pro (paid token).

Endpoints, checked against brapi's docs (brapi.dev/docs/tesouro-direto), the
OpenAPI spec (brapi.dev/swagger/latest.json) and live responses (2026-10-27):

  GET /api/v2/treasury/list                 every title, latest rates/PUs;
      page, limit (default 20), search, indexer (selic|prefixado|ipca|igpm),
      couponType (zero|semestral), sortBy, sortOrder. Paginated:
      pagination.hasNextPage.
  GET /api/v2/treasury/indicators/history   daily series; symbols (≤ 20,
      comma-separated), startDate/endDate YYYY-MM-DD (default: last 12 months),
      sortOrder (default desc).

Title fields: symbol ("tesouro-prefixado-01012027"), bondType, indexer,
couponType, maturityDate, durationDays (calendar days from baseDate),
baseDate, buyRate/sellRate (% a.a.; for Tesouro Selic the spread over Selic,
for IPCA+/IGPM+ the real rate — see rateInfo.rateType), buyPrice/sellPrice/
basePrice (R$, 2 decimals). brapi says the data comes from the Tesouro's
public file, updated once a day. There is NO minimum-investment field:
min_investment below is derived (0.01 título × PU de compra; no R$ 30 floor
since B3 OC 133/2024, 18/11/2024) and labelled as such.

Settlement (verified on the 26/10/2026 snapshot: every LTN/NTN-F within
[0, 0.01) of the engine): buyPrice settles D+1 business day after baseDate,
sellPrice (resgate antecipado) settles on baseDate itself.

Cached in own sqlite tables (created lazily) with source + ingested_at. The
token travels via brapi_pro._get; it is never logged and SourceError messages
carry no URL.
"""

import json
import random
import threading
import time
from datetime import date, timedelta

from .. import bonds, config, store
from ..calendar_br import add_business_days, is_business_day
from ..net import SourceError, now_iso
from .brapi_pro import TOKEN_MISSING, TokenMissing, _get

SOURCE = "brapi Pro (Tesouro Direto)"
FIXTURE_SOURCE = "FIXTURE (sintético)"
TTL = 3 * 3600                # brapi refreshes once a day; a few hours keeps intraday restarts cheap
HISTORY_TTL = 12 * 3600
LIST_PAGE = 100               # no documented max; 58 titles in Oct/2026
LIST_MAX_PAGES = 5
MAX_SYMBOLS = 20              # documented per-request cap for indicators/history
MIN_FRACTION = 0.01           # Tesouro Direto sells multiples of 0.01 title

SCHEMA = """
CREATE TABLE IF NOT EXISTS brapi_td_title (
  symbol TEXT PRIMARY KEY, bond_type TEXT, indexer TEXT, coupon_type TEXT, maturity TEXT,
  rate_type TEXT, rate_unit TEXT, base_date TEXT,
  buy_rate REAL, sell_rate REAL, buy_price REAL, sell_price REAL, base_price REAL,
  payload_json TEXT NOT NULL, source TEXT NOT NULL, ingested_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS brapi_td_price (
  symbol TEXT NOT NULL, base_date TEXT NOT NULL,
  buy_rate REAL, sell_rate REAL, buy_price REAL, sell_price REAL, base_price REAL,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL,
  PRIMARY KEY (symbol, base_date)
);
CREATE TABLE IF NOT EXISTS brapi_td_fetch (
  k TEXT PRIMARY KEY, fetched_epoch REAL NOT NULL, covers_from TEXT,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL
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


# ------------------------------------------------------------------ name mapping

# kind -> engine note. NTN-B1 (Renda+/Educa+) amortizes in 240/60 monthly
# installments and NTN-C (IGP-M) needs an IGP-M VNA: bonds.py prices neither.
UNSUPPORTED = {
    "NTN-B1": ("Renda+/Educa+ (NTN-B1): fluxo de amortizações mensais não suportado pelo motor",
               "Renda+/Educa+ (NTN-B1): monthly amortization schedule not supported by the engine"),
    "NTN-C": ("IGP-M+ (NTN-C): VNA por IGP-M não suportado pelo motor",
              "IGP-M+ (NTN-C): IGP-M VNA not supported by the engine"),
}


def classify(bond_type: str | None, indexer: str | None = None, coupon_type: str | None = None,
             symbol: str | None = None) -> str | None:
    """Map a brapi / Tesouro Direto title to an engine kind (bonds.KINDS) or NTN-B1 / NTN-C.

    Uses indexer + couponType when present (the documented enums), falling back to
    the public name ("Tesouro Prefixado com Juros Semestrais", ...).
    """
    name = (bond_type or "").lower()
    sym = (symbol or "").lower()
    if "renda+" in name or "educa+" in name or sym.startswith(("tesouro-renda", "tesouro-educa")):
        return "NTN-B1"
    idx = (indexer or "").lower()
    if not idx:
        idx = ("selic" if "selic" in name else "igpm" if "igpm" in name or "igp-m" in name
               else "ipca" if "ipca" in name else "prefixado" if "prefixado" in name else "")
    semi = (coupon_type or "").lower() == "semestral" or "juros semestrais" in name
    if idx == "selic":
        return "LFT"
    if idx == "igpm":
        return "NTN-C"
    if idx == "prefixado":
        return "NTN-F" if semi else "LTN"
    if idx == "ipca":
        return "NTN-B" if semi else "NTN-B-P"
    return None


def _title(row: dict) -> dict:
    """Normalize a brapi item (or a cached row's payload) to the API shape."""
    kind = classify(row.get("bondType"), row.get("indexer"), row.get("couponType"), row.get("symbol"))
    info = row.get("rateInfo") or {}
    buy = row.get("buyPrice")
    return {
        "symbol": row.get("symbol"), "name": row.get("bondType"), "kind": kind,
        "supported": kind in bonds.KINDS, "unsupported_reason": UNSUPPORTED.get(kind),
        "indexer": row.get("indexer"), "coupon_type": row.get("couponType"),
        "maturity": row.get("maturityDate"), "base_date": row.get("baseDate"),
        "duration_days": row.get("durationDays"),
        "buy_rate": row.get("buyRate"), "sell_rate": row.get("sellRate"),
        "buy_price": buy, "sell_price": row.get("sellPrice"), "base_price": row.get("basePrice"),
        "rate_type": info.get("rateType"), "rate_unit": info.get("rateUnit"),
        "min_investment": round(buy * MIN_FRACTION, 2) if buy else None,
        "min_investment_basis": "derivado: 0,01 título × PU de compra (B3 OC 133/2024)",
    }


# ------------------------------------------------------------------ titles

def _store_titles(items: list[dict], source: str) -> str:
    ingested = now_iso()
    conn = _db()
    for it in items:
        if not it.get("symbol"):
            continue
        info = it.get("rateInfo") or {}
        conn.execute("INSERT OR REPLACE INTO brapi_td_title VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (it["symbol"], it.get("bondType"), it.get("indexer"), it.get("couponType"), it.get("maturityDate"),
                      info.get("rateType"), info.get("rateUnit"), it.get("baseDate"),
                      it.get("buyRate"), it.get("sellRate"), it.get("buyPrice"), it.get("sellPrice"), it.get("basePrice"),
                      json.dumps(it, ensure_ascii=False), source, ingested))
        if it.get("baseDate"):  # every snapshot is also a history point
            conn.execute("INSERT OR REPLACE INTO brapi_td_price VALUES (?,?,?,?,?,?,?,?,?)",
                         (it["symbol"], it["baseDate"], it.get("buyRate"), it.get("sellRate"), it.get("buyPrice"),
                          it.get("sellPrice"), it.get("basePrice"), source, ingested))
    conn.execute("INSERT OR REPLACE INTO brapi_td_fetch VALUES ('list',?,?,?,?)", (_now(), None, source, ingested))
    conn.commit()
    return ingested


def _cached_titles() -> tuple[list[dict], dict | None]:
    conn = _db()
    rows = conn.execute("SELECT payload_json FROM brapi_td_title ORDER BY maturity, symbol").fetchall()
    mark = conn.execute("SELECT * FROM brapi_td_fetch WHERE k='list'").fetchone()
    return [json.loads(r["payload_json"]) for r in rows], (dict(mark) if mark else None)


def _fetch_list(filters: dict | None = None) -> list[dict]:
    items = []
    for page in range(1, LIST_MAX_PAGES + 1):
        p = _get("v2/treasury/list", {"limit": LIST_PAGE, "page": page, **(filters or {})}, SOURCE)
        items += p.get("results") or []
        if not (p.get("pagination") or {}).get("hasNextPage"):
            break
    return items


def titles(force: bool = False) -> dict:
    """All Tesouro Direto titles with rates/PUs (cached TTL; stale copy on failure)."""
    if config.MODE == "fixtures":
        return fixture_titles()
    cached, mark = _cached_titles()
    fresh = mark and not force and _now() - mark["fetched_epoch"] < TTL
    error = None
    if not fresh:
        if not config.BRAPI_TOKEN:
            if not cached:
                raise TokenMissing(TOKEN_MISSING)
            error = TOKEN_MISSING
        else:
            try:
                items = _fetch_list()
                if items:
                    _store_titles(items, SOURCE)
                    cached, mark = _cached_titles()
            except SourceError as e:
                if not cached:
                    raise
                error = str(e)
    out = [_title(x) for x in cached]
    return {"titles": out, "base_date": max((x["base_date"] or "" for x in out), default=None) or None,
            "source": mark["source"] if mark else SOURCE, "ingested_at": mark["ingested_at"] if mark else None,
            "stale": error is not None, "error": error}


LIST_FILTERS = ("search", "indexer", "couponType", "sortBy", "sortOrder", "page", "limit")
PRICE_FIELDS = {"baseDate": "date", "buyRate": "buy_rate", "sellRate": "sell_rate",
                "buyPrice": "buy_price", "sellPrice": "sell_price", "basePrice": "base_price"}


def listing(q: dict) -> dict:
    params = {k: q[k] for k in LIST_FILTERS if q.get(k) not in (None, "")}
    payload = _get("v2/treasury/list", params, SOURCE)
    return {**payload, "source": SOURCE, "source_used": "brapi"}


def indicators(symbols: list[str]) -> list[dict]:
    items = []
    for i in range(0, len(symbols), MAX_SYMBOLS):
        payload = _get("v2/treasury/indicators", {"symbols": ",".join(symbols[i:i + MAX_SYMBOLS])}, SOURCE)
        items.extend(payload.get("results") or [])
    return [_title(item) for item in items]


def title(symbol: str) -> dict | None:
    """One cached title (after titles() has populated the cache)."""
    row = _db().execute("SELECT payload_json FROM brapi_td_title WHERE symbol=?", (symbol,)).fetchone()
    return _title(json.loads(row["payload_json"])) if row else None


# ------------------------------------------------------------------ history

def sort_points(points, sort_by, sort_order):
    field = PRICE_FIELDS[sort_by]
    points.sort(key=lambda row: (row[field] is not None, row[field]), reverse=sort_order == "desc")


def history(symbol: str, start: str | None = None, end: str | None = None, force: bool = False, sort_by: str = "baseDate", sort_order: str = "asc") -> dict:
    """Daily buy/sell rates and PUs for one title, ascending by date."""
    if sort_by not in PRICE_FIELDS or sort_order not in ("asc", "desc"):
        raise ValueError("sortBy/sortOrder inv?lidos")
    symbol = symbol.strip().lower()
    if not symbol:
        raise ValueError("informe o título (title=tesouro-...) / enter the bond (title=tesouro-...)")
    start = start or (date.today() - timedelta(days=365)).isoformat()
    end = end or date.today().isoformat()
    if config.MODE == "fixtures":
        out = fixture_history(symbol, start, end)
        sort_points(out["points"], sort_by, sort_order)
        return out
    conn = _db()
    key = f"hist:{symbol}:{end}:{sort_by}:{sort_order}"
    mark = conn.execute("SELECT * FROM brapi_td_fetch WHERE k=?", (key,)).fetchone()
    covered = mark and not force and _now() - mark["fetched_epoch"] < HISTORY_TTL and (mark["covers_from"] or "9") <= start
    error, failure, meta = None, None, None
    if not covered:
        if not config.BRAPI_TOKEN:
            error, failure = TOKEN_MISSING, TokenMissing(TOKEN_MISSING)
        else:
            try:
                p = _get("v2/treasury/indicators/history", {"symbols": symbol, "startDate": start, "endDate": end,
                                                            "sortBy": sort_by, "sortOrder": sort_order}, SOURCE)
                ingested = now_iso()
                for s in p.get("results") or []:
                    if (s.get("symbol") or "").lower() != symbol:
                        continue
                    meta = s
                    conn.executemany("INSERT OR REPLACE INTO brapi_td_price VALUES (?,?,?,?,?,?,?,?,?)",
                                     [(symbol, h["baseDate"], h.get("buyRate"), h.get("sellRate"), h.get("buyPrice"),
                                       h.get("sellPrice"), h.get("basePrice"), SOURCE, ingested)
                                      for h in s.get("history") or [] if h.get("baseDate")])
                    conn.execute("INSERT OR IGNORE INTO brapi_td_title (symbol, bond_type, indexer, coupon_type, maturity,"
                                 " rate_type, rate_unit, payload_json, source, ingested_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                                 (symbol, s.get("bondType"), s.get("indexer"), s.get("couponType"), s.get("maturityDate"),
                                  (s.get("rateInfo") or {}).get("rateType"), (s.get("rateInfo") or {}).get("rateUnit"),
                                  json.dumps({k: v for k, v in s.items() if k != "history"}, ensure_ascii=False),
                                  SOURCE, ingested))
                conn.execute("INSERT OR REPLACE INTO brapi_td_fetch VALUES (?,?,?,?,?)",
                             (key, _now(), min(start, (mark["covers_from"] if mark else None) or start),
                              SOURCE, ingested))
                conn.commit()
                mark = conn.execute("SELECT * FROM brapi_td_fetch WHERE k=?", (key,)).fetchone()
            except SourceError as e:
                error, failure = str(e), e
    points = store.rows("SELECT base_date AS date, buy_rate, sell_rate, buy_price, sell_price, base_price, source, ingested_at"
                        " FROM brapi_td_price WHERE symbol=? AND base_date>=? AND base_date<=? ORDER BY base_date",
                        (symbol, start, end))
    if not points and failure:
        raise failure
    sort_points(points, sort_by, sort_order)
    info = title(symbol) or (_title(meta) if meta else {"symbol": symbol, "name": None, "kind": None})
    return {"symbol": symbol, "name": info.get("name"), "kind": info.get("kind"), "maturity": info.get("maturity"),
            "rate_type": info.get("rate_type"), "start": start, "end": end, "points": points,
            "source": SOURCE, "ingested_at": mark["ingested_at"] if mark else None,
            "stale": error is not None, "error": error}


# ------------------------------------------------------------------ fixtures (FICTIONAL)

# VNAs the synthetic PUs are built on; tesouro.py uses the same constants in fixtures mode.
FIXTURE_VNA = {"NTN-B": 4500.0, "NTN-B-P": 4500.0, "LFT": 15000.0}
# (bondType, indexer, couponType, years ahead, month, day, buy rate %)
_FIXTURE_SPECS = [
    ("Tesouro Prefixado", "prefixado", "zero", 2, 1, 1, 13.20),
    ("Tesouro Prefixado com Juros Semestrais", "prefixado", "semestral", 4, 1, 1, 13.45),
    ("Tesouro Selic", "selic", "zero", 3, 3, 1, 0.08),
    ("Tesouro IPCA+", "ipca", "zero", 5, 5, 15, 7.10),
    ("Tesouro IPCA+ com Juros Semestrais", "ipca", "semestral", 9, 8, 15, 7.05),
    ("Tesouro Renda+ Aposentadoria Extra", "ipca", "zero", 24, 12, 15, 7.00),
]
_RATE_INFO = {"prefixado": "nominalAnnualRate", "selic": "spreadOverSelic", "ipca": "realAnnualRateOverIpca"}
_SPREAD = 0.12  # sell rate = buy rate + 12 bp, as Tesouro Direto quotes


def _fixture_base_date() -> date:
    d = date.today()
    while not is_business_day(d):
        d -= timedelta(days=1)
    return d


def _fixture_item(spec, base: date, buy_rate: float) -> dict:
    name, idx, cpn, years, month, day, _ = spec
    mat = date(_fixture_base_date().year + years, month, day)  # fixed while history walks back in time
    kind = classify(name, idx, cpn)
    item = {"symbol": f"demo-{name.lower().replace(' ', '-').replace('+', '')}-{mat:%d%m%Y}", "bondType": f"{name}",
            "indexer": idx, "couponType": cpn, "maturityDate": mat.isoformat(), "durationDays": (mat - base).days,
            "baseDate": base.isoformat(), "buyRate": round(buy_rate, 2), "sellRate": round(buy_rate + _SPREAD, 2),
            "buyPrice": None, "sellPrice": None, "basePrice": None,
            "rateInfo": {"rateType": _RATE_INFO[idx], "rateUnit": "% a.a.", "description": "FIXTURE (fictício)"}}
    if kind in bonds.KINDS:
        def pu(rate, settle):
            r = bonds.price(kind, mat, rate / 100, settle, FIXTURE_VNA.get(kind), method="stn")
            return bonds.trunc(r["pu"], 2)
        item["buyPrice"] = pu(item["buyRate"], add_business_days(base, 1))
        item["sellPrice"] = item["basePrice"] = pu(item["sellRate"], base)
    return item


def fixture_titles() -> dict:
    """Deterministic synthetic titles (FICTIONAL), priced by the STN engine and truncated to cents."""
    base = _fixture_base_date()
    out = [_title(_fixture_item(s, base, s[-1])) for s in _FIXTURE_SPECS]
    return {"titles": out, "base_date": base.isoformat(), "source": FIXTURE_SOURCE, "ingested_at": None,
            "stale": False, "error": None}


def fixture_history(symbol: str, start: str, end: str) -> dict:
    spec = next((s for s in _FIXTURE_SPECS if f"demo-{s[0].lower().replace(' ', '-').replace('+', '')}-" in symbol), None)
    if spec is None:
        raise LookupError(f"modo fixtures: título desconhecido {symbol} / fixtures mode: unknown bond {symbol}")
    rng = random.Random(symbol)
    d, last = date.fromisoformat(start), min(date.fromisoformat(end), _fixture_base_date())
    rate, points = spec[-1], []
    while d <= last:
        if is_business_day(d):
            rate = max(0.01, rate + rng.gauss(0, 0.03))
            it = _fixture_item(spec, d, rate)
            points.append({"date": d.isoformat(), "buy_rate": it["buyRate"], "sell_rate": it["sellRate"],
                           "buy_price": it["buyPrice"], "sell_price": it["sellPrice"], "base_price": it["basePrice"],
                           "source": FIXTURE_SOURCE, "ingested_at": None})
        d += timedelta(days=1)
    info = _title(_fixture_item(spec, _fixture_base_date(), spec[-1]))
    return {"symbol": symbol, "name": info["name"], "kind": info["kind"], "maturity": info["maturity"],
            "rate_type": info["rate_type"], "start": start, "end": end, "points": points,
            "source": FIXTURE_SOURCE, "ingested_at": None, "stale": False, "error": None}
