"""brapi Pro v2 fund and ETF data with the full parameter surface (/api/v2/funds/*, /api/v2/indexes/composition).

Endpoints, checked against brapi's OpenAPI spec (brapi.dev/openapi.json) and live responses of a test key
(BOVA11, IVVB11, PETR4, a fund without ticker by CNPJ; 2026-11-29):

  GET /funds/holdings            composition of a fund / ETF in a month (CVM CDA): view=lookthrough (default; fund
      quotas opened down to the final assets, up to 5 levels), tree (one level per call, `path` = node ids separated
      by "/"), direct (as filed); summary by asset class, country and sector, resolved %, unresolved parts with the
      reason, availableDates, the manager's own composition (issuerComposition).
  GET /funds/exposure            final exposure of a set of positions (`positions` = up to 200 "TICKER:value" or
      "TICKER:weight%", fund CNPJs too): companies (share classes and BDRs joined), countries, sectors, asset classes,
      coverage (unresolved parts and the oldest portfolio date). Weights work without values, so the LEDGER
      look-through sends weights only (brapi never learns the size of the portfolio).
  GET /funds/holders             funds holding an asset (ticker or CNPJ; issuer=true = every class and the debt of the
      company); scope=direct|indirect|all; change against the previous month; include=movers,direct.
  GET /funds/crowding            money of all funds per company in a month and the month's net buying; sectors.
  GET /funds/crowding/history    per month: total in equities, top-5 / top-10 share, effective number of companies.
  GET /funds/crowding/timeline   the largest companies month by month (lists aligned with `months`).
  GET /funds/holdings/history    one fund's position in one asset, month by month.
  GET /indexes/composition       index members approximated by the largest tracking ETF's CDA (`approximated` is
      always true, `trackingFund` names the ETF; months behind B3's own portfolio of the day).
  GET /funds/screener            listed funds (by price, yield, P/NAV, liquidity…) or, with assetType=unlisted, funds
      without ticker by CNPJ (returns, net assets, holders, net flow from the CVM daily report).
  GET /funds/list, /indicators, /nav/history, /dividends, /profile, /portfolio, /fiagro/reports, /fiagro/portfolio,
      /fidc/reports, /fidc/portfolio, /fip/reports   the endpoints brapi_funds.py reads per ticker, here with every
      documented parameter (cnpjs, referenceDate, windows, pagination, sortBy, include, allVersions, reportType…).

UNITS: every key ending in "Percent" is in percent points at brapi (weightPercent 4.52 = 4.52%) and leaves this module
as a fraction under the name without the suffix (weight = 0.0452); the screener's fraction metrics (dividendYield,
return12m…) stay as given. The per-ticker endpoints reuse brapi_funds.py's parsers, so their units match FUND.
Dates are cut to YYYY-MM-DD. Keys go to snake_case.

Raw answers of public queries are cached in sqlite (own table, key = endpoint + sorted parameters, never the token)
with source + ingested_at, served stale after a failed refresh. `exposure` answers carry the user's positions: they
are kept in memory only (a few minutes), never written to disk. Fixtures mode never touches the network: every
endpoint answers FICTIONAL data in the documented shapes.
"""

import json
import re
import threading
import time
from datetime import date, timedelta

from .. import config, fixtures, store
from ..net import SourceError, now_iso
from . import brapi_funds as BF
from .brapi_fii import _day, _num, parse_dividends
from .brapi_pro import TOKEN_MISSING, TokenMissing, _get

SOURCE = "brapi Pro (fundos v2)"
TTL = 12 * 3600
CDA_TTL = 24 * 3600          # monthly CVM portfolios: one refresh a day is plenty
PRIVATE_TTL = 600            # exposure answers (personal) live in memory only

SCHEMA = """
CREATE TABLE IF NOT EXISTS brapi_funds2_cache (
  k TEXT PRIMARY KEY, endpoint TEXT NOT NULL, payload_json TEXT NOT NULL, fetched_epoch REAL NOT NULL,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL
);
"""

_local = threading.local()
_private: dict[str, tuple[float, dict, str]] = {}
_private_lock = threading.Lock()


def _now() -> float:  # patched in tests for TTL checks
    return time.time()


def _db():
    conn = store.db()
    if getattr(_local, "ready", None) is not conn:
        conn.executescript(SCHEMA)
        _local.ready = conn
    return conn


# ------------------------------------------------------------------ normalisation

_CAMEL = re.compile(r"(?<=[a-z0-9])([A-Z])")


def snake(k: str) -> str:
    return _CAMEL.sub(r"_\1", k).lower()


def norm(obj):
    """brapi JSON -> this module's convention: snake_case keys, "...Percent" (points) -> fraction without the suffix,
    "...Date" / "date" strings cut to YYYY-MM-DD."""
    if isinstance(obj, list):
        return [norm(x) for x in obj]
    if not isinstance(obj, dict):
        return obj
    out = {}
    for k, v in obj.items():
        if k.endswith("Percent") and len(k) > 7:
            x = _num(v)
            out[snake(k[:-7])] = x / 100 if x is not None else None
        elif isinstance(v, str) and (k.endswith("Date") or k in ("date", "navDate")):
            out[snake(k)] = _day(v)
        else:
            out[snake(k)] = norm(v)
    return out


# ------------------------------------------------------------------ parameter validation

_SYM = re.compile(r"^[A-Z0-9]{3,12}$")
_YMD = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_YM = re.compile(r"^(\d{4})-?(\d{2})$")
ASSET_CLASSES = ("equity", "bdr", "fund", "governmentBond", "repo", "privateCredit", "bankSecurity", "foreign",
                 "derivative", "cash", "receivable", "payable", "commodity", "crypto", "other")
ASSET_TYPES = ("fii", "fiagro", "fiinfra", "fif", "fidc", "fip", "etf", "other")
ETF_CATEGORIES = ("fixed-income", "equity", "crypto", "real-estate")
REGIONS = ("all", "brazil", "foreign")
ORDER = ("asc", "desc")


