"""Custom monitor columns (W): the fields a watchlist can show beyond price and returns.

Fundamentals and consensus come from the COMP machinery (brapi Pro modules, cached; computed in-house
when brapi has only the inputs — same values as COMP and FLDS COMP_* fields). Sector, market cap and the
day's traded value come from the B3 ranked list (movers.universe). Brazilian tickers only; US and crypto
rows leave these columns blank — except the analyst consensus: what brapi leaves empty (and every non-B3 equity) comes
from Yahoo Finance (analyst.py, cached per symbol), together with the YAHOO columns below.
"""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from functools import lru_cache
from time import monotonic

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


V2 = [
    ("beta", "Beta", "Beta", "multiple", "Fundamentos"),
    ("debt_to_equity", "Dívida / patrimônio (%)", "Debt / equity (%)", "price", "Fundamentos"),
    ("current_ratio", "Liquidez corrente", "Current ratio", "multiple", "Fundamentos"),
    ("revenue_growth", "Crescimento da receita", "Revenue growth", "pct", "Fundamentos"),
    ("earnings_growth", "Crescimento do lucro", "Earnings growth", "pct", "Fundamentos"),
    ("next_earnings", "Próximo resultado", "Next earnings", "date", "Eventos"),
    ("news_importance", "Importância da última notícia", "Latest news importance", "count", "Eventos"),
    ("news_sentiment", "Sentimento da última notícia", "Latest news sentiment", "text", "Eventos"),
    ("insider_net", "Saldo de insiders (30 dias)", "Net insider flow (30 days)", "money", "Eventos"),
    ("crowding_funds", "Fundos com posi??o direta", "Funds with direct holdings", "count", "Cadastro"),
    ("control_type", "Tipo de controle", "Control type", "text", "Cadastro"),
    ("treasury_rate", "Taxa de venda do Tesouro (% a.a.)", "Treasury sell rate (% p.a.)", "price", "Renda fixa"),
    ("debenture_rate", "Taxa indicativa ANBIMA", "ANBIMA indicative yield", "price", "Renda fixa"),
]
V2_KEYS = {key for key, *_ in V2}
_V2_GROUPS = (
    ("beta", "debt_to_equity", "current_ratio", "revenue_growth", "earnings_growth"),
    ("next_earnings",), ("news_importance", "news_sentiment"), ("insider_net",),
    ("crowding_funds",), ("control_type",), ("treasury_rate",), ("debenture_rate",),
)


def _batches(tickers, size=20):
    for start in range(0, len(tickers), size):
        yield tickers[start:start + size]


def insider_rows(tickers):
    from .sources import brapi_insiders, brapi_news

    since, until = brapi_insiders.window(1)
    for batch in _batches(tickers):
        for page in range(1, brapi_insiders.MAX_PAGES + 1):
            data = brapi_news.request("stocks/insider-transactions", {
                "symbols": ",".join(batch), "startDate": since, "endDate": until,
                "page": page, "limit": brapi_insiders.PAGE,
            }, ("symbols", "startDate", "endDate", "page", "limit"))
            more = False
            for result in data.get("results") or []:
                if not isinstance(result.get("data"), dict):
                    continue
                ticker = (result.get("requestedSymbol") or result.get("symbol") or "").upper()
                rec = result["data"]
                more |= bool((rec.get("pagination") or {}).get("hasMore"))
                yield ticker, brapi_insiders.parse_transactions(rec.get("transactions"))
            if not more:
                break
        else:
            raise LookupError("Relatórios de insiders incompletos")


@lru_cache(maxsize=128)
def _cached_family(family, tickers, bucket):
    try:
        return _v2_family(family, tickers)
    except Exception:
        return None


