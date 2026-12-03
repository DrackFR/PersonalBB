"""BI research store: polls the public feeds of sources/research_feeds.py, classifies the items (bi_rank) and answers the
filtered lists of BI and BNEF.

Tables: bi_item (title, link, lead, authors, dates, classification; never the article) and bi_feed_state (on/off,
last poll, ETag). Polling is polite: each feed on its own interval, one feed per host at a time, conditional GETs, and
after a failure the interval doubles (at most 6 h). The bi-poller thread runs while the worker runs; when the store is
empty, opening BI starts a core subset at once in the background (kick) and the routes answer with what is there plus
the progress ("collecting n/m feeds").
"""

import json
import random
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from . import ai_exposure, bi_rank, config, newsfeed, store
from . import bi_taxonomy as tax
from .net import now_iso
from .sources import research_feeds as rf

CONNECTOR = "biresearch"
BOOT_DELAY = 90          # seconds before the first poll after the worker starts
LOOP = 60
SLICE = 28               # feeds per loop: a first run spreads over about six minutes
WORKERS = 4
MAX_BACKOFF = 6 * 3600
RETENTION_DAYS = {"news": 60, "paper": 400, "analysis": 400}
RETENTION_DEFAULT = 180
PREFS_KEY = "bi:prefs"
MAX_SAVED, MAX_PINS = 300, 60

_poll_lock = threading.Lock()
_write_lock = threading.Lock()
_job: dict = {"running": False, "done": 0, "total": 0, "started": None, "finished": None, "what": None}
_job_lock = threading.Lock()
_version = 0  # bumped whenever items change (the in-process counters depend on it)


def _db():
    conn = store.db()
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS bi_item (
      key TEXT PRIMARY KEY, feed TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL, url TEXT NOT NULL, summary TEXT,
      authors TEXT NOT NULL DEFAULT '[]', published_at TEXT, collected_at TEXT NOT NULL, lang TEXT, nodes TEXT NOT NULL DEFAULT '[]',
      regions TEXT NOT NULL DEFAULT '[]', coverages TEXT NOT NULL DEFAULT '[]', themes TEXT NOT NULL DEFAULT '[]',
      tickers TEXT NOT NULL DEFAULT '[]', doc TEXT, media_url TEXT, duration_s INTEGER, future INTEGER NOT NULL DEFAULT 0, cluster_key TEXT);
    CREATE INDEX IF NOT EXISTS ix_bi_item_when ON bi_item(coalesce(published_at, collected_at));
    CREATE INDEX IF NOT EXISTS ix_bi_item_feed ON bi_item(feed);
    CREATE TABLE IF NOT EXISTS bi_feed_state (
      id TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 1, last_polled_at REAL, last_ok TEXT, last_error TEXT, last_count INTEGER,
      fails INTEGER NOT NULL DEFAULT 0, etag TEXT, modified TEXT);
    """)
    # the picture the feed gives for an item (TOP's Spotlight): additive, older workers name their columns and ignore it
    if "image_url" not in {r[1] for r in conn.execute("PRAGMA table_info(bi_item)")}:
        try:
            conn.execute("ALTER TABLE bi_item ADD COLUMN image_url TEXT")
            conn.commit()
        except Exception as e:  # noqa: BLE001 — another thread added it first
            if "duplicate column" not in str(e).lower():
                raise
    return conn


# ------------------------------------------------------------------ feed state

def state() -> dict[str, dict]:
    _db()
    return {r["id"]: r for r in store.rows("SELECT * FROM bi_feed_state")}


def enabled_feeds(st: dict[str, dict] | None = None) -> list[dict]:
    """The feeds the user left on. Inside a model call without the user's permission (ai_exposure.history_free) the
    switches are ignored, so a public answer never shows the user's choices."""
    if ai_exposure.history_free():
        return list(rf.FEEDS)
    st = state() if st is None else st
    return [f for f in rf.FEEDS if (st.get(f["id"]) or {}).get("enabled", 1)]


def connector_off() -> bool:
    from . import connectors  # late: connectors imports the database
    return CONNECTOR in connectors.disabled()


