"""MGF — graph financials: one company's fundamentals charted over time (quarter, year or trailing twelve months),
beside up to five peers. GET /api/mgf/<ticker>?fields=revenue,ebitda_margin&freq=Q|A|TTM&peers=A,B&years=10&fx=0|1.

Figures are EM's (earnmatrix.py): CVM DFP/ITR (B3) and SEC XBRL companyfacts (US), quarterised the same way, each with
the date the period became public (CVM receipt date / first SEC filing date). No new source. This module adds a few
lines EM does not print (gross profit, pre-tax income, income tax, capex, dividends paid) and the computed fields.

Rules
  * derived = a figure behind the point was rebuilt (year to date less the previous one, Q4 = year - 9 months), not
    filed as such. Computed fields carry `formula`.
  * available_at of a computed point = the latest availability among its inputs.
  * TTM = the four consecutive quarters ending at the period (the filed annual figure at a fiscal year end); a missing
    quarter leaves it empty. Balance figures are the balance at the period end.
  * y/y = (v - p) / |p|, p = the period ending about a year earlier; empty when p is 0 or missing.
  * Alignment of different fiscal years: each point keeps its own period_end and also carries `slot`: the calendar
    quarter (Q, TTM) or calendar year (A) that holds the middle of the period (end - 45 days / end - 182 days).
  * Currencies are each company's own. fx=1 converts to the first company's currency (BRL and USD only) at the BCB
    PTAX closing ask (fx.series): flows at the average of the period, balances at the period end.
"""

from datetime import date, timedelta

from . import config, earnmatrix as em, fixtures, store
from .net import now_iso

MAX_PEERS = 5
MIN_YEARS, MAX_YEARS, YEARS = 2, 15, 10
DEFAULT_FIELDS = ("revenue", "ebitda_margin", "net_income", "roe", "net_debt_ebitda", "fcf")

# key -> (pt, en, unit, formula). unit: money | per_share | pct (a ratio, 0.25 = 25%) | x
FIELDS = {
    "revenue": ("Receita", "Revenue", "money", None),
    "gross_profit": ("Lucro bruto", "Gross profit", "money", None),
    "ebit": ("EBIT", "EBIT", "money", None),
    "ebitda": ("EBITDA", "EBITDA", "money", "EBIT + |D&A|"),
    "net_income": ("Lucro líquido", "Net income", "money", None),
    "eps": ("LPA", "EPS", "per_share", None),
    "cfo": ("Caixa das operações", "Cash from operations", "money", None),
    "capex": ("Capex", "Capex", "money", None),
    "fcf": ("Fluxo de caixa livre", "Free cash flow", "money", "CFO - capex"),
    "dividends_paid": ("Dividendos pagos", "Dividends paid", "money", None),
    "assets": ("Ativo total", "Total assets", "money", None),
    "equity": ("Patrimônio líquido", "Total equity", "money", None),
    "cash": ("Caixa e aplicações", "Cash & investments", "money", None),
    "debt": ("Dívida bruta", "Total debt", "money", None),
    "net_debt": ("Dívida líquida", "Net debt", "money", "debt - cash"),
    "gross_margin": ("Margem bruta", "Gross margin", "pct", "gross profit / revenue"),
    "ebitda_margin": ("Margem EBITDA", "EBITDA margin", "pct", "EBITDA / revenue"),
    "ebit_margin": ("Margem EBIT", "EBIT margin", "pct", "EBIT / revenue"),
    "net_margin": ("Margem líquida", "Net margin", "pct", "net income / revenue"),
    "fcf_margin": ("Margem de FCL", "FCF margin", "pct", "(CFO - capex) / revenue"),
    "revenue_growth": ("Receita a/a", "Revenue y/y", "pct", "(revenue - year earlier) / |year earlier|"),
    "ebitda_growth": ("EBITDA a/a", "EBITDA y/y", "pct", "(EBITDA - year earlier) / |year earlier|"),
    "ni_growth": ("Lucro a/a", "Net income y/y", "pct", "(net income - year earlier) / |year earlier|"),
    "eps_growth": ("LPA a/a", "EPS y/y", "pct", "(EPS - year earlier) / |year earlier|"),
    "roe": ("ROE", "ROE", "pct", "net income (12M) / average equity (period end, a year earlier)"),
    "roic": ("ROIC", "ROIC", "pct", "EBIT (12M) x (1 - tax / pre-tax) / average (equity + net debt)"),
    "net_debt_ebitda": ("Dív. líquida / EBITDA", "Net debt / EBITDA", "x", "net debt / EBITDA (12M)"),
    "payout": ("Payout", "Payout", "pct", "dividends paid (12M) / net income (12M)"),
}

