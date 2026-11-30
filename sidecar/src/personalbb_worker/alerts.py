"""ALRT: material-fact / 8-K monitor for the user's watchlists, with an alert log and read flags.

Watch set: tickers the UI posts (W lists). B3 tickers resolve to a CVM code through the
security table; `.US` tickers to an SEC CIK. Crypto, indices and unknown tickers are ignored.

Sources and honest latency:
  - Brazil: CVM IPE open-data file (ipe_cia_aberta_<year>.zip, the same raw file DOCS/NEWS DOCS
    use). It carries the delivery DATE only and lags RAD by days (on 2026-10-28 the newest
    delivery in it was 2026-10-24), so a fato relevante shows up here days late. Not real time.
  - US: SEC EDGAR submissions JSON per CIK, re-fetched at most every ~10 min (shared raw cache,
    net.py throttling; the SEC contact User-Agent comes from SOURCES and is never logged).

The first scan of a ticker only backfills: filings of the last BACKFILL_DAYS are stored as
already read, older ones inside the look-back window are remembered but hidden. After that,
any filing not seen before becomes one unread alert (de-duplicated by protocol / accession).
"""

import json
import math
from uuid import uuid4
import re
import threading
import time
import unicodedata
import zipfile
from datetime import date, datetime, timedelta

from . import config, store
from .net import SourceError, cached_file, now_iso
from .sources import cvm, edgar

BACKFILL_DAYS = 10     # first scan: shown, but already marked read (covers the CVM file lag)
LOOKBACK_DAYS = 30     # filings older than this are never alerts
RETENTION_DAYS = 365
CVM_EVERY = 15 * 60    # re-check the IPE file (cached_file downloads it at most hourly)
CVM_FILE_TTL = 3600
SEC_EVERY = 10 * 60    # per CIK
POLL_SECONDS = 60
MAX_WATCH = 400
NOTE = ("CVM: arquivo IPE de dados abertos, só com a data de entrega e alguns dias atrás do RAD (não é tempo real). "
        "SEC: EDGAR por CIK a cada ~10 min.")

B3_TICKER = re.compile(r"^[A-Z]{4}\d{1,2}[A-Z]?$")
SEC_FORMS = {"8-K", "8-K/A", "6-K", "6-K/A", "10-Q", "10-Q/A", "10-K", "10-K/A", "20-F", "20-F/A", "40-F"}
SEC_HIGH = {"8-K", "8-K/A", "6-K", "6-K/A"}  # current reports (6-K is the foreign issuer's 8-K)
ITEMS_8K = {
    "1.01": "Material agreement", "1.02": "Agreement terminated", "1.03": "Bankruptcy", "1.05": "Cybersecurity incident",
    "2.01": "Acquisition/disposal", "2.02": "Results of operations", "2.03": "New financial obligation",
    "2.04": "Obligation accelerated", "2.05": "Exit/restructuring costs", "2.06": "Material impairment",
    "3.01": "Delisting notice", "3.02": "Unregistered equity sale", "3.03": "Holders' rights modified",
    "4.01": "Auditor change", "4.02": "Non-reliance on financials", "5.01": "Change in control",
    "5.02": "Directors/officers change", "5.03": "Bylaws/fiscal year change", "5.07": "Shareholder vote",
    "7.01": "Reg FD disclosure", "8.01": "Other events", "9.01": "Financial statements/exhibits",
}
# IPE categories (accent-folded prefixes): routine/regulatory paperwork that is not an event.
CVM_SKIP = ("valores mobiliarios negociados", "politica", "regimento", "codigo de conduta", "estatuto social",
            "relatorio de sustentabilidade", "relato integrado", "contratos de indenidade", "escrituras e aditamentos",
            "documentos de oferta", "termo de emissao", "termo de securitizacao", "dados cadastrais", "carta anual",
            "relatorio de informacoes financeiras relacionadas", "plano de remuneracao", "formulario", "relacao de dispensa",
            "aviso aos debenturistas", "emissor estrangeiro")
