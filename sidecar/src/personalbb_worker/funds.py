"""Listed non-FII funds (FUNDS, FUND): FI-Infra, FIAGRO, FIDC and FIP on brapi Pro.

FUNDS: brapi's catalogue for one type (listed funds only by default: most
FIDCs / FI-Infras have no ticker), filtered with screen.py's grammar over a
metrics dict per fund (names in SCREEN_FIELDS; values provided by brapi).

FUND <ticker>: registry (classifications, administrator, gestor, fees),
latest indicators, NAV/cota history and distributions for every type, plus
whatever the type-specific endpoints return (FIAGRO monthly reports and
portfolio; FIDC reports and portfolio; FIP reports; CDA portfolio and monthly
profile for FI/FIF such as FI-Infra). Computed here and labelled so:
  * DY 12m = Σ distributions with data-com in the 12 complete months before
    this one ÷ latest price, and the same consistency stats as FII (fii.py);
  * P/VP = price ÷ NAV/cota;
  * NAV/cota change over the history window (last ÷ first − 1) and the NAV
    drawdown from the window's peak.
Missing inputs give null, never 0. Routes are exposed via ROUTES_GET.

FUND <CNPJ> (14 digits) reaches funds without a ticker; FUND with any of referenceDate, startDate, endDate,
allVersions, reportType or include reads brapi v2 with those parameters (sources/brapi_funds2.py, same parsers and
units). FUNDS with search=, etfCategory= or status= (or type etf / fif / other) asks brapi's /funds/list server-side
(sortBy / sortOrder passed through) instead of the cached whole catalogue.
"""

import re
from datetime import date, timedelta

from . import config, fii, fixtures, screen
from .net import SourceError
from .sources import brapi_funds

SCREEN_FIELDS = {"preco": "price", "vp_cota": "nav_per_share", "pvp": "p_vp", "pl": "equity", "cotistas": "investors",
                 "taxa": "fee_total"}
_TICKER = re.compile(r"^[A-Z]{4}1[1-5][A-Z]?$")
_FIX_SYMBOLS = {r[0] for r in brapi_funds._FIX}
# type -> {section name: fetcher}
EXTRAS = {
    "fiagro": {"fiagro_reports": brapi_funds.fiagro_reports, "fiagro_portfolio": brapi_funds.fiagro_portfolio},
    "fidc": {"fidc_reports": brapi_funds.fidc_reports, "fidc_portfolio": brapi_funds.fidc_portfolio},
    "fip": {"fip_reports": brapi_funds.fip_reports},
}
CDA_EXTRAS = {"cda_portfolio": brapi_funds.cda_portfolio, "profile": brapi_funds.profile}  # FI / FIF (e.g. FI-Infra)


def _f(v):
    return brapi_funds._num(v)


def nav_stats(rows: list[dict]) -> dict:
    """NAV/cota change over the window and drawdown from the window's peak (main series only)."""
    pts = [r for r in rows if r.get("nav_per_share") is not None and not r.get("class_or_series")]
    if len(pts) < 2:
        return {"change": None, "drawdown": None, "peak": None, "from": None, "to": None, "basis": "computed"}
    first, last = pts[0]["nav_per_share"], pts[-1]["nav_per_share"]
    peak = max(p["nav_per_share"] for p in pts)
    return {"change": last / first - 1 if first > 0 else None, "drawdown": last / peak - 1 if peak > 0 else None,
            "peak": peak, "from": pts[0]["date"], "to": pts[-1]["date"], "basis": "computed"}


def metrics_of(f: dict) -> dict:
    return {name: f.get(field) for name, field in SCREEN_FIELDS.items()}


def screen_list(rows: list[dict], expr: str, policy: str = "exclude") -> dict:
    """screen.py grammar over brapi catalogue values (same coverage / missing-policy semantics as FIIS)."""
    if policy not in ("exclude", "fail"):
        raise ValueError("policy deve ser exclude ou fail / policy must be exclude or fail")
    p = screen.Parser(screen.tokenize(expr))
    tree = p.parse()
    unknown = screen.names(tree) - set(SCREEN_FIELDS)
    if unknown:
        raise ValueError(f"métrica desconhecida: {', '.join(sorted(unknown))}. Disponíveis: {', '.join(SCREEN_FIELDS)} / unknown metric: {', '.join(sorted(unknown))}. Available: {', '.join(SCREEN_FIELDS)}")
    coverage = [{"criterion": node[4], "total": len(rows),
                 "available": sum(1 for f in rows if all(metrics_of(f).get(x) is not None for x in screen.names(node)))}
                for node in p.comparisons]
    out, excluded = [], 0
    for f in rows:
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


