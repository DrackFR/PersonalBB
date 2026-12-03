"""RMS: research management — the user's research documents and the custom data fields (UD_*) kept per security.

Contract: docs/rms.md (tables, routes, JSON shapes). This module owns the store; rmssearch.py (search, trends,
synonyms), rmsoffice.py (Office / e-mail import, inbox folder, .docx export), rmsviews.py (idea pipeline, tearsheet,
idea lifecycle, portfolio weights, missed opportunities) and rmsask.py (ASK thesis pack) read it through the helpers
below.

Documents (rms_doc). A research document is a note, model, thesis note, recommendation update, earnings note… written
here or captured from a file (Word, e-mail, OneNote web archive, PDF, PowerPoint, Excel, Markdown). Its body is
markdown-lite (the same subset the UI renders for TESE). Tickers are upper-case, the first one is the primary
security; tags are lower-case labels. Every save keeps the previous text in rms_doc_version, so the history of a note
can be read back. rms_fts indexes title, body, tickers, tags and the text of the attachments (FTS5 when the SQLite
build has it; rmssearch falls back to LIKE otherwise).

Custom data fields (rms_field_def, rms_field_value). A field is a mnemonic UD_<SET>_<NAME> (built-in set
UD_BUYSIDE_EQ_…: idea stage, recommendation, base / bull / bear target, thesis, theme, analyst, dates, ESG) or one the
user defines. Values are never overwritten: each change is a new row with the date it takes effect (as_of), so
"days in stage", "price change since the recommendation", the thesis evolution and the target-price step lines of the
lifecycle chart are read from the history. Setting a field to the value it already has adds nothing (a stage does not
restart its clock).

Everything here is personal data (ai_exposure: PERSONAL).

Data snapshot ("powered by data"). snapshot(ticker) gathers, softly, what the terminal already knows of a security:
last close and its date, 1-day and year-to-date change (price_path bars), name / currency / sector (security and
company cache), market cap, P/E, EV/EBITDA, dividend yield (cached brapi Pro record, then the cached Yahoo
quoteSummary; a live Yahoo read only for GET /api/rms/snapshot), consensus target and analyst count, and the current
UD fields. A document freezes it for its tickers when it is created and when it is published (in parallel, with a
short timeout; a failure leaves an {error} entry and never blocks the save).

POST /api/rms answers (op → result): create / update / archive / pin / duplicate / restore_version → {ok, doc};
delete → {ok, deleted}; comment / comment_edit / comment_resolve → {ok, comment, comments}; comment_delete → {ok,
deleted: [ids], comments}; attach → {ok, attachment}; detach → {ok, deleted}; fields → {ok, ticker, changed, skipped,
current}; field_undo → {ok, deleted, ticker, field, current}; field_def → {ok, def}; field_def_delete → {ok, deleted,
values_deleted}; kpi → {ok, kpi}; kpi_delete → {ok, deleted}; search_save → {ok, search}; search_delete → {ok,
deleted}; alerts_seen → {ok, updated}; detect → {ok, tickers}; defaults → {ok, defaults}. A missing id raises NotFound
(a LookupError answered 404); a stale base_version raises Conflict (a ValueError answered 409, "conflito / conflict").
"""

import hashlib
import importlib
import json
import math
import os
import re
import sqlite3
import threading
import time
import unicodedata
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date

from . import config, store
from .net import now_iso

# ---------------------------------------------------------------- constants (shared with the other rms* modules)

FIELD_SET = "BUYSIDE_EQ"
PREFIX = f"UD_{FIELD_SET}_"
F_STAGE = PREFIX + "IDEA_STAGE"
F_REC = PREFIX + "REC"
F_TARGET = PREFIX + "TARGET_PX"
F_BULL = PREFIX + "BULL_TARGET"
F_BEAR = PREFIX + "BEAR_TARGET"
F_THESIS = PREFIX + "THESIS"
F_THEME = PREFIX + "THEME"
F_ANALYST = PREFIX + "ANALYST"
F_INIT_DATE = PREFIX + "INIT_DATE"
F_MODEL_DATE = PREFIX + "LAST_MODEL_DATE"
F_CONVICTION = PREFIX + "CONVICTION"
F_CATALYSTS = PREFIX + "CATALYSTS"
F_RISKS = PREFIX + "RISKS"
F_ESG_INTERNAL = PREFIX + "ESG_INTERNAL"
F_ESG_MSCI = PREFIX + "ESG_MSCI"
F_ESG_SUST = PREFIX + "ESG_SUSTAINALYTICS"
F_ESG_OTHER = PREFIX + "ESG_SCORE"
F_PEERS = PREFIX + "PEER_GROUP"
F_UNIVERSE = PREFIX + "FACTOR_UNIVERSE"

FIELD_RE = re.compile(r"^UD_[A-Z0-9]+(?:_[A-Z0-9]+)+$")
TICKER_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-^=]{0,24}$")
KINDS = ("text", "longtext", "number", "price", "percent", "date", "enum", "tickers")

# Idea stages, in pipeline order (the group label is "<order>. <key>"). Colours are design tokens of tokens.css
# (the UI maps the token name; the hex is the dark-theme reference value of the screen being replicated).
STAGES = [
    {"value": "IDEA", "order": 1, "label_pt": "Ideia", "label_en": "Idea", "color": "stage-idea"},
    {"value": "WIP", "order": 2, "label_pt": "Em análise", "label_en": "Work in progress", "color": "stage-wip"},
    {"value": "ACTIVE", "order": 3, "label_pt": "Ativa", "label_en": "Active", "color": "stage-active"},
    {"value": "APPROVED", "order": 4, "label_pt": "Aprovada", "label_en": "Approved", "color": "stage-approved"},
    {"value": "INVESTED", "order": 5, "label_pt": "Investida", "label_en": "Invested", "color": "stage-invested"},
    {"value": "EXITED", "order": 6, "label_pt": "Encerrada", "label_en": "Exited", "color": "stage-exited"},
    {"value": "PASSED", "order": 7, "label_pt": "Descartada", "label_en": "Passed", "color": "stage-passed"},
]
STAGE_ORDER = {s["value"]: s["order"] for s in STAGES}
RECS = [
    {"value": "Buy", "order": 1, "label_pt": "Compra", "label_en": "Buy", "color": "up"},
    {"value": "Add", "order": 2, "label_pt": "Aumentar", "label_en": "Add", "color": "up"},
    {"value": "Hold", "order": 3, "label_pt": "Manter", "label_en": "Hold", "color": "neutral"},
    {"value": "Reduce", "order": 4, "label_pt": "Reduzir", "label_en": "Reduce", "color": "down"},
    {"value": "Sell", "order": 5, "label_pt": "Venda", "label_en": "Sell", "color": "down"},
]
REC_SIGN = {"Buy": 1, "Add": 1, "Hold": 0, "Reduce": -1, "Sell": -1}
DOC_TYPES = {  # key: (pt, en)
    "note": ("Nota", "Note"),
    "new_idea": ("Nova ideia", "New Idea"),
    "thesis": ("Nota de tese", "Thesis Note"),
    "initiation": ("Início de cobertura", "Initiation"),
    "rec_update": ("Atualização de recomendação", "Recommendation Update"),
    "earnings": ("Resultado", "Earnings"),
    "event_driven": ("Evento", "Event Driven"),
    "model": ("Modelo da empresa", "Company Model"),
    "kpi_update": ("Atualização de KPIs", "KPI Update"),
    "meeting": ("Reunião", "Meeting"),
    "engagement": ("Engajamento ESG", "ESG Engagement"),
    "risk_review": ("Revisão de risco", "Risk Review"),
    "post_mortem": ("Pós-morte", "Post-mortem"),
    "price_update": ("Atualização de preço", "Price Update"),
    "email": ("E-mail", "E-mail"),
    "other": ("Outro", "Other"),
}
STATUSES = ("draft", "published", "archived")

_ESG_MSCI = ["AAA", "AA", "A", "BBB", "BB", "B", "CCC"]


def _opts(values, colors=None):
    return [{"value": v, "order": i + 1, "label_pt": v, "label_en": v, **({"color": colors[i]} if colors else {})}
            for i, v in enumerate(values)]


# field, label_pt, label_en, kind, options, unit — the built-in set (rms_field_def.builtin = 1, cannot be deleted)
BUILTIN_FIELDS = [
    (F_STAGE, "Estágio da ideia", "Idea Stage", "enum", STAGES, None),
    (F_REC, "Recomendação", "Recommendation", "enum", RECS, None),
    (F_TARGET, "Preço-alvo (base)", "Base Target Price", "price", None, None),
    (F_BULL, "Alvo otimista", "Bull Target", "price", None, None),
    (F_BEAR, "Alvo pessimista", "Bear Target", "price", None, None),
    (F_THESIS, "Tese de investimento", "Investment Thesis", "longtext", None, None),
    (F_THEME, "Tema de investimento", "Investment Theme", "text", None, None),
    (F_ANALYST, "Analista", "Analyst Name", "text", None, None),
    (F_INIT_DATE, "Início da cobertura", "Initiation Date", "date", None, None),
    (F_MODEL_DATE, "Último modelo", "Last Model Date", "date", None, None),
    (F_CONVICTION, "Convicção", "Conviction", "enum", _opts(["1", "2", "3", "4", "5"]), None),
    (F_CATALYSTS, "Catalisadores", "Catalysts", "longtext", None, None),
    (F_RISKS, "Riscos", "Key Risks", "longtext", None, None),
    (F_ESG_INTERNAL, "ESG interno", "ESG Internal", "enum", _opts(["Leading", "Average", "Lagging"], ["up", "neutral", "down"]), None),
    (F_ESG_MSCI, "ESG MSCI (nota)", "ESG MSCI rating", "enum", _opts(_ESG_MSCI), None),
    (F_ESG_SUST, "ESG Sustainalytics (risco)", "ESG Sustainalytics risk", "number", None, None),
    (F_ESG_OTHER, "ESG nota (terceiro)", "ESG score (3rd party)", "number", None, None),
    (F_PEERS, "Grupo de pares", "Peer Group", "tickers", None, None),
    (F_UNIVERSE, "Universo de fatores", "Factor Universe", "text", None, None),
]
BUILTIN = {f[0] for f in BUILTIN_FIELDS}

# Caps (a manual document is refused past them; an imported one is trimmed)
MAX_TITLE = 300
MAX_BODY = 1_000_000          # characters of markdown
MAX_TICKERS = 30
MAX_TAGS = 20
MAX_ATTACHMENT = 25 * 1024 * 1024
MAX_ATTACHMENTS_PER_DOC = 100
MAX_VERSIONS = 100            # previous versions kept per document (oldest dropped)
MAX_DOCS = 100_000
MAX_COMMENT = 10_000
MAX_COMMENTS_PER_DOC = 2_000
MAX_SEARCHES = 200
MAX_KPIS = 20_000
MAX_USER_FIELDS = 200
SNAPSHOT_TIMEOUT = 6.0        # seconds for the data snapshot of one save (all tickers in parallel)
SNAPSHOT_MAX = 10             # tickers frozen per document
FREEZE_ON_SAVE = True         # tests of other modules may turn the snapshot off
DEFAULTS_KEY = "rms.defaults"


class NotFound(LookupError):
    """A missing id. app._run answers 404 with {error} (status/payload, like mcp.HttpError)."""

    def __init__(self, message: str):
        super().__init__(message)
        self.status = 404
        self.payload = {"error": message}


class Conflict(ValueError):
    """base_version is not the document's current version: answered 409 {error, conflict, version}."""

    def __init__(self, message: str, version: int):
        super().__init__(message)
        self.status = 409
        self.payload = {"error": message, "conflict": True, "version": version}


def _iso_day(x, name: str) -> str | None:
    if x is None or not str(x).strip():
        return None
    try:
        d = date.fromisoformat(str(x).strip()[:10])
    except ValueError:
        raise ValueError(f"{name}: data AAAA-MM-DD / date YYYY-MM-DD") from None
    if not 1900 <= d.year <= 2200:
        raise ValueError(f"{name}: data fora do intervalo / date out of range")
    return d.isoformat()

# ---------------------------------------------------------------- schema

SCHEMA = """
CREATE TABLE IF NOT EXISTS rms_doc (
  id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '',
  doc_type TEXT NOT NULL DEFAULT 'note', template TEXT, tickers TEXT NOT NULL DEFAULT '[]',
  tags TEXT NOT NULL DEFAULT '[]', topics TEXT NOT NULL DEFAULT '[]', team TEXT, owner TEXT, community TEXT,
  status TEXT NOT NULL DEFAULT 'published', pinned INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL DEFAULT 'manual',
  source_name TEXT, source_sha TEXT, doc_date TEXT NOT NULL, snapshot TEXT, fields_set TEXT,
  version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_rms_doc_date ON rms_doc(doc_date);
CREATE INDEX IF NOT EXISTS ix_rms_doc_sha ON rms_doc(source_sha);
CREATE TABLE IF NOT EXISTS rms_doc_ticker (
  doc_id INTEGER NOT NULL, ticker TEXT NOT NULL, ord INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (doc_id, ticker));
CREATE INDEX IF NOT EXISTS ix_rms_doc_ticker_t ON rms_doc_ticker(ticker);
CREATE TABLE IF NOT EXISTS rms_doc_version (
  doc_id INTEGER NOT NULL, version INTEGER NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, doc_type TEXT,
  tickers TEXT, tags TEXT, saved_at TEXT NOT NULL, PRIMARY KEY (doc_id, version));
CREATE TABLE IF NOT EXISTS rms_attachment (
  id INTEGER PRIMARY KEY AUTOINCREMENT, doc_id INTEGER NOT NULL, name TEXT NOT NULL, mime TEXT, size INTEGER,
  sha256 TEXT NOT NULL, text TEXT, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_rms_attachment_doc ON rms_attachment(doc_id);
CREATE TABLE IF NOT EXISTS rms_comment (
  id INTEGER PRIMARY KEY AUTOINCREMENT, doc_id INTEGER NOT NULL, parent_id INTEGER, author TEXT, body TEXT NOT NULL,
  quote TEXT, resolved INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_rms_comment_doc ON rms_comment(doc_id);
CREATE TABLE IF NOT EXISTS rms_field_def (
  field TEXT PRIMARY KEY, label_pt TEXT NOT NULL, label_en TEXT NOT NULL, kind TEXT NOT NULL, options TEXT,
  unit TEXT, builtin INTEGER NOT NULL DEFAULT 0, ordinal INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rms_field_value (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ticker TEXT NOT NULL, field TEXT NOT NULL, value TEXT, as_of TEXT NOT NULL,
  set_at TEXT NOT NULL, author TEXT, doc_id INTEGER, source TEXT NOT NULL DEFAULT 'manual', comment TEXT);
CREATE INDEX IF NOT EXISTS ix_rms_field_value ON rms_field_value(ticker, field, as_of);
CREATE INDEX IF NOT EXISTS ix_rms_field_value_f ON rms_field_value(field);
CREATE TABLE IF NOT EXISTS rms_kpi (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ticker TEXT NOT NULL, name TEXT NOT NULL, period TEXT NOT NULL,
  expected REAL, actual REAL, consensus REAL, unit TEXT, comment TEXT, doc_id INTEGER,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_rms_kpi_ticker ON rms_kpi(ticker);
CREATE TABLE IF NOT EXISTS rms_search (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, query TEXT NOT NULL, alert INTEGER NOT NULL DEFAULT 0,
  last_doc_id INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
"""
# rms_fts.stamp (not searchable) records what a row was built from: the document's updated_at plus its attachments'
# count and newest id. ensure_index() compares it with rms_doc before every search, so rows replaced behind this
# module's back (a cloud-sync version, a restore) are re-indexed instead of searched stale.
FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS rms_fts USING fts5(title, body, tickers, tags, extra, stamp UNINDEXED,
  tokenize='unicode61 remove_diacritics 2');
