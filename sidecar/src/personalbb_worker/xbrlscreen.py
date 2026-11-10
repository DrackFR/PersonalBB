"""XSCR: cross-sectional screen of US companies on SEC XBRL frames (one fact per filer per concept and period).

GET /api/xscr?period=CY2024&where=revenue>10e9;net_margin>0.2&sort=roe&dir=desc&limit=100[&tickers=AAPL,MSFT][&show=…][&refresh=1]
GET /api/xscr/concepts   the metric catalogue, operators, units and the custom-concept syntax

Units in the worker: money in raw US dollars (10 billion = 1e10), ratios and growth as decimals (20 % = 0.2), shares as
a count, EPS in USD per share. The UI accepts B/M/K and % shorthand; the worker does not.

Metrics
  raw       one us-gaap (or dei) concept, or several synonym concepts merged per company in a stated priority (the first
            concept that has a fact for that company wins and the output names it), see METRICS. long_term_debt is the
            noncurrent concept only (LongTermDebt also includes the current portion). Flow metrics
            (revenue, income, cash flow, EPS) use the duration frame of the period (CY2024 = the calendar year,
            CY2024Q3 = the quarter); balance-sheet metrics use the instant frame at the end of that period
            (CY2024 -> CY2024Q4I, CY2024Q3 -> CY2024Q3I).
  derived   formulas over raw metrics of the same company (DERIVED). The growth metrics also need the frame of the
            same period one year earlier (CY2023, or CY2023Q3 for CY2024Q3: year over year).
  custom    gaap:<Concept>[:<unit>[:d|i]] — any us-gaap concept name (validated), unit USD (default), USD/shares,
            shares or pure, d = duration (default) or i = instant.

Missing data never becomes zero. A company with no fact for a metric is excluded from the conditions on that metric
and counted in counts.missing[metric]; a ratio whose denominator is zero (or, for equity-, asset-, revenue- and current-
liability-based ratios, negative) is null and counted in counts.invalid; growth needs a positive prior value. A derived
value whose inputs end more than MAX_END_GAP days apart (a fiscal year ending in September against a December balance
sheet) is null and counted in counts.misaligned; growth also needs both years from the same concept (the first concept in
priority present in both frames) and a prior period end about a year earlier. Rows with a null sort metric go last,
whatever the direction. Fiscal years differ from calendar years: the SEC returns for each company the fact that fits
the calendar period best (±30 days), so every value carries its own `end` date and accession number.
"""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import math

from . import store
from .net import SourceError, now_iso
from .sources import edgar, edgar_frames

SOURCE = "SEC EDGAR (XBRL frames)"
MAX_CONDITIONS = 8
MAX_CUSTOM = 4
MAX_TICKERS = 500
MAX_LIMIT = 500
DEFAULT_LIMIT = 100
MAX_FRAMES = 40
MAX_END_GAP = 45  # days between the end dates of a derived value's inputs
WORKERS = 3
OPS = (">=", "<=", ">", "<")

