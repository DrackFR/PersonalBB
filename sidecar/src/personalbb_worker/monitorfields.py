"""Custom monitor columns (W): the fields a watchlist can show beyond price and returns.

Fundamentals and consensus come from the COMP machinery (brapi Pro modules, cached; computed in-house
when brapi has only the inputs — same values as COMP and FLDS COMP_* fields). Sector, market cap and the
day's traded value come from the B3 ranked list (movers.universe). Brazilian tickers only; US and crypto
rows leave these columns blank — except the analyst consensus: what brapi leaves empty (and every non-B3 equity) comes
from Yahoo Finance (analyst.py, cached per symbol), together with the YAHOO columns below.
"""

import re

from . import comps, movers

BASE = [  # columns /api/monitor always returns
    ("last", "Último", "Last", "price", "Preço"), ("chg", "Variação", "Change", "price", "Preço"),
    ("open", "Abertura", "Open", "price", "Preço"), ("high", "Máxima", "High", "price", "Preço"),
    ("low", "Mínima", "Low", "price", "Preço"), ("prev", "Fechamento anterior", "Previous Close", "price", "Preço"),
    ("time", "Hora da cotação", "Time", "date", "Preço"),
    ("high52", "Máxima 52 semanas", "52Wk High", "price", "Preço"), ("low52", "Mínima 52 semanas", "52Wk Low", "price", "Preço"),
    ("r1d", "%1D", "%1D", "pct", "Preço"), ("r1m", "%1M", "%1M", "pct", "Preço"), ("rytd", "%YTD", "%YTD", "pct", "Preço"),
    ("volume", "Volume", "Volume", "count", "Preço"), ("avg_volume20", "Volume médio 20 pregões", "20D Avg Volume", "count", "Preço"),
    ("rvol", "Volume relativo", "Relative Volume", "multiple", "Preço"), ("date", "Data", "Date", "date", "Preço"), ("name", "Nome", "Name", "text", "Preço"),
    ("spark", "Minigráfico 60d", "60d sparkline", "spark", "Preço"),
]
LIST = [("sector", "Setor", "Sector", "text", "Cadastro"), ("subsector", "Subsetor", "Subsector", "text", "Cadastro"),
        ("market_cap", "Valor de mercado", "Market cap", "money", "Cadastro"), ("traded", "Volume financeiro", "Traded value", "money", "Preço")]


YAHOO = [  # analyst.compact keys (any market with Yahoo coverage)
    ("forward_pe", "P/L 12M à frente (terceiros)", "Forward 12M P/E (third-party)", "multiple"),
    ("eps_fy1", "LPA FY1 consenso (terceiros)", "FY1 EPS consensus (third-party)", "price"),
    ("eps_rev_30d", "Revisão LPA FY1 30d (terceiros)", "FY1 EPS revision 30d (third-party)", "pct"),
    ("buy_pct", "% recomendações de compra (terceiros)", "% buy ratings (third-party)", "pct"),
]
CONSENSUS = {"target_mean", "target_high", "target_low", "target_upside", "recommendation", "recommendation_mean",
             "n_analysts"} | {k for k, *_ in YAHOO}


def catalogue() -> list[dict]:
    """Every column W can show, with label, kind (for formatting) and group."""
    out = [{"key": k, "name": pt, "name_en": en, "kind": kind, "group": g} for k, pt, en, kind, g in BASE + LIST]
    for key, pt, en, kind in comps.METRICS:
        if key in ("price", "market_cap"):
            continue
        group = "Consenso (terceiros)" if "terceiros" in pt else "Fundamentos"
        out.append({"key": key, "name": pt, "name_en": en, "kind": kind, "group": group})
    for key, pt, en, kind in YAHOO:
        out.append({"key": key, "name": pt, "name_en": en, "kind": kind, "group": "Consenso (terceiros)"})
    return out


# A bare US ticker ("NVDA", quoted by brapi under its own name): B3 codes always end in a digit. Yahoo knows it as NVDA.US.
_US_BARE = re.compile(r"^[A-Z]{1,5}$")

EXTRA = {k for k, *_ in LIST} | {k for k, *_ in comps.METRICS} | {k for k, *_ in YAHOO}


def extras(tickers: list[str], fields: list[str]) -> dict[str, dict]:
    """{ticker: {field: value}} for the requested non-price fields (B3 tickers only)."""
    want = [f for f in fields if f in EXTRA]
    br = [t for t in tickers if "." not in t and not t.startswith("^")]
    if not want:
        return {}
    if not br:
        return _yahoo({}, tickers, want)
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
    return _yahoo(out, tickers, want)


def _yahoo(out: dict[str, dict], tickers: list[str], want: list[str]) -> dict[str, dict]:
    """Consensus fields brapi left empty (and every non-B3 equity) from Yahoo."""
    cons = [f for f in want if f in CONSENSUS]
    if cons:
        from . import analyst  # lazy: keeps the W route import light
        ask = [t for t in tickers if not t.startswith("^") and not t.endswith((".CRYPTO", ".PERP"))
               and any((out.get(t) or {}).get(f) is None for f in cons)]
        as_of = {f"{t}.US" if _US_BARE.match(t) else t: t for t in ask}
        try:
            rows = analyst.batch(list(as_of))
        except Exception:  # noqa: BLE001 — Yahoo down: the columns stay blank
            rows = {}
        for asked, y in rows.items():
            if "error" in y:
                continue
            d = out.setdefault(as_of.get(asked, asked), {})
            for f in cons:
                if d.get(f) is None and y.get(f) is not None:
                    d[f] = y[f]
    return {t: {k: v for k, v in d.items() if k in want} for t, d in out.items()}


def h_fields(q):
    return {"fields": catalogue(), "max": 14}


ROUTES_GET = [(r"^/api/monitor/fields$", h_fields)]