"""
_STAMP_SQL = ("d.updated_at || '|' || (SELECT count(*) || ':' || ifnull(max(a.id), 0) FROM rms_attachment a "
              "WHERE a.doc_id = d.id)")

_ready: set[int] = set()
_lock = threading.Lock()
_fts: dict = {"ok": None}


def fts_available() -> bool:
    if _fts["ok"] is None:
        try:
            sqlite3.connect(":memory:").execute("CREATE VIRTUAL TABLE t USING fts5(x)")
            _fts["ok"] = True
        except sqlite3.OperationalError:
            _fts["ok"] = False
    return _fts["ok"]


def _db():
    conn = store.db()
    if id(conn) not in _ready:
        with _lock:
            conn.executescript(SCHEMA)
            if fts_available():
                cols = [r[1] for r in conn.execute("PRAGMA table_info(rms_fts)").fetchall()]
                if cols and "stamp" not in cols:  # an index from before the stamp column: rebuilt by ensure_index()
                    conn.execute("DROP TABLE rms_fts")
                conn.executescript(FTS_SCHEMA)
            _seed_fields(conn)
            _ready.add(id(conn))
    return conn


def db():
    """The store connection with the RMS tables in place (for rmssearch / rmsoffice / rmsviews / rmsask)."""
    return _db()


def _seed_fields(conn) -> None:
    now = now_iso()
    with conn:
        for i, (f, pt, en, kind, options, unit) in enumerate(BUILTIN_FIELDS):
            conn.execute(
                "INSERT INTO rms_field_def (field, label_pt, label_en, kind, options, unit, builtin, ordinal, created_at) "
                "VALUES (?,?,?,?,?,?,1,?,?) ON CONFLICT(field) DO UPDATE SET label_pt=excluded.label_pt, "
                "label_en=excluded.label_en, kind=excluded.kind, options=excluded.options, unit=excluded.unit, "
                "builtin=1, ordinal=excluded.ordinal",
                (f, pt, en, kind, json.dumps(options, ensure_ascii=False) if options else None, unit, i + 1, now))


def today() -> str:
    from .salt import today_brt
    return today_brt()


def _j(s, default):
    if s in (None, ""):
        return default
    try:
        return json.loads(s)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------- prices (same path as TESE / DECI / SALT)

def price_path(ticker: str, prices_fn=None) -> dict:
    """{last, date, source, bars: [(date, close, adj_close)]}; prices_fn(ticker) -> h_prices-shaped dict (tests)."""
    from .thesis import price_path as _pp
    return _pp(ticker, prices_fn)


def close_on(bars, day: str):
    """(date, close) of the last bar on or before `day`, else the first bar after it; None without bars."""
    best = None
    for d, c, _a in bars:
        if d <= day:
            best = (d, c)
        else:
            return best or (d, c)
    return best


# ---------------------------------------------------------------- field definitions and values

def field_defs() -> list[dict]:
    """Every field definition, built-in first, in display order."""
    conn = _db()
    rows = store.rows("SELECT * FROM rms_field_def ORDER BY builtin DESC, ordinal, field")
    if not BUILTIN <= {r["field"] for r in rows}:  # table replaced since _db() seeded it: seed again
        _seed_fields(conn)
        rows = store.rows("SELECT * FROM rms_field_def ORDER BY builtin DESC, ordinal, field")
    out = []
    for r in rows:
        r["options"] = _j(r["options"], None)
        r["builtin"] = bool(r["builtin"])
        out.append(r)
    return out


def field_def(field: str) -> dict | None:
    conn = _db()
    r = store.one("SELECT * FROM rms_field_def WHERE field=?", (field,))
    if not r and field in BUILTIN:
        # rms_field_def was replaced after _db() seeded this connection (a cloud-sync version or a restore swaps whole
        # tables): the built-in definitions always exist, so put them back rather than call the field unknown
        _seed_fields(conn)
        r = store.one("SELECT * FROM rms_field_def WHERE field=?", (field,))
    if r:
        r["options"] = _j(r["options"], None)
        r["builtin"] = bool(r["builtin"])
    return r


def _norm_ticker(t) -> str:
    s = str(t or "").strip().upper()
    if not TICKER_RE.match(s):
        raise ValueError(f"ticker inválido / invalid ticker: {t!r}")
    return s


def coerce(defn: dict, value):
    """Validate / normalise a value for its field kind; None or "" clears the field (stored as null)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    kind = defn["kind"]
    if kind in ("number", "price", "percent"):
        try:
            v = float(str(value).replace(",", ".")) if isinstance(value, str) else float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{defn['field']}: número / number") from None
        if v != v or v in (float("inf"), float("-inf")):
            raise ValueError(f"{defn['field']}: número / number")
        if kind == "price" and v < 0:
            raise ValueError(f"{defn['field']}: preço ≥ 0 / price ≥ 0")
        return v
    if kind == "date":
        s = str(value).strip()[:10]
        try:
            date.fromisoformat(s)
        except ValueError:
            raise ValueError(f"{defn['field']}: data AAAA-MM-DD / date YYYY-MM-DD") from None
        return s
    if kind == "enum":
        opts = defn.get("options") or []
        s = str(value).strip()
        for o in opts:
            if s.lower() == str(o["value"]).lower():
                return o["value"]
        raise ValueError(f"{defn['field']}: {', '.join(str(o['value']) for o in opts)}")
    if kind == "tickers":
        items = re.split(r"[\s,;]+", value) if isinstance(value, str) else list(value)
        out = []
        for it in items:
            if str(it).strip():
                t = _norm_ticker(it)
                if t not in out:
                    out.append(t)
        return out[:40] or None
    s = str(value).replace("\r\n", "\n").strip()
    cap = 20000 if kind == "longtext" else 300
    return s[:cap]


def field_current(ticker: str, fields=None) -> dict:
    """{field: {value, as_of, set_at, author, doc_id, source, id}} — the latest row of each field (by as_of, set_at, id);
    a field whose latest value is null is left out."""
    _db()
    t = ticker.upper()
    args: list = [t]
    extra = ""
    if fields:
        extra = f" AND field IN ({','.join('?' * len(fields))})"
        args += list(fields)
    out: dict = {}
    for r in store.rows(f"SELECT * FROM rms_field_value WHERE ticker=?{extra} ORDER BY field, as_of, set_at, id", args):
        out[r["field"]] = r
    res = {}
    for f, r in out.items():
        v = _j(r["value"], None)
        if v is None:
            continue
        res[f] = {"value": v, "as_of": r["as_of"], "set_at": r["set_at"], "author": r["author"],
                  "doc_id": r["doc_id"], "source": r["source"], "id": r["id"]}
    return res


def field_history(ticker: str, field: str | None = None) -> list[dict]:
    """Every value row of a ticker (optionally one field), oldest first, value decoded."""
    _db()
    args: list = [ticker.upper()]
    extra = ""
    if field:
        extra, args = " AND field=?", args + [field]
    rows = store.rows(f"SELECT * FROM rms_field_value WHERE ticker=?{extra} ORDER BY as_of, set_at, id", args)
    for r in rows:
        r["value"] = _j(r["value"], None)
    return rows


def since_current(ticker: str, field: str) -> dict | None:
    """When the field's current value took effect: the as_of of the first row of the latest run of equal values
    ({value, since, rows}); None when the field has no current value."""
    hist = [r for r in field_history(ticker, field)]
    if not hist or hist[-1]["value"] is None:
        return None
    cur = hist[-1]["value"]
    since = hist[-1]["as_of"]
    for r in reversed(hist):
        if r["value"] != cur:
            break
        since = r["as_of"]
    return {"value": cur, "since": since, "rows": len(hist)}


def tickers_with(field: str) -> list[str]:
    """Tickers whose current value of `field` is not null."""
    _db()
    ts = [r["ticker"] for r in store.rows("SELECT DISTINCT ticker FROM rms_field_value WHERE field=?", (field,))]
    return sorted(t for t in ts if field in field_current(t, [field]))


def field_set(ticker: str, values: dict, as_of: str | None = None, author: str | None = None,
              doc_id: int | None = None, source: str = "manual", comment: str | None = None) -> dict:
    """Set several fields of one ticker; a value equal to the current one is skipped (no new row).
    → {ticker, changed: [{field, old, new, id}], skipped: [field]}"""
    conn = _db()
    t = _norm_ticker(ticker)
    day = _iso_day(as_of, "as_of") or today()
    if values is None:
        values = {}
    if not isinstance(values, dict):
        raise ValueError("values: {CAMPO: valor} / values: {FIELD: value}")
    cur = field_current(t)
    changed, skipped = [], []
    now = now_iso()
    with conn:
        for f, raw in (values or {}).items():
            f = str(f).strip().upper()
            defn = field_def(f)
            if not defn:
                raise ValueError(f"campo desconhecido / unknown field: {f}")
            v = coerce(defn, raw)
            old = cur.get(f, {}).get("value")
            if v == old:
                skipped.append(f)
                continue
            c = conn.execute(
                "INSERT INTO rms_field_value (ticker, field, value, as_of, set_at, author, doc_id, source, comment) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (t, f, json.dumps(v, ensure_ascii=False) if v is not None else None, day, now, author, doc_id,
                 source, (comment or None) and str(comment)[:500]))
            changed.append({"field": f, "old": old, "new": v, "id": c.lastrowid})
    return {"ticker": t, "changed": changed, "skipped": skipped}




# ---------------------------------------------------------------- small validation helpers

def _id(x, name: str = "id") -> int:
    if isinstance(x, bool):
        raise ValueError(f"{name}: id inválido / invalid id")
    try:
        v = int(x)
    except (TypeError, ValueError):
        raise ValueError(f"{name}: id inválido / invalid id") from None
    if v <= 0:
        raise ValueError(f"{name}: id inválido / invalid id")
    return v


def _str(x, cap: int, name: str, required: bool = False, multiline: bool = False) -> str | None:
    if x is None:
        s = ""
    elif isinstance(x, (dict, list)):
        raise ValueError(f"{name}: texto / text")
    else:
        s = str(x).replace("\r\n", "\n").strip() if multiline else re.sub(r"\s+", " ", str(x)).strip()
    if len(s) > cap:
        raise ValueError(f"{name}: até {cap} caracteres / at most {cap} characters")
    if required and not s:
        raise ValueError(f"{name}: obrigatório / required")
    return s or None


def _num(x, name: str) -> float | None:
    if x is None or (isinstance(x, str) and not x.strip()):
        return None
    if isinstance(x, bool):
        raise ValueError(f"{name}: número / number")
    try:
        v = float(str(x).replace(",", ".")) if isinstance(x, str) else float(x)
    except (TypeError, ValueError):
        raise ValueError(f"{name}: número / number") from None
    if not math.isfinite(v) or abs(v) > 1e15:
        raise ValueError(f"{name}: número / number")
    return v


def _items(x) -> list[str]:
    if x in (None, ""):
        return []
    if isinstance(x, str):
        items = re.split(r"[,;\n]+", x)
    elif isinstance(x, (list, tuple)):
        items = list(x)
    else:
        raise ValueError("lista / list")
    return [re.sub(r"\s+", " ", str(i)).strip() for i in items if str(i).strip()]


def _like(s: str) -> str:
    return "%" + s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def defaults() -> dict:
    """The user's RMS defaults (kv rms.defaults): {owner, team} — owner/team of new documents and comments."""
    d = _j(store.kv_get(DEFAULTS_KEY), {}) or {}
    return {"owner": d.get("owner") or None, "team": d.get("team") or None}


def set_defaults(owner=..., team=...) -> dict:
    cur = defaults()
    if owner is not ...:
        cur["owner"] = _str(owner, 80, "owner")
    if team is not ...:
        cur["team"] = _str(team, 80, "team")
    store.kv_set(DEFAULTS_KEY, json.dumps(cur, ensure_ascii=False))
    return cur


# ---------------------------------------------------------------- documents

def _labels(x, cap: int = 20, upper: bool = False) -> list[str]:
    if x in (None, ""):
        return []
    items = re.split(r"[,;\n]+", x) if isinstance(x, str) else list(x)
    out = []
    for it in items:
        s = re.sub(r"\s+", " ", str(it)).strip().lstrip("#")
        s = s.upper() if upper else s.lower()
        s = s[:40]
        if s and s not in out:
            out.append(s)
    return out[:cap]


def _tickers(x) -> list[str]:
    out = []
    for s in _labels(x, cap=30, upper=True):
        s = s.replace(" ", "")
        if TICKER_RE.match(s) and s not in out:
            out.append(s)
    return out


def _clean_tickers(x, strict: bool) -> list[str]:
    """Tickers of a document: upper-case, unique, valid; strict (a manual document) refuses a bad one or more than
    MAX_TICKERS, otherwise they are dropped / trimmed."""
    out: list[str] = []
    for it in _items(x):
        s = it.upper().replace(" ", "")
        if not TICKER_RE.match(s):
            if strict:
                raise ValueError(f"ticker inválido / invalid ticker: {it!r}")
            continue
        if s not in out:
            out.append(s)
    if len(out) > MAX_TICKERS:
        if strict:
            raise ValueError(f"até {MAX_TICKERS} tickers / at most {MAX_TICKERS} tickers")
        out = out[:MAX_TICKERS]
    return out


def _clean_labels(x, name: str, strict: bool) -> list[str]:
    n = len({i.lstrip("#").lower() for i in _items(x)})
    if strict and n > MAX_TAGS:
        raise ValueError(f"{name}: até {MAX_TAGS} / at most {MAX_TAGS}")
    return _labels(x, cap=MAX_TAGS)


DOC_KEYS = ("title", "body", "doc_type", "template", "tickers", "tags", "topics", "team", "owner", "community",
            "status", "pinned", "source", "source_name", "source_sha", "doc_date")


def _clean_doc(doc, old: dict | None = None) -> dict:
    """Validated document columns, merged over `old` (a decoded row) for an update."""
    if not isinstance(doc, dict):
        raise ValueError("doc deve ser um objeto / doc must be an object")
    m = {k: (doc[k] if k in doc else (old or {}).get(k)) for k in DOC_KEYS}
    source = _str(m.get("source"), 60, "source") or "manual"
    strict = source == "manual"
    title = re.sub(r"\s+", " ", str(m.get("title") or "")).strip()
    if not title:
        raise ValueError("título obrigatório / title required")
    if len(title) > MAX_TITLE:
        if strict:
            raise ValueError(f"título: até {MAX_TITLE} caracteres / title: at most {MAX_TITLE} characters")
        title = title[:MAX_TITLE]
    body = m.get("body")
    if isinstance(body, (dict, list)):
        raise ValueError("body: texto / text")
    body = str(body or "").replace("\r\n", "\n")
    if len(body) > MAX_BODY:
        if strict:
            raise ValueError("texto maior que 1 MB / body larger than 1 MB")
        body = body[:MAX_BODY]
    dtype = str(m.get("doc_type") or "note").strip().lower()
    if dtype not in DOC_TYPES:
        raise ValueError(f"doc_type: {', '.join(DOC_TYPES)}")
    status = str(m.get("status") or "published").strip().lower()
    if status not in STATUSES:
        raise ValueError(f"status: {', '.join(STATUSES)}")
    sha = _str(m.get("source_sha"), 64, "source_sha")
    if sha and not re.fullmatch(r"[0-9a-fA-F]{64}", sha):
        raise ValueError("source_sha: sha256 hex")
    return {
        "title": title, "body": body, "doc_type": dtype, "template": _str(m.get("template"), 60, "template"),
        "tickers": _clean_tickers(m.get("tickers"), strict), "tags": _clean_labels(m.get("tags"), "tags", strict),
        "topics": _clean_labels(m.get("topics"), "topics", strict), "team": _str(m.get("team"), 80, "team"),
        "owner": _str(m.get("owner"), 80, "owner"), "community": _str(m.get("community"), 80, "community"),
        "status": status, "pinned": bool(m.get("pinned")), "source": source,
        "source_name": _str(m.get("source_name"), 300, "source_name"), "source_sha": sha.lower() if sha else None,
        "doc_date": _iso_day(m.get("doc_date"), "doc_date") or today(),
    }


