"""SALT: user-defined price and news alerts, evaluated by a background poller every 60 s.

Rule kinds (one ticker each, except news):
  above / below  — the last price crosses a level. A cross needs a reference on the other side: the price
                   seen at the previous check, or — on the first check — the previous close when the last
                   bar is from today. Creating "above 40" while the stock already trades at 42 fires only
                   after it dips under 40 and comes back.
  move           — the day's % change (last vs previous close) reaches X (dir any/up/down); today's bar only.
  high52 / low52 — dir "within": the last close is within X% of the 52-week high (low); X = 0 means at a new
                   high (low). dir "beyond": X% or more below the high (above the low). Highs and lows are of
                   daily closes over the bars the worker has; with less than ~300 days of history (brapi free
                   plan: 3 months) brapi's own 52-week high/low is used for B3 tickers.
  volume         — today's volume is at least X times the average of the previous 20 sessions.
  tech           — technical conditions (techscreen.py: crosses, new highs/lows, RSI exits, abnormal volume, gaps; the
                   condition text, canonical, is kept in `words`); fires when they hold on today's bar and the event
                   happened on it (a state such as ABOVE fires on every session it holds). TSCR creates these rules.
  news           — a new item of the Brazil news feed (newsfeed.py, off-topic items excluded) or of the international
                   and research feeds (bi_item: newspages.py / bi_feed.py; an item older than 3 days never fires) whose
                   title or lead contains one of the keywords (accent/case-insensitive, whole words) and/or is tagged
                   with the ticker. Only items collected after the rule was created count.
  docs           — a new SEC (EDGAR full text) or CVM document that matches the words and/or the filer (docsearch.salt_hits,
                   one round per rule every 15 min; the first round only records what is already there).

Prices come from app.h_prices (the same bars as the W monitor rows; for B3 the 15-minute brapi quote is refreshed
first), so latency is the provider's: brapi quotes are cached 15 min, US quotes come from Finnhub/Tiingo, COTAHIST
is end-of-day. Not real time. To spare the brapi quota, price rules are only fetched during rough trading hours
(B3 09:30–18:30 BRT and US 13:00–21:30 UTC on weekdays, crypto always); "check now" fetches regardless.

A rule triggers at most once per Brazil calendar day (UTC−3). "Re-arm" lets it trigger again the same day.
Triggers are logged with an ack flag; the status bar shows the unacknowledged count.
"""

import json
import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from . import config, store
from .net import now_iso

BRT = timezone(timedelta(hours=-3))  # Brazil has no DST since 2019
POLL_SECONDS = 60
MAX_RULES = 200
RETENTION_DAYS = 120
NEWS_MAX_AGE_DAYS = 3
KINDS = ("above", "below", "move", "high52", "low52", "volume", "news", "tech", "docs")
PRICE_KINDS = set(KINDS) - {"news", "docs"}
DIRS = {"move": ("any", "up", "down"), "high52": ("within", "beyond"), "low52": ("within", "beyond")}
RANGES = {"above": (0.0, 1e9, False), "below": (0.0, 1e9, False), "move": (0.0, 100.0, False),
          "high52": (0.0, 95.0, True), "low52": (0.0, 1000.0, True), "volume": (1.0, 100.0, False)}
TICKER_RX = re.compile(r"^[A-Z0-9][A-Z0-9.\-^]{0,24}$")
FIELDS = ("kind", "ticker", "value", "dir", "words", "note", "enabled")
NOTE = ("Preços: os mesmos do W (brapi com cache de 15 min, EUA via Finnhub/Tiingo, COTAHIST no fim do dia) — não é tempo real; "
        "consultados só no horário de pregão (B3 09h30–18h30, EUA ~10h–18h30 de Brasília, cripto sempre). "
        "Notícias: feed Brasil (NEWS) e feeds internacionais e de pesquisa (TOP, BI); documentos: SEC EDGAR e CVM, a cada 15 min. Cada regra dispara no máximo 1× por dia (horário de Brasília), salvo se rearmada.")

_lock = threading.Lock()
_ready: set[int] = set()
_state = {"poller": False, "last_run": None, "last_error": None, "last_result": None}


