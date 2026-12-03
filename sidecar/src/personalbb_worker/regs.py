"""REGS store, poller and routes: official regulatory publications (rules, proposals, consultations, guidance,
enforcement, policy signals) by jurisdiction, the press stories about regulation, subscriptions (docs/regs.md §4).

Where the items come from
  sources/regulatory_feeds.py  the REGS feeds of regulators, central banks, gazettes, legislatures and standard setters,
                               polled here (regs-poller) into regs_item;
  MIRRORS                      the regulator feeds BI already polls: their bi_item rows are copied by watermark (a
                               read-only SELECT on bi_item), never polled twice;
  press                        TOP Regulation News: the world and trade press BI / TOP already store in bi_item plus the
                               Brazilian press of newsfeed (news_item), kept when regs_classify.press_match finds a
                               regulator or a regulatory term, one row per story (cluster), ranked by match score,
                               outlets and recency. Nothing is stored for them here.
Stored per item: title, link, the feed's own lead, the official abstract (text="show" feeds only), dates, reference,
deadlines and the classification (document type, policy areas). The archive has no age limit, only a hard cap of
MAX_ITEMS rows (the oldest go first).

Polling is polite: each feed on its own interval (doubled after each failure in a row, at most 6 h), core feeds first,
at most SLICE feeds a round, one request at a time per host with at least 1 s between two, conditional GETs. The poller
does nothing in fixtures mode or with the REGS connector switched off in SOURCES. When the store is empty, opening REGS
polls the core feeds at once (kick) and the routes answer `collecting: {done, total}`.

Personal state: the feed switches (regs_feed_state.enabled) and the subscriptions (regs_sub). Inside a model call
without the user's permission (ai_exposure.history_free) the routes ignore the switches and list no subscription.
The briefing note and the official text are in regs_brief.py; it reads items through get_item(key).
"""

import functools
import json
import math
import os
import random
import re
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from . import ai_exposure, bi_feed, config, newsfeed, newspages, newssignals, store
from . import regs_classify as C
from .sources import regulatory_feeds as R
from .sources import research_feeds as rf

CONNECTOR = "regs"           # connectors.CONNECTORS id (SOURCES switch)
BOOT_DELAY = 120             # seconds before the first round after the worker starts
LOOP = 60                    # seconds between two rounds
SLICE = 24                   # feeds per round at most
WORKERS = 4                  # hosts polled in parallel
MIN_HOST_PAUSE = 1.0         # seconds between two requests to one host, at least
MAX_ITEMS = 300_000          # archive cap (the oldest rows go first)
MIRROR_BATCH = 2000          # bi_item rows copied per mirror and round
REFRESH_AGE = 15 * 60        # refresh=1 re-polls the feeds not read in the last 15 minutes
KICK_COOLDOWN = 300
PRESS_TTL = 45.0             # seconds the press list of a window is kept in memory
PRESS_MAX_HOURS = 168
PRESS_MATCH_W = 0.5          # rank of a press story: 0.5·match + 2·log2(outlets) + 6·e^(−age/12 h)
PRESS_RECENCY, PRESS_HALF_H = 6.0, 12.0
COVERAGE_DAYS = (2, 14)      # press coverage of an item: from 2 days before to 14 days after its date
SPOTLIGHT_TYPES = ("final", "proposal", "consultation", "legislation", "decision")
RANK_POOL = 3000             # sort=rank scores the newest RANK_POOL matching items
SUB_MAX, SUB_NAME_MAX, SUB_Q_MAX = 100, 80, 300
LIMIT_MAX = 200

SCHEMA = """
CREATE TABLE IF NOT EXISTS regs_item (
  key TEXT PRIMARY KEY, feed TEXT NOT NULL, origin TEXT NOT NULL, regulator TEXT NOT NULL, jurisdiction TEXT NOT NULL,
  region TEXT NOT NULL, type TEXT NOT NULL, areas TEXT NOT NULL DEFAULT '[]', title TEXT NOT NULL, url TEXT NOT NULL,
  summary TEXT, abstract TEXT, lang TEXT, published_at TEXT, first_seen TEXT NOT NULL, updated_at TEXT, ref TEXT,
  comment_close TEXT, effective_on TEXT, doc_url TEXT, significant INTEGER NOT NULL DEFAULT 0,
  extra TEXT NOT NULL DEFAULT (json_object()), folded TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS ix_regs_item_when ON regs_item(coalesce(published_at, first_seen));
CREATE INDEX IF NOT EXISTS ix_regs_item_regulator ON regs_item(regulator);
CREATE INDEX IF NOT EXISTS ix_regs_item_region_when ON regs_item(region, coalesce(published_at, first_seen));
CREATE INDEX IF NOT EXISTS ix_regs_item_close ON regs_item(comment_close);
CREATE INDEX IF NOT EXISTS ix_regs_item_effective ON regs_item(effective_on);
CREATE INDEX IF NOT EXISTS ix_regs_item_feed ON regs_item(feed);
CREATE INDEX IF NOT EXISTS ix_regs_item_ref ON regs_item(ref);
CREATE INDEX IF NOT EXISTS ix_regs_item_seen ON regs_item(first_seen);
CREATE TABLE IF NOT EXISTS regs_feed_state (
  id TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 1, last_polled_at REAL, last_ok TEXT, last_error TEXT,
  last_count INTEGER, fails INTEGER NOT NULL DEFAULT 0, etag TEXT, modified TEXT, watermark TEXT);
CREATE TABLE IF NOT EXISTS regs_sub (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, query TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  seen_at TEXT);
"""

_tls = threading.local()
_write_lock = threading.Lock()
_poll_lock = threading.Lock()
_job_lock = threading.Lock()
_job: dict = {"running": False, "done": 0, "total": 0, "started": None, "finished": None, "what": None}
_poller = {"on": False}
_kicked_at = 0.0
_version = 0                 # bumped whenever items change
_memo: dict[tuple, tuple[int, object]] = {}


def _db():
    """This thread's connection, with the REGS tables (the DDL runs once per connection)."""
    conn = store.db()
    if getattr(_tls, "conn", None) is not conn:
        conn.executescript(SCHEMA)
        _tls.conn = conn
    return conn


def _touch() -> None:
    global _version
    _version += 1


def _cached(key: tuple, fn):
    """fn(), kept until the items change: facet counts and subscription totals scan the whole archive, and the
    pages that show them refresh every minute."""
    hit = _memo.get(key)
    if hit is not None and hit[0] == _version:
        return hit[1]
    version, value = _version, fn()
    if len(_memo) >= 256:
        _memo.clear()
    _memo[key] = (version, value)
    return value


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return rf.iso(dt)


def _pause(seconds: float) -> None:
    time.sleep(seconds)


def _spawn(target, name: str) -> None:
    """A daemon thread for a background job or the poller (tests replace it)."""
    threading.Thread(target=target, daemon=True, name=name).start()


def _epoch(iso: str | None) -> float | None:
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()


def _z(iso: str | None) -> str | None:
    """Any stored ISO time (…Z or …+00:00, with or without microseconds) as UTC "…Z" to the second."""
    t = _epoch(iso)
    return _iso(datetime.fromtimestamp(t, timezone.utc)) if t is not None else None


# ------------------------------------------------------------------ feeds: registry, mirrors, switches

def mirror_feeds() -> list[dict]:
    """The BI feeds REGS copies (regulatory_feeds.MIRRORS) as feed rows: id "bi:<BI feed id>", the BI feed's name,
    URL and poll interval, and the REGS fields of the mirror. The publisher is the regulator's full name (its REGS
    feeds', else the mirror's own), not BI's short label ("SEC", "ECB"), so a search by the full name finds the rows."""
    full: dict[str, str] = {}
    for f in R.feeds():
        full.setdefault(f["regulator"], f["publisher"])
    out = []
    for fid, m in R.MIRRORS.items():
        f = rf.FEED_BY_ID.get(fid)
        if not f:
            continue
        publisher = full.get(m["regulator"]) or m.get("publisher") or f["publisher"]
        out.append({"id": f"bi:{fid}", "bi": fid, "mirror": True, "publisher": publisher, "name": f["name"],
                    "url": f["url"], "parser": f["parser"], "poll": f["poll"], "core": False, "lang": f["lang"],
                    "regulator": m["regulator"], "jurisdiction": m["jurisdiction"], "region": m["region"],
                    "type": m.get("type"), "text": m.get("text") or "none", "licence": m.get("licence") or R.COPY})
    return out


def _index() -> dict[str, dict]:
    """regs_item.feed -> its feed: a REGS registry entry, or a mirror (keyed by the BI feed id)."""
    idx = {m["bi"]: m for m in mirror_feeds()}
    idx.update({f["id"]: f for f in R.feeds()})
    return idx


def _names(idx: dict[str, dict] | None = None) -> dict[str, str]:
    """Regulator code -> full name (the publisher of its first REGS feed, else of its mirror)."""
    idx = _index() if idx is None else idx
    out: dict[str, str] = {}
    for f in sorted(idx.values(), key=lambda f: bool(f.get("mirror"))):
        out.setdefault(f["regulator"], f["publisher"])
    return out


def _publisher(feed: dict | None, regulator: str, extra: dict, names: dict[str, str]) -> str:
    """Full name of an item's regulator: the feed's publisher, or, when the parser named another agency (one Federal
    Register query for several), that agency's name."""
    if feed and regulator == feed["regulator"]:
        return feed["publisher"]
    if regulator in names:
        return names[regulator]
    agencies = extra.get("agency_names") if isinstance(extra, dict) else None
    if isinstance(agencies, list) and agencies and isinstance(agencies[0], str):
        return agencies[0]
    return feed["publisher"] if feed else regulator


