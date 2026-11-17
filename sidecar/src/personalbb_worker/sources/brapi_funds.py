"""brapi Pro listed funds other than FIIs: FI-Infra, FIAGRO, FIDC and FIP (/api/v2/funds/*).

Endpoints, checked against brapi's OpenAPI spec and live responses (JURO11 =
FI-Infra, XPCA11 = FIAGRO; FIDC list):

  GET /funds/list?assetType=...   catalogue (fiinfra ~2.9k, fidc ~5.6k items;
      most have no ticker): symbol, cnpj, name, legalName, assetType, CVM /
      ANBIMA / B3 classifications, isin, administrator and manager (gestor),
      status, price, priceDate, navPerShare, priceToNav, equity, totalAssets,
      totalInvestors, fees{totalFeePercent, adminFeePercent, …}, updatedAt.
  GET /funds/indicators           latest price, NAV/cota, P/NAV, equity,
      investors, asOfDate, daily applications/redemptions, sharesOutstanding,
      monthlyReturn, patrimonialMonthlyReturn, dividendYieldMonthly.
  GET /funds/dividends            events: declaredDate, lastDatePrior (data-com),
      exDate, paymentDate, rate (R$/cota), label (RENDIMENTO …), isinCode.
  GET /funds/nav/history          NAV/cota series (daily for FI/FIF, monthly per
      class for FIDC): date, classOrSeries, navPerShare, equity, totalAssets,
      investors, daily applications/redemptions, monthlyReturn.
  GET /funds/fiagro/reports       monthly CVM report (equity, NAV, return, yield,
      income to distribute, fee expenses) — confirmed live.
  GET /funds/fiagro/portfolio     summary, allocations {cra, cri, fidc, …}, investors,
      liabilities (objects keyed by class) — confirmed live.
  GET /funds/fidc/reports, /funds/fidc/portfolio, /funds/fip/reports,
      /funds/portfolio (CVM CDA for FI/FIF, e.g. FI-Infra), /funds/profile:
      parsed from the documented schema only (no live call spent); their
      object-valued sections are shown as flattened key/value lines.

UNITS: unlike the FII endpoints, these return percentages in percent points
(XPCA11 dividendYieldMonthly 1.04 = 1.04%; fee fields "...Percent"). The
parsers divide those by 100 so every ratio leaving this module is a fraction.
`priceToNav` is already a plain ratio. nav/history `monthlyReturn` was null in
every sample, so its unit is unconfirmed and it is passed through as given.

Raw payloads are cached in sqlite (own tables, created lazily) with source +
ingested_at and parsed on read; fixtures mode never touches the network.
"""

import json
import threading
import time
from datetime import date, timedelta

from .. import config, fixtures, store
from ..net import SourceError, now_iso
from .brapi_fii import _day, _num, parse_dividends
from .brapi_pro import TOKEN_MISSING, TokenMissing, _get

SOURCE = "brapi Pro (fundos)"
TTL = 12 * 3600
LIST_TTL = 24 * 3600
LIST_PAGE = 1000
LIST_MAX_PAGES = 8
NAV_DAYS = 400

# assetType -> (pt, en). FII has its own module; FIF / ETF / other are outside this panel.
TYPES = {"fiinfra": ("FI-Infra", "FI-Infra (infrastructure)"), "fiagro": ("FIAGRO", "FIAGRO (agribusiness)"),
         "fidc": ("FIDC", "FIDC (receivables)"), "fip": ("FIP", "FIP (private equity)")}