def interval_s(feed: dict, st: dict | None) -> float:
    """Seconds between two polls of a feed: its own interval, doubled after each failure in a row (at most 6 h)."""
    base = feed["poll"] * 60.0
    fails = (st or {}).get("fails") or 0
    return max(base, min(base * 2 ** min(fails, 6), MAX_BACKOFF)) if fails else base


def due_feeds(st: dict[str, dict] | None = None, now: float | None = None) -> list[dict]:
    st = state() if st is None else st
    now = time.time() if now is None else now
    out = []
    for f in enabled_feeds(st):
        s = st.get(f["id"])
        last = (s or {}).get("last_polled_at")
        wait = interval_s(f, s)
        if not last or now - last >= wait - 30:
            out.append((-(now - (last or 0)) / wait if last else -1e9, not f["core"], f["id"], f))
    out.sort(key=lambda x: x[:3])
    return [f for *_, f in out]


def set_enabled(fid: str, enabled: bool) -> dict:
    if fid not in rf.FEED_BY_ID:
        raise LookupError(f"feed desconhecido: {fid} / unknown feed: {fid}")
    conn = _db()
    with _write_lock:
        conn.execute("INSERT INTO bi_feed_state(id, enabled) VALUES (?,?) ON CONFLICT(id) DO UPDATE SET enabled=excluded.enabled", (fid, 1 if enabled else 0))
        conn.commit()
    _touch()
    return {"id": fid, "enabled": enabled}


def _touch() -> None:
    global _version
    _version += 1


# ------------------------------------------------------------------ ingestion

def _local_rows(feed: dict) -> list[dict]:
    """Items another module already collects (IBGE releases of the NEWS feed): read, never polled twice."""
    newsfeed._db()
    out = []
    for r in store.rows("SELECT title, url, summary, published_at FROM news_item WHERE source='ibge' AND off_topic IS NULL "
                        "ORDER BY coalesce(published_at, collected_at) DESC LIMIT 60"):
        row = rf._row(feed, r["title"], r["url"], r["summary"] or "", r["published_at"] or "", [])
        if row:
            out.append(row)
    return out


def save_rows(feed: dict, rows: list[dict], ticker_dict: dict | None, now: str | None = None) -> int:
    """Classify and store a feed's rows; returns how many are new. A known link keeps its first feed and date."""
    if not rows:
        return 0
    now = now or now_iso()
    conn = _db()
    new = 0
    with _write_lock:
        for r in rows:
            c = bi_rank.classify(feed, r, ticker_dict)
            cur = conn.execute(
                "INSERT OR IGNORE INTO bi_item(key, feed, kind, title, url, summary, authors, published_at, collected_at, lang, nodes, regions, coverages, "
                "themes, tickers, doc, media_url, duration_s, future, cluster_key, image_url) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (r["key"], feed["id"], r["kind"], r["title"], r["url"], r["summary"], json.dumps(r["authors"], ensure_ascii=False), r["published_at"], now,
                 r["lang"], json.dumps(c["nodes"]), json.dumps(c["regions"]), json.dumps(c["coverages"]), json.dumps(c["themes"]), json.dumps(c["tickers"]),
                 r["doc"], r["media"], None, 1 if r["future"] else 0, r["key"], r.get("image")))
            if cur.rowcount:
                new += 1
            else:  # the feed corrected its item, or a scheduled item came out
                conn.execute("UPDATE bi_item SET kind=?, title=?, summary=coalesce(?, summary), published_at=coalesce(?, published_at), future=?, nodes=?, regions=?, "
                             "coverages=?, themes=?, tickers=?, doc=coalesce(?, doc), media_url=coalesce(?, media_url), image_url=coalesce(?, image_url) WHERE key=? AND feed=?",
                             (r["kind"], r["title"], r["summary"], r["published_at"], 1 if r["future"] else 0, json.dumps(c["nodes"]), json.dumps(c["regions"]),
                              json.dumps(c["coverages"]), json.dumps(c["themes"]), json.dumps(c["tickers"]), r["doc"], r["media"], r.get("image"), r["key"], feed["id"]))
        conn.commit()
    _touch()
    return new


