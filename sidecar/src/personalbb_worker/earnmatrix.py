"""EM — Earnings Matrix: one figure across every fiscal quarter a company has filed, by fiscal year, with the annual
total and the trailing twelve months, plus the inputs of the valuation multiples.

Figures come from the same as-filed statements FIN prints:
  * Brazil — CVM DFP (annual) / ITR (quarterly) facts parsed into `fundamental_fact` (latest version of each filing);
  * US — SEC XBRL companyfacts (10-K / 10-Q; latest value filed for each period).

Discrete quarters. Filings carry 3-month income figures, but cash flows (and so D&A, hence EBITDA) only year to date,
and there is no Q4 filing. A quarter is the 3-month figure when one was filed, otherwise year-to-date minus the
previous year-to-date (Q4 = fiscal year − 9 months); such cells are marked `derived`. Per-share figures (EPS) are not
additive: only filed 3-month and annual values are shown. Balance-sheet figures are the balance at the period end.

Estimates. The user's own EST records (estimates.py) for the figure travel in `estimates`; they are user-written,
so ai_exposure.REDACT drops them for the assistant. Third-party consensus (FactSet) is never fetched here: its
licence forbids storing it, so the UI merges /api/factset/consensus in the browser and leaves it out of exports.

Multiples: market cap (today's), the latest balance (cash, debt, equity) and the TTM figures; the UI divides
(trailing here, forward with the estimates it has).
"""

import re
from datetime import date, timedelta

from . import estimates, fixtures, store
from .net import now_iso

YEARS = 9  # fiscal years of history (the charts); the tables page through them
MAX_YEARS = 14

# code -> (pt, en, kind, estimates.py metric or None). kind: flow | eps | stock
FIGURES = {
    "SALES": ("Receita", "Sales", "flow", "receita"),
    "EBITDA": ("EBITDA", "EBITDA", "flow", "ebitda"),
    "EBIT": ("EBIT", "EBIT", "flow", "ebit"),
    "NI": ("Lucro líquido", "Net income", "flow", "lucro_liq"),
    "EPS": ("LPA", "EPS", "eps", "lpa"),
    "CFO": ("Caixa das operações", "Cash from operations", "flow", None),
    "CFI": ("Caixa de investimentos", "Cash from investing", "flow", None),
    "CFF": ("Caixa de financiamentos", "Cash from financing", "flow", None),
    "ASSETS": ("Ativo total", "Total assets", "stock", None),
    "CASH": ("Caixa e aplicações", "Cash & investments", "stock", None),
    "DEBT": ("Dívida bruta", "Total debt", "stock", None),
    "NETDEBT": ("Dívida líquida", "Net debt", "stock", "div_liq"),
    "EQUITY": ("Patrimônio líquido", "Total equity", "stock", None),
}

_DA = re.compile(r"deprecia|amortiza|exaust", re.I)
_NOT_DA = re.compile(r"venda|aliena|recebi|resgate", re.I)


def _d(s: str) -> date:
    return date.fromisoformat(s)


def _iso(d: date) -> str:
    return d.isoformat()


def _sum(parts):
    got = [x for x in parts if x is not None]
    return sum(got) if got else None


# ------------------------------------------------------------------ Brazil (CVM facts)

