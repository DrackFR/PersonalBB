"""Insider trades (INS): Brazil on brapi Pro's CVM insider-transactions feed, the US on SEC Form 4.

Markets: a ".US" id (markets.route -> market US) reads the issuer's Form 4 / 4/A from SEC EDGAR
(sources/edgar_form4.py: one row per transaction, owner named, codes P = buy, S = sell, everything else "other");
any other id must be a B3 ticker (brapi Pro, CVM monthly reports by role group). Both produce the same row shape
(date, kind, qty, value, role_group, role), so the aggregates below serve both; the response says its market
("BR"/"US") and currency ("BRL"/"USD").

Aggregations computed here (all "computed"; the rows are brapi's as given):

  * by month (transaction date): buys / sells count, quantity and value, net
    shares (bought − sold) and net value;
  * by role group (BR: controller, board, director, fiscal council, statutory
    body — CVM reports people only by role, never by name; US: officer, board,
    tenPercent, other — from the Form 4 reporting-owner relationship);
  * summary: totals, buy/sell value ratio and buy/sell count ratio.

BR: only movements whose type starts with "Compra" / "Venda" are trades; posse,
saída do cargo, transferências etc. are counted as "other" and kept out of the
sums. US: only codes P (purchase) and S (sale) of non-derivative securities are
trades. A side with no trades sums to 0; trades whose quantity or value is
missing give null for that sum (never 0). A ratio with no sells is null.
US: when the trades span more than one security title (Class A and Class B,
Class A common and Class C capital stock, preferred…), share quantities are not
added up (buy_qty / sell_qty / net_qty null, with a note); USD values still are.

Routes are exposed via ROUTES_GET for app.py to mount.
"""

import re

from . import config, fixtures, markets
from .sources import brapi_insiders, edgar_form4

_TICKER = re.compile(r"^[A-Z0-9]{4}[0-9]{1,2}[A-Z]?$")
FIELDS = ("qty", "value")
# role group -> (pt, en), both markets ("board" is the same body in BR and US)
ROLE_LABELS = {**brapi_insiders.ROLE_LABELS, **edgar_form4.ROLE_LABELS}


def _total(rows: list[dict], field: str):
    """Sum of a field: 0 for no rows, None when rows exist but none carries the value."""
    if not rows:
        return 0.0
    xs = [r[field] for r in rows if r.get(field) is not None]
    return sum(xs) if xs else None


def _net(a, b):
    return a - b if a is not None and b is not None else None


def _bucket(rows: list[dict], qty: bool = True) -> dict:
    """qty=False: share quantities of different securities must not be added -> the qty sums are None."""
    buys = [r for r in rows if r["kind"] == "buy"]
    sells = [r for r in rows if r["kind"] == "sell"]
    out = {"buys": len(buys), "sells": len(sells), "others": len(rows) - len(buys) - len(sells)}
    for f in FIELDS:
        out[f"buy_{f}"] = _total(buys, f)
        out[f"sell_{f}"] = _total(sells, f)
        out[f"net_{f}"] = _net(out[f"buy_{f}"], out[f"sell_{f}"])
    if not qty:
        out["buy_qty"] = out["sell_qty"] = out["net_qty"] = None
    return out


def by_month(rows: list[dict], qty: bool = True) -> list[dict]:
    """Oldest month first; months with no movement are not invented."""
    groups: dict[str, list] = {}
    for r in rows:
        if r.get("date"):
            groups.setdefault(r["date"][:7], []).append(r)
    return [{"month": m, **_bucket(groups[m], qty)} for m in sorted(groups)]


def by_role(rows: list[dict], qty: bool = True) -> list[dict]:
    """One line per role group, largest absolute net value first (null nets last)."""
    groups: dict[str, list] = {}
    for r in rows:
        groups.setdefault(r.get("role_group") or "?", []).append(r)
    out = []
    for g, rs in groups.items():
        labels = ROLE_LABELS.get(g)
        out.append({"role_group": g, "role": rs[0].get("role"), "pt": labels[0] if labels else g,
                    "en": labels[1] if labels else g, **_bucket(rs, qty)})
    out.sort(key=lambda r: (r["net_value"] is None, -abs(r["net_value"] or 0), r["role_group"]))
    return out


def summary(rows: list[dict], qty: bool = True) -> dict:
    s = _bucket(rows, qty)
    bv, sv = s["buy_value"], s["sell_value"]
    s["buy_sell_value_ratio"] = bv / sv if bv is not None and sv else None
    s["buy_sell_count_ratio"] = s["buys"] / s["sells"] if s["sells"] else None
    s["basis"] = "computed"
    return s


