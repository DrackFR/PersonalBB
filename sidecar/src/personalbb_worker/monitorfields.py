"""Custom monitor columns (W): the fields a watchlist can show beyond price and returns.

Fundamentals and consensus come from the COMP machinery (brapi Pro modules, cached; computed in-house
when brapi has only the inputs — same values as COMP and FLDS COMP_* fields). Sector, market cap and the
day's traded value come from the B3 ranked list (movers.universe). Brazilian tickers only; US and crypto
rows leave these columns blank.
"""

from . import comps, movers

BASE = [  # columns /api/monitor always returns
    ("last", "Último", "Last", "price", "Preço"), ("chg", "Variação", "Change", "price", "Preço"),
    ("r1d", "%1D", "%1D", "pct", "Preço"), ("r1m", "%1M", "%1M", "pct", "Preço"), ("rytd", "%YTD", "%YTD", "pct", "Preço"),
    ("volume", "Volume", "Volume", "count", "Preço"), ("date", "Data", "Date", "date", "Preço"), ("name", "Nome", "Name", "text", "Preço"),
    ("spark", "Minigráfico 60d", "60d sparkline", "spark", "Preço"),
]
LIST = [("sector", "Setor", "Sector", "text", "Cadastro"), ("subsector", "Subsetor", "Subsector", "text", "Cadastro"),
        ("market_cap", "Valor de mercado", "Market cap", "money", "Cadastro"), ("traded", "Volume financeiro", "Traded value", "money", "Preço")]


def catalogue() -> list[dict]:
    """Every column W can show, with label, kind (for formatting) and group."""
    out = [{"key": k, "name": pt, "name_en": en, "kind": kind, "group": g} for k, pt, en, kind, g in BASE + LIST]
    for key, pt, en, kind in comps.METRICS:
        if key in ("price", "market_cap"):
            continue
        group = "Consenso (terceiros)" if "terceiros" in pt else "Fundamentos"
        out.append({"key": key, "name": pt, "name_en": en, "kind": kind, "group": group})
    return out


EXTRA = {k for k, *_ in LIST} | {k for k, *_ in comps.METRICS}


def extras(tickers: list[str], fields: list[str]) -> dict[str, dict]:
    """{ticker: {field: value}} for the requested non-price fields (B3 tickers only)."""
    want = [f for f in fields if f in EXTRA]
    br = [t for t in tickers if "." not in t and not t.startswith("^")]
    if not want or not br:
        return {}
    out: dict[str, dict] = {t: {} for t in br}
    by_t: dict[str, dict] = {}
    try:
        for kind in ("stock", "fund", "bdr"):
            for r in movers.universe(kind):
                by_t.setdefault(r["ticker"], r)
    except Exception:
        pass  # list unavailable: sector/market cap stay blank
    for t in br:
        r = by_t.get(t)
        if r:
            out[t].update({"sector": r.get("sector"), "subsector": r.get("subsector"), "market_cap": r.get("market_cap"),
                           "traded": (r.get("volume") or 0) * (r.get("close") or 0) or None})
    if any(f in {k for k, *_ in comps.METRICS} for f in want):
        try:
            res = comps.brapi_pro.fundamentals(br)
            for t, rec in res["records"].items():
                lst = by_t.get(t)
                row = comps.metrics(rec, {"sector": lst.get("sector"), "subsector": lst.get("subsector")} if lst else None)
                out.setdefault(t, {}).update({k: row.get(k) for k in want if k in row})
        except Exception:
            pass  # no brapi Pro token or quota: fundamentals stay blank, prices still show
    return {t: {k: v for k, v in d.items() if k in want} for t, d in out.items()}


def h_fields(q):
    return {"fields": catalogue(), "max": 14}


ROUTES_GET = [(r"^/api/monitor/fields$", h_fields)]