def _poll_feed(feed: dict, st: dict | None, ticker_dict: dict | None) -> dict:
    """Poll one feed and record the outcome; never raises."""
    err, rows, val = None, None, {}
    try:
        if feed["parser"] == "local":
            rows = _local_rows(feed)
        else:
            rows, val = rf.fetch(feed, (st or {}).get("etag"), (st or {}).get("modified"))
    except Exception as e:  # noqa: BLE001 — one broken feed never stops the others
        err = str(e)[:200]
    new = 0
    if rows:
        try:
            new = save_rows(feed, rows, ticker_dict)
        except Exception as e:  # noqa: BLE001
            err = f"{type(e).__name__}: {e}"[:200]
    conn = _db()
    with _write_lock:
        conn.execute(
            "INSERT INTO bi_feed_state(id, enabled, last_polled_at, last_ok, last_error, last_count, fails, etag, modified) VALUES (?,1,?,?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET last_polled_at=excluded.last_polled_at, last_ok=coalesce(excluded.last_ok, bi_feed_state.last_ok), "
            "last_error=excluded.last_error, last_count=coalesce(excluded.last_count, bi_feed_state.last_count), "
            "fails=CASE WHEN excluded.last_error IS NULL THEN 0 ELSE bi_feed_state.fails + 1 END, etag=excluded.etag, modified=excluded.modified",
            (feed["id"], time.time(), None if err else now_iso(), err, len(rows) if rows is not None else None, 1 if err else 0,
             val.get("etag") if not err else None, val.get("modified") if not err else None))
        conn.commit()
    return {"id": feed["id"], "n": len(rows) if rows is not None else None, "new": new, "error": err}


def poll(feeds: list[dict] | None = None, workers: int = WORKERS) -> dict:
    """Poll the given feeds (default: the due ones), grouped by host. Waits for its turn when another poll runs."""
    if config.MODE == "fixtures" or connector_off():
        return {"polled": 0, "new": 0, "errors": {}, "counts": {}}
    with _poll_lock:
        st = state()
        feeds = due_feeds(st) if feeds is None else feeds
        groups: dict[str, list[dict]] = {}
        for f in feeds:
            groups.setdefault(rf.host_of(f) or f["id"], []).append(f)
        try:
            d = newsfeed.ticker_dict()
        except Exception:  # noqa: BLE001 — without the CVM company list items simply get no B3 ticker
            d = None
        res: list[dict] = []

        def run(fs: list[dict]) -> None:
            for i, f in enumerate(fs):
                if i and f["parser"] != "local":
                    time.sleep(rf.HOST_PAUSE.get(rf.host_of(f), rf.DEFAULT_PAUSE) * random.uniform(1.0, 1.4))
                res.append(_poll_feed(f, st.get(f["id"]), d))
                with _job_lock:
                    if _job["running"]:
                        _job["done"] += 1
            store.close()

        with ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="bi-feed") as pool:
            list(pool.map(run, groups.values()))
        new = sum(r["new"] for r in res)
        if new:
            cluster_recent()
        prune()
        return {"polled": len(res), "new": new, "errors": {r["id"]: r["error"] for r in res if r["error"]}, "counts": {r["id"]: r["n"] for r in res}}


def prune(now: datetime | None = None) -> None:
    now = now or datetime.now(timezone.utc)
    conn = _db()
    cut = {k: (now - timedelta(days=d)).isoformat() for k, d in RETENTION_DAYS.items()}
    default = (now - timedelta(days=RETENTION_DEFAULT)).isoformat()
    with _write_lock:
        for k, c in cut.items():
            conn.execute("DELETE FROM bi_item WHERE kind=? AND coalesce(published_at, collected_at) < ? AND collected_at < ?", (k, c, c))
        conn.execute(f"DELETE FROM bi_item WHERE kind NOT IN ({','.join('?' * len(cut))}) AND coalesce(published_at, collected_at) < ? AND collected_at < ?",
                     (*cut, default, default))
        conn.commit()