ALL = "all"
# key -> label pt/en, concepts in priority order, unit, kind ("d" duration / "i" instant), taxonomy, display format
METRICS: dict[str, dict] = {
    "revenue": {"pt": "Receita", "en": "Revenue", "unit": "USD", "kind": "d", "tax": "us-gaap", "fmt": "usd",
                "concepts": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet"]},
    "gross_profit": {"pt": "Lucro bruto", "en": "Gross profit", "unit": "USD", "kind": "d", "tax": "us-gaap", "fmt": "usd",
                     "concepts": ["GrossProfit"]},
    "operating_income": {"pt": "Resultado operacional", "en": "Operating income", "unit": "USD", "kind": "d", "tax": "us-gaap",
                         "fmt": "usd", "concepts": ["OperatingIncomeLoss"]},
    "net_income": {"pt": "Lucro líquido", "en": "Net income", "unit": "USD", "kind": "d", "tax": "us-gaap", "fmt": "usd",
                   "concepts": ["NetIncomeLoss", "ProfitLoss"]},
    "total_assets": {"pt": "Ativo total", "en": "Total assets", "unit": "USD", "kind": "i", "tax": "us-gaap", "fmt": "usd",
                     "concepts": ["Assets"]},
    "current_assets": {"pt": "Ativo circulante", "en": "Current assets", "unit": "USD", "kind": "i", "tax": "us-gaap",
                       "fmt": "usd", "concepts": ["AssetsCurrent"]},
    "liabilities": {"pt": "Passivo total", "en": "Total liabilities", "unit": "USD", "kind": "i", "tax": "us-gaap", "fmt": "usd",
                    "concepts": ["Liabilities"]},
    "current_liabilities": {"pt": "Passivo circulante", "en": "Current liabilities", "unit": "USD", "kind": "i",
                            "tax": "us-gaap", "fmt": "usd", "concepts": ["LiabilitiesCurrent"]},
    "equity": {"pt": "Patrimônio líquido", "en": "Stockholders' equity", "unit": "USD", "kind": "i", "tax": "us-gaap",
               "fmt": "usd", "concepts": ["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"]},
    "cash": {"pt": "Caixa e equivalentes", "en": "Cash & equivalents", "unit": "USD", "kind": "i", "tax": "us-gaap", "fmt": "usd",
             "concepts": ["CashAndCashEquivalentsAtCarryingValue"]},
    "long_term_debt": {"pt": "Dívida de longo prazo", "en": "Long-term debt", "unit": "USD", "kind": "i", "tax": "us-gaap",
                       "fmt": "usd", "concepts": ["LongTermDebtNoncurrent"]},
    "operating_cash_flow": {"pt": "Fluxo de caixa operacional", "en": "Operating cash flow", "unit": "USD", "kind": "d",
                            "tax": "us-gaap", "fmt": "usd", "concepts": ["NetCashProvidedByUsedInOperatingActivities"]},
    "capex": {"pt": "Capex (pagamentos em imobilizado)", "en": "Capex (payments for PP&E)", "unit": "USD", "kind": "d",
              "tax": "us-gaap", "fmt": "usd", "concepts": ["PaymentsToAcquirePropertyPlantAndEquipment"]},
    "eps_diluted": {"pt": "LPA diluído", "en": "Diluted EPS", "unit": "USD/shares", "kind": "d", "tax": "us-gaap", "fmt": "usd2",
                    "concepts": ["EarningsPerShareDiluted"]},
}

# key -> label, formula text, raw inputs (this period), prior-period inputs (year-earlier frame), fn, display format
DERIVED: dict[str, dict] = {
    "gross_margin": {"pt": "Margem bruta", "en": "Gross margin", "formula": "gross_profit / revenue", "inputs": ["gross_profit", "revenue"],
                     "prior": [], "den": ("revenue", True), "fmt": "pct"},
    "operating_margin": {"pt": "Margem operacional", "en": "Operating margin", "formula": "operating_income / revenue",
                         "inputs": ["operating_income", "revenue"], "prior": [], "den": ("revenue", True), "fmt": "pct"},
    "net_margin": {"pt": "Margem líquida", "en": "Net margin", "formula": "net_income / revenue", "inputs": ["net_income", "revenue"],
                   "prior": [], "den": ("revenue", True), "fmt": "pct"},
    "roe": {"pt": "ROE (sobre PL final)", "en": "ROE (on ending equity)", "formula": "net_income / equity at the period end (not the average)",
            "inputs": ["net_income", "equity"], "prior": [], "den": ("equity", True), "fmt": "pct"},
    "roa": {"pt": "ROA (sobre ativo final)", "en": "ROA (on ending assets)", "formula": "net_income / total_assets at the period end",
            "inputs": ["net_income", "total_assets"], "prior": [], "den": ("total_assets", True), "fmt": "pct"},
    "debt_to_equity": {"pt": "Dívida LP / PL", "en": "Long-term debt / equity", "formula": "long_term_debt (noncurrent only) / equity",
                       "inputs": ["long_term_debt", "equity"], "prior": [], "den": ("equity", True), "fmt": "x"},
    "current_ratio": {"pt": "Liquidez corrente", "en": "Current ratio", "formula": "current_assets / current_liabilities",
                      "inputs": ["current_assets", "current_liabilities"], "prior": [], "den": ("current_liabilities", True), "fmt": "x"},
    "fcf": {"pt": "Fluxo de caixa livre", "en": "Free cash flow", "formula": "operating_cash_flow − capex (capex as a positive payment)",
            "inputs": ["operating_cash_flow", "capex"], "prior": [], "den": None, "fmt": "usd"},
    "revenue_growth": {"pt": "Crescimento da receita (a/a)", "en": "Revenue growth (YoY)", "formula": "revenue / revenue one year earlier − 1",
                       "inputs": ["revenue"], "prior": ["revenue"], "den": None, "fmt": "pct"},
    "eps_growth": {"pt": "Crescimento do LPA (a/a)", "en": "EPS growth (YoY)", "formula": "eps_diluted / eps_diluted one year earlier − 1 (prior must be > 0)",
                   "inputs": ["eps_diluted"], "prior": ["eps_diluted"], "den": None, "fmt": "pct"},
}

CUSTOM_RE = re.compile(r"gaap:([A-Za-z][A-Za-z0-9]{1,150})(?::(USD|USDps|shares|pure))?(?::([di]))?")
_CUSTOM_UNIT = {"USD": "USD", "USDps": "USD/shares", "shares": "shares", "pure": "pure"}
_COND_RE = re.compile(r"\s*([A-Za-z0-9_:.\-]+?)\s*(>=|<=|>|<)\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*")
_PERIOD_RE = re.compile(r"CY(\d{4})(Q[1-4])?")


class XscrError(ValueError):
    pass


# ------------------------------------------------------------------ parsing

def parse_period(p: str | None) -> str:
    p = (p or "").strip().upper()
    m = _PERIOD_RE.fullmatch(p)
    if not m:
        raise XscrError("período inválido: use CY2024 (ano) ou CY2024Q3 (trimestre) / invalid period: CY2024 or CY2024Q3")
    if not 2009 <= int(m.group(1)) <= 2100:
        raise XscrError("ano fora do alcance do XBRL (2009 em diante) / year out of XBRL range (2009 on)")
    return p


def prior_period(p: str) -> str:
    m = _PERIOD_RE.fullmatch(p)
    return f"CY{int(m.group(1)) - 1}{m.group(2) or ''}"


def instant_period(p: str) -> str:
    m = _PERIOD_RE.fullmatch(p)
    return f"CY{m.group(1)}{m.group(2) or 'Q4'}I"


def metric_def(key: str) -> dict:
    """The definition of a metric key: raw, derived or custom (validated). Raises XscrError."""
    if key in METRICS:
        return {"key": key, "type": "raw", **METRICS[key]}
    if key in DERIVED:
        return {"key": key, "type": "derived", **DERIVED[key]}
    m = CUSTOM_RE.fullmatch(key)
    if m:
        concept, unit, kind = m.group(1), _CUSTOM_UNIT[m.group(2) or "USD"], m.group(3) or "d"
        return {"key": key, "type": "raw", "pt": f"us-gaap {concept}", "en": f"us-gaap {concept}", "unit": unit, "kind": kind,
                "tax": "us-gaap", "concepts": [concept], "fmt": "usd" if unit == "USD" else "num", "custom": True}
    raise XscrError(f"métrica desconhecida / unknown metric: {key!r} (see /api/xscr/concepts; custom: gaap:<Concept>[:USD|USDps|shares|pure][:d|i])")


def parse_where(text: str | None) -> list[dict]:
    out = []
    for part in (text or "").split(";"):
        if not part.strip():
            continue
        m = _COND_RE.fullmatch(part)
        if not m:
            raise XscrError(f"condição inválida / invalid condition: {part.strip()[:60]!r} (metric>=value; ops > >= < <=)")
        metric_def(m.group(1))
        value = float(m.group(3))
        if not math.isfinite(value):
            raise XscrError(f"valor fora do alcance / value out of range: {part.strip()[:60]!r}")
        out.append({"metric": m.group(1), "op": m.group(2), "value": value})
    if len(out) > MAX_CONDITIONS:
        raise XscrError(f"no máximo {MAX_CONDITIONS} condições / at most {MAX_CONDITIONS} conditions")
    return out


def _holds(v: float, op: str, x: float) -> bool:
    return v > x if op == ">" else v >= x if op == ">=" else v < x if op == "<" else v <= x


# ------------------------------------------------------------------ frames -> per-company values

def merge_concepts(frames: list[tuple[str, list]]) -> dict[int, dict]:
    """[(concept, rows), …] in priority order -> {cik: {v, concept, end, accn, name}}: for each company the first
    concept with a fact. Several rows for one company in a frame (should not happen): the latest end wins."""
    out: dict[int, dict] = {}
    for concept, rows in frames:
        best: dict[int, list] = {}
        for r in rows:
            cik = r[0]
            if cik not in out and (cik not in best or (r[2] or "") > (best[cik][2] or "")):
                best[cik] = r
        for cik, r in best.items():
            out[cik] = {"v": r[1], "concept": concept, "end": r[2], "accn": r[3], "name": r[4]}
    return out


def filing_url(cik: int, accn: str | None) -> str | None:
    if not accn or not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accn):
        return None
    return f"https://www.sec.gov/Archives/edgar/data/{cik}/{accn.replace('-', '')}/{accn}-index.htm"