def _clean_fields(x) -> dict:
    """doc.fields {TICKER: {FIELD: value}} → validated and coerced (raises before anything is written)."""
    if x in (None, "", {}):
        return {}
    if not isinstance(x, dict):
        raise ValueError("fields: {TICKER: {CAMPO: valor}} / fields: {TICKER: {FIELD: value}}")
    if len(x) > MAX_TICKERS:
        raise ValueError(f"fields: até {MAX_TICKERS} tickers / at most {MAX_TICKERS} tickers")
    out: dict = {}
    for t, vals in x.items():
        t = _norm_ticker(t)
        if not isinstance(vals, dict):
            raise ValueError(f"fields.{t}: {{CAMPO: valor}} / {{FIELD: value}}")
        if len(vals) > 60:
            raise ValueError(f"fields.{t}: até 60 campos / at most 60 fields")
        row = out.setdefault(t, {})
        for f, v in vals.items():
            f = str(f).strip().upper()
            defn = field_def(f)
            if not defn:
                raise ValueError(f"campo desconhecido / unknown field: {f}")
            row[f] = coerce(defn, v)
    return {t: v for t, v in out.items() if v}


def _with_field_tickers(tickers: list[str], req: dict) -> list[str]:
    out = list(tickers)
    for t in req:
        if t not in out and len(out) < MAX_TICKERS:
            out.append(t)
    return out


def _apply_fields(doc_id: int, status: str, day: str, owner, fields_set: list, req: dict) -> list:
    """fields_set after a save: the requested values are kept as pending entries while the document is not
    published; on a published document every pending value is set (field_set, source "note", as_of = doc_date) and
    the changes are recorded ({ticker, field, old, new, id}). A value equal to the current one adds nothing."""
    pend: dict = {}
    done = []
    for e in fields_set or []:
        if isinstance(e, dict) and e.get("pending"):
            pend[(e.get("ticker"), e.get("field"))] = e.get("new")
        elif isinstance(e, dict):
            done.append(e)
    for t, vals in req.items():
        for f, v in vals.items():
            pend[(t, f)] = v
    if status != "published":
        return done + [{"ticker": t, "field": f, "new": v, "pending": True} for (t, f), v in pend.items()]
    by_t: dict = {}
    for (t, f), v in pend.items():
        if t and f:
            by_t.setdefault(t, {})[f] = v
    for t, vals in by_t.items():
        try:
            r = field_set(t, vals, as_of=day, author=owner, doc_id=doc_id, source="note")
        except ValueError as e:  # a field deleted since the draft was saved: keep it pending, say why
            done += [{"ticker": t, "field": f, "new": v, "pending": True, "error": str(e)[:200]} for f, v in vals.items()]
            continue
        done += [{"ticker": t, **ch} for ch in r["changed"]]
    return done


def _row(doc_id) -> dict:
    _db()
    did = _id(doc_id)
    r = store.one("SELECT * FROM rms_doc WHERE id=?", (did,))
    if not r:
        raise NotFound(f"documento {did} não encontrado / document {did} not found")
    return r


def _decoded(r: dict) -> dict:
    d = dict(r)
    for k in ("tickers", "tags", "topics"):
        d[k] = _j(r.get(k), [])
    return d


def _freeze(tickers, prices_fn=None) -> dict:
    """{TICKER: frozen snapshot | {error}} for up to SNAPSHOT_MAX tickers, in parallel, within SNAPSHOT_TIMEOUT s."""
    ts = list(dict.fromkeys(tickers or []))[:SNAPSHOT_MAX]
    if not ts or not FREEZE_ON_SAVE:
        return {}
    out: dict = {}
    try:
        pool = ThreadPoolExecutor(max_workers=len(ts), thread_name_prefix="rms-freeze")
        futs = {pool.submit(snapshot, t, prices_fn, live=False, timeout=max(0.5, SNAPSHOT_TIMEOUT - 0.5)): t for t in ts}
        wait(futs, timeout=SNAPSHOT_TIMEOUT)
        pool.shutdown(wait=False, cancel_futures=True)
    except RuntimeError:  # interpreter shutting down: no snapshot, the save goes on
        return {}
    for f, t in futs.items():
        if not f.done():
            out[t] = {"error": "tempo esgotado / timed out"}
            continue
        try:
            s = f.result()
        except Exception as e:  # noqa: BLE001 — a snapshot never blocks a save
            out[t] = {"error": f"{e}"[:200]}
            continue
        out[t] = {k: s.get(k) for k in FROZEN_KEYS}
        if s.get("errors"):
            out[t]["errors"] = s["errors"]
    return out


def _snapshot_arg(x):
    """doc.snapshot: a dict is kept as given (≤ 200 kB), False skips the freeze, anything else freezes."""
    if x is False:
        return False
    if isinstance(x, dict) and x:
        s = json.dumps(x, ensure_ascii=False)
        if len(s) > 200_000:
            raise ValueError("snapshot grande demais / snapshot too large")
        return x
    return None


def create_doc(doc: dict, prices_fn=None) -> dict:
    """Insert a document → its full shape (get_doc). Required: title; defaults: doc_type note, status published,
    doc_date today, source manual, owner/team from the RMS defaults. doc.fields {TICKER: {FIELD: value}} are set with
    the document when it is published (kept pending in a draft); the data snapshot of its tickers is frozen."""
    conn = _db()
    if not isinstance(doc, dict):
        raise ValueError("doc deve ser um objeto / doc must be an object")
    d = dict(doc)
    dflt = defaults()
    for k in ("owner", "team"):
        if not d.get(k) and dflt.get(k):
            d[k] = dflt[k]
    c = _clean_doc(d)
    req = _clean_fields(doc.get("fields"))
    c["tickers"] = _with_field_tickers(c["tickers"], req)
    snap_arg = _snapshot_arg(doc.get("snapshot"))
    if store.one("SELECT COUNT(*) AS n FROM rms_doc")["n"] >= MAX_DOCS:
        raise ValueError(f"limite de {MAX_DOCS} documentos / at most {MAX_DOCS} documents")
    now = now_iso()
    with conn:
        cur = conn.execute(
            "INSERT INTO rms_doc (title, body, doc_type, template, tickers, tags, topics, team, owner, community, status, "
            "pinned, source, source_name, source_sha, doc_date, snapshot, fields_set, version, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,NULL,1,?,?)",
            (c["title"], c["body"], c["doc_type"], c["template"], json.dumps(c["tickers"]),
             json.dumps(c["tags"], ensure_ascii=False), json.dumps(c["topics"], ensure_ascii=False), c["team"],
             c["owner"], c["community"], c["status"], 1 if c["pinned"] else 0, c["source"], c["source_name"],
             c["source_sha"], c["doc_date"], now, now))
        did = cur.lastrowid
        conn.executemany("INSERT INTO rms_doc_ticker (doc_id, ticker, ord) VALUES (?,?,?)",
                         [(did, t, i) for i, t in enumerate(c["tickers"])])
    fs = _apply_fields(did, c["status"], c["doc_date"], c["owner"], [], req)
    snap = snap_arg if isinstance(snap_arg, dict) else (None if snap_arg is False else _freeze(c["tickers"], prices_fn))
    with conn:
        conn.execute("UPDATE rms_doc SET snapshot=?, fields_set=? WHERE id=?",
                     (json.dumps(snap, ensure_ascii=False) if snap else None,
                      json.dumps(fs, ensure_ascii=False) if fs else None, did))
    reindex(did)
    return get_doc(did)


def update_doc(doc_id: int, doc: dict, base_version=None, prices_fn=None) -> dict:
    """Change a document (only the keys given). The previous title/body/type/tickers/tags go into rms_doc_version
    when they change; the version goes up by one. base_version ≠ current version → Conflict. Publishing a draft
    sets its pending fields and freezes a new snapshot; new tickers get theirs."""
    conn = _db()
    old = _row(doc_id)
    did = old["id"]
    if base_version not in (None, ""):
        try:
            bv = int(base_version)
        except (TypeError, ValueError):
            raise ValueError("base_version: inteiro / integer") from None
        if bv != old["version"]:
            raise Conflict(f"conflito / conflict: o documento mudou (versão {old['version']}, editada a partir da "
                           f"{bv}) / the document changed (version {old['version']}, edited from {bv})", old["version"])
    if not isinstance(doc, dict):
        raise ValueError("doc deve ser um objeto / doc must be an object")
    o = _decoded(old)
    c = _clean_doc(doc, o)
    req = _clean_fields(doc.get("fields"))
    c["tickers"] = _with_field_tickers(c["tickers"], req)
    snap_arg = _snapshot_arg(doc.get("snapshot"))
    publishing = old["status"] != "published" and c["status"] == "published"
    old_fs = _j(old.get("fields_set"), []) or []
    text_changed = any(c[k] != o[k] for k in ("title", "body", "doc_type", "tickers", "tags"))
    changed = text_changed or any(c[k] != (bool(o[k]) if k == "pinned" else o[k]) for k in DOC_KEYS)
    has_pending = any(isinstance(e, dict) and e.get("pending") for e in old_fs)
    if not changed and not req and not isinstance(snap_arg, dict) and not (publishing and has_pending):
        return get_doc(did)
    now = now_iso()
    with conn:
        if text_changed:
            conn.execute("INSERT OR REPLACE INTO rms_doc_version (doc_id, version, title, body, doc_type, tickers, tags, "
                         "saved_at) VALUES (?,?,?,?,?,?,?,?)",
                         (did, old["version"], old["title"], old["body"], old["doc_type"], old["tickers"], old["tags"],
                          old["updated_at"]))
            conn.execute("DELETE FROM rms_doc_version WHERE doc_id=? AND version NOT IN (SELECT version FROM "
                         "rms_doc_version WHERE doc_id=? ORDER BY version DESC LIMIT ?)", (did, did, MAX_VERSIONS))
        conn.execute(
            "UPDATE rms_doc SET title=?, body=?, doc_type=?, template=?, tickers=?, tags=?, topics=?, team=?, owner=?, "
            "community=?, status=?, pinned=?, source=?, source_name=?, source_sha=?, doc_date=?, version=version+1, "
            "updated_at=? WHERE id=?",
            (c["title"], c["body"], c["doc_type"], c["template"], json.dumps(c["tickers"]),
             json.dumps(c["tags"], ensure_ascii=False), json.dumps(c["topics"], ensure_ascii=False), c["team"],
             c["owner"], c["community"], c["status"], 1 if c["pinned"] else 0, c["source"], c["source_name"],
             c["source_sha"], c["doc_date"], now, did))
        if c["tickers"] != o["tickers"]:
            conn.execute("DELETE FROM rms_doc_ticker WHERE doc_id=?", (did,))
            conn.executemany("INSERT INTO rms_doc_ticker (doc_id, ticker, ord) VALUES (?,?,?)",
                             [(did, t, i) for i, t in enumerate(c["tickers"])])
    fs = _apply_fields(did, c["status"], c["doc_date"], c["owner"], old_fs, req)
    snap = _j(old.get("snapshot"), None)
    if isinstance(snap_arg, dict):
        snap = snap_arg
    elif snap_arg is not False:
        if publishing:
            snap = _freeze(c["tickers"], prices_fn) or snap
        else:
            new = [t for t in c["tickers"] if t not in (snap or {})]
            if new and len(snap or {}) < SNAPSHOT_MAX:
                snap = {**(snap or {}), **_freeze(new[:SNAPSHOT_MAX - len(snap or {})], prices_fn)}
    with conn:
        conn.execute("UPDATE rms_doc SET snapshot=?, fields_set=? WHERE id=?",
                     (json.dumps(snap, ensure_ascii=False) if snap else None,
                      json.dumps(fs, ensure_ascii=False) if fs else None, did))
    reindex(did)
    return get_doc(did)


def _drop_files(shas) -> None:
    """Delete attachment files no row uses any more."""
    folder = files_dir()
    for sha in set(shas):
        if not re.fullmatch(r"[0-9a-f]{64}", sha or ""):
            continue
        if store.one("SELECT 1 AS x FROM rms_attachment WHERE sha256=? LIMIT 1", (sha,)):
            continue
        try:
            (folder / sha).unlink(missing_ok=True)
        except OSError:
            pass  # a locked file stays; it is only bytes nobody points to


def delete_doc(doc_id) -> dict:
    """Delete a document with its tickers, versions, comments and attachments (files no other row uses go too).
    Field values and KPI rows it set stay (history), unlinked from it."""
    conn = _db()
    did = _row(doc_id)["id"]
    shas = [a["sha256"] for a in store.rows("SELECT sha256 FROM rms_attachment WHERE doc_id=?", (did,))]
    with conn:
        for tbl in ("rms_doc_ticker", "rms_doc_version", "rms_comment", "rms_attachment"):
            conn.execute(f"DELETE FROM {tbl} WHERE doc_id=?", (did,))
        conn.execute("UPDATE rms_field_value SET doc_id=NULL WHERE doc_id=?", (did,))
        conn.execute("UPDATE rms_kpi SET doc_id=NULL WHERE doc_id=?", (did,))
        conn.execute("DELETE FROM rms_doc WHERE id=?", (did,))
    reindex(did)
    _drop_files(shas)
    return {"ok": True, "deleted": did}


def archive_doc(doc_id, archived: bool = True) -> dict:
    """Archive (left out of lists and alerts) or bring back (published, or draft while fields are pending)."""
    conn = _db()
    r = _row(doc_id)
    if archived:
        status = "archived"
    elif r["status"] != "archived":
        status = r["status"]
    else:
        pending = any(isinstance(e, dict) and e.get("pending") for e in (_j(r.get("fields_set"), []) or []))
        status = "draft" if pending else "published"
    if status != r["status"]:
        with conn:
            conn.execute("UPDATE rms_doc SET status=?, updated_at=? WHERE id=?", (status, now_iso(), r["id"]))
    return get_doc(r["id"])


def pin_doc(doc_id, pinned: bool = True) -> dict:
    conn = _db()
    r = _row(doc_id)
    with conn:
        conn.execute("UPDATE rms_doc SET pinned=? WHERE id=?", (1 if pinned else 0, r["id"]))
    return get_doc(r["id"])


def duplicate_doc(doc_id, prices_fn=None) -> dict:
    """A draft copy (today, manual) with the same text, tickers, tags and attachments; comments, fields and the
    snapshot are not copied (a new snapshot is frozen)."""
    conn = _db()
    r = _decoded(_row(doc_id))
    suffix = " (cópia)"
    new = create_doc({"title": r["title"][:MAX_TITLE - len(suffix)] + suffix, "body": r["body"],
                      "doc_type": r["doc_type"], "template": r["template"], "tickers": r["tickers"][:MAX_TICKERS],
                      "tags": r["tags"][:MAX_TAGS], "topics": r["topics"][:MAX_TAGS], "team": r["team"],
                      "owner": r["owner"], "community": r["community"], "status": "draft", "source": "manual"}, prices_fn)
    atts = store.rows("SELECT name, mime, size, sha256, text FROM rms_attachment WHERE doc_id=? ORDER BY id", (r["id"],))
    if atts:
        now = now_iso()
        with conn:
            conn.executemany("INSERT INTO rms_attachment (doc_id, name, mime, size, sha256, text, created_at) "
                             "VALUES (?,?,?,?,?,?,?)",
                             [(new["id"], a["name"], a["mime"], a["size"], a["sha256"], a["text"], now) for a in atts])
        reindex(new["id"])
    return get_doc(new["id"])