def clusters(items: list[dict]) -> dict[str, str]:
    """key -> cluster key for trade-press items ({key, title, tickers, at, publisher}), earliest item first. Candidates share at
    least two rare title words (or one and a ticker); newsfeed.story_matcher decides."""
    items = sorted(items, key=lambda i: i["at"])
    words = {i["key"]: newsfeed.title_words(i["title"]) for i in items}
    df = Counter(w for s in words.values() for w in s)
    rare_limit = max(4, len(items) * 0.02)
    same = newsfeed.story_matcher(list(words.values()))
    index: dict[str, list[dict]] = {}
    out: dict[str, str] = {}
    for it in items:
        ref = {"words": words[it["key"]], "tickers": it["tickers"], "at": it["at"]}
        rare = [w for w in ref["words"] if df[w] <= rare_limit]
        cand = Counter(id_ for w in rare for id_ in (o["key"] for o in index.get(w, ())))
        by_key = {o["key"]: o for w in rare for o in index.get(w, ())}
        cluster = it["key"]
        for k, n in cand.most_common(12):
            o = by_key[k]
            if (n >= 2 or set(o["tickers"]) & set(it["tickers"])) and same(ref, {"words": words[k], "tickers": o["tickers"], "at": o["at"]}):
                cluster = out[k]
                break
        out[it["key"]] = cluster
        for w in rare:
            index.setdefault(w, []).append(it)
    return out


def cluster_recent(hours: int = 60) -> None:
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    rows = store.rows("SELECT key, title, tickers, published_at, collected_at FROM bi_item WHERE kind IN ('news','policy') AND future=0 AND "
                      "coalesce(published_at, collected_at) >= ?", (since,))
    items = [{"key": r["key"], "title": r["title"], "tickers": json.loads(r["tickers"]), "at": newsfeed._epoch(r["published_at"] or r["collected_at"])} for r in rows]
    got = clusters(items)
    conn = _db()
    with _write_lock:
        conn.executemany("UPDATE bi_item SET cluster_key=? WHERE key=? AND coalesce(cluster_key,'')<>?", [(c, k, c) for k, c in got.items()])
        conn.commit()
    _touch()


def reclassify() -> int:
    """Re-run the classification on every stored item (after the dictionaries changed)."""
    try:
        d = newsfeed.ticker_dict()
    except Exception:  # noqa: BLE001
        d = None
    conn = _db()
    n = 0
    for r in store.rows("SELECT key, feed, title, summary FROM bi_item"):
        f = rf.FEED_BY_ID.get(r["feed"])
        if not f:
            continue
        c = bi_rank.classify(f, r, d)
        with _write_lock:
            conn.execute("UPDATE bi_item SET nodes=?, regions=?, coverages=?, themes=?, tickers=? WHERE key=?",
                         (json.dumps(c["nodes"]), json.dumps(c["regions"]), json.dumps(c["coverages"]), json.dumps(c["themes"]), json.dumps(c["tickers"]), r["key"]))
        n += 1
    conn.commit()
    _touch()
    return n


# ------------------------------------------------------------------ background jobs

def job() -> dict:
    with _job_lock:
        return dict(_job)


def _start_job(plan, what: str, total: int) -> bool:
    """Run plan() in a thread unless a job is already running."""
    with _job_lock:
        if _job["running"]:
            return False
        _job.update(running=True, done=0, total=total, started=now_iso(), finished=None, what=what)

    def run():
        try:
            for feeds, workers in plan():
                poll(feeds, workers)
        except Exception:  # noqa: BLE001
            pass
        finally:
            with _job_lock:
                _job.update(running=False, finished=now_iso())
            store.close()

    threading.Thread(target=run, daemon=True, name="bi-poll-job").start()
    return True


def never_polled(st: dict | None = None) -> bool:
    st = state() if st is None else st
    return not any(s.get("last_polled_at") for s in st.values())


_kicked_at = 0.0