def _days_apart(a: str | None, b: str | None) -> int | None:
    try:
        return abs((date.fromisoformat(a) - date.fromisoformat(b)).days)
    except (TypeError, ValueError):
        return None


def derive(key: str, cur: dict[str, dict], prev: dict[str, tuple] | None = None) -> tuple[dict | None, str | None]:
    """One derived value -> (value, None), or (None, reason) with reason "missing" (an input has no fact), "invalid" (a
    zero / negative denominator or base, a negative capex) or "misaligned" (the inputs' end dates are more than
    MAX_END_GAP days apart, or growth has no concept present in both years / the prior end is not about a year earlier).
    cur = {raw key: value}; prev = {raw key: (current value, year-earlier value)} for the growth metrics, both taken from
    the same concept. The value lists its inputs (value, concept, end, accn)."""
    d = DERIVED[key]
    prev = prev or {}
    fields = ("v", "concept", "end", "accn")
    if key in ("revenue_growth", "eps_growth"):
        k = d["inputs"][0]
        if k not in cur:
            return None, "missing"
        if k not in prev:
            return None, "misaligned"  # a current fact exists, but no concept has both years
        c, p = prev[k]
        gap = _days_apart(c["end"], p["end"])
        if gap is None or not 365 - MAX_END_GAP <= gap <= 365 + MAX_END_GAP:
            return None, "misaligned"
        if p["v"] is None or p["v"] <= 0:  # growth from zero or from a loss has no meaningful sign
            return None, "invalid"
        inputs = {k: {x: c[x] for x in fields}, f"{k}_prior": {x: p[x] for x in fields}}
        return {"v": c["v"] / p["v"] - 1, "concept": None, "end": c["end"], "accn": c["accn"], "inputs": inputs}, None
    if any(k not in cur for k in d["inputs"]):
        return None, "missing"
    ends = [cur[k]["end"] for k in d["inputs"]]
    for i in range(len(ends)):
        for j in range(i + 1, len(ends)):
            gap = _days_apart(ends[i], ends[j])
            if gap is None or gap > MAX_END_GAP:
                return None, "misaligned"
    a = [cur[k]["v"] for k in d["inputs"]]
    if key == "fcf":
        if a[1] < 0:  # capex is a payment: a negative one is a sign problem, not a cash inflow
            return None, "invalid"
        v = a[0] - a[1]
    else:
        if a[1] <= 0:
            return None, "invalid"
        v = a[0] / a[1]
    inputs = {k: {x: cur[k][x] for x in fields} for k in d["inputs"]}
    return {"v": v, "concept": None, "end": max(ends), "accn": cur[d["inputs"][0]]["accn"], "inputs": inputs}, None