def state() -> dict[str, dict]:
    _db()
    return {r["id"]: r for r in store.rows("SELECT * FROM regs_feed_state")}


def _on(s: dict | None) -> bool:
    return True if not s or s.get("enabled") is None else bool(s["enabled"])


def enabled_feeds(st: dict[str, dict] | None = None) -> list[dict]:
    """The REGS feeds the user left on (all of them inside a model call without the user's permission)."""
    if ai_exposure.history_free():
        return list(R.feeds())
    st = state() if st is None else st
    return [f for f in R.feeds() if _on(st.get(f["id"]))]


def enabled_mirrors(st: dict[str, dict] | None = None) -> list[dict]:
    if ai_exposure.history_free():
        return mirror_feeds()
    st = state() if st is None else st
    return [m for m in mirror_feeds() if _on(st.get(m["id"]))]


def _hidden(st: dict[str, dict] | None = None) -> list[str]:
    """regs_item.feed values of the switched-off feeds (none inside a model call without the user's permission)."""
    if ai_exposure.history_free():
        return []
    st = state() if st is None else st
    return sorted(s["id"][3:] if s["id"].startswith("bi:") else s["id"] for s in st.values() if not _on(s))


def set_enabled(fid: str, enabled: bool) -> dict:
    """Switch a REGS feed or a mirror ("bi:<id>") on or off."""
    if not (R.by_id(fid) or any(m["id"] == fid for m in mirror_feeds())):
        raise LookupError(f"fonte desconhecida: {fid} / unknown feed: {fid}")
    conn = _db()
    with _write_lock:
        conn.execute("INSERT INTO regs_feed_state(id, enabled) VALUES (?,?) ON CONFLICT(id) DO UPDATE SET enabled=excluded.enabled",
                     (fid, 1 if enabled else 0))
        conn.commit()
    _touch()
    return {"id": fid, "enabled": bool(enabled)}


def connector_off() -> bool:
    from . import connectors  # late: connectors imports the database
    return CONNECTOR in connectors.disabled()


def interval_s(feed: dict, st: dict | None) -> float:
    """Seconds between two polls of a feed: its own interval, doubled after each failure in a row (≤ 6 h)."""
    return bi_feed.interval_s(feed, st)


def due_feeds(st: dict[str, dict] | None = None, now: float | None = None) -> list[dict]:
    """Enabled feeds whose interval passed: core feeds first, then the most overdue."""
    st = state() if st is None else st
    now = time.time() if now is None else now
    out = []
    for f in enabled_feeds(st):
        s = st.get(f["id"])
        last = (s or {}).get("last_polled_at")
        wait = interval_s(f, s)
        if not last or now - last >= wait - 30:
            out.append((not f["core"], -(now - last) / wait if last else -1e9, f["id"], f))
    out.sort(key=lambda x: x[:3])
    return [f for *_, f in out]


# ------------------------------------------------------------------ ingestion (upsert)

_CONTENT = ("title", "summary", "abstract", "published_at", "ref", "comment_close", "effective_on", "doc_url")
_DERIVED = ("url", "regulator", "jurisdiction", "region", "type", "areas", "lang", "significant", "extra", "folded")


def _record(feed: dict, r: dict, names: dict[str, str]) -> dict:
    """The regs_item fields of one parsed row (a regulatory_feeds row, or a mirrored bi_item row)."""
    regulator = str(r.get("regulator") or feed["regulator"]).strip().upper()[:16] or feed["regulator"]
    jur = r.get("jurisdiction") if r.get("jurisdiction") in R.JURISDICTIONS else feed["jurisdiction"]
    region = feed["region"] if jur == feed["jurisdiction"] else R.JURISDICTIONS[jur][2]
    extra = r.get("extra") if isinstance(r.get("extra"), dict) else {}
    c = C.classify({"regulator": regulator, "jurisdiction": jur, "type": feed.get("type")}, {**r, "regulator": regulator})
    publisher = _publisher(feed, regulator, extra, names)
    folded = C.fold(" ".join(x for x in (r.get("title"), r.get("summary"), r.get("ref"), r.get("abstract"), regulator, publisher) if x))
    return {"key": r["key"], "url": r["url"], "regulator": regulator, "jurisdiction": jur, "region": region, "type": c["type"],
            "areas": json.dumps(c["areas"]), "title": r["title"], "summary": r.get("summary") or None,
            "abstract": r.get("abstract") or None, "lang": r.get("lang") or feed.get("lang"),
            "published_at": r.get("published_at"), "updated_at": r.get("updated_at"), "ref": r.get("ref") or None,
            "comment_close": r.get("comment_close") or None, "effective_on": r.get("effective_on") or None,
            "doc_url": r.get("doc_url") or None, "significant": 1 if r.get("significant") else 0,
            "extra": json.dumps(extra, ensure_ascii=False, sort_keys=True), "folded": folded}


def save_rows(feed: dict, rows: list[dict], now: str | None = None) -> int:
    """Classify and store a feed's rows (a REGS feed, or a mirror: rows of its BI feed); returns how many are new.
    A known link keeps its first feed and its first_seen; when the same feed brings it again with another title, lead,
    date, reference or deadline, those fields change and updated_at is set (the source's own update time, else now).
    One exception: a REGS feed takes over a link a BI mirror stored first (the Federal Register and Fed press mirrors
    share links with the agency feeds), since the mirror's copy has no agency, reference, dates or document link;
    when that changes the regulator, jurisdiction, region, type or areas, first_seen becomes now, so a subscription
    that only matches the reclassified row counts it as new."""
    if not rows:
        return 0
    now = now or _iso(_now())
    mirror = bool(feed.get("mirror"))
    origin, stored = ("bi", feed["bi"]) if mirror else ("regs", feed["id"])
    names = _names()
    conn = _db()
    new = changed = 0
    with _write_lock:
        for r in rows:
            if not r or not r.get("key") or not r.get("title") or not r.get("url"):
                continue
            rec = _record(feed, r, names)
            old = conn.execute(f"SELECT feed, origin, {', '.join(_CONTENT + _DERIVED)} FROM regs_item WHERE key=?", (rec["key"],)).fetchone()
            if old is None:
                conn.execute(
                    "INSERT INTO regs_item(key, feed, origin, regulator, jurisdiction, region, type, areas, title, url, summary, abstract, lang, "
                    "published_at, first_seen, updated_at, ref, comment_close, effective_on, doc_url, significant, extra, folded) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (rec["key"], stored, origin, rec["regulator"], rec["jurisdiction"], rec["region"], rec["type"], rec["areas"],
                     rec["title"], rec["url"], rec["summary"], rec["abstract"], rec["lang"], rec["published_at"], now,
                     rec["updated_at"], rec["ref"], rec["comment_close"], rec["effective_on"], rec["doc_url"], rec["significant"],
                     rec["extra"], rec["folded"]))
                new += 1
                continue
            take = not mirror and old["origin"] == "bi"
            if old["feed"] != stored and not take:
                continue  # another feed saw the link first: it owns the row
            merged = {k: (rec[k] if rec[k] is not None else old[k]) for k in _CONTENT}
            merged["title"] = rec["title"]
            derived = {k: rec[k] for k in _DERIVED}
            derived["significant"] = 1 if (rec["significant"] or old["significant"]) else 0
            if rec["extra"] == "{}":
                derived["extra"] = old["extra"]
            edited = any(merged[k] != old[k] for k in _CONTENT)
            if not take and not edited and all(derived[k] == old[k] for k in _DERIVED):
                continue
            sets = {**merged, **derived}
            if take:
                sets.update(feed=stored, origin=origin)  # not an edit by the source: updated_at stays
                if any(derived[k] != old[k] for k in ("regulator", "jurisdiction", "region", "type", "areas")):
                    sets["first_seen"] = now  # reclassified: a saved search that only matches it now counts it as new
            elif edited:
                sets["updated_at"] = rec["updated_at"] or now
            conn.execute(f"UPDATE regs_item SET {', '.join(f'{k}=?' for k in sets)} WHERE key=? AND feed=?",
                         (*sets.values(), rec["key"], old["feed"]))
            changed += 1
        conn.commit()
    if new or changed:
        _touch()
    return new


def enforce_cap(limit: int | None = None) -> int:
    """Drop the oldest rows past MAX_ITEMS; returns how many went."""
    limit = MAX_ITEMS if limit is None else limit
    conn = _db()
    n = conn.execute("SELECT count(*) FROM regs_item").fetchone()[0]
    if n <= limit:
        return 0
    with _write_lock:
        conn.execute("DELETE FROM regs_item WHERE key IN (SELECT key FROM regs_item ORDER BY coalesce(published_at, first_seen) ASC, "
                     "first_seen ASC LIMIT ?)", (n - limit,))
        conn.commit()
    _touch()
    return n - limit


def _save_state(fid: str, *, err: str | None, count: int | None, val: dict | None = None, watermark: str | None = None) -> None:
    conn = _db()
    val = val or {}
    with _write_lock:
        conn.execute(
            "INSERT INTO regs_feed_state(id, enabled, last_polled_at, last_ok, last_error, last_count, fails, etag, modified, watermark) "
            "VALUES (?,1,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET last_polled_at=excluded.last_polled_at, "
            "last_ok=coalesce(excluded.last_ok, regs_feed_state.last_ok), last_error=excluded.last_error, "
            "last_count=coalesce(excluded.last_count, regs_feed_state.last_count), "
            "fails=CASE WHEN excluded.last_error IS NULL THEN 0 ELSE regs_feed_state.fails + 1 END, "
            "etag=CASE WHEN excluded.last_error IS NULL THEN excluded.etag ELSE regs_feed_state.etag END, "
            "modified=CASE WHEN excluded.last_error IS NULL THEN excluded.modified ELSE regs_feed_state.modified END, "
            "watermark=coalesce(excluded.watermark, regs_feed_state.watermark)",
            (fid, time.time(), None if err else _iso(_now()), err, count, 1 if err else 0, val.get("etag"), val.get("modified"), watermark))
        conn.commit()


