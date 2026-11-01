"""Chart drawings (trend lines, levels, rectangles, text, Fibonacci) saved per security.

Drawings are anchored in data space — (time, price) points — so they survive zoom,
resizes and new bars. Scope "D" holds date-based charts (daily/weekly/monthly),
scope "I" intraday charts. Stored in the local sqlite state, never sent anywhere.
"""

import json

from . import store
from .net import now_iso

TYPES = {"trend", "arrow", "hline", "vline", "rect", "text", "fib"}
MAX_ITEMS = 500


def _db():
    conn = store.db()
    conn.execute("CREATE TABLE IF NOT EXISTS chart_drawing (ticker TEXT NOT NULL, scope TEXT NOT NULL, items TEXT NOT NULL, "
                 "updated_at TEXT NOT NULL, PRIMARY KEY (ticker, scope))")
    return conn


def _scope(s) -> str:
    s = (s or "D").upper()
    if s not in ("D", "I"):
        raise ValueError("scope must be D (daily/weekly/monthly) or I (intraday)")
    return s


def get(q, ticker):
    _db()
    row = store.one("SELECT items, updated_at FROM chart_drawing WHERE ticker=? AND scope=?", (ticker.upper(), _scope(q.get("scope"))))
    return {"items": json.loads(row["items"]) if row else [], "updated_at": row["updated_at"] if row else None}


def put(body, ticker):
    scope = _scope(body.get("scope"))
    items = body.get("items") or []
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        raise ValueError(f"items must be a list of at most {MAX_ITEMS} drawings")
    clean = []
    for d in items:
        if not isinstance(d, dict) or d.get("type") not in TYPES:
            raise ValueError("unknown drawing type")
        pts = d.get("p") or []
        if not isinstance(pts, list) or not 1 <= len(pts) <= 2 or not all(
                isinstance(p, dict) and isinstance(p.get("t"), (int, float)) and isinstance(p.get("v"), (int, float)) for p in pts):
            raise ValueError("each drawing needs 1–2 points {t, v}")
        clean.append({"id": str(d.get("id") or "")[:40], "type": d["type"], "p": [{"t": p["t"], "v": p["v"]} for p in pts],
                      "color": str(d.get("color") or "#ffb000")[:20], "text": str(d.get("text") or "")[:300]})
    conn = _db()
    if clean:
        conn.execute("INSERT OR REPLACE INTO chart_drawing VALUES (?,?,?,?)", (ticker.upper(), scope, json.dumps(clean), now_iso()))
    else:
        conn.execute("DELETE FROM chart_drawing WHERE ticker=? AND scope=?", (ticker.upper(), scope))
    conn.commit()
    return {"ok": True, "count": len(clean)}


ROUTES_GET = [(r"^/api/drawings/([A-Za-z0-9.\-^]+)$", get)]
ROUTES_POST = [(r"^/api/drawings/([A-Za-z0-9.\-^]+)$", put)]