class _BR:
    """Lookups over the latest version of every DFP/ITR filing of one company."""

    def __init__(self, facts: list[dict], ticker: str):
        latest: dict[tuple, int] = {}
        for f in facts:
            k = (f["doc"], f["dt_refer"])
            latest[k] = max(latest.get(k, 0), f["versao"])
        self.by_end: dict[str, list[dict]] = {}
        for f in facts:
            if f["versao"] == latest[(f["doc"], f["dt_refer"])]:
                self.by_end.setdefault(f["dt_fim"], []).append(f)
        self.ticker = ticker

    @staticmethod
    def _scaled(f):
        v = f["value"]
        if v is None or v != v:
            return None
        return v * (1000.0 if (f.get("escala") or "").upper() == "MIL" else 1.0)

    def _facts(self, start, end, stmt):
        out = [f for f in self.by_end.get(end, []) if f["statement"] == stmt and (f["dt_ini"] or None) == start]
        # DFP over ITR when both carry the period (year-end balances appear in both)
        return sorted(out, key=lambda f: f["doc"] != "DFP")

    def avail(self, end):
        return min((f["available_at"] for f in self.by_end.get(end, []) if f["available_at"]), default=None)

    def code(self, stmt, codes, start, end):
        fs = self._facts(start, end, stmt)
        for c in codes:
            f = next((f for f in fs if f["cd_conta"] == c and f["value"] is not None), None)
            if f:
                return self._scaled(f)
        return None

    def da(self, start, end):
        fs = [f for f in self._facts(start, end, "DFC_MI") if f["cd_conta"].startswith("6.01.01.")
              and _DA.search(f["ds_conta"] or "") and not _NOT_DA.search(f["ds_conta"] or "") and f["value"] is not None]
        top = [f for f in fs if not any(f["cd_conta"].startswith(h["cd_conta"] + ".") for h in fs)]
        return sum(self._scaled(f) or 0 for f in top) if top else None

    def eps(self, start, end):
        fs = [f for f in self._facts(start, end, "DRE") if f["cd_conta"].startswith("3.99") and f["value"] not in (None, 0)]
        m = re.search(r"(\d{1,2})F?$", self.ticker or "")
        cls = m.group(1) if m else ""
        want = r"\bON\b" if cls == "3" else r"\bPN[A-Z]?\b" if cls in ("4", "5", "6", "7", "8") else None
        basic = [f for f in fs if f["cd_conta"].startswith("3.99.01.")]
        for f in basic:
            if want and re.search(want, (f["ds_conta"] or "").upper()):
                return f["value"]
        for c in ("3.99.01.01", "3.99.01", "3.99"):
            f = next((f for f in fs if f["cd_conta"] == c), None)
            if f:
                return f["value"]
        return basic[0]["value"] if basic else None

    def dur(self, fig, start, end):
        if fig == "SALES":
            return self.code("DRE", ["3.01"], start, end)
        if fig == "EBIT":
            return self.code("DRE", ["3.05"], start, end)
        if fig == "NI":
            return self.code("DRE", ["3.11", "3.09"], start, end)
        if fig == "DA":
            return self.da(start, end)
        if fig == "EBITDA":
            ebit, da = self.code("DRE", ["3.05"], start, end), self.da(start, end)
            return ebit + abs(da) if ebit is not None and da is not None else None
        if fig == "EPS":
            return self.eps(start, end)
        if fig in ("CFO", "CFI", "CFF"):
            return self.code("DFC_MI", [{"CFO": "6.01", "CFI": "6.02", "CFF": "6.03"}[fig]], start, end)
        return None

    def inst(self, fig, end):
        c = lambda stmt, codes: self.code(stmt, codes, None, end)
        if fig == "ASSETS":
            return c("BPA", ["1"])
        if fig == "EQUITY":
            return c("BPP", ["2.03"])
        cash = _sum([c("BPA", ["1.01.01"]), c("BPA", ["1.01.02"])])
        debt = _sum([c("BPP", ["2.01.04"]), c("BPP", ["2.02.01"])])
        if fig == "CASH":
            return cash
        if fig == "DEBT":
            return debt
        if fig == "NETDEBT":
            return debt - cash if debt is not None and cash is not None else None
        return None

    def calendar(self) -> dict[int, dict]:
        years = sorted({int(e[:4]) for e in self.by_end})
        return {y: {"s0": f"{y}-01-01", "ends": [f"{y}-03-31", f"{y}-06-30", f"{y}-09-30", f"{y}-12-31"]} for y in years}


def _br_facts(cd_cvm: str, years: list[int]) -> tuple[list[dict], list[str]]:
    from .sources import cvm  # lazy: network-backed source
    errors = []
    for y in years:
        for doc in ("DFP", "ITR"):
            try:
                cvm.load_facts(cd_cvm, doc, y)
            except Exception as e:  # a year not published yet / offline: that year stays empty
                if y < date.today().year:
                    errors.append(f"CVM {doc} {y}: {e}")
    cd = str(int(cd_cvm))
    rows = store.rows(
        """SELECT doc, statement, dt_refer, versao, dt_ini, dt_fim, cd_conta, ds_conta, value, escala, available_at
           FROM fundamental_fact WHERE cd_cvm=? AND ordem='ÚLTIMO' AND dt_fim>=?
           AND (cd_conta IN ('1','1.01.01','1.01.02','2.01.04','2.02.01','2.03','3.01','3.05','3.09','3.11',
                             '6.01','6.02','6.03') OR cd_conta LIKE '3.99%' OR cd_conta LIKE '6.01.01.%')""",
        (cd, f"{min(years)}-01-01"))
    return rows, errors


