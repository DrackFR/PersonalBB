"""Append-only manual ledger with weighted-average cost (média ponderada) and MWR.

Edits are never in place: a REVERSAL row cancels an earlier entry and a new
entry is appended. Positions are always rebuilt by replaying the ledger.

Currencies (C08, lead decision 2026-11-10): positions keep their own currency (avg, cost, mv, income per position);
the portfolio totals are in BRL. market_value converts each position's mv at the latest PTAX sell (closing) on or
before its last_date — the basis RISK uses; income converts each DIVIDEND/JCP at its date's PTAX; the MWR converts
every flow at its date's PTAX. Without a rate for a needed currency the total is null with a reason (*_reason),
never an unconverted sum. fx lists the rate used per currency; market_value_by_currency keeps the local sums.
"""

from bisect import bisect_right
from datetime import date

from . import store
from .net import now_iso

KINDS = ("BUY", "SELL", "DIVIDEND", "JCP", "FEE", "DEPOSIT", "WITHDRAW", "SPLIT", "REVERSAL")


def add(t: dict) -> dict:
    kind = t["kind"].upper()
    # ISO date, normalised ("20260105" -> "2026-01-05"); anything else is a 400.
    trade_date = date.fromisoformat(str(t["trade_date"]).strip()).isoformat() if t.get("trade_date") else date.today().isoformat()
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
        (trade_date, t.get("account") or "PRINCIPAL", kind, ticker, qty, price,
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
    # A 0 or NULL close is a missing value, not a price (C08): the position stays outside market_value.
    return store.one("SELECT date, close, source FROM price_bar WHERE ticker=? AND close > 0 ORDER BY date DESC LIMIT 1",
                     (ticker,))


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


BASE = "BRL"
XIRR_OUT_OF_RANGE = "fora do intervalo de busca (> 1000% a.a.)"
XIRR_BELOW_RANGE = "fora do intervalo de busca (< -99% a.a.)"
FX_SOURCE = "BCB PTAX venda (fechamento)"


def _ptax(currencies: set, since: str) -> dict:
    """currency -> (sorted dates, {date: rate}) of the PTAX sell closing rate, or the reason there is none."""
    from . import fx
    out = {}
    for cur in sorted(currencies - {BASE}):
        try:
            # fx.series starts at today − 365·years: count whole days (+2 of margin for leap years), not calendar
            # years, so the window always reaches back to the first trade
            years = min(30, max(1, (date.today() - date.fromisoformat(since[:10])).days // 365 + 2))
            rows = {o["date"]: o["value"] for o in fx.series("PTAX", cur, years)["obs"]
                    if isinstance(o.get("value"), (int, float)) and o["value"] > 0}
            out[cur] = (sorted(rows), rows) if rows else f"PTAX {cur}: sem cotações"
        except Exception as e:  # noqa: BLE001 — the total is null with this reason, the positions still show
            out[cur] = f"PTAX {cur}: {e}"
    return out


def _rate(fxr: dict, cur: str, day: str) -> tuple[float, str] | str:
    """(rate, rate date) of the latest PTAX on or before `day`, or why there is none."""
    if cur == BASE:
        return 1.0, day
    hit = fxr.get(cur)
    if not isinstance(hit, tuple):
        return hit or f"PTAX {cur}: sem cotações"
    ds, rows = hit
    i = bisect_right(ds, day) - 1
    return (rows[ds[i]], ds[i]) if i >= 0 else f"PTAX {cur}: sem cotação até {day}"


def positions() -> dict:
    pos: dict[tuple, dict] = {}
    cash: dict[tuple, float] = {}
    flows: list[tuple[str, float, str]] = []  # (date, amount, currency), converted to BRL below
    incomes: list[tuple[str, float, str]] = []
    active = _active()
    curs = {(e["currency"] or BASE).upper() for e in active}
    fxr = _ptax(curs, min(e["trade_date"] for e in active)) if curs - {BASE} else {}
    for e in active:
        key = (e["account"], e["ticker"])
        cash[(e["account"], e["currency"])] = cash.get((e["account"], e["currency"]), 0.0) + e["amount"]
        cur = (e["currency"] or BASE).upper()
        if e["kind"] in ("BUY", "SELL", "DIVIDEND", "JCP", "FEE"):
            flows.append((e["trade_date"], e["amount"], cur))
        if e["kind"] in ("DIVIDEND", "JCP"):
            incomes.append((e["trade_date"], e["amount"], cur))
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
    mv_total: float | None = 0.0
    by_cur: dict[str, float] = {}
    used: dict[str, dict] = {}
    why: dict[str, str] = {}
    for p in pos.values():
        lp = _last_price(p["ticker"])
        p["cost"] = p["qty"] * p["avg"]
        if lp and p["qty"]:
            p.update(last=lp["close"], last_date=lp["date"], price_source=lp["source"], mv=p["qty"] * lp["close"],
                     unrealized=p["qty"] * (lp["close"] - p["avg"]))
            cur = (p["currency"] or BASE).upper()
            by_cur[cur] = by_cur.get(cur, 0.0) + p["mv"]
            r = _rate(fxr, cur, lp["date"])
            if isinstance(r, str):
                why.setdefault("market_value", r)
                mv_total = None
            else:
                p.update(fx_rate=r[0], fx_date=r[1], mv_brl=p["mv"] * r[0])
                if mv_total is not None:
                    mv_total += p["mv_brl"]
                if cur != BASE and r[1] >= (used.get(cur) or {}).get("date", ""):
                    used[cur] = {"rate": r[0], "date": r[1], "source": FX_SOURCE}
        out.append(p)
    income: float | None = 0.0
    for d, amt, cur in incomes:
        r = _rate(fxr, cur, d)
        if isinstance(r, str):
            why.setdefault("income", r)
            income = None
            break
        income += amt * r[0]
    cash_flows = []
    for d, amt, cur in flows:
        r = _rate(fxr, cur, d)
        if isinstance(r, str):
            why.setdefault("mwr", r)
            break
        cash_flows.append((date.fromisoformat(d), amt * r[0]))
    if mv_total is None:
        why.setdefault("mwr", "valor de mercado em BRL indisponível (" + why.get("market_value", "") + ")")
    mwr = None
    if "mwr" not in why:
        if mv_total:
            cash_flows.append((date.today(), mv_total))
        cash_flows.sort()
        mwr = xirr(cash_flows)
        if mwr is None and any(v < 0 for _, v in cash_flows) and any(v > 0 for _, v in cash_flows):
            # both signs, no root between -99% and +1000% a.a.: said, not silent. A net gain puts it above the range.
            why["mwr"] = XIRR_OUT_OF_RANGE if sum(v for _, v in cash_flows) > 0 else XIRR_BELOW_RANGE
    return {
        "positions": sorted(out, key=lambda p: (p["account"], p["ticker"])),
        "cash": [{"account": a, "currency": c, "balance": v} for (a, c), v in sorted(cash.items())],
        "market_value": mv_total, "market_value_reason": why.get("market_value"),
        "market_value_by_currency": by_cur, "base_currency": BASE, "fx": used,
        "income": income, "income_reason": why.get("income"),
        "mwr": mwr, "mwr_reason": why.get("mwr"), "basis": "média ponderada (IN RFB 1585 art. 58)",
        "note": "MWR (XIRR) sobre fluxos de compra/venda/proventos/taxas + valor de mercado atual, em BRL à PTAX de cada "
                "data; sem preço = fora do MV.",
    }
