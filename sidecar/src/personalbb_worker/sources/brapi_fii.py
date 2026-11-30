"""brapi Pro FIIs (fundos imobiliários): every /api/v2/fii endpoint.

Endpoints, checked against brapi's OpenAPI spec (brapi.dev/swagger/latest.json)
and live responses for HGLG11, KNRI11 and MXRF11:

  GET /api/v2/fii/list         every FII (one page with limit=1000: ~480 funds)
      with name, CNPJ, segmentoAtuacao, segmentType (papel/tijolo/hibrido/fof),
      mandate, tipoGestao, administrator, price, navPerShare, priceToNav,
      dividendYield12m, totalInvestors. Paginated (`pagination.hasNextPage`).
  GET /api/v2/fii/indicators   latest monthly indicators per fund (asOfDate):
      the list fields plus dividendYield1m, monthlyReturn, sharesOutstanding,
      equity (patrimônio líquido), totalAssets, administrator contacts.
  GET /api/v2/fii/dividends    events with label RENDIMENTO | AMORTIZAÇÃO, rate
      (R$/cota), lastDatePrior (data-com), paymentDate, approvedOn, relatedTo,
      isinCode, remarks, verified. startDate/endDate filter paymentDate; the
      default window is only 12 months, so we ask for DIV_YEARS.
  GET /api/v2/fii/properties   latest quarterly CVM report: summary.vacancyRate
      (area-weighted), per property area, vacancy, delinquency, revenueShare.

  GET /api/v2/fii/historical   daily OHLCV + adjustedClose; `date` is a UNIX
      timestamp (03:00Z = local midnight); default window 12 months.
  GET /api/v2/fii/indicators/history  one point per month (referenceDate):
      price, navPerShare, priceToNav, dividendYield12m/1m, monthlyReturn,
      totalInvestors, sharesOutstanding, equity, totalAssets (since 2016-09).
  GET /api/v2/fii/portfolio    latest quarterly portfolio: summary (totals per
      list), allocations [{assetClass, count, value}] (value is null for
      real_estate: the report does not price the buildings), properties (the
      same building list as /fii/properties), financialAssets (CRI, shares of
      SPEs…), fundHoldings (other FIIs), lands, rights.
  GET /api/v2/fii/portfolio/history, /fii/properties/history  quarterly
      summary (+ allocations) series, latest report version per quarter.
  GET /api/v2/fii/reports      monthly CVM informe: equity, NAV, admin fee,
      monthly return / yield, investors and the asset/liability breakdown
      (cash, bonds, real estate, CRI, LCI, FII holdings, receivables,
      distributions and fees payable, total liabilities). No document link.
  GET /api/v2/fii/financials   audited DFIN filings: year, referenceDate,
      documentType and `fields` (Data_Entrega, Link_Download on fnet,
      Parecer_Auditor, Versao…). Document metadata only: no statement lines.
  GET /api/v2/fii/annual-reports  annual CVM informe: year, includeSections
      and a flat `fields` dict (free-form CVM columns, e.g. a lawsuit row).

All ratios are fractions (0.0896 = 8.96%). Fields brapi leaves null stay null.
brapi does not expose the gestor (manager) separately from the administrator
on FII endpoints (the /api/v2/funds catalogue does: see brapi_funds.py).

Raw payloads are cached in sqlite (own tables, created lazily) with source +
ingested_at and parsed on read. The token travels via brapi_pro._get and is
never logged; fixtures mode never touches the network (see fixture_*).
"""

import json
import math
import threading
import time
import zipfile
from datetime import date, datetime, timedelta, timezone

from .. import config, fixtures, store
from ..net import SourceError, cached_file, now_iso
from . import cvm_funds
from .brapi_pro import TOKEN_MISSING, TokenMissing, _get

SOURCE = "brapi Pro (FII)"
TTL = 12 * 3600          # indicators are monthly; dividends are announced a few times a month
PROPS_TTL = 24 * 3600    # quarterly CVM report
LIST_PAGE = 1000         # documented: "Não há limite máximo"
LIST_MAX_PAGES = 5
DIV_YEARS = 3
HIST_YEARS = 5           # indicator / property / portfolio history window
PRICE_TTL = 6 * 3600
DOC_TTL = 24 * 3600      # annual reports and audited statements