def _fixture_br() -> _BR:
    facts = []
    for stmt in ("DRE", "BPA", "BPP", "DFC_MI"):
        try:
            s = fixtures.statement(stmt)
        except Exception:
            continue
        for col in s.get("columns", []):
            ordem, ini, fim = col.split("|")
            if ordem != "ÚLTIMO":
                continue
            for r in s["rows"]:
                facts.append({"doc": "DFP", "statement": stmt, "dt_refer": s["dt_refer"], "versao": s.get("versao") or 1,
                              "dt_ini": ini or None, "dt_fim": fim, "cd_conta": r["code"], "ds_conta": r["label"],
                              "value": r["values"].get(col), "escala": s.get("escala"), "available_at": s.get("available_at")})
    return _BR(facts, fixtures.TICKER)


# ------------------------------------------------------------------ US (SEC companyfacts)

_US_CONCEPTS = {
    "SALES": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet"],
    "EBIT": ["OperatingIncomeLoss"],
    "NI": ["NetIncomeLoss"],
    "EPS": ["EarningsPerShareDiluted"],
    "DA": ["DepreciationDepletionAndAmortization", "DepreciationAndAmortization", "DepreciationAmortizationAndAccretionNet"],
    "CFO": ["NetCashProvidedByUsedInOperatingActivities"],
    "CFI": ["NetCashProvidedByUsedInInvestingActivities"],
    "CFF": ["NetCashProvidedByUsedInFinancingActivities"],
    "ASSETS": ["Assets"],
    "CASHEQ": ["CashAndCashEquivalentsAtCarryingValue"],
    "STI": ["ShortTermInvestments", "MarketableSecuritiesCurrent"],
    "LTD": ["LongTermDebtNoncurrent"],
    "LTDC": ["LongTermDebtCurrent", "DebtCurrent"],
    "CP": ["CommercialPaper"],
    "EQUITY": ["StockholdersEquity"],
}
_US_FORMS = ("10-K", "10-K/A", "10-Q", "10-Q/A", "20-F", "40-F")


