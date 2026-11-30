"""FII analytics (FII, FIIS) on brapi Pro data.

Per fund: profile + administrator, brapi's own indicators (VP/cota, P/VP,
DY 12m/1m, cotistas, PL, ativo, vacância) and metrics computed here, each
labelled with its basis ("provided" = brapi as is, "computed" = derived here):

  * DY 12m (calc.)  = Σ rendimentos with data-com in the 12 complete months
    before the reference month ÷ latest price. Amortizações are capital
    returned, never yield (brapi's own docs say not to add them).
  * P/VP (calc.)    = latest price ÷ VP/cota (brapi's priceToNav uses the
    month-end price of its indicators; ours uses the latest close).
  * Consistency     = months with a rendimento in that same 12-month window,
    months_paid / 12, mean / population stdev / CV of the monthly amounts
    (an unpaid month counts as 0). Months before the fund's first rendimento
    on record are outside its history and are not counted ("months_considered").

Missing inputs give null, never 0. Peers: same segmentoAtuacao from brapi's FII
list (segmentType when the segment is unknown), brapi-provided P/VP and DY 12m,
median over peers only. The FIIS screen reuses screen.py's grammar over a
metrics dict per fund (names in SCREEN_FIELDS).

Panel sections loaded on demand (one route each, every value labelled):
  /history    monthly P/VP, DY 12m, VP/cota … (/fii/indicators/history) with
              min/max/mean/percentile of the window and VP/cota CAGR (computed),
              quarterly vacancy (/fii/properties/history), 12m price and total
              return from /fii/historical adjusted closes (computed);
  /portfolio  latest quarterly portfolio with allocation shares of the priced
              classes and top-5 concentration (computed), allocation history;
  /reports    monthly CVM informes with leverage and liquid share (computed),
              annual informes and audited DFIN filings (fnet links).

Routes are exposed via ROUTES_GET for app.py to mount.
"""

import re
import statistics
from datetime import date, timedelta

from . import brapifirst
from . import config, fixtures, screen, store
from .net import SourceError
from .sources import brapi, brapi_fii

# screen name -> list field (all brapi-provided values from /fii/list)
SCREEN_FIELDS = {"preco": "price", "vp_cota": "nav_per_share", "pvp": "p_vp", "dy": "dy_12m", "cotistas": "investors"}
_FII = re.compile(r"^[A-Z]{4}1[1-5][A-Z]?$")
_FIX_SYMBOLS = {r[0] for r in brapi_fii._FIX}


def _f(v):
    return brapi_fii._num(v)


def _month(ev: dict) -> str | None:
    d = ev.get("ex_date") or ev.get("pay_date")
    return d[:7] if d else None


def _is_income(ev: dict) -> bool:
    return (ev.get("label") or "").startswith("RENDIMENTO") and _f(ev.get("rate")) is not None


def window(asof: date, n: int = 12) -> list[str]:
    """The n complete months before asof's month, oldest first ('YYYY-MM')."""
    y, m = asof.year, asof.month
    out = []
    for _ in range(n):
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
        out.append(f"{y:04d}-{m:02d}")
    return out[::-1]


def monthly(divs: list[dict]) -> dict[str, dict]:
    """month -> {"rendimento": Σ R$/cota, "amortizacao": Σ R$/cota, "events": n} by data-com month."""
    out: dict[str, dict] = {}
    for ev in divs or []:
        mo = _month(ev)
        rate = _f(ev.get("rate"))
        if not mo or rate is None:
            continue
        b = out.setdefault(mo, {"rendimento": 0.0, "amortizacao": 0.0, "events": 0})
        b["events"] += 1
        b["rendimento" if _is_income(ev) else "amortizacao"] += rate
    return out