def _sort(rows: list[dict], sort: str | None) -> list[dict]:
    if not sort:
        return rows
    field = SCREEN_FIELDS.get(sort.lstrip("-").lower(), sort.lstrip("-").lower())
    have = sorted((r for r in rows if r.get(field) is not None), key=lambda r: r.get("symbol") or r.get("name") or "")
    have.sort(key=lambda r: r[field].lower() if isinstance(r[field], str) else r[field], reverse=sort.startswith("-"))
    return have + [r for r in rows if r.get(field) is None]


def fund_list(asset_type: str = "fiinfra", expr: str | None = None, policy: str = "exclude", sort: str | None = "-pl",
              listed: bool = True, limit: int = 500, force: bool = False) -> dict:
    asset_type = (asset_type or "fiinfra").lower()
    if asset_type not in brapi_funds.TYPES:
        raise ValueError(f"tipo deve ser um de {', '.join(brapi_funds.TYPES)} / type must be one of {', '.join(brapi_funds.TYPES)}")
    if config.MODE == "fixtures":
        lst = {"funds": brapi_funds.fixture_list(asset_type), "source": fixtures.SOURCE, "ingested_at": None,
               "stale": False, "truncated": False}
    else:
        lst = brapi_funds.fund_list(asset_type, force)
    allf = lst["funds"]
    rows = [f for f in allf if f.get("symbol")] if listed else allf
    universe = len(rows)
    scr = screen_list(rows, expr, policy) if expr and expr.strip() else {"rows": rows, "coverage": [], "excluded_missing": 0}
    out = _sort(scr["rows"], sort)
    return {"type": asset_type, "types": [{"key": k, "pt": v[0], "en": v[1]} for k, v in brapi_funds.TYPES.items()],
            "funds": out[:max(1, min(int(limit), 3000))], "matches": len(out), "universe": universe,
            "catalogue": len(allf), "listed_only": listed, "coverage": scr["coverage"],
            "excluded_missing": scr["excluded_missing"], "expr": expr or None, "policy": policy, "sort": sort,
            "metrics": list(SCREEN_FIELDS), "truncated": lst.get("truncated", False),
            "source": lst["source"], "ingested_at": lst["ingested_at"], "stale": lst["stale"],
            "fixture": config.MODE == "fixtures"}


