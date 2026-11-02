"""DECI: decision journal — what was decided, why, with which plan, and later how it turned out.

A decision has a date, a ticker, an action (compra, venda, aumentar, reduzir, manter, nao_fazer), an optional size
(shares, % of the portfolio or R$), the reason, a plan (exit/target price, stop price, review date, free text), an
optional linked thesis (TESE id) and ledger transactions (LEDGER ids, picked from ledger.entries()), a confidence from
1 to 5, emotions and tags. The "revisão" adds an outcome (bom / ruim / neutro), what went right and wrong, and a grade
1–5; the price move at review time is frozen with it.

Price at the decision: the price typed in, else the price of the first linked BUY/SELL ledger transaction, else the
close of the bar on/before the decision day (same bars as SALT/W: app.h_prices). Price move since the decision =
last close / that price − 1 (price only); "total" also counts proceeds through the dividend-adjusted closes. The
signed move takes the action's direction: compra, aumentar and manter expect a rise (+1); venda, reduzir and
nao_fazer expect the price not to rise (−1), so a sale before a fall counts as a positive outcome.

Stats (over the filtered decisions): hit rate by review (bom ÷ (bom + ruim), neutro left out), price hit rate (signed
move > 0, over decisions with a price), average signed move — the frozen move for reviewed decisions, the current one
otherwise —, average grade; by action, by tag/emotion and by confidence; and the decisions due for review (review date
reached and not reviewed yet).

Storage: decision table in the worker's SQLite store. Routes: GET /api/deci (list + stats), GET /api/deci/<id>,
GET /api/deci/stats, GET /api/deci/ledger (transactions to link), POST /api/deci {op: create|update|review|delete}.
"""

import json
import math
import re
from datetime import date, timedelta

from . import store, thesis
from .net import now_iso

ACTIONS = ("compra", "venda", "aumentar", "reduzir", "manter", "nao_fazer")
DIRECTION = {"compra": 1, "aumentar": 1, "manter": 1, "venda": -1, "reduzir": -1, "nao_fazer": -1}
OUTCOMES = ("bom", "ruim", "neutro")
UNITS = ("qty", "pct", "brl")
EMOTIONS = ("calma", "confiança", "medo", "ganância", "fomo", "ansiedade", "euforia", "arrependimento", "impaciência",
            "tédio", "dúvida")
FIELDS = ("day", "ticker", "action", "size", "size_unit", "price", "reason", "plan", "plan_exit", "plan_stop",
          "review_date", "thesis_id", "ledger_ids", "confidence", "emotions", "tags")
MAX_DECISIONS = 5000
NOTE = ("Preço na decisão: o informado, senão o da transação do LEDGER ligada, senão o fechamento do pregão do dia "
        "(mesmas barras do SALT/W, não é tempo real). Movimento com sinal: compra/aumentar/manter esperam alta; "
        "venda/reduzir/não fazer esperam que o preço não suba. Taxa de acerto (revisão) = bom ÷ (bom + ruim); "
        "acerto por preço = movimento com sinal > 0. Revisões congelam o movimento do dia da revisão.")

_ready: set[int] = set()
_ALIASES = {"não fazer": "nao_fazer", "nao fazer": "nao_fazer", "não_fazer": "nao_fazer", "buy": "compra",
            "sell": "venda", "add": "aumentar", "trim": "reduzir", "hold": "manter", "pass": "nao_fazer"}