SCHEMA = """
CREATE TABLE IF NOT EXISTS brapi_fund_list (
  k TEXT PRIMARY KEY, payload_json TEXT NOT NULL, fetched_epoch REAL NOT NULL,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS brapi_fund_data (
  symbol TEXT NOT NULL, kind TEXT NOT NULL,
  payload_json TEXT NOT NULL, fetched_epoch REAL NOT NULL,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL,
  PRIMARY KEY (symbol, kind)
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


def _pct(v):
    """Percent points -> fraction (1.04 -> 0.0104); None stays None."""
    x = _num(v)
    return x / 100 if x is not None else None


# ------------------------------------------------------------------ parsers

def parse_fees(f: dict | None) -> dict | None:
    if not f:
        return None
    return {"total": _pct(f.get("totalFeePercent")), "admin": _pct(f.get("adminFeePercent")),
            "management": _pct(f.get("managementFeePercent")), "custody_max": _pct(f.get("custodyMaxFeePercent")),
            "performance": f.get("performanceFee"), "conditions": f.get("conditions"),
            "effective": _day(f.get("effectiveDate"))}


def parse_fund(x: dict) -> dict:
    """/funds/list item -> registry row (fees as fractions)."""
    fees = parse_fees(x.get("fees"))
    return {"symbol": (x.get("symbol") or "").upper() or None, "cnpj": x.get("cnpj"),
            "cnpj_fmt": x.get("formattedCnpj"), "name": x.get("name"), "legal_name": x.get("legalName"),
            "asset_type": x.get("assetType"), "cvm_class_type": x.get("cvmClassType"),
            "cvm_class": x.get("cvmClassification"), "anbima_class": x.get("anbimaClassification"),
            "b3_class": x.get("b3Classification"), "isin": x.get("isin"),
            "administrator": x.get("administratorName"), "administrator_cnpj": x.get("administratorCnpj"),
            "manager": x.get("managerName"), "manager_cnpj": x.get("managerCnpj"), "status": x.get("status"),
            "price": _num(x.get("price")), "price_date": _day(x.get("priceDate")),
            "nav_per_share": _num(x.get("navPerShare")), "p_vp": _num(x.get("priceToNav")),
            "equity": _num(x.get("equity")), "total_assets": _num(x.get("totalAssets")),
            "investors": _num(x.get("totalInvestors")), "fees": fees, "fee_total": (fees or {}).get("total"),
            "updated_at": x.get("updatedAt")}


def parse_indicators(x: dict | None) -> dict | None:
    if not x:
        return None
    return {"symbol": (x.get("symbol") or "").upper(), "cnpj": x.get("cnpj"), "name": x.get("name"),
            "asset_type": x.get("assetType"), "as_of": _day(x.get("asOfDate")),
            "price": _num(x.get("price")), "price_date": _day(x.get("priceDate")),
            "nav_per_share": _num(x.get("navPerShare")), "p_vp": _num(x.get("priceToNav")),
            "equity": _num(x.get("equity")), "total_assets": _num(x.get("totalAssets")),
            "investors": _num(x.get("totalInvestors")), "shares": _num(x.get("sharesOutstanding")),
            "applications": _num(x.get("dailyApplications")), "redemptions": _num(x.get("dailyRedemptions")),
            "monthly_return": _pct(x.get("monthlyReturn")),
            "monthly_patrimonial_return": _pct(x.get("patrimonialMonthlyReturn")),
            "monthly_yield": _pct(x.get("dividendYieldMonthly"))}


def parse_nav_history(items: list) -> list[dict]:
    """NAV/cota points, oldest first (FIDC: one series per class/series)."""
    rows = [{"date": _day(h.get("date")), "class_or_series": h.get("classOrSeries"),
             "nav_per_share": _num(h.get("navPerShare")), "equity": _num(h.get("equity")),
             "total_assets": _num(h.get("totalAssets")), "investors": _num(h.get("totalInvestors")),
             "applications": _num(h.get("dailyApplications")), "redemptions": _num(h.get("dailyRedemptions")),
             "monthly_return_raw": _num(h.get("monthlyReturn"))}
            for h in items or [] if isinstance(h, dict)]
    return sorted((r for r in rows if r["date"]), key=lambda r: (r["date"], r["class_or_series"] or ""))


def parse_fiagro_reports(items: list) -> list[dict]:
    rows = [{"reference_date": _day(r.get("referenceDate")), "version": r.get("version"), "market": r.get("market"),
             "manager": r.get("managerName"), "administrator": r.get("administratorName"),
             "total_assets": _num(r.get("totalAssets")), "equity": _num(r.get("netEquity")),
             "shares": _num(r.get("sharesOutstanding")), "nav_per_share": _num(r.get("navPerShare")),
             "investors": _num(r.get("totalInvestors")), "monthly_return": _pct(r.get("monthlyReturn")),
             "monthly_patrimonial_return": _pct(r.get("patrimonialMonthlyReturn")),
             "monthly_yield": _pct(r.get("dividendYieldMonthly")),
             "amortization_rate": _pct(r.get("amortizationRateMonthly")),
             "liquidity_needs": _num(r.get("liquidityNeeds")), "income_to_distribute": _num(r.get("incomeToDistribute")),
             "total_liabilities": _num(r.get("totalLiabilities")),
             "admin_fee_expense": _pct(r.get("adminFeeExpensePercent")),
             "management_fee_expense": _pct(r.get("managementFeeExpensePercent")),
             "distribution_fee_expense": _pct(r.get("distributionFeeExpensePercent"))}
            for r in items or [] if isinstance(r, dict)]
    return sorted((r for r in rows if r["reference_date"]), key=lambda r: r["reference_date"], reverse=True)


def _kv_list(d: dict | None, pct_suffix: str = "Percent") -> list[dict]:
    """{key: number} -> [{key, value}] (keys ending in `pct_suffix` divided by 100)."""
    out = []
    for k, v in (d or {}).items():
        if isinstance(v, (dict, list)):
            continue
        out.append({"key": k, "value": _pct(v) if k.endswith(pct_suffix) else (_num(v) if not isinstance(v, str) else v)})
    return out


def parse_fiagro_portfolio(x: dict | None) -> dict | None:
    if not x:
        return None
    alloc = [{"asset_class": k, "value": _num(v)} for k, v in (x.get("allocations") or {}).items()]
    return {"reference_date": _day(x.get("referenceDate")), "summary": _kv_list(x.get("summary")),
            "allocations": alloc, "investors": _kv_list(x.get("investors")),
            "liabilities": _kv_list(x.get("liabilities"))}


def parse_fidc_reports(items: list) -> list[dict]:
    rows = [{"reference_date": _day(r.get("referenceDate")), "administrator": r.get("administratorName"),
             "class": r.get("class"), "condominium": r.get("condominiumType"), "assets": _num(r.get("assets")),
             "portfolio_value": _num(r.get("portfolioValue")), "equity": _num(r.get("netEquity")),
             "average_equity": _num(r.get("averageNetEquity")), "liabilities": _num(r.get("liabilities"))}
            for r in items or [] if isinstance(r, dict)]
    return sorted((r for r in rows if r["reference_date"]), key=lambda r: r["reference_date"], reverse=True)


# Leaves brapi reports in percent points without the "Percent" suffix (FIDC quotaClasses[].monthlyReturn).
PCT_POINT_KEYS = {"monthlyReturn"}


def flatten(obj, prefix: str = "", out: list | None = None, limit: int = 400) -> list[dict]:
    """Nested dict/list -> [{path, value}] scalar leaves (for the documented free-form sections).

    Percent leaves (key ending in "Percent", or in PCT_POINT_KEYS) come in points (100 = 100%) and
    are converted to fractions, like every other percentage this module returns."""
    out = [] if out is None else out
    if len(out) >= limit:
        return out
    if isinstance(obj, dict):
        for k, v in obj.items():
            flatten(v, f"{prefix}.{k}" if prefix else str(k), out, limit)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            flatten(v, f"{prefix}[{i}]", out, limit)
    elif len(out) < limit:
        key = prefix.rsplit(".", 1)[-1].split("]")[-1]
        pct = isinstance(obj, (int, float)) and not isinstance(obj, bool) and (key.endswith("Percent") or key in PCT_POINT_KEYS)
        out.append({"path": prefix, "value": _pct(obj) if pct else obj})
    return out


FIDC_SECTIONS = ("sectors", "maturityBuckets", "delinquencyBuckets", "riskBuckets", "quotaClasses", "investors",
                 "cedentes")


def parse_fidc_portfolio(x: dict | None) -> dict | None:
    if not x:
        return None
    return {"reference_date": _day(x.get("referenceDate")),
            "sections": {k: flatten(x.get(k)) for k in FIDC_SECTIONS if x.get(k) not in (None, {}, [])}}


FIP_INVESTOR_TYPES = ("individuals", "investmentFunds", "realEstateFunds", "openPensionFunds", "closedPensionFunds",
                      "publicPensionFunds", "commercialBanks", "nonResidents", "otherInvestors", "insuranceCompanies",
                      "fundDistributors", "capitalizationAndLeasingCompanies", "financialCompanies",
                      "nonFinancialCompanies", "brokersAndDistributors")


def parse_fip_reports(items: list) -> list[dict]:
    """FIP quarterly / four-monthly reports. subscribedQuotaPercent is in percent points -> fraction."""
    rows = []
    for r in items or []:
        if not isinstance(r, dict):
            continue
        cap, quo, qc = r.get("capital") or {}, r.get("quotas") or {}, r.get("quotaClass") or {}
        comp = r.get("investorComposition") or {}
        by = comp.get("byType") or {}
        rows.append({
            "reference_date": _day(r.get("referenceDate")), "report_type": r.get("reportType"),
            "equity": _num(r.get("netEquity")), "audience": r.get("targetAudience"),
            "investment_entity": r.get("isInvestmentEntity"), "in_other_fips": _num(r.get("investedInOtherFips")),
            "committed": _num(cap.get("committed")), "subscribed": _num(cap.get("subscribed")),
            "paid_in": _num(cap.get("paidIn")), "quotas_subscribed": _num(quo.get("subscribed")),
            "quotas_paid_in": _num(quo.get("paidIn")), "class_name": qc.get("name"), "fund_type": qc.get("fundType"),
            "quota_value": _num(qc.get("quotaValue")), "class_investors": _num(qc.get("investors")),
            "investors": _num(comp.get("totalInvestors")),
            "by_type": [{"type": k, "investors": _num((by.get(k) or {}).get("investors")),
                         "share": _pct((by.get(k) or {}).get("subscribedQuotaPercent"))}
                        for k in FIP_INVESTOR_TYPES if by.get(k)]})
    return sorted((r for r in rows if r["reference_date"]), key=lambda r: r["reference_date"], reverse=True)


CDA_GROUPS = ("publicBonds", "fundHoldings", "creditAssets", "listedSecurities", "receivables", "payables")


def parse_cda_portfolio(x: dict | None) -> dict | None:
    """/funds/portfolio (CVM CDA, FI/FIF) -> positions per group with market value."""
    if not x:
        return None
    groups = {}
    for g in CDA_GROUPS:
        groups[g] = [{"bucket": p.get("bucket"), "asset_type": p.get("assetType"), "asset_name": p.get("assetName"),
                      "issuer": p.get("issuerName"), "isin": p.get("isin"), "quantity": _num(p.get("quantity")),
                      "market_value": _num(p.get("marketValue")), "cost_value": _num(p.get("costValue")),
                      "maturity": _day(p.get("maturityDate")), "confidential": p.get("confidential")}
                     for p in x.get(g) or [] if isinstance(p, dict)]
    return {"reference_date": _day(x.get("referenceDate")), "summary": flatten(x.get("summary")),
            "groups": groups, "confidential": flatten(x.get("confidentialSummary"))}


PROFILE_SECTIONS = ("investorBreakdown", "risk", "liquidity", "concentration", "privateCredit")


def parse_profile(x: dict | None) -> dict | None:
    if not x:
        return None
    return {"reference_date": _day(x.get("referenceDate")),
            "sections": {k: flatten(x.get(k)) for k in PROFILE_SECTIONS if x.get(k) not in (None, {}, [])}}


# ------------------------------------------------------------------ cache + fetch

def _cached(symbol: str, kind: str, path: str, params: dict, pick, ttl: float, force: bool) -> dict:
    """Same contract as brapi_fii._cached, on this module's table."""
    row = _db().execute("SELECT * FROM brapi_fund_data WHERE symbol=? AND kind=?", (symbol, kind)).fetchone()
    if row and not force and _now() - row["fetched_epoch"] < ttl:
        return {"raw": json.loads(row["payload_json"]), "source": row["source"],
                "ingested_at": row["ingested_at"], "stale": False}
    try:
        if config.MODE == "fixtures":
            raise SourceError(SOURCE, "offline (fixtures mode)")
        if not config.BRAPI_TOKEN:
            raise TokenMissing(TOKEN_MISSING)
        try:
            raw = pick(_get(path, params, SOURCE))
        except SourceError as e:
            if e.status not in (400, 404):  # brapi: unknown / wrong-type ticker
                raise
            raw = None
    except (SourceError, TokenMissing):
        if row:
            return {"raw": json.loads(row["payload_json"]), "source": row["source"],
                    "ingested_at": row["ingested_at"], "stale": True}
        raise
    ingested = now_iso()
    conn = _db()
    conn.execute("INSERT OR REPLACE INTO brapi_fund_data VALUES (?,?,?,?,?,?)",
                 (symbol, kind, json.dumps(raw), _now(), SOURCE, ingested))
    conn.commit()
    return {"raw": raw, "source": SOURCE, "ingested_at": ingested, "stale": False}


