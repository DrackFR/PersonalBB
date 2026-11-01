"""Paper trading: simulated market orders on the chart, filled at the worker's own (delayed) last price.

No broker, no real money. A live order fills at the last close of app.h_prices — the same bars SALT and the
W monitor rows use (for B3 the 15-minute brapi quote is refreshed first), so the fill is as late as the data:
brapi 15 min, US via Finnhub/Tiingo, COTAHIST end of day. The client never sends a price for live orders.
Replay orders (CHART replay mode) are simulated in the browser at the replay bar's close and never stored here.

Positions are derived from the order log, per ticker: long and short, average-cost accounting. Adding to a
position moves the average; reducing it realizes (fill − avg) × qty closed (sign-flipped for shorts); an order
that crosses zero closes the old side and opens the rest at the fill price.
"""

import math
import threading

from . import salt, store
from .net import now_iso

SIDES = ("buy", "sell")
MAX_QTY = 1e9
NOTE = ("Simulado / paper — preenchido no último preço do worker (atrasado: brapi ~15 min, EUA Finnhub/Tiingo, "
        "COTAHIST no fim do dia). Sem corretora. / Simulated — filled at the worker's delayed last price; no broker.")

_lock = threading.Lock()
_ready: set[int] = set()


def _db():
    conn = store.db()
    if id(conn) not in _ready:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS paper_order (
          id INTEGER PRIMARY KEY AUTOINCREMENT, ticker TEXT NOT NULL, side TEXT NOT NULL, qty REAL NOT NULL,
          price REAL NOT NULL, ts TEXT NOT NULL, mode TEXT NOT NULL DEFAULT 'live', note TEXT,
          price_date TEXT, source TEXT);
        CREATE INDEX IF NOT EXISTS ix_paper_order_ticker ON paper_order(ticker, id);
        """)
        _ready.add(id(conn))
    return conn


def _ticker(raw) -> str:
    t = str(raw or "").strip().upper()
    if not t:
        raise ValueError("informe o ticker / ticker is required")
    if not salt.TICKER_RX.match(t):
        raise ValueError("ticker inválido / invalid ticker")
    # One key for the order log whatever alias was typed and whether or not a price fetch works: the routed id
    # (BTC.CR -> BTC-USD.CRYPTO, oil.cmd -> BRENT.CMD), which is what markets.security reports as the ticker.
    from . import markets  # lazy: markets pulls in the source modules
    r = markets.route(t)
    return r.id if r else t


def last_price(ticker: str, prices_fn=None) -> dict:
    """{ticker, price, date, source} from the last bar with a close — SALT's price source."""
    d = (prices_fn or salt._app_prices)(ticker)
    bars = [b for b in d.get("bars") or [] if b.get("close") is not None]
    if not bars:
        raise LookupError(f"sem preço para {ticker} / no price for {ticker}")
    b = bars[-1]
    price = float(b["close"])
    if not math.isfinite(price) or price <= 0:
        raise LookupError(f"preço inválido para {ticker} / invalid price for {ticker}")
    return {"ticker": (d.get("security") or {}).get("ticker") or ticker, "price": price, "date": str(b["date"]),
            "source": " + ".join(d.get("sources") or []) or None}


def position(orders: list[dict]) -> dict:
    """Average-cost position from fills in order: {qty (signed, short < 0), avg (None when flat), realized}."""
    qty, avg, realized = 0.0, 0.0, 0.0
    for o in orders:
        q = float(o["qty"]) * (1 if o["side"] == "buy" else -1)
        px = float(o["price"])
        if qty == 0 or (qty > 0) == (q > 0):
            avg = (avg * abs(qty) + px * abs(q)) / (abs(qty) + abs(q))
            qty += q
            continue
        closed = min(abs(q), abs(qty))
        realized += closed * (px - avg) * (1 if qty > 0 else -1)
        rest = qty + q
        if abs(rest) < 1e-9:
            qty, avg = 0.0, 0.0
        elif (rest > 0) != (qty > 0):
            qty, avg = rest, px      # crossed zero: the remainder opens at the fill
        else:
            qty = rest
    return {"qty": qty, "avg": avg if qty else None, "realized": round(realized, 10)}


def _orders(ticker: str) -> list[dict]:
    _db()
    return store.rows("SELECT id, ticker, side, qty, price, ts, mode, note, price_date, source FROM paper_order "
                      "WHERE ticker=? ORDER BY id", (ticker,))