# base line -> (EM figure it is read through, is it a balance)
_BASE = {
    "revenue": ("SALES", False), "gross_profit": ("GROSS", False), "ebit": ("EBIT", False),
    "ebitda": ("EBITDA", False), "net_income": ("NI", False), "eps": ("EPS", False), "cfo": ("CFO", False),
    "capex": ("CAPEX", False), "dividends_paid": ("DIVPAID", False), "pretax": ("PRETAX", False),
    "tax": ("TAX", False), "assets": ("ASSETS", True), "equity": ("EQUITY", True), "cash": ("CASH", True),
    "debt": ("DEBT", True), "net_debt": ("NETDEBT", True),
}
_FLOWS = tuple(k for k, (_, stock) in _BASE.items() if not stock)


# ------------------------------------------------------------------ sources: EM's, plus a few lines

def _clean(s: str | None) -> str:
    return (s or "").lower()


class _BR(em._BR):
    """EM's CVM lookups plus gross profit, pre-tax, tax, capex and dividends paid. Banks and insurers use another
    chart of accounts: their EBIT, EBITDA, debt, cash and capex codes do not mean the same, so they stay empty."""

    @property
    def financial(self) -> bool:
        return any("intermedia" in _clean(f["ds_conta"]) or "com seguro" in _clean(f["ds_conta"])
                   for facts in self.by_end.values() for f in facts
                   if f["statement"] == "DRE" and f["cd_conta"] == "3.01")

    def _outflows(self, prefix: str, start, end, want: tuple, skip: tuple):
        fs = [f for f in self._facts(start, end, "DFC_MI")
              if f["cd_conta"].startswith(prefix) and f["value"] is not None and f["value"] < 0
              and any(w in _clean(f["ds_conta"]) for w in want) and not any(s in _clean(f["ds_conta"]) for s in skip)]
        top = [f for f in fs if not any(f["cd_conta"].startswith(h["cd_conta"] + ".") for h in fs)]
        return -sum(self._scaled(f) or 0 for f in top) if top else None

    def dur(self, fig, start, end):
        if fig in ("EBIT", "EBITDA", "DA", "GROSS", "PRETAX", "TAX", "CAPEX") and self.financial:
            return None
        if fig == "GROSS":
            return self.code("DRE", ["3.03"], start, end)
        if fig == "PRETAX":
            return self.code("DRE", ["3.07"], start, end)
        if fig == "TAX":  # CVM files the expense negative
            v = self.code("DRE", ["3.08"], start, end)
            return None if v is None else -v
        if fig == "CAPEX":
            return self._outflows("6.02.", start, end, ("imobilizado", "intang", "ativo fixo"),
                                  ("venda", "aliena", "receb", "baixa"))
        if fig == "DIVPAID":
            return self._outflows("6.03.", start, end, ("dividendo", "juros sobre", "capital próprio", "jcp"),
                                  ("receb",))
        return super().dur(fig, start, end)

    def inst(self, fig, end):
        if fig == "EQUITY":  # by label: banks put equity under another code
            f = next((f for f in self._facts(None, end, "BPP") if f["cd_conta"].count(".") == 1
                      and f["value"] is not None and _clean(f["ds_conta"]).startswith("patrim")), None)
            if f:
                return self._scaled(f)
        if self.financial and fig != "ASSETS":
            return None
        return super().inst(fig, end)


_US_EXTRA = {
    "GROSS": ["GrossProfit"],
    "COGS": ["CostOfRevenue", "CostOfGoodsAndServicesSold"],
    "PRETAX": ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
               "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"],
    "TAX": ["IncomeTaxExpenseBenefit"],
    "CAPEX": ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"],
    "DIVPAID": ["PaymentsOfDividends", "PaymentsOfDividendsCommonStock"],
}