def _one(symbol: str, key: str):
    def pick(payload):
        return next((x for x in payload.get(key) or [] if (x.get("symbol") or "").upper() == symbol), None)
    return pick


def _all(symbol: str, key: str):
    def pick(payload):
        return [x for x in payload.get(key) or [] if (x.get("symbol") or "").upper() == symbol]
    return pick


def _since(days: int, today: date | None) -> str:
    return ((today or date.today()) - timedelta(days=days)).isoformat()


def registry(symbol: str, force: bool = False) -> dict:
    """Catalogue entry (type, classifications, administrator, manager, fees). LookupError if unknown."""
    symbol = symbol.upper()
    c = _cached(symbol, "registry", "v2/funds/list", {"symbols": symbol}, _one(symbol, "funds"), LIST_TTL, force)
    if not c["raw"]:
        raise LookupError(f"{symbol}: fundo não encontrado no catálogo da brapi / {symbol}: fund not found in the brapi catalog")
    return {**c, "data": parse_fund(c["raw"])}


def indicators(symbol: str, force: bool = False) -> dict:
    symbol = symbol.upper()
    c = _cached(symbol, "indicators", "v2/funds/indicators", {"symbols": symbol}, _one(symbol, "funds"), TTL, force)
    return {**c, "data": parse_indicators(c["raw"])}


