"""NSE: full-text search over the terminal's own corpus (SQLite FTS5; LIKE when the build lacks FTS5).

What is indexed (incrementally, into nse_doc + the external-content FTS5 table nse_fts):
  news — Brazil news feed items (title + the feed's lead, ≤300 characters). Mirrors the feed: items it drops
         (60-day retention, or reclassified off-topic) leave the index too.
  cvm  — CVM IPE filings of every listed company, read from the yearly open-data files already in the raw
         cache (ipe_cia_aberta_<year>.zip — DOCS, NEWS DOCS and ALRT download them; search downloads nothing),
         plus the ALRT alert log. Same key as ALRT ("CVM:<protocol>:<version>"), so a filing is indexed once.
  sec  — SEC filings in the submissions files already cached (one per CIK opened in DESC/DOCS/ALRT), plus
         ALRT's SEC alerts ("SEC:<accession>").
  doc  — documents opened in the in-terminal viewer (docviewer.py): HTML/TXT/XML text (first 200k characters,
         inline-XBRL header removed); PDFs by title only (no PDF text extraction in the standard library).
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
SOURCES = ("news", "cvm", "sec", "doc")
SOURCE_LABEL = {"news": "Notícias / News", "cvm": "CVM IPE", "sec": "SEC EDGAR", "doc": "Documentos / Documents"}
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
"""


def _db():
    conn = store.db()
    if id(conn) not in _ready:
        conn.executescript(SCHEMA)
        if fts_available():
            conn.executescript(FTS_SCHEMA)
        _ready.add(id(conn))
    return conn


# ---------------------------------------------------------------- indexing helpers