# ------------------------------------------------------------------ universe

def _load_ticker_map() -> None:
    """Refresh the SEC ticker table (cached 7 days); a failure leaves whatever is stored, never fails the screen."""
    try:
        edgar.load_tickers()
    except (SourceError, ValueError, OSError):
        pass
    edgar._db()


def _tickers_by_cik(ciks: list[int]) -> dict[int, str]:
    """cik -> one ticker (the shortest, then alphabetical) from the SEC ticker table."""
    if not ciks:
        return {}
    _load_ticker_map()
    out: dict[int, str] = {}
    for i in range(0, len(ciks), 400):
        chunk = ciks[i:i + 400]
        for r in store.rows(f"SELECT cik, ticker FROM us_security WHERE cik IN ({','.join('?' * len(chunk))})", tuple(chunk)):
            cur = out.get(r["cik"])
            if cur is None or (len(r["ticker"]), r["ticker"]) < (len(cur), cur):
                out[r["cik"]] = r["ticker"]
    return out


def _ticker_variants(t: str) -> list[str]:
    t = t.removesuffix(".US")
    out = [t]
    for v in (t.replace(".", "-"), t.replace("-", ".")):  # BRK.B (the usual spelling) vs BRK-B (the SEC's)
        if v not in out:
            out.append(v)
    return out