def dividends(symbol: str, force: bool = False, today: date | None = None, years: int = 3) -> dict:
    symbol = symbol.upper()
    c = _cached(symbol, "dividends", "v2/funds/dividends",
                {"symbols": symbol, "startDate": _since(365 * years + 31, today), "limit": 200},
                _all(symbol, "dividends"), TTL, force)
    return {**c, "rows": parse_dividends(c["raw"])}


def nav_history(symbol: str, force: bool = False, today: date | None = None) -> dict:
    symbol = symbol.upper()
    c = _cached(symbol, "nav_history", "v2/funds/nav/history",
                {"symbols": symbol, "startDate": _since(NAV_DAYS, today), "limit": 600, "sortOrder": "asc"},
                _all(symbol, "history"), TTL, force)
    return {**c, "rows": parse_nav_history(c["raw"])}


def fiagro_reports(symbol: str, force: bool = False, today: date | None = None) -> dict:
    symbol = symbol.upper()
    c = _cached(symbol, "fiagro_reports", "v2/funds/fiagro/reports",
                {"symbols": symbol, "startDate": _since(400, today), "limit": 24}, _all(symbol, "reports"), TTL, force)
    return {**c, "rows": parse_fiagro_reports(c["raw"])}


def fiagro_portfolio(symbol: str, force: bool = False) -> dict:
    symbol = symbol.upper()
    c = _cached(symbol, "fiagro_portfolio", "v2/funds/fiagro/portfolio", {"symbols": symbol},
                _one(symbol, "funds"), TTL, force)
    return {**c, "data": parse_fiagro_portfolio(c["raw"])}