def get_version(doc_id, version) -> dict:
    """{doc_id, version, title, body, doc_type, tickers, tags, saved_at} — the current one or a saved one."""
    r = _row(doc_id)
    v = _id(version, "version")
    if v == r["version"]:
        return {"doc_id": r["id"], "version": v, "title": r["title"], "body": r["body"], "doc_type": r["doc_type"],
                "tickers": _j(r["tickers"], []), "tags": _j(r["tags"], []), "saved_at": r["updated_at"], "current": True}
    x = store.one("SELECT * FROM rms_doc_version WHERE doc_id=? AND version=?", (r["id"], v))
    if not x:
        raise NotFound(f"versão {v} do documento {r['id']} não encontrada / version {v} of document {r['id']} not found")
    return {"doc_id": r["id"], "version": v, "title": x["title"], "body": x["body"], "doc_type": x["doc_type"],
            "tickers": _j(x["tickers"], []), "tags": _j(x["tags"], []), "saved_at": x["saved_at"], "current": False}


def restore_version(doc_id, version, prices_fn=None) -> dict:
    """Bring back a saved version's title, body, type, tickers and tags as a new version (the current one is kept)."""
    v = get_version(doc_id, version)
    if v["current"]:
        return get_doc(v["doc_id"])
    patch = {"title": v["title"], "body": v["body"], "tickers": v["tickers"], "tags": v["tags"]}
    if v["doc_type"] in DOC_TYPES:
        patch["doc_type"] = v["doc_type"]
    return update_doc(v["doc_id"], patch, prices_fn=prices_fn)


def summary(r: dict, excerpt_chars: int = 220) -> dict:
    """A document row → the list shape (DocSummary in docs/rms.md)."""
    body = r.get("body") or ""
    plain = re.sub(r"[#*_`>|\[\]]+", " ", body)
    plain = re.sub(r"\s+", " ", plain).strip()
    return {
        "id": r["id"], "title": r["title"], "doc_type": r["doc_type"], "template": r.get("template"),
        "tickers": _j(r.get("tickers"), []), "tags": _j(r.get("tags"), []), "topics": _j(r.get("topics"), []),
        "team": r.get("team"), "owner": r.get("owner"), "community": r.get("community"), "status": r["status"],
        "pinned": bool(r.get("pinned")), "source": r.get("source"), "source_name": r.get("source_name"),
        "doc_date": r["doc_date"], "created_at": r["created_at"], "updated_at": r["updated_at"],
        "version": r.get("version", 1), "excerpt": plain[:excerpt_chars],
    }


def reindex(doc_id: int) -> None:
    """Refresh the rms_fts row of a document (title, body, tickers, tags, attachments' text); no-op without FTS5."""
    conn = _db()
    if not fts_available():
        return
    r = store.one(f"SELECT d.id, d.title, d.body, d.tickers, d.tags, {_STAMP_SQL} AS stamp FROM rms_doc d WHERE d.id=?",
                  (doc_id,))
    with conn:
        conn.execute("DELETE FROM rms_fts WHERE rowid=?", (doc_id,))
        if not r:
            return
        extra = "\n".join(a["text"] or "" for a in store.rows(
            "SELECT text FROM rms_attachment WHERE doc_id=? AND text IS NOT NULL", (doc_id,)))
        conn.execute("INSERT INTO rms_fts (rowid, title, body, tickers, tags, extra, stamp) VALUES (?,?,?,?,?,?,?)",
                     (doc_id, r["title"], r["body"], " ".join(_j(r["tickers"], [])), " ".join(_j(r["tags"], [])),
                      extra[:2_000_000], r["stamp"]))


def ensure_index() -> int:
    """Re-index the documents whose rms_fts row is missing or was built from other data (stamp differs), and drop rows
    of deleted documents. Normally a no-op: every write here calls reindex(); this catches rows replaced as a whole by
    a cloud-sync version or a restore. Returns how many rows were fixed (0 without FTS5)."""
    conn = _db()
    if not fts_available():
        return 0
    stale = [r[0] for r in conn.execute(
        f"SELECT d.id FROM rms_doc d LEFT JOIN rms_fts f ON f.rowid = d.id "
        f"WHERE f.rowid IS NULL OR f.stamp IS NOT ({_STAMP_SQL})").fetchall()]
    orphans = [r[0] for r in conn.execute(
        "SELECT rowid FROM rms_fts WHERE rowid NOT IN (SELECT id FROM rms_doc)").fetchall()]
    if orphans:
        with conn:
            conn.executemany("DELETE FROM rms_fts WHERE rowid=?", [(i,) for i in orphans])
    for did in stale:
        reindex(did)
    return len(stale) + len(orphans)


def _comments(doc_id: int) -> list[dict]:
    rows = store.rows("SELECT * FROM rms_comment WHERE doc_id=? ORDER BY id", (doc_id,))
    for c in rows:
        c["resolved"] = bool(c["resolved"])
    return rows


def get_doc(doc_id: int) -> dict:
    """Full document: summary + body, snapshot, fields_set, attachments, comments, versions."""
    r = _row(doc_id)
    did = r["id"]
    out = summary(r)
    atts = store.rows("SELECT id, name, mime, size, sha256, created_at FROM rms_attachment WHERE doc_id=? ORDER BY id",
                      (did,))
    comments = _comments(did)
    out.update({
        "body": r["body"], "snapshot": _j(r.get("snapshot"), None), "fields_set": _j(r.get("fields_set"), []),
        "source_sha": r.get("source_sha"), "attachments": atts, "comments": comments,
        "versions": store.rows("SELECT version, title, saved_at FROM rms_doc_version WHERE doc_id=? ORDER BY version DESC",
                               (did,)),
        "n_comments": len(comments), "n_attachments": len(atts),
    })
    return out


def docs_for(ticker: str, limit: int = 50) -> list[dict]:
    """Documents that cover a ticker (any position in its list), newest first, archived left out."""
    _db()
    rows = store.rows(
        "SELECT d.* FROM rms_doc d JOIN rms_doc_ticker t ON t.doc_id=d.id WHERE t.ticker=? AND d.status!='archived' "
        "ORDER BY d.doc_date DESC, d.id DESC LIMIT ?", (ticker.upper(), int(limit)))
    return [summary(r) for r in rows]


SORTS = {"date": "d.doc_date DESC, d.id DESC", "updated": "d.updated_at DESC, d.id DESC",
         "title": "d.title COLLATE NOCASE, d.id"}


def list_docs(ticker="", doc_type="", tag="", owner="", team="", status="", source="", template="", q="",
              limit: int = 50, offset: int = 0, sort: str = "date") -> dict:
    """{docs: DocSummary + {n_comments, n_attachments}, total}. Comma lists match any; pinned documents first.
    status: "" (everything but archived), draft, published, archived, all."""
    _db()
    where, args = [], []
    st = (status or "").strip().lower()
    if st in ("", "active"):
        where.append("d.status!='archived'")
    elif st in STATUSES:
        where.append("d.status=?")
        args.append(st)
    elif st != "all":
        raise ValueError(f"status: {', '.join(STATUSES)}, all")

    def any_of(col: str, raw: str, norm=lambda s: s) -> None:
        vals = [norm(v) for v in _items(raw)][:50]
        if vals:
            where.append(f"{col} IN ({','.join('?' * len(vals))})")
            args.extend(vals)

    if ticker:
        vals = [v.upper().replace(" ", "") for v in _items(ticker)][:50]
        where.append(f"d.id IN (SELECT doc_id FROM rms_doc_ticker WHERE ticker IN ({','.join('?' * len(vals))}))")
        args.extend(vals)
    any_of("d.doc_type", doc_type, lambda s: s.lower())
    if tag:
        vals = [v.lstrip("#").lower() for v in _items(tag)][:50]
        where.append(f"EXISTS (SELECT 1 FROM json_each(d.tags) j WHERE j.value IN ({','.join('?' * len(vals))}))")
        args.extend(vals)
    any_of("lower(coalesce(d.owner,''))", owner, lambda s: s.lower())
    any_of("lower(coalesce(d.team,''))", team, lambda s: s.lower())
    any_of("d.template", template)
    if source:
        vals = _items(source)[:20]
        where.append("(" + " OR ".join("d.source=? OR d.source LIKE ?" for _ in vals) + ")")
        for v in vals:
            args += [v, v.replace("%", "") + ":%"]
    if q:
        s = _like(str(q).strip()[:200])
        where.append("(d.title LIKE ? ESCAPE '\\' OR d.body LIKE ? ESCAPE '\\')")
        args += [s, s]
    order = SORTS.get((sort or "date").strip().lower())
    if not order:
        raise ValueError(f"sort: {', '.join(SORTS)}")
    w = f"WHERE {' AND '.join(where)}" if where else ""
    total = store.one(f"SELECT COUNT(*) AS n FROM rms_doc d {w}", args)["n"]
    rows = store.rows(
        f"SELECT d.*, (SELECT COUNT(*) FROM rms_comment c WHERE c.doc_id=d.id) AS n_comments, "
        f"(SELECT COUNT(*) FROM rms_attachment a WHERE a.doc_id=d.id) AS n_attachments FROM rms_doc d {w} "
        f"ORDER BY d.pinned DESC, {order} LIMIT ? OFFSET ?",
        args + [max(1, min(int(limit), 500)), max(0, int(offset))])
    docs = []
    for r in rows:
        s = summary(r)
        s["n_comments"], s["n_attachments"] = r["n_comments"], r["n_attachments"]
        docs.append(s)
    return {"docs": docs, "total": total}


# ---------------------------------------------------------------- comments (threads)

def _comment(cid) -> dict:
    _db()
    c = store.one("SELECT * FROM rms_comment WHERE id=?", (_id(cid, "comment_id"),))
    if not c:
        raise NotFound(f"comentário {cid} não encontrado / comment {cid} not found")
    c["resolved"] = bool(c["resolved"])
    return c


def add_comment(doc_id, body, quote=None, parent_id=None, author=None) -> dict:
    """A comment on a document (a reply when parent_id names a comment of the same document)."""
    conn = _db()
    did = _row(doc_id)["id"]
    text = _str(body, MAX_COMMENT, "comentário / comment", required=True, multiline=True)
    q = _str(quote, 2000, "quote", multiline=True)
    pid = None
    if parent_id not in (None, "", 0):
        p = _comment(parent_id)
        if p["doc_id"] != did:
            raise ValueError("resposta a comentário de outro documento / reply to a comment of another document")
        pid = p["id"]
    if store.one("SELECT COUNT(*) AS n FROM rms_comment WHERE doc_id=?", (did,))["n"] >= MAX_COMMENTS_PER_DOC:
        raise ValueError(f"até {MAX_COMMENTS_PER_DOC} comentários / at most {MAX_COMMENTS_PER_DOC} comments")
    now = now_iso()
    with conn:
        cur = conn.execute("INSERT INTO rms_comment (doc_id, parent_id, author, body, quote, resolved, created_at, "
                           "updated_at) VALUES (?,?,?,?,?,0,?,?)",
                           (did, pid, _str(author, 80, "author") or defaults()["owner"], text, q, now, now))
    return _comment(cur.lastrowid)


def edit_comment(cid, body=None, resolved=None) -> dict:
    conn = _db()
    c = _comment(cid)
    text = c["body"] if body is None else _str(body, MAX_COMMENT, "comentário / comment", required=True, multiline=True)
    res = c["resolved"] if resolved is None else bool(resolved)
    with conn:
        conn.execute("UPDATE rms_comment SET body=?, resolved=?, updated_at=? WHERE id=?",
                     (text, 1 if res else 0, now_iso(), c["id"]))
    return _comment(c["id"])


def delete_comment(cid) -> dict:
    """Delete a comment and its replies → {deleted: [ids], doc_id}."""
    conn = _db()
    c = _comment(cid)
    ids, frontier = [c["id"]], [c["id"]]
    while frontier:
        kids = [r["id"] for r in store.rows(
            f"SELECT id FROM rms_comment WHERE parent_id IN ({','.join('?' * len(frontier))})", frontier)]
        frontier = [k for k in kids if k not in ids]
        ids += frontier
    with conn:
        conn.execute(f"DELETE FROM rms_comment WHERE id IN ({','.join('?' * len(ids))})", ids)
    return {"deleted": ids, "doc_id": c["doc_id"]}


# ---------------------------------------------------------------- attachments

def files_dir():
    """Where attachment bytes live (one file per sha256, shared by every row with the same bytes)."""
    return config.STATE_DIR / "rms" / "files"


_MIME_RE = re.compile(r"^[a-z0-9][a-z0-9.+\-]*/[a-z0-9][a-z0-9.+\-]*$")


def _safe_name(name) -> str:
    s = str(name or "").replace("\\", "/").rsplit("/", 1)[-1]
    s = re.sub(r"[\x00-\x1f\x7f]+", "", s).strip().strip(".") or "arquivo"
    return s[:200]


def attach(doc_id: int, name: str, data: bytes, mime: str | None = None, text: str | None = None) -> dict:
    """Store an attachment: bytes in STATE_DIR/rms/files/<sha256> (written once), the row and its text (extracted by
    rmsoffice.extract when `text` is None, softly) for the search index. The same bytes attached twice to one document
    give the existing row back (dedup: true)."""
    conn = _db()
    did = _row(doc_id)["id"]
    if not isinstance(data, (bytes, bytearray)):
        raise ValueError("data: bytes")
    data = bytes(data)
    if not data:
        raise ValueError("arquivo vazio / empty file")
    if len(data) > MAX_ATTACHMENT:
        raise ValueError(f"anexo maior que {MAX_ATTACHMENT // 1_048_576} MB / attachment larger than "
                         f"{MAX_ATTACHMENT // 1_048_576} MB")
    nm = _safe_name(name)
    mt = str(mime or "").strip().lower()[:100]
    mt = mt if _MIME_RE.match(mt) else None
    sha = hashlib.sha256(data).hexdigest()
    hit = store.one("SELECT * FROM rms_attachment WHERE doc_id=? AND sha256=? ORDER BY id LIMIT 1", (did, sha))
    if hit:
        hit.pop("text", None)
        return {**hit, "dedup": True}
    if store.one("SELECT COUNT(*) AS n FROM rms_attachment WHERE doc_id=?", (did,))["n"] >= MAX_ATTACHMENTS_PER_DOC:
        raise ValueError(f"até {MAX_ATTACHMENTS_PER_DOC} anexos / at most {MAX_ATTACHMENTS_PER_DOC} attachments")
    folder = files_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / sha
    if not path.exists() or path.stat().st_size != len(data):
        tmp = folder / f".{sha}.{os.getpid()}.{threading.get_ident()}.tmp"
        tmp.write_bytes(data)
        os.replace(tmp, path)
    if text is None:
        try:
            office = importlib.import_module(f"{__package__}.rmsoffice")
            text = office.extract(nm, data).get("text")
        except (ImportError, AttributeError, ValueError, LookupError):
            text = None
        except Exception:  # noqa: BLE001 — an unreadable attachment is still kept, just not searchable
            text = None
    txt = str(text)[:2_000_000] if text else None
    with conn:
        cur = conn.execute("INSERT INTO rms_attachment (doc_id, name, mime, size, sha256, text, created_at) "
                           "VALUES (?,?,?,?,?,?,?)", (did, nm, mt, len(data), sha, txt, now_iso()))
    reindex(did)
    row = store.one("SELECT id, doc_id, name, mime, size, sha256, created_at FROM rms_attachment WHERE id=?",
                    (cur.lastrowid,))
    return {**row, "text_chars": len(txt or ""), "dedup": False}


def detach(attachment_id) -> dict:
    """Remove an attachment row (and its file when no other row uses the same bytes)."""
    conn = _db()
    aid = _id(attachment_id, "attachment_id")
    a = store.one("SELECT id, doc_id, sha256 FROM rms_attachment WHERE id=?", (aid,))
    if not a:
        raise NotFound(f"anexo {aid} não encontrado / attachment {aid} not found")
    with conn:
        conn.execute("DELETE FROM rms_attachment WHERE id=?", (aid,))
    reindex(a["doc_id"])
    _drop_files([a["sha256"]])
    return {"ok": True, "deleted": aid, "doc_id": a["doc_id"]}


