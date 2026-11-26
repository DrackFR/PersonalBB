"""FactSet Overview Report Builder: financial highlights (annual actuals + broker-majority consensus estimates).

Entitlement. The user's key (individual seat on an institutional account) is licensed for /financial-highlights
only; key-stats, profile, current-cap, peer-list and transactions answer 403, so they are not wired.

Licence rule: FactSet data is NEVER persisted.
  * Nothing goes to store.kv, sqlite, cached_file or any file. A small process-memory cache (TTL_S, MAX_ENTRIES)
    only avoids repeat calls while panels redraw; it dies with the worker.
  * Routes live under /api/factset/ (class 'never' in ai_exposure.ROUTES: the ASK assistant cannot call them, so nothing reaches a model) and
    answer with Cache-Control: no-store (the WebView keeps no HTTP cache copy).
  * Other modules' routes (comps, estimates, dcf) stay FactSet-free; the UI merges FactSet values in the browser
    and leaves them out of exports. Values derived from consensus that the user chooses to keep (DCF drivers in a
    saved case) are the user's own assumptions.
Credentials: FACTSET_USERNAME_SERIAL + FACTSET_API_KEY through secrets.get (Credential Manager; FACTSET_ names are
local-only, never synced into the account vault). HTTP Basic auth over https://api.factset.com. Limit 20 req/s.

Units in the output: money in currency units (FactSet sends millions), per-share values as sent, percentages as
fractions (29.7% → 0.297), ratios in x, days in days. Periods run oldest → newest.
"""

import base64
import json
import re
import threading
import time
import urllib.parse
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

from . import secrets
from .docviewer import Raw
from .net import SingleFlight, SourceError, get_json, now_iso

SOURCE = "FactSet"
BASE = "https://api.factset.com/report/overview/v1"
USER, KEY = "FACTSET_USERNAME_SERIAL", "FACTSET_API_KEY"
TTL_S = 15 * 60
MAX_ENTRIES = 200
MAX_TICKERS = 60  # W lists show up to 60 rows
NO_STORE = {"Cache-Control": "no-store, max-age=0", "Pragma": "no-cache"}

_cache: "OrderedDict[str, tuple[float, dict]]" = OrderedDict()
_lock = threading.Lock()
_flights = SingleFlight()

_B3 = re.compile(r"^[A-Z][A-Z0-9]{3}\d{1,2}[A-Z]?$")  # PETR4, and the roots with a digit: B3SA3, M1TA34
_US_BARE = re.compile(r"^[A-Z]{1,5}$")  # B3 codes always end in a digit: letters alone are a US ticker ("NVDA")
_RAW = re.compile(r"^[A-Z0-9.]{1,12}-[A-Z]{2}$")
_MONTHS = {m: i for i, m in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split(), 1)}

# Rows that are not money in millions (FactSet's own scale flag is missing on some money rows, so it is not trusted).
_PCT_EXTRA = {"tier 1 ratio", "total capital ratio"}
_RATIOS = {"current ratio", "quick ratio", "interest coverage", "asset turnover", "inventory turnover"}
_RAW_MONEY = {"revenue/emps"}  # currency per employee, sent in units


# ------------------------------------------------------------------ identifiers, credentials

def fs_id(ticker: str) -> str:
    """PersonalBB security id -> FactSet ticker-region: PETR4 -> PETR4-BR, AAPL.US and AAPL -> AAPL-US, VOD-GB as is."""
    t = (ticker or "").strip().upper()
    if t.endswith(".US") and len(t) > 3:
        return f"{t[:-3]}-US"
    if _B3.match(t):
        return f"{t}-BR"
    if _US_BARE.match(t):
        return f"{t}-US"
    if _RAW.match(t):
        return t
    raise LookupError(f"FactSet: {ticker} não é uma ação B3 nem dos EUA (use PETR4 ou AAPL.US) / FactSet: {ticker} is neither a B3 nor a US stock (use PETR4 or AAPL.US)")


def configured() -> bool:
    return bool(secrets.get(USER) and secrets.get(KEY))


def _auth() -> dict:
    user, key = secrets.get(USER), secrets.get(KEY)
    if not (user and key):
        raise SourceError(SOURCE, f"credenciais ausentes — cadastre {USER} e {KEY} em SOURCES (FactSet) / missing credentials — register {USER} and {KEY} in SOURCES (FactSet)")
    token = base64.b64encode(f"{user}:{key}".encode()).decode()
    return {"Authorization": f"Basic {token}", "Accept": "application/json"}