def consistency(divs: list[dict], asof: date) -> dict:
    """Rendimento regularity over the 12 complete months before asof (see module docstring)."""
    win = window(asof)
    income = [ev for ev in divs or [] if _is_income(ev) and _month(ev)]
    empty = {"window": [win[0], win[-1]], "months_paid": None, "months_considered": 0, "ratio": None,
             "avg": None, "stdev": None, "cv": None, "min": None, "max": None, "sum": None, "basis": "computed"}
    if not income:
        return empty
    first = min(_month(ev) for ev in income)
    by_m = monthly(income)
    months = [m for m in win if m >= first]
    if not months:
        return empty
    vals = [by_m.get(m, {}).get("rendimento", 0.0) for m in months]
    paid = sum(1 for v in vals if v > 0)
    avg = statistics.fmean(vals)
    sd = statistics.pstdev(vals) if len(vals) > 1 else 0.0
    return {**empty, "months_paid": paid, "months_considered": len(months), "ratio": paid / 12,
            "avg": avg, "stdev": sd, "cv": sd / avg if avg > 0 else None, "min": min(vals), "max": max(vals),
            "sum": sum(vals), "partial": len(months) < 12}


def trailing_dy(divs: list[dict], price, asof: date) -> dict:
    """Σ rendimentos (12 complete months) ÷ price. None without price or without any rendimento data."""
    c = consistency(divs, asof)
    price = _f(price)
    value = c["sum"] / price if c["sum"] is not None and price and price > 0 else None
    return {"value": value, "sum_12m": c["sum"], "price": price, "window": c["window"],
            "partial": c.get("partial", False), "basis": "computed"}


def pvp(price, nav):
    price, nav = _f(price), _f(nav)
    return price / nav if price is not None and nav and nav > 0 else None


def chart_months(divs: list[dict], asof: date, n: int = 24) -> list[dict]:
    """Last n complete months for the bar chart; months before the first record are null (no history)."""
    by_m = monthly(divs)
    first = min(by_m) if by_m else None
    out = []
    for m in window(asof, n):
        b = by_m.get(m)
        known = first is not None and m >= first
        out.append({"month": m, "rendimento": (b or {}).get("rendimento", 0.0) if known else None,
                    "amortizacao": (b or {}).get("amortizacao", 0.0) if known else None,
                    "events": (b or {}).get("events", 0)})
    return out


# ------------------------------------------------------------------ peers / screen

def _sort(rows: list[dict], sort: str | None) -> list[dict]:
    """'dy' ascending, '-dy' descending (screen names or row fields); missing values last."""
    if not sort:
        return rows
    key = sort.lstrip("-").lower()
    field = SCREEN_FIELDS.get(key, key)
    have = [r for r in rows if r.get(field) is not None]
    have.sort(key=lambda r: r["symbol"])  # stable tie-break by ticker
    have.sort(key=lambda r: r[field].lower() if isinstance(r[field], str) else r[field], reverse=sort.startswith("-"))
    return have + [r for r in rows if r.get(field) is None]


def peers(symbol: str, fiis: list[dict], sort: str = "-dy", n: int = 15) -> dict:
    """Same-segment funds from the FII list (target excluded), sorted; median over peers."""
    symbol = symbol.upper()
    me = next((f for f in fiis if f["symbol"] == symbol), None)
    seg = (me or {}).get("segment")
    by = "segment"
    if not seg:
        seg, by = (me or {}).get("segment_type"), "segment_type"
    if not seg:
        return {"segment": None, "by": None, "rows": [], "target": me, "median": {}, "count": 0}
    rows = [f for f in fiis if f.get(by) == seg and f["symbol"] != symbol]
    rows = _sort(rows, sort)
    med = {}
    for k in ("p_vp", "dy_12m", "price", "nav_per_share", "investors"):
        xs = [r[k] for r in rows if r.get(k) is not None]
        med[k] = statistics.median(xs) if xs else None
    return {"segment": seg, "by": by, "rows": rows[:n], "target": me, "median": med, "count": len(rows),
            "basis": "provided"}


def metrics_of(f: dict) -> dict:
    return {name: f.get(field) for name, field in SCREEN_FIELDS.items()}