class _US(em._US):
    def __init__(self, gaap: dict, splits, split_factor):
        super().__init__(gaap, splits, split_factor)
        for key, concepts in _US_EXTRA.items():
            durs: dict[str, list[dict]] = {}
            for c in concepts:
                for f in ((gaap.get(c) or {}).get("units") or {}).get("USD") or []:
                    if f.get("form") not in em._US_FORMS or not f.get("start"):
                        continue
                    lst = durs.setdefault(f["end"], [])
                    same = next((x for x in lst if x["start"] == f["start"]), None)
                    p = {"start": f["start"], "end": f["end"], "val": f["val"], "filed": f["filed"], "concept": c}
                    if same is None:
                        lst.append(p)
                    elif same["concept"] == c and p["filed"] > same["filed"]:
                        lst[lst.index(same)] = p
            self.dur_pts[key] = durs

    def dur(self, fig, start, end):
        v = super().dur(fig, start, end)
        if fig == "GROSS" and v is None:
            sales, cogs = self._dur("SALES", start, end), self._dur("COGS", start, end)
            return sales - cogs if sales is not None and cogs is not None else None
        return v


def _br_rows(cd_cvm: str, first_year: int) -> list[dict]:
    return store.rows(
        """SELECT doc, statement, dt_refer, versao, dt_ini, dt_fim, cd_conta, ds_conta, value, escala, available_at
           FROM fundamental_fact WHERE cd_cvm=? AND ordem='ÚLTIMO' AND dt_fim>=?
           AND (cd_conta IN ('1','1.01.01','1.01.02','2.01.04','2.02.01','3.01','3.03','3.05','3.07','3.08','3.09',
                             '3.11','6.01','6.02','6.03') OR cd_conta LIKE '2.0_' OR cd_conta LIKE '3.99%'
                OR cd_conta LIKE '6.01.01.%' OR cd_conta LIKE '6.02.%' OR cd_conta LIKE '6.03.%')""",
        (str(int(cd_cvm)), f"{first_year}-01-01"))


def load(ticker: str, years: int) -> tuple[object, dict]:
    """(source with calendar/dur/inst/avail, company info). The same filings EM reads."""
    from . import app, markets  # lazy: app imports this module through ROUTE_MODULES
    r = markets.route(ticker)
    if r:
        sec = markets.security(r)
        if r.market != "US":
            raise LookupError(f"MGF: {r.id} não tem demonstrações (só ações da B3 e dos EUA) / MGF: {r.id} has no financial statements (B3 and US stocks only)")
        if not sec.get("cik"):
            raise LookupError(f"{r.symbol}: CIK não encontrado (defina SEC_USER_AGENT em SOURCES) / {r.symbol}: CIK not found (set SEC_USER_AGENT in SOURCES)")
        from .sources import edgar, tiingo
        facts, meta = edgar.companyfacts(sec["cik"])
        if not tiingo.extras(r.id):
            try:
                markets.prices(r)
            except Exception:  # noqa: BLE001 — without split data EPS stays as filed
                pass
        splits = sorted((d, e["split_factor"]) for d, e in tiingo.extras(r.id).items()
                        if e.get("split_factor") and abs(e["split_factor"] - 1) > 1e-9)
        src = _US((facts.get("facts") or {}).get("us-gaap") or {}, splits, edgar.split_factor)
        return src, {"ticker": r.id, "name": sec.get("name"), "market": "US", "currency": "USD",
                     "source": "SEC EDGAR XBRL", "fetched_at": meta.get("fetched_at"), "errors": []}
    sec = app.resolve(ticker)
    info = {"ticker": sec["ticker"], "name": sec.get("name"), "market": "BR", "currency": sec.get("currency") or "BRL",
            "errors": []}
    if sec.get("source") == fixtures.SOURCE:
        fx_src = em._fixture_br()
        src = _BR([], fx_src.ticker)
        src.by_end = fx_src.by_end
        return src, {**info, "source": "FIXTURE", "fetched_at": None}
    if not sec.get("cd_cvm"):
        raise LookupError(f"{sec['ticker']} sem código CVM (não é companhia aberta brasileira ou cadastro indisponível) / {sec['ticker']} has no CVM code (not a Brazilian public company or registry unavailable)")
    this_year = date.today().year
    first = this_year - years - 1
    _, errors = em._br_facts(sec["cd_cvm"], list(range(first, this_year + 1)))  # loads DFP/ITR
    return (_BR(_br_rows(sec["cd_cvm"], first), sec["ticker"]),
            {**info, "source": "CVM DFP/ITR", "fetched_at": now_iso(), "errors": errors})