def digits(s) -> str:
    return re.sub(r"\D", "", str(s or ""))


def is_cnpj(s) -> bool:
    return len(digits(s)) == 14 and not re.search(r"[A-Za-z]", str(s or ""))


def month_end(y: int, m: int) -> date:
    return date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)


def v_date(name, v):
    s = str(v).strip()
    if _YMD.match(s):
        date.fromisoformat(s)  # ValueError on 2026-02-31
        return s
    if m := _YM.match(s):
        return month_end(int(m.group(1)), int(m.group(2))).isoformat()
    raise ValueError(f"{name}: data no formato AAAA-MM-DD (ou AAAA-MM) / {name}: date as YYYY-MM-DD (or YYYY-MM)")


def v_syms(max_n=20):
    def f(name, v):
        out = [x for x in re.split(r"[,\s;]+", str(v).upper()) if x]
        bad = [x for x in out if not _SYM.match(x)]
        if bad or not out:
            raise ValueError(f"{name}: tickers inválidos: {', '.join(bad) or v} / {name}: invalid tickers")
        if len(out) > max_n:
            raise ValueError(f"{name}: até {max_n} itens / {name}: up to {max_n} items")
        return ",".join(dict.fromkeys(out))
    return f


def v_sym(name, v):
    return v_syms(1)(name, v)


def v_cnpjs(max_n=20):
    def f(name, v):
        out = [digits(x) for x in re.split(r"[,\s;]+", str(v)) if x.strip()]
        if not out or any(len(x) != 14 for x in out):
            raise ValueError(f"{name}: CNPJ com 14 dígitos / {name}: CNPJ must have 14 digits")
        if len(out) > max_n:
            raise ValueError(f"{name}: até {max_n} CNPJs / {name}: up to {max_n} CNPJs")
        return ",".join(dict.fromkeys(out))
    return f


def v_enum(*vals):
    def f(name, v):
        s = str(v).strip()
        if s not in vals:
            raise ValueError(f"{name} deve ser um de {', '.join(vals)} / {name} must be one of {', '.join(vals)}")
        return s
    return f


def v_csv_enum(*vals):
    def f(name, v):
        out = [x.strip() for x in str(v).split(",") if x.strip()]
        bad = [x for x in out if x not in vals]
        if bad or not out:
            raise ValueError(f"{name}: valores aceitos {', '.join(vals)} / {name}: accepted values {', '.join(vals)}")
        return ",".join(out)
    return f


def v_int(lo, hi):
    def f(name, v):
        try:
            n = int(str(v).strip())
        except ValueError:
            raise ValueError(f"{name}: inteiro / {name}: integer") from None
        if not lo <= n <= hi:
            raise ValueError(f"{name} entre {lo} e {hi} / {name} between {lo} and {hi}")
        return n
    return f


def v_bool(name, v):
    s = str(v).strip().lower()
    if s in ("1", "true", "yes", "sim", "on"):
        return "true"
    if s in ("0", "false", "no", "nao", "não", "off"):
        return "false"
    raise ValueError(f"{name}: true ou false / {name}: true or false")


def v_num(name, v):
    x = _num(str(v).strip().replace(",", "."))
    if x is None:
        raise ValueError(f"{name}: número / {name}: number")
    return x


def v_text(maxlen=120):
    def f(name, v):
        s = str(v).strip()
        if len(s) > maxlen:
            raise ValueError(f"{name}: até {maxlen} caracteres / {name}: up to {maxlen} characters")
        return s
    return f


def v_path(name, v):
    s = str(v).strip()
    if len(s) > 400 or not re.match(r"^[A-Za-z0-9:./\-]*$", s):
        raise ValueError(f"{name}: ids de nó separados por / (CNPJ, sec:<série>, bdr:<ticker>) / {name}: node ids separated by /")
    return s


def v_positions(name, v):
    """'PETR4:3000,BOVA11:30%,12345678000190:1500' -> normalised (up to 200 items, value or weight each)."""
    items = [x.strip() for x in re.split(r"[,;\n]+", str(v)) if x.strip()]
    if not items:
        raise ValueError("positions: informe TICKER:valor ou TICKER:peso% / positions: give TICKER:value or TICKER:weight%")
    if len(items) > 200:
        raise ValueError("positions: até 200 itens / positions: up to 200 items")
    out = []
    for it in items:
        sym, _, amt = it.partition(":")
        sym = digits(sym) if is_cnpj(sym) else sym.strip().upper()
        pct = amt.strip().endswith("%")
        x = _num(amt.strip().rstrip("%").replace(",", "."))
        if not (_SYM.match(sym) or len(sym) == 14) or x is None or x <= 0:
            raise ValueError(f"positions: item inválido '{it}' (use TICKER:3000 ou TICKER:30%) / invalid item '{it}'")
        out.append(f"{sym}:{x:g}{'%' if pct else ''}")
    return ",".join(out)


PAGE = v_int(1, 10000)
SCREEN_LISTED = ("lastPrice", "changePercent", "volume", "averageDailyTradedValue", "marketCap", "dividendYield",
                 "lastDividend", "lastDividendYield", "incomeMonths12m", "navPerShare", "priceToNav", "equity",
                 "totalInvestors", "priceChange12m", "totalFeePercent")
SCREEN_UNLISTED = ("navPerShare", "returnDay", "return1m", "returnYtd", "return12m", "return36m", "equity",
                   "totalInvestors", "netFlow1m")
# filters given in this module's units (fractions) that brapi takes in percent points
SCREEN_POINTS = ("changePercent", "totalFeePercent")
SCREEN_SORT = ("symbol", "name", "cnpj") + tuple(dict.fromkeys(SCREEN_LISTED + SCREEN_UNLISTED))