def fidc_reports(symbol: str, force: bool = False, today: date | None = None) -> dict:
    symbol = symbol.upper()
    c = _cached(symbol, "fidc_reports", "v2/funds/fidc/reports",
                {"symbols": symbol, "startDate": _since(400, today), "limit": 50}, _all(symbol, "reports"), TTL, force)
    return {**c, "rows": parse_fidc_reports(c["raw"])}


def fidc_portfolio(symbol: str, force: bool = False) -> dict:
    symbol = symbol.upper()
    c = _cached(symbol, "fidc_portfolio", "v2/funds/fidc/portfolio", {"symbols": symbol},
                _one(symbol, "funds"), TTL, force)
    return {**c, "data": parse_fidc_portfolio(c["raw"])}


def fip_reports(symbol: str, force: bool = False, today: date | None = None) -> dict:
    symbol = symbol.upper()
    c = _cached(symbol, "fip_reports", "v2/funds/fip/reports",
                {"symbols": symbol, "startDate": _since(800, today), "limit": 20}, _all(symbol, "reports"), TTL, force)
    return {**c, "rows": parse_fip_reports(c["raw"])}


def cda_portfolio(symbol: str, force: bool = False) -> dict:
    symbol = symbol.upper()
    c = _cached(symbol, "cda_portfolio", "v2/funds/portfolio", {"symbols": symbol}, _one(symbol, "funds"), TTL, force)
    return {**c, "data": parse_cda_portfolio(c["raw"])}