# ------------------------------------------------------------------ periods

class _Line:
    """Reads one extra line through em.build, which quarterises whatever `SALES` returns."""

    def __init__(self, src, key: str):
        self.src, self.key = src, key
        self.calendar, self.avail = src.calendar, src.avail

    def dur(self, fig, start, end):
        return self.src.dur(self.key, start, end)


def periods(src, years: int) -> tuple[list[dict], list[dict]]:
    """(quarters, fiscal years), oldest first: {"end", "v": {base: (value, derived, available_at)}}."""
    fys = sorted(src.calendar())[-(years + 3):]
    quarters: dict[str, dict] = {}
    annual: dict[str, dict] = {}
    for name, (fig, _) in _BASE.items():
        native = fig in em.FIGURES
        rows = em.build(src, fig, fys) if native else em.build(_Line(src, fig), "SALES", fys)
        for row in rows:
            for store_, cells in ((quarters, row["quarters"]), (annual, [row["annual"]])):
                for c in cells:
                    if c["value"] is not None:
                        store_.setdefault(c["end"], {})[name] = (c["value"], c["derived"], c["available_at"])
    as_list = lambda d: [{"end": e, "v": d[e]} for e in sorted(d)]
    return as_list(quarters), as_list(annual)


def _merge(*cells):
    """(derived, available_at) of a number made from these cells."""
    return any(c[1] for c in cells), max((c[2] for c in cells if c[2]), default=None)


def ttm_periods(quarters: list[dict], annual: list[dict]) -> list[dict]:
    """Trailing twelve months at each quarter end: flows summed over four consecutive quarters (the filed annual figure
    at a fiscal year end), balances as they stand."""
    years = {p["end"]: p["v"] for p in annual}
    out = []
    for i, p in enumerate(quarters):
        v = {k: c for k, c in p["v"].items() if k not in _FLOWS}
        span = quarters[i - 3:i + 1] if i >= 3 else []
        whole = bool(span) and 250 <= (date.fromisoformat(p["end"]) - date.fromisoformat(span[0]["end"])).days <= 300
        for k in _FLOWS:
            if k in years.get(p["end"], {}):
                v[k] = years[p["end"]][k]
            elif whole and all(k in q["v"] for q in span):
                cells = [q["v"][k] for q in span]
                v[k] = (sum(c[0] for c in cells), *_merge(*cells))
        out.append({"end": p["end"], "v": v})
    return out


def _nearest(by_end: list[dict], end: str) -> dict:
    """The figures of the period ending about a year before `end` ({} when there is none)."""
    want = date.fromisoformat(end) - timedelta(days=365)
    best = min(by_end, key=lambda p: abs((date.fromisoformat(p["end"]) - want).days), default=None)
    return best["v"] if best and abs((date.fromisoformat(best["end"]) - want).days) <= 20 else {}


def _ratio(num, den, cells):
    """(value, derived, available_at) of num / den; None when the denominator is not positive."""
    if num is None or den is None or den <= 0:
        return None
    return (num / den, *_merge(*cells))