_FUND_IDS = {"symbols": v_syms(), "cnpjs": v_cnpjs()}
_WINDOW = {"startDate": v_date, "endDate": v_date}
_PAGED = {"page": PAGE, "limit": v_int(1, 1000), "sortOrder": v_enum(*ORDER)}

# endpoint -> (path, {param: validator}, required groups (any one of each), ttl, cache on disk)
ENDPOINTS: dict[str, dict] = {
    "holdings": dict(path="v2/funds/holdings", ttl=CDA_TTL, need=[("symbols", "cnpjs")], params={
        **_FUND_IDS, "referenceDate": v_date, "lookThrough": v_bool, "view": v_enum("direct", "tree", "lookthrough"),
        "path": v_path, "assetClass": v_csv_enum(*ASSET_CLASSES), "page": PAGE, "limit": v_int(1, 500)}),
    "exposure": dict(path="v2/funds/exposure", ttl=PRIVATE_TTL, need=[("positions",)], private=True, params={
        "positions": v_positions, "referenceDate": v_date, "page": PAGE, "limit": v_int(1, 500)}),
    "holders": dict(path="v2/funds/holders", ttl=CDA_TTL, need=[("symbol", "cnpj")], params={
        "symbol": v_sym, "cnpj": v_cnpjs(1), "issuer": v_bool, "referenceDate": v_date,
        "assetType": v_enum(*ASSET_TYPES), "assetClass": v_csv_enum(*ASSET_CLASSES),
        "sortBy": v_enum("marketValue", "weightPercent", "bought", "sold"), "sortOrder": v_enum(*ORDER), "page": PAGE,
        "limit": v_int(1, 100), "include": v_csv_enum("movers", "direct"), "scope": v_enum("direct", "indirect", "all")}),
    "crowding": dict(path="v2/funds/crowding", ttl=CDA_TTL, params={
        "referenceDate": v_date, "region": v_enum(*REGIONS), "sortBy": v_enum("value", "flow", "funds"),
        "sortOrder": v_enum(*ORDER), "page": PAGE, "limit": v_int(1, 500)}),
    "crowding_history": dict(path="v2/funds/crowding/history", ttl=CDA_TTL, params={"region": v_enum(*REGIONS)}),
    "crowding_timeline": dict(path="v2/funds/crowding/timeline", ttl=CDA_TTL, params={
        "region": v_enum(*REGIONS), "limit": v_int(1, 300)}),
    "holdings_history": dict(path="v2/funds/holdings/history", ttl=CDA_TTL, need=[("symbol", "cnpj"), ("asset", "assetCnpj")],
                             params={"symbol": v_sym, "cnpj": v_cnpjs(1), "asset": v_sym, "assetCnpj": v_cnpjs(1),
                                     **_WINDOW, "sortOrder": v_enum(*ORDER)}),
    "index_composition": dict(path="v2/indexes/composition", ttl=CDA_TTL, need=[("symbols",)], params={
        "symbols": v_syms(), "referenceDate": v_date, "page": PAGE, "limit": v_int(1, 500)}),
    "screener": dict(path="v2/funds/screener", ttl=TTL, params={
        "search": v_text(), "assetType": v_enum("fii", "fiagro", "fiinfra", "etf", "fidc", "fip", "fif", "unlisted"),
        "segmentType": v_enum("tijolo", "papel", "hibrido", "fof"), "segment": v_text(),
        "etfCategory": v_enum(*ETF_CATEGORIES),
        "classification": v_enum("renda-fixa", "multimercado", "acoes", "cambial", "fmp-fgts"),
        "anbimaClassification": v_text(), "manager": v_text(), "sortBy": v_enum(*SCREEN_SORT),
        "sortOrder": v_enum(*ORDER), "page": PAGE, "limit": v_int(1, 200),
        **{f"{k}{b}": v_num for k in dict.fromkeys(SCREEN_LISTED + SCREEN_UNLISTED) for b in ("Min", "Max")}}),
    # the per-ticker endpoints of brapi_funds.py, with every documented parameter
    "list": dict(path="v2/funds/list", ttl=TTL, params={
        **_FUND_IDS, **_PAGED, "sortBy": v_text(40), "search": v_text(), "assetType": v_enum(*ASSET_TYPES),
        "etfCategory": v_enum(*ETF_CATEGORIES), "status": v_text(60)}),
    "indicators": dict(path="v2/funds/indicators", ttl=TTL, need=[("symbols", "cnpjs", "assetType")],
                       params={**_FUND_IDS, "assetType": v_enum(*ASSET_TYPES)}),
    "nav_history": dict(path="v2/funds/nav/history", ttl=TTL, need=[("symbols", "cnpjs")],
                        params={**_FUND_IDS, **_WINDOW, **_PAGED}),
    "dividends": dict(path="v2/funds/dividends", ttl=TTL, params={
        **_FUND_IDS, **_WINDOW, **_PAGED, "sortBy": v_enum("lastDatePrior", "paymentDate", "declaredDate", "symbol", "rate"),
        "assetType": v_enum("etf", "fiagro", "fiinfra", "fif", "fidc", "fip", "other")}),
    "profile": dict(path="v2/funds/profile", ttl=CDA_TTL, need=[("symbols", "cnpjs")], params={
        **_FUND_IDS, **_WINDOW, "referenceDate": v_date,
        "include": v_csv_enum("investorBreakdown", "risk", "liquidity", "concentration", "privateCredit")}),
    "portfolio": dict(path="v2/funds/portfolio", ttl=CDA_TTL, need=[("symbols", "cnpjs")], params={
        **_FUND_IDS, "page": PAGE, "limit": v_int(1, 1000), "referenceDate": v_date, "include": v_csv_enum(*BF.CDA_GROUPS)}),
    "fiagro_reports": dict(path="v2/funds/fiagro/reports", ttl=TTL, params={
        **_FUND_IDS, **_WINDOW, **_PAGED, "sortBy": v_text(40), "allVersions": v_bool}),
    "fiagro_portfolio": dict(path="v2/funds/fiagro/portfolio", ttl=CDA_TTL, need=[("symbols", "cnpjs")], params={
        **_FUND_IDS, "referenceDate": v_date, "allVersions": v_bool,
        "include": v_csv_enum("summary", "allocations", "investors", "liabilities")}),
    "fidc_reports": dict(path="v2/funds/fidc/reports", ttl=TTL, params={**_FUND_IDS, **_WINDOW, **_PAGED, "sortBy": v_text(40)}),
    "fidc_portfolio": dict(path="v2/funds/fidc/portfolio", ttl=CDA_TTL, need=[("symbols", "cnpjs")], params={
        **_FUND_IDS, "referenceDate": v_date, "include": v_csv_enum(*BF.FIDC_SECTIONS)}),
    "fip_reports": dict(path="v2/funds/fip/reports", ttl=TTL, params={
        **_FUND_IDS, **_WINDOW, **_PAGED, "sortBy": v_text(40), "reportType": v_enum("trimestral", "quadrimestral")}),
}


