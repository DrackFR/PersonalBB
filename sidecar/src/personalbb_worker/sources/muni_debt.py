"""US municipal debt, issue by issue, from free public registers (checked live 2026-12-12 unless noted).

- CDIAC DebtWatch (California Debt and Investment Advisory Commission, State Treasurer): every California state and
  local debt issue since 1984. Public JSON API behind debtwatch.treasurer.ca.gov (robots.txt allows all; no key).
  `issues` holds proposed sales (issuers must report them 30 days before pricing) and sold ones, with amount, sale date,
  final maturity, TIC, S&P / Moody's / Fitch ratings at sale and underwriter; `draws` holds reserve draws and defaults.
- Texas Bond Review Board, local debt outstanding by issuance (data.texas.gov 3qmf-seku, public domain, yearly).
- New York public authorities' new debt issuances with CUSIP (data.ny.gov 83xh-6x8i, yearly reports).
- SEC Form N-PORT holdings of large municipal bond ETFs: CUSIP, issuer, coupon, maturity, par held and value, from
  which the price is computed. Needs the user's SEC contact (SEC_USER_AGENT), as every SEC request does. Format from
  the SEC's N-PORT XML schema; not checked live (no test contact).

Not here: MSRB EMMA (refuses automated clients), New York State Comptroller and California Treasurer web pages (refuse
them too), rating agencies' sites (terms forbid automated access), CUSIP Global Services (paid).

Every function returns (data, ingested_at, stale) from the cache; in fixtures mode a small deterministic set."""

import json
import re
import urllib.parse
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree

from .. import config, net
from ..kvcache import cached
from ..net import SourceError, now_iso
from . import edgar

DEBTWATCH = "CDIAC DebtWatch"
DW_API = "https://debtwatch.treasurer.ca.gov/api/dataset/{}/search"
DW_PAGE = "https://debtwatch.treasurer.ca.gov/"
TEXAS = "Texas Bond Review Board"
TX_API = "https://data.texas.gov/resource/3qmf-seku.json"
TX_PAGE = "https://data.texas.gov/dataset/3qmf-seku"
NYDATA = "New York State open data"
NY_API = "https://data.ny.gov/resource/83xh-6x8i.json"
NY_PAGE = "https://data.ny.gov/d/83xh-6x8i"
TTL = 6 * 3600
UA = "PersonalBB/1.0 (desktop research app)"
# muni ETFs whose holdings are searched (ticker: name); broad national, short and high yield
FUNDS = {"MUB": "iShares National Muni Bond ETF", "VTEB": "Vanguard Tax-Exempt Bond ETF",
         "SUB": "iShares Short-Term National Muni Bond ETF", "HYMB": "SPDR Nuveen ICE High Yield Municipal Bond ETF"}
NPORT_TTL = 7 * 86400
_NS = "{http://www.sec.gov/edgar/nport}"
_ATOM = "{http://www.w3.org/2005/Atom}"


def fixture_mode() -> bool:
    return config.MODE == "fixtures"


def _fx(data):
    return data, now_iso(), False


def clean(term: str) -> str:
    """A search term safe to put inside a SoQL string literal: letters, digits, spaces and & . - ' (quote doubled)."""
    t = re.sub(r"[^A-Za-z0-9 &.\-']", " ", term or "")
    return re.sub(r"\s+", " ", t).strip()[:80].replace("'", "''")


def _day(s) -> str | None:
    s = str(s or "")[:10]
    return s if re.fullmatch(r"\d{4}-\d\d-\d\d", s) else None


