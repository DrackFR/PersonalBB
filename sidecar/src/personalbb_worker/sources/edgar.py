"""SEC EDGAR (public domain): US ticker map, company profile, filings and XBRL fundamentals.

The SEC requires a User-Agent naming the requester ("Name email@example.com");
it is read from the SEC_USER_AGENT secret, set by the user in the SOURCES panel.
Fair access: at most 10 requests/second (net.MIN_INTERVAL keeps us well below).

Fundamentals come from the companyfacts API. Each value carries the filing date
(`filed`), so the earliest filing of a period is its point-in-time availability;
later filings of the same period are restatements.
"""

import json
from datetime import date, timedelta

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


def _period_label(points: list[dict], end: str, quarterly: bool) -> str:
    """Fiscal label from the filing that first reported the period ("Q2 FY27", "FY 2026"); falls back to the end year.
    Fiscal years need not match calendar years (NVIDIA's FY2027 runs Feb 2026 – Jan 2027)."""
    fy = next((p["fy"] for p in points if p.get("fy")), None)
    fp = next((p["fp"] for p in points if p.get("fp")), None)
    if quarterly:
        if fy and fp == "FY":
            return f"Q4 FY{str(fy)[-2:]}"  # year-end balance (from the 10-K or a later 10-Q comparative)
        return f"{fp} FY{str(fy)[-2:]}" if fy and fp and fp.startswith("Q") else f"Q {end[:4]}"
    return f"FY {fy}" if fy else f"FY {end[:4]}"


ANNUAL_FORMS = ("10-K", "10-K/A", "20-F", "40-F")
QUARTER_FORMS = ("10-Q", "10-Q/A")


def fiscal_index(gaap: dict) -> dict[str, tuple[int, str]]:
    """Period end -> (fiscal year, fiscal period) of the earliest filing reporting that end date, across every
    concept. Later filings repeat a period as a comparative under their own fy/fp, so per-concept tags can be wrong
    (a tag first used in FY2022 would label FY2020 figures "FY 2022")."""
    best: dict[str, tuple] = {}
    for c in gaap.values():
        for vals in (c.get("units") or {}).values():
            for f in vals:
                if f.get("form") in ANNUAL_FORMS + QUARTER_FORMS and f.get("fy") and f.get("fp") and f["end"] <= f["filed"]:
                    cur = best.get(f["end"])
                    if cur is None or f["filed"] < cur[0]:
                        best[f["end"]] = (f["filed"], f["fy"], f["fp"])
    return {e: (fy, fp) for e, (_, fy, fp) in best.items()}


def _points(gaap: dict, concepts: list[str], unit: str, forms: tuple, lo: int, hi: int,
            idx: dict[str, tuple[int, str]] | None = None) -> tuple[dict[str, dict], list[str]]:
    """{period end: point} merged across concepts. Companies switch tags over time (e.g. Revenues ->
    RevenueFromContractWith…), so the first concept in priority order that reports a period wins."""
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
            row[end] = {"value": latest["val"], "first_filed": first["filed"], "filed": latest["filed"],
                        "restated": any(x["val"] != first["val"] for x in fs), "start": latest.get("start"),
                        # fiscal year/quarter of the filing where the period was current
                        "fy": (idx or {}).get(end, (first.get("fy"), None))[0],
                        "fp": (idx or {}).get(end, (None, first.get("fp")))[1]}
        if by_end:
            used.append(c)
    return row, used


def derive_q4(quarters: dict[str, dict], annual: dict[str, dict], additive: bool) -> dict[str, dict]:
    """Fourth quarters, which have no 10-Q: flows = fiscal year − (Q1+Q2+Q3) of the same fiscal year;
    balances = the year-end balance from the 10-K. Non-additive flows (EPS, average shares) are left out."""
    out = {}
    for end, a in annual.items():
        if end in quarters or not a.get("fy"):
            continue
        q = {p["fp"]: (e, p) for e, p in quarters.items() if p.get("fy") == a["fy"] and p.get("fp") in ("Q1", "Q2", "Q3")}
        if a.get("start") is None:  # balance sheet instant
            out[end] = {**a, "fp": "Q4", "derived": True}
        elif additive and len(q) == 3:
            q3_end = q["Q3"][0]
            start = (date.fromisoformat(q3_end) + timedelta(days=1)).isoformat()
            out[end] = {**a, "value": a["value"] - sum(p["value"] for _, p in q.values()), "start": start, "fp": "Q4", "derived": True,
                        "restated": a["restated"] or any(p["restated"] for _, p in q.values())}
    return out