def value(field: str, p: dict, cur: list[dict], trail: dict, trail_all: list[dict]):
    """One field at one period. p: the period's figures; cur: all periods of the chosen frequency (for y/y);
    trail: the 12-month figures ending with the period; trail_all: all 12-month periods (balances a year earlier)."""
    v = p["v"]
    if field in _BASE:
        return v.get(field)

    def get(src, *keys):
        cells = [src.get(k) for k in keys]
        return cells if all(c is not None for c in cells) else None

    if field == "fcf":
        c = get(v, "cfo", "capex")
        return (c[0][0] - c[1][0], *_merge(*c)) if c else None
    margins = {"gross_margin": "gross_profit", "ebitda_margin": "ebitda", "ebit_margin": "ebit",
               "net_margin": "net_income"}
    if field in margins:
        c = get(v, margins[field], "revenue")
        return _ratio(c[0][0], c[1][0], c) if c else None
    if field == "fcf_margin":
        c = get(v, "cfo", "capex", "revenue")
        return _ratio(c[0][0] - c[1][0], c[2][0], c) if c else None
    if field.endswith("_growth"):
        key = {"revenue_growth": "revenue", "ebitda_growth": "ebitda", "ni_growth": "net_income",
               "eps_growth": "eps"}[field]
        now, before = v.get(key), _nearest(cur, p["end"]).get(key)
        if not now or not before or before[0] == 0:
            return None
        return ((now[0] - before[0]) / abs(before[0]), *_merge(now, before))
    t = trail.get("v", {})
    prev = _nearest(trail_all, p["end"])
    if field == "roe":
        ni, e1, e0 = t.get("net_income"), t.get("equity"), prev.get("equity")
        return _ratio(ni[0], (e1[0] + e0[0]) / 2, (ni, e1, e0)) if ni and e1 and e0 else None
    if field == "roic":
        a, b = get(t, "ebit", "tax", "pretax", "equity", "net_debt"), get(prev, "equity", "net_debt")
        if not a or not b or a[2][0] <= 0 or not 0 <= a[1][0] / a[2][0] <= 1:
            return None
        capital = (a[3][0] + a[4][0] + b[0][0] + b[1][0]) / 2
        return _ratio(a[0][0] * (1 - a[1][0] / a[2][0]), capital, a + b)
    if field == "net_debt_ebitda":
        c = get(t, "net_debt", "ebitda")
        return _ratio(c[0][0], c[1][0], c) if c else None
    if field == "payout":
        c = get(t, "dividends_paid", "net_income")
        return _ratio(c[0][0], c[1][0], c) if c else None
    raise ValueError(f"unknown field: {field}")


def slot(end: str, freq: str) -> str:
    """The calendar quarter (or year, freq A) holding the middle of the period that ends at `end`."""
    d = date.fromisoformat(end) - timedelta(days=182 if freq == "A" else 45)
    return str(d.year) if freq == "A" else f"{d.year}Q{(d.month - 1) // 3 + 1}"


def series(quarters: list[dict], annual: list[dict], fields: list[str], freq: str, since: str) -> dict[str, list[dict]]:
    trailing = ttm_periods(quarters, annual)
    cur = annual if freq == "A" else trailing if freq == "TTM" else quarters
    trail_all = annual if freq == "A" else trailing
    trail_by = {p["end"]: p for p in trail_all}
    out = {}
    for f in fields:
        pts = []
        for p in cur:
            if p["end"] < since:
                continue
            x = value(f, p, cur, trail_by.get(p["end"], {}), trail_all)
            if x is None and not pts:
                continue  # nothing before the first figure
            pts.append({"period_end": p["end"], "slot": slot(p["end"], freq), "value": x[0] if x else None,
                        "available_at": x[2] if x else None, "derived": bool(x and x[1])})
        out[f] = pts
    return out


# ------------------------------------------------------------------ currency

def convert(periods_: list[dict], obs: list[tuple[str, float]], to_brl: bool, days: int) -> list[dict]:
    """Figures in the other currency. obs: (date, R$ per US$), oldest first. Flows (and EPS) use the average over the
    `days` ending at the period end, balances the last rate up to it; no rate = the figure is dropped."""
    out = []
    for p in periods_:
        end = p["end"]
        lo = (date.fromisoformat(end) - timedelta(days=days)).isoformat()
        week = (date.fromisoformat(end) - timedelta(days=10)).isoformat()
        inside = [r for d, r in obs if lo < d <= end]
        spot = next((r for d, r in reversed(obs) if week <= d <= end), None)
        avg = sum(inside) / len(inside) if inside and obs[0][0] <= (date.fromisoformat(lo) + timedelta(days=10)).isoformat() else None
        v = {}
        for k, (x, derived, avail) in p["v"].items():
            rate = avg if k in _FLOWS else spot
            if rate:
                v[k] = (x * rate if to_brl else x / rate, derived, avail)
        out.append({"end": end, "v": v})
    return out


def _ptax(years: int) -> list[tuple[str, float]]:
    from . import fx
    if config.MODE == "fixtures":
        raise LookupError("sem câmbio no modo fixtures / no FX rates in fixtures mode")
    got = fx.series("PTAX", "USD", years)
    obs = sorted((o["date"], float(o["value"])) for o in got["obs"] if o.get("value"))
    if not obs:
        raise LookupError(got.get("error") or "sem PTAX / no PTAX")
    return obs