def kick_if_empty() -> bool:
    """First run: BI was opened and no feed was ever polled. Polls the core subset now, then the rest, in background."""
    global _kicked_at
    if config.MODE == "fixtures" or connector_off() or time.time() - _kicked_at < 300:
        return False
    if not never_polled():
        return False
    _kicked_at = time.time()

    feeds = enabled_feeds()

    def plan():
        yield [f for f in feeds if f["core"]], 8
        yield [f for f in feeds if not f["core"]], WORKERS + 2

    return _start_job(plan, "first", len(feeds))


def start_poll(feed_ids: list[str] | None = None) -> bool:
    """POST /api/bi/poll: the given feeds (all enabled ones by default) now, in background."""
    if config.MODE == "fixtures" or connector_off():
        return False
    feeds = [rf.FEED_BY_ID[i] for i in feed_ids if i in rf.FEED_BY_ID] if feed_ids else enabled_feeds()
    return _start_job(lambda: iter([(feeds, WORKERS + 2)]), "manual", len(feeds))


def start_poller() -> None:
    """The bi-poller thread (app._start_pollers): no-op in fixtures mode."""
    if config.MODE == "fixtures":
        return

    def loop():
        time.sleep(BOOT_DELAY)
        while True:
            try:
                if not job()["running"]:
                    due = due_feeds()[:SLICE]
                    if due:
                        poll(due)
            except Exception:  # noqa: BLE001 — the next loop tries again
                pass
            time.sleep(LOOP * random.uniform(0.9, 1.2))

    threading.Thread(target=loop, daemon=True, name="bi-poller").start()


# ------------------------------------------------------------------ personal state (kv bi:prefs)

def prefs() -> dict:
    try:
        d = json.loads(store.kv_get(PREFS_KEY) or "{}")
    except ValueError:
        d = {}
    d = d if isinstance(d, dict) else {}
    return {"pins": d.get("pins") if isinstance(d.get("pins"), list) else [], "saved": d.get("saved") if isinstance(d.get("saved"), list) else [],
            "prefs": d.get("prefs") if isinstance(d.get("prefs"), dict) else {}}


def save_prefs(p: dict) -> None:
    store.kv_set(PREFS_KEY, json.dumps(p, ensure_ascii=False))


def saved_keys() -> set[str]:
    if ai_exposure.history_free():  # the assistant without permission: no mark of what the user saved
        return set()
    return {s.get("key") for s in prefs()["saved"] if isinstance(s, dict)}


# ------------------------------------------------------------------ read side

_COLS = "key, feed, kind, title, url, summary, authors, published_at, collected_at, lang, nodes, regions, coverages, themes, tickers, doc, media_url, duration_s, future, cluster_key"


def to_item(r: dict, saved: set[str] | None = None) -> dict:
    f = rf.FEED_BY_ID.get(r["feed"])
    return {"key": r["key"], "feed": r["feed"], "publisher": f["publisher"] if f else r["feed"], "code": f["code"] if f else r["feed"][:4].upper(),
            "kind": r["kind"], "title": r["title"], "url": r["url"], "summary": r["summary"], "authors": json.loads(r["authors"]),
            "published_at": r["published_at"], "collected_at": r["collected_at"], "lang": r["lang"], "nodes": json.loads(r["nodes"]),
            "regions": json.loads(r["regions"]), "coverages": json.loads(r["coverages"]), "themes": json.loads(r["themes"]),
            "tickers": json.loads(r["tickers"]), "doc": r["doc"], "media": r["media_url"], "saved": r["key"] in saved if saved is not None else False,
            "outlets": 1, "why": None}