SCHEMA = """
CREATE TABLE IF NOT EXISTS brapi_fii_list (
  k TEXT PRIMARY KEY, payload_json TEXT NOT NULL, fetched_epoch REAL NOT NULL,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS brapi_fii_data (
  symbol TEXT NOT NULL, kind TEXT NOT NULL,          -- indicators | dividends | properties | historical | …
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


def _num(v):
    """Float or None (brapi uses null; a missing value is never 0)."""
    if v is None or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _day(s) -> str | None:
    """'2026-09-30T03:00:00.000Z' / '2026-09-01 00:00:00+00' -> '2026-09-30'.

    brapi stamps FII dates at 03:00Z (midnight in Brasília), so the UTC date is the local one.
    """
    return str(s)[:10] if s else None


# ------------------------------------------------------------------ parsers

def parse_fund(x: dict) -> dict:
    """One /fii/list or /fii/indicators item -> flat row (indicator fields are None on list items)."""
    return {
        "symbol": (x.get("symbol") or "").upper(), "name": x.get("name"), "cnpj": x.get("cnpj"),
        "segment": x.get("segmentoAtuacao"), "segment_type": x.get("segmentType"),
        "mandate": x.get("mandate"), "management": x.get("tipoGestao"),
        "administrator": x.get("administratorName"), "administrator_cnpj": x.get("administratorCnpj"),
        "as_of": _day(x.get("asOfDate")),
        "price": _num(x.get("price")), "nav_per_share": _num(x.get("navPerShare")),
        "p_vp": _num(x.get("priceToNav")), "dy_12m": _num(x.get("dividendYield12m")),
        "dy_1m": _num(x.get("dividendYield1m")), "monthly_return": _num(x.get("monthlyReturn")),
        "investors": _num(x.get("totalInvestors")), "shares": _num(x.get("sharesOutstanding")),
        "equity": _num(x.get("equity")), "total_assets": _num(x.get("totalAssets")),
    }


def parse_admin(x: dict) -> dict:
    """Administrator contact block of an /fii/indicators item (all fields may be null)."""
    street = ", ".join(p for p in (x.get("administratorAddress"), x.get("administratorAddressNumber"),
                                   x.get("administratorAddressComplement")) if p)
    return {"name": x.get("administratorName"), "cnpj": x.get("administratorCnpj"), "address": street or None,
            "district": x.get("administratorDistrict"), "city": x.get("administratorCity"),
            "state": x.get("administratorState"), "zip": x.get("administratorZipCode"),
            "phone": x.get("administratorPhone1"), "website": x.get("administratorWebsite"),
            "email": x.get("administratorEmail")}


def parse_dividends(items: list) -> list[dict]:
    """/fii/dividends events, newest data-com first. label: RENDIMENTO | AMORTIZAÇÃO."""
    out = [{"ex_date": _day(d.get("lastDatePrior")), "pay_date": _day(d.get("paymentDate")),
            "approved": _day(d.get("approvedOn") or d.get("declaredDate")), "label": (d.get("label") or "").upper() or None,
            "rate": _num(d.get("rate")), "related": d.get("relatedTo"), "isin": d.get("isinCode"),
            "remarks": d.get("remarks") or None, "verified": d.get("verified")}
           for d in items or [] if isinstance(d, dict)]
    out.sort(key=lambda d: (d["ex_date"] or d["pay_date"] or ""), reverse=True)
    return out


def _property(p: dict) -> dict:
    """One building of a quarterly CVM report (/fii/properties or /fii/portfolio `properties`).

    Rates and shares are fractions. leasedRate / soldRate and the construction fields only come
    for the classes they apply to (for sale, under construction); brapi documents no unit for
    constructionCost*, so they pass through as given.
    """
    return {"name": p.get("name"), "identifier": p.get("identifier"), "address": p.get("address"),
            "class": p.get("propertyClass"), "area": _num(p.get("area")), "units": _num(p.get("unitCount")),
            "vacancy_rate": _num(p.get("vacancyRate")), "delinquency_rate": _num(p.get("delinquencyRate")),
            "revenue_share": _num(p.get("revenueShare")), "leased_rate": _num(p.get("leasedRate")),
            "sold_rate": _num(p.get("soldRate")),
            "construction_progress": _num(p.get("constructionProgressActual")),
            "construction_progress_expected": _num(p.get("constructionProgressExpected")),
            "construction_cost": _num(p.get("constructionCostActual")),
            "construction_cost_expected": _num(p.get("constructionCostExpected")),
            "invested_share": _num(p.get("investedShare")), "confidential": p.get("confidential")}


def parse_properties(x: dict | None) -> dict | None:
    """/fii/properties item -> summary + properties (vacancy etc. are fractions)."""
    if not x:
        return None
    s = x.get("summary") or {}
    props = [_property(p) for p in x.get("properties") or [] if isinstance(p, dict)]
    return {"reference_date": _day(x.get("referenceDate")), "version": x.get("version"),
            "count": _num(s.get("count")), "total_area": _num(s.get("totalArea")),
            "vacancy_rate": _num(s.get("vacancyRate")), "avg_vacancy_rate": _num(s.get("averageVacancyRate")),
            "with_vacancy": _num(s.get("propertiesWithVacancy")), "properties": props}


def _ts_day(v) -> str | None:
    """UNIX seconds (brapi bars, stamped 03:00Z = local midnight) -> 'YYYY-MM-DD' (UTC date)."""
    x = _num(v)
    return time.strftime("%Y-%m-%d", time.gmtime(x)) if x is not None else None


def parse_historical(x: dict | None) -> list[dict]:
    """/fii/historical item -> daily bars, oldest first (adjustedClose includes distributions)."""
    bars = [{"date": _ts_day(b.get("date")), "open": _num(b.get("open")), "high": _num(b.get("high")),
             "low": _num(b.get("low")), "close": _num(b.get("close")), "volume": _num(b.get("volume")),
             "adj_close": _num(b.get("adjustedClose"))}
            for b in (x or {}).get("historicalDataPrice") or [] if isinstance(b, dict)]
    return sorted((b for b in bars if b["date"]), key=lambda b: b["date"])


def parse_indicators_history(items: list) -> list[dict]:
    """/fii/indicators/history -> one row per month, oldest first."""
    out = [{"date": _day(h.get("referenceDate")), "price": _num(h.get("price")),
            "nav_per_share": _num(h.get("navPerShare")), "p_vp": _num(h.get("priceToNav")),
            "dy_12m": _num(h.get("dividendYield12m")), "dy_1m": _num(h.get("dividendYield1m")),
            "monthly_return": _num(h.get("monthlyReturn")), "investors": _num(h.get("totalInvestors")),
            "shares": _num(h.get("sharesOutstanding")), "equity": _num(h.get("equity")),
            "total_assets": _num(h.get("totalAssets"))}
           for h in items or [] if isinstance(h, dict)]
    return sorted((r for r in out if r["date"]), key=lambda r: r["date"])


def _alloc(items) -> list[dict]:
    return [{"asset_class": a.get("assetClass"), "count": _num(a.get("count")), "value": _num(a.get("value"))}
            for a in items or [] if isinstance(a, dict)]


def _summary(s: dict | None) -> dict:
    s = s or {}
    sub = lambda k: s.get(k) or {}  # noqa: E731
    return {"total_items": _num(s.get("totalItems")), "declared_value": _num(s.get("declaredValue")),
            "properties": _num(sub("properties").get("count")), "vacancy_rate": _num(sub("properties").get("vacancyRate")),
            "properties_area": _num(sub("properties").get("totalArea")),
            "financial_assets": _num(sub("financialAssets").get("count")),
            "financial_assets_value": _num(sub("financialAssets").get("declaredValue")),
            "lands": _num(sub("lands").get("count")), "rights": _num(sub("rights").get("count")),
            "rights_value": _num(sub("rights").get("declaredValue"))}


def _holding(h: dict) -> dict:
    return {"asset_class": h.get("assetClass"), "name": h.get("name"), "issuer": h.get("issuer"),
            "issuer_cnpj": h.get("issuerCnpj"), "ticker": h.get("ticker"), "quantity": _num(h.get("quantity")),
            "value": _num(h.get("value")), "issue": h.get("issue"), "series": h.get("series"),
            "maturity": _day(h.get("maturityDate")), "confidential": h.get("confidential")}


def parse_portfolio(x: dict | None) -> dict | None:
    """/fii/portfolio item -> summary, allocations and every item list of the report (buildings included)."""
    if not x:
        return None
    return {"reference_date": _day(x.get("referenceDate")), "version": x.get("version"),
            "summary": _summary(x.get("summary")), "allocations": _alloc(x.get("allocations")),
            "properties": [_property(p) for p in x.get("properties") or [] if isinstance(p, dict)],
            "financial_assets": [_holding(h) for h in x.get("financialAssets") or [] if isinstance(h, dict)],
            "fund_holdings": [_holding(h) for h in x.get("fundHoldings") or [] if isinstance(h, dict)],
            "lands": [{"name": a.get("name"), "address": a.get("address"), "area": _num(a.get("area")),
                       "invested_share": _num(a.get("investedShare")), "equity_share": _num(a.get("equityShare"))}
                      for a in x.get("lands") or [] if isinstance(a, dict)],
            "rights": [{"name": r.get("name"), "value": _num(r.get("value")), "description": r.get("description")}
                       for r in x.get("rights") or [] if isinstance(r, dict)]}


def _latest_version(rows: list[dict]) -> list[dict]:
    """One row per reference date (highest version), oldest first."""
    best: dict[str, dict] = {}
    for r in rows:
        if r["reference_date"] and (r["reference_date"] not in best
                                    or (r["version"] or 0) > (best[r["reference_date"]]["version"] or 0)):
            best[r["reference_date"]] = r
    return [best[k] for k in sorted(best)]


def parse_portfolio_history(items: list) -> list[dict]:
    return _latest_version([{"reference_date": _day(h.get("referenceDate")), "version": h.get("version"),
                             "summary": _summary(h.get("summary")), "allocations": _alloc(h.get("allocations"))}
                            for h in items or [] if isinstance(h, dict)])


def parse_properties_history(items: list) -> list[dict]:
    rows = []
    for h in items or []:
        if not isinstance(h, dict):
            continue
        s = h.get("summary") or {}
        rows.append({"reference_date": _day(h.get("referenceDate")), "version": h.get("version"),
                     "count": _num(s.get("count")), "total_area": _num(s.get("totalArea")),
                     "vacancy_rate": _num(s.get("vacancyRate")), "avg_vacancy_rate": _num(s.get("averageVacancyRate")),
                     "with_vacancy": _num(s.get("propertiesWithVacancy"))})
    return _latest_version(rows)


# monthly informe: our key -> brapi field (all R$ unless the key ends in _rate / return / yield)
REPORT_FIELDS = {
    "total_assets": "totalAssets", "equity": "equity", "shares": "sharesOutstanding", "nav_per_share": "navPerShare",
    "admin_fee_rate": "adminFeeRate", "monthly_return": "monthlyReturn",
    "monthly_patrimonial_return": "monthlyPatrimonialReturn", "monthly_yield": "monthlyDividendYield",
    "amortization_rate": "amortizationRate", "investors": "totalInvestors",
    "cash": "cash", "liquidity_needs": "liquidityNeeds", "government_bonds": "governmentBonds",
    "private_bonds": "privateBonds", "fixed_income_funds": "fixedIncomeFunds", "total_invested": "totalInvested",
    "real_estate": "realEstateAssets", "real_estate_company_shares": "realEstateCompanyShares",
    "real_estate_company_units": "realEstateCompanyUnits", "cri": "cri", "lci": "lci", "fii_holdings": "fiiHoldings",
    "receivables": "receivables", "rental_receivables": "rentalReceivables", "other_receivables": "otherReceivables",
    "distributions_payable": "distributionsPayable", "admin_fees_payable": "adminFeesPayable",
    "real_estate_obligations": "realEstateObligations", "total_liabilities": "totalLiabilities",
}


def parse_reports(items: list) -> list[dict]:
    """/fii/reports -> monthly informes, newest first (latest version per month)."""
    rows = [{"reference_date": _day(r.get("referenceDate")), "version": r.get("version"),
             **{k: _num(r.get(f)) for k, f in REPORT_FIELDS.items()}}
            for r in items or [] if isinstance(r, dict)]
    return _latest_version(rows)[::-1]


def _links(fields: dict) -> list[dict]:
    """Every http(s) value in a free-form CVM `fields` dict, as {label, url}."""
    return [{"label": k, "url": v} for k, v in (fields or {}).items()
            if isinstance(v, str) and v.startswith(("https://", "http://"))]


def parse_financials(items: list) -> list[dict]:
    """/fii/financials (DFIN) -> filing rows with delivery date, auditor opinion and the fnet link."""
    out = []
    for r in items or []:
        if not isinstance(r, dict):
            continue
        f = r.get("fields") or {}
        out.append({"year": r.get("year"), "reference_date": _day(r.get("referenceDate")),
                    "document_type": r.get("documentType"), "delivered": _day(f.get("Data_Entrega")),
                    "auditor_opinion": f.get("Parecer_Auditor"), "version": f.get("Versao"),
                    "fund_type": f.get("Tipo_Fundo_Classe"), "link": f.get("Link_Download") or None,
                    "links": _links(f), "fields": f})
    out.sort(key=lambda r: r["reference_date"] or "", reverse=True)
    return out


def parse_annual_reports(items: list) -> list[dict]:
    """/fii/annual-reports -> {year, sections present, flat CVM fields, any links}, newest first."""
    out = [{"year": r.get("year"), "reference_date": _day(r.get("referenceDate")),
            "sections": sorted(k for k, v in (r.get("includeSections") or {}).items() if v),
            "fields": r.get("fields") or {}, "links": _links(r.get("fields") or {})}
           for r in items or [] if isinstance(r, dict)]
    out.sort(key=lambda r: r["reference_date"] or "", reverse=True)
    return out


# ------------------------------------------------------------------ cache + fetch

def _check_online():
    if config.MODE == "fixtures":
        raise SourceError(SOURCE, "offline (fixtures mode)")


def _cached(symbol: str, kind: str, path: str, params: dict, pick, ttl: float, force: bool) -> dict:
    """Raw per-symbol payload from cache or brapi; stale copy on a failed refresh.

    `pick(payload)` returns the part kept for `symbol` (None = brapi has nothing).
    Returns {"raw", "source", "ingested_at", "stale"}.
    """
    row = _db().execute("SELECT * FROM brapi_fii_data WHERE symbol=? AND kind=?", (symbol, kind)).fetchone()
    if row and not force and _now() - row["fetched_epoch"] < ttl:
        return {"raw": json.loads(row["payload_json"]), "source": row["source"],
                "ingested_at": row["ingested_at"], "stale": False}
    try:
        _check_online()
        if not config.BRAPI_TOKEN:
            raise TokenMissing(TOKEN_MISSING)
        try:
            raw = pick(_get(path, params, SOURCE))
        except SourceError as e:
            if e.status != 404:  # brapi: 404 = no such fund; cache the absence like an empty answer
                raise
            raw = None
    except (SourceError, TokenMissing):
        if row:
            return {"raw": json.loads(row["payload_json"]), "source": row["source"],
                    "ingested_at": row["ingested_at"], "stale": True}
        raise
    ingested = now_iso()
    conn = _db()
    conn.execute("INSERT OR REPLACE INTO brapi_fii_data VALUES (?,?,?,?,?,?)",
                 (symbol, kind, json.dumps(raw), _now(), SOURCE, ingested))
    conn.commit()
    return {"raw": raw, "source": SOURCE, "ingested_at": ingested, "stale": False}


def _for(symbol: str, key: str):
    def pick(payload):
        return next((x for x in payload.get(key) or [] if (x.get("symbol") or "").upper() == symbol), None)
    return pick


API_PARAMS = {
    "list": "page limit sortBy sortOrder symbols cnpjs search segmentType segmentoAtuacao mandate tipoGestao",
    "indicators": "symbols",
    "indicators/history": "symbols startDate endDate sortBy sortOrder",
    "historical": "symbols startDate endDate sortOrder",
    "portfolio": "symbols referenceDate include allVersions",
    "properties": "symbols referenceDate sortBy sortOrder allVersions",
    "properties/history": "symbols startDate endDate sortBy sortOrder allVersions",
    "portfolio/history": "symbols startDate endDate sortBy sortOrder allVersions",
    "reports": "symbols startDate endDate sortBy sortOrder page limit allVersions",
    "dividends": "symbols startDate endDate sortBy sortOrder",
    "financials": "symbols cnpjs year startDate endDate sortBy sortOrder page limit",
    "annual-reports": "symbols cnpjs year startDate endDate sortBy sortOrder page limit include",
}


FILING_ROWS = {"reports": "reports", "portfolio": "fiis", "properties": "fiis",
               "portfolio/history": "history", "properties/history": "history"}


def _delivery_dates(year: str, quarterly: bool, wanted: set) -> dict:
    kind = "trimestral" if quarterly else "mensal"
    filename = f"inf_{kind}_fii_{year}.zip"
    path, _ = cached_file(f"{cvm_funds.BASE}/FII/DOC/INF_{kind.upper()}/DADOS/{filename}",
                          cvm_funds.SOURCE, filename, DOC_TTL)
    with zipfile.ZipFile(path) as archive:
        member = cvm_funds.member(archive, "_geral_")
        if not member:
            raise SourceError(cvm_funds.SOURCE, f"arquivo geral ausente em {filename}")
        with cvm_funds.Csv(archive, member, cvm_funds.FII_ALIASES) as csv:
            cnpj, ref, version, delivered = [csv.need(k) for k in (
                "CNPJ_Fundo_Classe", "Data_Referencia", "Versao", "Data_Entrega")]
            out = {}
            for row in csv:
                key = (cvm_funds.digits(row[cnpj]), _day(row[ref]), row[version].strip())
                if key in wanted and row[delivered]:
                    # Keep the latest date if the archive publishes conflicting metadata for one version.
                    out[key] = max(out.get(key, ""), _day(row[delivered]))
            return out


def _filter_filings(name: str, payload: dict, as_of: str) -> dict:
    field = FILING_ROWS[name]
    rows = payload.get(field) or []
    keys = [(cvm_funds.digits(r.get("cnpj")), _day(r.get("referenceDate")), str(r.get("version"))) for r in rows]
    wanted = {}
    for key in keys:
        cnpj, reference, version = key
        if cnpj and reference and reference <= as_of and version != "None":
            wanted.setdefault(reference[:4], set()).add(key)
    dates, errors = {}, []
    for year, year_keys in wanted.items():
        try:
            dates.update(_delivery_dates(year, name != "reports", year_keys))
        except (SourceError, zipfile.BadZipFile) as error:
            errors.append(str(error))
    verified = [{**row, "deliveryDate": dates[key]} for row, key in zip(rows, keys)
                if key in dates and dates[key] <= as_of]
    return {**payload, field: verified, "filingCutoff": as_of, "deliveryDateSource": cvm_funds.SOURCE,
            "unverifiedVersions": sum(key not in dates for key in keys if key[1] and key[1] <= as_of),
            "filingErrors": errors}


def _snapshot_as_filed(name: str, q: dict, cutoff: str) -> dict:
    start = (date.fromisoformat(cutoff) - timedelta(days=366)).isoformat()
    history = endpoint(f"{name}/history", {**q, "startDate": start, "endDate": cutoff,
                                            "sortBy": "referenceDate", "sortOrder": "desc"})
    references = {}
    for row in history.get("history") or []:
        symbol, reference = row.get("symbol"), _day(row.get("referenceDate"))
        if symbol and reference:
            references[symbol] = max(references.get(symbol, ""), reference)
    snapshots = [endpoint(name, {**q, "symbols": symbol, "referenceDate": ref})
                 for symbol, ref in references.items()]
    return {**{k: v for k, v in history.items() if k != "history"},
            "fiis": [row for snapshot in snapshots for row in snapshot.get("fiis") or []],
            "stale": history.get("stale") or any(snapshot.get("stale") for snapshot in snapshots)}


def endpoint(name: str, q: dict) -> dict:
    """Preserve the provider envelope and separate cache entries by complete query."""
    _check_online()
    params = {k: q[k] for k in API_PARAMS[name].split() if q.get(k) not in (None, "")}
    as_of = q.get("filedBy") if name in FILING_ROWS else None
    if as_of:
        as_of = date.fromisoformat(as_of).isoformat()
        if name in ("portfolio", "properties") and not params.get("referenceDate"):
            return _snapshot_as_filed(name, q, as_of)
        params["allVersions"] = "true"
        if "startDate" in API_PARAMS[name].split():
            params["endDate"] = min(params.get("endDate") or as_of, as_of)
    key = json.dumps(params, sort_keys=True, separators=(",", ":"))
    result = _cached(key, f"endpoint:{name}", f"v2/fii/{name}", params, lambda payload: payload,
                     TTL, q.get("refresh") == "1")
    payload = {**(result["raw"] or {}), **{k: v for k, v in result.items() if k != "raw"}, "source_used": "brapi"}
    return _filter_filings(name, payload, as_of) if as_of else payload


def indicators(symbol: str, force: bool = False) -> dict:
    """Latest indicators + profile + administrator for one FII (LookupError if brapi has none)."""
    symbol = symbol.upper()
    c = _cached(symbol, "indicators", "v2/fii/indicators", {"symbols": symbol}, _for(symbol, "fiis"), TTL, force)
    if not c["raw"]:
        raise LookupError(f"{symbol}: FII sem indicadores na brapi / {symbol}: REIT without indicators on brapi")
    return {**c, "fund": parse_fund(c["raw"]), "admin": parse_admin(c["raw"])}


def dividends(symbol: str, force: bool = False, today: date | None = None) -> dict:
    """Rendimentos/amortizações since DIV_YEARS ago (by payment date)."""
    symbol = symbol.upper()
    start = ((today or date.today()) - timedelta(days=365 * DIV_YEARS + 31)).isoformat()

    def pick(payload):
        return [d for d in payload.get("dividends") or [] if (d.get("symbol") or "").upper() == symbol]
    c = _cached(symbol, "dividends", "v2/fii/dividends", {"symbols": symbol, "startDate": start}, pick, TTL, force)
    return {**c, "items": parse_dividends(c["raw"])}


def properties(symbol: str, force: bool = False) -> dict:
    """Latest quarterly property list and vacancy (None for funds without imóveis)."""
    symbol = symbol.upper()
    c = _cached(symbol, "properties", "v2/fii/properties", {"symbols": symbol}, _for(symbol, "fiis"),
                PROPS_TTL, force)
    return {**c, "data": parse_properties(c["raw"])}


def _rows(symbol: str, key: str):
    def pick(payload):
        return [x for x in payload.get(key) or [] if (x.get("symbol") or "").upper() == symbol]
    return pick


def _since(days: int, today: date | None) -> str:
    return ((today or date.today()) - timedelta(days=days)).isoformat()


def historical(symbol: str, force: bool = False, today: date | None = None) -> dict:
    """Daily bars for ~13 months from /fii/historical (adjusted close included)."""
    symbol = symbol.upper()
    c = _cached(symbol, "historical", "v2/fii/historical",
                {"symbols": symbol, "startDate": _since(400, today), "sortOrder": "asc"},
                _for(symbol, "fiis"), PRICE_TTL, force)
    return {**c, "bars": parse_historical(c["raw"])}


def indicators_history(symbol: str, force: bool = False, today: date | None = None, years: int = HIST_YEARS) -> dict:
    """Monthly P/VP, DY, VP/cota … series (brapi keeps it since 2016-09)."""
    symbol = symbol.upper()
    c = _cached(symbol, "indicators_history", "v2/fii/indicators/history",
                {"symbols": symbol, "startDate": _since(365 * years + 31, today), "sortOrder": "asc"},
                _rows(symbol, "history"), TTL, force)
    return {**c, "rows": parse_indicators_history(c["raw"])}


def portfolio(symbol: str, force: bool = False) -> dict:
    """Latest quarterly portfolio (allocations, CRIs / SPE shares, FII holdings, lands, rights)."""
    symbol = symbol.upper()
    c = _cached(symbol, "portfolio", "v2/fii/portfolio", {"symbols": symbol}, _for(symbol, "fiis"), PROPS_TTL, force)
    return {**c, "data": parse_portfolio(c["raw"])}


def portfolio_history(symbol: str, force: bool = False, today: date | None = None, years: int = HIST_YEARS) -> dict:
    symbol = symbol.upper()
    c = _cached(symbol, "portfolio_history", "v2/fii/portfolio/history",
                {"symbols": symbol, "startDate": _since(365 * years + 31, today), "sortOrder": "asc"},
                _rows(symbol, "history"), PROPS_TTL, force)
    return {**c, "rows": parse_portfolio_history(c["raw"])}


def properties_history(symbol: str, force: bool = False, today: date | None = None, years: int = HIST_YEARS) -> dict:
    symbol = symbol.upper()
    c = _cached(symbol, "properties_history", "v2/fii/properties/history",
                {"symbols": symbol, "startDate": _since(365 * years + 31, today), "sortOrder": "asc"},
                _rows(symbol, "history"), PROPS_TTL, force)
    return {**c, "rows": parse_properties_history(c["raw"])}


def reports(symbol: str, force: bool = False, today: date | None = None, months: int = 24) -> dict:
    """Monthly CVM informes (asset / liability breakdown), newest first."""
    symbol = symbol.upper()
    c = _cached(symbol, "reports", "v2/fii/reports",
                {"symbols": symbol, "startDate": _since(round(30.44 * months) + 31, today), "limit": months + 6},
                _rows(symbol, "reports"), TTL, force)
    return {**c, "rows": parse_reports(c["raw"])}


def financials(symbol: str, force: bool = False) -> dict:
    """Audited DFIN filings (metadata + fnet download link), newest first."""
    symbol = symbol.upper()
    c = _cached(symbol, "financials", "v2/fii/financials", {"symbols": symbol, "limit": 50},
                _rows(symbol, "financials"), DOC_TTL, force)
    return {**c, "rows": parse_financials(c["raw"])}


def annual_reports(symbol: str, force: bool = False) -> dict:
    symbol = symbol.upper()
    c = _cached(symbol, "annual_reports", "v2/fii/annual-reports", {"symbols": symbol, "limit": 20},
                _rows(symbol, "reports"), DOC_TTL, force)
    return {**c, "rows": parse_annual_reports(c["raw"])}


def fii_list(force: bool = False) -> dict:
    """Every FII with segment and current price / VP / P/VP / DY 12m (paginated, cached)."""
    row = _db().execute("SELECT * FROM brapi_fii_list WHERE k='fiis'").fetchone()
    if row and not force and _now() - row["fetched_epoch"] < TTL:
        return {"fiis": [parse_fund(x) for x in json.loads(row["payload_json"])], "source": row["source"],
                "ingested_at": row["ingested_at"], "stale": False}
    try:
        _check_online()
        if not config.BRAPI_TOKEN:
            raise TokenMissing(TOKEN_MISSING)
        raw = []
        for page in range(1, LIST_MAX_PAGES + 1):
            p = _get("v2/fii/list", {"limit": LIST_PAGE, "page": page, "sortBy": "symbol", "sortOrder": "asc"}, SOURCE)
            raw += [x for x in p.get("fiis") or [] if x.get("symbol")]
            if not (p.get("pagination") or {}).get("hasNextPage"):
                break
    except (SourceError, TokenMissing):
        if row:
            return {"fiis": [parse_fund(x) for x in json.loads(row["payload_json"])], "source": row["source"],
                    "ingested_at": row["ingested_at"], "stale": True}
        raise
    # Keep the list lean: administrator contact details come with /indicators per fund.
    keep = ("symbol", "name", "cnpj", "segmentoAtuacao", "segmentType", "mandate", "tipoGestao",
            "administratorName", "price", "navPerShare", "priceToNav", "dividendYield12m", "totalInvestors")
    raw = [{k: x.get(k) for k in keep} for x in raw]
    ingested = now_iso()
    conn = _db()
    conn.execute("INSERT OR REPLACE INTO brapi_fii_list VALUES ('fiis',?,?,?,?)",
                 (json.dumps(raw), _now(), SOURCE, ingested))
    conn.commit()
    return {"fiis": [parse_fund(x) for x in raw], "source": SOURCE, "ingested_at": ingested, "stale": False}


# ------------------------------------------------------------------ fixtures (FICTIONAL)

FIXTURE_TICKER = "DEMO11"

# symbol, name, segment, type, price, VP/cota, cotistas, monthly rendimento (R$/cota)
_FIX = [
    ("DEMO11", "Demonstração Logística FII (fictício)", "Logística", "tijolo", 98.40, 105.20, 120_000, 0.78),
    ("DEMA11", "Alfa Galpões FII (fictício)", "Logística", "tijolo", 112.00, 118.50, 80_000, 0.86),
    ("DEMB11", "Beta Armazéns FII (fictício)", "Logística", "tijolo", 87.50, 79.10, 45_000, 0.69),
    ("DEMC11", "Gama Centros de Distribuição FII (fictício)", "Logística", "tijolo", 64.20, 70.00, 30_000, None),
    ("DEMP11", "Delta Recebíveis FII (fictício)", "Outros", "papel", 9.60, 9.85, 300_000, 0.11),
    ("DEMS11", "Épsilon Shoppings FII (fictício)", "Shoppings", "tijolo", 71.30, 92.40, 60_000, 0.52),
]


def fixture_list() -> list[dict]:
    out = []
    for sym, name, seg, typ, px, nav, inv, mrate in _FIX:
        out.append(parse_fund({"symbol": sym, "name": name, "segmentoAtuacao": seg, "segmentType": typ,
                               "tipoGestao": "Ativa", "administratorName": "Administradora Exemplo (fictícia)",
                               "price": px, "navPerShare": nav, "priceToNav": round(px / nav, 6),
                               "dividendYield12m": round(mrate * 12 / px, 6) if mrate else None,
                               "totalInvestors": inv}))
    return out


def fixture_indicators(symbol: str) -> dict:
    row = next((r for r in _FIX if r[0] == symbol.upper()), None)
    if not row:
        raise LookupError(f"modo fixtures: FII disponível só para {', '.join(r[0] for r in _FIX)} / fixtures mode: FII available only for {', '.join(r[0] for r in _FIX)}")
    f = next(x for x in fixture_list() if x["symbol"] == row[0])
    shares = 10_000_000
    as_of = date.today().replace(day=1).isoformat()
    fund = {**f, "as_of": as_of, "dy_1m": round(row[7] / row[4], 6) if row[7] else None, "monthly_return": 0.004,
            "shares": float(shares), "equity": row[5] * shares, "total_assets": row[5] * shares * 1.08,
            "cnpj": "00.000.000/0001-11", "mandate": "Renda", "administrator_cnpj": "00.000.000/0001-99"}
    admin = {"name": "Administradora Exemplo (fictícia)", "cnpj": "00.000.000/0001-99", "address": "Rua Exemplo, 100",
             "district": "Centro", "city": "São Paulo", "state": "SP", "zip": None, "phone": None,
             "website": None, "email": None}
    return {"fund": fund, "admin": admin, "source": fixtures.SOURCE, "ingested_at": None, "stale": False}


def fixture_dividends(symbol: str, today: date | None = None) -> list[dict]:
    """24 months of rendimentos ending last month; month 5 skipped, one amortização. Deterministic."""
    row = next((r for r in _FIX if r[0] == symbol.upper()), None)
    if not row or row[7] is None:
        return []
    today = today or date.today()
    y, m = today.year, today.month
    out = []
    for k in range(1, 25):
        mm = (m - k - 1) % 12 + 1
        yy = y + (m - k - 1) // 12
        if k == 5:
            continue  # a month without distribution, to exercise the consistency stats
        last = (date(yy + (mm == 12), mm % 12 + 1, 1) - timedelta(days=1))
        rate = round(row[7] * (1 + 0.04 * ((k % 4) - 1.5) / 1.5), 4)
        pay = last + timedelta(days=15)
        out.append({"lastDatePrior": last.isoformat(), "paymentDate": pay.isoformat(), "label": "RENDIMENTO",
                    "rate": rate, "relatedTo": f"{mm:02d}/{yy}", "isinCode": "BRDEMOCTF000", "verified": True})
    first = out[-1]
    out.append({**first, "label": "AMORTIZAÇÃO", "rate": 1.5, "relatedTo": "amortização (fictícia)"})
    return parse_dividends(out)


def _fix_props_raw() -> dict:
    """DEMO11's last quarterly report in /fii/properties shape: three finished buildings + one under construction."""
    done = [("Galpão Alfa (fictício)", 52_000, 0.0, 0.42), ("Galpão Beta (fictício)", 38_000, 0.12, 0.31),
            ("Galpão Gama (fictício)", 25_000, 0.0, 0.27)]
    props = [{"name": n, "address": "Endereço fictício", "propertyClass": "Imóveis para renda acabados",
              "area": a, "unitCount": 1, "vacancyRate": v, "delinquencyRate": 0.0, "revenueShare": r,
              "confidential": False}
             for n, a, v, r in done]
    props.append({"name": "Galpão Delta em obras (fictício)", "address": "Endereço fictício",
                  "propertyClass": "Imóveis para renda em construção", "area": 18_000, "unitCount": 1,
                  "vacancyRate": None, "delinquencyRate": None, "revenueShare": None,
                  "constructionProgressActual": 0.45, "constructionProgressExpected": 0.6,
                  "constructionCostActual": 21_000_000, "constructionCostExpected": 48_000_000,
                  "investedShare": 0.08, "confidential": False})
    area = sum(p[1] for p in done)
    return {"referenceDate": _quarter_ends(1)[0], "version": 1,
            "summary": {"count": len(props), "totalArea": area + 18_000,
                        "vacancyRate": sum(p[1] * p[2] for p in done) / area,  # area-weighted over leasable buildings
                        "averageVacancyRate": sum(p[2] for p in done) / len(done),
                        "propertiesWithVacancy": sum(1 for p in done if p[2] > 0)},
            "properties": props}