def _db():
    conn = store.db()
    if id(conn) not in _ready:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS decision (
          id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, ticker TEXT NOT NULL, action TEXT NOT NULL,
          size REAL, size_unit TEXT, price REAL, price_basis TEXT, reason TEXT NOT NULL, plan TEXT, plan_exit REAL,
          plan_stop REAL, review_date TEXT, thesis_id INTEGER, ledger_ids TEXT, confidence INTEGER, emotions TEXT,
          tags TEXT, review_outcome TEXT, review_right TEXT, review_wrong TEXT, review_grade INTEGER,
          review_price REAL, review_move REAL, review_move_tr REAL, reviewed_at TEXT,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS ix_decision_ticker ON decision(ticker);
        CREATE INDEX IF NOT EXISTS ix_decision_thesis ON decision(thesis_id);
        """)
        _ready.add(id(conn))
    return conn


# ---------------------------------------------------------------- validation

def _labels(x, name: str, cap: int = 12) -> list[str]:
    if x is None or x == "":
        return []
    items = re.split(r"[,;\n]+", x) if isinstance(x, str) else x
    if not isinstance(items, list):
        raise ValueError(f"{name}: lista / list")
    out = []
    for it in items:
        s = re.sub(r"\s+", " ", str(it)).strip().lstrip("#").lower()[:30]
        if s and s not in out:
            out.append(s)
    if len(out) > cap:
        raise ValueError(f"{name}: até {cap} / at most {cap}")
    return out


def _int15(x, name: str) -> int | None:
    if x in (None, ""):
        return None
    try:
        v = int(x)
    except (TypeError, ValueError):
        raise ValueError(f"{name}: 1–5") from None
    if not 1 <= v <= 5:
        raise ValueError(f"{name}: 1–5")
    return v


def _ledger_ids(x, ticker: str) -> list[int]:
    if x in (None, ""):
        return []
    if not isinstance(x, list):
        raise ValueError("ledger_ids: lista de ids / list of ids")
    ids = []
    for i in x:
        if isinstance(i, bool) or not (isinstance(i, int) or (isinstance(i, str) and i.isdigit())):
            raise ValueError("ledger_ids: ids inteiros / integer ids")
        if int(i) not in ids:
            ids.append(int(i))
    if len(ids) > 50:
        raise ValueError("até 50 transações / at most 50 transactions")
    for i in ids:
        row = store.one("SELECT id, kind, ticker FROM ledger_txn WHERE id=?", (i,))
        if not row:
            raise ValueError(f"transação {i} não existe no LEDGER / ledger entry {i} not found")
        if row["kind"] == "REVERSAL":
            raise ValueError(f"transação {i} é um estorno / entry {i} is a reversal")
        if row["ticker"] and row["ticker"].upper() != ticker:
            raise ValueError(f"transação {i} é de {row['ticker']}, não {ticker} / entry {i} is for {row['ticker']}")
    return ids


def clean(body, old: dict | None = None) -> dict:
    """Validated decision fields (merged over `old` for updates). Raises ValueError with a bilingual message."""
    if not isinstance(body, dict):
        raise ValueError("decisão deve ser um objeto / decision must be an object")
    base = {k: (old or {}).get(k) for k in FIELDS}
    if old:
        for k in ("ledger_ids", "emotions", "tags"):
            base[k] = json.loads(old.get(k) or "[]")
        if old.get("price_basis") != "manual":
            base["price"] = None  # a derived (ledger) price is re-derived, never kept as if typed in
    m = {**base, **{k: body[k] for k in FIELDS if k in body}}
    ticker = str(m.get("ticker") or "").strip().upper()
    if not thesis.TICKER_RX.match(ticker):
        raise ValueError("ticker inválido / invalid ticker")
    action = str(m.get("action") or "").strip().lower()
    action = _ALIASES.get(action, action)
    if action not in ACTIONS:
        raise ValueError(f"ação deve ser uma de {', '.join(ACTIONS)} / action must be one of {', '.join(ACTIONS)}")
    day = thesis._day(m.get("day"), "data / date") or thesis.today()
    if day > (date.fromisoformat(thesis.today()) + timedelta(days=1)).isoformat():
        raise ValueError("data no futuro / date in the future")
    size = m.get("size")
    if size in (None, ""):
        size = None
    else:
        try:
            size = float(str(size).replace(",", ".")) if isinstance(size, str) else float(size)
        except (TypeError, ValueError):
            raise ValueError("tamanho: número / size: a number") from None
        if not math.isfinite(size) or size < 0 or size > 1e12:
            raise ValueError("tamanho ≥ 0 / size ≥ 0")
    unit = str(m.get("size_unit") or "qty").strip().lower()
    if unit not in UNITS:
        raise ValueError("unidade: qty, pct ou brl / unit: qty, pct or brl")
    reason = str(m.get("reason") or "").replace("\r\n", "\n").strip()
    if not reason:
        raise ValueError("informe o motivo / reason is required")
    if len(reason) > 4000:
        raise ValueError("motivo longo demais (máx. 4000) / reason too long (max 4000)")
    plan = str(m.get("plan") or "").replace("\r\n", "\n").strip()[:2000] or None
    tid = m.get("thesis_id")
    if tid in (None, "", 0, "0"):
        tid = None
    else:
        try:
            tid = int(tid)
        except (TypeError, ValueError):
            raise ValueError("tese: id inválido / thesis: invalid id") from None
        if not thesis.exists(tid):
            raise ValueError(f"tese {tid} não existe / thesis {tid} not found")
    return {"day": day, "ticker": ticker, "action": action, "size": size, "size_unit": unit,
            "price": thesis._num(m.get("price"), "preço / price"), "reason": reason, "plan": plan,
            "plan_exit": thesis._num(m.get("plan_exit"), "saída / exit"), "plan_stop": thesis._num(m.get("plan_stop"), "stop"),
            "review_date": thesis._day(m.get("review_date"), "revisão / review"), "thesis_id": tid,
            "ledger_ids": _ledger_ids(m.get("ledger_ids"), ticker), "confidence": _int15(m.get("confidence"), "confiança / confidence"),
            "emotions": _labels(m.get("emotions"), "emoções / emotions"), "tags": _labels(m.get("tags"), "tags")}


def clean_review(r) -> dict | None:
    if r is None:
        return None
    if not isinstance(r, dict):
        raise ValueError("revisão deve ser um objeto / review must be an object")
    outcome = str(r.get("outcome") or "").strip().lower()
    if outcome not in OUTCOMES:
        raise ValueError("resultado: bom, ruim ou neutro / outcome: bom, ruim or neutro")
    return {"outcome": outcome, "right": str(r.get("right") or "").strip()[:4000] or None,
            "wrong": str(r.get("wrong") or "").strip()[:4000] or None, "grade": _int15(r.get("grade"), "nota / grade")}


def _get(did) -> dict:
    try:
        did = int(did)
    except (TypeError, ValueError):
        raise ValueError("id inválido / invalid id") from None
    _db()
    row = store.one("SELECT * FROM decision WHERE id=?", (did,))
    if not row:
        raise LookupError(f"decisão {did} não existe / decision {did} not found")
    return row


def _ledger_price(ids: list[int]) -> tuple[float, str] | None:
    for i in ids:
        row = store.one("SELECT kind, price, trade_date FROM ledger_txn WHERE id=?", (i,))
        if row and row["kind"] in ("BUY", "SELL") and row["price"]:
            return float(row["price"]), f"ledger #{i}"
    return None


def _price_basis(c: dict) -> tuple[float | None, str | None]:
    """(price, basis) at save time: typed → 'manual'; else the first BUY/SELL ledger price; else None ('bar' later)."""
    if c["price"]:
        return c["price"], "manual"
    lp = _ledger_price(c["ledger_ids"])
    if lp:
        return lp
    return None, None


# ---------------------------------------------------------------- CRUD

def op(body, prices_fn=None) -> dict:
    """POST /api/deci: {op: create|update|review|delete, id?, decision?, review?}."""
    if not isinstance(body, dict):
        raise ValueError("corpo deve ser um objeto JSON / body must be a JSON object")
    kind = str(body.get("op") or ("update" if body.get("id") else "create")).lower()
    conn = _db()
    now = now_iso()
    if kind == "create":
        if store.one("SELECT COUNT(*) AS n FROM decision")["n"] >= MAX_DECISIONS:
            raise ValueError(f"limite de {MAX_DECISIONS} decisões / at most {MAX_DECISIONS} decisions")
        c = clean(body.get("decision") or {})
        price, basis = _price_basis(c)
        with conn:
            cur = conn.execute(
                "INSERT INTO decision(day, ticker, action, size, size_unit, price, price_basis, reason, plan, plan_exit, plan_stop, "
                "review_date, thesis_id, ledger_ids, confidence, emotions, tags, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (c["day"], c["ticker"], c["action"], c["size"], c["size_unit"], price, basis, c["reason"], c["plan"],
                 c["plan_exit"], c["plan_stop"], c["review_date"], c["thesis_id"], json.dumps(c["ledger_ids"]),
                 c["confidence"], json.dumps(c["emotions"], ensure_ascii=False), json.dumps(c["tags"], ensure_ascii=False), now, now))
        return {"ok": True, "decision": detail(cur.lastrowid, prices_fn)}
    old = _get(body.get("id"))
    if kind == "delete":
        with conn:
            conn.execute("DELETE FROM decision WHERE id=?", (old["id"],))
        return {"ok": True, "deleted": old["id"]}
    if kind == "review":
        r = clean_review(body.get("review"))
        if r is None:
            with conn:
                conn.execute("UPDATE decision SET review_outcome=NULL, review_right=NULL, review_wrong=NULL, review_grade=NULL, "
                             "review_price=NULL, review_move=NULL, review_move_tr=NULL, reviewed_at=NULL, updated_at=? WHERE id=?",
                             (now, old["id"]))
            return {"ok": True, "decision": detail(old["id"], prices_fn)}
        rp = rm = rtr = None
        try:
            p = thesis.price_path(old["ticker"], prices_fn)
            base, day = _entry(old, p)
            m = thesis.moves(p, base, day, DIRECTION[old["action"]])
            rp, rm, rtr = p["last"], m["move"], m["move_tr"]
        except Exception:
            pass  # reviewed without a price: the outcome and grade still count
        keep = old["reviewed_at"] and not body.get("refreeze")  # editing the text keeps the first frozen move
        with conn:
            conn.execute("UPDATE decision SET review_outcome=?, review_right=?, review_wrong=?, review_grade=?, review_price=?, "
                         "review_move=?, review_move_tr=?, reviewed_at=?, updated_at=? WHERE id=?",
                         (r["outcome"], r["right"], r["wrong"], r["grade"],
                          old["review_price"] if keep else rp, old["review_move"] if keep else rm,
                          old["review_move_tr"] if keep else rtr, old["reviewed_at"] if keep else now, now, old["id"]))
        return {"ok": True, "decision": detail(old["id"], prices_fn)}
    if kind != "update":
        raise ValueError("op deve ser create, update, review ou delete / op must be create, update, review or delete")
    c = clean(body.get("decision") or {}, old)
    price, basis = _price_basis(c)
    with conn:
        conn.execute("UPDATE decision SET day=?, ticker=?, action=?, size=?, size_unit=?, price=?, price_basis=?, reason=?, plan=?, "
                     "plan_exit=?, plan_stop=?, review_date=?, thesis_id=?, ledger_ids=?, confidence=?, emotions=?, tags=?, updated_at=? "
                     "WHERE id=?",
                     (c["day"], c["ticker"], c["action"], c["size"], c["size_unit"], price, basis, c["reason"], c["plan"],
                      c["plan_exit"], c["plan_stop"], c["review_date"], c["thesis_id"], json.dumps(c["ledger_ids"]),
                      c["confidence"], json.dumps(c["emotions"], ensure_ascii=False), json.dumps(c["tags"], ensure_ascii=False),
                      now, old["id"]))
    return {"ok": True, "decision": detail(old["id"], prices_fn)}


# ---------------------------------------------------------------- read side

def _entry(d: dict, p: dict | None) -> tuple[float | None, str]:
    """Reference price and its day: the stored one (manual / ledger), else the close of the bar on/before the day."""
    if d["price"]:
        return d["price"], d["day"]
    if p and "error" not in p:
        b = thesis.bar_on(p, d["day"])
        if b:
            return b[1], b[0]
    return None, d["day"]


def _out(d: dict, p: dict | None, today_s: str) -> dict:
    o = {k: d[k] for k in ("id", "day", "ticker", "action", "size", "size_unit", "reason", "plan", "plan_exit", "plan_stop",
                           "review_date", "thesis_id", "confidence", "created_at", "updated_at")}
    for k in ("ledger_ids", "emotions", "tags"):
        o[k] = json.loads(d[k] or "[]")
    o["direction"] = DIRECTION[d["action"]]
    o["review"] = None if not d["reviewed_at"] else {
        "outcome": d["review_outcome"], "right": d["review_right"], "wrong": d["review_wrong"], "grade": d["review_grade"],
        "price": d["review_price"], "move": d["review_move"], "move_tr": d["review_move_tr"], "at": d["reviewed_at"]}
    o["due"] = bool(d["review_date"] and d["review_date"] <= today_s and not d["reviewed_at"])
    o["days_since"] = (date.fromisoformat(today_s) - date.fromisoformat(d["day"])).days
    entry, eday = _entry(d, p)
    o.update(price=entry, price_day=eday, price_basis=d["price_basis"] or ("fechamento / close" if entry else None),
             last=None, last_date=None, price_source=None, price_error=None, move=None, move_tr=None, signed=None)
    if p is not None and "error" in p:
        o["price_error"] = p["error"]
    elif p is not None:
        m = thesis.moves(p, entry, eday, 1)
        o.update(last=p["last"], last_date=p["date"], price_source=p["source"], move=m["move"], move_tr=m["move_tr"],
                 signed=None if m["move"] is None else DIRECTION[d["action"]] * m["move"])
        if d["plan_stop"] and entry:
            o["stop_hit"] = (p["last"] <= d["plan_stop"]) if o["direction"] > 0 else (p["last"] >= d["plan_stop"])
        if d["plan_exit"] and entry:
            o["exit_hit"] = (p["last"] >= d["plan_exit"]) if o["direction"] > 0 else (p["last"] <= d["plan_exit"])
    # outcome move for the stats: frozen at review, else the current signed move
    o["outcome_move"] = o["review"]["move"] if o["review"] and o["review"]["move"] is not None else o["signed"]
    return o


def _theses(ids) -> dict[int, dict]:
    ids = sorted({i for i in ids if i})
    if not ids:
        return {}
    thesis._db()
    return {r["id"]: r for r in store.rows(f"SELECT id, ticker, title, side, status FROM thesis WHERE id IN ({','.join('?' * len(ids))})", ids)}


def detail(did, prices_fn=None, with_prices: bool = True) -> dict:
    """GET /api/deci/<id>: one decision with its price move, linked thesis and ledger transactions."""
    d = _get(did)
    p = thesis.prices_for([d["ticker"]], prices_fn)[d["ticker"]] if with_prices else None
    o = _out(d, p, thesis.today())
    o["thesis"] = _theses([d["thesis_id"]]).get(d["thesis_id"])
    ids = o["ledger_ids"]
    o["ledger"] = store.rows(f"SELECT * FROM ledger_txn WHERE id IN ({','.join('?' * len(ids))}) ORDER BY trade_date, id", ids) if ids else []
    return o


def _median(xs: list[float]) -> float | None:
    s = sorted(xs)
    n = len(s)
    return None if not n else (s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2)


def _group(items: list[dict]) -> dict:
    rev = [o for o in items if o["review"]]
    good = sum(1 for o in rev if o["review"]["outcome"] == "bom")
    bad = sum(1 for o in rev if o["review"]["outcome"] == "ruim")
    mv = [o["outcome_move"] for o in items if o["outcome_move"] is not None]
    grades = [o["review"]["grade"] for o in rev if o["review"]["grade"]]
    conf = [o["confidence"] for o in items if o["confidence"]]
    return {"n": len(items), "reviewed": len(rev), "good": good, "bad": bad,
            "hit_rate": good / (good + bad) if good + bad else None,
            "price_n": len(mv), "price_hit_rate": sum(1 for x in mv if x > 0) / len(mv) if mv else None,
            "avg_move": sum(mv) / len(mv) if mv else None,
            "median_move": _median(mv),
            "avg_grade": sum(grades) / len(grades) if grades else None,
            "avg_confidence": sum(conf) / len(conf) if conf else None,
            "due": sum(1 for o in items if o["due"])}


def stats(items: list[dict]) -> dict:
    by_action = {a: _group([o for o in items if o["action"] == a]) for a in ACTIONS}
    labels: dict[tuple[str, str], list[dict]] = {}
    for o in items:
        for t in o["tags"]:
            labels.setdefault(("tag", t), []).append(o)
        for e in o["emotions"]:
            labels.setdefault(("emoção", e), []).append(o)
    by_tag = sorted(({"kind": k, "label": lab, **_group(v)} for (k, lab), v in labels.items()),
                    key=lambda g: (-g["n"], g["kind"], g["label"]))[:60]
    by_conf = [{"confidence": c, **_group([o for o in items if o["confidence"] == c])} for c in range(1, 6)]
    due = sorted((o for o in items if o["due"]), key=lambda o: (o["review_date"], o["id"]))
    return {"overall": _group(items), "by_action": [{"action": a, **g} for a, g in by_action.items() if g["n"]],
            "by_tag": by_tag, "by_confidence": [g for g in by_conf if g["n"]],
            "due": [{"id": o["id"], "day": o["day"], "ticker": o["ticker"], "action": o["action"], "review_date": o["review_date"]} for o in due]}


def listing(ticker: str = "", action: str = "", thesis_id: int = 0, tag: str = "", only: str = "", text: str = "",
            with_prices: bool = True, prices_fn=None) -> dict:
    _db()
    where, args = [], []
    if ticker:
        where.append("ticker=?")
        args.append(ticker.upper())
    if action:
        a = _ALIASES.get(action.lower(), action.lower())
        if a not in ACTIONS:
            raise ValueError(f"action ∈ {', '.join(ACTIONS)}")
        where.append("action=?")
        args.append(a)
    if thesis_id:
        where.append("thesis_id=?")
        args.append(int(thesis_id))
    if text:
        where.append("(reason LIKE ? OR plan LIKE ? OR review_right LIKE ? OR review_wrong LIKE ? OR ticker LIKE ?)")
        args += [f"%{text}%"] * 5
    rows = store.rows(f"SELECT * FROM decision {'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY day DESC, id DESC", args)
    if tag:
        tg = tag.strip().lstrip("#").lower()
        rows = [r for r in rows if tg in json.loads(r["tags"] or "[]") or tg in json.loads(r["emotions"] or "[]")]
    today_s = thesis.today()
    px = thesis.prices_for([r["ticker"] for r in rows], prices_fn) if with_prices else {}
    items = [_out(r, px.get(r["ticker"]) if with_prices else None, today_s) for r in rows]
    if only == "due":
        items = [o for o in items if o["due"]]
    elif only == "reviewed":
        items = [o for o in items if o["review"]]
    elif only == "open":
        items = [o for o in items if not o["review"]]
    elif only:
        raise ValueError("only ∈ due, reviewed, open")
    th = _theses(o["thesis_id"] for o in items)
    for o in items:
        t = th.get(o["thesis_id"])
        o["thesis_title"] = t["title"] if t else None
    tags = sorted({t for r in store.rows("SELECT tags FROM decision") for t in json.loads(r["tags"] or "[]")})
    return {"decisions": items, "count": len(items), "stats": stats(items), "today": today_s, "actions": list(ACTIONS),
            "directions": DIRECTION, "outcomes": list(OUTCOMES), "units": list(UNITS), "emotions": list(EMOTIONS),
            "tags": tags, "note": NOTE}


def ledger_pick(ticker: str = "", limit: int = 200) -> dict:
    """Active ledger transactions (not reversed, not reversals), newest first, to link to a decision."""
    from . import ledger
    all_ = ledger.entries()
    reversed_ids = {e["reverses_id"] for e in all_ if e["reverses_id"]}
    rows = [e for e in all_ if e["kind"] != "REVERSAL" and e["id"] not in reversed_ids
            and (not ticker or (e["ticker"] or "").upper() == ticker.upper())]
    rows.sort(key=lambda e: (e["trade_date"], e["id"]), reverse=True)
    return {"entries": rows[:max(1, min(limit, 1000))], "count": len(rows)}


def _q(q, k):
    return (q.get(k) or "").strip()


def h_list(q):
    """Decisions with price moves and stats: ?ticker=&action=&thesis=<id>&tag=&only=due|reviewed|open&q=text&prices=0."""
    th = _q(q, "thesis")
    return listing(ticker=_q(q, "ticker"), action=_q(q, "action"), thesis_id=int(th) if th.isdigit() else 0,
                   tag=_q(q, "tag"), only=_q(q, "only"), text=_q(q, "q")[:80], with_prices=q.get("prices") not in ("0", "false"))


def h_stats(q):
    """Hit rate by review and by price, average outcome and grade — overall, by action, tag/emotion and confidence;
    decisions due for review. Same filters as /api/deci (?ticker=&action=&thesis=&tag=)."""
    d = h_list(q)
    return {"stats": d["stats"], "count": d["count"], "today": d["today"], "note": d["note"]}


def h_detail(q, did):
    """One decision: price at the decision and now, signed move, linked thesis and ledger transactions."""
    return detail(did, with_prices=q.get("prices") not in ("0", "false"))


def h_ledger(q):
    """Ledger transactions that can be linked to a decision: ?ticker=&limit=200."""
    lim = _q(q, "limit")
    return ledger_pick(_q(q, "ticker"), int(lim) if lim.isdigit() else 200)


ROUTES_GET = [(r"^/api/deci$", h_list), (r"^/api/deci/stats$", h_stats), (r"^/api/deci/ledger$", h_ledger),
              (r"^/api/deci/(\d+)$", h_detail)]
ROUTES_POST = [(r"^/api/deci$", lambda body: op(body))]
