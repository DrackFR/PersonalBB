"""Chart drawings (trend lines, levels, rectangles, text, Fibonacci…) saved per security.

Drawings are anchored in data space — (time, price) points — so they survive zoom,
resizes and new bars. Scope "D" holds date-based charts (daily/weekly/monthly),
scope "I" intraday charts; a chart of another field or currency has a scope of its own
("D:PE_RATIO", "D:PR005:USD"), so its lines are never mixed with the price's. The id is a
security ("PETR4", "IDX_N225.YF") or a macro series ("SGS:432").
Stored in the local sqlite state, never sent anywhere.
"""

import json
import re
import urllib.parse

from . import store
from .net import now_iso

# every tool of the drawing bar (apps/desktop/src/functions/drawings.ts); the number of points each one takes
TYPES = {"trend": 2, "ray": 2, "arrow": 2, "hline": 1, "vline": 1, "rect": 2, "text": 1, "fib": 2, "channel": 3,
         "regress": 2, "ellipse": 2, "measure": 2, "pitchfork": 3, "fibfan": 2, "fibarc": 2, "fibtime": 2, "callout": 2}
MAX_ITEMS = 500
MAX_POINTS = 3
_SCOPE = re.compile(r"^[DI](:[A-Z0-9_.\-]{1,24}){0,2}$")
_HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{3,8}$")


def _db():
    conn = store.db()
    conn.execute("CREATE TABLE IF NOT EXISTS chart_drawing (ticker TEXT NOT NULL, scope TEXT NOT NULL, items TEXT NOT NULL, "
                 "updated_at TEXT NOT NULL, PRIMARY KEY (ticker, scope))")
    return conn


def _scope(s) -> str:
    s = str(s or "D").upper()
    if not _SCOPE.match(s):
        raise ValueError("scope must be D (daily/weekly/monthly) or I (intraday), optionally with the field charted / escopo inválido")
    return s


def _key(ticker: str) -> str:
    return urllib.parse.unquote(ticker).upper()


def get(q, ticker):
    _db()
    row = store.one("SELECT items, updated_at FROM chart_drawing WHERE ticker=? AND scope=?", (_key(ticker), _scope(q.get("scope"))))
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
        if not isinstance(pts, list) or not 1 <= len(pts) <= MAX_POINTS or not all(
                isinstance(p, dict) and isinstance(p.get("t"), (int, float)) and isinstance(p.get("v"), (int, float)) for p in pts):
            raise ValueError("each drawing needs 1–3 points {t, v}")
        if len(pts) > TYPES[d["type"]]:
            raise ValueError(f"{d['type']}: too many points")
        raw_color = str(d.get("color") or "").strip()[:20]
        color = raw_color if _HEX_COLOR.match(raw_color) else "#ffb000"
        row = {"id": str(d.get("id") or "")[:40], "type": d["type"], "p": [{"t": p["t"], "v": p["v"]} for p in pts],
               "color": color, "text": str(d.get("text") or "")[:300]}
        for k, lo, hi in (("w", 1, 4), ("dash", 0, 4), ("sd", 0.5, 4)):  # line width, dash style, regression ± n sd
            v = d.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi:
                row[k] = v
        for k in ("fill", "ext", "locked"):  # shading of a channel / Fibonacci; a horizontal line extended to both edges; lock flag
            if isinstance(d.get(k), bool):
                row[k] = d[k]
        if d.get("fontSize") in ("S", "M", "L"):
            row["fontSize"] = d["fontSize"]
        clean.append(row)
    conn = _db()
    if clean:
        conn.execute("INSERT OR REPLACE INTO chart_drawing VALUES (?,?,?,?)", (_key(ticker), scope, json.dumps(clean), now_iso()))
    else:
        conn.execute("DELETE FROM chart_drawing WHERE ticker=? AND scope=?", (_key(ticker), scope))
    conn.commit()
    return {"ok": True, "count": len(clean)}


ROUTES_GET = [(r"^/api/drawings/([A-Za-z0-9._^=:%\-]+)$", get)]
ROUTES_POST = [(r"^/api/drawings/([A-Za-z0-9._^=:%\-]+)$", put)]
