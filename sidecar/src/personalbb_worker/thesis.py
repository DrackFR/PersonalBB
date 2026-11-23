"""TESE: structured investment theses per ticker, with their price triggers as linked SALT alert rules.

A thesis has a title, a side (long/short), the thesis text (markdown-lite, rendered by the UI), a target price, a
horizon date, a list of catalysts (date + description + done flag), an invalidation trigger (a price level and/or a
text condition), a conviction from 1 to 5 and a status: ativa (open), realizada (target reached / thesis played
out), invalidada (the invalidation happened) or encerrada (closed for any other reason).

Linked alerts. With alerts on (the default), the target and the invalidation price become SALT rules (salt.rules_op):
  long:  target → "above" target,  invalidation → "below" invalidation
  short: target → "below" target,  invalidation → "above" invalidation
SALT's crossing semantics apply (a rule fires when the price crosses the level; one trigger per day). Editing a level
updates its rule (SALT then takes a fresh crossing baseline); clearing a level, turning alerts off or deleting the
thesis deletes the rule; closing the thesis (any status other than ativa) disables the rules and reopening enables
them again. A rule deleted in SALT shows as "ausente" and is recreated on the next save of the thesis. The card shows
each rule's state: armada (on, would fire on the next crossing), disparou (fired on that day; SALT re-arms it the next
day by itself), desligada (off) or ausente (missing), with the last trigger message.

Prices. Current price = the last close of the bars SALT reads (app.h_prices, B3 quote refreshed first — brapi cached
15 min, US via Finnhub/Tiingo, end-of-day COTAHIST); not real time. The entry price is that last close when the thesis
is created (or the close on/before the creation day when it could not be read then); closing a thesis freezes the exit
price. P&L since creation = side × (exit-or-current / entry − 1), price only (no proceeds); "P&L total" adds proceeds
through the dividend-adjusted closes. Distance to target / invalidation = level / current − 1. A thesis whose ticker
has no prices still lists, without the price fields.

Storage: thesis table in the worker's SQLite store. Routes: GET /api/tese (list + filters), GET /api/tese/<id>
(card with linked decisions and alert states), POST /api/tese {op: create|update|status|delete}.

Thesis reviews (PBB-07, docs/ai-flows.md). A review keeps three parts apart: the calculable invalidation (deterministic
checks — price against the invalidation level and the target, horizon expiry, overdue catalysts; no AI), the textual
evidence (filings, news, the user's own invalidation text, with their sources) and the AI interpretation (labelled as
such, possibly empty). A review is stored `pending` and NEVER changes the thesis or the decision journal; only
apply_review(..., confirm=True) — an explicit user confirmation — writes its proposed change (status, target,
inval_price, inval_text, conviction, optionally a linked decision) in one transaction and marks it `applied`.
Routes: GET /api/tese/<id>/reviews, POST /api/tese/<id>/review, POST /api/tese/<id>/review/<rev_id>/apply {confirm: true}.
"""

import json
import math
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import store
from .net import now_iso

SIDES = ("long", "short")
STATUSES = ("ativa", "realizada", "invalidada", "encerrada")
FIELDS = ("ticker", "title", "side", "body", "target", "horizon", "catalysts", "inval_price", "inval_text", "conviction",
          "alerts")
MAX_THESES = 500
MAX_CATALYSTS = 30
PRICE_TTL = 60  # s: one list/card render reads each ticker once; SALT's own caches sit underneath
TICKER_RX = re.compile(r"^[A-Z0-9][A-Z0-9.\-^]{0,24}$")  # same as SALT, so every thesis can carry its rules
NOTE = ("Preço atual: último fechamento das mesmas barras do SALT/W (brapi com cache de 15 min, EUA via Finnhub/Tiingo, "
        "COTAHIST no fim do dia) — não é tempo real. P&L desde a criação = lado × (preço atual ou de saída ÷ preço de "
        "entrada − 1), só preço; 'total' inclui proventos (fechamentos ajustados). Alertas: regras SALT (alvo e "
        "invalidação) que disparam no cruzamento do nível, no máximo 1× por dia.")

_ready: set[int] = set()
_px_lock = threading.Lock()
_px_cache: dict[str, tuple[float, dict]] = {}


