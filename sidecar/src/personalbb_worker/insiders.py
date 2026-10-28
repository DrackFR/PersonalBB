"""Insider trades (INS) on brapi Pro's CVM insider-transactions feed.

Aggregations computed here (all "computed"; the rows are brapi's as given):

  * by month (transaction date): buys / sells count, quantity and value, net
    shares (bought − sold) and net value;
  * by role group (controller, board, director, fiscal council, statutory
    body; CVM reports people only by role, never by name);
  * summary: totals, buy/sell value ratio and buy/sell count ratio.

Only movements whose type starts with "Compra" / "Venda" are trades; posse,
saída do cargo, transferências etc. are counted as "other" and kept out of the
sums. A side with no trades sums to 0; trades whose quantity or value is
missing give null for that sum (never 0). A ratio with no sells is null.

Routes are exposed via ROUTES_GET for app.py to mount.
"""

import re

from . import config, fixtures
from .sources import brapi_insiders

_TICKER = re.compile(r"^[A-Z0-9]{4}[0-9]{1,2}[A-Z]?$")
FIELDS = ("qty", "value")


def _total(rows: list[dict], field: str):
    """Sum of a field: 0 for no rows, None when rows exist but none carries the value."""
    if not rows:
        return 0.0
    xs = [r[field] for r in rows if r.get(field) is not None]
    return sum(xs) if xs else None


def _net(a, b):
    return a - b if a is not None and b is not None else None


def _bucket(rows: list[dict]) -> dict:
    buys = [r for r in rows if r["kind"] == "buy"]
    sells = [r for r in rows if r["kind"] == "sell"]
    out = {"buys": len(buys), "sells": len(sells), "others": len(rows) - len(buys) - len(sells)}
    for f in FIELDS:
        out[f"buy_{f}"] = _total(buys, f)
        out[f"sell_{f}"] = _total(sells, f)
        out[f"net_{f}"] = _net(out[f"buy_{f}"], out[f"sell_{f}"])
    return out


def by_month(rows: list[dict]) -> list[dict]:
    """Oldest month first; months with no movement are not invented."""
    groups: dict[str, list] = {}
    for r in rows:
        if r.get("date"):
            groups.setdefault(r["date"][:7], []).append(r)
    return [{"month": m, **_bucket(groups[m])} for m in sorted(groups)]


def by_role(rows: list[dict]) -> list[dict]:
    """One line per role group, largest absolute net value first (null nets last)."""
    groups: dict[str, list] = {}
    for r in rows:
        groups.setdefault(r.get("role_group") or "?", []).append(r)
    out = []
    for g, rs in groups.items():
        labels = brapi_insiders.ROLE_LABELS.get(g)
        out.append({"role_group": g, "role": rs[0].get("role"), "pt": labels[0] if labels else g,
                    "en": labels[1] if labels else g, **_bucket(rs)})
    out.sort(key=lambda r: (r["net_value"] is None, -abs(r["net_value"] or 0), r["role_group"]))
    return out


def summary(rows: list[dict]) -> dict:
    s = _bucket(rows)
    bv, sv = s["buy_value"], s["sell_value"]
    s["buy_sell_value_ratio"] = bv / sv if bv is not None and sv else None
    s["buy_sell_count_ratio"] = s["buys"] / s["sells"] if s["sells"] else None
    s["basis"] = "computed"
    return s


def insiders(symbol: str, months: int = 12, force: bool = False) -> dict:
    symbol = symbol.upper()
    if not _TICKER.match(symbol):
        raise ValueError(f"{symbol}: INS cobre só companhias abertas brasileiras (ex.: PETR4)")
    months = max(1, min(int(months), 96))
    if symbol == fixtures.TICKER or config.MODE == "fixtures":
        res = brapi_insiders.fixture_transactions(symbol, months)
        fixture = True
    else:
        res = brapi_insiders.transactions(symbol, months, force)
        fixture = False
    rows = res["transactions"]
    notes = []
    if res.get("truncated"):
        notes.append(f"lista truncada em {len(rows)} de {res.get('total')} movimentações; reduza o período")
    return {"symbol": symbol, **res, "months": months, "by_month": by_month(rows), "by_role": by_role(rows),
            "summary": summary(rows), "notes": notes, "fixture": fixture}


# ------------------------------------------------------------------ routes

def h_insiders(q, ticker):
    return insiders(ticker, int(q.get("months") or 12), force=q.get("refresh") == "1")


ROUTES_GET = [
    (r"^/api/insiders/([A-Za-z0-9.]+)$", h_insiders),
]