def validate(endpoint: str, q: dict) -> dict:
    """Route query -> brapi parameters (unknown keys ignored; empty values dropped). ValueError on bad input."""
    spec = ENDPOINTS[endpoint]
    out = {}
    for name, check in spec["params"].items():
        v = q.get(name)
        if v is None or str(v).strip() == "":
            continue
        out[name] = check(name, v)
    for group in spec.get("need", []):
        if not any(g in out for g in group):
            raise ValueError(f"informe {' ou '.join(group)} / give {' or '.join(group)}")
    if endpoint == "screener":
        for k in list(out):
            base = k[:-3] if k.endswith(("Min", "Max")) else None
            if base in SCREEN_POINTS:
                out[k] = round(out[k] * 100, 10)   # fractions in, percent points to brapi
    return out


# ------------------------------------------------------------------ parsers

def _with_ids(parse):
    def f(x):
        return {"symbol": (x.get("symbol") or "").upper() or None, "cnpj": x.get("cnpj"), **(parse(x) or {})}
    return f


def _one_of(list_parser):
    return lambda x: (list_parser([x]) or [{}])[0]


ITEM_PARSERS = {   # per-item parsers of the brapi_funds.py endpoints (same units as FUND)
    "list": BF.parse_fund, "indicators": BF.parse_indicators,
    "nav_history": _with_ids(lambda x: BF.parse_nav_history([x])[0] if BF.parse_nav_history([x]) else {}),
    "dividends": _with_ids(lambda x: (parse_dividends([x]) or [{}])[0]),
    "profile": _with_ids(BF.parse_profile), "portfolio": _with_ids(BF.parse_cda_portfolio),
    "fiagro_reports": _with_ids(_one_of(BF.parse_fiagro_reports)),
    "fiagro_portfolio": _with_ids(BF.parse_fiagro_portfolio),
    "fidc_reports": _with_ids(_one_of(BF.parse_fidc_reports)), "fidc_portfolio": _with_ids(BF.parse_fidc_portfolio),
    "fip_reports": _with_ids(_one_of(BF.parse_fip_reports)),
}
LIST_KEYS = {"list": "funds", "indicators": "funds", "nav_history": "history", "dividends": "dividends",
             "profile": "profiles", "portfolio": "funds", "fiagro_reports": "reports", "fiagro_portfolio": "funds",
             "fidc_reports": "reports", "fidc_portfolio": "funds", "fip_reports": "reports"}


def parse(endpoint: str, raw: dict) -> dict:
    raw = raw or {}
    if endpoint in ITEM_PARSERS:
        key = LIST_KEYS[endpoint]
        items = [ITEM_PARSERS[endpoint](x) for x in raw.get(key) or [] if isinstance(x, dict)]
        return {"items": items, "pagination": norm(raw.get("pagination")), "requested_at": raw.get("requestedAt")}
    return norm({k: v for k, v in raw.items() if k != "took"})


# ------------------------------------------------------------------ fetch + cache

def cache_key(endpoint: str, params: dict) -> str:
    return endpoint + "?" + "&".join(f"{k}={params[k]}" for k in sorted(params))


def _call(endpoint: str, params: dict) -> dict:
    if not config.BRAPI_TOKEN:
        raise TokenMissing(TOKEN_MISSING)
    return _get(ENDPOINTS[endpoint]["path"], params, SOURCE)


def fetch(endpoint: str, q: dict | None = None, force: bool = False, params: dict | None = None) -> dict:
    """Validated, cached call. Returns {endpoint, params, data (parsed), source, ingested_at, stale, fixture}.
    TokenMissing / SourceError propagate when nothing is cached; ValueError on bad parameters."""
    spec = ENDPOINTS[endpoint]
    params = validate(endpoint, q or {}) if params is None else params
    base = {"endpoint": endpoint, "params": params}
    if config.MODE == "fixtures":
        return {**base, "data": parse(endpoint, fixture(endpoint, params)), "source": fixtures.SOURCE,
                "ingested_at": None, "stale": False, "fixture": True}
    key = cache_key(endpoint, params)
    if spec.get("private"):
        with _private_lock:
            hit = _private.get(key)
        if hit and not force and _now() - hit[0] < spec["ttl"]:
            return {**base, "data": parse(endpoint, hit[1]), "source": SOURCE, "ingested_at": hit[2], "stale": False,
                    "fixture": False}
        raw = _call(endpoint, params)
        ingested = now_iso()
        with _private_lock:
            for k in [k for k, (t, _, _) in _private.items() if _now() - t > spec["ttl"]]:
                _private.pop(k, None)
            _private[key] = (_now(), raw, ingested)
        return {**base, "data": parse(endpoint, raw), "source": SOURCE, "ingested_at": ingested, "stale": False,
                "fixture": False}
    row = _db().execute("SELECT * FROM brapi_funds2_cache WHERE k=?", (key,)).fetchone()
    if row and not force and _now() - row["fetched_epoch"] < spec["ttl"]:
        return {**base, "data": parse(endpoint, json.loads(row["payload_json"])), "source": row["source"],
                "ingested_at": row["ingested_at"], "stale": False, "fixture": False}
    try:
        raw = _call(endpoint, params)
    except (SourceError, TokenMissing):
        if row:
            return {**base, "data": parse(endpoint, json.loads(row["payload_json"])), "source": row["source"],
                    "ingested_at": row["ingested_at"], "stale": True, "fixture": False}
        raise
    ingested = now_iso()
    conn = _db()
    conn.execute("INSERT OR REPLACE INTO brapi_funds2_cache VALUES (?,?,?,?,?,?)",
                 (key, endpoint, json.dumps(raw), _now(), SOURCE, ingested))
    conn.commit()
    return {**base, "data": parse(endpoint, raw), "source": SOURCE, "ingested_at": ingested, "stale": False,
            "fixture": False}