CVM_HIGH = ("fato relevante", "opa - edital", "informacoes de companhias em recuperacao", "informacoes companhias em falencia",
            "informacoes companhias em liquidacao")

_poll_lock = threading.Lock()
_ready: set[int] = set()
_state = {"poller": False, "started": 0.0, "cvm_at": 0.0}


def _db():
    conn = store.db()
    if id(conn) not in _ready:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS alert_watch (
          ticker TEXT PRIMARY KEY, market TEXT NOT NULL, entity TEXT, name TEXT, primed INTEGER NOT NULL DEFAULT 0,
          last_checked REAL, last_error TEXT, added_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS alert_item (
          id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL UNIQUE, entity TEXT NOT NULL, ticker TEXT, company TEXT,
          source TEXT NOT NULL, category TEXT, type TEXT, subject TEXT, filed TEXT, filed_date TEXT NOT NULL, link TEXT,
          version TEXT, importance TEXT NOT NULL, first_seen_at TEXT NOT NULL, read INTEGER NOT NULL DEFAULT 0,
          backfill INTEGER NOT NULL DEFAULT 0, hidden INTEGER NOT NULL DEFAULT 0);
        CREATE INDEX IF NOT EXISTS ix_alert_item_entity ON alert_item(entity, filed_date);
        """)
        _ready.add(id(conn))
    return conn


def _fold(s: str) -> str:
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower().strip()


def market_of(ticker: str) -> str | None:
    """'SEC' for AAPL.US, 'CVM' for a B3 ticker, None for anything else (crypto, indices, typos)."""
    if ticker.endswith(".US") and len(ticker) > 3:
        return "SEC"
    return "CVM" if B3_TICKER.match(ticker) else None


# ---------------------------------------------------------------- watch set

def set_watch(tickers) -> dict:
    if not isinstance(tickers, list):
        raise ValueError("tickers must be a list")
    want: dict[str, str] = {}
    ignored = []
    for t in tickers[:MAX_WATCH * 2]:
        t = str(t or "").strip().upper()
        if not t or t in want or t in ignored:
            continue
        m = market_of(t)
        if m and len(want) < MAX_WATCH:
            want[t] = m
        else:
            ignored.append(t)
    conn = _db()
    have = {r["ticker"] for r in store.rows("SELECT ticker FROM alert_watch")}
    added = [t for t in want if t not in have]
    removed = [t for t in have if t not in want]
    with conn:
        conn.executemany("DELETE FROM alert_watch WHERE ticker=?", [(t,) for t in removed])
        conn.executemany("INSERT OR IGNORE INTO alert_watch(ticker, market, added_at) VALUES (?,?,?)",
                         [(t, want[t], now_iso()) for t in added])
    if added and _state["poller"]:
        threading.Thread(target=_safe_poll, daemon=True, name="alerts-prime").start()
    return {"watch": sorted(want), "added": added, "removed": removed, "ignored": ignored}


def _watch(market: str | None = None) -> list[dict]:
    _db()
    if market:
        return store.rows("SELECT * FROM alert_watch WHERE market=? ORDER BY ticker", (market,))
    return store.rows("SELECT * FROM alert_watch ORDER BY ticker")


def _mark(tickers: list[str], **fields) -> None:
    if not tickers:
        return
    conn = _db()
    sets = ", ".join(f"{k}=?" for k in fields)
    with conn:
        conn.executemany(f"UPDATE alert_watch SET {sets} WHERE ticker=?", [(*fields.values(), t) for t in tickers])


# ---------------------------------------------------------------- ingestion (shared)

def _ingest(rows: list[dict], primed: set[str], today: date) -> int:
    """Store filings; returns how many became unread alerts. Rows of unprimed entities are backfill."""
    lb = (today - timedelta(days=LOOKBACK_DAYS)).isoformat()
    bf = (today - timedelta(days=BACKFILL_DAYS)).isoformat()
    conn = _db()
    now = now_iso()
    new = 0
    fresh: list[int] = []  # ids of the new unread alerts (AF-5.4 watchers)
    with conn:
        for r in rows:
            if not r["filed_date"] or r["filed_date"] < lb:
                continue
            prime = r["entity"] not in primed
            cur = conn.execute(
                "INSERT OR IGNORE INTO alert_item(key, entity, ticker, company, source, category, type, subject, filed, filed_date, "
                "link, version, importance, first_seen_at, read, backfill, hidden) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (r["key"], r["entity"], r["ticker"], r["company"], r["source"], r["category"], r["type"], r["subject"],
                 r["filed"], r["filed_date"], r["link"], r["version"], r["importance"], now,
                 1 if prime else 0, 1 if prime else 0, 1 if prime and r["filed_date"] < bf else 0))
            new += cur.rowcount if not prime else 0
            if cur.rowcount and not prime:
                fresh.append(cur.lastrowid)
        conn.execute("DELETE FROM alert_item WHERE filed_date < ? OR (hidden=1 AND filed_date < ?)",
                     ((today - timedelta(days=RETENTION_DAYS)).isoformat(), (today - timedelta(days=LOOKBACK_DAYS + 2)).isoformat()))
    if fresh:
        try:  # AF-5.4: filing digests and on_filing schedules (a no-op while watchers are off); never stops the poller
            from . import aiwatch
            aiwatch.on_new_items(fresh)
        except Exception:  # noqa: BLE001
            pass
    return new


def _primed_entities() -> set[str]:
    return {r["entity"] for r in store.rows("SELECT DISTINCT entity FROM alert_watch WHERE primed=1 AND entity IS NOT NULL")}


def _status(name: str, **fields) -> None:
    cur = json.loads(store.kv_get(f"alerts:{name}") or "{}")
    cur.update(fields)
    store.kv_set(f"alerts:{name}", json.dumps(cur))


# ---------------------------------------------------------------- Brazil: CVM IPE

def ipe_rows(path, cds: dict[str, str], since: str) -> list[dict]:
    """IPE rows of the watched companies (cd_cvm -> display ticker) delivered on/after `since`."""
    out = []
    with zipfile.ZipFile(path) as z:
        member = next(n for n in z.namelist() if n.endswith(".csv"))
        with z.open(member) as fh:
            for r in cvm._reader(fh):
                cd = cvm._norm_cvm(cvm._pick(r, "Codigo_CVM", "CD_CVM"))
                if cd not in cds:
                    continue
                delivered = cvm._pick(r, "Data_Entrega")[:10]
                cat = cvm._pick(r, "Categoria")
                folded = _fold(cat)
                if delivered < since or folded.startswith(CVM_SKIP):
                    continue
                version = cvm._pick(r, "Versao") or "1"
                link = cvm._pick(r, "Link_Download")
                proto = cvm._pick(r, "Protocolo_Entrega") or link
                out.append({
                    "key": f"CVM:{proto}:{version}", "entity": f"CVM:{cd}", "ticker": cds[cd], "source": "CVM",
                    "company": cvm._pick(r, "Nome_Companhia"), "category": cat, "type": cvm._pick(r, "Tipo"),
                    "subject": cvm._pick(r, "Assunto") or cvm._pick(r, "Tipo") or cat, "filed": delivered,
                    "filed_date": delivered, "link": link, "version": version,
                    "importance": "high" if folded.startswith(CVM_HIGH) else "normal",
                })
    return out


def scan_cvm(force: bool = False) -> dict:
    watch = _watch("CVM")
    unseen = any(not w["last_checked"] for w in watch)  # a ticker just added is scanned right away
    if not watch or (not force and not unseen and time.time() - _state["cvm_at"] < CVM_EVERY):
        return {"tickers": len(watch), "new": 0}
    if not store.one("SELECT 1 AS x FROM security LIMIT 1") and time.time() - _state["started"] < 180:
        return {"tickers": len(watch), "new": 0, "waiting": "universe"}  # app.main() is loading the CVM ticker map
    _state["cvm_at"] = time.time()  # per attempt: a failing source is retried every CVM_EVERY, not every round
    try:
        if not store.one("SELECT 1 AS x FROM security LIMIT 1"):
            cvm.load_tickers()  # still empty (fresh install, or called outside the worker): load it here
    except Exception as e:
        _mark([w["ticker"] for w in watch], last_checked=time.time(), last_error=str(e)[:160])
        _status("cvm", last_error=str(e)[:160], last_error_at=now_iso())
        return {"tickers": len(watch), "new": 0, "error": str(e)[:160]}
    cds: dict[str, str] = {}
    by_cd: dict[str, list[str]] = {}
    for w in watch:
        row = store.one("SELECT cd_cvm, name FROM security WHERE ticker=?", (w["ticker"],))
        if not row or not row.get("cd_cvm"):
            _mark([w["ticker"]], entity=None, last_checked=time.time(), last_error="sem código CVM (não é companhia aberta no cadastro) / no CVM code (not a listed company in the register)")
            continue
        cd = cvm._norm_cvm(row["cd_cvm"])
        cds.setdefault(cd, w["ticker"])
        by_cd.setdefault(cd, []).append(w["ticker"])
        _mark([w["ticker"]], entity=f"CVM:{cd}", name=row.get("name"))
    if not cds:
        return {"tickers": len(watch), "new": 0}
    today = date.today()
    since = (today - timedelta(days=LOOKBACK_DAYS)).isoformat()
    rows, metas = [], []
    try:
        for y in sorted({today.year, (today - timedelta(days=LOOKBACK_DAYS)).year}):
            path, meta = cached_file(f"{cvm.BASE}/DOC/IPE/DADOS/ipe_cia_aberta_{y}.zip", cvm.SOURCE, f"ipe_cia_aberta_{y}.zip",
                                     CVM_FILE_TTL if y == today.year else 30 * 86400)
            metas.append(meta)
            rows += ipe_rows(path, cds, since)
    except (SourceError, OSError, zipfile.BadZipFile, StopIteration) as e:
        _mark([t for ts in by_cd.values() for t in ts], last_checked=time.time(), last_error=str(e)[:160])
        _status("cvm", last_error=str(e)[:160], last_error_at=now_iso())
        return {"tickers": len(watch), "new": 0, "error": str(e)[:160]}
    new = _ingest(rows, _primed_entities(), today)
    scanned = [t for ts in by_cd.values() for t in ts]
    _mark(scanned, primed=1, last_checked=time.time(), last_error=None)
    _state["cvm_at"] = time.time()
    _status("cvm", last_ok=now_iso(), last_error=None, fetched_at=metas[-1].get("fetched_at"),
            stale=any(m.get("stale") for m in metas), latest_delivery=max((r["filed_date"] for r in rows), default=None))
    return {"tickers": len(watch), "rows": len(rows), "new": new}


# ---------------------------------------------------------------- US: SEC EDGAR

def _utc(s: str) -> str | None:
    """EDGAR acceptanceDateTime ("2026-07-30T20:30:28.000Z", UTC) -> "2026-07-30T20:30:28Z"."""
    try:
        return datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S").strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError):
        return None


def _subject_8k(items: str, desc: str, form: str) -> str:
    codes = [c.strip() for c in (items or "").split(",") if c.strip()]
    named = [f"{c} {ITEMS_8K.get(c, '')}".strip() for c in codes if c != "9.01" or len(codes) == 1]
    if named:
        return "Item " + "; ".join(named)
    return desc if desc and desc.upper() not in (form, f"FORM {form}") else form


def sec_rows(sub: dict, cik: int, ticker: str, since: str) -> list[dict]:
    r = (sub.get("filings") or {}).get("recent") or {}

    def col(k: str, i: int) -> str:
        v = r.get(k) or []
        return (v[i] if i < len(v) else "") or ""

    out = []
    for i, form in enumerate(r.get("form") or []):
        fd = col("filingDate", i)
        if form not in SEC_FORMS or fd < since:
            continue
        acc = col("accessionNumber", i)
        doc = col("primaryDocument", i)
        folder = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/"
        out.append({
            "key": f"SEC:{acc}", "entity": f"SEC:{cik}", "ticker": ticker, "source": "SEC", "company": sub.get("name"),
            "category": form, "type": form,
            "subject": _subject_8k(col("items", i), col("primaryDocDescription", i), form) if form.startswith(("8-K", "6-K"))
            else (col("primaryDocDescription", i) or form) + (f" · {col('reportDate', i)}" if col("reportDate", i) else ""),
            "filed": _utc(col("acceptanceDateTime", i)) or fd, "filed_date": fd,
            "link": folder + doc if doc else folder, "version": "1",
            "importance": "high" if form in SEC_HIGH else "normal",
        })
    return out


def _cik(symbol: str) -> dict | None:
    return edgar.lookup(symbol) or (edgar.lookup(symbol.replace(".", "-")) if "." in symbol else None)


def scan_sec(force: bool = False) -> dict:
    watch = _watch("SEC")
    now = time.time()
    due = [w for w in watch if force or not w["last_checked"] or now - w["last_checked"] >= SEC_EVERY]
    today = date.today()
    since = (today - timedelta(days=LOOKBACK_DAYS)).isoformat()
    done: dict[int, list[str]] = {}
    new, errors = 0, []
    for w in due:
        t = w["ticker"]
        try:
            row = _cik(t[:-3])
            if not row:
                raise LookupError("não encontrado na lista da SEC (defina SEC_USER_AGENT em SOURCES) / not found in the SEC list (set SEC_USER_AGENT in SOURCES)")
            cik = int(row["cik"])
            _mark([t], entity=f"SEC:{cik}", name=row.get("name"))
            if cik in done:  # GOOG and GOOGL share one CIK: one request
                done[cik].append(t)
                continue
            # its own file: refreshing the shared submissions_<cik>.json every SEC_EVERY would make DESC/DOCS
            # answers for watched tickers visibly fresher than the 1-day cache (a watch-list side channel)
            path, meta = cached_file(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", edgar.SOURCE,
                                     f"alrt_submissions_{cik}.json", SEC_EVERY - 30, headers=edgar._headers())
            sub = json.loads(path.read_text("utf-8"))
            new += _ingest(sec_rows(sub, cik, t, since), _primed_entities(), today)
            done[cik] = [t]
        except (SourceError, LookupError, ValueError, OSError) as e:
            _mark([t], last_checked=time.time(), last_error=str(e)[:160])
            errors.append(t)
    for ts in done.values():
        _mark(ts, primed=1, last_checked=time.time(), last_error=None)
    if due:
        _status("sec", **({"last_ok": now_iso()} if done else {}), last_error=f"{len(errors)} ticker(s) com erro / {len(errors)} ticker(s) failed" if errors else None)
    return {"tickers": len(watch), "checked": len(due), "new": new, "errors": len(errors)}


RULES_KEY = "alerts:rules"
RULE_KINDS = {"news", "earnings", "insider", "treasury_rate", "debenture_rate"}
RULE_INTERVAL = 3600
_rules_lock = threading.Lock()  # not _poll_lock: editing rules must not wait for a whole polling round


def _rules():
    return json.loads(store.kv_get(RULES_KEY) or "[]")


def _rule_entity(rule):
    return "RULE:" + rule["id"]


def change_rule(body):
    with _rules_lock:
        rules = _rules()
        if body.get("delete"):
            rules = [rule for rule in rules if rule["id"] != body["delete"]]
        else:
            if len(rules) >= 12:
                raise ValueError("Limite de 12 regras")
            kind = body.get("kind")
            ticker = str(body.get("ticker") or "").strip().upper()
            event = str(body.get("event") or "").strip()
            if kind not in RULE_KINDS or not re.fullmatch(r"[A-Z0-9-]{1,64}", ticker):
                raise ValueError("Tipo de regra ou ativo inválido")
            if ticker == "PORT" and kind != "news":
                raise ValueError("PORT disponível para notícias")
            if kind == "treasury_rate" and not ticker.startswith("TESOURO-"):
                raise ValueError("Informe o símbolo Tesouro do TD")
            if kind in ("news", "earnings", "insider") and ticker != "PORT" and not B3_TICKER.fullmatch(ticker):
                raise ValueError("Informe um ticker B3")
            try:
                level = float(body["level"]) if body.get("level") not in (None, "") else None
            except (ValueError, TypeError):
                raise ValueError("Nível inválido") from None
            if level is None:
                if kind != "news" or not event:
                    raise ValueError("Informe um nível")
            elif not math.isfinite(level) or (kind == "earnings" and (not level.is_integer() or not 1 <= level <= 120)) or (
                    kind in ("news", "insider") and level < 0):
                raise ValueError("Nível inválido")
            if event and not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", event):
                raise ValueError("Tipo de evento inválido")
            rules.append({"id": uuid4().hex, "kind": kind, "ticker": ticker, "level": level, "event": event,
                          "direction": "below" if body.get("direction") == "below" else "above", "created": now_iso()})
        store.kv_set(RULES_KEY, json.dumps(rules))
    return {"rules": rules}


def _rule_event(rule, key, ticker, subject, filed, source, link=None):
    return {"key": f"rule:{rule['id']}:{key}", "entity": _rule_entity(rule), "ticker": ticker,
            "company": ticker, "source": source, "category": "Regra", "type": rule["kind"],
            "subject": subject, "filed": filed, "filed_date": filed[:10], "link": link,
            "version": None, "importance": "high"}


def _evaluate_rules(rules, today):
    from . import brapifirst, monitorfields
    from .sources import brapi_news

    by_kind = {}
    for rule in rules:
        by_kind.setdefault(rule["kind"], []).append(rule)
    error_count = new_count = 0
    for kind, these in by_kind.items():
        try:
            symbols = {r["ticker"] for r in these if r["ticker"] != "PORT"}
            held = set()
            if kind == "news" and any(r["ticker"] == "PORT" for r in these):
                held = set(brapifirst.portfolio_tickers())
                symbols |= {ticker for ticker in held if B3_TICKER.fullmatch(ticker)}
            rows = []
            if kind == "news":
                for batch in monitorfields._batches(sorted(symbols)):
                    query = {"tickers": ",".join(batch), "from": (today - timedelta(days=2)).isoformat(), "limit": 100}
                    while True:
                        feed = brapi_news.news(query)
                        rows.extend(feed["groups"])
                        if not feed.get("nextCursor") or feed["nextCursor"] == query.get("cursor"):
                            break
                        query["cursor"] = feed["nextCursor"]
                        if len(rows) >= 500 * (1 + len(symbols) // 20):
                            break
            elif kind == "insider":
                rows = list(monitorfields.insider_rows(sorted(symbols)))
            else:
                field = "next_earnings" if kind == "earnings" else kind
                rows = monitorfields.v2_extras(sorted(symbols), [field])["rows"]
            by_ticker = {row["ticker"]: row for row in rows} if kind not in ("news", "insider") else {}
            events = []
            for rule in these:
                ticker, level = rule["ticker"], rule["level"]
                entity = _rule_entity(rule)
                if kind == "news":
                    universe = held if ticker == "PORT" else {ticker}
                    for row in rows:
                        matched = sorted(universe.intersection(row["tickers"]))
                        if not matched or row["published_at"] < rule["created"]:
                            continue
                        importance = row.get("importance")
                        types = row.get("eventTypes") or [row.get("eventType")]
                        if ((level is not None and importance is not None and importance >= level)
                                or (rule["event"] and rule["event"] in types)):
                            events.append(_rule_event(rule, row["key"], matched[0], row["title"], row["published_at"],
                                                      "BRAPI", row.get("url")))
                elif kind == "insider":
                    for symbol, trades in rows:
                        if symbol != ticker:
                            continue
                        for trade in trades:
                            value, day = trade["value"], trade["filing_date"] or trade["date"]
                            if value is not None and abs(value) >= level and day and day >= rule["created"][:10] and trade["id"]:
                                events.append(_rule_event(rule, trade["id"], ticker,
                                                          f"Insider · {trade['movement']} · R$ {abs(value):,.2f}", day, "BRAPI"))
                elif kind == "earnings":
                    day = by_ticker.get(ticker, {}).get("next_earnings")
                    if day and 0 <= (date.fromisoformat(day) - today).days <= level:
                        events.append(_rule_event(rule, day, ticker, f"Resultado previsto para {day}", now_iso(), "ERN"))
                else:
                    value = by_ticker.get(ticker, {}).get(kind)
                    if value is None:
                        continue
                    state = json.loads(store.kv_get(entity) or "{}")
                    triggered = value <= level if rule["direction"] == "below" else value >= level
                    if triggered and state.get("triggered") is False:
                        source = "ANBIMA" if kind == "debenture_rate" else "TD"
                        events.append(_rule_event(rule, state["since"], ticker, f"Taxa {value:g} cruzou {level:g}", now_iso(), source))
                    stored = {"triggered": triggered, "since": state.get("since") if triggered == state.get("triggered") else now_iso()}
                    if events:
                        new_count += _ingest(events, {_rule_entity(r) for r in these}, today)
                        events.clear()
                    store.kv_set(entity, json.dumps(stored))
            new_count += _ingest(events, {_rule_entity(r) for r in these}, today) if events else 0
        except Exception:
            error_count += 1
    return {"new": new_count, "errors": error_count}


def scan_rules(force=False):
    rules = _rules()
    if not rules or time.monotonic() < _state.get("rules_next", 0):
        return {"checked": 0}
    _state["rules_next"] = time.monotonic() + RULE_INTERVAL
    return _evaluate_rules(rules, date.today())


# ---------------------------------------------------------------- polling

def poll(force: bool = False, wait: float = 0) -> dict:
    """One round: CVM (when due) and the SEC tickers that are due. A concurrent call skips (or waits up to `wait` s)."""
    if config.MODE == "fixtures":
        return {"polled": False, "reason": "fixtures"}
    if not (_poll_lock.acquire(timeout=wait) if wait else _poll_lock.acquire(blocking=False)):
        return {"polled": False, "reason": "busy"}
    try:
        out = {"polled": True}
        for name, fn in (("cvm", scan_cvm), ("sec", scan_sec), ("rules", scan_rules)):
            try:
                out[name] = fn(force)
            except Exception as e:  # one market failing never stops the other
                out[name] = {"error": f"{type(e).__name__}: {e}"[:160]}
        return out
    finally:
        _poll_lock.release()


def _safe_poll():
    try:
        poll()
    except Exception:
        pass


def start_poller(interval: float = POLL_SECONDS) -> None:
    """Background polling while the worker runs (idempotent; no-op in fixtures mode)."""
    if config.MODE == "fixtures" or _state["poller"]:
        return
    _state.update(poller=True, started=time.time())

    def loop():
        time.sleep(15)  # let the worker warm the ticker universe first
        while True:
            _safe_poll()
            time.sleep(interval)

    threading.Thread(target=loop, daemon=True, name="alerts-poller").start()


# ---------------------------------------------------------------- read side / routes

def items(since: int = 0, unread: bool = False, high: bool = False, source: str | None = None, limit: int = 300) -> dict:
    watch = _watch()
    by_entity: dict[str, list[str]] = {}
    for w in watch:
        if w["entity"]:
            by_entity.setdefault(w["entity"], []).append(w["ticker"])
    rules = _rules()
    ents = [*by_entity, *(_rule_entity(rule) for rule in rules)]
    out, unread_count = [], 0
    if ents:
        marks = ",".join("?" * len(ents))
        where, params = [f"entity IN ({marks})", "hidden=0"], list(ents)
        unread_count = store.one(f"SELECT COUNT(*) AS n FROM alert_item WHERE {' AND '.join(where)} AND read=0", params)["n"]
        if since:
            where.append("id > ?")
            params.append(since)
        if unread:
            where.append("read=0")
        if high:
            where.append("importance='high'")
        if source:
            where.append("source=?")
            params.append(source.upper())
        rows = store.rows(f"SELECT * FROM alert_item WHERE {' AND '.join(where)} ORDER BY filed_date DESC, filed DESC, id DESC LIMIT ?",
                          (*params, max(1, min(int(limit), 2000))))
        for r in rows:
            tks = by_entity.get(r["entity"]) or [r["ticker"]]
            out.append({"id": r["id"], "ticker": tks[0], "tickers": tks, "company": r["company"], "source": r["source"],
                        "category": r["category"], "type": r["type"], "subject": r["subject"], "filed": r["filed"],
                        "delivered": r["filed_date"], "link": r["link"], "version": r["version"], "importance": r["importance"],
                        "read": bool(r["read"]), "backfill": bool(r["backfill"]), "first_seen_at": r["first_seen_at"]})
    status = {"cvm": json.loads(store.kv_get("alerts:cvm") or "{}"), "sec": json.loads(store.kv_get("alerts:sec") or "{}"),
              "tickers": [{k: w[k] for k in ("ticker", "market", "entity", "name", "last_error")} | {"primed": bool(w["primed"])}
                          for w in watch],
              "poller": _state["poller"], "note": NOTE}
    return {"items": out, "unread_count": unread_count, "watch": [w["ticker"] for w in watch], "status": status, "rules": rules}


def mark_read(ids, read: bool = True) -> dict:
    conn = _db()
    with conn:
        if ids == "all":
            n = conn.execute("UPDATE alert_item SET read=? WHERE read<>?", (int(read), int(read))).rowcount
        elif isinstance(ids, list):
            clean = [int(i) for i in ids if (isinstance(i, int) and not isinstance(i, bool)) or (isinstance(i, str) and i.isdigit())][:5000]
            n = conn.execute(f"UPDATE alert_item SET read=? WHERE id IN ({','.join('?' * len(clean))})",
                             (int(read), *clean)).rowcount if clean else 0
        else:
            raise ValueError('ids must be a list of alert ids or "all"')
    return {"ok": True, "updated": n}


def h_list(q):
    return items(since=int(q.get("since") or 0), unread=q.get("unread") in ("1", "true"), high=q.get("importance") == "high",
                 source=q.get("source") or None, limit=int(q.get("limit") or 300))


ROUTES_GET = [(r"^/api/alerts$", h_list)]
ROUTES_POST = [
    (r"^/api/alerts/rules$", change_rule),
    (r"^/api/alerts/watch$", lambda body: set_watch(body.get("tickers") or [])),
    (r"^/api/alerts/read$", lambda body: mark_read(body.get("ids"), bool(body.get("read", True)))),
    (r"^/api/alerts/poll$", lambda body: poll(force=True, wait=90)),  # UI "Atualizar": waits for a running round
]