class _US:
    def __init__(self, gaap: dict, splits: list[tuple[str, float]], split_factor):
        from .sources import edgar
        self.idx = edgar.fiscal_index(gaap)
        self.dur_pts: dict[str, dict[str, list[dict]]] = {}  # key -> end -> [facts]
        self.inst_pts: dict[str, dict[str, dict]] = {}
        self.filed: dict[str, str] = {}
        for key, concepts in _US_CONCEPTS.items():
            unit = "USD/shares" if key == "EPS" else "USD"
            durs: dict[str, list[dict]] = {}
            insts: dict[str, dict] = {}
            for c in concepts:
                vals = ((gaap.get(c) or {}).get("units") or {}).get(unit) or []
                for f in vals:
                    if f.get("form") not in _US_FORMS:
                        continue
                    v = f["val"]
                    if key == "EPS":
                        v = v / split_factor(f["filed"], splits)
                    p = {"start": f.get("start"), "end": f["end"], "val": v, "filed": f["filed"], "concept": c}
                    if f.get("start"):
                        lst = durs.setdefault(f["end"], [])
                        same = next((x for x in lst if x["start"] == p["start"]), None)
                        if same is None:
                            lst.append(p)
                        elif same["concept"] == c and p["filed"] > same["filed"]:
                            lst[lst.index(same)] = p  # the latest filing of the same tag wins (restatements)
                    else:
                        cur = insts.get(f["end"])
                        if cur is None or (cur["concept"] == c and p["filed"] > cur["filed"]):
                            insts[f["end"]] = p
                    first = self.filed.get(f["end"])
                    if f["end"] <= f["filed"] and (first is None or f["filed"] < first):
                        self.filed[f["end"]] = f["filed"]
            self.dur_pts[key], self.inst_pts[key] = durs, insts

    def avail(self, end):
        return self.filed.get(end)

    def _dur(self, key, start, end):
        for p in self.dur_pts.get(key, {}).get(end, []):
            if abs((_d(p["start"]) - _d(start)).days) <= 6:
                return p["val"]
        return None

    def dur(self, fig, start, end):
        if fig == "EBITDA":
            ebit, da = self._dur("EBIT", start, end), self._dur("DA", start, end)
            return ebit + abs(da) if ebit is not None and da is not None else None
        return self._dur(fig, start, end)

    def _inst(self, key, end):
        p = self.inst_pts.get(key, {}).get(end)
        return p["val"] if p else None

    def inst(self, fig, end):
        if fig in ("ASSETS", "EQUITY"):
            return self._inst(fig, end)
        cash = _sum([self._inst("CASHEQ", end), self._inst("STI", end)])
        debt = _sum([self._inst("LTD", end), self._inst("LTDC", end), self._inst("CP", end)])
        if fig == "CASH":
            return cash
        if fig == "DEBT":
            return debt
        if fig == "NETDEBT":
            return debt - cash if debt is not None and cash is not None else None
        return None

    def calendar(self) -> dict[int, dict]:
        """Fiscal year -> {s0: first day, ends: [Q1, Q2, Q3, FY end]} from the filings' own fy/fp tags."""
        by_fy: dict[int, dict[str, str]] = {}
        for end, (fy, fp) in self.idx.items():
            if fy and fp in ("Q1", "Q2", "Q3", "FY"):
                by_fy.setdefault(int(fy), {}).setdefault(fp, end)
        cal: dict[int, dict] = {}
        for fy in sorted(by_fy):
            tags = by_fy[fy]
            fy_end = tags.get("FY")
            prev = cal.get(fy - 1) or ({"ends": [None, None, None, by_fy.get(fy - 1, {}).get("FY")]})
            prev_end = prev["ends"][3]
            if not fy_end and prev_end:
                fy_end = _iso(_d(prev_end) + timedelta(days=364))  # not filed yet: about a year after the last one
            if not fy_end:
                continue
            s0 = _iso(_d(prev_end) + timedelta(days=1)) if prev_end else None
            if s0 is None:  # the oldest year: the start of an annual figure ending at its year end
                s0 = next((p["start"] for k in ("SALES", "NI", "CFO") for p in self.dur_pts.get(k, {}).get(fy_end, [])
                           if 350 <= (_d(fy_end) - _d(p["start"])).days <= 380), None)
            if s0 is None:
                continue
            ends = [tags.get(q) for q in ("Q1", "Q2", "Q3")]
            base = _d(s0)
            for i in range(3):  # a quarter not filed yet: three months after the previous end
                if ends[i] is None:
                    ref = _d(ends[i - 1]) if i and ends[i - 1] else base - timedelta(days=1)
                    ends[i] = _iso(ref + timedelta(days=91))
            cal[fy] = {"s0": s0, "ends": [*ends, fy_end]}
        return cal


# ------------------------------------------------------------------ the matrix

def build(src, fig: str, years: list[int]) -> list[dict]:
    """Per fiscal year (oldest first): the four quarters and the annual value of `fig`, each with its period end,
    availability and whether it was derived (not filed as such)."""
    kind = FIGURES[fig][2]
    cal = src.calendar()
    out = []
    for fy in years:
        c = cal.get(fy)
        if not c:
            continue
        s0, ends = c["s0"], c["ends"]
        starts = [s0] + [_iso(_d(e) + timedelta(days=1)) for e in ends[:3]]

        def cell(value, end, derived=False):
            return {"value": value, "end": end, "derived": derived, "available_at": src.avail(end) if value is not None else None}

        def quarterize(f):
            """[(value, derived)] × 4 and the year: filed 3-month figure, else year to date minus the previous one."""
            ytd = [src.dur(f, s0, e) for e in ends]  # ytd[3] = the fiscal year
            qs = []
            for k in range(4):
                direct = src.dur(f, starts[k], ends[k])
                if k == 0 and direct is None:
                    direct = ytd[0]
                if direct is not None or kind == "eps":
                    qs.append((direct, False))
                elif ytd[k] is not None and ytd[k - 1] is not None:
                    qs.append((ytd[k] - ytd[k - 1], True))
                elif k == 3 and ytd[3] is not None and all(v is not None for v, _ in qs):
                    qs.append((ytd[3] - sum(v for v, _ in qs), True))
                else:
                    qs.append((None, False))
            return qs, ytd[3]

        quarters = []
        if kind == "stock":
            for e in ends:
                quarters.append(cell(src.inst(fig, e), e))
            annual = cell(src.inst(fig, ends[3]), ends[3])
        elif fig == "EBITDA":  # EBIT is filed by quarter, D&A only year to date: rebuild each, then add
            (eq, ey), (dq, dy) = quarterize("EBIT"), quarterize("DA")
            for k in range(4):
                (e, ed), (d, dd) = eq[k], dq[k]
                quarters.append(cell(e + abs(d) if e is not None and d is not None else None, ends[k], ed or dd))
            annual = cell(ey + abs(dy) if ey is not None and dy is not None else None, ends[3])
        else:
            qs, year = quarterize(fig)
            quarters = [cell(v, ends[k], dv) for k, (v, dv) in enumerate(qs)]
            annual = cell(year, ends[3])
        if annual["value"] is None and all(q["value"] is None for q in quarters) and ends[3] < date.today().isoformat():
            continue  # a year with nothing for this figure (before the first filing)
        out.append({"fy": fy, "start": s0, "end": ends[3], "quarters": quarters, "annual": annual})
    return out