def _sig(d: dict) -> str:
    if d.get("sig"):
        return d["sig"]
    raw = json.dumps([d.get(k) for k in ("source", "date", "title", "body", "tags", "link", "tickers")], ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _upsert(conn, docs) -> int:
    """Insert or update by key; unchanged documents (same signature) are skipped. Returns rows written."""
    n = 0
    for d in docs:
        sig = _sig(d)
        row = conn.execute("SELECT id, sig FROM nse_doc WHERE key=?", (d["key"],)).fetchone()
        if row and row[1] == sig:
            continue
        vals = (d["source"], d.get("date"), (d.get("title") or "")[:1000] or "—", d.get("body") or "", d.get("tags") or "",
                d.get("link"), d.get("tickers") or "", sig)
        if row:
            conn.execute("UPDATE nse_doc SET source=?, date=?, title=?, body=?, tags=?, link=?, tickers=?, sig=? WHERE id=?", (*vals, row[0]))
        else:
            conn.execute("INSERT INTO nse_doc(source, date, title, body, tags, link, tickers, sig, key) VALUES (?,?,?,?,?,?,?,?,?)",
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


def _sec_subject(form: str, items: str, desc: str) -> str:
    if form.startswith(("8-K", "6-K")):
        from .alerts import _subject_8k
        return _subject_8k(items, desc, form)
    return desc or form


def index_sec_files(conn) -> int:
    folder = config.DATA_DIR / "raw" / "sec_edgar"
    files = sorted(folder.glob("submissions_*.json")) if folder.exists() else []
    n = 0
    for path in files:
        st = path.stat()
        version = f"{st.st_mtime_ns}:{st.st_size}"
        if _get_state(f"sec:{path.name}").get("version") == version:
            continue
        try:
            sub = json.loads(path.read_text("utf-8"))
            cik = int(sub.get("cik") or path.stem.split("_", 1)[1])
        except (OSError, ValueError, IndexError):
            continue
        r = (sub.get("filings") or {}).get("recent") or {}
        tickers = [f"{t}.US" for t in sub.get("tickers") or [] if t]
        plain = [t[:-3] for t in tickers]

        def col(k: str, i: int) -> str:
            v = r.get(k) or []
            return str(v[i] if i < len(v) and v[i] is not None else "")

        docs = []
        for i, form in enumerate(r.get("form") or []):
            acc = col("accessionNumber", i)
            if not acc:
                continue
            doc = col("primaryDocument", i)
            folder_url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/"
            d = _filing_doc(f"SEC:{acc}", "sec", col("filingDate", i), _sec_subject(form, col("items", i), col("primaryDocDescription", i)),
                            sub.get("name") or "", form, form, tickers + plain, folder_url + doc if doc else folder_url)
            d["tickers"] = _tick(tickers)
            docs.append(d)
        n += _upsert(conn, docs)
        _set_state(conn, f"sec:{path.name}", version, len(docs))
    return n


def index_alerts(conn) -> int:
    """ALRT's log (alerts.py tables), read only. Same keys as the CVM/SEC file rows."""
    if not store.one("SELECT 1 AS x FROM sqlite_master WHERE type='table' AND name='alert_item'"):
        return 0
    cursor = int(_get_state("alert").get("version") or 0)
    rows = store.rows("SELECT * FROM alert_item WHERE hidden=0 AND id > ? ORDER BY id", (cursor,))
    if not rows:
        return 0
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
    # Do not overwrite a row the files already indexed (they carry every ticker of the company).
    fresh = [d for d in docs if not conn.execute("SELECT 1 FROM nse_doc WHERE key=?", (d["key"],)).fetchone()]
    n = _upsert(conn, fresh)
    _set_state(conn, "alert", str(max(r["id"] for r in rows)), len(rows))
    return n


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
    """Documents opened in the viewer (kv rows 'doc:<url>' written by docviewer.fetch)."""
    folder = config.DATA_DIR / "docs"
    n = 0
    for r in store.rows("SELECT k, v FROM kv WHERE k LIKE 'doc:%'"):
        try:
            stamp = json.loads(r["v"])
            url, sha, kind = stamp["url"], stamp["sha256"], stamp["kind"]
        except (ValueError, KeyError, TypeError):
            continue
        key = f"doc:{url}"
        sig = f"{sha}:{DOC_EXTRACT_VERSION}"
        row = conn.execute("SELECT sig FROM nse_doc WHERE key=?", (key,)).fetchone()
        if row and row[0] == sig:
            continue
        meta = conn.execute("SELECT title, tags, date, tickers FROM nse_doc WHERE link=? AND source IN ('cvm','sec') LIMIT 1", (url,)).fetchone()
        title, body = None, ""
        path = folder / f"{sha}.{kind}"
        if kind in ("html", "txt", "xml") and path.exists():
            data = path.read_bytes()
            if kind == "html":
                title, body = html_text(data)
            else:
                body = re.sub(r"\s+", " ", _decode(data))[:DOC_TEXT_MAX]
        if meta:
            title = meta[0] or title
        title = title or url.rstrip("/").rsplit("/", 1)[-1] or url
        tags = " ".join(x for x in (stamp.get("source"), kind.upper(), meta[1] if meta else "") if x)
        n += _upsert(conn, [{"key": key, "source": "doc", "date": (meta[2] if meta else None) or (stamp.get("fetched_at") or "")[:10],
                             "title": title, "body": body, "tags": tags, "link": url, "tickers": meta[3] if meta else "", "sig": sig}])
    return n


def refresh(force: bool = False, wait: float = 0) -> dict:
    """Index what changed since the last round (throttled to REFRESH_EVERY s unless forced)."""
    if not force and time.time() - _state["refreshed"] < REFRESH_EVERY:
        return {"skipped": "recent"}
    if not (_lock.acquire(timeout=wait) if wait else _lock.acquire(blocking=False)):
        return {"skipped": "busy"}
    try:
        conn = _db()
        t0 = time.perf_counter()
        out = {}
        for name, fn in (("cvm", index_cvm_files), ("sec", index_sec_files), ("alert", index_alerts), ("news", index_news),
                         ("doc", index_docs)):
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
                conn.executescript("DROP TRIGGER IF EXISTS nse_doc_ai; DROP TRIGGER IF EXISTS nse_doc_ad; DROP TRIGGER IF EXISTS nse_doc_au;"
                                   "DROP TABLE IF EXISTS nse_fts; DROP TABLE IF EXISTS nse_doc; DROP TABLE IF EXISTS nse_state;")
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


def search(q: str, sources=None, ticker: str | None = None, since: str | None = None, sort: str = "rank",
           limit: int = 50, offset: int = 0, auto_refresh: bool = True) -> dict:
    pos, neg = parse_query(q)
    conn = _db()
    if auto_refresh:
        if not conn.execute("SELECT 1 FROM nse_doc LIMIT 1").fetchone():
            refresh(wait=120)  # first build (the IPE files take a few seconds): wait so the first search has results
        elif time.time() - _state["refreshed"] >= REFRESH_EVERY and not _lock.locked():
            threading.Thread(target=_safe_refresh, daemon=True, name="nse-refresh").start()  # search the current index meanwhile
    srcs = [s for s in (sources or []) if s in SOURCES]
    limit = max(1, min(int(limit), 200))
    offset = max(0, min(int(offset), 5000))
    where, params = [], []
    if srcs:
        where.append(f"d.source IN ({','.join('?' * len(srcs))})")
        params += srcs
    if ticker:
        t = ticker.strip().upper()
        where.append("(d.tickers LIKE ? OR d.tickers LIKE ?)")
        params += [f"% {t} %", f"% {t}.US %"]
    if since:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", since):
            raise ValueError("since deve ser AAAA-MM-DD / since must be YYYY-MM-DD")
        where.append("d.date >= ?")
        params.append(since)
    engine = "fts5" if fts_available() else "like"
    t0 = time.perf_counter()
    if engine == "fts5":
        match = fts_match(pos, neg)
        cond = " AND ".join(["nse_fts MATCH ?", *where])
        order = "d.date DESC" if sort == "date" else "score"
        try:
            total = conn.execute(f"SELECT COUNT(*) FROM nse_fts JOIN nse_doc d ON d.id = nse_fts.rowid WHERE {cond}", (match, *params)).fetchone()[0]
            rows = conn.execute(
                f"SELECT d.key, d.source, d.date, d.link, d.tickers, d.tags, highlight(nse_fts, 0, char(2), char(3)) AS title_hl, "
                f"snippet(nse_fts, 1, char(2), char(3), '…', 24) AS snip, snippet(nse_fts, 2, char(2), char(3), '…', 16) AS tag_snip, "
                f"bm25(nse_fts, 6.0, 1.0, 2.5) AS score FROM nse_fts JOIN nse_doc d ON d.id = nse_fts.rowid WHERE {cond} "
                f"ORDER BY {order} LIMIT ? OFFSET ?", (match, *params, limit, offset)).fetchall()
        except sqlite3.OperationalError as e:
            raise ValueError(f"busca inválida / invalid search: {e}") from None
        items = [{"key": r["key"], "source": r["source"], "date": r["date"], "link": r["link"], "title": r["title_hl"],
                  "snippet": r["snip"] or r["tag_snip"] or "", "tags": r["tags"], "tickers": (r["tickers"] or "").split(),
                  "score": round(-r["score"], 3)} for r in rows]
    else:
        conds, lp = [], []
        for t, _ in pos:
            conds.append("(d.title LIKE ? OR d.body LIKE ? OR d.tags LIKE ?)")
            lp += [f"%{t}%"] * 3
        for t in neg:
            conds.append("NOT (d.title LIKE ? OR d.body LIKE ? OR d.tags LIKE ?)")
            lp += [f"%{t}%"] * 3
        cond = " AND ".join(conds + where)
        total = conn.execute(f"SELECT COUNT(*) FROM nse_doc d WHERE {cond}", (*lp, *params)).fetchone()[0]
        rows = conn.execute(f"SELECT d.* FROM nse_doc d WHERE {cond} ORDER BY d.date DESC LIMIT ? OFFSET ?",
                            (*lp, *params, limit, offset)).fetchall()
        terms = [t for t, _ in pos]
        items = [{"key": r["key"], "source": r["source"], "date": r["date"], "link": r["link"], "title": _mark_py(r["title"], terms),
                  "snippet": _mark_py(r["body"] or r["tags"] or "", terms, 220), "tags": r["tags"],
                  "tickers": (r["tickers"] or "").split(), "score": None} for r in rows]
    return {"query": q, "terms": [t for t, _ in pos], "excluded": neg, "engine": engine, "total": total, "items": items,
            "limit": limit, "offset": offset, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1), "stats": stats()}


def stats() -> dict:
    _db()
    by = {r["source"]: r["n"] for r in store.rows("SELECT source, COUNT(*) AS n FROM nse_doc GROUP BY source")}
    return {"sources": [{"id": s, "label": SOURCE_LABEL[s], "docs": by.get(s, 0)} for s in SOURCES],
            "total": sum(by.values()), "engine": "fts5" if fts_available() else "like", "last_refresh": _state["last"],
            "last_error": _state["last_error"]}


def h_search(q):
    srcs = [s for s in re.split(r"[,\s]+", (q.get("source") or "").lower()) if s]
    return search(q.get("q") or "", srcs, q.get("ticker") or None, q.get("since") or None, q.get("sort") or "rank",
                  int(q.get("limit") or 50), int(q.get("offset") or 0))


def h_stats(q):
    if q.get("refresh") == "1":
        refresh(force=True, wait=60)
    return stats()


ROUTES_GET = [
    (r"^/api/nse$", h_search),
    (r"^/api/nse/stats$", h_stats),
]
ROUTES_POST = [
    (r"^/api/nse/reindex$", lambda body: reindex(full=bool(body.get("full")))),
]