def build(symbol: str, reg: dict, ind: dict | None, divs: list[dict] | None, nav: list[dict] | None,
          extras: dict, asof: date) -> dict:
    """Assemble the FUND view from parsed parts (pure; shared by live and fixtures)."""
    ind = ind or {}
    price = ind.get("price") if ind.get("price") is not None else reg.get("price")
    navps = ind.get("nav_per_share") if ind.get("nav_per_share") is not None else reg.get("nav_per_share")
    cons = fii.consistency(divs, asof) if divs is not None else None
    dy = fii.trailing_dy(divs, price, asof) if divs is not None else None
    ns = nav_stats(nav or [])

    def m(key, pt, en, kind, value, basis, note=None):
        value = _f(value)
        return {"key": key, "pt": pt, "en": en, "kind": kind, "value": value,
                "basis": basis if value is not None else None, "note": note}
    metrics = [
        m("price", "Cotação", "Price", "price", price, "provided", ind.get("price_date") or reg.get("price_date")),
        m("nav_per_share", "VP/cota", "NAV/unit", "price", navps, "provided", ind.get("as_of")),
        m("p_vp_calc", "P/VP (calc.)", "P/NAV (calc.)", "multiple", fii.pvp(price, navps), "computed", "cotação ÷ VP/cota"),
        m("p_vp", "P/VP (brapi)", "P/NAV (brapi)", "multiple", ind.get("p_vp", reg.get("p_vp")), "provided"),
        m("dy_calc", "DY 12m (calc.)", "12m yield (calc.)", "pct", dy and dy["value"], "computed",
          f"{dy['window'][0]}…{dy['window'][1]}" if dy else None),
        m("monthly_yield", "DY no mês (brapi)", "Monthly yield (brapi)", "pct", ind.get("monthly_yield"), "provided",
          ind.get("as_of")),
        m("monthly_return", "Retorno no mês", "Monthly return", "pct", ind.get("monthly_return"), "provided"),
        m("months_paid", "Meses pagos (12m)", "Months paid (12m)", "count", cons and cons["months_paid"], "computed"),
        m("nav_change", "Variação VP/cota", "NAV/unit change", "pct", ns["change"], "computed",
          f"{ns['from']}…{ns['to']}" if ns["from"] else None),
        m("nav_drawdown", "Queda desde o pico (VP)", "NAV drawdown", "pct", ns["drawdown"], "computed"),
        m("equity", "Patrimônio líquido", "Net assets", "money", ind.get("equity", reg.get("equity")), "provided"),
        m("investors", "Cotistas", "Unitholders", "count", ind.get("investors", reg.get("investors")), "provided"),
        m("fee_total", "Taxa total a.a.", "Total fee p.a.", "pct", reg.get("fee_total"), "provided"),
    ]
    return {"symbol": symbol, "name": reg.get("name"), "type": reg.get("asset_type"),
            "type_label": brapi_funds.TYPES.get(reg.get("asset_type"), (reg.get("asset_type"),) * 2),
            "registry": reg, "indicators": ind or None, "metrics": metrics, "dividends": divs,
            "monthly": fii.chart_months(divs or [], asof) if divs is not None else None, "consistency": cons,
            "nav": nav, "nav_stats": ns, "extras": extras, "asof": asof.isoformat()}


V2_PARAMS = ("referenceDate", "startDate", "endDate", "allVersions", "reportType", "include")
V2_EXTRAS = {"fiagro": ("fiagro_reports", "fiagro_portfolio"), "fidc": ("fidc_reports", "fidc_portfolio"),
             "fip": ("fip_reports",)}
V2_CDA = ("portfolio", "profile")
_REPORTS = ("fiagro_reports", "fidc_reports", "fip_reports")


def detail_v2(ident: str, q: dict, force: bool = False, asof: date | None = None) -> dict:
    """FUND by ticker or CNPJ through brapi v2 with the window / reference / version parameters of `q`."""
    from .sources import brapi_funds2 as B2
    asof = asof or date.today()
    key = {"cnpjs": B2.digits(ident)} if B2.is_cnpj(ident) else {"symbols": ident.upper()}
    pick = {k: q[k] for k in V2_PARAMS if q.get(k)}
    reg_r = B2.fetch("list", key, force)
    reg = next(iter(reg_r["data"].get("items") or []), None)
    if not reg:
        raise LookupError(f"{ident}: fundo não encontrado no catálogo da brapi / {ident}: fund not found in the brapi catalog")
    typ = reg.get("asset_type")
    if typ == "fii":
        raise ValueError(f"{ident} é FII: use {reg.get('symbol') or ident} FII / {ident} is a REIT: use FII")
    errors, srcs = [], {"cadastro": {"source": reg_r["source"], "ingested_at": reg_r["ingested_at"], "stale": reg_r["stale"]}}

    def attempt(name, endpoint, extra):
        params = {**key, **{k: v for k, v in extra.items() if k in B2.ENDPOINTS[endpoint]["params"]}}
        try:
            r = B2.fetch(endpoint, params, force)
        except (SourceError, LookupError) as e:
            if isinstance(e, brapi_funds.TokenMissing):
                raise
            errors.append(f"{name}: {e}")
            return None
        except ValueError as e:
            errors.append(f"{name}: {e}")
            return None
        srcs[name] = {"source": r["source"], "ingested_at": r.get("ingested_at"), "stale": r.get("stale", False)}
        return r["data"].get("items") or []
    start = pick.get("startDate")
    divs = attempt("proventos", "dividends", {"startDate": start or (asof - timedelta(days=365 * 3 + 31)).isoformat(),
                                              "endDate": pick.get("endDate") or "", "limit": 1000,
                                              "sortBy": "lastDatePrior", "sortOrder": "asc"})
    ind = attempt("indicadores", "indicators", {})
    nav = attempt("cota", "nav_history", {"startDate": start or (asof - timedelta(days=brapi_funds.NAV_DAYS)).isoformat(),
                                          "endDate": pick.get("endDate") or "", "limit": 1000, "sortOrder": "asc"})
    extras = {}
    for name in V2_EXTRAS.get(typ, V2_CDA):
        out_name = "cda_portfolio" if name == "portfolio" else name
        items = attempt(name, name, {**pick, "limit": 50, "sortOrder": "desc"})
        if items is None:
            extras[out_name] = None
        elif name in _REPORTS:
            extras[out_name] = sorted(items, key=lambda r: r.get("reference_date") or "", reverse=True)
        else:
            extras[out_name] = items[0] if items else None
            if len(items) > 1:
                extras[f"{out_name}_versions"] = items
    divs = sorted(divs, key=lambda r: r.get("ex_date") or "") if divs is not None else None
    nav = sorted((x for x in nav if x.get("date")), key=lambda r: (r["date"], r.get("class_or_series") or "")) \
        if nav is not None else None
    sym = reg.get("symbol") or B2.digits(ident)
    out = build(sym, reg, (ind or [None])[0], divs, nav, extras, asof)
    ingested = [x["ingested_at"] for x in srcs.values() if x.get("ingested_at")]
    fx = config.MODE == "fixtures"
    return {**out, "cnpj": reg.get("cnpj"), "errors": errors, "sources": srcs, "params": pick,
            "source": fixtures.SOURCE if fx else B2.SOURCE, "ingested_at": min(ingested) if ingested else None,
            "stale": any(x["stale"] for x in srcs.values()), "fixture": fx}