def _db():
    conn = store.db()
    if id(conn) not in _ready:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS salt_rule (
          id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, ticker TEXT, value REAL, dir TEXT, words TEXT, note TEXT,
          enabled INTEGER NOT NULL DEFAULT 1, rearm INTEGER NOT NULL DEFAULT 0, fired_day TEXT, last_value REAL,
          last_seen TEXT, last_checked_at TEXT, last_error TEXT, cursor TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS salt_trigger (
          id INTEGER PRIMARY KEY AUTOINCREMENT, rule_id INTEGER NOT NULL, day TEXT NOT NULL, at TEXT NOT NULL, ticker TEXT,
          kind TEXT NOT NULL, message TEXT NOT NULL, value REAL, detail TEXT, link TEXT, acked INTEGER NOT NULL DEFAULT 0);
        CREATE INDEX IF NOT EXISTS ix_salt_trigger_day ON salt_trigger(day);
        """)
        _ready.add(id(conn))
    return conn


def today_brt(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).astimezone(BRT).date().isoformat()


# ---------------------------------------------------------------- rules: validation and CRUD

def phrases(words: str | None) -> list[str]:
    """'Petrobras, dividendos; "pré-sal"' -> ['petrobras', 'dividendos', 'pre-sal'] (folded)."""
    from .newsfeed import strip_accents
    out = []
    for p in re.split(r"[,;|\n]+", words or ""):
        p = re.sub(r"\s+", " ", strip_accents(p.strip().strip('"').strip("'")).lower()).strip()
        if p and p not in out:
            out.append(p)
    return out


def clean_rule(r, old: dict | None = None) -> dict:
    """Validated rule fields (merged over `old` for updates). Raises ValueError with a bilingual message."""
    if not isinstance(r, dict):
        raise ValueError("regra deve ser um objeto / rule must be an object")
    m = {**{k: (old or {}).get(k) for k in FIELDS}, **{k: r[k] for k in FIELDS if k in r}}
    kind = str(m.get("kind") or "").strip().lower()
    if kind not in KINDS:
        raise ValueError(f"tipo deve ser um de {', '.join(KINDS)} / kind must be one of {', '.join(KINDS)}")
    ticker = str(m.get("ticker") or "").strip().upper() or None
    if ticker and not TICKER_RX.match(ticker):
        raise ValueError("ticker inválido / invalid ticker")
    if kind in PRICE_KINDS and not ticker:
        raise ValueError("informe o ticker / ticker is required")
    value = None
    if kind in RANGES:
        try:
            value = float(m.get("value"))
        except (TypeError, ValueError):
            raise ValueError("valor numérico obrigatório / a numeric value is required") from None
        lo, hi, inclusive = RANGES[kind]
        if not math.isfinite(value) or not ((lo <= value) if inclusive else (lo < value)) or value > hi:
            raise ValueError(f"valor fora do intervalo ({lo:g}{'≤' if inclusive else '<'}x≤{hi:g}) / value out of range")
    d = None
    if kind in DIRS:
        d = str(m.get("dir") or DIRS[kind][0]).strip().lower()
        if d not in DIRS[kind]:
            raise ValueError(f"dir deve ser {'/'.join(DIRS[kind])} / dir must be {'/'.join(DIRS[kind])}")
    words = None
    if kind in ("news", "docs"):
        raw = str(m.get("words") or "")
        if len(raw) > 300:
            raise ValueError("palavras-chave longas demais (máx. 300) / keywords too long (max 300)")
        ps = phrases(raw)
        if len(ps) > 10 or any(not 2 <= len(p) <= 60 for p in ps):
            raise ValueError("até 10 palavras-chave de 2 a 60 caracteres / up to 10 keywords of 2-60 characters")
        if not ps and not ticker:
            raise ValueError("informe palavras-chave e/ou ticker / give keywords and/or a ticker")
        words = ", ".join(ps) or None
    if kind == "tech":
        from . import techscreen
        words = techscreen.clean_spec(m.get("words"))  # canonical "AND XA:CLOSE:SMA200:5 …"; SpecError is a ValueError
    note = str(m.get("note") or "").strip()[:200] or None
    enabled = m.get("enabled")
    return {"kind": kind, "ticker": ticker, "value": value, "dir": d, "words": words, "note": note,
            "enabled": 1 if enabled is None or bool(enabled) else 0}


def _seen_out(kind: str, seen):
    """What the screen shows of the last check (a docs rule keeps the ids it saw: only their number is sent)."""
    if kind == "docs" and isinstance(seen, dict):
        return {"new_items": seen.get("new") or 0, "matches": len(seen.get("ids") or [])}
    return seen


def _rule_out(r: dict) -> dict:
    return {**{k: r[k] for k in ("id", "kind", "ticker", "value", "dir", "words", "note", "fired_day", "last_value",
                                 "last_checked_at", "last_error", "created_at", "updated_at")},
            "enabled": bool(r["enabled"]), "rearm": bool(r["rearm"]), "last_seen": _seen_out(r["kind"], json.loads(r["last_seen"] or "null"))}


def _get(rid) -> dict:
    try:
        rid = int(rid)
    except (TypeError, ValueError):
        raise ValueError("id inválido / invalid id") from None
    row = store.one("SELECT * FROM salt_rule WHERE id=?", (rid,))
    if not row:
        raise LookupError(f"regra {rid} não existe / rule {rid} not found")
    return row


def rules_op(body) -> dict:
    """POST /api/salt/rules: {op: create|update|delete|rearm, id?, rule?}."""
    if not isinstance(body, dict):
        raise ValueError("corpo deve ser um objeto JSON / body must be a JSON object")
    op = str(body.get("op") or ("update" if body.get("id") else "create")).lower()
    conn = _db()
    now = now_iso()
    if op == "create":
        if store.one("SELECT COUNT(*) AS n FROM salt_rule")["n"] >= MAX_RULES:
            raise ValueError(f"limite de {MAX_RULES} regras / at most {MAX_RULES} rules")
        c = clean_rule(body.get("rule") or {})
        with conn:
            cur = conn.execute("INSERT INTO salt_rule(kind, ticker, value, dir, words, note, enabled, cursor, created_at, updated_at) "
                               "VALUES (?,?,?,?,?,?,?,?,?,?)", (c["kind"], c["ticker"], c["value"], c["dir"], c["words"], c["note"],
                                                                c["enabled"], now, now, now))
        return {"ok": True, "rule": _rule_out(_get(cur.lastrowid))}
    old = _get(body.get("id"))
    if op == "delete":
        with conn:
            conn.execute("DELETE FROM salt_rule WHERE id=?", (old["id"],))
        return {"ok": True, "deleted": old["id"]}
    if op == "rearm":
        with conn:
            conn.execute("UPDATE salt_rule SET rearm=1, updated_at=? WHERE id=?", (now, old["id"]))
        return {"ok": True, "rule": _rule_out(_get(old["id"]))}
    if op != "update":
        raise ValueError("op deve ser create, update, delete ou rearm / op must be create, update, delete or rearm")
    c = clean_rule(body.get("rule") or {}, old)
    changed = any(c[k] != old[k] for k in ("kind", "ticker", "value", "dir", "words"))
    with conn:
        conn.execute("UPDATE salt_rule SET kind=?, ticker=?, value=?, dir=?, words=?, note=?, enabled=?, updated_at=? WHERE id=?",
                     (c["kind"], c["ticker"], c["value"], c["dir"], c["words"], c["note"], c["enabled"], now, old["id"]))
        if changed:  # a new condition is a new rule: fresh crossing baseline, may trigger again today
            conn.execute("UPDATE salt_rule SET last_value=NULL, last_seen=NULL, fired_day=NULL, rearm=0, last_error=NULL WHERE id=?",
                         (old["id"],))
    return {"ok": True, "rule": _rule_out(_get(old["id"]))}


def ack(ids) -> dict:
    conn = _db()
    with conn:
        if ids == "all":
            n = conn.execute("UPDATE salt_trigger SET acked=1 WHERE acked=0").rowcount
        elif isinstance(ids, list):
            clean = [int(i) for i in ids if (isinstance(i, int) and not isinstance(i, bool)) or (isinstance(i, str) and i.isdigit())][:5000]
            n = conn.execute(f"UPDATE salt_trigger SET acked=1 WHERE id IN ({','.join('?' * len(clean))})", clean).rowcount if clean else 0
        else:
            raise ValueError('ids deve ser uma lista ou "all" / ids must be a list or "all"')
    return {"ok": True, "updated": n}


# ---------------------------------------------------------------- price snapshot per ticker

def _app_prices(ticker: str) -> dict:
    from . import app, fixtures  # lazy: app imports every module
    if "." not in ticker and ticker != fixtures.TICKER and config.MODE != "fixtures":
        # With a brapi token h_prices reads the full history cached for 6 h; the 3-month quote (cached 15 min)
        # upserts today's bar into price_bar first, so the rule sees the same price the quote line shows.
        try:
            from .sources import brapi
            brapi.quote(ticker)
        except Exception:
            pass  # h_prices reports its own errors / falls back to stored bars
    return app.h_prices({}, ticker)


def market_open(ticker: str, now: datetime) -> bool:
    """Rough trading window, weekdays (UTC): B3 09:30–18:30 BRT, US 13:00–21:30 UTC (covers both DST regimes),
    crypto always. Holidays are not modelled — a check on one just re-reads cached prices."""
    t = ticker.upper()
    if t.endswith((".CRYPTO", ".CR")):
        return True
    u = now.astimezone(timezone.utc)
    if u.weekday() >= 5:
        return False
    hm = u.hour * 60 + u.minute
    return (13 * 60 <= hm <= 21 * 60 + 30) if t.endswith(".US") else (12 * 60 + 30 <= hm <= 21 * 60 + 30)


def snapshot(ticker: str, prices_fn=None) -> dict:
    """The numbers price rules need, from the same bars as the W monitor rows."""
    d = (prices_fn or _app_prices)(ticker)
    bars = [b for b in d.get("bars") or [] if b.get("close") is not None]
    if not bars:
        raise LookupError("sem preços / no prices")
    last, prev = bars[-1], (bars[-2] if len(bars) > 1 else None)
    last_day = str(last["date"])[:10]
    cutoff = (date.fromisoformat(last_day) - timedelta(days=365)).isoformat()
    year = [b["close"] for b in bars if str(b["date"])[:10] >= cutoff]
    hi, lo, basis = max(year), min(year), "fechamentos / closes"
    span = (date.fromisoformat(last_day) - date.fromisoformat(str(next(b for b in bars if str(b["date"])[:10] >= cutoff)["date"])[:10])).days
    if span < 300 and prices_fn is None and "." not in ticker and config.MODE != "fixtures":
        try:  # brapi free plan keeps 3 months of bars: use its own 52-week range (intraday based)
            from .sources import brapi
            q = brapi.quote(ticker)
            if q.get("high52") and q.get("low52"):
                hi, lo, basis = max(float(q["high52"]), last["close"]), min(float(q["low52"]), last["close"]), "brapi 52s / 52w"
        except Exception:
            basis = f"{span} dias / days"
    elif span < 300:
        basis = f"{span} dias / days"
    vols = [b["volume"] for b in bars[-21:-1] if b.get("volume")]
    sec = d.get("security") or {}
    return {"ticker": sec.get("ticker") or ticker, "date": last_day, "last": last["close"],
            "prev": prev["close"] if prev else None, "volume": last.get("volume"),
            "avg20": sum(vols) / len(vols) if len(vols) >= 10 else None, "high52": hi, "low52": lo, "hl_basis": basis,
            "source": " + ".join(d.get("sources") or [])}


def _fmt(x: float | None) -> str:
    return "—" if x is None else (f"{x:,.2f}" if abs(x) < 1e6 else f"{x:,.0f}")


def evaluate(rule: dict, s: dict, today: str) -> tuple[bool, float | None, str, dict]:
    """(hit, value, Portuguese message, detail) for a price rule against a snapshot."""
    kind, v, last, t = rule["kind"], rule["value"], s["last"], s["ticker"]
    fresh = s["date"] == today
    prev = s["prev"]
    if kind in ("above", "below"):
        ref = rule["last_value"] if rule["last_value"] is not None else (prev if fresh else None)
        hit = ref is not None and ((ref < v <= last) if kind == "above" else (ref > v >= last))
        word = "acima" if kind == "above" else "abaixo"
        return hit, last, f"{t} {_fmt(last)} cruzou {word} de {_fmt(v)} (antes {_fmt(ref)})", {"last": last, "ref": ref, "level": v}
    if kind == "move":
        r = (last / prev - 1) * 100 if prev else None
        d = rule["dir"] or "any"
        hit = fresh and r is not None and ((d == "up" and r >= v) or (d == "down" and r <= -v) or (d == "any" and abs(r) >= v))
        return hit, r, f"{t} {'+' if (r or 0) >= 0 else ''}{(r or 0):.2f}% no dia (limite {v:g}%)", {"last": last, "prev": prev, "pct": r, "date": s["date"]}
    if kind in ("high52", "low52"):
        ext = s["high52"] if kind == "high52" else s["low52"]
        d = rule["dir"] or "within"
        lvl = ext * (1 - v / 100) if kind == "high52" else ext * (1 + v / 100)
        dist = (last / ext - 1) * 100 if ext else None
        if kind == "high52":
            hit = last >= lvl if d == "within" else last <= lvl
            what = "da máxima de 52 semanas" if d == "within" else "abaixo da máxima de 52 semanas"
        else:
            hit = last <= lvl if d == "within" else last >= lvl
            what = "da mínima de 52 semanas" if d == "within" else "acima da mínima de 52 semanas"
        return hit, dist, f"{t} {_fmt(last)}: {abs(dist or 0):.1f}% {what} ({_fmt(ext)})", {"last": last, "extreme": ext, "pct": dist, "basis": s["hl_basis"]}
    if kind == "volume":
        ratio = s["volume"] / s["avg20"] if s.get("volume") and s.get("avg20") else None
        hit = fresh and ratio is not None and ratio >= v
        return hit, ratio, f"{t} volume {ratio or 0:.1f}× a média de 20 pregões (limite {v:g}×)", {"volume": s["volume"], "avg20": s["avg20"], "ratio": ratio}
    raise ValueError(kind)


# ---------------------------------------------------------------- news

def _news_since(since: str) -> list[dict]:
    from . import newsfeed
    newsfeed._db()
    rows = store.rows("SELECT key, source, title, summary, url, tickers, collected_at, published_at FROM news_item "
                      "WHERE off_topic IS NULL AND collected_at > ? ORDER BY collected_at, key", (since,))
    if store.one("SELECT 1 AS x FROM sqlite_master WHERE type='table' AND name='bi_item'"):
        # a feed polled for the first time brings old items at once: only what was published in the last 3 days counts
        fresh = (datetime.now(timezone.utc) - timedelta(days=NEWS_MAX_AGE_DAYS)).isoformat()
        rows += store.rows("SELECT key, feed AS source, title, summary, url, tickers, collected_at, published_at FROM bi_item "
                           "WHERE future=0 AND kind <> 'sport' AND feed NOT IN ('ibge', 'bcb_notas') AND collected_at > ? AND published_at >= ? "
                           "ORDER BY collected_at, key", (since, fresh))
        rows.sort(key=lambda r: (r["collected_at"], r["key"]))
    return rows


def news_match(rule: dict, item: dict) -> bool:
    from .newsfeed import strip_accents
    if rule["ticker"] and rule["ticker"] not in (json.loads(item["tickers"]) if isinstance(item["tickers"], str) else item["tickers"]):
        return False
    ps = phrases(rule["words"])
    if not ps:
        return bool(rule["ticker"])
    text = strip_accents(f"{item['title']} {item.get('summary') or ''}").lower()
    return any(re.search(rf"(?<![a-z0-9]){re.escape(p)}(?![a-z0-9])", text) for p in ps)


# ---------------------------------------------------------------- the check round

def _fire(conn, rule: dict, today: str, message: str, value, detail: dict, link: str | None = None) -> None:
    conn.execute("INSERT INTO salt_trigger(rule_id, day, at, ticker, kind, message, value, detail, link) VALUES (?,?,?,?,?,?,?,?,?)",
                 (rule["id"], today, now_iso(), rule["ticker"], rule["kind"], message, value,
                  json.dumps(detail, ensure_ascii=False, default=str), link))
    conn.execute("UPDATE salt_rule SET fired_day=?, rearm=0 WHERE id=?", (today, rule["id"]))


def _due(rule: dict, today: str) -> bool:
    return rule["fired_day"] != today or bool(rule["rearm"])


def check(now: datetime | None = None, prices_fn=None, wait: float = 0, force: bool = False) -> dict:
    """One evaluation round over the enabled rules. A concurrent call skips (or waits up to `wait` s).
    Price rules are fetched only while their market is open (or on their first check, or when forced)."""
    if not (_lock.acquire(timeout=wait) if wait else _lock.acquire(blocking=False)):
        return {"checked": 0, "fired": 0, "reason": "busy"}
    try:
        conn = _db()
        now = now or datetime.now(timezone.utc)
        today = today_brt(now)
        stamp = now_iso()
        rules = store.rows("SELECT * FROM salt_rule WHERE enabled=1 ORDER BY id")
        news_rules = [r for r in rules if r["kind"] == "news"]
        docs_rules = [r for r in rules if r["kind"] == "docs"]
        doc_hits: dict[int, dict] = {}
        if docs_rules:  # network: before the transaction
            from . import docsearch
            doc_hits = docsearch.salt_hits(docs_rules, now, force)
        price_rules = [r for r in rules if r["kind"] in PRICE_KINDS
                       and (force or not r["last_checked_at"] or market_open(r["ticker"], now))]
        tickers = sorted({r["ticker"] for r in price_rules})

        def snap(t):
            try:
                return t, snapshot(t, prices_fn)
            except Exception as e:  # one ticker failing never stops the others
                return t, {"error": f"{e}"[:160]}

        with ThreadPoolExecutor(max_workers=4) as pool:
            snaps = dict(pool.map(snap, tickers))
        fired = 0
        with conn:
            for r in price_rules:
                s = snaps[r["ticker"]]
                if "error" in s:
                    conn.execute("UPDATE salt_rule SET last_checked_at=?, last_error=? WHERE id=?", (stamp, s["error"], r["id"]))
                    continue
                if r["kind"] == "tech":
                    from . import techscreen
                    try:
                        hit, value, msg, detail = techscreen.evaluate_rule(r, today, prices_fn or _app_prices)
                    except Exception as e:  # bad text or no bars: recorded on the rule like a price error
                        conn.execute("UPDATE salt_rule SET last_checked_at=?, last_error=? WHERE id=?", (stamp, f"{e}"[:160], r["id"]))
                        continue
                else:
                    hit, value, msg, detail = evaluate(r, s, today)
                seen = {"last": s["last"], "date": s["date"], "source": s["source"], "value": value}
                conn.execute("UPDATE salt_rule SET last_value=?, last_seen=?, last_checked_at=?, last_error=NULL WHERE id=?",
                             (s["last"], json.dumps(seen, default=str), stamp, r["id"]))
                if hit and _due(r, today):
                    _fire(conn, r, today, msg, value, {**detail, "source": s["source"], "date": s["date"]})
                    fired += 1
            if news_rules:
                items = _news_since(min(r["cursor"] or r["created_at"] for r in news_rules))
                from .newspages import publisher_of
                for r in news_rules:
                    cur = r["cursor"] or r["created_at"]
                    fresh = [it for it in items if it["collected_at"] > cur]
                    hits = [it for it in fresh if news_match(r, it)]
                    newest = max((it["collected_at"] for it in fresh), default=cur)
                    conn.execute("UPDATE salt_rule SET cursor=?, last_checked_at=?, last_error=NULL, last_seen=? WHERE id=?",
                                 (newest, stamp, json.dumps({"new_items": len(fresh), "matches": len(hits)}), r["id"]))
                    if hits and _due(r, today):
                        first = hits[-1]  # the newest match leads; the count says how many matched
                        pub = publisher_of(first["source"])[0]
                        msg = f"{pub}: {first['title']}" + (f" (+{len(hits) - 1})" if len(hits) > 1 else "")
                        _fire(conn, r, today, msg, len(hits), {"matches": len(hits), "titles": [h["title"] for h in hits[-5:]],
                                                               "key": first["key"], "published_at": first["published_at"]}, first["url"])
                        fired += 1
            for r in docs_rules:
                h = doc_hits.get(r["id"])
                if h is None:  # checked less than 15 min ago
                    continue
                due = _due(r, today)
                # an alert already fired today keeps the unseen documents for the next day
                seen = r["last_seen"] if h["seen"] is None or (h["items"] and not due) else json.dumps({"ids": h["seen"], "new": len(h["items"])})
                conn.execute("UPDATE salt_rule SET last_checked_at=?, last_error=?, last_seen=? WHERE id=?", (stamp, h.get("error"), seen, r["id"]))
                if h["items"] and due:
                    first = h["items"][0]
                    msg = f"{first['source']}: {first['title']}" + (f" (+{len(h['items']) - 1})" if len(h["items"]) > 1 else "")
                    _fire(conn, r, today, msg, len(h["items"]), {"matches": len(h["items"]), "titles": [i["title"] for i in h["items"][:5]]}, first["url"])
                    fired += 1
            conn.execute("DELETE FROM salt_trigger WHERE day < ?",
                         ((date.fromisoformat(today) - timedelta(days=RETENTION_DAYS)).isoformat(),))
        out = {"checked": len(price_rules) + len(news_rules) + len(doc_hits),
               "skipped_closed": len(rules) - len(price_rules) - len(news_rules) - len(docs_rules),
               "tickers": len(tickers), "fired": fired, "errors": sum(1 for s in snaps.values() if "error" in s), "at": stamp, "day": today}
        _state.update(last_run=stamp, last_error=None, last_result=out)
        return out
    except Exception as e:
        _state.update(last_run=now_iso(), last_error=f"{type(e).__name__}: {e}"[:200])
        raise
    finally:
        _lock.release()


def start_poller(interval: float = POLL_SECONDS) -> None:
    """Background evaluation while the worker runs (idempotent; no-op in fixtures mode)."""
    if config.MODE == "fixtures" or _state["poller"]:
        return
    _state["poller"] = True

    def loop():
        time.sleep(20)  # let the worker warm the ticker universe first
        while True:
            try:
                if store.one("SELECT 1 AS x FROM sqlite_master WHERE name='salt_rule'") and store.one(
                        "SELECT 1 AS x FROM salt_rule WHERE enabled=1 LIMIT 1"):
                    check()
            except Exception:
                pass  # recorded in _state by check()
            time.sleep(interval)

    threading.Thread(target=loop, daemon=True, name="salt-poller").start()


# ---------------------------------------------------------------- read side / routes

def listing(days: int = 14, limit: int = 300, unacked: bool = False) -> dict:
    _db()
    rules = [_rule_out(r) for r in store.rows("SELECT * FROM salt_rule ORDER BY id")]
    since = (date.fromisoformat(today_brt()) - timedelta(days=max(1, min(int(days), RETENTION_DAYS)))).isoformat()
    where = "day >= ?" + (" AND acked=0" if unacked else "")
    trig = store.rows(f"SELECT * FROM salt_trigger WHERE {where} ORDER BY id DESC LIMIT ?", (since, max(1, min(int(limit), 2000))))
    for t in trig:
        t["detail"] = json.loads(t["detail"] or "null")
        t["acked"] = bool(t["acked"])
    n = store.one("SELECT COUNT(*) AS n FROM salt_trigger WHERE acked=0")["n"]
    return {"rules": rules, "triggers": trig, "unacked_count": n, "today": today_brt(),
            "status": {"poller": _state["poller"], "interval_s": POLL_SECONDS, "last_run": _state["last_run"],
                       "last_error": _state["last_error"], "last_result": _state["last_result"], "mode": config.MODE, "note": NOTE},
            "kinds": list(KINDS), "dirs": {k: list(v) for k, v in DIRS.items()}}


def h_list(q):
    return listing(days=int(q.get("days") or 14), limit=int(q.get("limit") or 300), unacked=q.get("unacked") in ("1", "true"))


ROUTES_GET = [(r"^/api/salt$", h_list)]
ROUTES_POST = [
    (r"^/api/salt/rules$", rules_op),
    (r"^/api/salt/ack$", lambda body: ack(body.get("ids"))),
    (r"^/api/salt/check$", lambda body: check(wait=60, force=True)),  # UI "Verificar agora": waits for a running round
]