# ------------------------------------------------------------------ assembly

def graph(ticker: str, fields: list[str] | None = None, freq: str = "Q", peers: list[str] | None = None,
          years: int = YEARS, fx: bool = False, loader=None, rates=None) -> dict:
    fields = list(dict.fromkeys(f.strip().lower() for f in (fields or DEFAULT_FIELDS) if f.strip())) or list(DEFAULT_FIELDS)
    bad = [f for f in fields if f not in FIELDS]
    if bad:
        raise ValueError(f"campo desconhecido / unknown field: {', '.join(bad)} ({', '.join(FIELDS)})")
    freq = (freq or "Q").upper()
    if freq not in ("Q", "A", "TTM"):
        raise ValueError("freq: Q, A, TTM")
    years = max(MIN_YEARS, min(MAX_YEARS, int(years or YEARS)))
    names = list(dict.fromkeys(x.strip().upper() for x in [ticker, *(peers or [])] if x.strip()))
    if len(names) > MAX_PEERS + 1:
        raise ValueError(f"no máximo {MAX_PEERS} pares / at most {MAX_PEERS} peers")
    loader, rates = loader or load, rates or _ptax
    since = (date.today() - timedelta(days=int(365.25 * years) + 92)).isoformat()
    companies, errors, seen = [], [], set()
    base_ccy, obs = None, None
    for i, name in enumerate(names):
        try:
            src, info = loader(name, years)
            quarters, annual = periods(src, years)
        except Exception as e:  # a peer that fails must not hide the others
            if i == 0:
                raise
            errors.append({"ticker": name, "error": str(e)})
            continue
        if info["ticker"] in seen:
            continue
        seen.add(info["ticker"])
        base_ccy = base_ccy or info["currency"]
        ccy = info["currency"]
        converted = False
        if fx and ccy != base_ccy:
            if {ccy, base_ccy} != {"BRL", "USD"}:
                errors.append({"ticker": name, "error": f"sem conversão {ccy}→{base_ccy} / no {ccy}→{base_ccy} conversion"})
            else:
                try:
                    obs = obs or rates(years + 3)
                    quarters = convert(quarters, obs, base_ccy == "BRL", 92)
                    annual = convert(annual, obs, base_ccy == "BRL", 366)
                    converted = True
                except Exception as e:  # noqa: BLE001 — shown unconverted, and said so
                    errors.append({"ticker": name, "error": f"câmbio / FX: {e}"})
        companies.append({**info, "main": i == 0, "currency": base_ccy if converted else ccy,
                          "reported_currency": ccy, "converted": converted,
                          "financial": bool(getattr(src, "financial", False)),
                          "fy_end_month": annual[-1]["end"][5:7] if annual else None,
                          "series": series(quarters, annual, fields, freq, since)})
    return {
        "ticker": companies[0]["ticker"], "freq": freq, "years": years, "selected": fields,
        "fields": [{"key": k, "pt": v[0], "en": v[1], "unit": v[2], **({"formula": v[3]} if v[3] else {})}
                   for k, v in FIELDS.items()],
        "companies": companies, "errors": errors,
        "fx": {"applied": fx, "currency": base_ccy, "source": "BCB PTAX" if obs else None},
        "meta": {"source": " + ".join(sorted({c["source"] for c in companies})), "as_of": now_iso(),
                 "fetched_at": min((c["fetched_at"] for c in companies if c["fetched_at"]), default=None)},
    }


def h_mgf(q, ticker):
    """MGF: one company's fundamentals over time beside its peers, each figure with the date it became public.

    q: fields= comma list (revenue, ebitda_margin, roe…); freq= Q|A|TTM; peers= up to 5 tickers; years= 2–15; fx= 1"""
    split = lambda s: [x for x in str(s or "").split(",") if x.strip()]
    return graph(ticker, split(q.get("fields")) or None, q.get("freq") or "Q", split(q.get("peers")),
                 int(q.get("years") or YEARS), str(q.get("fx") or "") in ("1", "true"))


ROUTES_GET = [
    (r"^/api/mgf/([A-Za-z0-9._^=\-]+)$", h_mgf),
]