def fixture_properties(symbol: str) -> dict | None:
    if symbol.upper() != FIXTURE_TICKER:
        return None
    return parse_properties(_fix_props_raw())


def fixture_prices(symbol: str, days: int = 260) -> list[dict]:
    """Deterministic daily closes around the fixture price (no randomness, no network)."""
    row = next((r for r in _FIX if r[0] == symbol.upper()), None)
    if not row:
        return []
    end = date.today()
    out, d = [], end - timedelta(days=int(days * 1.45))
    i = 0
    while d <= end:
        if d.weekday() < 5:
            out.append({"date": d.isoformat(), "close": round(row[4] * (1 + 0.04 * math.sin(i / 23)), 2)})
            i += 1
        d += timedelta(days=1)
    out[-1]["close"] = row[4]
    return out[-days:]


def _fix_row(symbol: str):
    row = next((r for r in _FIX if r[0] == symbol.upper()), None)
    if not row:
        raise LookupError(f"modo fixtures: FII disponível só para {', '.join(r[0] for r in _FIX)} / fixtures mode: FII available only for {', '.join(r[0] for r in _FIX)}")
    return row


def _quarter_ends(n: int) -> list[str]:
    """Last n closed quarter ends, oldest first."""
    today = date.today()
    q = date(today.year, 3 * ((today.month - 1) // 3) + 1, 1) - timedelta(days=1)
    out = []
    for _ in range(n):
        out.append(q.isoformat())
        q = date(q.year, 3 * ((q.month - 1) // 3) + 1, 1) - timedelta(days=1)
    return out[::-1]


def _month_starts(n: int) -> list[str]:
    """First day of the last n months before the current one, oldest first."""
    y, m = date.today().year, date.today().month
    out = []
    for _ in range(n):
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
        out.append(f"{y:04d}-{m:02d}-01")
    return out[::-1]


def fixture_historical(symbol: str) -> list[dict]:
    """Synthetic bars in /fii/historical shape (UNIX seconds at 03:00Z), parsed like live data."""
    bars = []
    for b in fixture_prices(symbol):
        d = date.fromisoformat(b["date"])
        ts = int(datetime(d.year, d.month, d.day, 3, tzinfo=timezone.utc).timestamp())
        bars.append({"date": ts, "open": b["close"], "high": b["close"], "low": b["close"], "close": b["close"],
                     "volume": 10_000, "adjustedClose": b["close"]})
    return parse_historical({"historicalDataPrice": bars})


def fixture_indicators_history(symbol: str) -> list[dict]:
    sym, _, _, _, px, nav, inv, mrate = _fix_row(symbol)
    rows = []
    for i, d in enumerate(_month_starts(36)):
        p = round(px * (1 + 0.06 * math.sin(i / 5)), 2)
        n = round(nav * (1 + 0.002 * i), 4)
        rows.append({"symbol": sym, "referenceDate": d + " 00:00:00+00", "price": p, "navPerShare": n,
                     "priceToNav": round(p / n, 6), "dividendYield12m": round(mrate * 12 / p, 6) if mrate else None,
                     "dividendYield1m": round(mrate / p, 6) if mrate else None, "monthlyReturn": 0.004,
                     "totalInvestors": inv + 500 * i, "sharesOutstanding": 10_000_000, "equity": n * 10_000_000,
                     "totalAssets": n * 10_800_000})
    return parse_indicators_history(rows)


def _fix_alloc(i: int) -> list[dict]:
    return [{"assetClass": "real_estate", "count": 4, "value": None},
            {"assetClass": "cri", "count": 4 + i % 2, "value": 40_000_000 + 2_000_000 * i},
            {"assetClass": "fii", "count": 2, "value": 15_000_000 - 500_000 * i}]


def fixture_portfolio(symbol: str) -> dict | None:
    _fix_row(symbol)
    alloc = _fix_alloc(3)
    fin = [{"assetClass": "cri", "name": f"CRI Exemplo {k} (fictício)", "issuer": "Securitizadora Exemplo (fictícia)",
            "issuerCnpj": None, "quantity": 1000 * k, "value": 11_500_000.0 + k, "issue": "1", "series": str(k),
            "ticker": None, "maturityDate": f"{date.today().year + k}-06-15T00:00:00.000Z", "confidential": False}
           for k in range(1, 5)]
    funds = [{"assetClass": "fii", "name": "DEMP11 - Delta Recebíveis FII (fictício)", "issuer": None,
              "quantity": 600_000, "value": 6_750_000.0, "confidential": False},
             {"assetClass": "fii", "name": "DEMS11 - Épsilon Shoppings FII (fictício)", "issuer": None,
              "quantity": 90_000, "value": 6_750_000.0, "confidential": False}]
    pr = _fix_props_raw()
    return parse_portfolio({"referenceDate": pr["referenceDate"], "version": 1,
                            "summary": {"totalItems": 10, "declaredValue": 59_500_000.0,
                                        "properties": {k: pr["summary"][k] for k in ("count", "totalArea", "vacancyRate")},
                                        "financialAssets": {"count": 6, "declaredValue": 59_500_000.0},
                                        "lands": {"count": 0}, "rights": {"count": 0}},
                            "allocations": alloc, "properties": pr["properties"], "financialAssets": fin,
                            "fundHoldings": funds, "lands": [], "rights": []})


def fixture_portfolio_history(symbol: str) -> list[dict]:
    _fix_row(symbol)
    return parse_portfolio_history([{"referenceDate": d, "version": 1, "allocations": _fix_alloc(i),
                                     "summary": {"declaredValue": 55_000_000.0 + 1_500_000 * i}}
                                    for i, d in enumerate(_quarter_ends(8))])


def fixture_properties_history(symbol: str) -> list[dict]:
    if symbol.upper() != FIXTURE_TICKER:
        return []
    return parse_properties_history([{"referenceDate": d, "version": 1,
                                      "summary": {"count": 4, "totalArea": 133_000, "vacancyRate": round(0.09 - 0.007 * i, 4),
                                                  "averageVacancyRate": round(0.1 - 0.007 * i, 4),
                                                  "propertiesWithVacancy": 1}}
                                     for i, d in enumerate(_quarter_ends(12))])


def fixture_reports(symbol: str) -> list[dict]:
    sym, _, _, _, px, nav, inv, mrate = _fix_row(symbol)
    rows = []
    for i, d in enumerate(_month_starts(12)):
        eq = nav * 10_000_000 * (1 + 0.001 * i)
        rows.append({"symbol": sym, "referenceDate": d + " 00:00:00+00", "version": 1, "totalAssets": eq * 1.08,
                     "equity": eq, "sharesOutstanding": 10_000_000, "navPerShare": eq / 10_000_000,
                     "adminFeeRate": 0.0007, "monthlyReturn": 0.004, "monthlyPatrimonialReturn": 0.001,
                     "monthlyDividendYield": round((mrate or 0) / px, 6), "amortizationRate": 0,
                     "totalInvestors": inv, "cash": 1_000_000.0, "fixedIncomeFunds": eq * 0.03,
                     "realEstateAssets": eq * 0.8, "cri": eq * 0.12, "fiiHoldings": eq * 0.05,
                     "receivables": eq * 0.08, "distributionsPayable": (mrate or 0) * 10_000_000,
                     "adminFeesPayable": eq * 0.0007, "totalLiabilities": eq * 0.08})
    return parse_reports(rows)


def fixture_financials(symbol: str) -> list[dict]:
    _fix_row(symbol)
    y = date.today().year
    return parse_financials([{"year": y - k, "referenceDate": f"{y - k}-12-31T00:00:00.000Z", "documentType": "DFIN",
                              "fields": {"Versao": "1", "Data_Entrega": f"{y - k + 1}-03-28",
                                         "Parecer_Auditor": "Sem ressalva (fictício)", "Link_Download": ""}}
                             for k in (1, 2, 3)])


def fixture_annual_reports(symbol: str) -> list[dict]:
    _fix_row(symbol)
    y = date.today().year
    return parse_annual_reports([{"year": y - 1, "referenceDate": f"{y - 1}-12-01T00:00:00.000Z",
                                  "includeSections": {"admin": True, "governance": True, "risk": False},
                                  "fields": {"Versao": "1", "Data_Referencia": f"{y - 1}-12-01",
                                             "Observacao": "Informe anual fictício"}}])