def fetch_pages(endpoint: str, params: dict, list_key: str, max_pages: int, force: bool = False) -> dict:
    """Pages 1..max_pages of a paginated endpoint joined into data[list_key]; `truncated` when more pages remain."""
    first = fetch(endpoint, params={**params, "page": 1}, force=force)
    data = dict(first["data"])
    rows = list(data.get(list_key) or [])
    pag = data.get("pagination") or {}
    page = 1
    while pag.get("has_next_page") and page < max_pages:
        page += 1
        nxt = fetch(endpoint, params={**params, "page": page}, force=force)
        rows += nxt["data"].get(list_key) or []
        pag = nxt["data"].get("pagination") or {}
        first["stale"] = first["stale"] or nxt["stale"]
    data[list_key] = rows
    data["truncated"] = bool(pag.get("has_next_page"))
    return {**first, "data": data}


# ------------------------------------------------------------------ fixtures (FICTIONAL)

_FX_REF = "2026-09-30"
_FX_DATES = ["2026-09-30", "2026-08-31", "2026-07-31", "2026-06-30", "2026-05-31", "2026-04-30"]
# ticker, name, sector, weight in the fictional index ETF (percent points)
_FX_STOCKS = [("DEMO3", "Demonstração Energia S.A. (fictícia)", "Energy Minerals", 14.0),
              ("DEMO4", "Demonstração Bancos S.A. (fictícia)", "Finance", 11.0),
              ("DEMA3", "Demonstração Mineração S.A. (fictícia)", "Non-Energy Minerals", 9.0),
              ("DEMU3", "Demonstração Utilidades S.A. (fictícia)", "Utilities", 7.5),
              ("DEMV3", "Demonstração Varejo S.A. (fictícia)", "Retail Trade", 5.0),
              ("DEMS3", "Demonstração Saúde S.A. (fictícia)", "Health Services", 3.5)]
_FX_ETF = ("DEMB11", "00000000000272", "Demonstração Índice ETF (fictício)")
_FX_FOF = ("DEMF11", "00000000000353", "Demonstração FIC Ações (fictício)")


def _fx_holding(rank, sym, name, sector, w, nav, via=None):
    return {"rank": rank, "symbol": sym, "cnpj": None, "name": name, "isin": f"BR{sym[:4]}ACNOR0",
            "assetClass": "equity", "assetType": "Ação ordinária", "country": "BR", "sector": sector,
            "weightPercent": w, "weightInParentPercent": None, "marketValue": round(nav * w / 100, 2),
            "quantity": round(nav * w / 100 / 20), "maturityDate": None,
            "via": {"symbol": via[0], "name": via[2]} if via else None,
            "paths": [{"via": [{"id": via[1], "symbol": via[0], "name": via[2]}] if via else [], "weightPercent": w}],
            "pathsCount": 1, "node": None}