def profile(symbol: str, force: bool = False) -> dict:
    symbol = symbol.upper()
    c = _cached(symbol, "profile", "v2/funds/profile", {"symbols": symbol}, _one(symbol, "profiles"), TTL, force)
    return {**c, "data": parse_profile(c["raw"])}


def fund_list(asset_type: str, force: bool = False) -> dict:
    """Whole catalogue of one type (paginated, cached 24 h; lean fields)."""
    if asset_type not in TYPES:
        raise ValueError(f"tipo deve ser um de {', '.join(TYPES)} / type must be one of {', '.join(TYPES)}")
    row = _db().execute("SELECT * FROM brapi_fund_list WHERE k=?", (asset_type,)).fetchone()
    if row and not force and _now() - row["fetched_epoch"] < LIST_TTL:
        return {"funds": [parse_fund(x) for x in json.loads(row["payload_json"])], "source": row["source"],
                "ingested_at": row["ingested_at"], "stale": False, "truncated": False}
    truncated = False
    try:
        if config.MODE == "fixtures":
            raise SourceError(SOURCE, "offline (fixtures mode)")
        if not config.BRAPI_TOKEN:
            raise TokenMissing(TOKEN_MISSING)
        raw = []
        for page in range(1, LIST_MAX_PAGES + 1):
            p = _get("v2/funds/list", {"assetType": asset_type, "limit": LIST_PAGE, "page": page,
                                       "sortBy": "symbol", "sortOrder": "asc"}, SOURCE)
            raw += p.get("funds") or []
            more = (p.get("pagination") or {}).get("hasNextPage")
            if not more:
                break
            truncated = page == LIST_MAX_PAGES
    except (SourceError, TokenMissing):
        if row:
            return {"funds": [parse_fund(x) for x in json.loads(row["payload_json"])], "source": row["source"],
                    "ingested_at": row["ingested_at"], "stale": True, "truncated": False}
        raise
    keep = ("symbol", "cnpj", "name", "assetType", "cvmClassification", "anbimaClassification", "administratorName",
            "managerName", "status", "price", "priceDate", "navPerShare", "priceToNav", "equity", "totalAssets",
            "totalInvestors", "fees")
    raw = [{k: x.get(k) for k in keep} for x in raw]
    ingested = now_iso()
    conn = _db()
    conn.execute("INSERT OR REPLACE INTO brapi_fund_list VALUES (?,?,?,?,?)",
                 (asset_type, json.dumps(raw), _now(), SOURCE, ingested))
    conn.commit()
    return {"funds": [parse_fund(x) for x in raw], "source": SOURCE, "ingested_at": ingested, "stale": False,
            "truncated": truncated}