def resolve_tickers(raw: str) -> tuple[dict[int, str], list[str]]:
    """'AAPL,MSFT' -> ({cik: ticker}, [unresolved tickers]); reads only the stored ticker table (no per-ticker request)."""
    names = []
    for t in re.split(r"[,\s]+", raw.strip().upper()):
        if t and t not in names:
            names.append(t)
    if len(names) > MAX_TICKERS:
        raise XscrError(f"no máximo {MAX_TICKERS} tickers / at most {MAX_TICKERS} tickers")
    _load_ticker_map()
    found: dict[int, str] = {}
    bad = []
    for t in names:
        if not re.fullmatch(r"[A-Z0-9.\-]{1,12}", t):
            bad.append(t)
            continue
        row = None
        for v in _ticker_variants(t):
            row = store.one("SELECT cik FROM us_security WHERE ticker=?", (v,))
            if row:
                break
        if row:
            found.setdefault(int(row["cik"]), t)
        else:
            bad.append(t)
    return found, bad


# ------------------------------------------------------------------ the screen

def _needed_raw(keys: list[str]) -> tuple[list[str], list[str]]:
    """Metric keys -> (raw keys needed for the current period, raw keys needed for the prior period)."""
    cur: list[str] = []
    prev: list[str] = []
    for k in keys:
        d = metric_def(k)
        if d["type"] == "raw":
            if k not in cur:
                cur.append(k)
        else:
            cur += [x for x in d["inputs"] if x not in cur]
            prev += [x for x in d["prior"] if x not in prev]
    return cur, prev


def _fetch(jobs: list[tuple], refresh: bool) -> dict[tuple, dict]:
    """Fetch frames (taxonomy, concept, unit, period) a few at a time (net._throttle still spaces the requests).
    A 403 or a missing user agent aborts the screen; another failure is recorded per frame."""
    res: dict[tuple, dict] = {}

    def one(j):
        try:
            return j, edgar_frames.frame(*j, refresh=refresh)
        except SourceError as e:
            if e.status == 403 or getattr(e, "fatal", False):
                raise
            return j, {"status": "error", "rows": [], "error": str(e), "cache": None, "fetched_at": None}

    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for j, r in ex.map(one, jobs):
            res[j] = r
    return res


def _load_raw(keys: list[str], period: str, refresh: bool, frames_log: list, fetched: dict) -> tuple[dict, dict]:
    """raw key -> ({cik: value} merged by concept priority, {concept: {cik: value}}), through the frames already
    fetched in this call."""
    jobs = []
    for k in keys:
        d = metric_def(k)
        per = period if d["kind"] == "d" else instant_period(period)
        for c in d["concepts"]:
            j = (d["tax"], c, d["unit"], per)
            if j not in fetched and j not in jobs:
                jobs.append(j)
    if len(fetched) + len(jobs) > MAX_FRAMES:
        raise XscrError(f"consulta pede frames demais (máx. {MAX_FRAMES}) / the query needs too many frames (max {MAX_FRAMES})")
    fetched.update(_fetch(jobs, refresh))
    for j in jobs:
        r = fetched[j]
        frames_log.append({"taxonomy": j[0], "concept": j[1], "unit": j[2], "period": j[3], "status": r["status"],
                           "rows": len(r["rows"]), "cache": r.get("cache"), "fetched_at": r.get("fetched_at"),
                           **({"error": r["error"]} if r.get("error") else {})})
    merged, by_concept = {}, {}
    for k in keys:
        d = metric_def(k)
        per = period if d["kind"] == "d" else instant_period(period)
        rows = [(c, fetched[(d["tax"], c, d["unit"], per)]["rows"]) for c in d["concepts"]]
        merged[k] = merge_concepts(rows)
        by_concept[k] = {c: merge_concepts([(c, r)]) for c, r in rows}
    return merged, by_concept


def _joint(key: str, cur_by: dict, prev_by: dict) -> dict[int, tuple]:
    """cik -> (current value, year-earlier value) taken from the FIRST concept (priority order) present in both
    periods: a company that switched tags (Revenues in 2024, RevenueFromContract… in 2023) has no growth, not a bogus one."""
    out: dict[int, tuple] = {}
    for concept in metric_def(key)["concepts"]:
        p = prev_by.get(key, {}).get(concept, {})
        for cik, e in cur_by.get(key, {}).get(concept, {}).items():
            if cik not in out and cik in p:
                out[cik] = (e, p[cik])
    return out