def ttm(rows: list[dict], kind: str) -> dict | None:
    """Trailing twelve months at the latest filed quarter: the sum of the last four quarters (flows), the latest
    balance (stocks); EPS needs four filed quarters too. With the year-earlier TTM for growth."""
    cells = [q for r in rows for q in r["quarters"] if q["value"] is not None]
    if not cells:
        return None
    flat = [q for r in rows for q in r["quarters"]]
    last = max(i for i, q in enumerate(flat) if q["value"] is not None)

    def at(i):
        if i < 0:
            return None
        if kind == "stock":
            return flat[i]["value"]
        span = flat[i - 3:i + 1] if i >= 3 else []
        return sum(q["value"] for q in span) if len(span) == 4 and all(q["value"] is not None for q in span) else None

    return {"value": at(last), "end": flat[last]["end"], "prior": at(last - 4)}


def _multiples_inputs(src, cal: dict, years: list[int], market_cap: float | None) -> dict:
    """Latest balance (cash, debt, equity) and TTM sales / EBITDA / net income / EPS; EV from today's market cap."""
    fy_rows = {f: build(src, f, years) for f in ("SALES", "EBITDA", "NI", "EPS")}
    t = {f: (ttm(r, FIGURES[f][2]) or {}).get("value") for f, r in fy_rows.items()}
    # Balance at the latest period end that has one.
    ends = sorted({e for c in cal.values() for e in c["ends"] if e <= date.today().isoformat()}, reverse=True)
    bal_end = next((e for e in ends if src.inst("EQUITY", e) is not None or src.inst("CASH", e) is not None), None)
    cash = src.inst("CASH", bal_end) if bal_end else None
    debt = src.inst("DEBT", bal_end) if bal_end else None
    equity = src.inst("EQUITY", bal_end) if bal_end else None
    mc = market_cap if market_cap and market_cap > 0 else None
    ev = mc - (cash or 0) + (debt or 0) if mc and (cash is not None or debt is not None) else None
    div = lambda a, b: a / b if a is not None and b not in (None, 0) and b > 0 else None
    return {"market_cap": mc, "ev": ev, "balance_end": bal_end, "cash": cash, "debt": debt, "equity": equity,
            "ttm": {"sales": t["SALES"], "ebitda": t["EBITDA"], "ni": t["NI"], "eps": t["EPS"]},
            "trailing": {"pe": div(mc, t["NI"]), "ps": div(mc, t["SALES"]), "pb": div(mc, equity),
                         "ev_ebitda": div(ev, t["EBITDA"])}}