def screen_funds(fiis: list[dict], expr: str, policy: str = "exclude") -> dict:
    """screen.py grammar over brapi-list metrics; same coverage + missing policy semantics."""
    if policy not in ("exclude", "fail"):
        raise ValueError("policy deve ser exclude ou fail / policy must be exclude or fail")
    p = screen.Parser(screen.tokenize(expr))
    tree = p.parse()
    unknown = screen.names(tree) - set(SCREEN_FIELDS)
    if unknown:
        raise ValueError(f"métrica desconhecida: {', '.join(sorted(unknown))}. Disponíveis: {', '.join(SCREEN_FIELDS)} / unknown metric: {', '.join(sorted(unknown))}. Available: {', '.join(SCREEN_FIELDS)}")
    coverage = []
    for node in p.comparisons:
        need = screen.names(node)
        have = sum(1 for f in fiis if all(metrics_of(f).get(x) is not None for x in need))
        coverage.append({"criterion": node[4], "available": have, "total": len(fiis)})
    out, excluded = [], 0
    for f in fiis:
        try:
            ok = screen.evaluate(tree, metrics_of(f), policy)
        except screen.Missing:
            if policy == "exclude":
                excluded += 1
                continue
            ok = False
        if ok:
            out.append(f)
    return {"rows": out, "coverage": coverage, "excluded_missing": excluded}


# ------------------------------------------------------------------ detail

def _is_fixture(symbol: str) -> bool:
    return config.MODE == "fixtures" or symbol in _FIX_SYMBOLS


def _prices(symbol: str, errors: list[str]) -> list[dict]:
    """Daily closes from price_bar after brapi.history (1y; paid token), any source, newest last.

    A failed refresh is reported but bars already stored (earlier brapi runs, COTAHIST) still count.
    """
    try:
        brapi.history(symbol, "1y")
    except (SourceError, LookupError, ValueError) as e:
        errors.append(f"cotações: {e}")
    rows = store.rows("SELECT date, close, source, ingested_at FROM price_bar WHERE ticker=? AND close IS NOT NULL "
                      "ORDER BY date", (symbol,))
    merged = {}
    for r in rows:
        merged.setdefault(r["date"], r)
    return [merged[d] for d in sorted(merged)][-260:]


def build(symbol: str, ind: dict, divs: list[dict] | None, props: dict | None, prices: list[dict],
          fiis: list[dict] | None, asof: date, sort: str = "-dy") -> dict:
    """Assemble the FII view from parsed parts (pure; shared by live and fixtures)."""
    fund, admin = ind["fund"], ind["admin"]
    last = prices[-1] if prices else None
    price = _f(last["close"]) if last else fund.get("price")
    price_basis = {"value": price, "date": last["date"] if last else fund.get("as_of"),
                   "from": "close" if last else "indicators"}
    cons = consistency(divs or [], asof) if divs is not None else None
    dy = trailing_dy(divs, price, asof) if divs is not None else None
    income = [ev for ev in divs or [] if _is_income(ev)]

    def m(key, pt, en, kind, value, basis, note=None):
        return {"key": key, "pt": pt, "en": en, "kind": kind, "value": _f(value) if kind != "text" else value,
                "basis": basis if value is not None else None, "note": note}
    metrics = [
        m("price", "Cotação", "Price", "price", price, "provided",
          f"{'fechamento' if last else 'indicadores'} {price_basis['date'] or ''}".strip()),
        m("nav_per_share", "VP/cota", "NAV/share", "price", fund.get("nav_per_share"), "provided", fund.get("as_of")),
        m("p_vp_calc", "P/VP (calc.)", "P/NAV (calc.)", "multiple", pvp(price, fund.get("nav_per_share")), "computed",
          "cotação ÷ VP/cota"),
        m("p_vp", "P/VP (brapi)", "P/NAV (brapi)", "multiple", fund.get("p_vp"), "provided", fund.get("as_of")),
        m("dy_calc", "DY 12m (calc.)", "12m yield (calc.)", "pct", dy and dy["value"], "computed",
          f"{dy['window'][0]}…{dy['window'][1]}" + (" · histórico parcial" if dy.get("partial") else "") if dy else None),
        m("dy_12m", "DY 12m (brapi)", "12m yield (brapi)", "pct", fund.get("dy_12m"), "provided", fund.get("as_of")),
        m("dy_1m", "DY 1m (brapi)", "1m yield (brapi)", "pct", fund.get("dy_1m"), "provided", fund.get("as_of")),
        m("last_income", "Último rendimento", "Last distribution", "price", income[0]["rate"] if income else None,
          "provided", income[0]["ex_date"] if income else None),
        m("avg_12m", "Média mensal 12m", "12m monthly mean", "price", cons and cons["avg"], "computed"),
        m("months_paid", "Meses pagos (12m)", "Months paid (12m)", "count", cons and cons["months_paid"], "computed",
          f"{cons['months_considered']} meses no histórico" if cons and cons["months_considered"] < 12 else None),
        m("cv", "Coef. variação", "Coeff. of variation", "pct", cons and cons["cv"], "computed", "desvio-padrão ÷ média"),
        m("monthly_return", "Retorno no mês", "Monthly return", "pct", fund.get("monthly_return"), "provided",
          fund.get("as_of")),
        m("vacancy", "Vacância física", "Vacancy", "pct", (props or {}).get("vacancy_rate"), "provided",
          (props or {}).get("reference_date")),
        m("investors", "Cotistas", "Unitholders", "count", fund.get("investors"), "provided", fund.get("as_of")),
        m("shares", "Cotas emitidas", "Units outstanding", "count", fund.get("shares"), "provided", fund.get("as_of")),
        m("equity", "Patrimônio líquido", "Net assets", "money", fund.get("equity"), "provided", fund.get("as_of")),
        m("total_assets", "Ativo total", "Total assets", "money", fund.get("total_assets"), "provided", fund.get("as_of")),
    ]
    peer = peers(symbol, fiis, sort) if fiis else None
    return {
        "symbol": symbol, "name": fund.get("name"), "profile": fund, "admin": admin, "metrics": metrics,
        "price": price_basis, "rendimentos": divs, "monthly": chart_months(divs or [], asof) if divs is not None else None,
        "consistency": cons, "dy_calc": dy, "properties": props, "peers": peer, "prices": prices,
        "asof": asof.isoformat(),
    }