def _fx_fund(sym, cnpj, name, view, nav):
    stocks = [_fx_holding(i + 1, s, n, sec, w, nav) for i, (s, n, sec, w) in enumerate(_FX_STOCKS)]
    other = 100 - sum(w for *_, w in _FX_STOCKS)
    sectors = [{"sector": sec, "weightPercent": w} for _, _, sec, w in _FX_STOCKS]
    if sym == _FX_FOF[0] and view != "lookthrough":
        holdings = [{"rank": 1, "symbol": _FX_ETF[0], "cnpj": _FX_ETF[1], "name": _FX_ETF[2], "isin": None,
                     "assetClass": "fund", "assetType": "Cotas de fundo de índice", "country": "BR", "sector": None,
                     "weightPercent": 80.0, "weightInParentPercent": None, "marketValue": nav * 0.8, "quantity": 1000,
                     "maturityDate": None, "via": None, "paths": [], "pathsCount": 1,
                     "node": {"id": _FX_ETF[1], "kind": "localFund", "symbol": _FX_ETF[0], "cnpj": _FX_ETF[1],
                              "name": _FX_ETF[2], "expandable": True, "referenceDate": _FX_REF, "childrenCount": 7,
                              "reason": None, "underlying": None}},
                    _fx_holding(2, "DEMO3", _FX_STOCKS[0][1], _FX_STOCKS[0][2], 15.0, nav)]
        classes = [{"assetClass": "fund", "weightPercent": 80.0, "marketValue": nav * 0.8},
                   {"assetClass": "equity", "weightPercent": 15.0, "marketValue": nav * 0.15},
                   {"assetClass": "cash", "weightPercent": 5.0, "marketValue": nav * 0.05}]
    else:
        holdings = stocks + [{"rank": len(stocks) + 1, "symbol": None, "cnpj": None, "name": "Outras ações (fictícias)",
                              "isin": None, "assetClass": "equity", "assetType": "Ação", "country": "BR", "sector": None,
                              "weightPercent": other - 1, "weightInParentPercent": None, "marketValue": nav * (other - 1) / 100,
                              "quantity": None, "maturityDate": None, "via": None, "paths": [], "pathsCount": 1, "node": None}]
        classes = [{"assetClass": "equity", "weightPercent": 99.0, "marketValue": nav * 0.99},
                   {"assetClass": "cash", "weightPercent": 1.0, "marketValue": nav * 0.01}]
    return {"symbol": sym, "cnpj": cnpj, "name": name, "assetType": "etf" if sym == _FX_ETF[0] else "fif",
            "referenceDate": _FX_REF, "netAssets": nav,
            "source": {"name": "CVM", "url": "https://dados.cvm.gov.br/dados/FI/DOC/CDA/DADOS/", "documentId": 1},
            "availableDates": _FX_DATES, "view": view,
            "summary": {"holdingsCount": len(holdings), "top10WeightPercent": sum(h["weightPercent"] for h in holdings[:10]),
                        "confidentialWeightPercent": 0, "confidentialUntil": None, "assetClasses": classes,
                        "countries": [{"country": "BR", "countryName": "Brasil", "weightPercent": 99.0}],
                        "countryCoveragePercent": 100, "sectors": sectors, "sectorCoveragePercent": 60,
                        "oldestReferenceDate": _FX_REF, "resolvedPercent": 100 if view == "lookthrough" else None,
                        "unresolved": []},
            "lookThrough": {"applied": view == "lookthrough" and sym == _FX_FOF[0], "funds": []},
            "tree": {"path": [{"id": cnpj, "kind": "localFund", "symbol": sym, "cnpj": cnpj, "name": name,
                               "weightPercent": 100, "weightInParentPercent": 100, "referenceDate": _FX_REF,
                               "source": {"name": "CVM", "url": None}, "underlying": None}]} if view == "tree" else None,
            "holdings": holdings, "pagination": {"page": 1, "limit": len(holdings), "totalItems": len(holdings),
                                                 "totalPages": 1, "hasNextPage": False},
            "issuerComposition": None}


def _fx_exposure(params: dict) -> dict:
    items = [x.split(":") for x in params["positions"].split(",")]
    tot = sum(float(a.rstrip("%")) for _, a in items) or 1.0
    by_input = {s: float(a.rstrip("%")) / tot * 100 for s, a in items}
    comps: dict[str, dict] = {}
    inputs, unresolved = [], []
    for sym, w in by_input.items():
        fund = sym in (_FX_ETF[0], _FX_FOF[0], _FX_ETF[1], _FX_FOF[1])
        kind = "localFund" if fund else "stock" if re.match(r"^[A-Z]{4}\d{1,2}$", sym) else "unknown"
        inputs.append({"symbol": sym, "cnpj": None, "kind": kind, "id": sym, "name": sym, "weightPercent": w,
                       "value": None, "referenceDate": _FX_REF if fund else None,
                       "resolvedPercent": 100 if kind != "unknown" else 0, "reason": None if kind != "unknown" else "notFound"})
        if kind == "unknown":
            unresolved.append({"id": sym, "kind": "singleAsset", "symbol": sym, "name": sym, "reason": "notFound",
                               "weightPercent": w, "via": [], "viaCount": 0})
            continue
        parts = [(s, n, sec, cw * w / 100) for s, n, sec, cw in _FX_STOCKS] if fund else \
            [(sym, next((n for s, n, *_ in _FX_STOCKS if s == sym), sym),
              next((sec for s, _, sec, _ in _FX_STOCKS if s == sym), None), w)]
        for s, n, sec, cw in parts:
            c = comps.setdefault(s, {"id": f"b3:{s}", "name": n, "symbol": s, "b3Symbols": [s], "isin": None,
                                         "country": "BR", "sector": sec, "weightPercent": 0.0, "value": None,
                                         "paths": [], "pathsCount": 0})
            c["weightPercent"] += cw
            c["paths"].append({"input": sym, "via": [], "weightPercent": cw})
            c["pathsCount"] += 1
    rows = sorted(comps.values(), key=lambda c: -c["weightPercent"])
    for i, c in enumerate(rows, 1):
        c["rank"] = i
    cw = sum(c["weightPercent"] for c in rows)
    sectors: dict[str, float] = {}
    for c in rows:
        if c["sector"]:
            sectors[c["sector"]] = sectors.get(c["sector"], 0) + c["weightPercent"]
    un = sum(u["weightPercent"] for u in unresolved)
    return {"referenceDate": None, "totalValue": None, "inputs": inputs,
            "coverage": {"resolvedPercent": 100 - un, "oldestReferenceDate": _FX_REF, "unresolved": unresolved,
                         "otherUnresolved": {"count": 0, "weightPercent": 0}},
            "companies": rows, "totals": {"companiesCount": len(rows), "companiesWeightPercent": cw,
                                          "listedWeightPercent": cw, "otherCompaniesWeightPercent": 0,
                                          "notCompaniesWeightPercent": 100 - cw},
            "pagination": {"page": 1, "limit": 500, "totalItems": len(rows), "totalPages": 1, "hasNextPage": False},
            "countries": [{"country": "BR", "countryName": "Brasil", "weightPercent": cw}], "countryCoveragePercent": 100,
            "sectors": [{"sector": s, "weightPercent": w} for s, w in sorted(sectors.items(), key=lambda kv: -kv[1])],
            "sectorCoveragePercent": 100,
            "assetClasses": [{"assetClass": "equity", "weightPercent": cw, "value": None},
                             {"assetClass": "other", "weightPercent": 100 - cw, "value": None}]}


