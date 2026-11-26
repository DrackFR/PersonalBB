"""NSE: full-text search over the terminal's own corpus (SQLite FTS5; LIKE when the build lacks FTS5).

Public index (nse_doc + the external-content FTS5 table nse_fts — ASK and the MCP bridge read it):
  news — Brazil news feed items (title + the feed's lead, ≤300 characters). Mirrors the feed: items it drops
         (60-day retention, or reclassified off-topic) leave the index too.
  bi   — international press, trade press, central banks and research: the items of bi_item (bi_feed.py's research
         store and newspages.py's international feeds; title + the feed's lead). Mirrors that table too.
  cvm  — CVM IPE filings of every listed company, read from the yearly open-data files already in the raw
         cache (ipe_cia_aberta_<year>.zip — DOCS, NEWS DOCS and ALRT download them; search downloads nothing).
         Same key as ALRT ("CVM:<protocol>:<version>"), so a filing is indexed once.
Personal partition (nse_pdoc + nse_pfts, ai_exposure class personal): what derives from the user's watch lists and
reading history —
  cvm/sec — the ALRT alert log (the CVM and SEC alerts of the watched tickers);
  doc     — documents fetched through the in-terminal viewer (docviewer.py, kv 'doc:<url>': opened by the user, or by
            ERN for every W-list company): HTML/TXT/XML text (first 200k characters, inline-XBRL header removed) and the
            text of PDFs the stdlib reader can follow (pdftext: machine-generated files; scans by title only).
It is searched only when the request asks for it (/api/nse?personal=1, the NSE panel) and comes back apart, under
"personal"; ASK sees it only with the opt-in (without it the parameter is stripped before the handler runs), the MCP
bridge never (ai_exposure.STRIP_UNLESS_PERSONAL / REDACT).
Not indexed: the SEC submissions files of the raw cache. ALRT kept one per watched US ticker and the same file serves
DESC/DOCS/launchpad, so the set of cached CIKs is the US watch list and the two cannot be told apart.
Index version: nse_state row '_index', plus a content check (rows only an older version writes: _OLD_ROWS). An older
index is dropped at worker boot (boot(), when the database is writable), on first use or at the next refresh; until
then ai_exposure refuses every nse_* table to the assistant (index_current()). Workers of nse capability 1 open the
database read-only (schema.MIN_WRITER["nse"] = 2).
Search syntax: words (prefix match, accent-insensitive), "exact phrase", -excluded. Highlights are
marked with \\x02 … \\x03 for the UI to render (it escapes everything else).
"""

import hashlib
import html
import json
import re
import sqlite3
import threading
import time
import zipfile
from datetime import datetime, timedelta, timezone

from . import config, store
from .net import now_iso

REFRESH_EVERY = 60
DOC_TEXT_MAX = 200_000
DOC_EXTRACT_VERSION = "1"
PDF_EXTRACT_VERSION = "pdf1"  # PDFs indexed by title only before DS/DOCV (BF-2) are read again with pdftext
PDF_MAX_BYTES = 8 * 1024 * 1024
PDF_PER_ROUND = 4             # a PDF takes a second or two to read: the rest waits for the next rounds
# 2: watch-list-derived documents left the public index (ALRT log -> nse_pdoc; cached SEC submissions no longer read).
# 3: viewer documents (reading history) moved to nse_pdoc too. An older index is dropped once and rebuilt.
INDEX_VERSION = "3"
SOURCES = ("news", "bi", "cvm", "sec", "doc")
SOURCE_LABEL = {"news": "Notícias / News", "bi": "Imprensa global e pesquisa / Global press and research", "cvm": "CVM IPE", "sec": "SEC EDGAR", "doc": "Documentos / Documents"}
MAX_TERMS = 12
H0, H1 = "\x02", "\x03"

_lock = threading.Lock()
_ready: set[int] = set()
_state = {"refreshed": 0.0, "last": None, "last_error": None, "fts": None}


def fts_available() -> bool:
    if _state["fts"] is None:
        try:
            sqlite3.connect(":memory:").execute("CREATE VIRTUAL TABLE t USING fts5(x)")
            _state["fts"] = True
        except sqlite3.OperationalError:
            _state["fts"] = False
    return _state["fts"]


SCHEMA = """
CREATE TABLE IF NOT EXISTS nse_doc (
  id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL UNIQUE, source TEXT NOT NULL, date TEXT, title TEXT NOT NULL,
  body TEXT, tags TEXT, link TEXT, tickers TEXT, sig TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_nse_doc_src ON nse_doc(source, date);
CREATE INDEX IF NOT EXISTS ix_nse_doc_link ON nse_doc(link);
CREATE TABLE IF NOT EXISTS nse_state (src TEXT PRIMARY KEY, version TEXT, indexed_at TEXT, n INTEGER);
CREATE TABLE IF NOT EXISTS nse_pdoc (
  id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL UNIQUE, source TEXT NOT NULL, date TEXT, title TEXT NOT NULL,
  body TEXT, tags TEXT, link TEXT, tickers TEXT, sig TEXT NOT NULL);
"""
FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS nse_fts USING fts5(title, body, tags, content='nse_doc', content_rowid='id',
  tokenize='unicode61 remove_diacritics 2');