def _db():
    conn = store.db()
    if id(conn) not in _ready:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS thesis (
          id INTEGER PRIMARY KEY AUTOINCREMENT, ticker TEXT NOT NULL, title TEXT NOT NULL, side TEXT NOT NULL,
          body TEXT, target REAL, horizon TEXT, catalysts TEXT, inval_price REAL, inval_text TEXT, conviction INTEGER,
          status TEXT NOT NULL DEFAULT 'ativa', alerts INTEGER NOT NULL DEFAULT 1, target_rule INTEGER, inval_rule INTEGER,
          entry_price REAL, entry_date TEXT, exit_price REAL, exit_date TEXT, closed_at TEXT,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS ix_thesis_ticker ON thesis(ticker);
        CREATE TABLE IF NOT EXISTS thesis_review (
          id TEXT PRIMARY KEY,
          thesis_id INTEGER NOT NULL,
          created_at TEXT NOT NULL,
          calculable_invalidation TEXT NOT NULL,
          textual_evidence TEXT NOT NULL,
          ai_interpretation TEXT,
          proposed_change TEXT,
          sources TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'pending',
          applied_at TEXT
        );
        CREATE INDEX IF NOT EXISTS ix_thesis_review_thesis ON thesis_review(thesis_id);
        """)
        _ready.add(id(conn))
    return conn


def today() -> str:
    from .salt import today_brt
    return today_brt()


# ---------------------------------------------------------------- prices (shared with decisions.py)

def price_path(ticker: str, prices_fn=None) -> dict:
    """{last, date, source, bars: [(date, close, adj_close)]} from the bars SALT reads; cached PRICE_TTL s.
    prices_fn(ticker) -> h_prices-shaped dict replaces the worker's price path (tests)."""
    t = ticker.upper()
    if prices_fn is None:
        with _px_lock:
            hit = _px_cache.get(t)
            if hit and time.time() - hit[0] < PRICE_TTL:
                return hit[1]
        from .salt import _app_prices
        d = _app_prices(t)
    else:
        d = prices_fn(t)
    bars = [(str(b["date"])[:10], float(b["close"]), float(b.get("adj_close") or b["close"]))
            for b in d.get("bars") or [] if b.get("close")]
    if not bars:
        raise LookupError(f"{t}: sem preços / no prices")
    out = {"last": bars[-1][1], "date": bars[-1][0], "source": " + ".join(d.get("sources") or []), "bars": bars}
    if prices_fn is None:
        with _px_lock:
            _px_cache[t] = (time.time(), out)
    return out


def prices_for(tickers, prices_fn=None) -> dict[str, dict]:
    """{ticker: price_path or {"error": ...}}, 4 tickers at a time; one failing never stops the others."""
    def one(t):
        try:
            return t, price_path(t, prices_fn)
        except Exception as e:
            return t, {"error": f"{e}"[:160]}
    uniq = sorted({t for t in tickers if t})
    if not uniq:
        return {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        return dict(pool.map(one, uniq))


def bar_on(p: dict, day: str) -> tuple | None:
    """The bar on or before `day` (date, close, adj_close), else None."""
    best = None
    for b in p["bars"]:
        if b[0] <= day:
            best = b
        else:
            break
    return best


def moves(p: dict, entry: float | None, day: str | None, sign: int = 1, last: float | None = None,
          last_day: str | None = None) -> dict:
    """Price and total-return move from `entry` (a raw price on `day`) to `last` (default: the last close; a frozen
    exit price passes its own `last_day`). Total return scales each raw price by its bar's adjustment factor
    adj_close/close: (last · f_last) / (entry · f_entry) − 1, so proceeds paid after `last_day` do not count."""
    if last is None:
        last, last_day = p["last"], None
    if not entry or entry <= 0 or not last:
        return {"move": None, "move_tr": None}
    mv = last / entry - 1
    tr = None
    b = bar_on(p, day) if day else None
    e = bar_on(p, last_day) if last_day else (p["bars"][-1] if p.get("bars") else None)
    if b and b[1] and e and e[1]:
        f, fl = b[2] / b[1], e[2] / e[1]
        tr = last * fl / (entry * f) - 1 if f > 0 and fl > 0 else None
    return {"move": sign * mv, "move_tr": None if tr is None else sign * tr}


# ---------------------------------------------------------------- validation

def _num(x, name: str) -> float | None:
    if x is None or (isinstance(x, str) and not x.strip()):
        return None
    try:
        v = float(str(x).replace(",", ".")) if isinstance(x, str) else float(x)
    except (TypeError, ValueError):
        raise ValueError(f"{name}: número inválido / invalid number") from None
    if not math.isfinite(v) or v <= 0 or v > 1e9:
        raise ValueError(f"{name}: deve ser > 0 / must be > 0")
    return v


def _day(x, name: str) -> str | None:
    if x is None or not str(x).strip():
        return None
    try:
        return date.fromisoformat(str(x).strip()[:10]).isoformat()
    except ValueError:
        raise ValueError(f"{name}: data AAAA-MM-DD / date YYYY-MM-DD") from None


def clean_catalysts(items) -> list[dict]:
    if items is None:
        return []
    if not isinstance(items, list):
        raise ValueError("catalisadores devem ser uma lista / catalysts must be a list")
    out = []
    for it in items:
        if isinstance(it, str):
            it = {"text": it}
        if not isinstance(it, dict):
            raise ValueError("catalisador inválido / invalid catalyst")
        text = str(it.get("text") or "").strip()[:200]
        d = _day(it.get("date"), "catalisador / catalyst")
        if not text and not d:
            continue
        if not text:
            raise ValueError("catalisador sem descrição / catalyst without a description")
        out.append({"date": d, "text": text, "done": bool(it.get("done"))})
    if len(out) > MAX_CATALYSTS:
        raise ValueError(f"até {MAX_CATALYSTS} catalisadores / at most {MAX_CATALYSTS} catalysts")
    return sorted(out, key=lambda c: (c["date"] is None, c["date"] or "", c["text"]))


def clean(body, old: dict | None = None) -> dict:
    """Validated thesis fields (merged over `old` for updates). Raises ValueError with a bilingual message."""
    if not isinstance(body, dict):
        raise ValueError("tese deve ser um objeto / thesis must be an object")
    base = {k: (old or {}).get(k) for k in FIELDS}
    if old:
        base["catalysts"] = json.loads(old.get("catalysts") or "[]")
    m = {**base, **{k: body[k] for k in FIELDS if k in body}}
    ticker = str(m.get("ticker") or "").strip().upper()
    if not TICKER_RX.match(ticker):
        raise ValueError("ticker inválido / invalid ticker")
    title = re.sub(r"\s+", " ", str(m.get("title") or "")).strip()[:120]
    if not title:
        raise ValueError("informe o título / title is required")
    side = str(m.get("side") or "long").strip().lower()
    if side not in SIDES:
        raise ValueError("lado deve ser long ou short / side must be long or short")
    text = str(m.get("body") or "").replace("\r\n", "\n")
    if len(text) > 20000:
        raise ValueError("texto longo demais (máx. 20 000) / text too long (max 20,000)")
    target = _num(m.get("target"), "alvo / target")
    inval = _num(m.get("inval_price"), "invalidação / invalidation")
    if target and inval and ((side == "long" and inval >= target) or (side == "short" and inval <= target)):
        raise ValueError("long: invalidação abaixo do alvo; short: acima / long: invalidation below the target; short: above")
    conv = m.get("conviction")
    if conv in (None, ""):
        conv = None
    else:
        try:
            conv = int(conv)
        except (TypeError, ValueError):
            raise ValueError("convicção 1–5 / conviction 1–5") from None
        if not 1 <= conv <= 5:
            raise ValueError("convicção 1–5 / conviction 1–5")
    alerts = m.get("alerts")
    return {"ticker": ticker, "title": title, "side": side, "body": text.strip() or None, "target": target,
            "horizon": _day(m.get("horizon"), "horizonte / horizon"), "catalysts": clean_catalysts(m.get("catalysts")),
            "inval_price": inval, "inval_text": str(m.get("inval_text") or "").strip()[:500] or None, "conviction": conv,
            "alerts": 1 if alerts is None or bool(alerts) else 0}


def _get(tid) -> dict:
    try:
        tid = int(tid)
    except (TypeError, ValueError):
        raise ValueError("id inválido / invalid id") from None
    _db()
    row = store.one("SELECT * FROM thesis WHERE id=?", (tid,))
    if not row:
        raise LookupError(f"tese {tid} não existe / thesis {tid} not found")
    return row


def exists(tid) -> bool:
    _db()
    return bool(store.one("SELECT 1 AS x FROM thesis WHERE id=?", (int(tid),)))


# ---------------------------------------------------------------- linked SALT rules

def rule_kinds(side: str) -> dict[str, str]:
    """SALT rule kind per level: long target above / invalidation below; short the other way round."""
    return {"target": "above", "inval": "below"} if side == "long" else {"target": "below", "inval": "above"}


def _rule_row(rid) -> dict | None:
    if not rid:
        return None
    from . import salt
    salt._db()
    return store.one("SELECT * FROM salt_rule WHERE id=?", (rid,))


def _sync_rules(th: dict) -> list[str]:
    """Create/update/delete/enable the thesis's SALT rules so they match its levels, side and status.
    Returns warnings (e.g. SALT's rule limit); the thesis itself is always saved."""
    from . import salt
    warnings = []
    kinds = rule_kinds(th["side"])
    active = th["status"] == "ativa"
    conn = _db()
    for what, col, level in (("target", "target_rule", th["target"]), ("inval", "inval_rule", th["inval_price"])):
        rid = th.get(col)
        row = _rule_row(rid)
        want = bool(th["alerts"]) and level is not None
        label = "alvo" if what == "target" else "invalidação"
        note = f"TESE #{th['id']} · {label} · {th['title']}"[:200]
        try:
            if not want:
                if row:
                    salt.rules_op({"op": "delete", "id": row["id"]})
                new = None
            elif row:
                salt.rules_op({"op": "update", "id": row["id"], "rule": {"kind": kinds[what], "ticker": th["ticker"],
                                                                         "value": level, "note": note, "enabled": active}})
                new = row["id"]
            else:
                r = salt.rules_op({"op": "create", "rule": {"kind": kinds[what], "ticker": th["ticker"], "value": level,
                                                            "note": note, "enabled": active}})
                new = r["rule"]["id"]
        except ValueError as e:
            warnings.append(f"alerta de {label}: {e}")
            new = row["id"] if row else None
        if new != rid:
            with conn:
                conn.execute(f"UPDATE thesis SET {col}=? WHERE id=?", (new, th["id"]))
            th[col] = new
    return warnings


def rule_state(rid, today_s: str | None = None) -> dict | None:
    """armada / disparou / desligada / ausente, with SALT's own fields and the rule's last trigger."""
    if not rid:
        return None
    row = _rule_row(rid)
    if not row:
        return {"id": rid, "state": "ausente"}
    today_s = today_s or today()
    last = store.one("SELECT at, day, message, value FROM salt_trigger WHERE rule_id=? ORDER BY id DESC LIMIT 1", (rid,))
    enabled = bool(row["enabled"])
    armed = enabled and (row["fired_day"] != today_s or bool(row["rearm"]))
    state = "desligada" if not enabled else ("disparou" if row["fired_day"] else "armada")
    return {"id": rid, "state": state, "armed": armed, "kind": row["kind"], "value": row["value"], "enabled": enabled,
            "fired_day": row["fired_day"], "fired_today": row["fired_day"] == today_s, "rearm": bool(row["rearm"]),
            "last_value": row["last_value"], "last_checked_at": row["last_checked_at"], "last_error": row["last_error"],
            "last_trigger": last}


# ---------------------------------------------------------------- CRUD

def _fill_entry(th: dict, p: dict | None) -> None:
    """Entry price for a thesis created while its prices could not be read: the close on/before its creation day."""
    if th["entry_price"] or not p or "error" in p:
        return
    b = bar_on(p, th["created_at"][:10])
    if b:
        conn = _db()
        with conn:
            conn.execute("UPDATE thesis SET entry_price=?, entry_date=? WHERE id=?", (b[1], b[0], th["id"]))
        th["entry_price"], th["entry_date"] = b[1], b[0]


def op(body, prices_fn=None) -> dict:
    """POST /api/tese: {op: create|update|status|delete, id?, thesis?, status?, keep_alerts?}."""
    if not isinstance(body, dict):
        raise ValueError("corpo deve ser um objeto JSON / body must be a JSON object")
    kind = str(body.get("op") or ("update" if body.get("id") else "create")).lower()
    conn = _db()
    now = now_iso()
    if kind == "create":
        if store.one("SELECT COUNT(*) AS n FROM thesis")["n"] >= MAX_THESES:
            raise ValueError(f"limite de {MAX_THESES} teses / at most {MAX_THESES} theses")
        c = clean(body.get("thesis") or {})
        entry = entry_day = None
        try:
            p = price_path(c["ticker"], prices_fn)
            entry, entry_day = p["last"], p["date"]
        except Exception:
            pass  # filled later from the bar on/before the creation day (_fill_entry)
        with conn:
            cur = conn.execute(
                "INSERT INTO thesis(ticker, title, side, body, target, horizon, catalysts, inval_price, inval_text, conviction, "
                "status, alerts, entry_price, entry_date, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,'ativa',?,?,?,?,?)",
                (c["ticker"], c["title"], c["side"], c["body"], c["target"], c["horizon"], json.dumps(c["catalysts"], ensure_ascii=False),
                 c["inval_price"], c["inval_text"], c["conviction"], c["alerts"], entry, entry_day, now, now))
        th = _get(cur.lastrowid)
        warnings = _sync_rules(th)
        return {"ok": True, "thesis": card(th["id"], prices_fn, with_prices=False), "warnings": warnings}
    old = _get(body.get("id"))
    if kind == "delete":
        from . import salt
        if not body.get("keep_alerts"):
            for rid in (old["target_rule"], old["inval_rule"]):
                if _rule_row(rid):
                    salt.rules_op({"op": "delete", "id": rid})
        unlinked = 0
        from . import decisions
        decisions._db()
        with conn:
            unlinked = conn.execute("UPDATE decision SET thesis_id=NULL WHERE thesis_id=?", (old["id"],)).rowcount
            conn.execute("DELETE FROM thesis_review WHERE thesis_id=?", (old["id"],))  # reviews of a deleted thesis
            conn.execute("DELETE FROM thesis WHERE id=?", (old["id"],))
        return {"ok": True, "deleted": old["id"], "decisions_unlinked": unlinked}
    if kind == "status":
        st = str(body.get("status") or "").strip().lower()
        if st not in STATUSES:
            raise ValueError(f"status deve ser {', '.join(STATUSES)} / status must be {', '.join(STATUSES)}")
        if st == "ativa":
            sets = ("status='ativa', closed_at=NULL, exit_price=NULL, exit_date=NULL", ())
        else:
            ex = ex_day = None
            try:
                p = price_path(old["ticker"], prices_fn)
                ex, ex_day = p["last"], p["date"]
            except Exception:
                pass
            keep = old["status"] != "ativa" and old["exit_price"]  # closed → closed: keep the first exit price
            sets = ("status=?, closed_at=?, exit_price=?, exit_date=?",
                    (st, old["closed_at"] or now, old["exit_price"] if keep else ex, old["exit_date"] if keep else ex_day))
        with conn:
            conn.execute(f"UPDATE thesis SET {sets[0]}, updated_at=? WHERE id=?", (*sets[1], now, old["id"]))
        th = _get(old["id"])
        warnings = _sync_rules(th)
        return {"ok": True, "thesis": card(th["id"], prices_fn, with_prices=False), "warnings": warnings}
    if kind != "update":
        raise ValueError("op deve ser create, update, status ou delete / op must be create, update, status or delete")
    c = clean(body.get("thesis") or {}, old)
    reset = c["ticker"] != old["ticker"]  # another security: a new entry price
    entry, entry_day = old["entry_price"], old["entry_date"]
    if reset:
        entry = entry_day = None
        try:
            p = price_path(c["ticker"], prices_fn)
            entry, entry_day = p["last"], p["date"]
        except Exception:
            pass
    with conn:
        conn.execute("UPDATE thesis SET ticker=?, title=?, side=?, body=?, target=?, horizon=?, catalysts=?, inval_price=?, "
                     "inval_text=?, conviction=?, alerts=?, entry_price=?, entry_date=?, updated_at=? WHERE id=?",
                     (c["ticker"], c["title"], c["side"], c["body"], c["target"], c["horizon"],
                      json.dumps(c["catalysts"], ensure_ascii=False), c["inval_price"], c["inval_text"], c["conviction"],
                      c["alerts"], entry, entry_day, now, old["id"]))
    th = _get(old["id"])
    warnings = _sync_rules(th)
    return {"ok": True, "thesis": card(th["id"], prices_fn, with_prices=False), "warnings": warnings}


# ---------------------------------------------------------------- read side

def _out(th: dict, p: dict | None, today_s: str) -> dict:
    """A thesis row with its price-derived fields (p = price_path, an {"error"} dict, or None to skip prices)."""
    o = {k: th[k] for k in ("id", "ticker", "title", "side", "body", "target", "horizon", "inval_price", "inval_text",
                            "conviction", "status", "entry_price", "entry_date", "exit_price", "exit_date", "closed_at",
                            "created_at", "updated_at", "target_rule", "inval_rule")}
    o["alerts"] = bool(th["alerts"])
    cats = json.loads(th["catalysts"] or "[]")
    for c in cats:
        c["days"] = (date.fromisoformat(c["date"]) - date.fromisoformat(today_s)).days if c.get("date") else None
    o["catalysts"] = cats
    nxt = next((c for c in cats if not c["done"] and c.get("date") and c["date"] >= today_s), None)
    o["next_catalyst"] = nxt
    o["days_to_horizon"] = (date.fromisoformat(th["horizon"]) - date.fromisoformat(today_s)).days if th["horizon"] else None
    o["days_open"] = ((date.fromisoformat(th["closed_at"][:10]) if th["closed_at"] else date.fromisoformat(today_s))
                      - date.fromisoformat(th["created_at"][:10])).days
    sign = 1 if th["side"] == "long" else -1
    o.update(last=None, last_date=None, price_source=None, price_error=None, pnl=None, pnl_tr=None, to_target=None,
             to_inval=None, progress=None, flags=[])
    if p is None:
        return o
    if "error" in p:
        o["price_error"] = p["error"]
        return o
    o.update(last=p["last"], last_date=p["date"], price_source=p["source"])
    closed = th["status"] != "ativa" and th["exit_price"]
    ref = th["exit_price"] if closed else p["last"]
    m = moves(p, th["entry_price"], th["entry_date"], sign, ref, th["exit_date"] if closed else None)
    o["pnl"], o["pnl_tr"] = m["move"], m["move_tr"]
    last = p["last"]
    if th["target"]:
        o["to_target"] = th["target"] / last - 1
    if th["inval_price"]:
        o["to_inval"] = th["inval_price"] / last - 1
    if th["target"] and th["entry_price"] and th["target"] != th["entry_price"]:
        o["progress"] = (last - th["entry_price"]) / (th["target"] - th["entry_price"])
    if th["status"] == "ativa":
        if th["target"] and (last >= th["target"] if sign > 0 else last <= th["target"]):
            o["flags"].append("alvo")          # target reached: mark realizada?
        if th["inval_price"] and (last <= th["inval_price"] if sign > 0 else last >= th["inval_price"]):
            o["flags"].append("invalidacao")   # invalidation level breached: mark invalidada?
        if o["days_to_horizon"] is not None and o["days_to_horizon"] < 0:
            o["flags"].append("horizonte")     # horizon passed
    return o


def _decisions_of(ids: list[int]) -> dict[int, list[dict]]:
    if not ids:
        return {}
    from . import decisions
    decisions._db()
    rows = store.rows(f"SELECT id, day, ticker, action, size, size_unit, confidence, price, reviewed_at, review_outcome, "
                      f"review_grade, thesis_id FROM decision WHERE thesis_id IN ({','.join('?' * len(ids))}) ORDER BY day, id", ids)
    out: dict[int, list[dict]] = {}
    for r in rows:
        out.setdefault(r["thesis_id"], []).append(r)
    return out


def card(tid, prices_fn=None, with_prices: bool = True) -> dict:
    """GET /api/tese/<id>: one thesis with prices, its alert rules' states and its linked decisions."""
    th = _get(tid)
    today_s = today()
    p = prices_for([th["ticker"]], prices_fn)[th["ticker"]] if with_prices else None
    if p is not None:
        _fill_entry(th, p)
    o = _out(th, p, today_s)
    o["rules"] = {"target": rule_state(th["target_rule"], today_s), "inval": rule_state(th["inval_rule"], today_s)}
    o["decisions"] = _decisions_of([th["id"]]).get(th["id"], [])
    return o


def listing(status: str = "", ticker: str = "", side: str = "", text: str = "", min_conv: int = 0,
            with_prices: bool = True, prices_fn=None) -> dict:
    _db()
    where, args = [], []
    if status:
        sts = [s for s in status.lower().split(",") if s in STATUSES]
        if not sts:
            raise ValueError(f"status ∈ {', '.join(STATUSES)}")
        where.append(f"status IN ({','.join('?' * len(sts))})")
        args += sts
    if ticker:
        where.append("ticker=?")
        args.append(ticker.upper())
    if side:
        if side.lower() not in SIDES:
            raise ValueError("side ∈ long, short")
        where.append("side=?")
        args.append(side.lower())
    if min_conv:
        where.append("conviction >= ?")
        args.append(int(min_conv))
    if text:
        where.append("(title LIKE ? OR body LIKE ? OR inval_text LIKE ? OR ticker LIKE ?)")
        args += [f"%{text}%"] * 4
    rows = store.rows(f"SELECT * FROM thesis {'WHERE ' + ' AND '.join(where) if where else ''} "
                      "ORDER BY CASE status WHEN 'ativa' THEN 0 ELSE 1 END, updated_at DESC, id DESC", args)
    today_s = today()
    px = prices_for([r["ticker"] for r in rows], prices_fn) if with_prices else {}
    decs = _decisions_of([r["id"] for r in rows])
    out = []
    for r in rows:
        p = px.get(r["ticker"]) if with_prices else None
        if p is not None:
            _fill_entry(r, p)
        o = _out(r, p, today_s)
        o.pop("body")
        o["rules"] = {"target": rule_state(r["target_rule"], today_s), "inval": rule_state(r["inval_rule"], today_s)}
        o["n_decisions"] = len(decs.get(r["id"], []))
        out.append(o)
    upcoming = sorted(({"thesis_id": o["id"], "ticker": o["ticker"], "title": o["title"], **c}
                       for o in out if o["status"] == "ativa" for c in o["catalysts"]
                       if not c["done"] and c.get("days") is not None and 0 <= c["days"] <= 90),
                      key=lambda c: (c["date"], c["ticker"]))
    counts = {s: 0 for s in STATUSES}
    for r in store.rows("SELECT status, COUNT(*) AS n FROM thesis GROUP BY status"):
        counts[r["status"]] = r["n"]
    return {"theses": out, "count": len(out), "counts": counts, "upcoming_catalysts": upcoming, "today": today_s,
            "statuses": list(STATUSES), "sides": list(SIDES), "note": NOTE}


def h_list(q):
    """List theses with filters: ?status=ativa[,realizada…]&ticker=&side=long|short&q=text&conviction=N&prices=0."""
    return listing(status=q.get("status") or "", ticker=q.get("ticker") or "", side=q.get("side") or "",
                   text=(q.get("q") or "").strip()[:80], min_conv=int(q.get("conviction") or 0) if str(q.get("conviction") or "0").isdigit() else 0,
                   with_prices=q.get("prices") not in ("0", "false"))


def h_card(q, tid):
    """One thesis card: prices, distance to target/invalidation, days to horizon, P&L, linked SALT rules and decisions."""
    return card(tid, with_prices=q.get("prices") not in ("0", "false"))


# ---------------------------------------------------------------- reviews (PBB-07)

REVIEW_FIELDS = ("status", "target", "inval_price", "inval_text", "conviction")  # what a review may change
REVIEW_EXTRA = ("decision_note", "decision_action")  # an optional linked decision (DECI) written on apply
MAX_REVIEW_JSON = 200_000   # characters of each stored JSON part
MAX_REVIEWS_PER_THESIS = 200
REVIEW_ID_RX = re.compile(r"^[0-9a-f]{16}$")
CONFIRM_REQUIRED = "confirmação explícita obrigatória / explicit confirmation required"
AI_LABEL = {"pt": "Interpretação gerada por IA (não determinística) — não é verificação; confira as fontes.",
            "en": "AI-generated interpretation (non-deterministic) — not a verification; check the sources."}
CALC_METHOD = {
    "pt": "Checagens determinísticas, sem IA: último fechamento contra o nível de invalidação e o alvo (pelo lado da "
          "tese), dias até o horizonte e catalisadores vencidos não marcados como feitos. Sem preço o estado é "
          "'unknown' (nunca zero). A condição textual de invalidação não é avaliada aqui: vai para a evidência textual.",
    "en": "Deterministic checks, no AI: last close against the invalidation level and the target (by the thesis "
          "side), days to the horizon and overdue catalysts not marked done. Without a price the state is 'unknown' "
          "(never zero). The textual invalidation condition is not evaluated here: it goes to the textual evidence."}


def _pos(x) -> float | None:
    """A finite positive number, else None (missing stays missing, never 0)."""
    if x is None or isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and v > 0 else None


def build_calculable_invalidation(thesis_row: dict, price_data: dict | None = None, signals: list | None = None,
                                  today_s: str | None = None) -> dict:
    """The deterministic part of a thesis review (no AI): price vs invalidation level and target, horizon expiry,
    overdue catalysts, plus deterministic signals passed in (ARGOS price/evidence signals). thesis_row: a thesis row
    or card; price_data: {last, date, source} (default: the card's own last / last_date / price_source)."""
    th = dict(thesis_row or {})
    side = th.get("side") if th.get("side") in SIDES else "long"
    sign = 1 if side == "long" else -1
    today_s = today_s or today()
    if isinstance(price_data, dict):
        last, last_day, src = _pos(price_data.get("last")), price_data.get("date") or price_data.get("last_date"), \
            price_data.get("source")
    else:
        last, last_day, src = _pos(th.get("last")), th.get("last_date"), th.get("price_source")
    if last is None:
        last_day = src = None
    checks: list[dict] = []

    def chk(cid, status, pt, en, **kw):
        checks.append({"id": cid, "status": status, "detail": {"pt": pt, "en": en}, **kw})

    for cid, level, hit_word, lbl_pt, lbl_en in (("inval_price", _pos(th.get("inval_price")), "triggered", "invalidação",
                                                  "invalidation"),
                                                 ("target", _pos(th.get("target")), "reached", "alvo", "target")):
        if level is None:
            chk(cid, "not_set", f"Sem nível de {lbl_pt}.", f"No {lbl_en} level.", threshold=None, value=None)
            continue
        if last is None:
            chk(cid, "unknown", f"Sem preço: não dá para comparar com o nível de {lbl_pt} {level:g}.",
                f"No price: cannot compare with the {lbl_en} level {level:g}.", threshold=level, value=None)
            continue
        if cid == "inval_price":
            hit = last <= level if sign > 0 else last >= level
        else:
            hit = last >= level if sign > 0 else last <= level
        chk(cid, hit_word if hit else "ok",
            f"Último fechamento {last:g} ({last_day}) {'atingiu' if hit else 'não atingiu'} o nível de {lbl_pt} {level:g}.",
            f"Last close {last:g} ({last_day}) {'hit' if hit else 'did not hit'} the {lbl_en} level {level:g}.",
            threshold=level, value=last, distance=level / last - 1, unit="price", asof=last_day, source=src)
    if th.get("horizon"):
        try:
            days = (date.fromisoformat(str(th["horizon"])[:10]) - date.fromisoformat(today_s)).days
        except ValueError:
            days = None
        if days is None:
            chk("horizon", "unknown", "Horizonte ilegível.", "Unreadable horizon.", threshold=th.get("horizon"), value=None)
        else:
            chk("horizon", "expired" if days < 0 else "ok",
                f"Horizonte {th['horizon']}: {days} dias.", f"Horizon {th['horizon']}: {days} days.",
                threshold=str(th["horizon"])[:10], value=days, unit="days", asof=today_s)
    else:
        chk("horizon", "not_set", "Sem horizonte.", "No horizon.", threshold=None, value=None)
    cats = th.get("catalysts")
    if isinstance(cats, str):
        try:
            cats = json.loads(cats or "[]")
        except ValueError:
            cats = []
    dated = [c for c in cats or [] if isinstance(c, dict) and c.get("date")]
    overdue = [{"date": c["date"], "text": c.get("text")} for c in dated if not c.get("done") and str(c["date"]) < today_s]
    if not dated:
        chk("catalysts", "not_set", "Sem catalisadores com data.", "No dated catalysts.", value=None, overdue=[])
    else:
        chk("catalysts", "overdue" if overdue else "ok",
            f"{len(overdue)} catalisador(es) vencido(s) sem marcar como feito.",
            f"{len(overdue)} overdue catalyst(s) not marked done.", value=len(overdue), unit="count", overdue=overdue,
            asof=today_s)
    sigs = [{k: s.get(k) for k in ("id", "level", "pt", "en")} for s in signals or [] if isinstance(s, dict) and s.get("id")]
    by = {c["id"]: c["status"] for c in checks}
    triggered = [c["id"] for c in checks if c["status"] in ("triggered", "reached", "expired", "overdue")]
    if by["inval_price"] == "triggered":
        verdict = "invalidation_triggered"
    elif by["target"] == "reached":
        verdict = "target_reached"
    elif triggered or any(s.get("level") == "alert" for s in sigs):
        verdict = "attention"
    elif "unknown" in by.values():
        verdict = "unknown"
    else:
        verdict = "intact"
    return {"thesis_id": th.get("id"), "ticker": th.get("ticker"), "side": side, "status": th.get("status"),
            "asof": today_s, "price": {"value": last, "unit": "price", "date": last_day, "source": src},
            "checks": checks, "triggered": triggered, "signals": sigs, "verdict": verdict,
            "textual_condition": th.get("inval_text") or None, "deterministic": True, "method": CALC_METHOD}


def _json_part(x, name: str, kinds: tuple) -> str:
    if not isinstance(x, kinds):
        want = " ou ".join("objeto" if k is dict else "lista" if k is list else "texto" for k in kinds)
        want_en = " or ".join("object" if k is dict else "list" if k is list else "text" for k in kinds)
        raise ValueError(f"{name}: deve ser {want} / {name}: must be {want_en}")
    try:
        s = json.dumps(x, ensure_ascii=False, allow_nan=False, default=str)
    except ValueError:
        raise ValueError(f"{name}: número inválido (NaN/∞) / {name}: invalid number (NaN/∞)") from None
    if len(s) > MAX_REVIEW_JSON:
        raise ValueError(f"{name}: grande demais / {name}: too large")
    return s


def clean_proposed_change(pc, old: dict) -> dict | None:
    """The allowed part of a proposed change, validated against the thesis `old` (None when there is nothing)."""
    if pc is None or pc == {}:
        return None
    if not isinstance(pc, dict):
        raise ValueError("proposed_change deve ser um objeto / proposed_change must be an object")
    unknown = sorted(set(pc) - set(REVIEW_FIELDS) - set(REVIEW_EXTRA))
    if unknown:
        raise ValueError(f"campos não permitidos: {', '.join(unknown)} / fields not allowed: {', '.join(unknown)}")
    out: dict = {}
    if "status" in pc:
        st = str(pc["status"] or "").strip().lower()
        if st not in STATUSES:
            raise ValueError(f"status deve ser {', '.join(STATUSES)} / status must be {', '.join(STATUSES)}")
        out["status"] = st
    fields = {k: pc[k] for k in ("target", "inval_price", "inval_text", "conviction") if k in pc}
    if fields:
        c = clean(fields, old)  # same rules as an edit (levels vs side, conviction 1–5)
        out.update({k: c[k] for k in fields})
    note = str(pc.get("decision_note") or "").replace("\r\n", "\n").strip()
    if note:
        if len(note) > 4000:
            raise ValueError("decision_note longo demais (máx. 4000) / decision_note too long (max 4000)")
        out["decision_note"] = note
        if pc.get("decision_action"):
            from . import decisions
            act = str(pc["decision_action"]).strip().lower()
            act = decisions._ALIASES.get(act, act)
            if act not in decisions.ACTIONS:
                raise ValueError(f"decision_action deve ser uma de {', '.join(decisions.ACTIONS)} / decision_action "
                                 f"must be one of {', '.join(decisions.ACTIONS)}")
            out["decision_action"] = act
    elif pc.get("decision_action"):
        raise ValueError("decision_action sem decision_note / decision_action without decision_note")
    return out or None


def _review_out(row: dict) -> dict:
    def load(s):
        return json.loads(s) if s else None
    pc = load(row["proposed_change"])
    ai_part = load(row["ai_interpretation"])
    return {"id": row["id"], "thesis_id": row["thesis_id"], "created_at": row["created_at"], "status": row["status"],
            "applied_at": row["applied_at"], "calculable_invalidation": load(row["calculable_invalidation"]),
            "textual_evidence": load(row["textual_evidence"]) or [],
            "ai_interpretation": ai_part, "ai_label": AI_LABEL if ai_part is not None else None,
            "proposed_change": pc, "sources": load(row["sources"]) or [],
            "requires_confirmation": row["status"] == "pending" and bool(pc)}


def save_review(thesis_id: int, *, calculable_invalidation: dict, textual_evidence: list,
                ai_interpretation: dict | str | None, proposed_change: dict | None, sources: list) -> dict:
    """Store a `pending` review of thesis `thesis_id` (16-hex id). Never touches the thesis or decision tables."""
    old = _get(thesis_id)
    conn = _db()
    if store.one("SELECT COUNT(*) AS n FROM thesis_review WHERE thesis_id=?", (old["id"],))["n"] >= MAX_REVIEWS_PER_THESIS:
        raise ValueError(f"até {MAX_REVIEWS_PER_THESIS} revisões por tese / at most {MAX_REVIEWS_PER_THESIS} reviews per thesis")
    calc = _json_part(calculable_invalidation, "calculable_invalidation", (dict,))
    text = _json_part(textual_evidence, "textual_evidence", (list,))
    ai_s = None if ai_interpretation in (None, "", {}) else _json_part(ai_interpretation, "ai_interpretation", (dict, str))
    pc = clean_proposed_change(proposed_change, old)
    pc_s = json.dumps(pc, ensure_ascii=False) if pc else None
    srcs = _json_part(sources, "sources", (list,))
    rid = os.urandom(8).hex()
    with conn:
        conn.execute("INSERT INTO thesis_review(id, thesis_id, created_at, calculable_invalidation, textual_evidence, "
                     "ai_interpretation, proposed_change, sources, status) VALUES (?,?,?,?,?,?,?,?,'pending')",
                     (rid, old["id"], now_iso(), calc, text, ai_s, pc_s, srcs))
    return {"ok": True, "review": _review_out(store.one("SELECT * FROM thesis_review WHERE id=?", (rid,)))}


def list_reviews(thesis_id: int) -> list[dict]:
    """The reviews of a thesis, newest first."""
    old = _get(thesis_id)
    _db()
    return [_review_out(r) for r in store.rows("SELECT * FROM thesis_review WHERE thesis_id=? ORDER BY created_at DESC, "
                                               "rowid DESC", (old["id"],))]


def apply_review(thesis_id: int, review_id: str, *, confirm: bool = False, prices_fn=None) -> dict:
    """Apply a pending review's proposed change — only with confirm=True (the user's explicit confirmation).

    In one transaction: marks the review `applied` (only if still pending: no double apply), updates the allowed
    thesis fields (re-validated against the thesis as it is now), changes the status like op status (exit price
    frozen on close) and, with a decision_note, adds a DECI decision linked to the thesis. SALT rules follow after
    the commit (their warnings are returned)."""
    if confirm is not True:
        raise ValueError(CONFIRM_REQUIRED)
    rid = str(review_id or "").strip().lower()
    if not REVIEW_ID_RX.match(rid):
        raise ValueError("id de revisão inválido / invalid review id")
    old = _get(thesis_id)
    conn = _db()
    row = store.one("SELECT * FROM thesis_review WHERE id=? AND thesis_id=?", (rid, old["id"]))
    if not row:
        raise LookupError(f"revisão {rid} não existe / review {rid} not found")
    if row["status"] != "pending":
        raise ValueError("revisão já aplicada / review already applied")
    pc = clean_proposed_change(json.loads(row["proposed_change"] or "null"), old)
    if not pc:
        raise ValueError("revisão sem mudança proposta / review has no proposed change")
    from . import decisions
    decisions._db()
    now = now_iso()
    fields = {k: pc[k] for k in ("target", "inval_price", "inval_text", "conviction") if k in pc}
    st = pc.get("status")
    status_sets = None
    if st and st != old["status"]:
        if st == "ativa":
            status_sets = ("ativa", None, None, None)
        else:
            keep = old["status"] != "ativa" and old["exit_price"]  # closed → closed: keep the first exit price
            ex = ex_day = None
            if not keep:
                try:
                    p = price_path(old["ticker"], prices_fn)
                    ex, ex_day = p["last"], p["date"]
                except Exception:
                    pass
            status_sets = (st, old["closed_at"] or now, old["exit_price"] if keep else ex,
                           old["exit_date"] if keep else ex_day)
    dc = None
    if pc.get("decision_note"):
        dc = decisions.clean({"ticker": old["ticker"], "action": pc.get("decision_action") or "manter",
                              "reason": pc["decision_note"], "thesis_id": old["id"]})
        dprice, dbasis = decisions._price_basis(dc)
    dec_id = None
    with conn:
        cur = conn.execute("UPDATE thesis_review SET status='applied', applied_at=? WHERE id=? AND thesis_id=? "
                           "AND status='pending'", (now, rid, old["id"]))
        if cur.rowcount != 1:
            raise ValueError("revisão já aplicada / review already applied")
        if fields:
            sets = ", ".join(f"{k}=?" for k in fields)
            conn.execute(f"UPDATE thesis SET {sets}, updated_at=? WHERE id=?", (*fields.values(), now, old["id"]))
        if status_sets:
            conn.execute("UPDATE thesis SET status=?, closed_at=?, exit_price=?, exit_date=?, updated_at=? WHERE id=?",
                         (*status_sets, now, old["id"]))
        if dc:
            cur = conn.execute(
                "INSERT INTO decision(day, ticker, action, size, size_unit, price, price_basis, reason, plan, plan_exit, plan_stop, "
                "review_date, thesis_id, ledger_ids, confidence, emotions, tags, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (dc["day"], dc["ticker"], dc["action"], dc["size"], dc["size_unit"], dprice, dbasis, dc["reason"], dc["plan"],
                 dc["plan_exit"], dc["plan_stop"], dc["review_date"], dc["thesis_id"], json.dumps(dc["ledger_ids"]),
                 dc["confidence"], json.dumps(dc["emotions"], ensure_ascii=False), json.dumps(dc["tags"], ensure_ascii=False),
                 now, now))
            dec_id = cur.lastrowid
    th = _get(old["id"])
    warnings = _sync_rules(th)
    return {"ok": True, "review": _review_out(store.one("SELECT * FROM thesis_review WHERE id=?", (rid,))),
            "thesis": card(th["id"], prices_fn, with_prices=False), "decision_id": dec_id,
            "applied_fields": sorted(fields) + (["status"] if status_sets else []), "warnings": warnings}


def h_reviews(q, tid):
    """The stored reviews of a thesis (calculable invalidation, textual evidence, AI interpretation kept apart; pending
    or applied)."""
    return {"items": list_reviews(int(tid))}


def h_review_save(body, tid):
    """POST /api/tese/<id>/review {textual_evidence, ai_interpretation, proposed_change, sources}: store a pending
    review. The calculable invalidation is ALWAYS recomputed here from the thesis card (a posted one is ignored), so
    the deterministic part never comes from the model. Nothing in the thesis changes."""
    if not isinstance(body, dict):
        raise ValueError("corpo deve ser um objeto JSON / body must be a JSON object")
    c = card(int(tid))
    return save_review(int(tid), calculable_invalidation=build_calculable_invalidation(c),
                       textual_evidence=body.get("textual_evidence") or [], ai_interpretation=body.get("ai_interpretation"),
                       proposed_change=body.get("proposed_change"), sources=body.get("sources") or [])


def h_review_apply(body, tid, rid):
    """POST /api/tese/<id>/review/<rev_id>/apply {confirm: true}: apply the review's proposed change. Only the JSON
    literal true confirms (a string "false" does not)."""
    return apply_review(int(tid), rid, confirm=isinstance(body, dict) and body.get("confirm") is True)


ROUTES_GET = [(r"^/api/tese$", h_list), (r"^/api/tese/(\d+)$", h_card), (r"^/api/tese/(\d+)/reviews$", h_reviews)]
ROUTES_POST = [(r"^/api/tese$", lambda body: op(body)), (r"^/api/tese/(\d+)/review$", h_review_save),
               (r"^/api/tese/(\d+)/review/([0-9a-f]+)/apply$", h_review_apply)]  # 16-hex checked in apply_review