def matrix(ticker: str, fig: str = "SALES", years: int = YEARS) -> dict:
    from . import app, markets  # lazy: app imports this module through ROUTE_MODULES
    fig = (fig or "SALES").upper()
    if fig not in FIGURES:
        raise ValueError(f"figure must be one of {tuple(FIGURES)}")
    n = max(2, min(MAX_YEARS, int(years or YEARS)))
    this_year = date.today().year
    errors: list[str] = []
    r = markets.route(ticker)
    if r:
        sec = markets.security(r)
        if r.market != "US":
            raise LookupError(f"EM: {r.id} não tem demonstrações (só ações brasileiras e americanas) / EM: {r.id} has no financial statements (only Brazilian and US stocks)")
        if not sec.get("cik"):
            raise LookupError(f"{r.symbol}: CIK não encontrado (defina SEC_USER_AGENT em SOURCES) / {r.symbol}: CIK not found (set SEC_USER_AGENT in SOURCES)")
        from .sources import edgar, tiingo
        facts, meta = edgar.companyfacts(sec["cik"])
        if not tiingo.extras(r.id):
            try:
                markets.prices(r)
            except Exception:
                pass
        splits = sorted((d, e["split_factor"]) for d, e in tiingo.extras(r.id).items()
                        if e.get("split_factor") and abs(e["split_factor"] - 1) > 1e-9)
        src = _US((facts.get("facts") or {}).get("us-gaap") or {}, splits, edgar.split_factor)
        source, fetched = "SEC EDGAR XBRL", meta.get("fetched_at")
        currency = "USD"
    else:
        sec = app.resolve(ticker)
        currency = sec.get("currency") or "BRL"
        if sec.get("source") == fixtures.SOURCE:
            src, source, fetched = _fixture_br(), "FIXTURE", None
        else:
            if not sec.get("cd_cvm"):
                raise LookupError(f"{sec['ticker']} sem código CVM (não é companhia aberta brasileira ou cadastro indisponível) / {sec['ticker']} has no CVM code (not a Brazilian public company or registry unavailable)")
            facts, errors = _br_facts(sec["cd_cvm"], list(range(this_year - n, this_year + 1)))
            src, source, fetched = _BR(facts, sec["ticker"]), "CVM DFP/ITR", now_iso()
    cal = src.calendar()
    fys = sorted(cal)
    if fys:
        last_filed = max(fy for fy in fys if cal[fy]["ends"][0] <= date.today().isoformat()) if any(
            cal[fy]["ends"][0] <= date.today().isoformat() for fy in fys) else fys[-1]
        fys = [fy for fy in fys if last_filed - n < fy <= last_filed]
    rows = build(src, fig, fys)
    kind = FIGURES[fig][2]
    try:
        view = app.h_security({}, ticker)
        mcap = view.get("market_cap") or (view.get("quote") or {}).get("market_cap")
    except Exception:
        mcap = None
    try:
        mult = _multiples_inputs(src, cal, fys, mcap)
    except Exception as e:  # the multiples are a side table: their failure must not hide the matrix
        mult = None
        errors.append(f"múltiplos: {e}")
    # Quarter names: the month each fiscal quarter ends in (Apple's Q1 ends in December).
    months = [None] * 4
    for row in reversed(rows):
        for k, q in enumerate(row["quarters"]):
            months[k] = months[k] or q["end"][5:7]
    fye = rows[-1]["end"][5:7] if rows else None
    est_metric = FIGURES[fig][3]
    user_est = []
    if est_metric:
        try:
            user_est = [{"period": e["period"], "value": e["value"], "source": e["source"], "as_of": e["as_of"],
                         "currency": e.get("currency")}
                        for e in estimates.current(sec.get("ticker") or ticker) if e["metric"] == est_metric]
        except ValueError:
            user_est = []
    # Every figure's estimates for the forward multiples (sales, EBITDA, net income, EPS).
    fwd = {}
    for f in ("SALES", "EBITDA", "NI", "EPS"):
        m = FIGURES[f][3]
        try:
            fwd[f] = [{"period": e["period"], "value": e["value"], "source": e["source"]}
                      for e in estimates.current(sec.get("ticker") or ticker) if e["metric"] == m and "Q" not in e["period"]]
        except ValueError:
            fwd[f] = []
    return {
        "security": sec, "figure": fig, "kind": kind, "currency": currency, "us": bool(r),
        "figures": [{"code": k, "pt": v[0], "en": v[1], "kind": v[2], "estimate": v[3]} for k, v in FIGURES.items()],
        "quarter_months": months, "fy_end_month": fye, "years": rows, "ttm": ttm(rows, kind),
        "multiples": mult, "estimates": user_est, "estimates_fwd": fwd,
        "meta": {"source": source, "fetched_at": fetched, "errors": errors, "as_of": now_iso()},
    }


def h_em(q, ticker):
    return matrix(ticker, q.get("figure") or "SALES", int(q.get("years") or YEARS))


ROUTES_GET = [
    (r"^/api/em/([A-Za-z0-9._\-]+)$", h_em),
]
