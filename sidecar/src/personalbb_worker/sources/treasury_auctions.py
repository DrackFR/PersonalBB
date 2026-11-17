"""US Treasury auctions (AUCT), keyless, from the Bureau of the Fiscal Service.

Two feeds of the same auctions, checked live on 2026-11-10:

  FiscalData  v1/accounting/od/auctions_query   every auction since 1979 (114 fields, "null" as a string for
              missing values). It lags: on 2026-11-10 the newest auction with results was 2026-10-15, later ones
              were listed with every result field "null". Used for the history.
  FiscalData  v1/accounting/od/upcoming_auctions  stale the same way (record_date 2026-10-16 on 2026-11-10), so
              upcoming auctions come from TreasuryDirect instead.
  TreasuryDirect TA_WS  securities/auctioned?days=N and securities/upcoming (format=json): the same auction
              records in camelCase, current to the day (results ~1 pm ET). Used for the last weeks and the calendar.
  FiscalData  v1/debt/mspd/mspd_table_3_market   Monthly Statement of the Public Debt, marketable securities by
              CUSIP (US$ millions): the maturity wall. A CUSIP issued in several tranches has one row per tranche
              and the outstanding amount only on its last row; rows without a maturity date are subtotals.

Bid-to-cover is recomputed and compared with the published ratio: tendered ÷ accepted, both without the Fed's
SOMA add-ons when they sit outside the offering (FiscalData: (total_tendered − soma_tendered) ÷ (total_accepted −
soma_accepted); TreasuryDirect: the "inside of offering amount" totals). Bidder shares are each class's competitive
award ÷ the sum of the three (primary dealers + direct + indirect = competitive accepted, checked).

Neither feed publishes the when-issued yield at the 1 pm close, so the auction **tail cannot be computed** here;
high − median yield (dispersion inside the auction) and the % allotted at the high are shown instead, and say so.
Bills are quoted as discount rates (high/median/low) plus the investment rate (bond-equivalent) at the high; FRNs
as a discount margin.
"""

import math
import urllib.parse
from datetime import date, timedelta

from .. import config
from ..kvcache import cached
from ..net import SourceError, get_json
from . import fiscaldata

SOURCE = "FiscalData"
SOURCE_TD = "TreasuryDirect"
FD_AUCTIONS = "v1/accounting/od/auctions_query"
FD_MSPD = "v1/debt/mspd/mspd_table_3_market"
TD = "https://www.treasurydirect.gov/TA_WS/securities"
PAGE_FD = "https://fiscaldata.treasury.gov/datasets/treasury-securities-auctions-data/"
PAGE_TD = "https://www.treasurydirect.gov/auctions/upcoming/"
PAGE_MSPD = "https://fiscaldata.treasury.gov/datasets/monthly-statement-public-debt/"
TTL_HIST = 12 * 3600
TTL_RECENT = 30 * 60
TTL_MSPD = 24 * 3600
RECENT_DAYS = 45  # TreasuryDirect window merged over FiscalData's (which lags 3–4 weeks)

FD_FIELDS = ("record_date,cusip,security_type,security_term,original_security_term,auction_date,announcemt_date,"
             "issue_date,maturity_date,reopening,inflation_index_security,floating_rate,cash_management_bill_cmb,"
             "offering_amt,total_tendered,total_accepted,comp_accepted,soma_tendered,soma_accepted,soma_included,"
             "bid_to_cover_ratio,high_yield,avg_med_yield,low_yield,high_discnt_rate,avg_med_discnt_rate,"
             "low_discnt_rate,high_investment_rate,high_discnt_margin,avg_med_discnt_margin,low_discnt_margin,"
             "allocation_pctage,primary_dealer_accepted,direct_bidder_accepted,indirect_bidder_accepted,int_rate")


def num(v) -> float | None:
    """Finite float, or None for FiscalData's "null", TreasuryDirect's "" and anything unparsable (never 0)."""
    if v is None or isinstance(v, bool):
        return None
    s = str(v).replace(",", "").strip()
    if not s or s.lower() == "null":
        return None
    try:
        x = float(s)
    except ValueError:
        return None
    return x if math.isfinite(x) else None


def _yes(v) -> bool:
    return str(v or "").strip().lower() == "yes"


def _day(v) -> str | None:
    s = str(v or "").strip()
    return s[:10] if len(s) >= 10 and s.lower() != "null" else None