def split_factor(filed: str, splits: list[tuple[str, float]]) -> float:
    """Product of the splits that took effect after a value was last filed: a filing made before a split
    reports pre-split shares and EPS, so shares × factor and EPS ÷ factor put it on today's share basis."""
    f = 1.0
    for d, k in splits:
        if d > filed:
            f *= k
    return f


def statement(cik: int, stmt: str, quarterly: bool = False, periods: int = 5, last_fy: int | None = None,
              splits: list[tuple[str, float]] = ()) -> dict:
    """Up to `periods` columns, newest first; with last_fy only fiscal years up to it.
    splits: (effective date, shares-per-old-share) used to restate older per-share rows."""
    facts, meta = companyfacts(cik)
    gaap = (facts.get("facts") or {}).get("us-gaap") or {}
    idx = fiscal_index(gaap)
    series: dict[str, dict[str, dict]] = {}
    ends: set[str] = set()
    for label, concepts, unit in CONCEPTS[stmt]:
        if quarterly:
            row, used = _points(gaap, concepts, unit, QUARTER_FORMS, 80, 100, idx)
            annual, _ = _points(gaap, concepts, unit, ANNUAL_FORMS, 350, 380, idx)
            row.update(derive_q4(row, annual, additive=unit == "USD"))
        else:
            row, used = _points(gaap, concepts, unit, ANNUAL_FORMS, 350, 380, idx)
        if last_fy:
            row = {e: p for e, p in row.items() if (p.get("fy") or int(e[:4])) <= last_fy}
        if row:
            series[label] = {"unit": unit, "concept": " / ".join(used), "points": row}
            ends |= set(row)
    cols = sorted(ends, reverse=True)[:periods]
    if not cols:
        return {"rows": [], "columns": [], "meta": {**meta, "source": SOURCE}, "dt_refer": None}
    columns = []
    for end in cols:
        pts = [s["points"][end] for s in series.values() if end in s["points"]]
        start = next((p["start"] for p in pts if p["start"]), "")
        star = "*" if any(p.get("derived") for p in pts) else ""  # like the CVM "4T25*": derived, not filed
        columns.append(f"{_period_label(pts, end, quarterly)}{star}|{start or ''}|{end}")
    rows = []
    restated = False
    for i, (label, concepts, unit) in enumerate(CONCEPTS[stmt], start=1):
        s = series.get(label)
        if not s:
            continue
        scale = 1e6 if unit in ("USD", "shares") else 1.0
        values, adjusted = {}, {}
        for col, end in zip(columns, cols):
            p = s["points"].get(end)
            if p:
                f = split_factor(p["filed"], splits) if unit in ("shares", "USD/shares") else 1.0
                values[col] = (p["value"] * f if unit == "shares" else p["value"] / f) / scale
                if f != 1.0:
                    adjusted[col] = f
                restated |= p["restated"]
        rows.append({"code": str(i), "label": f"{label}" + ("" if unit == "USD" else f" ({'US$' if 'USD' in unit else 'mi'})"),
                     "depth": 1, "values": values, "concept": s["concept"], **({"decimals": 2} if unit == "USD/shares" else {}),
                     **({"split_adjusted": adjusted} if adjusted else {})})
    first_filed = min((s["points"][cols[0]]["first_filed"] for s in series.values() if cols[0] in s["points"]), default=None)
    col_meta = {}
    for col, end in zip(columns, cols):
        pts = [s["points"][end] for s in series.values() if end in s["points"]]
        col_meta[col] = {"available_at": min(p["first_filed"] for p in pts), "versao": 1, "derived": any(p.get("derived") for p in pts)}
    return {"dt_refer": cols[0], "versao": 1, "escala": "MI", "scale_label": "US$ mi", "moeda": "USD",
            "available_at": first_filed, "columns": columns, "rows": rows, "restated": restated, "col_meta": col_meta,
            "multi": True, "meta": {**meta, "source": SOURCE}}