def _title_key(title: str) -> str:
    """Security title without par-value / parenthetical detail, case and spacing ("Common Stock, $.01 par value"
    and "common stock" are the same security)."""
    t = re.split(r"[,(;]|\bpar value\b", title.lower())[0]
    return " ".join(t.split())


def _titles(rows: list[dict]) -> dict[str, str]:
    """Distinct securities among the buy/sell rows: normalized key -> first spelling seen (blank titles ignored)."""
    out: dict[str, str] = {}
    for x in rows:
        if x["kind"] in ("buy", "sell") and (x.get("security_type") or "").strip():
            out.setdefault(_title_key(x["security_type"]), x["security_type"].strip())
    return out


def _us(r: markets.Route, months: int, force: bool) -> dict:
    """SEC Form 4 branch for a ".US" id (DEMO.US = fictional fixture, also the only US id in fixtures mode)."""
    if r.id == edgar_form4.FIXTURE_SYMBOL or config.MODE == "fixtures":
        res = edgar_form4.fixture_transactions(r.id, months)
        fixture = True
    else:
        res = edgar_form4.transactions(r.symbol, months, force)
        fixture = False
    rows = res["transactions"]
    notes = list(res.pop("notes", None) or [])
    titles = _titles(rows)
    qty = len(titles) <= 1
    if not qty:
        notes.append(f"quantidades não somadas: compras/vendas em mais de um título ({'; '.join(titles.values())}); "
                     "valores em USD seguem somados")
    return {"symbol": r.id, **res, "months": months, "by_month": by_month(rows, qty), "by_role": by_role(rows, qty),
            "summary": summary(rows, qty), "notes": notes, "fixture": fixture, "market": "US", "currency": "USD"}


def insiders(symbol: str, months: int = 12, force: bool = False, *, filters: dict | None = None) -> dict:
    symbol = symbol.upper()
    r = markets.route(symbol)
    if r is not None:
        if r.market != "US":
            raise ValueError(f"{symbol}: INS cobre companhias abertas brasileiras (ex.: PETR4) e americanas (ex.: AAPL.US)")
        return _us(r, max(1, min(int(months), 96)), force)
    if not _TICKER.match(symbol):
        raise ValueError(f"{symbol}: INS cobre companhias abertas brasileiras (ex.: PETR4) e americanas (ex.: AAPL.US)")
    months = max(1, min(int(months), 96))
    if symbol == fixtures.TICKER or config.MODE == "fixtures":
        res = brapi_insiders.fixture_transactions(symbol, months)
        fixture = True
    else:
        res = brapi_insiders.transactions(symbol, months, force, **({"filters": filters} if filters else {}))
        fixture = False
    rows = res["transactions"]
    notes = []
    if res.get("truncated"):
        notes.append(f"lista truncada em {len(rows)} de {res.get('total')} movimentações; reduza o período")
    all_versions = (filters or {}).get("allVersions") == "true"
    if all_versions:
        notes.append("Versões anteriores podem repetir movimentações. As somas ficam omitidas nesta consulta.")
    return {"symbol": symbol, **res, "months": months, "all_versions": all_versions,
            "by_month": [] if all_versions else by_month(rows), "by_role": [] if all_versions else by_role(rows),
            "summary": None if all_versions else summary(rows),
            "notes": notes, "fixture": fixture, "market": "BR", "currency": "BRL"}


# ------------------------------------------------------------------ routes

def h_insiders(q, ticker):
    """Insider trades of a company: B3 ticker (CVM via brapi Pro) or US id with ".US" (SEC Form 4).

    q: months= window in months (1-96, default 12); refresh=1 bypass the cache"""
    from . import brapifirst
    from .sources.brapi_news import public_scope

    filters = {k: q[k] for k in ("companyRelation", "direction", "roleGroup", "movementType", "allVersions") if q.get(k)}
    months, force = int(q.get("months") or 12), q.get("refresh") == "1"
    if public_scope(q) and ticker.upper() not in ("PORT", "CARTEIRA"):
        return insiders(ticker, months, force, filters=filters)
    tickers, _ = brapifirst.scope_tickers({**q, "scope": "portfolio"})
    companies, errors = [], {}
    for symbol in tickers:
        try:
            companies.append(insiders(symbol, months, force, filters=filters))
        except (ValueError, LookupError, brapifirst.SourceError) as exc:
            errors[symbol] = str(exc)
    return {"scope": "portfolio", "companies": companies, "errors": errors}


ROUTES_GET = [
    (r"^/api/insiders/([A-Za-z0-9.\-]+)$", h_insiders),
]