def kind_of(sec_type: str, tips: bool, frn: bool, cmb: bool) -> str:
    if tips:
        return "TIPS"
    if frn:
        return "FRN"
    if cmb:
        return "CMB"
    return sec_type if sec_type in ("Bill", "Note", "Bond") else (sec_type or "?")


def _ratio(a, b) -> float | None:
    return a / b if a is not None and b else None


def finish(r: dict) -> dict:
    """Derived fields shared by both feeds: computed bid-to-cover and its check, bidder shares, dispersion."""
    t, a = r.get("tendered_ex_soma"), r.get("accepted_ex_soma")
    btc = _ratio(t, a)
    r["btc_computed"] = round(btc, 4) if btc is not None else None
    rep = r.get("btc")
    r["btc_check"] = None if btc is None or rep is None else abs(btc - rep) <= 0.0051 + 1e-9
    parts = [r.get("dealers"), r.get("direct"), r.get("indirect")]
    tot = sum(parts) if all(p is not None for p in parts) else None
    for k, p in zip(("dealers_pct", "direct_pct", "indirect_pct"), parts):
        r[k] = None if not tot or p is None else 100 * p / tot
    comp = r.get("comp_accepted")
    r["shares_check"] = None if tot is None or comp is None else abs(tot - comp) <= max(1.0, 1e-6 * comp)
    hi, med = r.get("high"), r.get("median")
    r["high_minus_median_bp"] = None if hi is None or med is None else round((hi - med) * 100, 2)
    r["has_results"] = r.get("high") is not None or rep is not None
    r["tail"] = None  # when-issued yield not published by FiscalData / TreasuryDirect
    return r


def parse_fd(row: dict) -> dict:
    tips, frn, cmb = _yes(row.get("inflation_index_security")), _yes(row.get("floating_rate")), _yes(row.get("cash_management_bill_cmb"))
    kind = kind_of(row.get("security_type") or "", tips, frn, cmb)
    bill = row.get("security_type") == "Bill"
    if frn:
        hi, med, lo = (num(row.get(k)) for k in ("high_discnt_margin", "avg_med_discnt_margin", "low_discnt_margin"))
        basis = "discount margin"
    elif bill:
        hi, med, lo = (num(row.get(k)) for k in ("high_discnt_rate", "avg_med_discnt_rate", "low_discnt_rate"))
        basis = "discount rate"
    else:
        hi, med, lo = (num(row.get(k)) for k in ("high_yield", "avg_med_yield", "low_yield"))
        basis = "real yield" if tips else "yield"
    soma_in = _yes(row.get("soma_included"))
    tend, acc = num(row.get("total_tendered")), num(row.get("total_accepted"))
    st, sa = num(row.get("soma_tendered")) or 0.0, num(row.get("soma_accepted")) or 0.0
    return finish({
        "cusip": row.get("cusip"), "auction_date": _day(row.get("auction_date")), "announce_date": _day(row.get("announcemt_date")),
        "issue_date": _day(row.get("issue_date")), "maturity_date": _day(row.get("maturity_date")),
        "type": kind, "security_type": row.get("security_type"), "term": row.get("security_term"),
        "original_term": None if row.get("original_security_term") in (None, "null") else row.get("original_security_term"),
        "reopening": _yes(row.get("reopening")), "offering": num(row.get("offering_amt")),
        "tendered": tend, "accepted": acc, "comp_accepted": num(row.get("comp_accepted")),
        "tendered_ex_soma": None if tend is None else tend - (0.0 if soma_in else st),
        "accepted_ex_soma": None if acc is None else acc - (0.0 if soma_in else sa),
        "btc": num(row.get("bid_to_cover_ratio")), "high": hi, "median": med, "low": lo, "rate_basis": basis,
        "investment_rate": num(row.get("high_investment_rate")), "coupon": num(row.get("int_rate")),
        "allotted_at_high": num(row.get("allocation_pctage")),
        "dealers": num(row.get("primary_dealer_accepted")), "direct": num(row.get("direct_bidder_accepted")),
        "indirect": num(row.get("indirect_bidder_accepted")), "source": SOURCE,
    })


