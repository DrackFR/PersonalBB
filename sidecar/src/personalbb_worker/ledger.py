"""Append-only manual ledger with weighted-average cost (média ponderada) and MWR.

Edits are never in place: a REVERSAL row cancels an earlier entry and a new
entry is appended. Positions are always rebuilt by replaying the ledger.
"""

from datetime import date

from . import store
from .net import now_iso

KINDS = ("BUY", "SELL", "DIVIDEND", "JCP", "FEE", "DEPOSIT", "WITHDRAW", "SPLIT", "REVERSAL")


def add(t: dict) -> dict:
    kind = t["kind"].upper()
    if kind not in KINDS or kind == "REVERSAL":
        raise ValueError(f"kind must be one of {KINDS[:-1]}")
    qty = float(t.get("qty") or 0)
    price = float(t.get("price") or 0)
    amount = float(t.get("amount") or 0)
    if kind == "BUY":
        amount = -qty * price
    elif kind == "SELL":
        amount = qty * price
    elif kind in ("FEE", "WITHDRAW"):
        amount = -abs(amount)
    elif kind in ("DIVIDEND", "JCP", "DEPOSIT"):
        amount = abs(amount)
    elif kind == "SPLIT":
        amount = 0.0
    ticker = (t.get("ticker") or "").upper() or None
    if kind in ("BUY", "SELL", "SPLIT") and (not ticker or qty <= 0 and kind != "SPLIT"):
        raise ValueError("BUY/SELL need ticker and positive qty")
    if kind == "SPLIT" and price <= 0:
        raise ValueError("SPLIT needs ratio in the price field (e.g. 2 for 1:2)")
    conn = store.db()
    cur = conn.execute(
        "INSERT INTO ledger_txn(trade_date, account, kind, ticker, qty, price, amount, currency, note, reverses_id, created_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (t.get("trade_date") or date.today().isoformat(), t.get("account") or "PRINCIPAL", kind, ticker, qty, price,
         amount, (t.get("currency") or "BRL").upper(), t.get("note"), None, now_iso()))
    conn.commit()
    return {"id": cur.lastrowid}


def reverse(txn_id: int, note: str = "") -> dict:
    orig = store.one("SELECT * FROM ledger_txn WHERE id=?", (txn_id,))
    if not orig or orig["kind"] == "REVERSAL":
        raise ValueError("no such reversible entry")
    if store.one("SELECT id FROM ledger_txn WHERE reverses_id=?", (txn_id,)):
        raise ValueError("already reversed")
    conn = store.db()
    cur = conn.execute(
        "INSERT INTO ledger_txn(trade_date, account, kind, ticker, qty, price, amount, currency, note, reverses_id, created_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (date.today().isoformat(), orig["account"], "REVERSAL", orig["ticker"], 0, 0, -orig["amount"], orig["currency"],
         note or f"estorno #{txn_id}", txn_id, now_iso()))
    conn.commit()
    return {"id": cur.lastrowid}


def entries() -> list[dict]:
    return store.rows("SELECT * FROM ledger_txn ORDER BY trade_date, id")


def _active() -> list[dict]:
    all_ = entries()
    reversed_ids = {e["reverses_id"] for e in all_ if e["reverses_id"]}
    return [e for e in all_ if e["kind"] != "REVERSAL" and e["id"] not in reversed_ids]


def _last_price(ticker: str) -> dict | None:
    return store.one("SELECT date, close, source FROM price_bar WHERE ticker=? ORDER BY date DESC LIMIT 1", (ticker,))


def xirr(flows: list[tuple[date, float]]) -> float | None:
    if not flows or not any(v < 0 for _, v in flows) or not any(v > 0 for _, v in flows):
        return None
    t0 = flows[0][0]

    def npv(r):
        return sum(v / (1 + r) ** ((d - t0).days / 365.0) for d, v in flows)

    lo, hi = -0.99, 10.0
    if npv(lo) * npv(hi) > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        if npv(lo) * npv(mid) <= 0:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def positions() -> dict:
    pos: dict[tuple, dict] = {}
    cash: dict[tuple, float] = {}
    flows: list[tuple[date, float]] = []
    income = 0.0
    for e in _active():
        key = (e["account"], e["ticker"])
        cash[(e["account"], e["currency"])] = cash.get((e["account"], e["currency"]), 0.0) + e["amount"]
        d = date.fromisoformat(e["trade_date"])
        if e["kind"] in ("BUY", "SELL", "DIVIDEND", "JCP", "FEE"):
            flows.append((d, e["amount"]))
        if e["kind"] in ("DIVIDEND", "JCP"):
            income += e["amount"]
        if not e["ticker"]:
            continue
        p = pos.setdefault(key, {"account": e["account"], "ticker": e["ticker"], "qty": 0.0, "avg": 0.0,
                                 "realized": 0.0, "income": 0.0, "currency": e["currency"]})
        if e["kind"] == "BUY":
            total = p["qty"] + e["qty"]
            p["avg"] = (p["avg"] * p["qty"] + e["qty"] * e["price"]) / total if total else 0.0
            p["qty"] = total
        elif e["kind"] == "SELL":
            p["realized"] += e["qty"] * (e["price"] - p["avg"])
            p["qty"] -= e["qty"]
        elif e["kind"] == "SPLIT":
            p["qty"] *= e["price"]
            p["avg"] = p["avg"] / e["price"] if e["price"] else p["avg"]
        elif e["kind"] in ("DIVIDEND", "JCP"):
            p["income"] += e["amount"]
    out = []
    mv_total = 0.0
    for p in pos.values():
        lp = _last_price(p["ticker"])
        p["cost"] = p["qty"] * p["avg"]
        if lp and p["qty"]:
            p.update(last=lp["close"], last_date=lp["date"], price_source=lp["source"], mv=p["qty"] * lp["close"],
                     unrealized=p["qty"] * (lp["close"] - p["avg"]))
            mv_total += p["mv"]
        out.append(p)
    if mv_total:
        flows.append((date.today(), mv_total))
    flows.sort()
    return {
        "positions": sorted(out, key=lambda p: (p["account"], p["ticker"])),
        "cash": [{"account": a, "currency": c, "balance": v} for (a, c), v in sorted(cash.items())],
        "market_value": mv_total, "income": income,
        "mwr": xirr(flows), "basis": "média ponderada (IN RFB 1585 art. 58)",
        "note": "MWR (XIRR) sobre fluxos de compra/venda/proventos/taxas + valor de mercado atual; sem preço = fora do MV.",
    }