def detail(symbol: str, force: bool = False, asof: date | None = None, sort: str = "-dy") -> dict:
    symbol = symbol.upper()
    if not _FII.match(symbol):
        raise ValueError(f"{symbol} não parece um ticker de FII (ex.: HGLG11) / {symbol} does not look like a FII ticker (e.g. HGLG11)")
    asof = asof or date.today()
    if _is_fixture(symbol):
        bars = [{"date": b["date"], "close": b["close"], "adj_close": b["adj_close"]}
                for b in brapi_fii.fixture_historical(symbol)]
        out = build(symbol, brapi_fii.fixture_indicators(symbol), brapi_fii.fixture_dividends(symbol, asof),
                    brapi_fii.fixture_properties(symbol), bars, brapi_fii.fixture_list(), asof, sort)
        return {**out, "errors": [], "source": fixtures.SOURCE, "ingested_at": None, "stale": False, "fixture": True,
                "sources": {}}
    ind = brapi_fii.indicators(symbol, force)  # TokenMissing / LookupError / SourceError propagate
    errors, srcs = [], {"indicators": {"source": ind["source"], "ingested_at": ind["ingested_at"], "stale": ind["stale"]}}

    def attempt(name, fn):
        try:
            r = fn()
        except (SourceError, LookupError) as e:
            errors.append(f"{name}: {e}")
            return None
        if isinstance(r, dict) and "source" in r:
            srcs[name] = {"source": r["source"], "ingested_at": r.get("ingested_at"), "stale": r.get("stale", False)}
        return r
    d = attempt("rendimentos", lambda: brapi_fii.dividends(symbol, force, asof))
    p = attempt("imóveis", lambda: brapi_fii.properties(symbol, force))
    lst = attempt("lista", lambda: brapi_fii.fii_list(force))
    # Prices: /fii/historical first (adjusted close included); brapi.history / price_bar as fallback.
    h = attempt("cotações", lambda: brapi_fii.historical(symbol, force, asof))
    bars = [{"date": b["date"], "close": b["close"], "adj_close": b["adj_close"]}
            for b in (h or {}).get("bars") or [] if b["close"] is not None]
    if not bars:
        srcs.pop("cotações", None)
        prices = _prices(symbol, errors)
        if prices:
            srcs["cotações"] = {"source": prices[-1]["source"], "ingested_at": prices[-1]["ingested_at"], "stale": False}
        bars = [{"date": b["date"], "close": b["close"], "adj_close": None} for b in prices]
    out = build(symbol, ind, d["items"] if d else None, p["data"] if p else None, bars,
                lst["fiis"] if lst else None, asof, sort)
    ingested = [s["ingested_at"] for s in srcs.values() if s.get("ingested_at")]
    return {**out, "errors": errors, "sources": srcs, "source": brapi_fii.SOURCE,
            "ingested_at": min(ingested) if ingested else None, "stale": any(s["stale"] for s in srcs.values())}