def screen(period: str, where: list[dict], sort: str | None = None, direction: str = "desc", limit: int = DEFAULT_LIMIT,
           tickers: str | None = None, show: list[str] | None = None, refresh: bool = False) -> dict:
    limit = max(1, min(MAX_LIMIT, int(limit)))
    direction = "asc" if str(direction).lower() == "asc" else "desc"
    keys: list[str] = []
    for k in [c["metric"] for c in where] + ([sort] if sort else []) + list(show or []):
        metric_def(k)
        if k not in keys:
            keys.append(k)
    if not keys:
        raise XscrError("informe where= ou sort= / give where= or sort=")
    if sum(1 for k in keys if k.startswith("gaap:")) > MAX_CUSTOM:
        raise XscrError(f"no máximo {MAX_CUSTOM} conceitos livres / at most {MAX_CUSTOM} custom concepts")
    cur_keys, prev_keys = _needed_raw(keys)

    universe_ciks: dict[int, str] | None = None
    unresolved: list[str] = []
    if tickers and tickers.strip():
        universe_ciks, unresolved = resolve_tickers(tickers)

    frames_log: list[dict] = []
    fetched: dict[tuple, dict] = {}
    cur, cur_by = _load_raw(cur_keys, period, refresh, frames_log, fetched)
    prev, prev_by = _load_raw(prev_keys, prior_period(period), refresh, frames_log, fetched) if prev_keys else ({}, {})
    if fetched and all(r["status"] == "error" for r in fetched.values()):
        raise SourceError(SOURCE.split(" (")[0], next(iter(fetched.values()))["error"])
    joint = {k: _joint(k, cur_by, prev_by) for k in prev_keys}

    pool: set[int] = set()
    for m in cur.values():
        pool.update(m)
    universe = set(universe_ciks) if universe_ciks is not None else pool
    # the screen only knows companies that appear in some frame it fetched (the SEC lists no universe of its own)
    names = {}
    for m in cur.values():
        for cik, v in m.items():
            if v.get("name") and cik not in names:
                names[cik] = v["name"]

    def value(key: str, c: dict, jp: dict) -> tuple[dict | None, str | None]:
        if metric_def(key)["type"] == "raw":
            return (c[key], None) if key in c else (None, "missing")
        return derive(key, c, jp)

    reasons = {"missing": {k: 0 for k in keys}, "invalid": {k: 0 for k in keys}, "misaligned": {k: 0 for k in keys}}
    matched: list[tuple[int, dict]] = []
    for cik in sorted(universe):
        c = {k: m[cik] for k, m in cur.items() if cik in m}
        jp = {k: j[cik] for k, j in joint.items() if cik in j}
        vals = {}
        for k in keys:
            vals[k], why = value(k, c, jp)
            if why:
                reasons[why][k] += 1
        if not where or all(vals[w["metric"]] is not None and _holds(vals[w["metric"]]["v"], w["op"], w["value"]) for w in where):
            matched.append((cik, vals))
    missing, invalid, misaligned = reasons["missing"], reasons["invalid"], reasons["misaligned"]

    sort_key = sort or (where[0]["metric"] if where else keys[0])
    nn = [m for m in matched if m[1][sort_key] is not None]
    nulls = [m for m in matched if m[1][sort_key] is None]
    nn.sort(key=lambda m: (m[1][sort_key]["v"], m[0]) if direction == "asc" else (-m[1][sort_key]["v"], m[0]))
    ordered = (nn + sorted(nulls, key=lambda m: m[0]))[:limit]

    tick = _tickers_by_cik([cik for cik, _ in ordered]) if ordered else {}
    if universe_ciks:
        tick = {**tick, **universe_ciks}  # the ticker the user typed wins
    rows = []
    for cik, vals in ordered:
        metrics = {}
        for k in keys:
            v = vals[k]
            if v is None:
                metrics[k] = None
                continue
            entry = {"v": v["v"], "concept": v["concept"], "end": v["end"], "accn": v["accn"], "url": filing_url(cik, v["accn"])}
            if "inputs" in v:
                entry["inputs"] = v["inputs"]
            metrics[k] = entry
        rows.append({"cik": cik, "ticker": tick.get(cik), "name": names.get(cik), "metrics": metrics})

    quarter = "Q" in period
    labels = {}
    for k in keys:
        d = metric_def(k)
        pt, en = d["pt"], d["en"]
        if quarter and k in ("roe", "roa"):
            pt, en = f"{pt} — trimestre, não anualizado", f"{en} — quarter, not annualised"
        labels[k] = {"pt": pt, "en": en, "fmt": d["fmt"]}
    notes = []
    errs = [f for f in frames_log if f["status"] == "error"]
    if errs:
        notes.append({"pt": f"{len(errs)} frame(s) não puderam ser lidos (rede): as empresas dependentes aparecem como sem dado.",
                      "en": f"{len(errs)} frame(s) could not be read (network): the companies that depend on them show as missing."})
    none = [f for f in frames_log if f["status"] == "none"]
    if none:
        notes.append({"pt": f"{len(none)} frame(s) inexistentes na SEC (404) para este período: sem dados, não zero.",
                      "en": f"{len(none)} frame(s) do not exist at the SEC (404) for this period: no data, not zero."})
    if any(misaligned.values()):
        n = sum(misaligned.values())
        notes.append({"pt": f"Valores derivados anulados por datas finais incompatíveis (>{MAX_END_GAP} dias) ou conceitos diferentes entre os anos: {n}.",
                      "en": f"Derived values nulled for end dates more than {MAX_END_GAP} days apart or different concepts across years: {n}."})
    if unresolved:
        notes.append({"pt": f"Tickers sem CIK na SEC: {', '.join(unresolved[:20])}.", "en": f"Tickers without a SEC CIK: {', '.join(unresolved[:20])}."})
    recent = (date.today() - edgar_frames.period_end(period)).days < 120
    if recent:
        notes.append({"pt": "Período encerrado há menos de 120 dias: muitas empresas ainda não reportaram, o universo está provavelmente incompleto.",
                      "en": "The period ended less than 120 days ago: many companies have not filed yet, so the universe is probably incomplete."})
    return {
        "period": period, "prior_period": prior_period(period) if prev_keys else None, "instant_period": instant_period(period),
        "conditions": [{**w, "label": labels[w["metric"]]} for w in where], "sort": sort_key, "dir": direction, "limit": limit,
        "metrics": labels, "rows": rows,
        "counts": {"universe": len(universe), "matched": len(matched), "returned": len(rows), "missing": missing,
                   "invalid": invalid, "misaligned": misaligned, "unresolved_tickers": len(unresolved)},
        "universe": {"kind": "tickers" if universe_ciks is not None else ALL, "size": len(universe), "unresolved": unresolved,
                     "probably_partial": recent},
        "frames": frames_log, "notes": notes, "caveats": CAVEATS, "source": SOURCE, "ingested_at": now_iso(),
        "stale": any(f.get("cache") == "stale" for f in frames_log),
    }


