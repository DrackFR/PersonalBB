"""SEC EDGAR (public domain): US ticker map, company profile, filings and XBRL fundamentals.

The SEC requires a User-Agent naming the requester ("Name email@example.com");
it is read from the SEC_USER_AGENT secret, set by the user in the SOURCES panel.
Fair access: at most 10 requests/second (net.MIN_INTERVAL keeps us well below).

Fundamentals come from the companyfacts API. Each value carries the filing date
(`filed`), so the earliest filing of a period is its point-in-time availability;
later filings of the same period are restatements.
"""

import json
from datetime import date

from .. import config, store
from ..net import SourceError, cached_file

SOURCE = "SEC EDGAR"
DAY = 86400


def _headers() -> dict:
    ua = config.SEC_USER_AGENT
    if not ua or "@" not in ua:
        raise SourceError(SOURCE, "defina seu contato em SOURCES (SEC_USER_AGENT, ex.: 'Nome email@dominio') — exigido pela SEC")
    return {"User-Agent": ua, "Accept-Encoding": "identity"}


def _db():
    conn = store.db()
    conn.execute("CREATE TABLE IF NOT EXISTS us_security (ticker TEXT PRIMARY KEY, cik INTEGER NOT NULL, name TEXT, "
                 "source TEXT NOT NULL, ingested_at TEXT NOT NULL)")
    return conn


def load_tickers() -> dict:
    path, meta = cached_file("https://www.sec.gov/files/company_tickers.json", SOURCE, "company_tickers.json", 7 * DAY,
                             headers=_headers())
    if store.kv_get("edgar:tickers") == meta["fetched_at"]:
        return meta
    data = json.loads(path.read_text("utf-8"))
    rows = [(v["ticker"].upper(), int(v["cik_str"]), v["title"], SOURCE, meta["fetched_at"]) for v in data.values()]
    conn = _db()
    conn.executemany("INSERT OR REPLACE INTO us_security VALUES (?,?,?,?,?)", rows)
    conn.commit()
    store.kv_set("edgar:tickers", meta["fetched_at"])
    return meta


def lookup(ticker: str) -> dict | None:
    _db()
    row = store.one("SELECT * FROM us_security WHERE ticker=?", (ticker.upper(),))
    if not row and config.SEC_USER_AGENT:
        load_tickers()
        row = store.one("SELECT * FROM us_security WHERE ticker=?", (ticker.upper(),))
    return row


def search(term: str, limit: int = 8) -> list[dict]:
    _db()
    rows = store.rows("SELECT ticker, name FROM us_security WHERE ticker LIKE ? ORDER BY length(ticker), ticker LIMIT ?",
                      (term.upper() + "%", limit))
    if len(rows) < limit and len(term) >= 3:
        rows += store.rows("SELECT ticker, name FROM us_security WHERE upper(name) LIKE ? AND ticker NOT LIKE ? LIMIT ?",
                           (f"%{term.upper()}%", term.upper() + "%", limit - len(rows)))
    return rows


def submissions(cik: int) -> tuple[dict, dict]:
    path, meta = cached_file(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", SOURCE, f"submissions_{cik}.json",
                             DAY, headers=_headers())
    return json.loads(path.read_text("utf-8")), meta


def profile(cik: int) -> dict:
    s, meta = submissions(cik)
    addr = (s.get("addresses") or {}).get("business") or {}
    return {
        "name": s.get("name"), "cik": cik, "sic": s.get("sic"), "sector": s.get("sicDescription"),
        "exchanges": s.get("exchanges"), "tickers": s.get("tickers"), "state_inc": s.get("stateOfIncorporation"),
        "fiscal_year_end": s.get("fiscalYearEnd"), "city": addr.get("city"), "uf": addr.get("stateOrCountry"),
        "category": s.get("category"), "ein": s.get("ein"), "fetched_at": meta["fetched_at"],
    }


def filings(cik: int, limit: int = 200) -> dict:
    s, meta = submissions(cik)
    r = (s.get("filings") or {}).get("recent") or {}
    out = []
    for i in range(min(len(r.get("form", [])), limit)):
        acc = r["accessionNumber"][i]
        doc = r["primaryDocument"][i]
        form = r["form"][i]
        out.append({
            "delivered": r["filingDate"][i], "reference": r.get("reportDate", [""] * (i + 1))[i], "category": form,
            "type": form, "kind": "", "subject": r.get("primaryDocDescription", [""] * (i + 1))[i] or form,
            "version": "1", "link": f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{doc}" if doc else "",
            "alert": form in ("8-K", "8-K/A"),
        })
    return {"items": out, "meta": {**meta, "source": SOURCE}}


# ------------------------------------------------------------------ fundamentals