CREATE TRIGGER IF NOT EXISTS nse_doc_ai AFTER INSERT ON nse_doc BEGIN
  INSERT INTO nse_fts(rowid, title, body, tags) VALUES (new.id, new.title, new.body, new.tags); END;
CREATE TRIGGER IF NOT EXISTS nse_doc_ad AFTER DELETE ON nse_doc BEGIN
  INSERT INTO nse_fts(nse_fts, rowid, title, body, tags) VALUES ('delete', old.id, old.title, old.body, old.tags); END;
CREATE TRIGGER IF NOT EXISTS nse_doc_au AFTER UPDATE ON nse_doc BEGIN
  INSERT INTO nse_fts(nse_fts, rowid, title, body, tags) VALUES ('delete', old.id, old.title, old.body, old.tags);
  INSERT INTO nse_fts(rowid, title, body, tags) VALUES (new.id, new.title, new.body, new.tags); END;
CREATE VIRTUAL TABLE IF NOT EXISTS nse_pfts USING fts5(title, body, tags, content='nse_pdoc', content_rowid='id',
  tokenize='unicode61 remove_diacritics 2');
CREATE TRIGGER IF NOT EXISTS nse_pdoc_ai AFTER INSERT ON nse_pdoc BEGIN
  INSERT INTO nse_pfts(rowid, title, body, tags) VALUES (new.id, new.title, new.body, new.tags); END;
CREATE TRIGGER IF NOT EXISTS nse_pdoc_ad AFTER DELETE ON nse_pdoc BEGIN
  INSERT INTO nse_pfts(nse_pfts, rowid, title, body, tags) VALUES ('delete', old.id, old.title, old.body, old.tags); END;
CREATE TRIGGER IF NOT EXISTS nse_pdoc_au AFTER UPDATE ON nse_pdoc BEGIN
  INSERT INTO nse_pfts(nse_pfts, rowid, title, body, tags) VALUES ('delete', old.id, old.title, old.body, old.tags);
  INSERT INTO nse_pfts(rowid, title, body, tags) VALUES (new.id, new.title, new.body, new.tags); END;
"""
_DROP = ("DROP TRIGGER IF EXISTS nse_doc_ai; DROP TRIGGER IF EXISTS nse_doc_ad; DROP TRIGGER IF EXISTS nse_doc_au; "
         "DROP TRIGGER IF EXISTS nse_pdoc_ai; DROP TRIGGER IF EXISTS nse_pdoc_ad; DROP TRIGGER IF EXISTS nse_pdoc_au; "
         "DROP TABLE IF EXISTS nse_fts; DROP TABLE IF EXISTS nse_pfts; DROP TABLE IF EXISTS nse_doc; "
           "DROP TABLE IF EXISTS nse_pdoc; DROP TABLE IF EXISTS nse_state;")


def _create(conn) -> None:
    conn.executescript(SCHEMA)
    if fts_available():
        conn.executescript(FTS_SCHEMA)


# Rows only an older NSE wrote (this code never does): public SEC rows from the cached submissions / the ALRT log,
# public viewer documents, the bookkeeping of those sources. Their presence means a worker from before the fix wrote
# here (one older than the schema_capability check, which schema.MIN_WRITER["nse"] does not stop), whatever the
# '_index' row says.
_OLD_ROWS = ("SELECT 1 FROM nse_doc WHERE source IN ('sec', 'doc') LIMIT 1",
             "SELECT 1 FROM nse_state WHERE src = 'alert' OR src LIKE 'sec:%' LIMIT 1")


def _stale(conn) -> bool:
    """The index is not this version's: no '_index' row of INDEX_VERSION, or rows only an older version writes."""
    row = conn.execute("SELECT version FROM nse_state WHERE src='_index'").fetchone()
    if not row or row[0] != INDEX_VERSION:
        return True
    return any(conn.execute(sql).fetchone() for sql in _OLD_ROWS)


def _reset(conn) -> None:
    """Drop the index (both partitions and the bookkeeping) and recreate it empty at this version."""
    conn.executescript(_DROP)
    _create(conn)
    conn.execute("INSERT OR REPLACE INTO nse_state(src, version, indexed_at, n) VALUES ('_index', ?, ?, 0)",
                 (INDEX_VERSION, now_iso()))
    conn.commit()


def _db():
    conn = store.db()
    if id(conn) not in _ready:
        _create(conn)
        if _stale(conn):  # an older index (or none): drop it, the next refresh rebuilds it
            _reset(conn)
        _ready.add(id(conn))
    return conn


def _fresh():
    """_db() checked again on every search / stats: an older worker running beside this one on the same database can
    write its (watch-list) rows after this connection was first checked — they are dropped before anything is served."""
    conn = _db()
    if _stale(conn):
        _reset(conn)
    return conn


# ---------------------------------------------------------------- indexing helpers