# ------------------------------------------------------------------ fixtures (FICTIONAL)

# symbol, type, name, price, NAV/cota, cotistas, monthly distribution (R$/cota), total fee (percent points)
_FIX = [
    ("DEMI11", "fiinfra", "Demonstração Infra FIC FI-Infra (fictício)", 92.0, 101.5, 40_000, 0.80, 0.9),
    ("DEMG11", "fiagro", "Demonstração Agro FIAGRO (fictício)", 8.1, 9.6, 55_000, 0.11, 1.0),
    ("DEMD11", "fidc", "Demonstração Recebíveis FIDC (fictício)", 101.0, 100.2, 3_000, 1.05, 1.2),
    ("DEMQ11", "fip", "Demonstração Participações FIP (fictício)", 45.0, 60.0, 1_200, None, 2.0),
    ("DEMH11", "fiinfra", "Hélio Energia FI-Infra (fictício)", 110.0, 104.0, 12_000, 1.0, None),
]


def _fix(symbol: str):
    row = next((r for r in _FIX if r[0] == symbol.upper()), None)
    if not row:
        raise LookupError(f"modo fixtures: FUND disponível só para {', '.join(r[0] for r in _FIX)} / fixtures mode: FUND available only for {', '.join(r[0] for r in _FIX)}")
    return row


def _fix_raw(row) -> dict:
    sym, typ, name, px, nav, inv, _, fee = row
    return {"symbol": sym, "cnpj": "00000000000191", "formattedCnpj": "00.000.000/0001-91", "name": name,
            "legalName": name, "assetType": typ, "cvmClassification": "Renda Fixa" if typ != "fip" else "FIP",
            "anbimaClassification": None, "isin": f"BR{sym[:4]}CTF000", "administratorName": "Administradora Exemplo (fictícia)",
            "managerName": "Gestora Exemplo (fictícia)", "status": "Em Funcionamento Normal", "price": px,
            "priceDate": date.today().isoformat(), "navPerShare": nav, "priceToNav": round(px / nav, 6),
            "equity": nav * 2_000_000, "totalAssets": nav * 2_050_000, "totalInvestors": inv,
            "fees": {"totalFeePercent": fee, "adminFeePercent": fee and fee / 2} if fee is not None else None}


def fixture_list(asset_type: str) -> list[dict]:
    return [parse_fund(_fix_raw(r)) for r in _FIX if r[1] == asset_type]


def fixture_registry(symbol: str) -> dict:
    return parse_fund(_fix_raw(_fix(symbol)))


def fixture_indicators(symbol: str) -> dict:
    sym, typ, name, px, nav, inv, mrate, _ = _fix(symbol)
    return parse_indicators({"symbol": sym, "name": name, "assetType": typ, "asOfDate": date.today().isoformat(),
                             "price": px, "navPerShare": nav, "priceToNav": round(px / nav, 6),
                             "equity": nav * 2_000_000, "totalAssets": nav * 2_050_000, "totalInvestors": inv,
                             "sharesOutstanding": 2_000_000, "monthlyReturn": 0.9,
                             "dividendYieldMonthly": round(mrate / px * 100, 4) if mrate else None})


def fixture_dividends(symbol: str, today: date | None = None) -> list[dict]:
    sym, *_, mrate, _ = _fix(symbol)
    if not mrate:
        return []
    today = today or date.today()
    out = []
    for k in range(1, 19):
        y, m = today.year, today.month - k
        while m < 1:
            y, m = y - 1, m + 12
        last = date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)
        out.append({"symbol": sym, "lastDatePrior": last.isoformat(), "paymentDate": (last + timedelta(days=15)).isoformat(),
                    "declaredDate": last.isoformat(), "rate": round(mrate * (1 + 0.03 * (k % 3 - 1)), 4),
                    "label": "RENDIMENTO"})
    return parse_dividends(out)