CAVEATS = [
    {"pt": "Fiscal ≠ calendário: a SEC devolve, para cada empresa, o fato que melhor cobre o período civil (±30 dias); cada valor mostra sua data final (end) e o documento (accn).",
     "en": "Fiscal year ≠ calendar year: for each company the SEC returns the fact that best fits the calendar period (±30 days); every value shows its own end date and filing (accn)."},
    {"pt": "Universo = empresas presentes em algum dos frames consultados (filers que reportam em XBRL); não é uma lista completa do mercado. 'Sem dado' conta as empresas do universo que não têm aquela métrica; com uma única métrica ele é sempre 0.",
     "en": "Universe = companies present in at least one of the frames queried (XBRL filers); not a complete market list. 'Missing' counts universe companies without that metric; with a single metric it is always 0."},
    {"pt": "Dado ausente nunca vira zero: a empresa fica fora da condição e é contada em 'sem dado'. Razão com denominador zero ou negativo (PL, ativo, receita, passivo circulante) é nula e contada em 'inválido'.",
     "en": "Missing data never becomes zero: the company is left out of the condition and counted as missing. A ratio with a zero or negative (equity, assets, revenue, current liabilities) denominator is null and counted as invalid."},
    {"pt": "Datas incompatíveis: um valor derivado é nulo quando as datas finais dos insumos diferem em mais de 45 dias (ex.: lucro de um ano fiscal em setembro sobre um balanço de dezembro) e é contado em 'datas incompatíveis'. O crescimento a/a exige o mesmo conceito nos dois anos (o primeiro, na ordem de prioridade, presente em ambos) e período anterior com fim cerca de um ano antes.",
     "en": "Misaligned dates: a derived value is null when its inputs' end dates are more than 45 days apart (e.g. a September-fiscal-year profit over a December balance sheet) and is counted as misaligned. YoY growth needs the same concept in both years (the first in priority present in both) and a prior period ending about a year earlier."},
    {"pt": "Conceitos sinônimos são mesclados por empresa na ordem de prioridade indicada; a coluna de origem diz qual conceito foi usado. Empresas diferentes podem usar conceitos diferentes.",
     "en": "Synonym concepts are merged per company in the stated priority; the source column says which concept was used. Different companies may use different concepts."},
    {"pt": "ROE e ROA usam o saldo final do período (não a média) e, em trimestre, não são anualizados; dívida/PL usa só a dívida de longo prazo não circulante (LongTermDebtNoncurrent); FCF = caixa operacional − capex (sem a tag de capex, ou com capex negativo, não há FCF).",
     "en": "ROE and ROA use the period-end balance (not the average) and are not annualised for a quarter; debt/equity uses noncurrent long-term debt only (LongTermDebtNoncurrent); FCF = operating cash flow − capex (no capex tag, or a negative capex, means no FCF)."},
    {"pt": "Frames de trimestre (CY2024Q3) são durações de ~91 dias; o 4º trimestre quase nunca é reportado isoladamente (use o ano). Períodos encerrados há menos de 120 dias têm universo provavelmente incompleto. Dados de empresas podem ser reapresentados.",
     "en": "Quarter frames (CY2024Q3) are ~91-day durations; Q4 is almost never reported on its own (use the year). A period that ended less than 120 days ago probably has an incomplete universe. Companies may restate."},
]