# statement key (shared with the CVM layout) -> [(label, [us-gaap concepts in priority order], unit)]
CONCEPTS = {
    "DRE": [
        ("Revenue", ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet"], "USD"),
        ("Cost of revenue", ["CostOfRevenue", "CostOfGoodsAndServicesSold"], "USD"),
        ("Gross profit", ["GrossProfit"], "USD"),
        ("Operating expenses", ["OperatingExpenses"], "USD"),
        ("Operating income", ["OperatingIncomeLoss"], "USD"),
        ("Pretax income", ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest"], "USD"),
        ("Income tax", ["IncomeTaxExpenseBenefit"], "USD"),
        ("Net income", ["NetIncomeLoss"], "USD"),
        ("EPS diluted", ["EarningsPerShareDiluted"], "USD/shares"),
        ("Diluted shares", ["WeightedAverageNumberOfDilutedSharesOutstanding"], "shares"),
    ],
    "BPA": [
        ("Total assets", ["Assets"], "USD"),
        ("Current assets", ["AssetsCurrent"], "USD"),
        ("Cash & equivalents", ["CashAndCashEquivalentsAtCarryingValue"], "USD"),
        ("Short-term investments", ["ShortTermInvestments", "MarketableSecuritiesCurrent"], "USD"),
        ("Receivables", ["AccountsReceivableNetCurrent"], "USD"),
        ("Inventory", ["InventoryNet"], "USD"),
        ("PP&E, net", ["PropertyPlantAndEquipmentNet"], "USD"),
        ("Goodwill", ["Goodwill"], "USD"),
    ],
    "BPP": [
        ("Total liabilities", ["Liabilities"], "USD"),
        ("Current liabilities", ["LiabilitiesCurrent"], "USD"),
        ("Long-term debt", ["LongTermDebtNoncurrent", "LongTermDebt"], "USD"),
        ("Stockholders' equity", ["StockholdersEquity"], "USD"),
        ("Liabilities & equity", ["LiabilitiesAndStockholdersEquity"], "USD"),
    ],
    "DFC_MI": [
        ("Operating cash flow", ["NetCashProvidedByUsedInOperatingActivities"], "USD"),
        ("Capex", ["PaymentsToAcquirePropertyPlantAndEquipment"], "USD"),
        ("Investing cash flow", ["NetCashProvidedByUsedInInvestingActivities"], "USD"),
        ("Financing cash flow", ["NetCashProvidedByUsedInFinancingActivities"], "USD"),
        ("Dividends paid", ["PaymentsOfDividends", "PaymentsOfDividendsCommonStock"], "USD"),
        ("Buybacks", ["PaymentsForRepurchaseOfCommonStock"], "USD"),
    ],
}


def companyfacts(cik: int) -> tuple[dict, dict]:
    path, meta = cached_file(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json", SOURCE,
                             f"companyfacts_{cik}.json", DAY, headers=_headers())
    return json.loads(path.read_text("utf-8")), meta


def _span(f) -> int | None:
    if not f.get("start"):
        return None
    return (date.fromisoformat(f["end"]) - date.fromisoformat(f["start"])).days


def statement(cik: int, stmt: str, quarterly: bool = False, periods: int = 5) -> dict:
    facts, meta = companyfacts(cik)
    gaap = (facts.get("facts") or {}).get("us-gaap") or {}
    forms = ("10-Q", "10-Q/A") if quarterly else ("10-K", "10-K/A", "20-F", "40-F")
    lo, hi = (80, 100) if quarterly else (350, 380)
    series: dict[str, dict[str, dict]] = {}
    ends: set[str] = set()
    for label, concepts, unit in CONCEPTS[stmt]:
        # Companies switch tags over time (e.g. Revenues -> RevenueFromContractWith…), so merge
        # concepts per period: the first concept in priority order that reports a period wins.
        row: dict[str, dict] = {}
        used = []
        for c in concepts:
            vals = ((gaap.get(c) or {}).get("units") or {}).get(unit)
            if not vals:
                continue
            by_end: dict[str, list] = {}
            for f in vals:
                if f.get("form") not in forms:
                    continue
                span = _span(f)
                if span is not None and not lo <= span <= hi:
                    continue  # flows must cover a full year (or quarter); instants have no start
                by_end.setdefault(f["end"], []).append(f)
            for end, fs in by_end.items():
                if end in row:
                    continue
                fs.sort(key=lambda x: x["filed"])
                latest, first = fs[-1], fs[0]
                row[end] = {"value": latest["val"], "first_filed": first["filed"],
                            "restated": any(x["val"] != first["val"] for x in fs), "start": latest.get("start")}
            if by_end:
                used.append(c)
        if row:
            series[label] = {"unit": unit, "concept": " / ".join(used), "points": row}
            ends |= set(row)
    cols = sorted(ends, reverse=True)[:periods]
    if not cols:
        return {"rows": [], "columns": [], "meta": {**meta, "source": SOURCE}, "dt_refer": None}
    columns = []
    for end in cols:
        start = next((s["points"][end]["start"] for s in series.values() if end in s["points"] and s["points"][end]["start"]), "")
        columns.append(f"{'Q' if quarterly else 'FY'} {end[:4]}|{start or ''}|{end}")
    rows = []
    restated = False
    for i, (label, concepts, unit) in enumerate(CONCEPTS[stmt], start=1):
        s = series.get(label)
        if not s:
            continue
        scale = 1e6 if unit in ("USD", "shares") else 1.0
        values = {}
        for col, end in zip(columns, cols):
            p = s["points"].get(end)
            if p:
                values[col] = p["value"] / scale
                restated |= p["restated"]
        rows.append({"code": str(i), "label": f"{label}" + ("" if unit == "USD" else f" ({'US$' if 'USD' in unit else 'mi'})"),
                     "depth": 1, "values": values, "concept": s["concept"]})
    first_filed = min((s["points"][cols[0]]["first_filed"] for s in series.values() if cols[0] in s["points"]), default=None)
    return {"dt_refer": cols[0], "versao": 1, "escala": "MI", "scale_label": "US$ mi", "moeda": "USD",
            "available_at": first_filed, "columns": columns, "rows": rows, "restated": restated,
            "meta": {**meta, "source": SOURCE}}