def attachment_bytes(attachment_id) -> tuple[dict, bytes]:
    _db()
    aid = _id(attachment_id, "attachment_id")
    a = store.one("SELECT id, doc_id, name, mime, size, sha256, created_at FROM rms_attachment WHERE id=?", (aid,))
    if not a:
        raise NotFound(f"anexo {aid} não encontrado / attachment {aid} not found")
    path = files_dir() / a["sha256"]
    if not re.fullmatch(r"[0-9a-f]{64}", a["sha256"] or "") or not path.is_file():
        raise NotFound(f"arquivo do anexo {aid} ausente / file of attachment {aid} missing")
    return a, path.read_bytes()


# ---------------------------------------------------------------- KPI log

def _kpi_out(r: dict) -> dict:
    e, a = r.get("expected"), r.get("actual")
    r["surprise"] = (a - e) / abs(e) if e not in (None, 0) and a is not None else None
    return r


def kpi_save(k) -> dict:
    """Create or update (k.id) one KPI observation: {ticker, name, period, expected?, actual?, consensus?, unit?,
    comment?, doc_id?}. surprise = (actual − expected) / |expected|."""
    conn = _db()
    if not isinstance(k, dict):
        raise ValueError("kpi deve ser um objeto / kpi must be an object")
    old = None
    if k.get("id") not in (None, "", 0):
        kid = _id(k["id"])
        old = store.one("SELECT * FROM rms_kpi WHERE id=?", (kid,))
        if not old:
            raise NotFound(f"KPI {kid} não encontrado / KPI {kid} not found")
    m = {**(old or {}), **{x: k[x] for x in ("ticker", "name", "period", "expected", "actual", "consensus", "unit",
                                             "comment", "doc_id") if x in k}}
    t = _norm_ticker(m.get("ticker"))
    name = _str(m.get("name"), 80, "nome / name", required=True)
    period = _str(m.get("period"), 20, "período / period", required=True)
    vals = [_num(m.get(x), x) for x in ("expected", "actual", "consensus")]
    unit = _str(m.get("unit"), 20, "unit")
    comment = _str(m.get("comment"), 2000, "comment", multiline=True)
    did = m.get("doc_id")
    did = None if did in (None, "", 0) else _row(did)["id"]
    now = now_iso()
    with conn:
        if old:
            conn.execute("UPDATE rms_kpi SET ticker=?, name=?, period=?, expected=?, actual=?, consensus=?, unit=?, "
                         "comment=?, doc_id=?, updated_at=? WHERE id=?", (t, name, period, *vals, unit, comment, did, now,
                                                                         old["id"]))
            kid = old["id"]
        else:
            if store.one("SELECT COUNT(*) AS n FROM rms_kpi")["n"] >= MAX_KPIS:
                raise ValueError(f"até {MAX_KPIS} KPIs / at most {MAX_KPIS} KPIs")
            kid = conn.execute("INSERT INTO rms_kpi (ticker, name, period, expected, actual, consensus, unit, comment, "
                               "doc_id, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                               (t, name, period, *vals, unit, comment, did, now, now)).lastrowid
    return _kpi_out(store.one("SELECT * FROM rms_kpi WHERE id=?", (kid,)))


def kpi_delete(kid) -> dict:
    conn = _db()
    k = _id(kid)
    if not store.one("SELECT id FROM rms_kpi WHERE id=?", (k,)):
        raise NotFound(f"KPI {k} não encontrado / KPI {k} not found")
    with conn:
        conn.execute("DELETE FROM rms_kpi WHERE id=?", (k,))
    return {"ok": True, "deleted": k}


def kpis(ticker: str) -> dict:
    _db()
    t = _norm_ticker(ticker)
    rows = [_kpi_out(r) for r in store.rows("SELECT * FROM rms_kpi WHERE ticker=? ORDER BY name, period, id", (t,))]
    return {"ticker": t, "rows": rows, "names": sorted({r["name"] for r in rows})}


# ---------------------------------------------------------------- saved searches and alerts

def _max_doc_id() -> int:
    return store.one("SELECT COALESCE(MAX(id), 0) AS n FROM rms_doc")["n"]


def _query_arg(q) -> dict:
    if isinstance(q, str):
        q = {"q": q}
    if not isinstance(q, dict):
        raise ValueError("query: objeto com os parâmetros da busca / object with the search parameters")
    out = {}
    for k, v in list(q.items())[:40]:
        k = str(k).strip()[:40]
        if not k or k in ("after_id", "ids_only", "offset", "limit") or v in (None, ""):
            continue
        out[k] = (",".join(str(x) for x in v) if isinstance(v, (list, tuple)) else str(v))[:1000]
    if not out:
        raise ValueError("busca vazia / empty search")
    return out


def search_save(s) -> dict:
    """Create or update (s.id) a saved search {name, query: {q, tickers, …} | "text", alert}. Turning the alert on
    starts it at the newest document (only documents created afterwards count as new)."""
    conn = _db()
    if not isinstance(s, dict):
        raise ValueError("search deve ser um objeto / search must be an object")
    old = None
    if s.get("id") not in (None, "", 0):
        sid = _id(s["id"])
        old = store.one("SELECT * FROM rms_search WHERE id=?", (sid,))
        if not old:
            raise NotFound(f"busca {sid} não encontrada / search {sid} not found")
    name = _str(s.get("name", (old or {}).get("name")), 120, "nome / name", required=True)
    query = _query_arg(s["query"]) if "query" in s else _j((old or {}).get("query"), {})
    alert = bool(s.get("alert", bool((old or {}).get("alert"))))
    now = now_iso()
    with conn:
        if old:
            last = old["last_doc_id"] if (old["alert"] or not alert) else _max_doc_id()
            conn.execute("UPDATE rms_search SET name=?, query=?, alert=?, last_doc_id=?, updated_at=? WHERE id=?",
                         (name, json.dumps(query, ensure_ascii=False), 1 if alert else 0, last, now, old["id"]))
            sid = old["id"]
        else:
            if store.one("SELECT COUNT(*) AS n FROM rms_search")["n"] >= MAX_SEARCHES:
                raise ValueError(f"até {MAX_SEARCHES} buscas salvas / at most {MAX_SEARCHES} saved searches")
            sid = conn.execute("INSERT INTO rms_search (name, query, alert, last_doc_id, created_at, updated_at) "
                               "VALUES (?,?,?,?,?,?)", (name, json.dumps(query, ensure_ascii=False), 1 if alert else 0,
                                                        _max_doc_id(), now, now)).lastrowid
    return _search_out(store.one("SELECT * FROM rms_search WHERE id=?", (sid,)), count=False)


def search_delete(sid) -> dict:
    conn = _db()
    k = _id(sid)
    if not store.one("SELECT id FROM rms_search WHERE id=?", (k,)):
        raise NotFound(f"busca {k} não encontrada / search {k} not found")
    with conn:
        conn.execute("DELETE FROM rms_search WHERE id=?", (k,))
    return {"ok": True, "deleted": k}


def alerts_seen(sid=None) -> dict:
    """Mark the alerts read: last_doc_id = the newest document id (one search, or every alert)."""
    conn = _db()
    top = _max_doc_id()
    with conn:
        if sid not in (None, "", 0):
            k = _id(sid)
            n = conn.execute("UPDATE rms_search SET last_doc_id=? WHERE id=?", (top, k)).rowcount
            if not n:
                raise NotFound(f"busca {k} não encontrada / search {k} not found")
        else:
            n = conn.execute("UPDATE rms_search SET last_doc_id=? WHERE alert=1", (top,)).rowcount
    return {"ok": True, "updated": n, "last_doc_id": top}


_Q_TOKEN = re.compile(r'(-?)(?:(\w+):)?("([^"]*)"|[^\s()]+)')


def _like_search(query: dict, after_id: int, limit: int) -> tuple[list[dict], int]:
    """Fallback of the alerts without rmssearch: every word / "phrase" of q in the title or body (−word excludes;
    ticker: tag: type: owner: team: filter), plus the tickers= / types= / tags= lists; archived left out."""
    where, args = ["d.id>?", "d.status!='archived'"], [int(after_id)]
    for m in _Q_TOKEN.finditer(str(query.get("q") or "")[:500]):
        neg, fld, term = m.group(1), (m.group(2) or "").lower(), (m.group(4) if m.group(4) is not None else m.group(3))
        term = term.strip().rstrip("*")
        if not term or (not fld and term.lower() in ("and", "or", "not")):
            continue
        if fld == "ticker":
            where.append(f"d.id {'NOT ' if neg else ''}IN (SELECT doc_id FROM rms_doc_ticker WHERE ticker=?)")
            args.append(term.upper())
        elif fld == "tag":
            where.append(f"{'NOT ' if neg else ''}EXISTS (SELECT 1 FROM json_each(d.tags) j WHERE j.value=?)")
            args.append(term.lower().lstrip("#"))
        elif fld in ("type", "owner", "team"):
            col = {"type": "d.doc_type", "owner": "d.owner", "team": "d.team"}[fld]
            where.append(f"lower(coalesce({col},'')) {'!=' if neg else '='} ?")
            args.append(term.lower())
        else:
            s = _like(term)
            where.append(f"{'NOT ' if neg else ''}(d.title LIKE ? ESCAPE '\\' OR d.body LIKE ? ESCAPE '\\')")
            args += [s, s]
    tk = [t.upper() for t in _items(query.get("tickers"))][:50]
    if tk:
        op_all = str(query.get("match") or "any").lower() == "all"
        if op_all:
            for t in tk:
                where.append("d.id IN (SELECT doc_id FROM rms_doc_ticker WHERE ticker=?)")
                args.append(t)
        else:
            where.append(f"d.id IN (SELECT doc_id FROM rms_doc_ticker WHERE ticker IN ({','.join('?' * len(tk))}))")
            args += tk
    for key, col in (("types", "d.doc_type"), ("owners", "lower(coalesce(d.owner,''))"),
                     ("teams", "lower(coalesce(d.team,''))")):
        vals = [v.lower() for v in _items(query.get(key))][:50]
        if vals:
            where.append(f"{col} IN ({','.join('?' * len(vals))})")
            args += vals
    tags = [v.lower().lstrip("#") for v in _items(query.get("tags"))][:50]
    if tags:
        where.append(f"EXISTS (SELECT 1 FROM json_each(d.tags) j WHERE j.value IN ({','.join('?' * len(tags))}))")
        args += tags
    w = " AND ".join(where)
    total = store.one(f"SELECT COUNT(*) AS n FROM rms_doc d WHERE {w}", args)["n"]
    rows = store.rows(f"SELECT d.* FROM rms_doc d WHERE {w} ORDER BY d.id DESC LIMIT ?", args + [int(limit)])
    return [summary(r) for r in rows], total


def _search_fn():
    try:
        return importlib.import_module(f"{__package__}.rmssearch").search
    except (ImportError, AttributeError):
        return None


def _alert_docs(s: dict, limit: int = 50) -> tuple[list[dict], int, str]:
    """(new documents, how many, engine) for a saved search: rmssearch.search({**query, after_id}), else LIKE."""
    query = _j(s.get("query"), {}) or {}
    after = int(s.get("last_doc_id") or 0)
    fn = _search_fn()
    if fn is None:
        docs, total = _like_search(query, after, limit)
        return docs, total, "like"
    params = {k: (",".join(str(x) for x in v) if isinstance(v, (list, tuple)) else str(v))
              for k, v in query.items() if v is not None and k not in ("after_id", "ids_only", "offset", "limit")}
    params.update({"after_id": after, "limit": str(limit), "sort": "date"})
    res = fn(params) or {}
    docs = [d for d in (res.get("docs") or []) if int(d.get("id") or 0) > after]
    total = res.get("total")
    return docs, int(total) if isinstance(total, (int, float)) else len(docs), "rmssearch"


def _search_out(r: dict, count: bool = True) -> dict:
    out = {"id": r["id"], "name": r["name"], "query": _j(r["query"], {}), "alert": bool(r["alert"]),
           "last_doc_id": r["last_doc_id"], "created_at": r["created_at"], "updated_at": r["updated_at"],
           "new_count": None}
    if count and out["alert"]:
        try:
            out["new_count"] = _alert_docs(r, limit=1)[1]
        except Exception as e:  # noqa: BLE001 — one broken query never hides the others
            out["error"] = f"{e}"[:200]
    return out


def searches() -> dict:
    _db()
    return {"searches": [_search_out(r) for r in store.rows("SELECT * FROM rms_search ORDER BY name COLLATE NOCASE, id")]}


def alerts(limit: int = 50) -> dict:
    _db()
    out, total = [], 0
    for r in store.rows("SELECT * FROM rms_search WHERE alert=1 ORDER BY name COLLATE NOCASE, id"):
        item = {"search_id": r["id"], "name": r["name"], "new": [], "count": 0, "last_doc_id": r["last_doc_id"]}
        try:
            docs, n, engine = _alert_docs(r, limit)
            item.update(new=docs, count=n, engine=engine)
            total += n
        except Exception as e:  # noqa: BLE001
            item["error"] = f"{e}"[:200]
        out.append(item)
    return {"alerts": out, "total_new": total}


# ---------------------------------------------------------------- templates (built-in)
# Placeholders in title_pattern / body / defaults: {name} company name, {NAME} the same upper-case, {ticker}, {q}
# ("Q1 26", the last reported quarter) and {date} (today). The editor fills them; `fields` are the UD fields the
# template asks for in the right rail, `defaults` their preset values.

_VAL3 = """| Case | Target price | Upside | Method / key assumption |
|---|---|---|---|
| Bull | | | |
| Base | | | |
| Bear | | | |"""

_T_NEW_IDEA = f"""## Idea summary
- **Company:** {{name}} ({{ticker}})
- **Direction:** Long / Short
- **Where the idea came from:** screen / meeting / industry work / sell-side / news
- **One-line pitch:**

## Why now
-
-

## Variant view (what the market is missing)
-

## First valuation
{_VAL3}

## Catalysts
| Date | Event | Expected impact |
|---|---|---|
| | | |

## Key risks
-

## Work before moving to WIP
- Build or update the model
- Management / IR call
- Channel checks and expert calls
- Peer comparison (COMP) and consensus (ANR)

## Next steps
-
"""

_T_THESIS = f"""## Summary
{{name}} ({{ticker}}) —

## Investment thesis
1.
2.
3.

## Our view vs. consensus
| Driver | Our view | Consensus | Why we differ |
|---|---|---|---|
| Revenue growth | | | |
| Margins | | | |
| Capital allocation | | | |

## Valuation
| Case | Target price | Upside | Method / multiple | Probability |
|---|---|---|---|---|
| Bull | | | | |
| Base | | | | |
| Bear | | | | |

## Catalysts
-

## Risks — what would prove us wrong
-

## KPIs to monitor
| KPI | Last | Our expectation | Level that breaks the thesis |
|---|---|---|---|
| | | | |

## Next steps
-
"""

_T_INITIATION = f"""## Initiating coverage: {{name}} ({{ticker}})
- **Recommendation:** Buy / Add / Hold / Reduce / Sell
- **Base target price:** | **Bull:** | **Bear:**
- **Investment theme:**
- **Analyst:**
- **Initiation date:** {{date}}

## Investment summary
-

## Company overview
- **Business model:**
- **Segments and revenue mix:**
- **Competitive position / moat:**
- **Management and governance:**

## Investment thesis
1.
2.
3.

## Industry and competition
-

## Model highlights
| | FY-1 | FY0 | FY+1E | FY+2E |
|---|---|---|---|---|
| Revenue | | | | |
| EBITDA | | | | |
| EBITDA margin | | | | |
| Net income | | | | |
| EPS | | | | |
| Net debt / EBITDA | | | | |

## Valuation
{_VAL3}

## Catalysts
| Date | Event | Expected impact |
|---|---|---|
| | | |

## Risks
-

## ESG considerations
-

## Next steps
-
"""

_T_REC_UPDATE = f"""## Recommendation change
| | Previous | New |
|---|---|---|
| Recommendation | | |
| Base target price | | |
| Bull target | | |
| Bear target | | |

## What changed
-

## Thesis status
- Intact / strengthened / weakened / broken — why:

## Updated valuation
{_VAL3}

## Risk / reward
- Upside to base: | Downside to bear: | Ratio:

## Upcoming catalysts
-

## Action
- Position size / trade:
"""

_T_EARNINGS = """## {q} results: {name} ({ticker})
**Headline:** beat / in line / miss —

## Results vs. expectations
| Line | Actual | Our estimate | Consensus | Surprise |
|---|---|---|---|---|
| Revenue | | | | |
| EBITDA | | | | |
| EBITDA margin | | | | |
| Net income | | | | |
| EPS | | | | |

## Key KPIs
| KPI | Actual | Expected | Comment |
|---|---|---|---|
| | | | |

## Guidance and management commentary
-

## Impact on the thesis
-

## Estimate changes
| | FY+1E old | FY+1E new | FY+2E old | FY+2E new |
|---|---|---|---|---|
| Revenue | | | | |
| EBITDA | | | | |
| EPS | | | | |

## Valuation and recommendation
- Target price: unchanged / raised / cut to
- Recommendation:

## Questions for management
-
"""

_T_EVENT = """## Event
- **What happened:**
- **Date:** {date}
- **Source:**

## First take
-

## Scenarios
| Scenario | Probability | Value per share | Upside |
|---|---|---|---|
| Event completes | | | |
| Event fails | | | |
| Status quo | | | |

## Probability-weighted value
-

## Timeline
| Date | Milestone |
|---|---|
| | |

## Risks
-

## Action
-
"""

_T_MODEL = """## Model update: {NAME}
- **Model date:** {date}
- **Model file:** attach the .xlsx to this note

## Key changes to the model
-

## Main assumptions
| Driver | FY+1E | FY+2E | FY+3E | Comment |
|---|---|---|---|---|
| Revenue growth | | | | |
| EBITDA margin | | | | |
| Capex / revenue | | | | |
| Working capital (days) | | | | |
| Tax rate | | | | |

## Output
| | FY+1E | FY+2E | FY+3E |
|---|---|---|---|
| Revenue | | | |
| EBITDA | | | |
| Net income | | | |
| EPS | | | |
| Free cash flow | | | |

## Valuation
| Case | Target price | WACC | Terminal growth | Exit multiple |
|---|---|---|---|---|
| Bull | | | | |
| Base | | | | |
| Bear | | | | |

## Sensitivities
-
"""

_T_KPI = """## {q} KPI update: {name} ({ticker})
| KPI | Period | Expected | Actual | Consensus | Surprise | Comment |
|---|---|---|---|---|---|---|
| | {q} | | | | | |

## Read-through to the thesis
-

## KPIs trending against us
-

## Next data points
-
"""

_T_MGMT = """## Meeting
- **Company:** {name} ({ticker})
- **Date:** {date}
- **Attendees:**
- **Format:** in person / call / conference

## Key takeaways
1.
2.
3.

## Strategy and outlook
-

## Capital allocation
-

## Questions and answers
| Question | Answer | Our read |
|---|---|---|
| | | |

## Tone and credibility
-

## Impact on the thesis / conviction
-

## Follow-ups
-
"""

_T_ESG = """## Engagement
- **Company:** {name} ({ticker})
- **Date:** {date}
- **Counterparts:**
- **Topic:** climate / governance / social / disclosure

## Objectives
-

## Ratings
| Provider | Rating / score | Trend |
|---|---|---|
| Internal | | |
| MSCI | | |
| Sustainalytics (risk) | | |

## Discussion
-

## Commitments obtained
| Commitment | Owner | Deadline | Status |
|---|---|---|---|
| | | | |

## Assessment
- Leading / Average / Lagging — why:

## Next steps / escalation
-
"""

_T_RISK = """## Risk review: {name} ({ticker})
- **Date:** {date}
- **Stage / position:**

## Thesis check
| Thesis pillar | Status | Evidence |
|---|---|---|
| | Intact / at risk / broken | |

## Key risks
| Risk | Probability | Impact | Mitigant / hedge | Trigger to act |
|---|---|---|---|---|
| | | | | |

## Downside case
- **Bear target:**
- **What has to happen:**

## Position size and liquidity
-

## Decision
- Keep / reduce / exit / hedge —
"""

_T_POST_MORTEM = """## Post-mortem: {name} ({ticker})
- **Holding period:**
- **Entry / exit:**
- **Result (absolute / vs. index):**

## Original thesis
-

## What happened
-

## What we got right
-

## What we got wrong
-

## Process lessons
| Lesson | Category (research / sizing / timing / behaviour) | Action |
|---|---|---|
| | | |

## Would we do it again?
-
"""

_T_MEETING = """## Meeting notes
- **Date:** {date}
- **Attendees:**
- **Subject:**

## Notes
-

## Action items
-
"""

_T_CALL = """## Call notes
- **Date:** {date}
- **With:**
- **Company:** {name} ({ticker})

## Key points
-

## Follow-ups
-
"""

_T_PRICE = f"""## Price update: {{ticker}}
- **Date:** {{date}}
- **Last price:**
- **Move:**

## What drove the move
-

## Targets
{_VAL3}

## Action
-
"""

_TARGETS = [F_TARGET, F_BULL, F_BEAR]
# id, group, name_pt, name_en, doc_type, title_pattern, body, fields, defaults, tags
_TEMPLATES = [
    ("new_idea", "BUYSIDE EQ", "Nova ideia", "New Idea", "new_idea", "{ticker} New Idea Note", _T_NEW_IDEA,
     [F_STAGE, F_THEME, F_ANALYST, F_CONVICTION, F_TARGET], {F_STAGE: "IDEA"}, ["idea"]),
    ("thesis_note", "BUYSIDE EQ", "Nota de tese", "Thesis Note", "thesis", "{name}: Thesis Note", _T_THESIS,
     [F_THESIS, F_CATALYSTS, F_RISKS, F_CONVICTION, F_STAGE], {}, ["thesis"]),
    ("initiation", "BUYSIDE EQ", "Início de cobertura", "Initiation", "initiation", "{name}: Initiation of Coverage",
     _T_INITIATION, [F_INIT_DATE, F_REC, *_TARGETS, F_THESIS, F_THEME, F_ANALYST, F_STAGE],
     {F_INIT_DATE: "{date}", F_STAGE: "ACTIVE"}, ["initiation"]),
    ("rec_update", "BUYSIDE EQ", "Atualização de recomendação", "Recommendation Update", "rec_update",
     "{name}: Recommendation Update", _T_REC_UPDATE, [F_REC, *_TARGETS], {}, ["recommendation"]),
    ("earnings_update", "BUYSIDE EQ", "Atualização de resultado", "Earnings Update", "earnings",
     "{ticker} - {q} Earnings Update", _T_EARNINGS, [F_REC, *_TARGETS], {}, ["earnings"]),
    ("event_driven", "BUYSIDE EQ", "Evento", "Event Driven", "event_driven", "{name}: Event Driven Update", _T_EVENT,
     [F_CATALYSTS, F_REC, F_TARGET], {}, ["event"]),
    ("company_model", "BUYSIDE EQ", "Modelo da empresa", "Company Model", "model", "Company Model: {NAME}", _T_MODEL,
     [F_MODEL_DATE, *_TARGETS], {F_MODEL_DATE: "{date}"}, ["model"]),
    ("kpi_update", "EQ EVAL", "Atualização de KPIs", "KPI Update", "kpi_update", "{ticker} - {q} KPI Update", _T_KPI,
     [F_CONVICTION], {}, ["kpi"]),
    ("management_meeting", "EQ EVAL", "Reunião com a administração", "Management Meeting", "meeting",
     "{name}: Management Meeting", _T_MGMT, [F_CONVICTION], {}, ["management"]),
    ("esg_engagement", "EQ EVAL", "Engajamento ESG", "ESG Engagement", "engagement", "{name}: ESG Engagement", _T_ESG,
     [F_ESG_INTERNAL, F_ESG_MSCI, F_ESG_SUST, F_ESG_OTHER], {}, ["esg"]),
    ("risk_review", "EQ EVAL", "Revisão de risco", "Risk Review", "risk_review", "{name}: Risk Review", _T_RISK,
     [F_RISKS, F_CONVICTION, F_BEAR], {}, ["risk"]),
    ("post_mortem", "EQ EVAL", "Pós-morte", "Post-mortem", "post_mortem", "{name}: Post-mortem", _T_POST_MORTEM,
     [F_STAGE], {F_STAGE: "EXITED"}, ["post-mortem"]),
    ("blank", "NOTE", "Em branco", "Blank", "note", "{ticker} Note", "", [], {}, []),
    ("meeting", "NOTE", "Reunião", "Meeting", "meeting", "{name}: Meeting Notes", _T_MEETING, [], {}, ["meeting"]),
    ("call", "NOTE", "Ligação", "Call", "meeting", "{name}: Call Notes", _T_CALL, [], {}, ["call"]),
    ("price_update", "NOTE", "Atualização de preço", "Price Update", "price_update", "{ticker} Price Update", _T_PRICE,
     list(_TARGETS), {}, ["price"]),
]
TEMPLATES = [{"id": i, "group": g, "name_pt": pt, "name_en": en, "doc_type": dt, "title_pattern": tp, "body": body,
              "fields": list(fields), "defaults": dict(dflt), "tags": list(tags)}
             for i, g, pt, en, dt, tp, body, fields, dflt, tags in _TEMPLATES]
TEMPLATE_GROUPS = ["BUYSIDE EQ", "EQ EVAL", "NOTE"]


def templates() -> list[dict]:
    """The built-in templates (copies: callers may change them)."""
    return [{**t, "fields": list(t["fields"]), "defaults": dict(t["defaults"]), "tags": list(t["tags"])}
            for t in TEMPLATES]


# ---------------------------------------------------------------- data snapshot ("powered by data")

FROZEN_KEYS = ("name", "currency", "sector", "price", "price_date", "chg_1d", "chg_ytd", "mcap", "pe", "ev_ebitda",
               "div_yield", "consensus_target", "n_analysts", "fields", "source", "asof")
_B3_TICKER = re.compile(r"^[A-Z]{4}\d{1,2}[A-Z]?$")


def _fnum(v) -> float | None:
    if isinstance(v, dict):
        v = v.get("raw")
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _pos(v) -> float | None:
    v = _fnum(v)
    return v if v is not None and v > 0 else None


def _yield(v) -> float | None:
    """Dividend yield as a fraction (0.05 = 5 %); a source that gives percent (5.0) is scaled."""
    v = _fnum(v)
    if v is None or v < 0:
        return None
    return v / 100 if v > 1 else v


def _sec_info(t: str) -> dict:
    """name / currency / sector from the worker's security and company cache (read-only, no network)."""
    out: dict = {}
    try:
        s = store.one("SELECT ticker, name, cd_cvm, currency FROM security WHERE ticker=? LIMIT 1", (t,))
        if s:
            out["name"], out["currency"] = s.get("name"), s.get("currency")
            if s.get("cd_cvm"):
                c = store.one("SELECT name, trade_name, sector FROM company WHERE cd_cvm=?", (s["cd_cvm"],))
                if c:
                    out["sector"] = c.get("sector")
                    out["name"] = out["name"] or c.get("trade_name") or c.get("name")
    except sqlite3.Error:
        pass
    if not out.get("currency"):
        out["currency"] = "USD" if t.endswith(".US") else ("BRL" if _B3_TICKER.match(t) else None)
    return {k: v for k, v in out.items() if v}


def _brapi_cached(t: str) -> tuple[dict, str] | None:
    """Multiples of the cached brapi Pro record (COMP's cache), through comps.metrics; None without one."""
    if not _B3_TICKER.match(t):
        return None
    try:
        if not store.one("SELECT 1 AS x FROM sqlite_master WHERE type='table' AND name='brapi_pro_quote'"):
            return None
        r = store.one("SELECT * FROM brapi_pro_quote WHERE ticker=? ORDER BY fetched_epoch DESC LIMIT 1", (t,))
        if not r:
            return None
        from . import comps
        m = comps.metrics({"ticker": t, "data": json.loads(r["payload_json"]), "source": r["source"],
                           "ingested_at": r["ingested_at"]})
    except Exception:  # noqa: BLE001 — a cache we cannot read is a cache we do not have
        return None
    return ({"name": m.get("name"), "sector": m.get("sector"), "mcap": _pos(m.get("market_cap")),
             "pe": _pos(m.get("pe")), "ev_ebitda": _pos(m.get("ev_ebitda")), "div_yield": _yield(m.get("dy")),
             "consensus_target": _pos(m.get("target_mean")), "n_analysts": _pos(m.get("n_analysts"))},
            f"{r['source']} ({str(r['ingested_at'])[:10]})")


def _yahoo_symbol(t: str) -> str:
    from . import eeg
    return eeg.yahoo_symbol(t)[0]


def _yahoo_cached(t: str) -> tuple[dict, str] | None:
    """The newest cached Yahoo quoteSummary of the symbol (any module set), without network."""
    try:
        prefix = f"yf:qs:{_yahoo_symbol(t).upper()}:"
        best = None
        for r in store.rows("SELECT v FROM kv WHERE k >= ? AND k < ? LIMIT 20", (prefix, prefix + "￿")):
            rec = _j(r["v"], None)
            if isinstance(rec, dict) and isinstance(rec.get("data"), dict) and "epoch" in rec:
                if best is None or rec["epoch"] > best["epoch"]:
                    best = rec
    except Exception:  # noqa: BLE001
        return None
    return (best["data"], str(best.get("ingested_at") or "")) if best else None


def _yahoo_live(t: str) -> tuple[dict, str]:
    """Yahoo quoteSummary through its cache (ANR / EE use the same entry); network when it is stale."""
    from . import ee
    from .sources import yahoo
    res, fetched, _stale = yahoo.summary_cached(_yahoo_symbol(t), ee.MODULES)
    return res, str(fetched or "")


def _from_yahoo(res: dict) -> dict:
    sd = res.get("summaryDetail") or {}
    ks = res.get("defaultKeyStatistics") or {}
    fd = res.get("financialData") or {}
    pr = res.get("price") or {}
    n = _pos(fd.get("numberOfAnalystOpinions"))
    return {"name": pr.get("longName") or pr.get("shortName"), "currency": pr.get("currency") or sd.get("currency"),
            "mcap": _pos(sd.get("marketCap")) or _pos(pr.get("marketCap")),
            "pe": _pos(sd.get("trailingPE")) or _pos(ks.get("trailingPE")),
            "ev_ebitda": _pos(ks.get("enterpriseToEbitda")),
            "div_yield": _yield(sd.get("dividendYield")) if _fnum(sd.get("dividendYield")) is not None
            else _yield(sd.get("trailingAnnualDividendYield")),
            "consensus_target": _pos(fd.get("targetMeanPrice")), "n_analysts": int(n) if n else None}


def snapshot(ticker: str, prices_fn=None, *, live: bool = False, timeout: float | None = None) -> dict:
    """{ticker, name, currency, sector, price, price_date, chg_1d, chg_ytd, mcap, pe, ev_ebitda, div_yield (fraction),
    consensus_target, n_analysts, fields: {FIELD: value}, source, basis: {key: source}, asof, errors: {part: msg}}.
    Every part is soft (null + errors). Price from price_path (prices_fn in tests); multiples and consensus from the
    cached brapi Pro record, then Yahoo's quoteSummary — cached only, unless live=True (GET route)."""
    t = _norm_ticker(ticker)
    out = {"ticker": t, "name": None, "currency": None, "sector": None, "price": None, "price_date": None,
           "chg_1d": None, "chg_ytd": None, "mcap": None, "pe": None, "ev_ebitda": None, "div_yield": None,
           "consensus_target": None, "n_analysts": None, "fields": {}, "source": None, "basis": {},
           "asof": now_iso(), "errors": {}}
    jobs = {"price": lambda: price_path(t, prices_fn)}
    if live:
        jobs["yahoo"] = lambda: _yahoo_live(t)
    results: dict = {}
    pool = ThreadPoolExecutor(max_workers=len(jobs), thread_name_prefix="rms-snap")
    futs = {k: pool.submit(fn) for k, fn in jobs.items()}
    wait(list(futs.values()), timeout=SNAPSHOT_TIMEOUT if timeout is None else timeout)
    pool.shutdown(wait=False, cancel_futures=True)
    for k, f in futs.items():
        if not f.done():
            out["errors"][k] = "tempo esgotado / timed out"
            continue
        try:
            results[k] = f.result()
        except Exception as e:  # noqa: BLE001 — soft: the part stays null
            out["errors"][k] = f"{e}"[:200]
    sources: list[str] = []
    p = results.get("price")
    if p:
        bars = p.get("bars") or []
        out["price"], out["price_date"] = p.get("last"), p.get("date")
        if len(bars) >= 2 and bars[-2][1]:
            out["chg_1d"] = bars[-1][1] / bars[-2][1] - 1
        y0 = f"{str(p.get('date'))[:4]}-01-01"
        prev = [b for b in bars if b[0] < y0]
        if prev and prev[-1][1] and p.get("last"):
            out["chg_ytd"] = p["last"] / prev[-1][1] - 1
        sources.append(p.get("source") or "price_path")
        out["basis"]["price"] = p.get("source") or "price_path"
    for k, v in _sec_info(t).items():
        out[k] = v
        out["basis"][k] = "cadastro / security cache"
    parts: list[tuple[dict, str]] = []
    b = _brapi_cached(t)
    if b:
        parts.append(b)
    y = None
    if "yahoo" in results:
        y = results["yahoo"]
    elif not (b and all(b[0].get(k) is not None for k in ("mcap", "pe", "consensus_target"))):
        y = _yahoo_cached(t)
    if y and isinstance(y[0], dict):
        parts.append((_from_yahoo(y[0]), f"Yahoo Finance ({y[1][:10]})" if y[1] else "Yahoo Finance"))
    for vals, src in parts:
        used = False
        for k, v in vals.items():
            if v is not None and out.get(k) is None:
                out[k] = v
                out["basis"][k] = src
                used = True
        if used:
            sources.append(src)
    if all(out[k] is None for k in ("mcap", "pe", "ev_ebitda", "div_yield")):
        out["errors"].setdefault("fundamentals", "sem dados em cache (abra COMP / ANR) / no cached data (open COMP / ANR)")
    if out["consensus_target"] is None:
        out["errors"].setdefault("consensus", "sem consenso em cache / no cached consensus")
    try:
        out["fields"] = {f: v["value"] for f, v in field_current(t).items()}
    except Exception as e:  # noqa: BLE001
        out["errors"]["fields"] = f"{e}"[:200]
    out["source"] = " + ".join(dict.fromkeys(sources)) or None
    return out


# ---------------------------------------------------------------- ticker detection

_CASHTAG = re.compile(r"(?<![\w$])\$([A-Za-z][A-Za-z0-9]{0,9}(?:\.[A-Za-z]{1,3})?)\b")
_EXCHANGE = re.compile(r"\b([A-Z0-9]{1,6}(?:[./][A-Z])?)\s+(US|UN|UW|UQ|UA|UR|BZ|BS|LN|GR|GY|FP|NA|SM|IM|SW|SE|JP|JT|"
                       r"HK|CN|CT|AU|AT)(?:\s+Equity)?\b")
_B3 = re.compile(r"\b([A-Z]{4}(?:3|4|5|6|7|8|11|31|32|33|34|35|39))\b")
_CAPS = re.compile(r"\b([A-Z][A-Z0-9]{1,9}(?:\.[A-Z]{1,3})?)\b")
_EXCH_SUFFIX = {"LN": ".L", "GR": ".DE", "GY": ".DE", "FP": ".PA", "NA": ".AS", "SM": ".MC", "IM": ".MI",
                "SW": ".SW", "SE": ".SW", "JP": ".T", "JT": ".T", "HK": ".HK", "CN": ".TO", "CT": ".TO", "AU": ".AX",
                "AT": ".AX"}
_STOP = set("""A I AN AND ARE AS AT BE BY DO FOR FROM IF IN IS IT NO NOT OF ON OR SO THE TO UP US WE OUR ALL NEW
ONE TWO ANY CEO CFO COO CTO IR EPS EBIT EBITDA GDP CPI PIB USD BRL EUR GBP JPY CNY ESG ROE ROIC ROA FCF YTD QOQ YOY FY
TTM LTM NAV IPO M&A AI ML API ETF REIT FII CDI SELIC IPCA IGPM PMI BUY SELL HOLD ADD REDUCE NOTE NOTES Q1 Q2 Q3 Q4
H1 H2 TBD NA NM OK OBS DE DA DO DOS DAS EM UM UMA SA LTDA INC CORP CO PLC AG NV SE BV""".split())
_NAME_DROP = {"S", "A", "SA", "CIA", "COMPANHIA", "LTDA", "INC", "CORP", "CORPORATION", "HOLDING", "HOLDINGS",
              "PARTICIPACOES", "PART", "PARTICIPACAO", "EM", "RECUPERACAO", "JUDICIAL", "ON", "PN", "UNT", "NM", "N1",
              "N2", "MA", "DE", "DO", "DA", "DOS", "DAS", "E", "THE", "CO", "PLC", "GROUP", "GRUPO"}
_NAME_STOP = {"BRASIL", "BRASILEIRA", "BRASILEIRO", "BANCO", "ENERGIA", "NOVA", "MERCADO", "GLOBAL", "AMERICA",
              "SANEAMENTO", "INDUSTRIA", "INDUSTRIAS", "SERVICOS", "INVESTIMENTOS", "CAPITAL", "SEGUROS", "FINANCEIRA",
              "ALIANCA", "GERAL", "UNIAO", "TECNOLOGIA", "AGRO", "CASA", "SAUDE", "EDUCACAO", "LOGISTICA", "REAL",
              "ESTADO", "BOLSA", "FUNDO", "VIDA", "MAIS", "MELHOR", "PLANO", "RENDA", "TOTAL", "FORTE", "SUL", "NORTE"}
_name_idx: dict = {"at": 0.0, "n": -1, "idx": {}, "names": {}}
_name_lock = threading.Lock()


def _ascii_words(s: str) -> list[str]:
    s = "".join(ch for ch in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(ch))
    return re.findall(r"[A-Z0-9]+", s.upper())


def _class_rank(t: str) -> tuple:
    m = re.search(r"(\d+)$", t)
    return ({"11": 0, "4": 1, "3": 2}.get(m.group(1) if m else "", 3), t)


def _names() -> tuple[dict, dict]:
    """({(WORD, …): ticker}, {ticker: name}) from the security / company cache, rebuilt every 10 minutes when the
    cache changed (bounded to 30 000 rows)."""
    now = time.time()
    try:
        count = store.one("SELECT COUNT(*) AS n FROM security")["n"]
    except sqlite3.Error:
        count = 0
    with _name_lock:
        if now - _name_idx["at"] < 600 and _name_idx["n"] == count:
            return _name_idx["idx"], _name_idx["names"]
    try:
        rows = store.rows("SELECT s.ticker, s.name, c.trade_name, c.name AS legal FROM security s "
                          "LEFT JOIN company c ON c.cd_cvm = s.cd_cvm WHERE s.ticker IS NOT NULL LIMIT 30000")
    except sqlite3.Error:
        rows = []
    cand: dict = {}
    names: dict = {}
    for r in rows:
        t = str(r["ticker"] or "").upper()
        if not TICKER_RE.match(t):
            continue
        names[t] = r["name"] or r["trade_name"] or r["legal"]
        for nm in {r["name"], r["trade_name"]}:
            words = [w for w in _ascii_words(nm or "")]
            while words and words[-1] in _NAME_DROP:
                words.pop()
            while words and words[0] in _NAME_DROP:
                words.pop(0)
            if not words or len(words) > 3:
                continue
            if len(words) == 1 and (len(words[0]) < 4 or words[0] in _NAME_STOP or words[0].isdigit()):
                continue
            cand.setdefault(tuple(words), set()).add(t)
    idx = {k: sorted(v, key=_class_rank)[0] for k, v in cand.items()}
    with _name_lock:
        _name_idx.update(at=now, n=count, idx=idx, names=names)
    return idx, names


def _known_tickers() -> dict:
    """{symbol: ticker} for the tickers the user already has research or fields on (NVDA → NVDA.US)."""
    out: dict = {}
    try:
        rows = store.rows("SELECT ticker FROM rms_doc_ticker UNION SELECT ticker FROM rms_field_value LIMIT 5000")
    except sqlite3.Error:
        return out
    for r in rows:
        t = r["ticker"]
        out.setdefault(t, t)
        if t.endswith(".US"):
            out.setdefault(t[:-3], t)
    return out


def detect(text: str) -> list[dict]:
    """Tickers mentioned in a text → [{ticker, name, how}] in order of first mention (at most 30): $CASHTAGS,
    Bloomberg-style "NVDA US" / "PETR4 BZ", B3 codes (PETR4, TAEE11), upper-case symbols of securities the user already
    has research on, and company names of the local security cache ("Petrobras", "Itaú Unibanco")."""
    _db()
    s = str(text or "")[:200_000]
    found: dict = {}

    def add(pos: int, t: str, how: str) -> None:
        t = t.upper()
        if TICKER_RE.match(t) and (t not in found or pos < found[t][0]):
            found[t] = (pos, how if t not in found else found[t][1])

    for m in _CASHTAG.finditer(s):
        sym = m.group(1).upper()
        base, _, suf = sym.partition(".")
        if _B3_TICKER.match(base) and suf in ("", "SA"):
            add(m.start(), base, "cashtag")
        elif not suf or suf == "US":
            add(m.start(), f"{base}.US", "cashtag")
        elif len(suf) == 1:
            add(m.start(), f"{base}.{suf}.US", "cashtag")
        else:
            add(m.start(), f"{base}.{suf}.YF", "cashtag")
    for m in _EXCHANGE.finditer(s):
        sym, ex = m.group(1).replace("/", "."), m.group(2)
        if sym in _STOP:
            continue
        if ex in ("BZ", "BS"):
            add(m.start(), sym, "exchange")
        elif ex in _EXCH_SUFFIX:
            add(m.start(), f"{sym}{_EXCH_SUFFIX[ex]}.YF", "exchange")
        else:
            add(m.start(), f"{sym}.US", "exchange")
    for m in _B3.finditer(s):
        add(m.start(), m.group(1), "b3")
    known = _known_tickers()
    if known:
        for m in _CAPS.finditer(s):
            w = m.group(1)
            if w not in _STOP and w in known:
                add(m.start(), known[w], "ticker")
    idx, names = _names()
    if idx:
        toks = [(m.start(), m.group(0)) for m in re.finditer(r"[^\W_]+", s[:100_000])]
        words = [(_ascii_words(w) or [""])[0] for _p, w in toks]
        for i, (pos, tok) in enumerate(toks):
            if not tok[:1].isupper():
                continue
            for n in (3, 2, 1):
                key = tuple(words[i:i + n])
                if len(key) < n or key not in idx or not all(toks[j][1][:1].isupper() for j in range(i, i + n)):
                    continue
                # "Vale lembrar…": a short capitalised word at a sentence start is too often a plain word
                if n == 1 and not tok.isupper() and len(tok) < 6:
                    before = s[:pos].rstrip()
                    if not before or before[-1] in ".!?:\n#-*>":
                        continue
                add(pos, idx[key], "name")
                break
    out = []
    for t, (_pos, how) in sorted(found.items(), key=lambda kv: kv[1][0])[:30]:
        out.append({"ticker": t, "name": names.get(t), "how": how})
    return out


# ---------------------------------------------------------------- field definitions (user fields)

def _options(x) -> list[dict]:
    if not isinstance(x, list) or not x:
        raise ValueError("enum: informe as opções / enum: give the options")
    if len(x) > 50:
        raise ValueError("enum: até 50 opções / at most 50 options")
    out, seen = [], set()
    for i, o in enumerate(x):
        o = o if isinstance(o, dict) else {"value": o}
        v = _str(o.get("value"), 40, "option", required=True)
        if v.lower() in seen:
            raise ValueError(f"opção repetida / duplicate option: {v}")
        seen.add(v.lower())
        item = {"value": v, "order": i + 1, "label_pt": _str(o.get("label_pt"), 60, "label_pt") or v,
                "label_en": _str(o.get("label_en"), 60, "label_en") or v}
        color = _str(o.get("color"), 30, "color")
        if color:
            if not re.fullmatch(r"[a-z][a-z0-9\-]*", color):
                raise ValueError("color: nome de token / token name")
            item["color"] = color
        out.append(item)
    return out


def field_def_save(d) -> dict:
    """Create or update a user field {field: UD_<SET>_<NAME>, label_en, label_pt?, kind, options? (enum), unit?}.
    Built-in fields cannot change; the kind of a field with values cannot change."""
    conn = _db()
    if not isinstance(d, dict):
        raise ValueError("def deve ser um objeto / def must be an object")
    f = str(d.get("field") or "").strip().upper()
    if not FIELD_RE.match(f) or len(f) > 60:
        raise ValueError("campo: UD_<CONJUNTO>_<NOME> (A-Z, 0-9, _) / field: UD_<SET>_<NAME> (A-Z, 0-9, _)")
    if f in BUILTIN:
        raise ValueError(f"{f}: campo padrão não pode ser alterado / built-in field cannot be changed")
    old = field_def(f)
    kind = str(d.get("kind") or (old or {}).get("kind") or "text").strip().lower()
    if kind not in KINDS:
        raise ValueError(f"kind: {', '.join(KINDS)}")
    if old and old["kind"] != kind and store.one("SELECT 1 AS x FROM rms_field_value WHERE field=? LIMIT 1", (f,)):
        raise ValueError(f"{f}: tem valores, o tipo não pode mudar / has values, the kind cannot change")
    label_en = _str(d.get("label_en", (old or {}).get("label_en")), 80, "label_en", required=True)
    label_pt = _str(d.get("label_pt", (old or {}).get("label_pt")), 80, "label_pt") or label_en
    opts = _options(d.get("options", (old or {}).get("options"))) if kind == "enum" else None
    unit = _str(d.get("unit", (old or {}).get("unit")), 20, "unit")
    if not old:
        n = store.one("SELECT COUNT(*) AS n FROM rms_field_def WHERE builtin=0")["n"]
        if n >= MAX_USER_FIELDS:
            raise ValueError(f"até {MAX_USER_FIELDS} campos próprios / at most {MAX_USER_FIELDS} user fields")
    ordinal = old["ordinal"] if old else (store.one("SELECT COALESCE(MAX(ordinal), 0) AS n FROM rms_field_def")["n"] + 1)
    with conn:
        conn.execute("INSERT INTO rms_field_def (field, label_pt, label_en, kind, options, unit, builtin, ordinal, "
                     "created_at) VALUES (?,?,?,?,?,?,0,?,?) ON CONFLICT(field) DO UPDATE SET label_pt=excluded.label_pt, "
                     "label_en=excluded.label_en, kind=excluded.kind, options=excluded.options, unit=excluded.unit",
                     (f, label_pt, label_en, kind, json.dumps(opts, ensure_ascii=False) if opts else None, unit, ordinal,
                      now_iso()))
    return field_def(f)


def field_def_delete(field, force: bool = False) -> dict:
    conn = _db()
    f = str(field or "").strip().upper()
    d = field_def(f)
    if not d:
        raise NotFound(f"campo {f} não encontrado / field {f} not found")
    if d["builtin"]:
        raise ValueError(f"{f}: campo padrão não pode ser apagado / built-in field cannot be deleted")
    n = store.one("SELECT COUNT(*) AS n FROM rms_field_value WHERE field=?", (f,))["n"]
    if n and not force:
        raise ValueError(f"{f}: tem {n} valores; use force / has {n} values; use force")
    with conn:
        conn.execute("DELETE FROM rms_field_value WHERE field=?", (f,))
        conn.execute("DELETE FROM rms_field_def WHERE field=?", (f,))
    return {"ok": True, "deleted": f, "values_deleted": n}


def field_undo(value_id) -> dict:
    """Delete one value row (a mistaken entry): the field falls back to the row before it."""
    conn = _db()
    vid = _id(value_id, "value_id")
    r = store.one("SELECT id, ticker, field FROM rms_field_value WHERE id=?", (vid,))
    if not r:
        raise NotFound(f"valor {vid} não encontrado / value {vid} not found")
    with conn:
        conn.execute("DELETE FROM rms_field_value WHERE id=?", (vid,))
    return {"ok": True, "deleted": vid, "ticker": r["ticker"], "field": r["field"], "current": field_current(r["ticker"])}


# ---------------------------------------------------------------- meta

def inbox_dir():
    return config.STATE_DIR / "rms" / "inbox"


def _inbox_pending() -> int:
    d = inbox_dir()
    try:
        return sum(1 for p in d.iterdir() if p.is_file() and not p.name.startswith((".", "~$"))
                   and not p.name.lower().endswith((".tmp", ".part", ".crdownload")))
    except OSError:
        return 0


def meta() -> dict:
    _db()
    active = "status!='archived'"
    counts = {
        "docs": store.one(f"SELECT COUNT(*) AS n FROM rms_doc WHERE {active}")["n"],
        "drafts": store.one("SELECT COUNT(*) AS n FROM rms_doc WHERE status='draft'")["n"],
        "archived": store.one("SELECT COUNT(*) AS n FROM rms_doc WHERE status='archived'")["n"],
        "tickers": store.one(f"SELECT COUNT(DISTINCT t.ticker) AS n FROM rms_doc_ticker t JOIN rms_doc d ON d.id=t.doc_id "
                             f"WHERE d.{active}")["n"],
        "fields": store.one("SELECT COUNT(*) AS n FROM (SELECT DISTINCT ticker, field FROM rms_field_value)")["n"],
    }

    def distinct(col: str) -> list[str]:
        return [r["v"] for r in store.rows(f"SELECT DISTINCT {col} AS v FROM rms_doc WHERE {col} IS NOT NULL AND {col}!='' "
                                           f"ORDER BY {col} COLLATE NOCASE LIMIT 500")]

    def labels(col: str, key: str) -> list[dict]:
        return [{key: r["v"], "n": r["n"]} for r in store.rows(
            f"SELECT j.value AS v, COUNT(*) AS n FROM rms_doc d, json_each(d.{col}) j WHERE d.{active} "
            f"GROUP BY j.value ORDER BY n DESC, j.value LIMIT 300")]

    by_type = {r["doc_type"]: r["n"] for r in store.rows(
        f"SELECT doc_type, COUNT(*) AS n FROM rms_doc WHERE {active} GROUP BY doc_type")}
    recent = store.rows(f"SELECT * FROM rms_doc WHERE {active} ORDER BY updated_at DESC, id DESC LIMIT 10")
    return {
        "counts": counts, "teams": distinct("team"), "owners": distinct("owner"), "communities": distinct("community"),
        "tags": labels("tags", "tag"), "topics": labels("topics", "topic"),
        "types": [{"doc_type": k, "n": by_type.get(k, 0), "label_pt": pt, "label_en": en} for k, (pt, en) in DOC_TYPES.items()],
        "sources": distinct("source"), "templates": sorted({r["v"] for r in store.rows(
            "SELECT DISTINCT template AS v FROM rms_doc WHERE template IS NOT NULL")}),
        "tickers": [{"ticker": r["ticker"], "n": r["n"]} for r in store.rows(
            f"SELECT t.ticker, COUNT(*) AS n FROM rms_doc_ticker t JOIN rms_doc d ON d.id=t.doc_id WHERE d.{active} "
            f"GROUP BY t.ticker ORDER BY n DESC, t.ticker LIMIT 500")],
        "recent": [summary(r) for r in recent],
        "inbox": {"path": str(inbox_dir()), "pending": _inbox_pending()},
        "defaults": defaults(), "fts": fts_available(),
    }


# ---------------------------------------------------------------- HTTP handlers

def _q(q, k: str) -> str:
    return str(q.get(k) or "").strip()


def _qint(q, k: str, default: int) -> int:
    v = _q(q, k)
    try:
        return int(v) if v else default
    except ValueError:
        raise ValueError(f"{k}: inteiro / integer") from None


def h_docs(q):
    """Research documents (notes, models, updates…) newest first: ?ticker=&type=&tag=&owner=&team=&status=&source=
    &template=&q=&limit=50&offset=0&sort=date|updated|title (comma lists match any; archived only with status=archived)."""
    return list_docs(ticker=_q(q, "ticker"), doc_type=_q(q, "type"), tag=_q(q, "tag"), owner=_q(q, "owner"),
                     team=_q(q, "team"), status=_q(q, "status"), source=_q(q, "source"), template=_q(q, "template"),
                     q=_q(q, "q"), limit=_qint(q, "limit", 50), offset=_qint(q, "offset", 0), sort=_q(q, "sort") or "date")


def h_doc(q, did):
    """One research document: text, tickers, tags, frozen data snapshot, fields it set, attachments, comments, versions."""
    return get_doc(int(did))


def h_version(q, did, v):
    """A saved version of a research document: title, body, type, tickers, tags and when it was saved."""
    return get_version(int(did), int(v))


def h_attachment(q, aid):
    """The bytes of a research document's attachment, as a download."""
    from .docviewer import Raw
    a, data = attachment_bytes(int(aid))
    name = a["name"] or "arquivo"
    ascii_name = re.sub(r"[^A-Za-z0-9._ ()\-]+", "_", name).strip() or "arquivo"
    mime = a["mime"] if a["mime"] and _MIME_RE.match(a["mime"]) else "application/octet-stream"
    return Raw(data, mime, {
        "Content-Disposition": f"attachment; filename=\"{ascii_name[:120]}\"; filename*=UTF-8''{urllib.parse.quote(name)}",
        "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
        "Content-Security-Policy": "sandbox; default-src 'none'"})


ATT_TEXT_PAGE = 20_000      # characters of an attachment's text per page (h_attachment_text)
ATT_TEXT_PAGE_MAX = 200_000


def attachment_text(attachment_id, offset: int = 0, limit: int = ATT_TEXT_PAGE) -> dict:
    """An attachment's metadata and a page of the text extracted when it was attached (what the search indexes)."""
    _db()
    aid = _id(attachment_id, "attachment_id")
    a = store.one("SELECT a.id, a.doc_id, a.name, a.mime, a.size, a.sha256, a.text, a.created_at, d.title AS doc_title "
                  "FROM rms_attachment a LEFT JOIN rms_doc d ON d.id = a.doc_id WHERE a.id=?", (aid,))
    if not a:
        raise NotFound(f"anexo {aid} não encontrado / attachment {aid} not found")
    offset = max(0, int(offset))
    limit = max(1, min(int(limit), ATT_TEXT_PAGE_MAX))
    text = a.pop("text") or ""
    page = text[offset:offset + limit]
    end = offset + len(page)
    sha = a["sha256"] or ""
    a["has_file"] = bool(re.fullmatch(r"[0-9a-f]{64}", sha)) and (files_dir() / sha).is_file()
    a.update(text=page, offset=offset, text_chars=len(text), truncated=end < len(text),
             next_offset=end if end < len(text) else None,
             note=None if text else "sem texto extraído (imagem, arquivo protegido ou formato sem leitor) / no extracted "
                                    "text (image, protected file or a format without a reader)")
    return a


def h_attachment_text(q, aid):
    """The text extracted from a research attachment (for reading and for ASK), with its metadata; never the file bytes.

    offset: first character (default 0). limit: characters per page (default 20000, at most 200000). has_file says
    whether the file itself is on this computer."""
    return attachment_text(int(aid), _qint(q, "offset", 0), _qint(q, "limit", ATT_TEXT_PAGE))


def h_templates(q):
    """Research templates (BUYSIDE EQ, EQ EVAL, NOTE): title pattern, markdown skeleton and the UD fields each asks for."""
    return {"templates": templates(), "groups": TEMPLATE_GROUPS}


def h_field_defs(q):
    """Custom data field definitions (UD_*): label, kind, options; idea stages and recommendations."""
    return {"defs": field_defs(), "stages": STAGES, "recs": RECS}


def h_fields(q, ticker):
    """Current custom data fields (UD_*) of a security: idea stage, recommendation, targets, thesis… with dates."""
    t = _norm_ticker(ticker)
    return {"ticker": t, "current": field_current(t), "defs": field_defs()}


def h_field_history(q, ticker):
    """Every value a security's custom data fields took, oldest first: ?field=UD_…"""
    t = _norm_ticker(ticker)
    f = _q(q, "field").upper() or None
    return {"ticker": t, "field": f, "rows": field_history(t, f)}


def h_kpi(q, ticker):
    """KPI log of a security: expected vs actual per period, consensus and surprise."""
    return kpis(ticker)


def h_searches(q):
    """Saved research searches and how many new documents each alert has."""
    return searches()


def h_alerts(q):
    """New research documents matching the saved searches with an alert, since they were last seen: ?limit=50"""
    return alerts(max(1, min(_qint(q, "limit", 50), 200)))


def h_meta(q):
    """Research library overview: counts, teams, owners, tags, topics, document types, tickers, recent documents."""
    return meta()


def h_snapshot(q, ticker):
    """Data block of a security for a research note: price, 1-day and YTD change, market cap, P/E, EV/EBITDA,
    dividend yield, consensus target, current UD fields: ?live=0 (cached data only)."""
    return snapshot(ticker, live=_q(q, "live") not in ("0", "false") and config.MODE != "fixtures")


# ---------------------------------------------------------------- POST /api/rms

def _b64(x) -> bytes:
    import base64
    import binascii
    s = str(x or "")
    if "," in s[:200] and s.startswith("data:"):
        s = s.split(",", 1)[1]
    if len(s) > (MAX_ATTACHMENT * 4) // 3 + 1024:
        raise ValueError(f"anexo maior que {MAX_ATTACHMENT // 1_048_576} MB / attachment larger than "
                         f"{MAX_ATTACHMENT // 1_048_576} MB")
    try:
        return base64.b64decode(s, validate=False)
    except (binascii.Error, ValueError):
        raise ValueError("base64 inválido / invalid base64") from None


def _op_comment(b, _p):
    c = add_comment(b.get("id") or b.get("doc_id"), b.get("body"), b.get("quote"), b.get("parent_id"), b.get("author"))
    return {"ok": True, "comment": c, "comments": _comments(c["doc_id"])}


def _op_comment_edit(b, _p, resolved_only: bool = False):
    if resolved_only:
        c = edit_comment(b.get("comment_id"), resolved=bool(b.get("resolved", True)))
    else:
        c = edit_comment(b.get("comment_id"), body=b.get("body"),
                         resolved=None if "resolved" not in b else bool(b.get("resolved")))
    return {"ok": True, "comment": c, "comments": _comments(c["doc_id"])}


def _op_comment_delete(b, _p):
    r = delete_comment(b.get("comment_id"))
    return {"ok": True, "deleted": r["deleted"], "comments": _comments(r["doc_id"])}


def _op_fields(b, _p):
    did = b.get("doc_id")
    did = None if did in (None, "", 0) else _row(did)["id"]
    r = field_set(b.get("ticker"), b.get("values"), as_of=b.get("as_of"), author=defaults()["owner"], doc_id=did,
                  source="manual", comment=b.get("comment"))
    return {"ok": True, **r, "current": field_current(r["ticker"])}


def _op_defaults(b, _p):
    kw = {k: b[k] for k in ("owner", "team") if k in b}
    return {"ok": True, "defaults": set_defaults(**kw)}


def _doc_ok(d: dict) -> dict:
    return {"ok": True, "doc": d}


_OPS = {
    "create": lambda b, p: _doc_ok(create_doc(b.get("doc"), p)),
    "update": lambda b, p: _doc_ok(update_doc(b.get("id"), b.get("doc"), b.get("base_version"), p)),
    "delete": lambda b, p: delete_doc(b.get("id")),
    "archive": lambda b, p: _doc_ok(archive_doc(b.get("id"), bool(b.get("archived", True)))),
    "pin": lambda b, p: _doc_ok(pin_doc(b.get("id"), bool(b.get("pinned", True)))),
    "duplicate": lambda b, p: _doc_ok(duplicate_doc(b.get("id"), p)),
    "restore_version": lambda b, p: _doc_ok(restore_version(b.get("id"), b.get("version"), p)),
    "comment": _op_comment,
    "comment_edit": _op_comment_edit,
    "comment_resolve": lambda b, p: _op_comment_edit(b, p, resolved_only=True),
    "comment_delete": _op_comment_delete,
    "attach": lambda b, p: {"ok": True, "attachment": attach(b.get("id") or b.get("doc_id"), b.get("name"),
                                                             _b64(b.get("base64")), b.get("mime"))},
    "detach": lambda b, p: detach(b.get("attachment_id")),
    "fields": _op_fields,
    "field_undo": lambda b, p: field_undo(b.get("value_id")),
    "field_def": lambda b, p: {"ok": True, "def": field_def_save(b.get("def"))},
    "field_def_delete": lambda b, p: field_def_delete(b.get("field"), bool(b.get("force"))),
    "kpi": lambda b, p: {"ok": True, "kpi": kpi_save(b.get("kpi"))},
    "kpi_delete": lambda b, p: kpi_delete(b.get("id")),
    "search_save": lambda b, p: {"ok": True, "search": search_save(b.get("search"))},
    "search_delete": lambda b, p: search_delete(b.get("id")),
    "alerts_seen": lambda b, p: alerts_seen(b.get("id")),
    "detect": lambda b, p: {"ok": True, "tickers": detect(str(b.get("text") or ""))},
    "defaults": _op_defaults,
}


def op(body, prices_fn=None) -> dict:
    """POST /api/rms {op, ...}: documents, comments, attachments, fields, KPIs, saved searches, detection, defaults."""
    if not isinstance(body, dict):
        raise ValueError("corpo deve ser um objeto JSON / body must be a JSON object")
    kind = str(body.get("op") or "").strip().lower()
    fn = _OPS.get(kind)
    if fn is None:
        raise ValueError(f"op deve ser uma de / op must be one of: {', '.join(_OPS)}")
    return fn(body, prices_fn)


ROUTES_GET = [
    (r"^/api/rms/docs$", h_docs),
    (r"^/api/rms/docs/(\d+)$", h_doc),
    (r"^/api/rms/docs/(\d+)/versions/(\d+)$", h_version),
    (r"^/api/rms/attachments/(\d+)$", h_attachment),
    (r"^/api/rms/attachments/(\d+)/text$", h_attachment_text),
    (r"^/api/rms/templates$", h_templates),
    (r"^/api/rms/fields/defs$", h_field_defs),  # before the ticker pattern, which "defs" would match
    (r"^/api/rms/fields/([A-Za-z0-9.\-^=]+)$", h_fields),
    (r"^/api/rms/fields/([A-Za-z0-9.\-^=]+)/history$", h_field_history),
    (r"^/api/rms/kpi/([A-Za-z0-9.\-^=]+)$", h_kpi),
    (r"^/api/rms/searches$", h_searches),
    (r"^/api/rms/alerts$", h_alerts),
    (r"^/api/rms/meta$", h_meta),
    (r"^/api/rms/snapshot/([A-Za-z0-9.\-^=]+)$", h_snapshot),
]
ROUTES_POST = [(r"^/api/rms$", lambda body: op(body))]