def _explain(e: SourceError) -> SourceError:
    if e.status == 401:
        msg = ("chave ou IP não autorizados — confira a chave e se o IP público atual está na faixa cadastrada "
               "em developer.factset.com → API Authentication / unauthorized key or IP — check the key and whether the current public IP is in the range registered at developer.factset.com → API Authentication")
    elif e.status == 403:
        msg = "endpoint não licenciado para esta conta FactSet / endpoint not licensed for this FactSet account"
    elif e.status == 400:
        msg = "identificador não reconhecido pela FactSet (use PETR4 ou AAPL.US) / identifier not recognized by FactSet (use PETR4 or AAPL.US)"
    else:
        return e
    err = SourceError(SOURCE, msg, e.status)
    err.__cause__ = e
    return err


# ------------------------------------------------------------------ memory-only cache

def _cached(key: str, fetch):
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < TTL_S:
            _cache.move_to_end(key)
            return hit[1]

    def run():
        data = fetch()
        with _lock:
            _cache[key] = (time.time(), data)
            _cache.move_to_end(key)
            while len(_cache) > MAX_ENTRIES:
                _cache.popitem(last=False)
        return data
    return _flights.do(key, run)


def clear() -> None:
    with _lock:
        _cache.clear()


# ------------------------------------------------------------------ parsing (STACH 2.0 row package)

def _num(x):
    if x is None or isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v and v not in (float("inf"), float("-inf")) else None


def slug(label: str) -> str:
    s = re.sub(r"\(%\)", "pct", label.lower())
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")
    return s


def unit_of(label: str) -> str:
    low = label.strip().lower()
    if "%" in low or low in _PCT_EXTRA:
        return "pct"
    if "per share" in low or low.startswith("eps"):
        return "per_share"
    if low.startswith("days "):
        return "days"
    if low in _RATIOS:
        return "x"
    if low in _RAW_MONEY:
        return "money_unit"
    return "money"


def _scaled(v, unit: str):
    v = _num(v)
    if v is None:
        return None
    if unit == "money":
        return v * 1e6
    if unit == "pct":
        return v / 100
    return v


def parse_period(label: str) -> dict:
    """"Dec '25" -> fiscal year 2025 ending in December."""
    m = re.match(r"^\s*([A-Za-z]{3})\s*'(\d{2})\s*$", label or "")
    if not m:
        return {"label": label, "fy": None, "month": None}
    year = 2000 + int(m.group(2))
    return {"label": label, "fy": year, "month": _MONTHS.get(m.group(1).upper())}


def parse_highlights(body: dict) -> dict:
    meta = body.get("meta") or {}
    tables = ((body.get("data") or {}).get("tables") or {})
    main = (tables.get("main") or {}).get("data") or {}
    tmeta = main.get("tableMetadata") or {}
    val = lambda k: (tmeta.get(k) or {}).get("value")  # noqa: E731
    rows = main.get("rows") or []
    header = next((r for r in rows if r.get("rowType") == "Header"), None)
    cats = {int(k): ((v.get("items") or {}).get("category") or {}).get("value")
            for k, v in (main.get("columnMetadata") or {}).items() if str(k).isdigit()}
    periods = []
    if header:
        for i, lab in enumerate(header.get("cells") or []):
            if i == 0:
                continue
            p = parse_period(str(lab or ""))
            p["kind"] = "estimate" if (cats.get(i) or "").upper() == "ESTIMATE" else "actual"
            p["_col"] = i
            periods.append(p)
    periods.sort(key=lambda p: (p["fy"] or 0, p["month"] or 0))  # FactSet sends newest first
    out_rows, seen = [], set()
    for r in rows:
        if r is header or r.get("rowType") == "Header":
            continue
        cells = r.get("cells") or []
        if not cells or not cells[0]:
            continue
        label = str(cells[0]).strip()
        key = slug(label)
        if key in seen:  # FactSet repeats some margin rows in a second block
            continue
        seen.add(key)
        unit = unit_of(label)
        vals = [_scaled(cells[p["_col"]] if p["_col"] < len(cells) else None, unit) for p in periods]
        out_rows.append({"key": key, "label": label, "unit": unit, "values": vals})
    for p in periods:
        p.pop("_col", None)
    return {
        "fsym_id": meta.get("fsymId"), "entity_type": meta.get("entityType"), "industry": meta.get("industry"),
        "no_coverage": bool(meta.get("noCoverage") or meta.get("noData")), "message": meta.get("message"),
        "currency": val("currencyCode") if val("currencyCode") not in (None, "@NA") else None,
        "currency_symbol": val("currencySymbol"), "periodicity": val("periodicity"),
        "notes": val("notes") or [], "sources": val("sources") or [],
        "periods": periods, "rows": out_rows,
    }


# ------------------------------------------------------------------ data