def parse_td(row: dict) -> dict:
    tips, frn, cmb = _yes(row.get("inflationProtected")), _yes(row.get("floatingRate")), _yes(row.get("cashManagementBill"))
    kind = kind_of(row.get("securityType") or "", tips, frn, cmb)
    bill = row.get("securityType") == "Bill"
    if frn:
        hi, med, lo = (num(row.get(k)) for k in ("highDiscountMargin", "averageDiscountMargin", "lowDiscountMargin"))
        basis = "discount margin"
    elif bill:
        hi, med, lo = (num(row.get(k)) for k in ("highRate", "medianRate", "lowRate"))
        basis = "discount rate"
    else:
        hi, med, lo = (num(row.get(k)) for k in ("highYield", "medianYield", "lowYield"))
        basis = "real yield" if tips else "yield"
    alloc = num(row.get("allottedAtHighRatePercentage")) if bill else num(row.get("allottedAtHighYieldPercentage"))
    if frn:
        alloc = num(row.get("allottedAtHighDiscountMarginPercentage"))
    tin, ain = num(row.get("totalParRecognizedInsideOfOfferingAmount")), num(row.get("totalParAwardedInsideOfOfferingAmount"))
    tout, aout = num(row.get("totalParRecognizedOutsideOfOfferingAmount")), num(row.get("totalParAwardedOutsideOfOfferingAmount"))
    return finish({
        "cusip": row.get("cusip"), "auction_date": _day(row.get("auctionDate")) or _day(row.get("competitiveAuctionCloseDate")),
        "announce_date": _day(row.get("announcementDate")), "issue_date": _day(row.get("issueDate")),
        "maturity_date": _day(row.get("maturityDate")), "type": kind, "security_type": row.get("securityType"),
        "term": row.get("securityTerm"), "original_term": row.get("originalSecurityTerm") or None,
        "reopening": _yes(row.get("reopening")), "offering": num(row.get("offeringAmount")),
        "tendered": None if tin is None else tin + (tout or 0.0), "accepted": None if ain is None else ain + (aout or 0.0),
        "comp_accepted": num(row.get("subtotalCompetitiveParAwardedInsideOfOfferingAmount")),
        "tendered_ex_soma": tin, "accepted_ex_soma": ain,
        "btc": num(row.get("bidToCoverRatio")), "high": hi, "median": med, "low": lo, "rate_basis": basis,
        "investment_rate": num(row.get("investmentRate")) if bill else None, "coupon": num(row.get("interestRate")),
        "allotted_at_high": alloc,
        "dealers": num(row.get("primaryDealersCompetitiveParAwarded")), "direct": num(row.get("directBiddersCompetitiveParAwarded")),
        "indirect": num(row.get("indirectBiddersCompetitiveParAwarded")), "source": SOURCE_TD,
    })


def parse_upcoming(row: dict) -> dict:
    tips, frn, cmb = _yes(row.get("inflationProtected")), _yes(row.get("floatingRate")), _yes(row.get("cashManagementBill"))
    return {"cusip": row.get("cusip"), "auction_date": _day(row.get("auctionDate")) or _day(row.get("competitiveAuctionCloseDate")),
            "announce_date": _day(row.get("announcementDate")), "issue_date": _day(row.get("issueDate")),
            "maturity_date": _day(row.get("maturityDate")),
            "type": kind_of(row.get("securityType") or "", tips, frn, cmb), "term": row.get("securityTerm"),
            "reopening": _yes(row.get("reopening")), "offering": num(row.get("offeringAmount")),
            "close_time": row.get("competitiveAuctionCloseTime") or None, "announced": num(row.get("offeringAmount")) is not None,
            "source": SOURCE_TD}


def merge(history: list[dict], recent: list[dict]) -> list[dict]:
    """One record per (cusip, auction date); a record with results wins over one without, TreasuryDirect over
    FiscalData when both have them (it is the fresher copy). Newest first."""
    out: dict[tuple, dict] = {}
    for r in history + recent:
        k = (r.get("cusip"), r.get("auction_date"))
        cur = out.get(k)
        if cur is None or (r["has_results"] and (not cur["has_results"] or r["source"] == SOURCE_TD)):
            out[k] = r
    return sorted(out.values(), key=lambda r: (r.get("auction_date") or "", r.get("term") or ""), reverse=True)