def fund_list(segment: str | None = None, seg_type: str | None = None, expr: str | None = None,
              policy: str = "exclude", sort: str | None = "-dy", limit: int = 500, force: bool = False, filters: dict | None = None) -> dict:
    if config.MODE == "fixtures":
        lst = {"fiis": brapi_fii.fixture_list(), "source": fixtures.SOURCE, "ingested_at": None, "stale": False}
    elif segment or seg_type or filters:
        params = {"segmentoAtuacao": segment, "segmentType": seg_type, "limit": 100,
                  "refresh": "1" if force else None, **(filters or {})}
        rows = []
        page = 1
        while True:
            lst = brapi_fii.endpoint("list", {**params, "page": page})
            rows.extend(brapi_fii.parse_fund(row) for row in lst.get("fiis") or [])
            if not (lst.get("pagination") or {}).get("hasNextPage"):
                break
            page += 1
        lst["fiis"] = rows
    else:
        lst = brapi_fii.fii_list(force)
    allf = lst["fiis"]
    rows = allf
    if segment and config.MODE == "fixtures":
        s = segment.strip().lower()
        rows = [f for f in rows if (f.get("segment") or "").lower() == s]
    if seg_type and config.MODE == "fixtures":
        s = seg_type.strip().lower()
        rows = [f for f in rows if (f.get("segment_type") or "").lower() == s]
    universe = len(rows)
    scr = screen_funds(rows, expr, policy) if expr and expr.strip() else {"rows": rows, "coverage": [],
                                                                         "excluded_missing": 0}
    out = _sort(scr["rows"], sort)
    count = lambda k: sorted(((v, sum(1 for f in allf if f.get(k) == v)) for v in {f.get(k) for f in allf if f.get(k)}),
                             key=lambda x: -x[1])
    return {"fiis": out[:max(1, min(int(limit), 2000))], "matches": len(out), "universe": universe,
            "total": len(allf), "coverage": scr["coverage"], "excluded_missing": scr["excluded_missing"],
            "expr": expr or None, "policy": policy, "sort": sort,
            "segments": [{"name": v, "n": n} for v, n in count("segment")],
            "types": [{"name": v, "n": n} for v, n in count("segment_type")],
            "metrics": list(SCREEN_FIELDS), "fields": SCREEN_FIELDS,
            "source": lst["source"], "ingested_at": lst["ingested_at"], "stale": lst["stale"],
            "fixture": config.MODE == "fixtures"}


# ------------------------------------------------------------------ history / portfolio / informes

def series_stats(rows: list[dict], key: str) -> dict:
    """min / max / mean / median of a monthly series, the latest value and where it sits (computed).

    percentile = share of points <= the latest one (1.0 = highest of the window).
    """
    pts = [(r["date"], r[key]) for r in rows if r.get(key) is not None]
    if not pts:
        return {"n": 0, "first": None, "last": None, "min": None, "max": None, "mean": None, "median": None,
                "percentile": None, "change": None, "from": None, "to": None, "basis": "computed"}
    vals = [v for _, v in pts]
    cur = vals[-1]
    return {"n": len(vals), "first": vals[0], "last": cur, "min": min(vals), "max": max(vals),
            "mean": statistics.fmean(vals), "median": statistics.median(vals),
            "percentile": sum(1 for v in vals if v <= cur) / len(vals),
            "change": cur / vals[0] - 1 if vals[0] else None, "from": pts[0][0], "to": pts[-1][0], "basis": "computed"}