def _since(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


def when(r: dict) -> str:
    """Ordering date: the publication, or two days before the collection for an item whose feed gives no date (a first
    poll brings many of them at once; they must not stand on top of dated news)."""
    return r["published_at"] or (datetime.fromisoformat(r["collected_at"].replace("Z", "+00:00")) - timedelta(hours=bi_rank.UNDATED_AGE_H)).isoformat()


def load(days: float, kinds: list[str] | None = None, feeds: list[str] | None = None, q_terms: list | None = None, future: bool = False) -> list[dict]:
    """Raw rows of the window, newest first, from the enabled feeds (a feed switched off in Settings is not listed)."""
    _db()
    on = {f["id"] for f in enabled_feeds()}
    feeds = [f for f in feeds if f in on] if feeds else None
    where, params = ["coalesce(published_at, collected_at) >= ?", "future=?"], [_since(days), 1 if future else 0]
    if kinds:
        where.append(f"kind IN ({','.join('?' * len(kinds))})")
        params += kinds
    if feeds is not None:
        where.append(f"feed IN ({','.join('?' * len(feeds))})" if feeds else "0")
        params += feeds
    rows = store.rows(f"SELECT {_COLS} FROM bi_item WHERE {' AND '.join(where)} ORDER BY coalesce(published_at, collected_at) DESC", tuple(params))
    out = [r for r in rows if r["feed"] in on]
    out.sort(key=when, reverse=True)
    if q_terms:
        out = [r for r in out if newsfeed.matches({"title": r["title"], "summary": r["summary"], "tickers": [r["authors"], r["tickers"]]}, q_terms)]
    return out


def is_marque(r: dict) -> bool:
    f = rf.FEED_BY_ID.get(r["feed"])
    return bool(f and (f["marque"] or (f["marque_re"] and f["marque_re"].search(r["title"]))))


def is_deep(r: dict) -> bool:
    f = rf.FEED_BY_ID.get(r["feed"])
    return bool(f) and r["kind"] in ("paper", "analysis") and (f["deep"] or len(r["summary"] or "") >= 200) and r["nodes"] != "[]"


VIEW_DAYS = {"best": 14, "featured": 10, "deep": 60, "marque": 400, "theme": 30, "all": 30, "saved": 400}


def query(node: str | None = None, nodes: list[str] | None = None, group: str | None = None, region: str | None = None, coverage: str | None = None,
          view: str = "all", q: str | None = None, feed: str | None = None, author: str | None = None, kind: str | None = None, theme: str | None = None,
          ticker: str | None = None, days: float | None = None, limit: int = 50, offset: int = 0, lang: str | None = None, facets: bool = True) -> dict:
    """{items, total, facets, window_days}: the research lists of BI and BNEF. Ranked views carry `why`."""
    saved = saved_keys()
    if view == "saved":
        if ai_exposure.history_free():
            raise PermissionError("relatórios salvos são dados pessoais: permita em ASK → Ajustes / saved reports are personal data: allow it in ASK → Settings")
        return _saved_list(saved, limit, offset)
    terms = newsfeed.search_terms(q)
    days = float(days) if days else float(VIEW_DAYS.get(view, 30) if not terms else max(VIEW_DAYS.get(view, 30), 180))
    kinds = [k for k in (kind or "").split(",") if k] or None
    feeds = [f for f in (feed or "").split(",") if f] or None
    rows = load(min(days, 400), kinds, feeds, terms)
    if view == "marque":
        rows = [r for r in rows if is_marque(r)]
    elif view == "deep":
        rows = [r for r in rows if is_deep(r)]
    elif view in ("best", "featured"):
        rows = [r for r in rows if r["nodes"] != "[]"]
    elif view == "theme":
        rows = [r for r in rows if r["themes"] != "[]"]
    if theme:
        rows = [r for r in rows if f'"{theme}"' in r["themes"]]
    if author:
        a = tax.fold(author)
        rows = [r for r in rows if any(tax.fold(x) == a for x in json.loads(r["authors"]))]
    if ticker:
        t = ticker.upper()
        rows = [r for r in rows if f'"{t}"' in r["tickers"] or f'"{t}.US"' in r["tickers"]]
    if group == "bnef":
        bset = {f["id"] for f in rf.FEEDS if f["group"] == "bnef"}
        bn = {x for n in tax.BNEF_NODES for x in tax.subtree(n)}
        rows = [r for r in rows if r["feed"] in bset or bn & set(json.loads(r["nodes"]))]
    want: set[str] = set()
    for n in ([node] if node else []) + list(nodes or []):
        if n in tax.NODES:
            want |= set(tax.subtree(n))
    items = [to_item(r, saved) for r in rows]
    for it, r in zip(items, rows):
        it["_cluster"] = r["cluster_key"] or r["key"]
    # facets: each counted with the other filters on
    f_node = (lambda it: bool(want & set(it["nodes"]))) if want else (lambda it: True)
    f_reg = (lambda it: region in it["regions"]) if region else (lambda it: True)
    f_cov = (lambda it: coverage in it["coverages"]) if coverage else (lambda it: True)
    fac = None
    if facets:
        regs, covs, nds, fds = Counter(), Counter(), Counter(), Counter()
        for it in items:
            n, r, c = f_node(it), f_reg(it), f_cov(it)
            if n and c:
                regs.update(it["regions"])
            if n and r:
                covs.update(it["coverages"])
            if r and c:
                nds.update({p for x in it["nodes"] if x in tax.NODES for p in tax.path(x)})
            if n and r and c:
                fds[it["feed"]] += 1
        fac = {"regions": {r[0]: regs.get(r[0], 0) for r in tax.REGIONS}, "coverages": {c[0]: covs.get(c[0], 0) for c in tax.COVERAGES},
               "nodes": {n: nds.get(n, 0) for n in tax.NODES}, "feeds": dict(fds.most_common())}
    items = [it for it in items if f_node(it) and f_reg(it) and f_cov(it)]
    items = _collapse(items)
    if view in ("best", "featured"):
        now = datetime.now(timezone.utc)
        for it in items:
            it["why"] = bi_rank.score(it, now, want or None, lang, it["outlets"])
        items.sort(key=lambda it: (-it["why"]["score"], it["published_at"] or "", it["key"]))
        if view == "featured":
            items = bi_rank.diversify(items, max(limit + offset, 8), 2, 3)
        else:  # the first screen is varied; the rest keeps the rank order (the same list whatever the page)
            top = bi_rank.diversify(items, 40, 2, 3)
            keys = {it["key"] for it in top}
            items = top + [it for it in items if it["key"] not in keys]
    total = len(items)
    page = items[offset:offset + limit]
    for it in page:
        it.pop("_cluster", None)
    return {"items": page, "total": total, "facets": fac, "window_days": days}


def _collapse(items: list[dict]) -> list[dict]:
    """One item per story: the first outlet that ran it leads; `outlets` counts the publishers, `others` lists them."""
    groups: dict[str, list[dict]] = {}
    for it in items:
        groups.setdefault(it["_cluster"], []).append(it)
    out, done = [], set()
    for it in items:
        c = it["_cluster"]
        if c in done:
            continue
        done.add(c)
        g = groups[c]
        lead = it if len(g) == 1 else min(g, key=lambda x: x["published_at"] or x["collected_at"])
        pubs = {x["publisher"] for x in g}
        lead["outlets"] = len(pubs)
        if len(g) > 1:
            lead["others"] = [{"publisher": x["publisher"], "title": x["title"], "url": x["url"]} for x in g if x is not lead][:5]
        out.append(lead)
    return out


def _saved_list(saved: set[str], limit: int, offset: int) -> dict:
    snaps = [s for s in prefs()["saved"] if isinstance(s, dict) and s.get("key")]
    live = {}
    if snaps:
        _db()
        keys = [s["key"] for s in snaps]
        live = {r["key"]: to_item(r, saved) for r in store.rows(f"SELECT {_COLS} FROM bi_item WHERE key IN ({','.join('?' * len(keys))})", tuple(keys))}
    items = [{**(live.get(s["key"]) or snapshot_item(s)), "saved": True, "saved_at": s.get("saved_at")} for s in reversed(snaps)]
    return {"items": items[offset:offset + limit], "total": len(items), "facets": None, "window_days": None}


def snapshot_item(s: dict) -> dict:
    """A saved report whose item already left the store: the link and title kept when it was saved."""
    f = rf.FEED_BY_ID.get(s.get("feed") or "")
    return {"key": s["key"], "feed": s.get("feed"), "publisher": s.get("publisher") or (f["publisher"] if f else None), "code": f["code"] if f else None,
            "kind": s.get("kind") or "analysis", "title": s.get("title"), "url": s.get("url"), "summary": s.get("summary"), "authors": s.get("authors") or [],
            "published_at": s.get("published_at"), "collected_at": None, "lang": s.get("lang"), "nodes": s.get("nodes") or [], "regions": [], "coverages": [],
            "themes": [], "tickers": [], "doc": None, "media": None, "saved": True, "outlets": 1, "why": None}


def get_items(keys: list[str]) -> list[dict]:
    _db()
    if not keys:
        return []
    rows = {r["key"]: r for r in store.rows(f"SELECT {_COLS} FROM bi_item WHERE key IN ({','.join('?' * len(keys))})", tuple(keys))}
    return [to_item(rows[k]) for k in keys if k in rows]


_counts_cache: dict = {"version": -1, "at": 0.0, "data": None}


def counts30() -> dict[str, int]:
    """Items of the last 30 days per node, descendants included."""
    if _counts_cache["data"] is not None and _counts_cache["version"] == _version and time.time() - _counts_cache["at"] < 600:
        return _counts_cache["data"]
    _db()
    c: Counter = Counter()
    on = {f["id"] for f in enabled_feeds()}
    for r in store.rows("SELECT feed, nodes FROM bi_item WHERE future=0 AND coalesce(published_at, collected_at) >= ?", (_since(30),)):
        if r["feed"] in on:
            c.update({p for x in json.loads(r["nodes"]) if x in tax.NODES for p in tax.path(x)})
    _counts_cache.update(version=_version, at=time.time(), data=dict(c))
    return _counts_cache["data"]


def meta(node: str | None = None, used: list[dict] | None = None) -> dict:
    """{sources, as_of, stale, feeds, status}: provenance of a list. Sources are the feeds of the node (all without one)."""
    st = state()
    sub = set(tax.subtree(node)) if node in tax.NODES else None
    used_ids = {i["feed"] for i in used or []}
    on = enabled_feeds(st)
    src, ok, failed, pending = [], 0, 0, 0
    for f in on:
        s = st.get(f["id"]) or {}
        polled, err = bool(s.get("last_polled_at")), s.get("last_error")
        ok += polled and not err
        failed += bool(err)
        pending += not polled
        if sub is None or sub & set(f["nodes"]) or f["id"] in used_ids:
            src.append({"id": f["id"], "publisher": f["publisher"], "ok": bool(polled and not err) if polled else None, "last_ok": s.get("last_ok"), "error": err})
    as_of = max((s["last_ok"] for s in src if s["last_ok"]), default=None)
    j = job()
    off = connector_off()
    if off:
        status = {"state": "off", "done": 0, "total": len(on), "pt": "coleta desativada em SOURCES", "en": "collection disabled in SOURCES"}
    elif j["running"]:
        n, m = min(j["done"], j["total"]), j["total"]
        status = {"state": "collecting", "done": n, "total": m, "pt": f"coletando {n}/{m} feeds", "en": f"collecting {n}/{m} feeds"}
    elif pending == len(on):
        status = {"state": "empty", "done": 0, "total": len(on), "pt": "nenhum feed coletado ainda", "en": "no feed collected yet"}
    elif pending:
        status = {"state": "collecting", "done": len(on) - pending, "total": len(on), "pt": f"coletando {len(on) - pending}/{len(on)} feeds",
                  "en": f"collecting {len(on) - pending}/{len(on)} feeds"}
    else:
        status = {"state": "ready", "done": len(on), "total": len(on), "pt": f"{ok} feeds em dia, {failed} com erro", "en": f"{ok} feeds up to date, {failed} failing"}
    stale = bool(as_of and newsfeed._epoch(as_of) < time.time() - 6 * 3600) or (not as_of)
    return {"sources": src, "as_of": as_of, "stale": stale, "feeds": {"enabled": len(on), "total": len(rf.FEEDS), "ok": ok, "failed": failed, "pending": pending},
            "status": status}