def state(ticker, prices_fn=None) -> dict:
    """GET /api/paper?ticker=X: the order log, the derived position, the last price and unrealized P&L."""
    t = _ticker(ticker)
    last, error = None, None
    try:
        last = last_price(t, prices_fn)
    except Exception as e:  # the log and position still show; P&L needs a price
        error = str(e)
    orders = _orders(t)
    pos = position(orders)
    upnl = pos["qty"] * (last["price"] - pos["avg"]) if last and pos["qty"] else (0.0 if last else None)
    return {"ticker": t, "orders": orders, "position": pos, "last": last["price"] if last else None,
            "last_date": last["date"] if last else None, "source": last["source"] if last else None,
            "upnl": upnl, "error": error, "simulated": True, "note": NOTE}


def summary() -> dict:
    """GET /api/paper without a ticker: positions of every ticker with orders (no price fetches)."""
    _db()
    out = []
    for r in store.rows("SELECT ticker, COUNT(*) AS n, MAX(ts) AS last_ts FROM paper_order GROUP BY ticker ORDER BY ticker"):
        out.append({"ticker": r["ticker"], "orders": r["n"], "last_ts": r["last_ts"], **position(_orders(r["ticker"]))})
    return {"positions": out, "simulated": True, "note": NOTE}


def place(body, prices_fn=None) -> dict:
    """POST /api/paper/orders {ticker, side: buy|sell, qty, note?}: a market order filled at the worker's last price."""
    if not isinstance(body, dict):
        raise ValueError("ordem deve ser um objeto / order must be an object")
    if str(body.get("mode") or "live").lower() != "live":
        raise ValueError("ordens de replay são simuladas no navegador / replay orders are simulated in the browser")
    t = _ticker(body.get("ticker"))
    side = str(body.get("side") or "").strip().lower()
    if side not in SIDES:
        raise ValueError("lado deve ser buy ou sell / side must be buy or sell")
    try:
        qty = float(body.get("qty"))
    except (TypeError, ValueError):
        raise ValueError("quantidade numérica obrigatória / a numeric qty is required") from None
    if not math.isfinite(qty) or qty <= 0 or qty > MAX_QTY:
        raise ValueError(f"quantidade deve estar entre 0 e {MAX_QTY:g} / qty must be in (0, {MAX_QTY:g}]")
    note = str(body.get("note") or "").strip()[:200] or None
    fill = last_price(t, prices_fn)  # any client "price" is ignored: live orders fill at the worker's price
    ts = now_iso()
    with _lock:
        conn = _db()
        cur = conn.execute("INSERT INTO paper_order (ticker, side, qty, price, ts, mode, note, price_date, source) "
                           "VALUES (?, ?, ?, ?, ?, 'live', ?, ?, ?)", (t, side, qty, fill["price"], ts, note, fill["date"], fill["source"]))
        conn.commit()
        oid = cur.lastrowid
    orders = _orders(t)
    pos = position(orders)
    return {"ok": True, "order": next(o for o in orders if o["id"] == oid),
            "fill": {"price": fill["price"], "date": fill["date"], "source": fill["source"], "ts": ts},
            "ticker": t, "orders": orders, "position": pos, "last": fill["price"], "last_date": fill["date"],
            "source": fill["source"], "upnl": pos["qty"] * (fill["price"] - pos["avg"]) if pos["qty"] else 0.0,
            "simulated": True, "note": NOTE}


def reset(body) -> dict:
    """POST /api/paper/reset {ticker?}: forget the orders of one ticker, or of every ticker."""
    body = body if isinstance(body, dict) else {}
    with _lock:
        conn = _db()
        if body.get("ticker"):
            n = conn.execute("DELETE FROM paper_order WHERE ticker=?", (_ticker(body["ticker"]),)).rowcount
        else:
            n = conn.execute("DELETE FROM paper_order").rowcount
        conn.commit()
    return {"ok": True, "deleted": n}


def h_get(q):
    return state(q["ticker"]) if q.get("ticker") else summary()


ROUTES_GET = [(r"^/api/paper$", h_get)]
ROUTES_POST = [
    (r"^/api/paper/orders$", place),
    (r"^/api/paper/reset$", reset),
]