def cagr(first, last, d0: str | None, d1: str | None):
    """Annualised growth between two dated values; None for < 1 year of data or non-positive inputs."""
    first, last = _f(first), _f(last)
    if not first or first <= 0 or last is None or last <= 0 or not d0 or not d1:
        return None
    years = (date.fromisoformat(d1[:10]) - date.fromisoformat(d0[:10])).days / 365.25
    return (last / first) ** (1 / years) - 1 if years >= 1 else None


def price_returns(bars: list[dict], days: int = 365, dividends: list[dict] | None = None) -> dict:
    """Price and total return over the last `days` calendar days of bars.

    With dividends (rendimentos and amortizações, keyed by data-com `ex_date`), the total return is
    built in-house: each cash event is reinvested at the close of the first session after its
    data-com. Without them it falls back to brapi's adjustedClose, labelled as such."""
    bars = [b for b in bars if b.get("close") is not None]
    if len(bars) < 2:
        return {"price_return": None, "total_return": None, "from": None, "to": None, "basis": "computed",
                "total_basis": None}
    end = bars[-1]
    cutoff = (date.fromisoformat(end["date"]) - timedelta(days=days)).isoformat()
    window = [b for b in bars if b["date"] >= cutoff] or bars
    start = window[0]
    price_ret = end["close"] / start["close"] - 1 if start["close"] else None
    events = [d for d in dividends or [] if d.get("ex_date") and d.get("rate")
              and start["date"] <= d["ex_date"] < end["date"]]
    if dividends is not None and start["close"]:
        shares = 1.0
        for d in sorted(events, key=lambda d: d["ex_date"]):
            ex_bar = next((b for b in window if b["date"] > d["ex_date"] and b["close"]), None)
            if ex_bar:
                shares *= 1 + d["rate"] / ex_bar["close"]
        total, basis = shares * end["close"] / start["close"] - 1, "rendimentos reinvestidos (calculado)"
    elif start.get("adj_close") and end.get("adj_close") is not None:
        total, basis = end["adj_close"] / start["adj_close"] - 1, "adjustedClose brapi"
    else:
        total, basis = None, None
    return {"price_return": price_ret, "total_return": total, "from": start["date"], "to": end["date"],
            "basis": "computed", "total_basis": basis, "events": len(events)}


def allocation_shares(allocs: list[dict]) -> dict:
    """Share of each asset class in the priced part of the portfolio.

    Classes without a declared value (brapi: real_estate is not priced in the
    quarterly report) get share None and are listed in `unpriced`, never 0.
    """
    priced = [a for a in allocs if a.get("value") is not None]
    total = sum(a["value"] for a in priced) if priced else None
    rows = [{**a, "share": a["value"] / total if a.get("value") is not None and total else None} for a in allocs]
    rows.sort(key=lambda a: (a["value"] is None, -(a["value"] or 0)))
    return {"rows": rows, "priced_total": total, "unpriced": [a["asset_class"] for a in allocs if a.get("value") is None],
            "basis": "computed"}


def concentration(items: list[dict], total, n: int = 5) -> dict:
    """Top-n holdings by value and their share of `total` (declared value); None without a total."""
    ranked = sorted((h for h in items if h.get("value") is not None), key=lambda h: -h["value"])
    total = _f(total)
    top = sum(h["value"] for h in ranked[:n]) if ranked else None
    return {"top": ranked[:n], "top_value": top, "top_share": top / total if top is not None and total else None,
            "n": n, "basis": "computed"}


def allocation_matrix(hist: list[dict]) -> dict:
    """Quarterly allocation history as {classes, rows: [{date, values: {class: value|None}, total}]}."""
    classes = sorted({a["asset_class"] for h in hist for a in h["allocations"] if a.get("asset_class")})
    rows = []
    for h in hist:
        vals = {a["asset_class"]: a.get("value") for a in h["allocations"]}
        priced = [v for v in vals.values() if v is not None]
        rows.append({"date": h["reference_date"], "values": {c: vals.get(c) for c in classes},
                     "total": sum(priced) if priced else None,
                     "declared_value": h["summary"].get("declared_value")})
    return {"classes": classes, "rows": rows}


# Monthly informe asset lines shown as a breakdown of total assets (keys from brapi_fii.REPORT_FIELDS).
ASSET_LINES = ["cash", "government_bonds", "private_bonds", "fixed_income_funds", "real_estate",
               "real_estate_company_shares", "real_estate_company_units", "cri", "lci", "fii_holdings",
               "rental_receivables", "other_receivables"]