def _v2_family(family, tickers):
    from . import company, debentures, events, funds2, tesouro
    from .sources import brapi_news

    query = {"tickers": ",".join(tickers)}
    if family == 0:
        return company.h_fundamentals(query)["rows"]
    if family == 1:
        rows = events.h_ern({**query, "days": "120"})["rows"]
        dates = {}
        for row in rows:
            if row["kind"] in ("DFP", "ITR", "EARNINGS") and row["date"] >= date.today().isoformat():
                dates.setdefault(row["ticker"], row)
        return [{"ticker": ticker, "next_earnings": row["date"], "source": row.get("source")}
                for ticker, row in dates.items()]
    if family == 2:
        latest = {}
        for batch in _batches(tickers):
            for row in brapi_news.news({"tickers": ",".join(batch), "limit": "100"})["groups"]:
                for ticker in row["tickers"]:
                    if row["published_at"] > (latest.get(ticker) or {}).get("published_at", ""):
                        latest[ticker] = row
        return [{"ticker": ticker, "news_importance": row.get("importance"), "news_sentiment": row.get("sentiment"),
                 "source": "brapi"} for ticker, row in latest.items()]
    if family == 3:
        amounts = {}
        seen = set()
        for ticker, rows in insider_rows(tickers):
            for row in rows:
                identity = (ticker, row["id"])
                if row["kind"] in ("buy", "sell") and row["value"] is not None and identity not in seen:
                    seen.add(identity)
                    amounts[ticker] = amounts.get(ticker, 0) + abs(row["value"]) * (1 if row["kind"] == "buy" else -1)
        return [{"ticker": ticker, "insider_net": value, "source": "brapi / CVM"} for ticker, value in amounts.items()]
    if family == 4:
        rows = funds2.crowding({"limit": "500"})["data"]["companies"]
        return [{"ticker": ticker, "crowding_funds": row.get("funds_count"), "source": "brapi / CVM"}
                for row in rows for ticker in (row.get("b3_symbols") or [row.get("symbol")])]
    if family == 5:
        rows = []
        for ticker, rec in company.bs.shareholders(tickers)["records"].items():
            data = rec.get("data") or {}
            if data.get("shareholders"):
                control = company.control_of({"rows": company.shareholder_tree(data),
                                              "ultimate_controllers": data.get("ultimateControllers")})
                rows.append({"ticker": ticker, "control_type": control["control_type"], "source": rec.get("source")})
        return rows
    if family == 6:
        result = tesouro.current(list(tickers))
        return [{"ticker": row["symbol"].upper(), "treasury_rate": row.get("sell_rate"), "source": result["source"]}
                for row in result["titles"]]
    quotes, _, _ = debentures.anbima_latest()
    return [{"ticker": ticker, "debenture_rate": quotes[ticker]["rate"], "source": "ANBIMA"}
            for ticker in tickers if ticker in quotes]


def v2_extras(tickers, fields):
    """Fetch only the selected data families. Independent failures leave their cells empty."""
    equities = tuple(sorted({t for t in tickers if re.fullmatch(r"[A-Z]{4}\d{1,2}", t)}))
    treasury = tuple(sorted({t.lower() for t in tickers if t.startswith("TESOURO-")}))
    debentures = tuple(sorted({t for t in tickers if re.fullmatch(r"[A-Z]{4}[A-Z0-9]\d", t) and t not in equities}))
    out = {ticker: {} for ticker in tickers}
    missing = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = []
        for family, keys in enumerate(_V2_GROUPS):
            wanted = set(keys).intersection(fields)
            symbols = treasury if family == 6 else debentures if family == 7 else equities
            if wanted and symbols:
                ttl = 900 if family == 2 else 3600
                jobs.append((wanted, pool.submit(_cached_family, family, () if family == 4 else symbols, int(monotonic() // ttl))))
        for wanted, future in jobs:
            rows = future.result()
            if rows is None:
                missing.extend(sorted(wanted))
                continue
            for row in rows:
                item = out.get(row["ticker"])
                if item is None:
                    continue
                for key in wanted:
                    if row.get(key) is not None:
                        item[key] = row[key]
                        item.setdefault("field_sources", {})[key] = row.get("source")
    return {"rows": [{"ticker": ticker, **row} for ticker, row in out.items()], "unavailable": missing}


def catalogue() -> list[dict]:
    """Every column W can show, with label, kind (for formatting) and group."""
    out = [{"key": k, "name": pt, "name_en": en, "kind": kind, "group": g, **({"data": "v2"} if k in V2_KEYS else {})} for k, pt, en, kind, g in BASE + LIST + V2]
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