def _poll_feed(feed: dict, st: dict | None) -> dict:
    """Poll one REGS feed and record the outcome; never raises."""
    err, rows, val = None, None, {}
    try:
        rows, val = R.fetch(feed, (st or {}).get("etag"), (st or {}).get("modified"))
    except Exception as e:  # noqa: BLE001 — one broken feed never stops the others
        err = (str(e) or type(e).__name__)[:200]
    new = 0
    if rows:
        try:
            new = save_rows(feed, rows)
        except Exception as e:  # noqa: BLE001
            err = f"{type(e).__name__}: {e}"[:200]
    _save_state(feed["id"], err=err, count=len(rows) if rows is not None else None, val=None if err else val)
    return {"id": feed["id"], "n": len(rows) if rows is not None else None, "new": new, "error": err}


def _host_pause(host: str) -> float:
    return max(MIN_HOST_PAUSE, rf.HOST_PAUSE.get(host, rf.DEFAULT_PAUSE)) * random.uniform(1.0, 1.3)


def poll(feeds: list[dict] | None = None, workers: int = WORKERS) -> dict:
    """Poll the given REGS feeds (default: the due ones, at most SLICE), one thread per host and at most `workers` hosts
    at a time. Waits for its turn when another poll runs. Nothing in fixtures mode or with the connector off."""
    if config.MODE == "fixtures" or connector_off():
        return {"polled": 0, "new": 0, "errors": {}, "counts": {}}
    with _poll_lock:
        st = state()
        feeds = due_feeds(st)[:SLICE] if feeds is None else feeds
        groups: dict[str, list[dict]] = {}
        for f in feeds:
            groups.setdefault(rf.host_of(f) or f["id"], []).append(f)
        res: list[dict] = []

        def run(item: tuple[str, list[dict]]) -> None:
            host, fs = item
            try:
                for i, f in enumerate(fs):
                    if i:
                        _pause(_host_pause(host))
                    res.append(_poll_feed(f, st.get(f["id"])))
                    with _job_lock:
                        if _job["running"]:
                            _job["done"] += 1
            finally:
                store.close()

        if groups:
            with ThreadPoolExecutor(max_workers=max(1, min(workers, len(groups))), thread_name_prefix="regs-feed") as pool:
                list(pool.map(run, groups.items()))
        new = sum(r["new"] for r in res)
        if new:
            enforce_cap()
        return {"polled": len(res), "new": new, "errors": {r["id"]: r["error"] for r in res if r["error"]},
                "counts": {r["id"]: r["n"] for r in res}}


def _bi_ready() -> bool:
    return store.one("SELECT 1 AS x FROM sqlite_master WHERE type='table' AND name='bi_item'") is not None


def _mirror_day(published: str | None) -> str | None:
    """A date-only mirror's midnight UTC ("…T00:00:00Z" / "+00:00") as the bare day it stands for."""
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})T00:00:00(?:\.0+)?(?:Z|\+00:00)", published or "")
    return m[1] if m else published


def ingest_mirrors(only: list[str] | None = None, limit: int = MIRROR_BATCH) -> dict[str, int]:
    """Copy the bi_item rows of each enabled mirror newer than its watermark ("<collected_at>|<key>"): a read-only
    SELECT on BI's table; the rows get the mirror's REGS fields and the REGS classification. {mirror id: new rows}."""
    _db()
    if not _bi_ready():
        return {}
    st = state()
    out: dict[str, int] = {}
    for m in mirror_feeds():
        if (only and m["id"] not in only) or not _on(st.get(m["id"])):
            continue
        wm = (st.get(m["id"]) or {}).get("watermark") or ""
        at, _, k = wm.partition("|")
        try:
            got = store.rows("SELECT key, kind, title, url, summary, published_at, collected_at, lang FROM bi_item WHERE feed=? "
                             "AND (collected_at > ? OR (collected_at = ? AND key > ?)) ORDER BY collected_at, key LIMIT ?",
                             (m["bi"], at, at, k, limit))
            day_only = bool(R.MIRRORS.get(m["bi"], {}).get("day_only"))
            rows = [{"key": r["key"], "title": r["title"], "url": r["url"], "summary": r["summary"],
                     "published_at": _mirror_day(r["published_at"]) if day_only else r["published_at"],
                     "lang": r["lang"], "type": m["type"], "extra": {"bi_kind": r["kind"]}} for r in got]
            out[m["id"]] = save_rows(m, rows) if rows else 0
            mark = f"{got[-1]['collected_at']}|{got[-1]['key']}" if got else None
            _save_state(m["id"], err=None, count=len(got) if got else None, watermark=mark)
        except Exception as e:  # noqa: BLE001 — one mirror never stops the others
            _save_state(m["id"], err=f"{type(e).__name__}: {e}"[:200], count=None)
    if any(out.values()):
        enforce_cap()
    return out


# ------------------------------------------------------------------ background jobs and the poller thread

def job() -> dict:
    with _job_lock:
        return dict(_job)


def polling() -> bool:
    return job()["running"] or _poll_lock.locked()


def collecting() -> dict | None:
    """{done, total} while a background collection runs (first run, poll now, refresh), else None."""
    j = job()
    return {"done": min(j["done"], j["total"]), "total": j["total"]} if j["running"] else None


def _start_job(plan, what: str, total: int) -> bool:
    """Run plan() in a thread unless a job is already running."""
    with _job_lock:
        if _job["running"]:
            return False
        _job.update(running=True, done=0, total=total, started=_iso(_now()), finished=None, what=what)

    def run():
        try:
            plan()
        except Exception:  # noqa: BLE001 — the poller tries again on its next round
            pass
        finally:
            with _job_lock:
                _job.update(running=False, finished=_iso(_now()))
            store.close()

    _spawn(run, "regs-poll-job")
    return True


def _empty() -> bool:
    _db()
    if store.one("SELECT 1 AS x FROM regs_item LIMIT 1"):
        return False
    return not store.one("SELECT 1 AS x FROM regs_feed_state WHERE last_polled_at IS NOT NULL AND id NOT LIKE 'bi:%' LIMIT 1")


def kick_if_empty() -> bool:
    """First run: REGS was opened and the store is empty. Copies the mirrors and polls the core feeds now, in the
    background (the routes answer `collecting` meanwhile); the poller reads the rest."""
    global _kicked_at
    if config.MODE == "fixtures" or connector_off() or time.time() - _kicked_at < KICK_COOLDOWN:
        return False
    if not _empty():
        return False
    _kicked_at = time.time()
    core = [f for f in enabled_feeds() if f["core"]]

    def plan():
        ingest_mirrors()
        poll(core, WORKERS)

    return _start_job(plan, "first", len(core))


def start_poll(feed_id: str | None = None) -> bool:
    """POST /api/regs/poll: one feed (or a mirror "bi:<id>") now, or every enabled feed and mirror, in the background."""
    if feed_id:
        if feed_id.startswith("bi:"):
            if not any(m["id"] == feed_id for m in mirror_feeds()):
                raise LookupError(f"fonte desconhecida: {feed_id} / unknown feed: {feed_id}")
            feeds, only = [], [feed_id]
        else:
            f = R.by_id(feed_id)
            if not f:
                raise LookupError(f"fonte desconhecida: {feed_id} / unknown feed: {feed_id}")
            feeds, only = [f], []
    else:
        feeds, only = enabled_feeds(), None
    if config.MODE == "fixtures" or connector_off():
        return False

    def plan():
        if only is None or only:
            ingest_mirrors(only or None)
        if feeds:
            poll(feeds, WORKERS)

    return _start_job(plan, "manual", len(feeds))


def start_refresh() -> bool:
    """refresh=1 of the list routes: the mirrors and the enabled feeds not read in the last REFRESH_AGE seconds."""
    if config.MODE == "fixtures" or connector_off():
        return False
    st = state()
    now = time.time()
    feeds = [f for f in enabled_feeds(st) if now - ((st.get(f["id"]) or {}).get("last_polled_at") or 0) >= REFRESH_AGE]
    feeds.sort(key=lambda f: not f["core"])

    def plan():
        ingest_mirrors()
        if feeds:
            poll(feeds, WORKERS)

    return _start_job(plan, "refresh", len(feeds))


def start_poller(delay: float = BOOT_DELAY) -> None:
    """The regs-poller thread (app._start_pollers; idempotent; nothing in fixtures mode): every LOOP seconds the
    mirrors, then the due feeds (at most SLICE)."""
    with _job_lock:
        if config.MODE == "fixtures" or _poller["on"]:
            return
        _poller["on"] = True

    def loop():
        time.sleep(delay)
        while True:
            try:
                if not connector_off() and not job()["running"]:
                    ingest_mirrors()
                    due = due_feeds()[:SLICE]
                    if due:
                        poll(due)
            except Exception:  # noqa: BLE001 — the next round tries again
                pass
            finally:
                store.close()
            time.sleep(LOOP * random.uniform(0.9, 1.2))

    _spawn(loop, "regs-poller")


def ensure() -> None:
    """A REGS page was opened: the poller runs (soon, if the worker did not start it) and a first run starts now."""
    start_poller(5.0)
    kick_if_empty()


# ------------------------------------------------------------------ read side: items