def _num(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ California (DebtWatch)

def dw_body(filters: dict, sort: str, asc: bool, size: int, term: str = "", page: int = 1) -> dict:
    return {"filters": filters, "pagination": {"pageNumber": page, "pageSize": size}, "searchTerm": term,
            "sorting": {"columnId": sort, "ascending": asc}}


def _dw_post(dataset: str, body: dict) -> dict:
    """The search answers PUT only (POST is 404), so the request is built here with net's stats and retry rules."""
    req = net._request(DEBTWATCH, DW_API.format(dataset), data=json.dumps(body).encode("utf-8"), method="PUT",
                       headers={"User-Agent": UA, "Content-Type": "application/json", "Accept": "application/json"})
    raw, _ = net._send(req, DEBTWATCH, 60, True, net._read_all)
    net.record_ok(DEBTWATCH)
    try:
        out = json.loads(net._gunzip(raw))
        if not isinstance(out.get("records"), list):
            raise ValueError
    except (ValueError, AttributeError):
        raise SourceError(DEBTWATCH, "resposta inesperada / unexpected answer") from None
    return out


def parse_issue(r: dict) -> dict:
    status = str(r.get("SoldStatus") or "").strip().lower()
    return {
        "id": r.get("CDIACNumber"), "state": "CA", "status": status or None, "issuer": r.get("Issuer"),
        "issue": r.get("IssueName"), "project": None if r.get("ProjectSeriesOrName") == "(none)" else r.get("ProjectSeriesOrName"),
        "sale_date": _day(r.get("SaleDate")), "closing_date": _day(r.get("ClosingOrSettlementDate")),
        "principal": _num(r.get("PrincipalAmount")), "debt_type": r.get("DebtType"), "purpose": r.get("PrimaryPurpose"),
        "issuer_type": r.get("IssuerType"), "county": r.get("IssuerCounty"), "tax_status": r.get("TaxStatus"),
        "sale_type": r.get("SaleTypeCompOrNeg"), "tic": _num(r.get("TICInterestRate")),
        "maturity": _day(r.get("FinalMaturityDate")), "call_date": _day(r.get("FirstOptionalCallDate")),
        "sp": r.get("SPRating"), "moodys": r.get("MoodysRating"), "fitch": r.get("FitchRating"),
        "underwriter": None if r.get("LeadUnderwriter") == "(none)" else r.get("LeadUnderwriter"),
    }


def parse_event(r: dict) -> dict:
    return {"id": r.get("CDIACNumber"), "issuer": r.get("Issuer"), "issue": r.get("IssueName"),
            "county": r.get("IssuerCounty"), "date": _day(r.get("DateofEvent")), "event": r.get("TypeofEvent"),
            "amount": _num(r.get("AmountofEvent")), "principal": _num(r.get("PrincipalAmount"))}


def _fixture_issues() -> list[dict]:
    today = date.today()
    rows = []
    for k, (issuer, issue, amt, status, days, sp) in enumerate((
            ("Sample Unified School District", "2027 General Obligation Bonds", 85e6, "Proposed", 12, "AA-"),
            ("Sample City Water Authority", "Water Revenue Bonds, Series 2027", 220e6, "Proposed", 26, "AA+"),
            ("Sample County Transportation", "Sales Tax Revenue Bonds", 400e6, "Sold", -9, "AAA"),
            ("Sample Redevelopment Agency", "Tax Allocation Refunding Bonds", 18e6, "Sold", -30, None))):
        rows.append(parse_issue({"CDIACNumber": f"FX-{k + 1}", "SoldStatus": status, "Issuer": issuer, "IssueName": issue,
                                 "SaleDate": (today + timedelta(days=days)).isoformat(), "PrincipalAmount": amt,
                                 "DebtType": "General Obligation Bond" if k == 0 else "Public Enterprise Revenue Bond",
                                 "SaleTypeCompOrNeg": "Negotiated", "SPRating": sp,
                                 "TICInterestRate": None if status == "Proposed" else 3.6,
                                 "FinalMaturityDate": (today + timedelta(days=365 * 20)).isoformat(),
                                 "LeadUnderwriter": "Sample Securities", "IssuerCounty": "Sample"}))
    return rows


def _dw_issues(key: str, filters: dict, sort: str, asc: bool, term: str = "", size: int = 500, pages: int = 3, ttl: float = TTL):
    def fetch():
        rows, total = [], 0
        for page in range(1, pages + 1):
            d = _dw_post("issues", dw_body(filters, sort, asc, size, term, page))
            total = d.get("totalMatchingRecords") or 0
            rows += [parse_issue(r) for r in d["records"]]
            if len(rows) >= total or not d["records"]:
                break
        return {"rows": rows, "total": total}
    return cached(key, ttl, fetch)


def ca_proposed(today: date) -> tuple[dict, str, bool]:
    """Sales reported as proposed, from 30 days ago (a sale stays "proposed" until the final report arrives)."""
    if fixture_mode():
        rows = [r for r in _fixture_issues() if r["status"] == "proposed"]
        return _fx({"rows": rows, "total": len(rows)})
    filters = {"SoldStatus": {"type": "StringOneOf", "options": ["Proposed"]},
               "SaleDate": {"type": "DateOnOrAfter", "minimum": (today - timedelta(days=30)).isoformat()}}
    return _dw_issues(f"muni:ca:proposed:{today:%Y%m%d}", filters, "SaleDate", True)


def ca_sold(today: date, days: int = 45) -> tuple[dict, str, bool]:
    if fixture_mode():
        rows = [r for r in _fixture_issues() if r["status"] == "sold"]
        return _fx({"rows": rows, "total": len(rows)})
    filters = {"SoldStatus": {"type": "StringOneOf", "options": ["Sold"]},
               "SaleDate": {"type": "DateOnOrAfter", "minimum": (today - timedelta(days=days)).isoformat()}}
    return _dw_issues(f"muni:ca:sold:{today:%Y%m%d}:{days}", filters, "SaleDate", False)


def ca_search(term: str) -> tuple[dict, str, bool]:
    if fixture_mode():
        rows = [r for r in _fixture_issues() if term.lower() in (r["issuer"] + " " + r["issue"]).lower()]
        return _fx({"rows": rows, "total": len(rows)})
    return _dw_issues(f"muni:ca:q:{term.lower()}", {}, "SaleDate", False, term, 200, 1)


def ca_events() -> tuple[dict, str, bool]:
    """Newest reserve draws and defaults reported to CDIAC."""
    if fixture_mode():
        day = (date.today() - timedelta(days=60)).isoformat()
        return _fx({"rows": [parse_event({"CDIACNumber": "FX-9", "Issuer": "Sample CFD No 1", "IssueName": "Special Tax Bonds",
                                          "DateofEvent": day, "TypeofEvent": "Draw on Reserve", "AmountofEvent": 169000})]})

    def fetch():
        d = _dw_post("draws", dw_body({}, "DateofEvent", False, 100))
        return {"rows": [parse_event(r) for r in d["records"]]}
    return cached("muni:ca:events", TTL, fetch)


# ------------------------------------------------------------------ California rating changes between sales

# Debt types whose rating is the issuer's own credit (conduit, special-tax and short-term paper are left out).
OWN_CREDIT = ("General Obligation Bond", "Public Enterprise Revenue Bond", "Certificate of Participation/Leases",
              "Public Lease Revenue Bond", "Sales Tax Revenue Bond")
SCALES = {
    "S&P": ("AAA", "AA+", "AA", "AA-", "A+", "A", "A-", "BBB+", "BBB", "BBB-", "BB+", "BB", "BB-", "B+", "B", "B-",
            "CCC+", "CCC", "CCC-", "CC", "C", "D"),
    "Moody's": ("Aaa", "Aa1", "Aa2", "Aa3", "A1", "A2", "A3", "Baa1", "Baa2", "Baa3", "Ba1", "Ba2", "Ba3", "B1", "B2",
                "B3", "Caa1", "Caa2", "Caa3", "Ca", "C"),
}
SCALES["Fitch"] = SCALES["S&P"]
_AGENCY_FIELDS = (("S&P", "SPRating"), ("Moody's", "MoodysRating"), ("Fitch", "FitchRating"))
_DISTRICT = re.compile(r"(?:(?:school facilities )?improvement district|zone)\s*(?:no\.?\s*)?[0-9A-Z]{1,3}\b", re.I)
CHANGES_TTL = 7 * 86400


def underlying(rating: str | None, enhancement: str | None, agency: str) -> str | None:
    """The issuer's own long-term rating at a sale. An insured sale reads "AA/A+" (insurer / underlying): the second
    is taken. A rating that only reflects an insurer or a bank, a short-term one or a split one is None."""
    text = re.sub(r"\s*\(.*?\)", "", str(rating or "")).strip()
    kind = str(enhancement or "None")
    if kind == "Insurance":
        if "/" not in text:
            return None
        text = text.split("/")[-1].strip()
    elif kind != "None":
        return None
    return text if text in SCALES[agency] else None


def rating_changes(records: list[dict]) -> list[dict]:
    """Changes of an issuer's rating by one agency between two successive sales of the same kind of debt (same issuer,
    debt type, repayment source, lien and improvement district). The action happened some time between the two sales."""
    series: dict = {}
    for r in records:
        day = _day(r.get("SaleDate"))
        if not day or r.get("DebtType") not in OWN_CREDIT:
            continue
        district = _DISTRICT.search(f"{r.get('IssueName') or ''} {r.get('ProjectSeriesOrName') or ''}")
        key = (r.get("Issuer"), r.get("DebtType"), r.get("SourceofRepayment"), r.get("SeniorOrSubordinate"),
               district.group(0).lower() if district else "")
        for agency, field in _AGENCY_FIELDS:
            grade = underlying(r.get(field), r.get("EnhancementType"), agency)
            if grade:
                series.setdefault((key, agency), {}).setdefault(day, {})[grade] = r
    out = []
    for (key, agency), days in series.items():
        previous = None
        for day in sorted(days):
            if len(days[day]) != 1:  # series of one sale that disagree say nothing
                continue
            grade, r = next(iter(days[day].items()))
            if previous and previous[1] != grade:
                scale = SCALES[agency]
                out.append({"agency": agency, "issuer": key[0], "debt_type": key[1], "repayment": key[2],
                            "county": r.get("IssuerCounty"), "from": previous[1], "to": grade,
                            "action": "upgrade" if scale.index(grade) < scale.index(previous[1]) else "downgrade",
                            "notches": abs(scale.index(grade) - scale.index(previous[1])),
                            "from_date": previous[0], "to_date": day, "issue": r.get("IssueName"), "id": r.get("CDIACNumber")})
            previous = (day, grade)
    return sorted(out, key=lambda x: (x["to_date"], x["issuer"] or "", x["agency"]), reverse=True)


def ca_rating_changes(today: date, years: int = 6) -> tuple[dict, str, bool]:
    """{"rows", "since", "sales"} from every sale of own-credit debt reported to CDIAC in the last `years`."""
    since = date(today.year - years, 1, 1).isoformat()
    if fixture_mode():
        base = {"Issuer": "Sample Unified School District", "DebtType": "General Obligation Bond", "EnhancementType": "None",
                "SourceofRepayment": "Property Tax Revenues", "IssuerCounty": "Sample", "IssueName": "GO Bonds"}
        records = [{**base, "CDIACNumber": "FX-20", "SaleDate": (today - timedelta(days=500)).isoformat(), "MoodysRating": "Aa3"},
                   {**base, "CDIACNumber": "FX-21", "SaleDate": (today - timedelta(days=40)).isoformat(), "MoodysRating": "Aa2"}]
        return _fx({"rows": rating_changes(records), "since": since, "sales": len(records)})

    def fetch():
        filters = {"SoldStatus": {"type": "StringOneOf", "options": ["Sold"]},
                   "SaleDate": {"type": "DateOnOrAfter", "minimum": since},
                   "DebtType": {"type": "StringOneOf", "options": list(OWN_CREDIT)}}
        records: list = []
        for page in range(1, 11):
            d = _dw_post("issues", dw_body(filters, "SaleDate", True, 2000, "", page))
            records += d["records"]
            if not d["records"] or len(records) >= (d.get("totalMatchingRecords") or 0):
                break
        return {"rows": rating_changes(records), "since": since, "sales": len(records)}
    return cached("muni:ca:ratingchanges", CHANGES_TTL, fetch)


# ------------------------------------------------------------------ Texas and New York (Socrata)

def _soql(base: str, source: str, **params) -> list:
    url = base + "?" + urllib.parse.urlencode({f"${k}": v for k, v in params.items()})
    out = net.get_json(url, source, timeout=60)
    if not isinstance(out, list):
        raise SourceError(source, "resposta inesperada / unexpected answer")
    return out


def parse_tx(rows: list[dict]) -> list[dict]:
    """One row per (issuer, issuance, pledge): principal outstanding summed over its parts."""
    out: dict = {}
    for r in rows:
        k = (r.get("governmentname"), r.get("issuancename"), r.get("pledgetype"))
        x = out.get(k)
        if x is None:
            x = out[k] = {"state": "TX", "issuer": r.get("governmentname"), "issue": r.get("issuancename"),
                          "issuer_type": r.get("governmenttype"), "county": r.get("county"), "pledge": r.get("pledgetype"),
                          "purpose": r.get("issuepurpose"), "closing_date": _day(r.get("closingdate")),
                          "maturity": _day(r.get("maturitydate")), "fiscal_year": r.get("fiscalyear"), "outstanding": None}
        v = _num(r.get("totalprincipaloutstanding"))
        if v is not None:
            x["outstanding"] = (x["outstanding"] or 0) + v
    return sorted(out.values(), key=lambda x: -(x["outstanding"] or 0))


def tx_search(term: str) -> tuple[dict, str, bool]:
    if fixture_mode():
        rows = parse_tx([{"governmentname": f"{term.title()} ISD", "issuancename": "Unl Tax Sch Bldg Bonds Ser 2020",
                          "pledgetype": "GO", "fiscalyear": "2025", "totalprincipaloutstanding": "1250000",
                          "maturitydate": "2040-08-15", "closingdate": "2020-06-01", "county": "Travis"}])
        return _fx({"rows": rows, "fiscal_year": "2025"})

    def fetch():
        year = _soql(TX_API, TEXAS, select="max(fiscalyear) as y")[0]["y"]
        t = clean(term).upper()
        rows = _soql(TX_API, TEXAS, where=f"upper(governmentname) like '%{t}%' AND fiscalyear='{int(year)}'",
                     order="totalprincipaloutstanding DESC", limit="500")
        return {"rows": parse_tx(rows), "fiscal_year": year}
    return cached(f"muni:tx:q:{term.lower()}", 24 * 3600, fetch)


def parse_ny(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        cusip = re.sub(r"\s+", "", str(r.get("cusip_number") or "")).upper()
        url = r.get("statement_url")
        out.append({"state": "NY", "issuer": r.get("authority_name"), "issue": r.get("project_name"),
                    "cusip": cusip if re.fullmatch(r"[A-Z0-9]{9}", cusip) else (cusip or None),
                    "closing_date": _day(r.get("bond_closing_date")), "principal": _num(r.get("total_amount")),
                    "tic": _num(r.get("true_interest_cost")), "term_years": _num(r.get("term_years")),
                    "tax_status": r.get("taxable_status"), "rate_type": r.get("interest_type"),
                    "sale_type": r.get("issue_process"),
                    "statement": url.get("url") if isinstance(url, dict) else url})
    return out


def ny_search(term: str) -> tuple[dict, str, bool]:
    if fixture_mode():
        rows = parse_ny([{"authority_name": "Sample Dormitory Authority", "project_name": f"{term.title()} Revenue Bonds, Series 2024A",
                          "cusip_number": "64990FXX1", "bond_closing_date": "2024-03-27", "total_amount": "242185000",
                          "true_interest_cost": "2.91", "term_years": "4"}])
        return _fx({"rows": rows})

    def fetch():
        t = clean(term).upper()
        where = (f"(upper(authority_name) like '%{t}%' OR upper(project_name) like '%{t}%' OR "
                 f"upper(cusip_number) like '{t}%') AND bond_closing_date IS NOT NULL")
        return {"rows": parse_ny(_soql(NY_API, NYDATA, where=where, order="bond_closing_date DESC", limit="200"))}
    return cached(f"muni:ny:q:{term.lower()}", 24 * 3600, fetch)


# ------------------------------------------------------------------ N-PORT holdings of muni ETFs

TICKERS_URL = "https://www.sec.gov/files/company_tickers_mf.json"
BROWSE = ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={}&type=NPORT-P&dateb=&owner=include"
          "&count=10&output=atom")


def series_of(payload: dict, symbols) -> dict:
    """{symbol: (cik, series id)} from SEC's mutual fund / ETF ticker file."""
    fields = payload.get("fields") or []
    idx = {name: i for i, name in enumerate(fields)}
    out = {}
    for row in payload.get("data") or []:
        sym = str(row[idx["symbol"]]).upper()
        if sym in symbols:
            out[sym] = (int(row[idx["cik"]]), row[idx["seriesId"]])
    return out


def latest_filing(atom: bytes) -> tuple[str, str] | None:
    """(accession number, filing date) of the newest NPORT-P in an EDGAR company atom feed."""
    root = ElementTree.fromstring(atom)
    found = []
    for entry in root.iter(f"{_ATOM}entry"):
        content = entry.find(f"{_ATOM}content")
        if content is None:
            continue
        get = {child.tag.replace(_ATOM, ""): (child.text or "").strip() for child in content}
        if get.get("accession-number") and get.get("filing-date"):
            found.append((get["filing-date"], get["accession-number"]))
    if not found:
        return None
    day, acc = max(found)
    return acc, day


def parse_nport_xml(source) -> tuple[str | None, list[dict]]:
    """(report date, holdings) of an N-PORT primary_doc.xml: debt positions with CUSIP, par, value and coupon."""
    report, out = None, []
    for _, el in ElementTree.iterparse(source):
        tag = el.tag.replace(_NS, "")
        if tag == "repPdDate":
            report = (el.text or "").strip() or None
        elif tag == "invstOrSec":
            def text(path):
                x = el.find("/".join(_NS + p for p in path.split("/")))
                return x.text.strip() if x is not None and x.text else None
            cusip = (text("cusip") or "").upper()
            if re.fullmatch(r"[A-Z0-9]{9}", cusip) and cusip.strip("0"):
                par, value = _num(text("balance")), _num(text("valUSD"))
                principal = text("units") == "PA"
                out.append({"cusip": cusip, "issuer": text("name"), "title": text("title"), "par": par if principal else None,
                            "value": value, "price": value / par * 100 if principal and par and value is not None else None,
                            "coupon": _num(text("debtSec/annualizedRt")), "maturity": _day(text("debtSec/maturityDt")),
                            "coupon_kind": text("debtSec/couponKind"), "default": text("debtSec/isDefault") == "Y"})
            el.clear()
    return report, out


def ytm(price: float | None, coupon: float | None, maturity: str | None, settle: date) -> float | None:
    """Yield to maturity (percent, semiannual) from a clean price; ignores call features. None when not solvable."""
    if price is None or coupon is None or not maturity or price <= 0:
        return None
    years = (date.fromisoformat(maturity) - settle).days / 365.25
    if years < 0.25:
        return None
    n = max(1, round(years * 2))
    c = coupon / 2

    def pv(y):
        r = y / 200
        return sum(c / (1 + r) ** i for i in range(1, n + 1)) + 100 / (1 + r) ** n

    lo, hi = -5.0, 40.0
    if not pv(hi) <= price <= pv(lo):
        return None
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if pv(mid) > price else (lo, mid)
    return (lo + hi) / 2


@lru_cache(maxsize=len(FUNDS))
def _parsed(path: str, mtime_ns: int):
    return parse_nport_xml(path)


def _fund_document(symbol: str, cik: int, series: str) -> dict:
    atom_path, _ = net.cached_file(BROWSE.format(series), edgar.SOURCE, f"muni_{symbol}_filings.atom", 24 * 3600,
                                   headers=edgar._headers())
    last = latest_filing(Path(atom_path).read_bytes())
    if not last:
        raise SourceError(edgar.SOURCE, f"sem N-PORT para {symbol} / no N-PORT filing")
    acc, filed = last
    url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/primary_doc.xml"
    path, meta = net.cached_file(url, edgar.SOURCE, f"muni_{symbol}_{acc}.xml", 365 * 86400, headers=edgar._headers())
    report, holdings = _parsed(str(path), Path(path).stat().st_mtime_ns)
    return {"symbol": symbol, "name": FUNDS[symbol], "filed": filed, "report": report, "holdings": holdings,
            "url": url, "ingested_at": meta.get("fetched_at")}


def fund_holdings() -> tuple[list[dict], list[str]]:
    """(one document per fund, errors). Raises SourceError when the user has not set the SEC contact."""
    if fixture_mode():
        return ([{"symbol": "MUB", "name": FUNDS["MUB"], "filed": "2026-10-28", "report": "2026-08-31", "url": None,
                  "ingested_at": now_iso(), "holdings": [
                      {"cusip": "13063DGA0", "issuer": "State of California", "title": "California GO 5% 2035", "par": 5e6,
                       "value": 5.6e6, "price": 112.0, "coupon": 5.0, "maturity": "2035-09-01", "coupon_kind": "Fixed", "default": False},
                      {"cusip": "64966QAA8", "issuer": "City of New York", "title": "New York City GO 4% 2040", "par": 2e6,
                       "value": 1.96e6, "price": 98.0, "coupon": 4.0, "maturity": "2040-08-01", "coupon_kind": "Fixed", "default": False}]}],
                [])
    edgar._headers()  # fails early, with the set-your-contact message
    path, _ = net.cached_file(TICKERS_URL, edgar.SOURCE, "company_tickers_mf.json", NPORT_TTL, headers=edgar._headers())
    series = series_of(json.loads(Path(path).read_text(encoding="utf-8")), set(FUNDS))
    docs, errors = [], []
    for symbol in FUNDS:
        if symbol not in series:
            errors.append(f"{symbol}: série não encontrada / series not found")
            continue
        try:
            docs.append(_fund_document(symbol, *series[symbol]))
        except (SourceError, ElementTree.ParseError, OSError) as exc:
            errors.append(f"{symbol}: {exc}")
    return docs, errors


def test() -> str:
    today = date.today()
    return f"{len(ca_proposed(today)[0]['rows'])} emissões propostas na Califórnia"