# ------------------------------------------------------------------ routes

def _flag(v) -> bool:
    return str(v or "").strip().lower() in ("1", "true", "yes", "sim", "on")


def h_xscr(q):
    period = parse_period(q.get("period"))
    where = parse_where(q.get("where"))
    sort = (q.get("sort") or "").strip() or None
    if sort:
        metric_def(sort)
    try:
        limit = int(q.get("limit") or DEFAULT_LIMIT)
    except ValueError as e:
        raise XscrError("limit inválido / invalid limit") from e
    show = [s.strip() for s in (q.get("show") or "").split(",") if s.strip()]
    return screen(period, where, sort, q.get("dir") or "desc", limit, q.get("tickers"), show, _flag(q.get("refresh")))


def catalogue() -> dict:
    metrics = []
    for k, d in METRICS.items():
        metrics.append({"key": k, "type": "raw", "pt": d["pt"], "en": d["en"], "unit": d["unit"], "kind": "duration" if d["kind"] == "d" else "instant",
                        "taxonomy": d["tax"], "concepts": d["concepts"], "fmt": d["fmt"]})
    for k, d in DERIVED.items():
        metrics.append({"key": k, "type": "derived", "pt": d["pt"], "en": d["en"], "formula": d["formula"], "inputs": d["inputs"],
                        "prior": d["prior"], "fmt": d["fmt"]})
    return {"metrics": metrics, "ops": list(OPS),
            "units": {"money": "USD (raw dollars: 10 billion = 1e10)", "ratio": "decimal (20 % = 0.2)", "eps": "USD per share"},
            "custom": {"syntax": "gaap:<Concept>[:USD|USDps|shares|pure][:d|i]", "concept_pattern": edgar_frames.CONCEPT_RE.pattern,
                       "units": list(_CUSTOM_UNIT), "max": MAX_CUSTOM},
            "periods": {"annual": "CY2024", "quarter": "CY2024Q3", "instant": "balance-sheet metrics use the instant at the period end"},
            "max_conditions": MAX_CONDITIONS, "max_tickers": MAX_TICKERS, "max_limit": MAX_LIMIT, "default_limit": DEFAULT_LIMIT,
            "caveats": CAVEATS}


def h_concepts(q):
    return catalogue()


ROUTES_GET = [
    (r"^/api/xscr$", h_xscr),
    (r"^/api/xscr/concepts$", h_concepts),
]