LIABILITY_LINES = ["distributions_payable", "admin_fees_payable", "real_estate_obligations"]
LIQUID = ("cash", "government_bonds", "private_bonds", "fixed_income_funds")


def report_ratios(r: dict) -> dict:
    """Per informe: leverage = liabilities ÷ total assets; liquid share = (cash + bonds + RF funds) ÷ total assets."""
    ta = r.get("total_assets")
    liquid = [r[k] for k in LIQUID if r.get(k) is not None]
    return {"leverage": _div(r.get("total_liabilities"), ta), "liquid_share": _div(sum(liquid), ta) if liquid else None,
            "basis": "computed"}


def breakdown(r: dict, lines: list[str], total_key: str) -> list[dict]:
    total = r.get(total_key)
    return [{"key": k, "value": r.get(k), "share": _div(r.get(k), total)} for k in lines]


def _div(a, b):
    a, b = _f(a), _f(b)
    return a / b if a is not None and b else None


def _run_parts(symbol: str, parts: dict, fixture: bool) -> dict:
    """Run {name: (live_fn, fixture_fn)}; a failed part becomes an error line, not a failed panel."""
    out, errors, srcs = {}, [], {}
    for name, (live, fake) in parts.items():
        if fixture:
            out[name] = fake()
            continue
        try:
            r = live()
        except (SourceError, LookupError) as e:
            if isinstance(e, brapi_fii.TokenMissing):
                raise
            errors.append(f"{name}: {e}")
            out[name] = None
            continue
        srcs[name] = {"source": r["source"], "ingested_at": r.get("ingested_at"), "stale": r.get("stale", False)}
        out[name] = r.get("rows", r.get("data", r.get("bars")))
    ingested = [s["ingested_at"] for s in srcs.values() if s.get("ingested_at")]
    meta = {"errors": errors, "sources": srcs, "fixture": fixture,
            "source": fixtures.SOURCE if fixture else brapi_fii.SOURCE,
            "ingested_at": min(ingested) if ingested else None, "stale": any(s["stale"] for s in srcs.values())}
    return {"symbol": symbol, **out, **meta}


def _check(symbol: str) -> str:
    symbol = symbol.upper()
    if not _FII.match(symbol):
        raise ValueError(f"{symbol} não parece um ticker de FII (ex.: HGLG11) / {symbol} does not look like a FII ticker (e.g. HGLG11)")
    return symbol


def history_view(symbol: str, force: bool = False, asof: date | None = None) -> dict:
    """Monthly indicator history (P/VP, DY, VP/cota), quarterly vacancy and 12m price / total return."""
    symbol, asof = _check(symbol), asof or date.today()
    B = brapi_fii
    out = _run_parts(symbol, {
        "indicators": (lambda: B.indicators_history(symbol, force, asof), lambda: B.fixture_indicators_history(symbol)),
        "vacancy": (lambda: B.properties_history(symbol, force, asof), lambda: B.fixture_properties_history(symbol)),
        "bars": (lambda: B.historical(symbol, force, asof), lambda: B.fixture_historical(symbol)),
        "dividends": (lambda: {**(d := B.dividends(symbol, force, asof)), "rows": d["items"]},
                      lambda: B.fixture_dividends(symbol, asof)),
    }, _is_fixture(symbol))
    ind = out["indicators"] or []
    nav = series_stats(ind, "nav_per_share")
    out["stats"] = {k: series_stats(ind, k) for k in ("p_vp", "dy_12m", "nav_per_share", "price", "investors")}
    out["nav_cagr"] = cagr(nav["first"], nav["last"], nav["from"], nav["to"])
    out["returns"] = price_returns(out["bars"] or [], dividends=out.pop("dividends"))
    return out