def parse_mspd(rows: list[dict]) -> dict:
    """Marketable securities outstanding by CUSIP: [{cusip, class, maturity, outstanding (US$ mi), rate, yield}]."""
    by: dict[tuple, dict] = {}
    total = None
    record = None
    unmatured: dict[str, float] = {}  # class -> "Total Unmatured …" (or the class total when there is no split)
    for r in rows:
        record = record or _day(r.get("record_date"))
        cls = r.get("security_class1_desc") or ""
        if cls == "Total Marketable":
            total = num(r.get("outstanding_amt"))
        mat = _day(r.get("maturity_date"))
        cusip = r.get("security_class2_desc")
        if not mat:
            label = str(cusip or "")
            v = num(r.get("outstanding_amt"))
            if v is not None and label.startswith("Total Unmatured"):
                unmatured[cls] = v
            elif v is not None and label.startswith("Total Treasury") and cls not in unmatured:
                unmatured.setdefault(f"_{cls}", v)
            continue
        if not cusip or cusip == "null":
            continue
        rec = by.setdefault((cls, cusip), {"cusip": cusip, "class": cls, "maturity": mat, "outstanding": None,
                                            "rate": num(r.get("interest_rate_pct")), "issued": 0.0})
        rec["issued"] += num(r.get("issued_amt")) or 0.0
        out = num(r.get("outstanding_amt"))
        if out is not None:
            rec["outstanding"] = out
    secs = sorted(by.values(), key=lambda x: x["maturity"])
    # Check: the CUSIPs of each class add up to the class's unmatured subtotal (matured-but-unpaid lines and the
    # Federal Financing Bank are in Total Marketable, not in the wall).
    totals = {c: v for c, v in unmatured.items() if not c.startswith("_")}
    totals.update({c[1:]: v for c, v in unmatured.items() if c.startswith("_") and c[1:] not in totals})
    check = {}
    for c, v in totals.items():
        s = sum(x["outstanding"] or 0 for x in secs if x["class"] == c)
        check[c] = {"sum": s, "subtotal": v, "ok": abs(s - v) <= max(1.0, 1e-6 * v)}
    return {"record_date": record, "securities": secs, "total_marketable": total, "check": check}


# ------------------------------------------------------------------ fetch

def _no_fixtures() -> None:
    if config.MODE == "fixtures":
        raise LookupError("AUCT: modo fixtures não tem leilões do Tesouro (fonte online) / AUCT: fixtures mode has no Treasury auctions (online source)")


def history(years: int) -> tuple[list[dict], str | None, bool]:
    _no_fixtures()
    start = (date.today() - timedelta(days=round(365.25 * years))).isoformat()

    def fetch():
        rows = fiscaldata._rows(FD_AUCTIONS, {"fields": FD_FIELDS, "filter": f"auction_date:gte:{start}", "sort": "-auction_date"})
        return [parse_fd(r) for r in rows]
    return cached(f"auct:us:fd:{years}", TTL_HIST, fetch)


def recent(days: int = RECENT_DAYS) -> tuple[list[dict], str | None, bool]:
    _no_fixtures()

    def fetch():
        d = get_json(f"{TD}/auctioned?{urllib.parse.urlencode({'format': 'json', 'days': days})}", SOURCE_TD, timeout=60)
        if not isinstance(d, list):
            raise SourceError(SOURCE_TD, "resposta inesperada de securities/auctioned / unexpected response from securities/auctioned")
        return [parse_td(r) for r in d]
    return cached(f"auct:us:td:{days}", TTL_RECENT, fetch)


def upcoming() -> tuple[list[dict], str | None, bool]:
    _no_fixtures()

    def fetch():
        d = get_json(f"{TD}/upcoming?format=json", SOURCE_TD, timeout=60)
        if not isinstance(d, list):
            raise SourceError(SOURCE_TD, "resposta inesperada de securities/upcoming / unexpected response from securities/upcoming")
        return sorted((parse_upcoming(r) for r in d), key=lambda r: (r["auction_date"] or "", r["term"] or ""))
    return cached("auct:us:upcoming", TTL_RECENT, fetch)


def maturities() -> tuple[dict, str | None, bool]:
    _no_fixtures()

    def fetch():
        last = get_json(f"{fiscaldata.API}/{FD_MSPD}?fields=record_date&sort=-record_date&page%5Bsize%5D=1", SOURCE, timeout=60)
        rd = ((last or {}).get("data") or [{}])[0].get("record_date")
        if not rd:
            raise SourceError(SOURCE, "MSPD sem data de referência / MSPD without a reference date")
        rows = fiscaldata._rows(FD_MSPD, {"filter": f"record_date:eq:{rd}"})
        return parse_mspd(rows)
    return cached("auct:us:mspd", TTL_MSPD, fetch)