_COLS = ("key", "feed", "origin", "regulator", "jurisdiction", "region", "type", "areas", "title", "url", "summary",
         "abstract", "lang", "published_at", "first_seen", "updated_at", "ref", "comment_close", "effective_on", "doc_url",
         "significant", "extra")
_SEL = ", ".join(f"i.{c}" for c in _COLS)
_WHEN = "coalesce(i.published_at, i.first_seen)"


def _loads(s, default):
    try:
        v = json.loads(s) if s else default
    except ValueError:
        return default
    return v if isinstance(v, type(default)) else default


class _Ctx:
    """What the item builder needs once per request: the feed index, regulator names, today."""

    def __init__(self, today: date | None = None):
        self.idx = _index()
        self.names = _names(self.idx)
        self.today = today or _now().date()


def to_item(r: dict, ctx: _Ctx, full: bool = False) -> dict:
    """A regs_item row as RegItem (RegItemFull with full=True: plus abstract and extra)."""
    f = ctx.idx.get(r["feed"])
    extra = _loads(r.get("extra"), {})
    it = {"key": r["key"], "title": r["title"], "summary": r["summary"], "url": r["url"], "doc_url": r["doc_url"],
          "regulator": r["regulator"], "publisher": _publisher(f, r["regulator"], extra, ctx.names), "feed": r["feed"],
          "feed_name": f["name"] if f else r["feed"], "jurisdiction": r["jurisdiction"], "region": r["region"],
          "type": r["type"], "stage": C.stage(r, ctx.today), "areas": _loads(r.get("areas"), []), "ref": r["ref"],
          "comment_close": r["comment_close"], "effective_on": r["effective_on"], "published_at": r["published_at"],
          "first_seen": r["first_seen"], "updated_at": r["updated_at"], "significant": bool(r["significant"]),
          "lang": r["lang"], "licence": f["licence"] if f else R.COPY, "text": f["text"] if f else "none"}
    if full:
        it.update(abstract=r["abstract"], extra=extra)
    return it