def portfolio_view(symbol: str, force: bool = False, asof: date | None = None) -> dict:
    """Latest quarterly portfolio (allocations, holdings, concentration) + allocation history."""
    symbol, asof = _check(symbol), asof or date.today()
    B = brapi_fii
    out = _run_parts(symbol, {
        "portfolio": (lambda: B.portfolio(symbol, force), lambda: B.fixture_portfolio(symbol)),
        "history": (lambda: B.portfolio_history(symbol, force, asof), lambda: B.fixture_portfolio_history(symbol)),
    }, _is_fixture(symbol))
    pf = out["portfolio"]
    if pf:
        holdings = pf["financial_assets"] + pf["fund_holdings"]
        out["allocation"] = allocation_shares(pf["allocations"])
        out["concentration"] = concentration(holdings, pf["summary"].get("declared_value"))
    else:
        out["allocation"] = out["concentration"] = None
    out["matrix"] = allocation_matrix(out["history"] or [])
    return out


def reports_view(symbol: str, force: bool = False, asof: date | None = None) -> dict:
    """Monthly CVM informes (asset/liability breakdown, ratios) + annual informes + audited DFIN filings."""
    symbol, asof = _check(symbol), asof or date.today()
    B = brapi_fii
    out = _run_parts(symbol, {
        "monthly": (lambda: B.reports(symbol, force, asof), lambda: B.fixture_reports(symbol)),
        "annual": (lambda: B.annual_reports(symbol, force), lambda: B.fixture_annual_reports(symbol)),
        "financials": (lambda: B.financials(symbol, force), lambda: B.fixture_financials(symbol)),
    }, _is_fixture(symbol))
    out["monthly"] = [{**r, **report_ratios(r)} for r in out["monthly"] or []]
    latest = out["monthly"][0] if out["monthly"] else None
    out["latest"] = {"reference_date": latest["reference_date"],
                     "assets": breakdown(latest, ASSET_LINES, "total_assets"),
                     "liabilities": breakdown(latest, LIABILITY_LINES, "total_liabilities")} if latest else None
    out["asset_lines"], out["liability_lines"] = ASSET_LINES, LIABILITY_LINES
    return out


# ------------------------------------------------------------------ routes

def h_fii_history(q, symbol):
    return history_view(symbol, force=q.get("refresh") == "1")


def h_fii_portfolio(q, symbol):
    return portfolio_view(symbol, force=q.get("refresh") == "1")


def h_fii_reports(q, symbol):
    return reports_view(symbol, force=q.get("refresh") == "1")


def h_fii(q, symbol):
    return detail(symbol, force=q.get("refresh") == "1", sort=q.get("sort") or "-dy")


def h_fii_list(q):
    return fund_list(q.get("segment"), q.get("type"), q.get("expr"), q.get("policy") or "exclude",
                     q.get("sort") or "-dy", int(q.get("limit") or 500), force=q.get("refresh") == "1",
                     filters={k: q[k] for k in ("mandate", "tipoGestao") if q.get(k)})


def _endpoint_handler(endpoint):
    def handler(q):
        if (q.get("scope") or "").lower() not in ("portfolio", "carteira") and (
            q.get("symbols") or q.get("tickers") or ""
        ).strip().upper() not in ("PORT", "CARTEIRA"):
            return brapi_fii.endpoint(endpoint, q)
        symbols, scope = brapifirst.scope_tickers(q, "symbols" if q.get("symbols") else "tickers")
        funds, errors = {}, {}
        for symbol in symbols:
            if not _FII.match(symbol):
                continue
            try:
                funds[symbol] = brapi_fii.endpoint(endpoint, {**q, "symbols": symbol})
            except (SourceError, LookupError) as error:
                errors[symbol] = str(error)
        return {"scope": scope, "funds": funds, "errors": errors}
    return handler


FII_ENDPOINT_ROUTES = [
    (rf"^/api/v2/fii/{endpoint}$", _endpoint_handler(endpoint))
    for endpoint in brapi_fii.API_PARAMS
]


ROUTES_GET = [
    *FII_ENDPOINT_ROUTES,
    (r"^/api/fii/([A-Za-z0-9]+)$", h_fii),
    (r"^/api/fii/([A-Za-z0-9]+)/history$", h_fii_history),
    (r"^/api/fii/([A-Za-z0-9]+)/portfolio$", h_fii_portfolio),
    (r"^/api/fii/([A-Za-z0-9]+)/reports$", h_fii_reports),
    (r"^/api/fii-list$", h_fii_list),
]