def _fx_holder(sym, cnpj, name, typ, w, mv, status):
    return {"symbol": sym, "cnpj": cnpj, "name": name, "assetType": typ, "weightPercent": w, "marketValue": mv,
            "quantity": round(mv / 20), "netAssets": mv / w * 100,
            "change": {"status": status, "previousMarketValue": mv * 0.9, "previousQuantity": round(mv * 0.9 / 20),
                       "changeValue": mv * 0.1}, "return12mPercent": 8.5,
            "positions": [{"symbol": "DEMO3", "assetClass": "equity", "weightPercent": w, "marketValue": mv,
                           "quantity": round(mv / 20)}],
            "value": mv, "directValue": mv, "directWeightPercent": w, "indirectValue": 0, "previousIndirectValue": 0,
            "pathsCount": 1, "paths": [{"via": [], "weightPercent": w, "value": mv}]}


def _fx_months(n: int) -> list[str]:
    out, d = [], date(2026, 9, 30)
    for _ in range(n):
        out.append(d.isoformat())
        d = d.replace(day=1) - timedelta(days=1)
    return out[::-1]


def fixture(endpoint: str, params: dict) -> dict:
    """FICTIONAL payloads in brapi's documented shapes (fixtures mode and UI tests)."""
    if endpoint == "holdings":
        syms = (params.get("symbols") or "").split(",") if params.get("symbols") else []
        cnpjs = (params.get("cnpjs") or "").split(",") if params.get("cnpjs") else []
        known = {_FX_ETF[0]: _FX_ETF, _FX_ETF[1]: _FX_ETF, _FX_FOF[0]: _FX_FOF, _FX_FOF[1]: _FX_FOF}
        view = params.get("view") or ("direct" if params.get("lookThrough") == "false" else "lookthrough")
        return {"funds": [_fx_fund(*known[x], view, 2.0e9) for x in syms + cnpjs if x in known]}
    if endpoint == "exposure":
        return _fx_exposure(params)
    if endpoint == "holders":
        rows = [_fx_holder(_FX_ETF[0], _FX_ETF[1], _FX_ETF[2], "etf", 14.0, 2.8e8, "increased"),
                _fx_holder(None, "00000000000434", "Demonstração Ações Livre FIF (fictício)", "fif", 9.0, 1.2e8, "decreased"),
                _fx_holder(None, "00000000000515", "Demonstração Previdência FIF (fictício)", "fif", 3.0, 4.0e7, "new")]
        sym = params.get("symbol") or params.get("cnpj")
        return {"scope": params.get("scope") or "direct",
                "asset": {"symbol": sym, "cnpj": None, "name": f"{sym} (fictício)", "type": "security", "symbols": [sym]},
                "referenceDate": _FX_REF, "previousReferenceDate": "2026-08-31",
                "summary": {"fundsCount": len(rows), "totalMarketValue": sum(r["marketValue"] for r in rows),
                            "totalQuantity": sum(r["quantity"] for r in rows), "buyersCount": 2, "sellersCount": 1,
                            "changeValue": 3.0e7},
                "funds": rows, "topBuyers": rows[:1], "topSellers": rows[1:2],
                "pagination": {"page": 1, "limit": 20, "totalItems": len(rows), "totalPages": 1, "hasNextPage": False}}
    if endpoint == "crowding":
        comps = [{"rank": i + 1, "symbol": s, "name": n, "cnpj": None, "country": "BR", "sector": sec, "b3Symbols": [s],
                  "value": w * 1e9, "weightPercent": w * 1.5, "directValue": w * 1e9, "foreignFundsValue": 0,
                  "lateFilersValue": 0, "fundsCount": int(w * 20), "allFundsCount": int(w * 200),
                  "flowValue": (w - 8) * 1e7, "buyersCount": int(w * 5), "sellersCount": int(w * 4)}
                 for i, (s, n, sec, w) in enumerate(_FX_STOCKS)]
        return {"referenceDate": _FX_REF, "previousReferenceDate": "2026-08-31", "availableDates": _FX_DATES,
                "region": params.get("region") or "all",
                "summary": {"companiesCount": len(comps), "fundsCount": 1500, "lateFundsCount": 20,
                            "totalValue": sum(c["value"] for c in comps), "lateFilersValue": 0, "flowValue": 1.0e8,
                            "boughtCompaniesCount": 3, "soldCompaniesCount": 3, "top5WeightPercent": 70.5,
                            "top10WeightPercent": 75.0, "effectiveCompanies": 5.4, "confidentialEquityValue": 0},
                "companies": comps,
                "sectors": [{"sector": sec, "value": w * 1e9, "weightPercent": w * 1.5, "boughtValue": max(0, (w - 8) * 1e7),
                             "soldValue": min(0, (w - 8) * 1e7), "flowValue": (w - 8) * 1e7, "companiesCount": 1}
                            for _, _, sec, w in _FX_STOCKS],
                "pagination": {"page": 1, "limit": 20, "totalItems": len(comps), "totalPages": 1, "hasNextPage": False}}
    if endpoint == "crowding_history":
        ms = _fx_months(12)
        return {"region": params.get("region") or "all",
                "months": [{"referenceDate": m, "fundsCount": 1500 + i, "companiesCount": 300, "totalValue": 5.0e10 + i * 1e9,
                            "top5WeightPercent": 40 + i * 0.3, "top10WeightPercent": 52 + i * 0.2,
                            "effectiveCompanies": 20 - i * 0.2, "flowValue": None if i == 0 else (i % 3 - 1) * 1e8,
                            "confidentialEquityValue": 0} for i, m in enumerate(ms)]}
    if endpoint == "crowding_timeline":
        ms = _fx_months(12)
        return {"region": params.get("region") or "all", "months": ms,
                "companies": [{"symbol": s, "name": n, "country": "BR", "sector": sec, "b3Symbols": [s],
                               "values": [w * 1e9 * (1 + 0.01 * i) for i in range(len(ms))],
                               "flowValues": [None] + [(i % 4 - 1.5) * 1e7 for i in range(1, len(ms))],
                               "buyersCounts": [None] + [10 + i for i in range(1, len(ms))],
                               "sellersCounts": [None] + [8 + i % 3 for i in range(1, len(ms))],
                               "fundsCounts": [int(w * 20)] * len(ms)} for s, n, sec, w in _FX_STOCKS]}
    if endpoint == "holdings_history":
        ms = _fx_months(12)[::-1]
        return {"fund": {"symbol": params.get("symbol"), "cnpj": params.get("cnpj") or _FX_ETF[1], "name": _FX_ETF[2],
                         "assetType": "etf"},
                "asset": {"symbol": params.get("asset"), "cnpj": params.get("assetCnpj"), "name": f"{params.get('asset')} (fictício)"},
                "history": [{"referenceDate": m, "weightPercent": 14 - i * 0.2, "marketValue": 2.8e8 - i * 5e6,
                             "quantity": 1.4e7 - i * 1e5, "netAssets": 2.0e9} for i, m in enumerate(ms)]}
    if endpoint == "index_composition":
        out = []
        for s in params["symbols"].split(","):
            rows = [{"rank": i + 1, "symbol": t, "name": n, "isin": None, "assetClass": "equity", "country": "BR",
                     "sector": sec, "weightPercent": w / 0.5} for i, (t, n, sec, w) in enumerate(_FX_STOCKS)]
            out.append({"symbol": s, "name": f"{s} (fictício)", "approximated": True,
                        "trackingFund": {"symbol": _FX_ETF[0], "cnpj": _FX_ETF[1], "name": _FX_ETF[2]},
                        "referenceDate": _FX_REF, "holdingsCount": len(rows), "holdings": rows,
                        "summary": {"countries": [{"country": "BR", "countryName": "Brasil", "weightPercent": 100}],
                                    "sectors": [{"sector": r["sector"], "weightPercent": r["weightPercent"]} for r in rows],
                                    "sectorCoveragePercent": 100},
                        "pagination": {"page": 1, "limit": 500, "totalItems": len(rows), "totalPages": 1, "hasNextPage": False}})
        return {"indexes": out}
    if endpoint == "screener":
        if params.get("assetType") == "unlisted":
            res = [{"cnpj": f"00000000000{i}91"[-14:], "formattedCnpj": None, "name": f"Demonstração FIF {i} (fictício)",
                    "legalName": None, "assetType": "fif", "classification": "Ações", "anbimaClassification": "Ações Livre",
                    "managerName": "Gestora Exemplo (fictícia)", "administratorName": "Administradora Exemplo (fictícia)",
                    "navDate": _FX_REF, "metrics": {"navPerShare": 1.5 + i, "returnDay": 0.001 * i, "return1m": 0.01 * i,
                                                    "returnYtd": 0.05 * i, "return12m": 0.08 * i, "return36m": None,
                                                    "equity": 1e8 * i, "totalInvestors": 100 * i, "netFlow1m": 1e6 * (i - 2)}}
                   for i in range(1, 5)]
        else:
            res = [{"symbol": sym, "name": name, "longName": name, "assetType": "fund", "subType": "etf", "exchange": "B3",
                    "currency": "BRL", "sector": None, "subsector": None, "isActive": True, "logoUrl": None,
                    "quote": {"lastPrice": px, "changePercent": 0.5, "volume": 1e5, "marketCap": None},
                    "fund": {"cnpj": cnpj, "type": "etf", "segmentType": None, "segment": None, "mandate": None,
                             "managementType": None, "etfCategory": "equity", "managerName": "Gestora Exemplo (fictícia)",
                             "administratorName": "Administradora Exemplo (fictícia)", "reportDate": _FX_REF,
                             "lastDividendDate": None},
                    "metrics": {"averageDailyTradedValue": 5e7, "marketCap": None, "dividendYield": None, "lastDividend": None,
                                "lastDividendYield": None, "incomeMonths12m": 0, "navPerShare": px, "priceToNav": 1.0,
                                "equity": 2e9, "totalInvestors": 50000, "priceChange12m": 0.1, "totalFeePercent": 0.3}}
                   for sym, cnpj, name, px in ((_FX_ETF[0], _FX_ETF[1], _FX_ETF[2], 100.0),
                                               (_FX_FOF[0], _FX_FOF[1], _FX_FOF[2], 50.0))]
        return {"results": res, "pagination": {"page": 1, "limit": 20, "totalItems": len(res), "totalPages": 1,
                                               "hasNextPage": False}}
    # per-ticker endpoints: brapi_funds.py's fictional funds
    syms = [s for s in (params.get("symbols") or "").split(",") if s] or [r[0] for r in BF._FIX]
    known = [s for s in syms if any(r[0] == s for r in BF._FIX)]
    if endpoint in ("list", "indicators"):
        key = "funds"
        items = [BF._fix_raw(BF._fix(s)) for s in known]
        if endpoint == "indicators":
            items = [{**x, "asOfDate": date.today().isoformat()} for x in items]
    elif endpoint == "nav_history":
        key, items = "history", [{"symbol": s, "date": (date.today() - timedelta(days=i)).isoformat(),
                                  "navPerShare": BF._fix(s)[4] * (1 - 0.001 * i), "equity": 2e8, "totalInvestors": 1000,
                                  "dailyApplications": 1e5, "dailyRedemptions": 5e4} for s in known for i in range(30)]
    elif endpoint == "dividends":
        key, items = "dividends", [{"symbol": s, "lastDatePrior": (date.today() - timedelta(days=30 * i)).isoformat(),
                                    "paymentDate": (date.today() - timedelta(days=30 * i - 10)).isoformat(),
                                    "rate": BF._fix(s)[6], "label": "RENDIMENTO"} for s in known if BF._fix(s)[6]
                                   for i in range(1, 7)]
    else:
        key = LIST_KEYS[endpoint]
        items = []
    return {key: items, "pagination": {"page": 1, "limit": len(items), "totalItems": len(items), "totalPages": 1,
                                       "hasNextPage": False}}