def detail(symbol: str, force: bool = False, asof: date | None = None) -> dict:
    symbol = symbol.upper()
    if not _TICKER.match(symbol):
        raise ValueError(f"{symbol} não parece um ticker de fundo listado (ex.: JURO11) / {symbol} does not look like a listed fund ticker (e.g. JURO11)")
    asof = asof or date.today()
    if config.MODE == "fixtures" or symbol in _FIX_SYMBOLS:
        B = brapi_funds
        out = build(symbol, B.fixture_registry(symbol), B.fixture_indicators(symbol), B.fixture_dividends(symbol, asof),
                    B.fixture_nav_history(symbol), B.fixture_extras(symbol), asof)
        return {**out, "errors": [], "sources": {}, "source": fixtures.SOURCE, "ingested_at": None, "stale": False,
                "fixture": True}
    reg = brapi_funds.registry(symbol, force)  # TokenMissing / LookupError / SourceError propagate
    typ = reg["data"].get("asset_type")
    if typ == "fii":
        raise ValueError(f"{symbol} é FII: use {symbol} FII / {symbol} is a REIT: use {symbol} FII")
    errors, srcs = [], {"cadastro": {"source": reg["source"], "ingested_at": reg["ingested_at"], "stale": reg["stale"]}}

    def attempt(name, fn):
        try:
            r = fn()
        except (SourceError, LookupError) as e:
            if isinstance(e, brapi_funds.TokenMissing):
                raise
            errors.append(f"{name}: {e}")
            return None
        srcs[name] = {"source": r["source"], "ingested_at": r.get("ingested_at"), "stale": r.get("stale", False)}
        return r.get("rows", r.get("data"))
    ind = attempt("indicadores", lambda: brapi_funds.indicators(symbol, force))
    divs = attempt("proventos", lambda: brapi_funds.dividends(symbol, force, asof))
    nav = attempt("cota", lambda: brapi_funds.nav_history(symbol, force, asof))
    extras = {}
    for name, fn in EXTRAS.get(typ, CDA_EXTRAS).items():
        extras[name] = attempt(name, lambda fn=fn: fn(symbol, force))
    out = build(symbol, reg["data"], ind, divs, nav, extras, asof)
    ingested = [s["ingested_at"] for s in srcs.values() if s.get("ingested_at")]
    return {**out, "errors": errors, "sources": srcs, "source": brapi_funds.SOURCE,
            "ingested_at": min(ingested) if ingested else None, "stale": any(s["stale"] for s in srcs.values()),
            "fixture": False}