def get_item(key: str) -> dict | None:
    """The RegItemFull of one item (every RegItem field, licence, text, publisher and feed_name included, plus abstract
    and extra), or None when the key is unknown (used by regs_brief)."""
    key = str(key or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{20}", key):
        return None
    _db()
    r = store.one(f"SELECT {_SEL} FROM regs_item AS i WHERE i.key=?", (key,))
    return to_item(r, _Ctx(), full=True) if r else None


def _stage_sql(today: str) -> tuple[str, list]:
    """regs_classify.stage as an SQL expression over regs_item AS i (the same rules; test_regs checks they agree)."""
    return ("(CASE WHEN i.comment_close >= ? THEN 'open' "
            "WHEN i.type IN ('proposal','consultation') OR (i.type = 'legislation' AND i.effective_on IS NULL) "
            "THEN (CASE WHEN i.comment_close IS NOT NULL THEN 'closed' ELSE 'proposed' END) "
            "WHEN i.type IN ('final','legislation') THEN (CASE WHEN i.effective_on > ? THEN 'adopted' ELSE 'in_force' END) "
            "END)", [today, today])


def _in(col: str, vals: list) -> tuple[str, list]:
    return f"{col} IN ({','.join('?' * len(vals))})", list(vals)


def _conds(f: dict | None, today: str, skip: str | None = None) -> tuple[list[str], list]:
    """SQL conditions of one filter set over regs_item AS i; `skip` leaves one facet's own filter out."""
    parts, params = [], []
    f = f or {}

    def add(sql: str, p: list) -> None:
        parts.append(sql)
        params.extend(p)

    for k, col in (("region", "i.region"), ("jur", "i.jurisdiction"), ("reg", "i.regulator"), ("type", "i.type")):
        if f.get(k) and skip != k:
            add(*_in(col, f[k]))
    if f.get("area") and skip != "area":
        sql, p = _in("a.value", f["area"])
        add(f"EXISTS (SELECT 1 FROM json_each(i.areas) AS a WHERE {sql})", p)
    if f.get("stage") and skip != "stage":
        expr, p = _stage_sql(today)
        sql, p2 = _in(expr, f["stage"])
        add(sql, p + p2)
    if f.get("q"):
        sql, p = C.sql_where(f["q"], "i.folded")
        if sql != "1":
            add(sql, p)
    if f.get("since"):
        add(f"{_WHEN} >= ?", [f["since"]])
    if skip != "year":
        if f.get("from"):
            add(f"{_WHEN} >= ?", [f["from"]])
        if f.get("to"):
            add(f"{_WHEN} < ?", [f["to"]])
    if f.get("seen_after"):
        add("i.first_seen > ?", [f["seen_after"]])
    return parts, params


def _where(f: dict | None, today: str, hidden: list[str], sub: dict | None = None, skip: str | None = None) -> tuple[str, list]:
    parts, params = _conds(f, today, skip)
    if sub:
        p2, a2 = _conds(sub, today)
        parts += p2
        params += a2
    if hidden:
        sql, p = _in("i.feed", hidden)
        parts.append(f"NOT {sql}")
        params += p
    return (" AND ".join(parts) or "1"), params


def _count(where: str, params: list) -> int:
    return store.one(f"SELECT count(*) AS n FROM regs_item AS i WHERE {where}", tuple(params))["n"]


def _select(where: str, params: list, order: str, limit: int, offset: int = 0, order_params: list | None = None) -> list[dict]:
    return store.rows(f"SELECT {_SEL} FROM regs_item AS i WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?",
                      (*params, *(order_params or []), limit, offset))


def _order(sort: str, today: str) -> tuple[str, list]:
    if sort == "close":
        return (f"(i.comment_close IS NULL), (i.comment_close < ?), CASE WHEN i.comment_close >= ? THEN i.comment_close END, "
                f"i.comment_close DESC, {_WHEN} DESC, i.key", [today, today])
    if sort == "effective":
        return (f"(i.effective_on IS NULL), (i.effective_on < ?), CASE WHEN i.effective_on >= ? THEN i.effective_on END, "
                f"i.effective_on DESC, {_WHEN} DESC, i.key", [today, today])
    return f"{_WHEN} DESC, i.key", []


def _scored(it: dict, now: datetime, today: date | None = None) -> dict:
    score, why = C.importance(it, now, today)
    it["score"] = round(score, 3)
    it["why"] = [list(w) for w in why]
    return it


def _facets(f: dict, sub: dict | None, today: str, hidden: list[str]) -> dict:
    """Counts per facet over the filtered set, each facet ignoring its own filter."""
    expr, sp = _stage_sql(today)
    out: dict[str, dict[str, int]] = {}
    plain = {"region": ("region", "i.region"), "jurisdiction": ("jur", "i.jurisdiction"), "regulator": ("reg", "i.regulator"),
             "type": ("type", "i.type")}
    for name, (key, col) in plain.items():
        w, p = _where(f, today, hidden, sub, skip=key)
        rows = store.rows(f"SELECT {col} AS k, count(*) AS n FROM regs_item AS i WHERE {w} GROUP BY {col}", tuple(p))
        out[name] = _ordered(rows)
    w, p = _where(f, today, hidden, sub, skip="area")
    out["area"] = _ordered(store.rows(f"SELECT j.value AS k, count(*) AS n FROM regs_item AS i, json_each(i.areas) AS j WHERE {w} "
                                      f"GROUP BY j.value", tuple(p)))
    w, p = _where(f, today, hidden, sub, skip="stage")
    out["stage"] = _ordered(store.rows(f"SELECT {expr} AS k, count(*) AS n FROM regs_item AS i WHERE {w} GROUP BY k",
                                       tuple(sp + p)))
    w, p = _where(f, today, hidden, sub, skip="year")
    rows = store.rows(f"SELECT substr({_WHEN}, 1, 4) AS k, count(*) AS n FROM regs_item AS i WHERE {w} GROUP BY k", tuple(p))
    out["year"] = {r["k"]: r["n"] for r in sorted(rows, key=lambda r: r["k"] or "", reverse=True) if r["k"]}
    return out


def _ordered(rows: list[dict]) -> dict[str, int]:
    return {r["k"]: r["n"] for r in sorted(rows, key=lambda r: (-r["n"], str(r["k"]))) if r["k"] is not None}


# ------------------------------------------------------------------ parameters

_CODE = re.compile(r"^[A-Z0-9_]{1,16}$")


def _list(q: dict, name: str) -> list[str]:
    return [x.strip() for x in str(q.get(name) or "").split(",") if x.strip()]


def _codes(vals, kind: str) -> list[str]:
    """Upper-case codes of regions / jurisdictions / regulators; ValueError for an unknown region or jurisdiction."""
    out = []
    for v in vals or []:
        c = str(v).strip().upper()
        if not c:
            continue
        if kind == "region" and c not in R.REGIONS:
            raise ValueError(f"região desconhecida: {c} / unknown region: {c} ({', '.join(R.REGIONS)})")
        if kind == "jur" and c not in R.JURISDICTIONS:
            raise ValueError(f"jurisdição desconhecida: {c} / unknown jurisdiction: {c}")
        if kind == "reg" and not _CODE.match(c):
            raise ValueError(f"código de regulador inválido: {c} / invalid regulator code: {c}")
        if c not in out:
            out.append(c)
    return out


def _ids(vals, kind: str) -> list[str]:
    """Lower-case ids of document types / areas / stages; ValueError for an unknown id."""
    vocab = {"type": C.TYPE_LABELS, "area": C.AREA_LABELS, "stage": C.STAGE_LABELS}[kind]
    word = {"type": "tipo", "area": "área", "stage": "estágio"}[kind]
    out = []
    for v in vals or []:
        c = str(v).strip().lower()
        if not c:
            continue
        if c not in vocab:
            raise ValueError(f"{word} desconhecido: {c} / unknown {kind}: {c} ({', '.join(vocab)})")
        if c not in out:
            out.append(c)
    return out


def _int(q: dict, name: str, default: int, lo: int, hi: int) -> int:
    raw = str(q.get(name) or "").strip()
    if not raw:
        return default
    try:
        n = int(float(raw))
    except ValueError:
        raise ValueError(f"{name} deve ser um número / {name} must be a number") from None
    return max(lo, min(hi, n))


def _day(q: dict, name: str) -> date | None:
    raw = str(q.get(name) or "").strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        raise ValueError(f"{name}: data inválida, use AAAA-MM-DD / {name}: invalid date, use YYYY-MM-DD") from None


def _today(q: dict | None) -> date:
    """The user's calendar day: `today=` (the screen's day in its own time zone) when it is within a day of the UTC
    date, else the UTC date. Stages (open or closed), the deadline lists and the calendar count from it, so a
    consultation closing today in Brasília is not "closed" from 21:00 on."""
    utc = _now().date()
    try:
        d = date.fromisoformat(str((q or {}).get("today") or "").strip())
    except ValueError:
        return utc
    return d if abs((d - utc).days) <= 1 else utc


def _flag(q: dict, name: str) -> bool:
    return str(q.get(name) or "").strip().lower() not in ("", "0", "false", "no")


def _filters(q: dict) -> dict:
    """The filter set of a list query (region, jur, reg, type, area, stage, q, from, to, days)."""
    f = {"region": _codes(_list(q, "region"), "region"), "jur": _codes(_list(q, "jur"), "jur"),
         "reg": _codes(_list(q, "reg"), "reg"), "type": _ids(_list(q, "type"), "type"),
         "area": _ids(_list(q, "area"), "area"), "stage": _ids(_list(q, "stage"), "stage")}
    text = str(q.get("q") or "").strip()[:SUB_Q_MAX]
    parsed = C.parse_query(text) if text else None
    f["q"] = parsed if parsed and any(parsed.values()) else None
    d_from, d_to = _day(q, "from"), _day(q, "to")
    if d_from and d_to and d_to < d_from:
        raise ValueError("to antes de from / to is before from")
    f["from"] = d_from.isoformat() if d_from else None
    f["to"] = (d_to + timedelta(days=1)).isoformat() if d_to else None
    days = _int(q, "days", 0, 0, 36500)
    f["days"] = days or None
    f["since"] = _iso((_now() - timedelta(days=days)).replace(minute=0, second=0, microsecond=0)) if days else None  # to the hour: cacheable
    return f


# ------------------------------------------------------------------ subscriptions (regs_sub, personal)

_SUB_ID = re.compile(r"^[a-z0-9]{1,32}$")


def clean_query(query) -> dict:
    """A SubQuery {q?, region?, jur?, reg?, type?, area?}: trimmed, codes upper case, ids lower case, empty fields left
    out; ValueError for an unknown region, jurisdiction, type or area, or a query without any criterion."""
    if not isinstance(query, dict):
        raise ValueError("query deve ser um objeto / query must be an object")
    out: dict = {}
    words = " ".join(str(query.get("q") or "").split())[:SUB_Q_MAX]
    if words:
        out["q"] = words

    def as_list(v):
        return [x for x in (v if isinstance(v, list) else str(v or "").split(","))]

    for k, fn in (("region", _codes), ("jur", _codes), ("reg", _codes), ("type", _ids), ("area", _ids)):
        v = fn(as_list(query.get(k)), k)
        if v:
            out[k] = v
    if not out:
        raise ValueError("a assinatura precisa de palavras ou de um filtro / the subscription needs words or a filter")
    return out


def _sub_filters(query: dict) -> dict:
    parsed = C.parse_query(query["q"]) if query.get("q") else None
    return {"q": parsed if parsed and any(parsed.values()) else None, "region": query.get("region") or [],
            "jur": query.get("jur") or [], "reg": query.get("reg") or [], "type": query.get("type") or [],
            "area": query.get("area") or []}


def _sub_rows() -> list[dict]:
    _db()
    return store.rows("SELECT * FROM regs_sub ORDER BY created_at, id")


def _sub_row(sid: str) -> dict | None:
    _db()
    return store.one("SELECT * FROM regs_sub WHERE id=?", (sid,))


def subscriptions(detail: bool = True, today_d: date | None = None) -> list[dict]:
    """The user's saved searches with their new-item counts (`new`: first_seen after seen_at, or after created_at);
    with detail, also `total` and the 3 newest items (stages from `today_d`, the screen's day; default the UTC date).
    None inside a model call without the user's permission."""
    if ai_exposure.history_free():
        return []
    rows = _sub_rows()
    if not rows:
        return []
    ctx = _Ctx(today_d) if detail else None
    today = (today_d or _now().date()).isoformat()
    hidden = _hidden()
    out = []
    for s in rows:
        query = _loads(s["query"], {})
        sf = _sub_filters(query)
        w, p = _where(None, today, hidden, {**sf, "seen_after": s["seen_at"] or s["created_at"]})
        it = {"id": s["id"], "name": s["name"], "new": _count(w, p)}
        if detail:
            w2, p2 = _where(None, today, hidden, sf)
            total, latest = _cached(("sub", w2, tuple(p2), today, tuple(hidden)),
                                    lambda: (_count(w2, p2), _select(w2, p2, f"{_WHEN} DESC, i.key", 3)))
            it.update(query=query, created_at=s["created_at"], seen_at=s["seen_at"], total=total,
                      latest=[to_item(r, ctx) for r in latest])
        out.append(it)
    return out


def save_sub(body: dict) -> None:
    sub = body.get("sub")
    if not isinstance(sub, dict):
        raise ValueError("sub deve ser um objeto {id?, name, query} / sub must be an object {id?, name, query}")
    name = " ".join(str(sub.get("name") or "").split())[:SUB_NAME_MAX]
    if not name:
        raise ValueError("a assinatura precisa de um nome / the subscription needs a name")
    query = json.dumps(clean_query(sub.get("query")), ensure_ascii=False, sort_keys=True)
    now = _iso(_now())
    conn = _db()
    sid = str(sub.get("id") or "").strip().lower()
    with _write_lock:
        if sid:
            if not _SUB_ID.match(sid) or not conn.execute("SELECT 1 FROM regs_sub WHERE id=?", (sid,)).fetchone():
                raise LookupError(f"assinatura desconhecida: {sid} / unknown subscription: {sid}")
            conn.execute("UPDATE regs_sub SET name=?, query=?, updated_at=? WHERE id=?", (name, query, now, sid))
        else:
            if conn.execute("SELECT count(*) FROM regs_sub").fetchone()[0] >= SUB_MAX:
                raise ValueError(f"no máximo {SUB_MAX} assinaturas / at most {SUB_MAX} subscriptions")
            sid = os.urandom(6).hex()
            conn.execute("INSERT INTO regs_sub(id, name, query, created_at, updated_at, seen_at) VALUES (?,?,?,?,?,NULL)",
                         (sid, name, query, now, now))
        conn.commit()


def _sub_id(body: dict) -> str:
    sid = str(body.get("id") or "").strip().lower()
    if not sid:
        raise ValueError("id obrigatório / id is required")
    if not _SUB_ID.match(sid) or not _sub_row(sid):
        raise LookupError(f"assinatura desconhecida: {sid} / unknown subscription: {sid}")
    return sid


# ------------------------------------------------------------------ press: TOP Regulation News

_press_cache: dict = {}
_press_lock = threading.Lock()


@functools.lru_cache(maxsize=60_000)
def _match(title: str, summary: str | None) -> tuple | None:
    m = C.press_match(title, summary)
    return None if m is None else (float(m["score"]), tuple(m["regulators"]), tuple(m["areas"]))


def _press_sources() -> tuple[dict[str, dict], dict[str, dict], list[str]]:
    """(world press feeds, trade press feeds, newsfeed press sources) the user left on (all of them inside a model call
    without the user's permission)."""
    world = {f["id"]: f for f in newspages.world_enabled() if f["kind"] == "news" and f["id"] not in newspages.DUPLICATED}
    trade = {f["id"]: f for f in bi_feed.enabled_feeds() if f["kind"] == "news" and f["id"] not in newspages.DUPLICATED}
    free = ai_exposure.history_free()
    nf = [s["id"] for s in newsfeed.source_catalogue() if s["kind"] == "imprensa" and (free or s["enabled"])]
    return world, trade, nf


def _story(r: dict, origin: str, src: str, group: str, regions: list[str], m: tuple) -> dict:
    publisher, code = newspages.publisher_of(src)
    title, summary = r["title"], r["summary"]
    topics = _loads(r.get("topics"), []) if origin == "news" else newsfeed.topics_of(f"{title} {summary or ''}")
    cats = ["regulation"] + [c for c in newspages.categories(title, summary, topics) if c != "regulation"]
    published, collected = r["published_at"], r["collected_at"]
    at = _epoch(published) if published else ((_epoch(collected) or time.time()) - 48 * 3600)
    return {"key": r["key"], "title": title, "url": r["url"], "summary": summary, "publisher": publisher, "code": code,
            "group": group, "kind": "imprensa", "published_at": _z(published) if published else None,
            "collected_at": _z(collected), "latest": _z(published or collected), "outlets": 1, "others": [],
            "tickers": _loads(r.get("tickers"), []), "topics": topics, "cats": cats, "regions": regions,
            "lang": r.get("lang") or ("pt" if origin == "news" else None), "regulators": list(m[1]), "areas": list(m[2]),
            "score": m[0], "source": origin, "feed": src,
            "_cluster": f"{origin}:{r.get('cluster_key') or r['key']}", "_at": at, "_match": m[0]}


def _press_rows(since: datetime, until: datetime | None = None, keep=None) -> list[dict]:
    """Press stories of [since, until) that read as regulation news, one dict per stored row (not yet collapsed).
    `keep(title)` pre-filters the rows before the (cached) regulatory match."""
    world, trade, nf = _press_sources()
    s_iso, u_iso = since.isoformat(), (until or _now() + timedelta(days=1)).isoformat()
    out: list[dict] = []
    ids = list(world) + list(trade)
    if ids and _bi_ready():
        sql, p = _in("feed", ids)
        rows = store.rows("SELECT key, feed, title, url, summary, published_at, collected_at, lang, tickers, cluster_key FROM bi_item "
                          f"WHERE future=0 AND kind='news' AND coalesce(published_at, collected_at) >= ? AND coalesce(published_at, "
                          f"collected_at) < ? AND {sql}", (s_iso, u_iso, *p))
        for r in rows:
            if keep and not keep(r["title"]):
                continue
            m = _match(r["title"], r["summary"])
            if m:
                f = world.get(r["feed"]) or trade[r["feed"]]
                out.append(_story(r, "bi", r["feed"], "press" if r["feed"] in world else "trade", list(f.get("regions") or []), m))
    if nf:
        sql, p = _in("source", nf)
        rows = store.rows("SELECT key, source, title, url, summary, published_at, collected_at, topics, tickers, cluster_key FROM news_item "
                          f"WHERE off_topic IS NULL AND coalesce(published_at, collected_at) >= ? AND coalesce(published_at, "
                          f"collected_at) < ? AND {sql}", (s_iso, u_iso, *p))
        for r in rows:
            if keep and not keep(r["title"]):
                continue
            m = _match(r["title"], r["summary"])
            if m:
                out.append(_story(r, "news", r["source"], "press", ["BR"], m))
    return out


def _collapse(stories: list[dict], now: float | None = None) -> list[dict]:
    """One row per story (cluster, then the same headline), the first outlet leading; ranked by
    PRESS_MATCH_W·match + 2·log2(outlets) + PRESS_RECENCY·e^(−age/PRESS_HALF_H), best first."""
    groups: dict[str, list[dict]] = {}
    for s in stories:
        groups.setdefault(s["_cluster"], []).append(s)
    rows = []
    for g in groups.values():
        g.sort(key=lambda s: s["_at"])
        lead = dict(g[0])
        lead["_members"] = g
        rows.append(lead)
    rows.sort(key=lambda s: s["_at"])
    by_title: dict[str, dict] = {}
    merged = []
    for s in rows:
        nt = newssignals.norm_title(s["title"] or "")
        first = by_title.get(nt) if len(nt) >= 12 else None
        if first is None:
            if len(nt) >= 12:
                by_title[nt] = s
            merged.append(s)
        else:
            first["_members"] = first["_members"] + s["_members"]
    now = time.time() if now is None else now
    out = []
    for lead in merged:
        g = lead.pop("_members")
        seen, others = {lead["publisher"]}, []
        for x in g[1:]:
            if x["publisher"] not in seen:
                seen.add(x["publisher"])
                others.append({"publisher": x["publisher"], "title": x["title"], "url": x["url"]})
        last = max(g, key=lambda x: x["_at"])
        lead.update(others=others[:8], outlets=1 + len(others), latest=last["latest"],
                    regulators=list(dict.fromkeys(c for x in g for c in x["regulators"])),
                    areas=list(dict.fromkeys(a for x in g for a in x["areas"]))[:4],
                    tickers=sorted({t for x in g for t in x["tickers"]}),
                    summary=lead["summary"] or next((x["summary"] for x in g if x["summary"]), None))
        match = max(x["_match"] for x in g)
        age_h = max(0.0, (now - last["_at"]) / 3600.0)
        lead["match"] = match
        lead["score"] = round(PRESS_MATCH_W * match + 2 * math.log2(max(1, lead["outlets"]))
                              + PRESS_RECENCY * math.exp(-age_h / PRESS_HALF_H), 3)
        lead["_last"] = last["_at"]
        out.append(lead)
    out.sort(key=lambda s: (-s["score"], -s["_last"], s["key"]))
    return [{k: v for k, v in s.items() if not k.startswith("_")} for s in out]


def press(hours: int) -> list[dict]:
    """Ranked press stories about regulation of the last `hours` (kept PRESS_TTL seconds in memory)."""
    hours = max(1, min(int(hours), PRESS_MAX_HOURS))
    key = (hours, ai_exposure.history_free(), bi_feed._version)
    with _press_lock:
        hit = _press_cache.get(key)
    if hit and time.time() - hit[0] < PRESS_TTL:
        return hit[1]
    out = _collapse(_press_rows(_now() - timedelta(hours=hours)))
    with _press_lock:
        if len(_press_cache) > 16:
            _press_cache.clear()
        _press_cache[key] = (time.time(), out)
    return out


def _press_as_of(rows: list[dict]) -> str | None:
    return max((r["collected_at"] for r in rows if r.get("collected_at")), default=None)


_COVER_STOP = set(("the and for with from that this into over its new will after says said are has have not more than about "
                   "under amid what why how who when where their them they his her our your was were been being would could "
                   "should may might must also just only onto upon via per out off rule rules regulator "
                   "regulators regulation regulations regulatory").split())


def _key_words(title: str) -> set[str]:
    return {w for w in newsfeed.title_words(title or "") if w not in _COVER_STOP and (len(w) >= 4 or any(c.isdigit() for c in w))}


def coverage(it: dict, limit: int = 6) -> list[dict]:
    """Press stories that name the item's regulator and share at least two key words of its title, from 2 days
    before to 14 days after the item's date (within the press retention), best first."""
    when = _epoch(it.get("published_at") or it.get("first_seen"))
    words = _key_words(it.get("title") or "")
    if when is None or len(words) < 2:
        return []
    now = _now()
    at = datetime.fromtimestamp(when, timezone.utc)
    since = max(at - timedelta(days=COVERAGE_DAYS[0]), now - timedelta(days=newsfeed.RETENTION_DAYS))
    until = min(at + timedelta(days=COVERAGE_DAYS[1]), now + timedelta(hours=1))
    if since >= until:
        return []
    regs = {it["regulator"]}
    agencies = (it.get("extra") or {}).get("agencies")
    if isinstance(agencies, list):
        regs |= {str(a).upper() for a in agencies if isinstance(a, str)}
    rows = _press_rows(since, until, keep=lambda title: len(words & _key_words(title)) >= 2)
    return _collapse([s for s in rows if regs & set(s["regulators"])])[:limit]


# ------------------------------------------------------------------ read side: home, related, calendar, matrix

def _feeds_status(st: dict[str, dict]) -> tuple[int, int, int, str | None, set[str]]:
    """(feeds OK, feeds total, mirrors, as_of, regulators) over the enabled REGS feeds and mirrors; a mirror's status is
    its BI feed's (BI polls it)."""
    bst = bi_feed.state()
    ok = total = 0
    last: list[str] = []
    regs: set[str] = set()
    for f in enabled_feeds(st):
        s = st.get(f["id"]) or {}
        total += 1
        regs.add(f["regulator"])
        ok += bool(s.get("last_ok") and not s.get("last_error"))
        if s.get("last_ok"):
            last.append(_z(s["last_ok"]))
    mirrors = enabled_mirrors(st)
    for m in mirrors:
        b = bst.get(m["bi"]) or {}
        total += 1
        regs.add(m["regulator"])
        ok += bool(b.get("last_ok") and not b.get("last_error"))
        if b.get("last_ok"):
            last.append(_z(b["last_ok"]))
    return ok, total, len(mirrors), max((x for x in last if x), default=None), regs


def related(it: dict, ctx: _Ctx, hidden: list[str], limit: int = 8) -> list[dict]:
    """Same reference or docket first, then the same regulator with a shared policy area (or the same type)."""
    today = ctx.today.isoformat()
    picked: dict[str, dict] = {}
    base, bp = _where(None, today, hidden)

    def take(where: str, params: list) -> None:
        for r in _select(f"{base} AND i.key <> ? AND {where}", [*bp, it["key"], *params], f"{_WHEN} DESC, i.key", limit):
            if len(picked) < limit:
                picked.setdefault(r["key"], r)

    if it.get("ref"):
        take("i.ref = ?", [it["ref"]])
    dockets = [d for d in (it.get("extra") or {}).get("docket_ids") or [] if isinstance(d, str) and d.strip()][:4]
    for d in dockets:
        if len(picked) < limit:
            take("i.regulator = ? AND (i.ref = ? OR i.extra LIKE ? ESCAPE '\\')", [it["regulator"], d, C.like_pattern(f'"{d}"')])
    if len(picked) < limit:
        if it.get("areas"):
            sql, p = _in("a.value", it["areas"])
            take(f"i.regulator = ? AND EXISTS (SELECT 1 FROM json_each(i.areas) AS a WHERE {sql})", [it["regulator"], *p])
        else:
            take("i.regulator = ? AND i.type = ?", [it["regulator"], it["type"]])
    return [to_item(r, ctx) for r in picked.values()]


def _same_act(it: dict, col: str) -> tuple:
    """Two rows of one act on one date (a Federal Register correction and the original, an agency page and its FR
    notice): regulator, reference (else the folded title) and the date of the list."""
    ref = (it.get("ref") or "").strip().lower()
    return it["regulator"], ref or C.fold(it["title"])[:160], it.get(col)


def _one_per_act(items: list[dict], col: str) -> list[dict]:
    """A deadline or effective-date list with one row per act and date: the copy published first (the original, not
    the correction), in the place of the first copy listed."""
    slot: dict[tuple, int] = {}
    out: list[dict] = []
    for it in items:
        k = _same_act(it, col)
        i = slot.get(k)
        if i is None:
            slot[k] = len(out)
            out.append(it)
        elif (it["published_at"] or it["first_seen"]) < (out[i]["published_at"] or out[i]["first_seen"]):
            out[i] = it
    return out


def _diverse(items: list[dict], n: int) -> list[dict]:
    """The n newest items of a region block with one per regulator first (a legislature's or a gazette's busy day must
    not fill the block), then the next newest; newest first."""
    pick: list[dict] = []
    seen: set[str] = set()
    for it in items:
        if len(pick) < n and it["regulator"] not in seen:
            pick.append(it)
            seen.add(it["regulator"])
    keys = {it["key"] for it in pick}
    pick += [it for it in items if it["key"] not in keys][:max(0, n - len(pick))]
    order = {it["key"]: i for i, it in enumerate(items)}
    return sorted(pick, key=lambda it: order[it["key"]])


def _home(now: datetime, today: date | None = None) -> dict:
    st = state()
    hidden = _hidden(st)
    ctx = _Ctx(today or now.date())
    today = ctx.today.isoformat()
    base, bp = _where(None, today, hidden)
    regions = {}
    for reg in R.REGIONS:
        regions[reg] = _diverse([to_item(r, ctx) for r in _select(f"{base} AND i.region = ?", [*bp, reg], f"{_WHEN} DESC, i.key", 40)], 3)
    week = _iso(now - timedelta(days=7))
    cands = [to_item(r, ctx) for r in _select(f"{base} AND {_WHEN} >= ?", [*bp, week], f"{_WHEN} DESC, i.key", RANK_POOL)]
    spotlight = None
    live = [x for x in cands if x["stage"] != "closed"]     # a consultation whose comment period closed is no spotlight
    for pool in ([x for x in live if x["type"] in SPOTLIGHT_TYPES], live, cands):
        if pool:
            spotlight = max((_scored(x, now, ctx.today) for x in pool), key=lambda x: (x["score"], x["first_seen"], x["key"]))
            break
    deadlines = _one_per_act([to_item(r, ctx) for r in _select(f"{base} AND i.comment_close >= ?", [*bp, today],
                                                              f"i.comment_close, {_WHEN} DESC, i.key", 30)], "comment_close")[:6]
    horizon = (ctx.today + timedelta(days=60)).isoformat()
    effective = _one_per_act([to_item(r, ctx) for r in _select(f"{base} AND i.effective_on >= ? AND i.effective_on <= ?", [*bp, today, horizon],
                                                              f"i.effective_on, {_WHEN} DESC, i.key", 20)], "effective_on")[:4]
    month = _iso(now - timedelta(days=30))
    areas = store.rows(f"SELECT j.value AS id, count(*) AS n FROM regs_item AS i, json_each(i.areas) AS j WHERE {base} AND "
                       f"{_WHEN} >= ? GROUP BY j.value ORDER BY n DESC, j.value LIMIT 10", (*bp, month))
    ok, total, mirrors, as_of, regs = _feeds_status(st)
    top = press(48)
    if len(top) < 8:
        top = press(72)
    return {"as_of": as_of, "collecting": collecting(), "top": top[:8], "regions": regions, "spotlight": spotlight,
            "deadlines": deadlines, "effective": effective, "areas": [{"id": a["id"], "n": a["n"]} for a in areas],
            "stats": {"items_7d": _count(f"{base} AND {_WHEN} >= ?", [*bp, week]), "items_total": _count(base, bp),
                      "regulators": len(regs), "feeds_ok": ok, "feeds_total": total, "mirrors": mirrors},
            "subs": [{"id": s["id"], "name": s["name"], "new": s["new"]} for s in subscriptions(detail=False, today_d=ctx.today)]}


def feeds_answer() -> dict:
    """FeedsAnswer: every REGS feed and mirror with its switch, poll state and stored items."""
    st = state()
    bst = bi_feed.state()
    counts = {r["feed"]: r["n"] for r in store.rows("SELECT feed, count(*) AS n FROM regs_item GROUP BY feed")}
    free = ai_exposure.history_free()
    rows = []
    for f in R.feeds():
        s = st.get(f["id"]) or {}
        rows.append({"id": f["id"], "regulator": f["regulator"], "publisher": f["publisher"], "name": f["name"],
                     "url": R.url_of(f), "region": f["region"], "jurisdiction": f["jurisdiction"], "parser": f["parser"],
                     "poll": f["poll"], "licence": f["licence"], "text": f["text"], "core": bool(f["core"]),
                     "enabled": True if free else _on(s), "mirror": False, "last_ok": _z(s.get("last_ok")),
                     "last_error": s.get("last_error"), "last_count": s.get("last_count"), "items": counts.get(f["id"], 0),
                     "fails": s.get("fails") or 0})
    for m in mirror_feeds():
        s, b = st.get(m["id"]) or {}, bst.get(m["bi"]) or {}
        rows.append({"id": m["id"], "regulator": m["regulator"], "publisher": m["publisher"], "name": m["name"], "url": m["url"],
                     "region": m["region"], "jurisdiction": m["jurisdiction"], "parser": m["parser"], "poll": m["poll"],
                     "licence": m["licence"], "text": m["text"], "core": False, "enabled": True if free else _on(s), "mirror": True,
                     "last_ok": _z(b.get("last_ok")), "last_error": b.get("last_error"), "last_count": s.get("last_count"),
                     "items": counts.get(m["bi"], 0), "fails": b.get("fails") or 0})
    order = {r: i for i, r in enumerate(R.REGIONS)}
    rows.sort(key=lambda r: (order.get(r["region"], 99), r["regulator"], r["mirror"], r["name"], r["id"]))
    return {"feeds": rows, "polling": polling(), "as_of": _feeds_status(st)[3]}


# ------------------------------------------------------------------ routes

def h_meta(q):
    """Vocabularies of REGS: regions, jurisdictions, document types, policy areas and stages as [pt, en] labels, and
    the regulators covered (registry feeds and BI mirrors) with their feed counts, plus the codes only the stored items
    carry (a parser names another body: CMN acts in the BCB feed, agencies of a Federal Register query; feeds 0).
    `aliases`: every publisher name the code's items show (one per feed or mirror)."""
    v = C.vocab()
    regs: dict[str, dict] = {}
    for f in [*R.feeds(), *mirror_feeds()]:
        d = regs.setdefault(f["regulator"], {"name": f["publisher"], "jurisdiction": f["jurisdiction"], "region": f["region"],
                                             "feeds": 0, "aliases": []})
        d["feeds"] += 1
        if f["publisher"] not in d["aliases"]:
            d["aliases"].append(f["publisher"])
    idx = _index()
    names = _names(idx)
    _db()
    for r in store.rows("SELECT regulator, feed, jurisdiction, region, extra FROM regs_item GROUP BY regulator"):
        if r["regulator"] in regs:
            continue
        name = _publisher(idx.get(r["feed"]), r["regulator"], _loads(r["extra"], {}), names)
        regs[r["regulator"]] = {"name": name, "jurisdiction": r["jurisdiction"], "region": r["region"], "feeds": 0, "aliases": [name]}
    return {**v, "regulators": dict(sorted(regs.items()))}


def h_home(q):
    """REGS home: TOP Regulation News (8 press stories of 48 h, 72 h when fewer), the 3 newest items of each region,
    the Policy Spotlight (best importance of the last 7 days, with its reasons), open consultations (soonest deadline
    first), rules coming into force in 60 days, the most active policy areas of 30 days, coverage stats and the user's
    subscriptions with their new counts (none for the assistant without permission). Starts the collection on the first
    open.

    q: today= the screen's calendar day, YYYY-MM-DD (within a day of the UTC date; default the UTC date)"""
    ensure()
    return _home(_now(), _today(q))


def h_items(q):
    """The archive of regulatory items: filters, search, sort, page and facet counts.

    q: region= regions BR,AMER,EU,UK,APAC,GLOBAL (comma list); jur= jurisdiction codes US,BR,EU…; reg= regulator codes
    SEC,ESMA,CVM…; type= document types proposal,consultation,final…; area= policy areas capital,crypto…; stage=
    open,closed,proposed,adopted,in_force; q= search words (AND), "exact phrase", -excluded; from= YYYY-MM-DD; to=
    YYYY-MM-DD; days= window in days; sort= new (default), rank (importance, with score and why), close (comment
    deadline), effective (effective date); limit= rows, at most 200 (default 50); offset= first row; facets= 1 counts
    region, jurisdiction, regulator, type, area, stage and year, each ignoring its own filter; sub= id of a saved
    subscription whose query is added (personal); refresh= 1 polls the feeds not read in 15 minutes (background);
    today= the screen's calendar day, YYYY-MM-DD (stages count from it; within a day of the UTC date, default UTC's)"""
    f = _filters(q)
    sort = str(q.get("sort") or "new").strip().lower()
    if sort not in ("new", "rank", "close", "effective"):
        raise ValueError("sort: new, rank, close ou effective / sort: new, rank, close or effective")
    limit = _int(q, "limit", 50, 1, LIMIT_MAX)
    offset = _int(q, "offset", 0, 0, 10_000_000)
    sub = None
    sid = str(q.get("sub") or "").strip().lower()
    if sid:
        row = None if ai_exposure.history_free() else _sub_row(sid) if _SUB_ID.match(sid) else None
        if not row:
            raise LookupError(f"assinatura desconhecida: {sid} / unknown subscription: {sid}")
        sub = _sub_filters(_loads(row["query"], {}))
    if _flag(q, "refresh"):
        start_refresh()
    ensure()
    now = _now()
    ctx = _Ctx(_today(q))
    today = ctx.today.isoformat()
    hidden = _hidden()
    where, params = _where(f, today, hidden, sub)
    total = _count(where, params)
    if sort == "rank":
        pool = [to_item(r, ctx) for r in _select(where, params, f"{_WHEN} DESC, i.key", max(RANK_POOL, offset + limit))]
        pool = sorted((_scored(it, now, ctx.today) for it in pool), key=lambda it: (-it["score"], it["published_at"] or it["first_seen"], it["key"]))
        items = pool[offset:offset + limit]
    else:
        order, op = _order(sort, today)
        items = [to_item(r, ctx) for r in _select(where, params, order, limit, offset, op)]
    out = {"items": items, "total": total, "window_days": f["days"], "as_of": _feeds_status(state())[3], "collecting": collecting()}
    if _flag(q, "facets"):
        key = ("facets", json.dumps(f, sort_keys=True, default=str), json.dumps(sub, sort_keys=True, default=str), today, tuple(hidden))
        out["facets"] = _cached(key, lambda: _facets(f, sub, today, hidden))
    return out


def h_news(q):
    """Press stories about regulation (TOP Regulation News): world and trade press of BI / TOP and the Brazilian press
    of NEWS that name a regulator or a regulatory act, one row per story, ranked by match, outlets and recency.

    q: hours= window in hours, 1–168 (default 48); q= words (AND), "exact phrase", -excluded; limit= rows, at most 100
    (default 50)"""
    hours = _int(q, "hours", 48, 1, PRESS_MAX_HOURS)
    limit = _int(q, "limit", 50, 1, 100)
    text = str(q.get("q") or "").strip()[:SUB_Q_MAX]
    parsed = C.parse_query(text) if text else None
    ensure()
    rows = press(hours)
    if parsed and any(parsed.values()):
        rows = [r for r in rows if C.matches(C.fold(" ".join([r["title"] or "", r["summary"] or "", r["publisher"] or "", r["code"] or "",
                                                              " ".join(r["regulators"])])), parsed)]
    return {"items": rows[:limit], "as_of": _press_as_of(rows), "hours": hours}


def h_item(q, key):
    """One regulatory item in full (abstract and source fields included), its related items (same reference or docket
    first, then same regulator and policy area; at most 8) and its press coverage (stories that name the regulator and
    share key words of the title; at most 6).

    q: today= the screen's calendar day, YYYY-MM-DD (the stage counts from it; within a day of the UTC date)"""
    _db()
    r = store.one(f"SELECT {_SEL} FROM regs_item AS i WHERE i.key=?", (key,))
    if not r:
        raise LookupError(f"item desconhecido: {key} / unknown item: {key}")
    ctx = _Ctx(_today(q))
    it = to_item(r, ctx, full=True)
    return {"item": it, "related": related(it, ctx, _hidden()), "coverage": coverage(it)}


def h_calendar(q):
    """Calendar of comment deadlines and effective dates, soonest first.

    q: back= days before today, 0–365 (default 14); ahead= days after today, 1–730 (default 120); region= regions (comma
    list); area= policy areas (comma list); reg= regulator codes (comma list); today= the screen's calendar day,
    YYYY-MM-DD (within a day of the UTC date; default the UTC date)"""
    back = _int(q, "back", 14, 0, 365)
    ahead = _int(q, "ahead", 120, 1, 730)
    f = {"region": _codes(_list(q, "region"), "region"), "area": _ids(_list(q, "area"), "area"),
         "reg": _codes(_list(q, "reg"), "reg")}
    ctx = _Ctx(_today(q))
    today = ctx.today.isoformat()
    lo, hi = (ctx.today - timedelta(days=back)).isoformat(), (ctx.today + timedelta(days=ahead)).isoformat()
    where, params = _where(f, today, _hidden())
    dl = _select(f"{where} AND i.comment_close >= ? AND i.comment_close <= ?", [*params, lo, hi], f"i.comment_close, {_WHEN} DESC, i.key", 500)
    ef = _select(f"{where} AND i.effective_on >= ? AND i.effective_on <= ?", [*params, lo, hi], f"i.effective_on, {_WHEN} DESC, i.key", 500)
    return {"today": today, "deadlines": _one_per_act([to_item(r, ctx) for r in dl], "comment_close"),
            "effective": _one_per_act([to_item(r, ctx) for r in ef], "effective_on")}


def h_matrix(q):
    """Tracker matrix: items of the window per jurisdiction (or region) and policy area.

    q: days= window in days, 1–3650 (default 90; the screen uses 30, 90, 365); by= jurisdiction (default) or region;
    type= document types (comma list)"""
    days = _int(q, "days", 90, 1, 3650)
    by = str(q.get("by") or "jurisdiction").strip().lower()
    if by not in ("jurisdiction", "region"):
        raise ValueError("by: jurisdiction ou region / by: jurisdiction or region")
    f = {"type": _ids(_list(q, "type"), "type"), "since": _iso(_now() - timedelta(days=days))}
    col = "i.jurisdiction" if by == "jurisdiction" else "i.region"
    today = _now().date().isoformat()
    where, params = _where(f, today, _hidden())
    totals = store.rows(f"SELECT {col} AS r, count(*) AS n FROM regs_item AS i WHERE {where} GROUP BY {col}", tuple(params))
    cells = store.rows(f"SELECT {col} AS r, j.value AS c, count(*) AS n FROM regs_item AS i, json_each(i.areas) AS j WHERE {where} "
                       f"GROUP BY {col}, j.value", tuple(params))

    def label(code: str) -> list[str]:
        if by == "region":
            return list(R.REGION_LABELS.get(code, (code, code)))
        j = R.JURISDICTIONS.get(code)
        return [j[0], j[1]] if j else [code, code]

    rows = [{"id": t["r"], "label": label(t["r"]), "total": t["n"]} for t in sorted(totals, key=lambda t: (-t["n"], t["r"]))]
    col_tot = Counter()
    for c in cells:
        col_tot[c["c"]] += c["n"]
    order = list(C.AREA_LABELS)
    cols = [{"id": a, "label": list(C.AREA_LABELS[a]), "total": col_tot.get(a, 0)}
            for a in sorted(order, key=lambda a: (-col_tot.get(a, 0), order.index(a)))]
    return {"days": days, "by": by, "rows": rows, "cols": cols, "cells": {f"{c['r']}|{c['c']}": c["n"] for c in cells},
            "total": sum(t["n"] for t in totals)}


def h_subs(q):
    """The user's REGS subscriptions (saved searches) with new-item counts, totals and the 3 newest items (personal;
    none for the assistant without permission).

    q: today= the screen's calendar day, YYYY-MM-DD (stages of the newest items count from it)"""
    return {"subs": subscriptions(today_d=_today(q))}


def h_feeds(q):
    """REGS feeds and BI mirrors: regulator, feed, region, licence, text policy, on/off switch (personal), poll state
    and stored items."""
    ensure()
    return feeds_answer()


def h_subs_post(body):
    """Save, delete or mark REGS subscriptions as seen; returns every subscription.

    body: action= save | delete | seen | seen_all; sub= {id?, name, query: {q?, region?, jur?, reg?, type?, area?}} (save;
    with an id it edits that one); id= subscription id (delete, seen); today= the screen's calendar day, YYYY-MM-DD"""
    action = str(body.get("action") or "").strip().lower()
    if action == "save":
        save_sub(body)
    elif action in ("delete", "seen"):
        sid = _sub_id(body)
        conn = _db()
        with _write_lock:
            if action == "delete":
                conn.execute("DELETE FROM regs_sub WHERE id=?", (sid,))
            else:
                conn.execute("UPDATE regs_sub SET seen_at=? WHERE id=?", (_iso(_now()), sid))
            conn.commit()
    elif action == "seen_all":
        conn = _db()
        with _write_lock:
            conn.execute("UPDATE regs_sub SET seen_at=?", (_iso(_now()),))
            conn.commit()
    else:
        raise ValueError("action: save, delete, seen ou seen_all / action: save, delete, seen or seen_all")
    return {"subs": subscriptions(today_d=_today(body))}


def h_feed_set(body, fid):
    """Switch a REGS feed or a BI mirror ("bi:<id>") on or off; returns the feeds.

    body: enabled= true | false"""
    if not isinstance(body.get("enabled"), bool):
        raise ValueError("enabled deve ser true ou false / enabled must be true or false")
    set_enabled(fid, body["enabled"])
    return feeds_answer()


def h_poll(body):
    """Poll now, in the background: one feed (or a mirror "bi:<id>"), or every enabled feed and mirror.

    body: feed= feed id (optional)"""
    fid = str(body.get("feed") or "").strip()
    return {"started": start_poll(fid or None)}


ROUTES_GET = [
    (r"^/api/regs/meta$", h_meta),
    (r"^/api/regs/home$", h_home),
    (r"^/api/regs/items$", h_items),
    (r"^/api/regs/news$", h_news),
    (r"^/api/regs/item/([0-9a-f]{20})$", h_item),
    (r"^/api/regs/calendar$", h_calendar),
    (r"^/api/regs/matrix$", h_matrix),
    (r"^/api/regs/subs$", h_subs),
    (r"^/api/regs/feeds$", h_feeds),
]
ROUTES_POST = [
    (r"^/api/regs/subs$", h_subs_post),
    (r"^/api/regs/feeds/([a-z0-9_:]+)$", h_feed_set),
    (r"^/api/regs/poll$", h_poll),
]