def fixture_nav_history(symbol: str) -> list[dict]:
    sym, _, _, _, nav, inv, _, _ = _fix(symbol)
    end = date.today()
    rows, d, i = [], end - timedelta(days=NAV_DAYS), 0
    while d <= end:
        if d.weekday() < 5:
            rows.append({"date": d.isoformat(), "navPerShare": round(nav * (1 - 0.06 + 0.06 * i / 280), 4),
                         "equity": nav * 2_000_000, "totalInvestors": inv})
            i += 1
        d += timedelta(days=1)
    return parse_nav_history(rows)


def fixture_extras(symbol: str) -> dict:
    """Type-specific sections in the documented shapes, run through the same parsers."""
    sym, typ, name, px, nav, inv, mrate, fee = _fix(symbol)
    ref = (date.today().replace(day=1) - timedelta(days=1)).replace(day=1).isoformat()
    if typ == "fiagro":
        return {"fiagro_reports": parse_fiagro_reports([
                    {"referenceDate": ref, "version": 1, "netEquity": nav * 2e6, "totalAssets": nav * 2.05e6,
                     "navPerShare": nav, "totalInvestors": inv, "monthlyReturn": 1.1, "dividendYieldMonthly": 1.2,
                     "incomeToDistribute": 210_000, "adminFeeExpensePercent": 0.08}]),
                "fiagro_portfolio": parse_fiagro_portfolio(
                    {"referenceDate": ref, "summary": {"netEquity": nav * 2e6, "adminFeeExpensePercent": 0.08},
                     "allocations": {"cra": 12e6, "fidc": 3e6, "fiagro": 2e6, "cri": 0},
                     "investors": {"total": inv, "individuals": inv - 20}, "liabilities": {"incomeToDistribute": 210_000}})}
    if typ == "fidc":
        return {"fidc_reports": parse_fidc_reports([
                    {"referenceDate": ref, "class": "Sênior", "condominiumType": "Fechado", "assets": 2.1e8,
                     "portfolioValue": 1.9e8, "netEquity": 2.0e8, "averageNetEquity": 1.95e8, "liabilities": 1e7}]),
                "fidc_portfolio": parse_fidc_portfolio(
                    {"referenceDate": ref, "sectors": {"comercial": 0.6, "industrial": 0.4},
                     "delinquencyBuckets": {"ate30": 0.01, "acima90": 0.004}})}
    if typ == "fip":
        return {"fip_reports": parse_fip_reports([
                    {"referenceDate": ref, "reportType": "trimestral", "netEquity": 7.2e7, "targetAudience": "Geral",
                     "capital": {"committed": 1e8, "subscribed": 1e8, "paidIn": 8e7},
                     "quotaClass": {"name": "Única", "quotaValue": nav, "investors": inv},
                     "investorComposition": {"totalInvestors": inv, "byType": {
                         "individuals": {"investors": inv - 5, "subscribedQuotaPercent": 92.5},
                         "investmentFunds": {"investors": 5, "subscribedQuotaPercent": 7.5}}}}])}
    return {"cda_portfolio": parse_cda_portfolio(
                {"referenceDate": ref, "summary": {"totalMarketValue": nav * 2e6},
                 "creditAssets": [{"bucket": "debentures", "assetType": "Debênture incentivada", "assetName": "DEB EXEMPLO (fictícia)",
                                   "issuerName": "Energia Exemplo S.A. (fictícia)", "marketValue": nav * 1.5e6,
                                   "maturityDate": f"{date.today().year + 6}-05-15"}],
                 "fundHoldings": [{"bucket": "fundos", "assetType": "Cotas de FI-Infra", "assetName": "MASTER INFRA (fictício)",
                                   "marketValue": nav * 0.4e6}]}),
            "profile": parse_profile({"referenceDate": ref, "investorBreakdown": {"individuals": 0.97},
                                      "liquidity": {"lowLiquidityShare": 0.35}})}