def index_current() -> bool:
    """Whether the index in the database is of this version (read only, never creates or drops anything): the
    assistant's policy refuses the nse_* tables while it is not — a stale index may still hold watch-list rows."""
    try:
        return not _stale(store.db())
    except sqlite3.Error:  # no index tables yet, or unreadable: nothing to serve
        return False


def boot() -> None:
    """Worker boot: drop an index of an older version now (cheap; the rebuild stays lazy, on the next search or
    refresh). A read-only database (C11) or a failure leaves it stale, and index_current() keeps it from the model."""
    try:
        conn = _db()
        if _stale(conn):  # checked again: _db() checks once per connection object
            _reset(conn)
    except Exception as e:  # noqa: BLE001 — boot goes on; the read side stays guarded
        _state["last_error"] = f"{type(e).__name__}: {e}"[:160]


def _sig(d: dict) -> str:
    if d.get("sig"):
        return d["sig"]
    raw = json.dumps([d.get(k) for k in ("source", "date", "title", "body", "tags", "link", "tickers")], ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _upsert(conn, docs, table: str = "nse_doc") -> int:
    """Insert or update by key into nse_doc (or the personal nse_pdoc); unchanged documents (same signature) are
    skipped. Returns rows written."""
    if table not in ("nse_doc", "nse_pdoc"):
        raise ValueError(table)
    n = 0
    for d in docs:
        sig = _sig(d)
        row = conn.execute(f"SELECT id, sig FROM {table} WHERE key=?", (d["key"],)).fetchone()
        if row and row[1] == sig:
            continue
        vals = (d["source"], d.get("date"), (d.get("title") or "")[:1000] or "—", d.get("body") or "", d.get("tags") or "",
                d.get("link"), d.get("tickers") or "", sig)
        if row:
            conn.execute(f"UPDATE {table} SET source=?, date=?, title=?, body=?, tags=?, link=?, tickers=?, sig=? WHERE id=?",
                         (*vals, row[0]))
        else:
            conn.execute(f"INSERT INTO {table}(source, date, title, body, tags, link, tickers, sig, key) VALUES (?,?,?,?,?,?,?,?,?)",
                         (*vals, d["key"]))
        n += 1
    return n


def _tick(ts) -> str:
    """Tickers stored space-padded (' PETR4 PETR3 ') so a LIKE '% PETR4 %' filter is exact."""
    ts = [t for t in dict.fromkeys(ts) if t]
    return f" {' '.join(ts)} " if ts else ""


def _get_state(src: str) -> dict:
    return store.one("SELECT * FROM nse_state WHERE src=?", (src,)) or {}


def _set_state(conn, src: str, version: str, n: int) -> None:
    conn.execute("INSERT OR REPLACE INTO nse_state(src, version, indexed_at, n) VALUES (?,?,?,?)", (src, version, now_iso(), n))


def _cvm_tickers() -> dict[str, list[str]]:
    from .sources.cvm import _norm_cvm
    out: dict[str, list[str]] = {}
    for r in store.rows("SELECT cd_cvm, ticker FROM security WHERE cd_cvm IS NOT NULL ORDER BY length(ticker), ticker"):
        out.setdefault(_norm_cvm(r["cd_cvm"]), []).append(r["ticker"])
    return out


# ---------------------------------------------------------------- sources

def index_news(conn) -> int:
    from . import newsfeed
    newsfeed._db()
    # Items not in the index yet (new, or back on-topic after a reclassification) plus the last 3 days (the feed
    # refreshes titles/leads the outlets corrected; unchanged rows are skipped by signature).
    recent = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat(timespec="seconds")
    rows = store.rows("SELECT n.key, n.source, n.category, n.title, n.summary, n.url, n.published_at, n.collected_at, n.tickers, n.topics "
                      "FROM news_item n LEFT JOIN nse_doc d ON d.key = 'news:' || n.key "
                      "WHERE n.off_topic IS NULL AND (d.id IS NULL OR n.collected_at >= ?) ORDER BY n.collected_at", (recent,))
    docs = []
    for r in rows:
        tickers, topics = json.loads(r["tickers"] or "[]"), json.loads(r["topics"] or "[]")
        pub = (newsfeed.SOURCE_BY_ID.get(r["source"]) or (None, r["source"]))[1]
        docs.append({"key": f"news:{r['key']}", "source": "news", "date": r["published_at"] or r["collected_at"], "title": r["title"],
                     "body": r["summary"] or "", "tags": " ".join([pub or "", r["category"] or "", *tickers, *topics]),
                     "link": r["url"], "tickers": _tick(tickers)})
    n = _upsert(conn, docs)
    # Mirror the feed: retention and off-topic reclassification remove items there, so here too.
    conn.execute("DELETE FROM nse_doc WHERE source='news' AND substr(key, 6) NOT IN (SELECT key FROM news_item WHERE off_topic IS NULL)")
    if rows:
        _set_state(conn, "news", max(r["collected_at"] for r in rows), store.one("SELECT COUNT(*) AS n FROM nse_doc WHERE source='news'")["n"])
    return n


def index_bi(conn) -> int:
    """bi_item (international press, trade press, central banks, research): public titles and leads. Which feeds the
    user turned off does not matter here: what was collected is searchable."""
    from . import bi_feed, newspages
    bi_feed._db()
    recent = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat(timespec="seconds")
    rows = store.rows("SELECT b.key, b.feed, b.kind, b.title, b.summary, b.url, b.published_at, b.collected_at, b.tickers, b.authors "
                      "FROM bi_item b LEFT JOIN nse_doc d ON d.key = 'bi:' || b.key "
                      "WHERE b.future = 0 AND (d.id IS NULL OR b.collected_at >= ?) ORDER BY b.collected_at", (recent,))
    docs = []
    for r in rows:
        tickers = json.loads(r["tickers"] or "[]")
        pub, _ = newspages.publisher_of(r["feed"])
        docs.append({"key": f"bi:{r['key']}", "source": "bi", "date": r["published_at"] or r["collected_at"], "title": r["title"],
                     "body": r["summary"] or "", "tags": " ".join([pub, r["kind"], *json.loads(r["authors"] or "[]")[:4], *tickers]),
                     "link": r["url"], "tickers": _tick(tickers)})
    n = _upsert(conn, docs)
    conn.execute("DELETE FROM nse_doc WHERE source='bi' AND substr(key, 4) NOT IN (SELECT key FROM bi_item)")
    if rows:
        _set_state(conn, "bi", max(r["collected_at"] for r in rows), store.one("SELECT COUNT(*) AS n FROM nse_doc WHERE source='bi'")["n"])
    return n


def _publishers(items: list[dict]) -> None:
    """publisher / code / summary of the news and bi hits (the outlet behind the story), for the reader and the Src column."""
    from . import newspages
    nk = [i["key"][5:] for i in items if i["source"] == "news"]
    bk = [i["key"][3:] for i in items if i["source"] == "bi"]
    src: dict[str, dict] = {}
    for keys, sql, pre in ((nk, "SELECT key, source AS s, summary, collected_at FROM news_item WHERE key IN ({})", "news:"),
                           (bk, "SELECT key, feed AS s, summary, collected_at FROM bi_item WHERE key IN ({})", "bi:")):
        if not keys:
            continue
        try:
            for r in store.rows(sql.format(",".join("?" * len(keys))), tuple(keys)):
                src[pre + r["key"]] = r
        except sqlite3.OperationalError:  # the feed's table does not exist in this database: the hit keeps its source only
            pass
    for i in items:
        if r := src.get(i["key"]):
            i["publisher"], i["code"] = newspages.publisher_of(r["s"])
            i["summary"] = r["summary"]
            i["story_key"] = r["key"]


def _filing_doc(key: str, source: str, date_: str, subject: str, company: str, category: str, typ: str, tickers: list[str],
                link: str) -> dict:
    return {"key": key, "source": source, "date": (date_ or "")[:10] or None, "title": subject or typ or category or "—",
            "body": "", "tags": " ".join(x for x in (company, category, typ if typ != category else "", *tickers) if x),
            "link": link, "tickers": _tick(tickers)}


def index_cvm_files(conn) -> int:
    from .sources import cvm
    folder = config.DATA_DIR / "raw" / "cvm"
    files = sorted(folder.glob("ipe_cia_aberta_*.zip")) if folder.exists() else []
    if not files:
        return 0
    tickers = None
    n = 0
    for path in files:
        st = path.stat()
        version = f"{st.st_mtime_ns}:{st.st_size}"
        if _get_state(f"cvm:{path.name}").get("version") == version:
            continue
        tickers = tickers if tickers is not None else _cvm_tickers()
        docs = []
        try:
            with zipfile.ZipFile(path) as z:
                member = next(m for m in z.namelist() if m.endswith(".csv"))
                with z.open(member) as fh:
                    for r in cvm._reader(fh):
                        cd = cvm._norm_cvm(cvm._pick(r, "Codigo_CVM", "CD_CVM"))
                        link = cvm._pick(r, "Link_Download")
                        proto = cvm._pick(r, "Protocolo_Entrega") or link
                        if not proto:
                            continue
                        cat, typ = cvm._pick(r, "Categoria"), cvm._pick(r, "Tipo")
                        docs.append(_filing_doc(f"CVM:{proto}:{cvm._pick(r, 'Versao') or '1'}", "cvm", cvm._pick(r, "Data_Entrega"),
                                                cvm._pick(r, "Assunto"), cvm._pick(r, "Nome_Companhia"), cat, typ,
                                                tickers.get(cd, []), link))
        except (OSError, zipfile.BadZipFile, StopIteration):
            continue  # a partial download: try again when the file changes
        n += _upsert(conn, docs)
        _set_state(conn, f"cvm:{path.name}", version, len(docs))
    return n


def index_alerts(conn) -> int:
    """ALRT's log (alerts.py tables), read only, into the personal partition nse_pdoc — never into the public nse_doc:
    the tickers it names are the user's watch list. Mirrors the log: alerts ALRT hid or dropped leave it too."""
    if not store.one("SELECT 1 AS x FROM sqlite_master WHERE type='table' AND name='alert_item'"):
        conn.execute("DELETE FROM nse_pdoc WHERE source != 'doc'")
        return 0
    conn.execute("DELETE FROM nse_pdoc WHERE source != 'doc' AND key NOT IN (SELECT key FROM alert_item WHERE hidden=0)")
    rows = store.rows("SELECT a.* FROM alert_item a LEFT JOIN nse_pdoc d ON d.key = a.key "
                      "WHERE a.hidden=0 AND d.id IS NULL AND a.key NOT LIKE 'doc:%' ORDER BY a.id")
    docs = []
    for r in rows:
        src = "sec" if r["source"] == "SEC" else "cvm"
        tickers = [r["ticker"]] if r["ticker"] else []
        if src == "sec":
            tickers += [t[:-3] for t in tickers if t.endswith(".US")]
        d = _filing_doc(r["key"], src, r["filed_date"], r["subject"], r["company"] or "", r["category"] or "", r["type"] or "",
                        tickers, r["link"])
        d["tickers"] = _tick([t for t in tickers if src != "sec" or t.endswith(".US")])
        docs.append(d)
    return _upsert(conn, docs, "nse_pdoc")


def _decode(data: bytes) -> str:
    m = re.search(rb"charset=[\"']?([A-Za-z0-9_\-]+)", data[:4096])
    for enc in ([m.group(1).decode("ascii", "ignore")] if m else []) + ["utf-8", "cp1252"]:
        try:
            return data.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("utf-8", errors="replace")


def html_text(data: bytes) -> tuple[str | None, str]:
    """(title, visible text) of an HTML filing — scripts, styles and the hidden inline-XBRL header removed."""
    s = _decode(data)
    m = re.search(r"<title[^>]*>(.*?)</title>", s, re.I | re.S)
    title = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", m.group(1)))).strip() if m else None
    s = re.sub(r"<(script|style|head|ix:header)\b.*?</\1\s*>", " ", s, flags=re.I | re.S)
    s = re.sub(r"<br\s*/?>|</(p|div|tr|li|h\d)>", "\n", s, flags=re.I)
    s = html.unescape(re.sub(r"<[^>]+>", " ", s))
    s = re.sub(r"[ \t\r\f\v\xa0]+", " ", s)
    s = re.sub(r"\s*\n\s*", "\n", s).strip()
    return title or None, s[:DOC_TEXT_MAX]


def index_docs(conn) -> int:
    """Documents fetched through the viewer (kv rows 'doc:<url>' written by docviewer.fetch) into the personal
    partition: which documents were fetched, and when, is the user's reading history (ERN fetches the calendar of
    every W-list company). Mirrors the kv rows."""
    folder = config.DATA_DIR / "docs"
    n = pdfs = 0
    conn.execute("DELETE FROM nse_pdoc WHERE source='doc' AND key NOT IN (SELECT k FROM kv WHERE k LIKE 'doc:%')")
    for r in store.rows("SELECT k, v FROM kv WHERE k LIKE 'doc:%'"):
        try:
            stamp = json.loads(r["v"])
            url, sha, kind = stamp["url"], stamp["sha256"], stamp["kind"]
        except (ValueError, KeyError, TypeError):
            continue
        key = f"doc:{url}"
        sig = f"{sha}:{PDF_EXTRACT_VERSION if kind == 'pdf' else DOC_EXTRACT_VERSION}"
        row = conn.execute("SELECT sig FROM nse_pdoc WHERE key=?", (key,)).fetchone()
        if row and row[0] == sig:
            continue
        if kind == "pdf":
            pdfs += 1
            if pdfs > PDF_PER_ROUND:
                if row:
                    continue  # searchable by title already: its text comes in a later round
                sig = f"{sha}:pdf-title"
        # the filing's own row, public (IPE files) or personal (ALRT log): the document row is personal either way
        meta = conn.execute("SELECT title, tags, date, tickers FROM nse_doc WHERE link=? AND source IN ('cvm','sec') UNION ALL "
                            "SELECT title, tags, date, tickers FROM nse_pdoc WHERE link=? AND source IN ('cvm','sec') LIMIT 1",
                            (url, url)).fetchone()
        title, body = None, ""
        path = folder / f"{sha}.{kind}"
        if kind in ("html", "txt", "xml") and path.exists():
            data = path.read_bytes()
            if kind == "html":
                title, body = html_text(data)
            else:
                body = re.sub(r"\s+", " ", _decode(data))[:DOC_TEXT_MAX]
        elif kind == "pdf" and sig.endswith(PDF_EXTRACT_VERSION) and path.exists() and path.stat().st_size <= PDF_MAX_BYTES:
            from . import doctext
            body = "\n".join(b["text"] for b in doctext.pdf_blocks(path.read_bytes()))[:DOC_TEXT_MAX]
        if meta:
            title = meta[0] or title
        title = title or url.rstrip("/").rsplit("/", 1)[-1] or url
        tags = " ".join(x for x in (stamp.get("source"), kind.upper(), meta[1] if meta else "") if x)
        n += _upsert(conn, [{"key": key, "source": "doc", "date": (meta[2] if meta else None) or (stamp.get("fetched_at") or "")[:10],
                             "title": title, "body": body, "tags": tags, "link": url, "tickers": meta[3] if meta else "", "sig": sig}],
                     "nse_pdoc")
    return n


def refresh(force: bool = False, wait: float = 0) -> dict:
    """Index what changed since the last round (throttled to REFRESH_EVERY s unless forced)."""
    if not force and time.time() - _state["refreshed"] < REFRESH_EVERY:
        return {"skipped": "recent"}
    if not (_lock.acquire(timeout=wait) if wait else _lock.acquire(blocking=False)):
        return {"skipped": "busy"}
    try:
        conn = _db()
        if _stale(conn):  # an older worker wrote here since this connection checked: start over
            _reset(conn)
        t0 = time.perf_counter()
        out = {}
        for name, fn in (("cvm", index_cvm_files), ("alert", index_alerts), ("news", index_news), ("bi", index_bi), ("doc", index_docs)):
            try:
                with conn:
                    out[name] = fn(conn)
            except Exception as e:  # one source failing never stops the others
                out[name] = f"{type(e).__name__}: {e}"[:160]
        out["ms"] = round((time.perf_counter() - t0) * 1000)
        _state.update(refreshed=time.time(), last=now_iso(), last_error=next((v for v in out.values() if isinstance(v, str)), None))
        return out
    finally:
        _lock.release()


def _safe_refresh():
    try:
        refresh()
    except Exception as e:
        _state["last_error"] = f"{type(e).__name__}: {e}"[:160]


def reindex(full: bool = False) -> dict:
    """POST /api/nse/reindex: index now; full=true drops the index and rebuilds it from the sources."""
    if full:
        with _lock:
            conn = _db()
            with conn:
                conn.executescript(_DROP)
            _ready.discard(id(conn))
            _db()
    return refresh(force=True, wait=120)


# ---------------------------------------------------------------- search

def parse_query(q: str) -> tuple[list[tuple[str, bool]], list[str]]:
    """'petrobras "fato relevante" -debentures' -> ([('petrobras', False), ('fato relevante', True)], ['debentures'])."""
    pos: list[tuple[str, bool]] = []
    neg: list[str] = []
    for minus, phrase, word in re.findall(r'(-?)"([^"]*)"|(\S+)', q or ""):
        text = (phrase if phrase else word).strip()
        if not phrase:
            if text.upper() in ("AND", "OR", "NOT"):
                continue
            if text.startswith("-") and len(text) > 1:
                minus, text = "-", text[1:]
        if not re.search(r"\w", text):
            continue
        if minus:
            neg.append(text)
        else:
            pos.append((text, bool(phrase)))
    if not pos:
        raise ValueError("digite ao menos um termo de busca / type at least one search term")
    if len(pos) + len(neg) > MAX_TERMS:
        raise ValueError(f"no máximo {MAX_TERMS} termos / at most {MAX_TERMS} terms")
    return pos, neg


def fts_match(pos, neg) -> str:
    q = lambda s: '"' + s.replace('"', '""') + '"'  # noqa: E731  (quoted: user text is never FTS syntax)
    expr = " AND ".join(q(t) + ("" if exact else "*") for t, exact in pos)
    return expr + "".join(f" NOT {q(t)}*" for t in neg)


def _mark_py(text: str, terms: list[str], width: int | None = None) -> str:
    """LIKE fallback: mark term occurrences (case-insensitive); optionally cut a window around the first."""
    if not text:
        return ""
    rx = re.compile("|".join(re.escape(t) for t in sorted(terms, key=len, reverse=True)), re.I) if terms else None
    if width and rx:
        m = rx.search(text)
        if m:
            a = max(0, m.start() - width // 2)
            text = ("…" if a else "") + text[a:a + width] + ("…" if a + width < len(text) else "")
        else:
            text = text[:width] + ("…" if len(text) > width else "")
    return rx.sub(lambda m: f"{H0}{m.group(0)}{H1}", text) if rx else text


def _query(conn, doc: str, fts: str, pos, neg, where: list, params: list, sort: str, limit: int, offset: int):
    """(total, items) of one partition: nse_doc/nse_fts (public) or nse_pdoc/nse_pfts (the ALRT log, personal)."""
    if fts_available():
        match = fts_match(pos, neg)
        cond = " AND ".join([f"{fts} MATCH ?", *where])
        order = "d.date DESC" if sort == "date" else "score"
        try:
            total = conn.execute(f"SELECT COUNT(*) FROM {fts} JOIN {doc} d ON d.id = {fts}.rowid WHERE {cond}", (match, *params)).fetchone()[0]
            rows = conn.execute(
                f"SELECT d.key, d.source, d.date, d.link, d.tickers, d.tags, highlight({fts}, 0, char(2), char(3)) AS title_hl, "
                f"snippet({fts}, 1, char(2), char(3), '…', 24) AS snip, snippet({fts}, 2, char(2), char(3), '…', 16) AS tag_snip, "
                f"bm25({fts}, 6.0, 1.0, 2.5) AS score FROM {fts} JOIN {doc} d ON d.id = {fts}.rowid WHERE {cond} "
                f"ORDER BY {order} LIMIT ? OFFSET ?", (match, *params, limit, offset)).fetchall()
        except sqlite3.OperationalError as e:
            raise ValueError(f"busca inválida / invalid search: {e}") from None
        return total, [{"key": r["key"], "source": r["source"], "date": r["date"], "link": r["link"], "title": r["title_hl"],
                        "snippet": r["snip"] or r["tag_snip"] or "", "tags": r["tags"], "tickers": (r["tickers"] or "").split(),
                        "score": round(-r["score"], 3)} for r in rows]
    conds, lp = [], []
    for t, _ in pos:
        conds.append("(d.title LIKE ? OR d.body LIKE ? OR d.tags LIKE ?)")
        lp += [f"%{t}%"] * 3
    for t in neg:
        conds.append("NOT (d.title LIKE ? OR d.body LIKE ? OR d.tags LIKE ?)")
        lp += [f"%{t}%"] * 3
    cond = " AND ".join(conds + where)
    total = conn.execute(f"SELECT COUNT(*) FROM {doc} d WHERE {cond}", (*lp, *params)).fetchone()[0]
    rows = conn.execute(f"SELECT d.* FROM {doc} d WHERE {cond} ORDER BY d.date DESC LIMIT ? OFFSET ?",
                        (*lp, *params, limit, offset)).fetchall()
    terms = [t for t, _ in pos]
    return total, [{"key": r["key"], "source": r["source"], "date": r["date"], "link": r["link"], "title": _mark_py(r["title"], terms),
                    "snippet": _mark_py(r["body"] or r["tags"] or "", terms, 220), "tags": r["tags"],
                    "tickers": (r["tickers"] or "").split(), "score": None} for r in rows]


def _outlet(name: str) -> str:
    """The stored spelling of an outlet typed in any case or without accents ("AGENCIA BRASIL" -> "Agência Brasil"): SQLite's
    LIKE folds ASCII letters only."""
    from . import newsfeed, newspages
    from .sources import research_feeds as rf
    want = newsfeed.strip_accents(name.strip()).casefold()
    names = [s[1] for s in newsfeed.SOURCES] + [f["publisher"] for f in newspages.WORLD_FEEDS] + [f["publisher"] for f in rf.FEEDS]
    return next((n for n in names if newsfeed.strip_accents(n).casefold() == want), name.strip())


def _filters(srcs, tickers=None, since: str | None = None, until: str | None = None, outlets=None) -> tuple[list, list]:
    """WHERE parts and parameters shared by search() and month_counts()."""
    where, params = [], []
    if srcs:
        where.append(f"d.source IN ({','.join('?' * len(srcs))})")
        params += srcs
    ts = [t.strip().upper() for t in tickers or [] if t and t.strip()][:40]
    if ts:
        where.append("(" + " OR ".join(["d.tickers LIKE ? OR d.tickers LIKE ?"] * len(ts)) + ")")
        for t in ts:
            params += [f"% {t} %", f"% {t}.US %"]
    pubs = [_outlet(o) for o in outlets or [] if o and o.strip()][:20]
    if pubs:  # the publisher is the first tag of a story
        where.append("(d.source IN ('news', 'bi') AND (" + " OR ".join(["d.tags LIKE ? ESCAPE '!'"] * len(pubs)) + "))")
        params += [re.sub(r"([!%_])", r"!\1", p) + " %" for p in pubs]
    for name, v, op in (("since", since, ">="), ("until", until, "<")):
        if not v:
            continue
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
            raise ValueError(f"{name} deve ser AAAA-MM-DD / {name} must be YYYY-MM-DD")
        if name == "until":  # inclusive: stored dates may carry a time of day
            v = (datetime.fromisoformat(v) + timedelta(days=1)).date().isoformat()
        where.append(f"d.date {op} ?")
        params.append(v)
    return where, params


def month_counts(q: str, sources=None, tickers=None, since: str | None = None, until: str | None = None) -> list[dict]:
    """[{month, source, n}]: documents of the public index that match `q`, per month of their date (DS trends). An empty
    `q` counts every document of the sources (DS's landing trend): FTS cannot MATCH nothing, so the plain count runs."""
    pos, neg = parse_query(q) if (q or "").strip() else ([], [])
    conn = _fresh()
    where, params = _filters([s for s in (sources or []) if s in SOURCES], tickers, since, until)
    if fts_available() and pos:
        cond = " AND ".join(["nse_fts MATCH ?", "d.date IS NOT NULL", *where])
        sql = (f"SELECT substr(d.date, 1, 7) AS month, d.source AS source, COUNT(*) AS n FROM nse_fts "
               f"JOIN nse_doc d ON d.id = nse_fts.rowid WHERE {cond} GROUP BY 1, 2 ORDER BY 1")
        args = (fts_match(pos, neg), *params)
    else:
        likes, args = ["d.date IS NOT NULL"], []
        for t, _ in pos:
            likes.append("(d.title LIKE ? OR d.body LIKE ? OR d.tags LIKE ?)")
            args += [f"%{t}%"] * 3
        sql = (f"SELECT substr(d.date, 1, 7) AS month, d.source AS source, COUNT(*) AS n FROM nse_doc d "
               f"WHERE {' AND '.join(likes + where)} GROUP BY 1, 2 ORDER BY 1")
        args = (*args, *params)
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    except sqlite3.OperationalError as e:
        raise ValueError(f"busca inválida / invalid search: {e}") from None


def search(q: str, sources=None, ticker: str | None = None, since: str | None = None, sort: str = "rank",
           limit: int = 50, offset: int = 0, auto_refresh: bool = True, personal: bool = False, until: str | None = None,
           tickers=None, outlets=None) -> dict:
    """Search the public index. personal=True adds, on the first page, the hits of the personal partition (the ALRT
    log, the fetched documents) under "personal" ({total, items}, each item personal=True, ALRT rows alert=True), kept
    apart so the public part — its total, pages and timing — is the same with or without it. `tickers`: any of them."""
    pos, neg = parse_query(q)
    conn = _fresh()
    if auto_refresh:
        if not conn.execute("SELECT 1 FROM nse_doc LIMIT 1").fetchone():
            refresh(wait=120)  # first build (the IPE files take a few seconds): wait so the first search has results
        elif time.time() - _state["refreshed"] >= REFRESH_EVERY and not _lock.locked():
            threading.Thread(target=_safe_refresh, daemon=True, name="nse-refresh").start()  # search the current index meanwhile
    srcs = [s for s in (sources or []) if s in SOURCES]
    limit = max(1, min(int(limit), 200))
    offset = max(0, min(int(offset), 5000))
    where, params = _filters(srcs, [ticker] if ticker else tickers, since, until, outlets)
    engine = "fts5" if fts_available() else "like"
    t0 = time.perf_counter()
    total, items = _query(conn, "nse_doc", "nse_fts", pos, neg, where, params, sort, limit, offset)
    _publishers(items)
    out = {"query": q, "terms": [t for t, _ in pos], "excluded": neg, "engine": engine, "total": total, "items": items,
           "limit": limit, "offset": offset, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1), "stats": stats()}
    if personal and offset == 0:
        # a filing the public index already holds (CVM: the IPE files carry every company) is listed there only
        pt, pitems = _query(conn, "nse_pdoc", "nse_pfts", pos, neg, [*where, "d.key NOT IN (SELECT key FROM nse_doc)"],
                            params, sort, limit, 0)
        out["personal"] = {"total": pt, "items": [{**i, "personal": True, "alert": i["source"] != "doc"} for i in pitems]}
    return out


def stats(personal: bool = False) -> dict:
    """Documents per source in the public index; personal=True adds the personal partition's counts ("personal")."""
    _fresh()
    by = {r["source"]: r["n"] for r in store.rows("SELECT source, COUNT(*) AS n FROM nse_doc GROUP BY source")}
    out = {"sources": [{"id": s, "label": SOURCE_LABEL[s], "docs": by.get(s, 0)} for s in SOURCES],
           "total": sum(by.values()), "engine": "fts5" if fts_available() else "like", "last_refresh": _state["last"],
           "last_error": _state["last_error"]}
    if personal:
        out["personal"] = {r["source"]: r["n"] for r in store.rows("SELECT source, COUNT(*) AS n FROM nse_pdoc GROUP BY source")}
    return out


def _wants_personal(q) -> bool:
    return str(q.get("personal") or "").strip() not in ("", "0")


def h_search(q):
    srcs = [s for s in re.split(r"[,\s]+", (q.get("source") or "").lower()) if s]
    # personal=1 (the NSE panel): also the personal partition, under "personal" — for ASK only with the opt-in (the
    # parameter is stripped otherwise), never for the MCP bridge (ai_exposure.STRIP_UNLESS_PERSONAL, REDACT)
    return search(q.get("q") or "", srcs, q.get("ticker") or None, q.get("since") or None, q.get("sort") or "rank",
                  int(q.get("limit") or 50), int(q.get("offset") or 0), personal=_wants_personal(q), until=q.get("until") or None,
                  outlets=[x for x in (q.get("outlet") or "").split("|") if x])


def h_stats(q):
    if q.get("refresh") == "1":
        refresh(force=True, wait=60)
    return stats(personal=_wants_personal(q))


ROUTES_GET = [
    (r"^/api/nse$", h_search),
    (r"^/api/nse/stats$", h_stats),
]
ROUTES_POST = [
    (r"^/api/nse/reindex$", lambda body: reindex(full=bool(body.get("full")))),
]