# ------------------------------------------------------------------ routes

def h_fund(q, symbol):
    """FUND <ticker|CNPJ>. q: refresh=1; referenceDate= (portfolios / profile), startDate= endDate= (NAV and
    distributions window), allVersions=1 (FIAGRO), reportType= trimestral|quadrimestral (FIP), include= (sections)."""
    from .sources import brapi_funds2 as B2
    force = q.get("refresh") == "1"
    if B2.is_cnpj(symbol) or any(q.get(k) for k in V2_PARAMS):
        return detail_v2(symbol, q, force)
    return detail(symbol, force=force)


SERVER_TYPES = ("etf", "fif", "other")   # FUNDS types served by brapi's /funds/list query (no whole-catalogue cache)


def list_v2(q: dict) -> dict:
    """FUNDS through brapi /funds/list server-side (search, etfCategory, status, sortBy; up to 3 pages of 1000)."""
    from .sources import brapi_funds2 as B2
    params = B2.validate("list", {"search": q.get("search"), "assetType": q.get("type") or q.get("assetType"),
                                  "etfCategory": q.get("etfCategory"), "status": q.get("status"),
                                  "sortBy": q.get("sortBy") or "equity", "sortOrder": q.get("sortOrder") or "desc",
                                  "cnpjs": q.get("cnpjs"), "symbols": q.get("symbols")})
    r = B2.fetch_pages("list", {**params, "limit": 1000}, "items", 3, q.get("refresh") == "1")
    allf = r["data"]["items"]
    rows = [f for f in allf if f.get("symbol")] if q.get("all") != "1" else allf
    expr = q.get("expr")
    policy = q.get("policy") or "exclude"
    scr = screen_list(rows, expr, policy) if expr and expr.strip() else {"rows": rows, "coverage": [], "excluded_missing": 0}
    out = _sort(scr["rows"], q.get("sort")) if q.get("sort") else scr["rows"]
    return {"type": params.get("assetType"), "types": [{"key": k, "pt": v[0], "en": v[1]} for k, v in brapi_funds.TYPES.items()],
            "funds": out[:max(1, min(int(q.get("limit") or 500), 3000))], "matches": len(out), "universe": len(rows),
            "catalogue": len(allf), "listed_only": q.get("all") != "1", "coverage": scr["coverage"],
            "excluded_missing": scr["excluded_missing"], "expr": expr or None, "policy": policy, "sort": q.get("sort"),
            "metrics": list(SCREEN_FIELDS), "truncated": r["data"].get("truncated", False), "server_side": True,
            "params": params, "source": r["source"], "ingested_at": r["ingested_at"], "stale": r["stale"],
            "fixture": r["fixture"]}


def h_funds_list(q):
    """FUNDS. q: type=, expr=, policy=, sort=, all=1, limit=, refresh=1; search= / etfCategory= / status= / sortBy= /
    sortOrder= / cnpjs= (or type etf|fif|other) query brapi server-side (list_v2)."""
    typ = (q.get("type") or "fiinfra").lower()
    if typ not in brapi_funds.TYPES and typ not in SERVER_TYPES:
        raise ValueError(f"tipo deve ser um de {', '.join([*brapi_funds.TYPES, *SERVER_TYPES])} (FII: use FIIS) / "
                         f"type must be one of {', '.join([*brapi_funds.TYPES, *SERVER_TYPES])} (REITs: use FIIS)")
    if any(q.get(k) for k in ("search", "etfCategory", "status", "sortBy", "cnpjs")) or typ in SERVER_TYPES:
        return list_v2({**q, "type": typ})
    return fund_list(q.get("type") or "fiinfra", q.get("expr"), q.get("policy") or "exclude", q.get("sort") or "-pl",
                     q.get("all") != "1", int(q.get("limit") or 500), force=q.get("refresh") == "1")


ROUTES_GET = [
    (r"^/api/fund/([A-Za-z0-9]+)$", h_fund),
    (r"^/api/funds-list$", h_funds_list),
]