def highlights(ticker: str, actual: int = 5, estimate: int = 3) -> dict:
    fid = fs_id(ticker)
    actual = max(0, min(int(actual), 15))
    estimate = max(0, min(int(estimate), 5))
    params = {"id": fid, "actual": actual, "estimate": estimate}

    def fetch():
        try:
            body = get_json(f"{BASE}/financial-highlights?{urllib.parse.urlencode(params)}", SOURCE, headers=_auth())
        except SourceError as e:
            raise _explain(e) from None
        return {**parse_highlights(body), "fetched_at": now_iso()}

    data = _cached(f"fh:{fid}:{actual}:{estimate}", fetch)
    return {"ticker": ticker.upper(), "fs_id": fid, **data, "source": SOURCE, "ephemeral": True}


# estimates.py metric keys <- FactSet row keys (the bank layout has no revenue/EBITDA rows)
CONSENSUS_MAP = {"receita": "revenue", "ebitda": "ebitda", "ebit": "ebit", "lucro_liq": "net_income",
                 "lpa": "eps_diluted", "dps": "dividend_per_share", "capex": "cap_ex"}


def _row(d: dict, key: str):
    return next((r for r in d["rows"] if r["key"] == key), None)


def consensus(ticker: str) -> dict:
    """Consensus by estimates.py metric and fiscal year (estimate periods), plus the last actual for reference."""
    d = highlights(ticker, actual=2, estimate=3)
    items = []
    for metric, key in CONSENSUS_MAP.items():
        r = _row(d, key)
        if not r:
            continue
        for p, v in zip(d["periods"], r["values"]):
            if v is None or not p["fy"]:
                continue
            items.append({"metric": metric, "period": str(p["fy"]), "fiscal_end": p["label"], "kind": p["kind"],
                          "value": v})
    return {k: d[k] for k in ("ticker", "fs_id", "currency", "periods", "notes", "fetched_at", "source", "ephemeral",
                               "no_coverage", "message")} | {"items": items}


FORWARD_KEYS = ("revenue", "ebitda", "ebit", "net_income", "eps_diluted", "dividend_per_share")


def _forward_one(ticker: str) -> dict:
    try:
        d = highlights(ticker, actual=1, estimate=2)
    except (SourceError, LookupError) as e:
        return {"ticker": ticker.upper(), "error": str(e)}
    if d["no_coverage"]:
        return {"ticker": ticker.upper(), "error": d.get("message") or "sem cobertura FactSet / no FactSet coverage"}
    est = [i for i, p in enumerate(d["periods"]) if p["kind"] == "estimate"]
    out = {"ticker": ticker.upper(), "fs_id": d["fs_id"], "currency": d["currency"], "fetched_at": d["fetched_at"]}
    for n, i in enumerate(est[:2], 1):
        out[f"fy{n}"] = {"label": d["periods"][i]["label"], "fy": d["periods"][i]["fy"],
                         **{k: (r["values"][i] if (r := _row(d, k)) else None) for k in FORWARD_KEYS}}
    return out


def forward(tickers: list[str]) -> dict:
    """FY1/FY2 consensus per ticker for forward multiples (the UI divides by its own price/EV)."""
    ts = []
    for t in tickers:
        t = t.strip().upper()
        if t and t not in ts:
            ts.append(t)
    ts = ts[:MAX_TICKERS]
    _auth()  # fail once, clearly, when no key is set
    with ThreadPoolExecutor(max_workers=min(8, len(ts) or 1)) as ex:
        items = list(ex.map(_forward_one, ts))
    return {"items": items, "source": SOURCE, "ephemeral": True, "fetched_at": now_iso()}


def test() -> str:
    d = highlights("PETR4", actual=1, estimate=1)
    est = next((p["label"] for p in d["periods"] if p["kind"] == "estimate"), None)
    return f"financial-highlights OK · PETR4-BR {len(d['rows'])} linhas · estimativa {est or '—'} ({d['currency']})"


# ------------------------------------------------------------------ routes (no-store, ASK-blocked)

def _out(payload: dict) -> Raw:
    return Raw(json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8"),
               "application/json; charset=utf-8", dict(NO_STORE))


def h_status(q):
    return _out({"configured": configured(), "source": SOURCE, "endpoints": ["financial-highlights"],
                 "cache_entries": len(_cache), "ttl_s": TTL_S})


def h_highlights(q, ticker):
    return _out(highlights(ticker, int(q.get("actual") or 5), int(q.get("estimate") or 3)))


def h_consensus(q, ticker):
    return _out(consensus(ticker))


def h_forward(q):
    tickers = [t for t in re.split(r"[,\s;]+", q.get("tickers") or "") if t]
    if not tickers:
        raise ValueError("tickers obrigatório (ex.: tickers=PETR4,VALE3) / tickers required (e.g. tickers=PETR4,VALE3)")
    return _out(forward(tickers))


ROUTES_GET = [
    (r"^/api/factset/status$", h_status),
    (r"^/api/factset/fh/([A-Za-z0-9.\-]+)$", h_highlights),
    (r"^/api/factset/consensus/([A-Za-z0-9.\-]+)$", h_consensus),
    (r"^/api/factset/forward$", h_forward),
]
