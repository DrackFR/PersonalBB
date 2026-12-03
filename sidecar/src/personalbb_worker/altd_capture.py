"""ALTD capture: the daily capture of digital and store signals, and the readers of the captured series.

What one pass captures (start_poller once a day, or capture_once now):
  apps       iOS chart positions (top free / top grossing, overall and the mapped apps' genres, per mapped storefront)
             -> altd_app_rank; iOS lookup counters (userRatingCount, averageUserRating, version) per mapped app and
             storefront, Google Play counters (realInstalls, ratings, score) per mapped package -> altd_app_stat.
  web        Tranco ranks of the mapped domains (each call returns about 30 days) -> altd_web_rank.
  stores     All the Places: the newest finished runs' counts for the mapped spiders (the last CATCHUP_RUNS runs, so a
             worker that was off for a few weeks loses nothing) -> altd_store_count, run metadata -> altd_atp_run.
             ensure_store_backfill reads the run history once (since 2021-11-13) in a background thread, resumable.
  consensus  altd_truth.capture_consensus(secs) (WP2), when that module exists.
Google Trends and Wikipedia pageviews are fetched on demand (sources/gtrends.py, sources/wikiviews.py, 24 h caches).

The universe is altd_entities.all_mappings() (WP5, imported lazily). Raw captures are stored as they come; the series
are derived on read: web_rank, store_counts (validity, carry-forward, clean_stock flags, sum over spiders) and
app_series (counter_flows of the cumulative counters, chart rank). The tables are personal for the assistant (their
universe includes the user's own mappings); the poller never runs in fixtures mode, nor under the test / dev profiles
unless PERSONALBB_TEST_ALTD_CAPTURE=1.
"""

import importlib.util
import json
import os
import random
import statistics
import threading
import time
import traceback
from collections import deque
from datetime import date, datetime, timedelta, timezone

from . import config, store
from .net import SourceError, now_iso
from .sources import alltheplaces, appstores, gtrends, tranco

POLL_SECONDS = 3600  # wake-up interval; each kind runs at most once a UTC day
START_DELAY = 240  # first pass a few minutes after the worker starts
APP_HOUR_UTC = 9  # counters are sampled from this UTC hour on, so consecutive captures are ~24 h apart
MAX_TRIES_DAY = 3
CATCHUP_RUNS = 4  # finished All the Places runs the daily capture looks back over
BACKFILL_FROM = "2021-11-13"  # first All the Places run with stats (_results.json)
BACKFILL_MAX_FAILS = 12  # consecutive failed runs that end a backfill pass (it resumes on the next call)
YIELD_WAIT = 30.0  # seconds a backfill request waits while interactive downloads queue for a slot
MAX_ERRORS = 5  # a run is invalid for a spider (its last valid count is carried) when it logged more errors
MAX_ERROR_SHARE = 0.05  # than MAX_ERRORS and than this share of its total count (for a country too): a few failed
# pages leave a near-complete listing, hundreds mean the spider lost part of it
SPLIT_SHARE_RUNS = 4  # a country's runs before 2025-03-22 = spider total x its median share in this many first valid
# runs with the country split
MAX_CARRY_RUNS = 4  # a spider missing from this many runs in a row leaves the sum (flag "partial")
MIN_RATING_FLOW = 20.0  # an app whose median rating flow is below this per day does not prompt: dropped
FLOW_WINDOW = 28
STOPPED_DAYS = 10  # a flow component whose last value is this many days older than the newest one's leaves the sum
# (flag "stopped"): an app no longer captured there would otherwise end the whole line on its last day
KINDS = ("apps", "web", "stores", "consensus")
STATE_KEY = "altdcap:state"  # job state in kv (NEVER for the assistant)
HISTORY_KEY = "altdcap:atp_history"  # when the All the Places run history was last stored (backfill total is exact)
TABLES = ("altd_app_rank", "altd_app_stat", "altd_web_rank", "altd_store_count", "altd_atp_run")

# no curly brace in this string: the fresh-database probe of the guard tests executes it as it is
SCHEMA = """
CREATE TABLE IF NOT EXISTS altd_app_rank (
  date TEXT NOT NULL,
  store TEXT NOT NULL,
  cc TEXT NOT NULL,
  chart TEXT NOT NULL,
  genre TEXT NOT NULL,
  rank INTEGER NOT NULL,
  app_id TEXT NOT NULL,
  ingested_at TEXT NOT NULL,
  PRIMARY KEY (date, store, cc, chart, genre, rank)
);
CREATE INDEX IF NOT EXISTS ix_altd_app_rank_app ON altd_app_rank(app_id, store, cc);
CREATE TABLE IF NOT EXISTS altd_app_stat (
  date TEXT NOT NULL,
  store TEXT NOT NULL,
  app_id TEXT NOT NULL,
  cc TEXT NOT NULL,
  ratings INTEGER,
  rating REAL,
  installs INTEGER,
  min_installs INTEGER,
  reviews INTEGER,
  version TEXT,
  name TEXT,
  genre TEXT,
  ingested_at TEXT NOT NULL,
  PRIMARY KEY (date, store, app_id, cc)
);
CREATE INDEX IF NOT EXISTS ix_altd_app_stat_app ON altd_app_stat(store, app_id, cc, date);
CREATE TABLE IF NOT EXISTS altd_web_rank (
  domain TEXT NOT NULL,
  date TEXT NOT NULL,
  rank INTEGER NOT NULL,
  ingested_at TEXT NOT NULL,
  PRIMARY KEY (domain, date)
);
CREATE TABLE IF NOT EXISTS altd_store_count (
  run_id TEXT NOT NULL,
  spider TEXT NOT NULL,
  country TEXT NOT NULL,
  count INTEGER,
  errors INTEGER,
  finish_reason TEXT,
  finish_time TEXT,
  origin TEXT NOT NULL,
  ingested_at TEXT NOT NULL,
  PRIMARY KEY (run_id, spider, country)
);
CREATE INDEX IF NOT EXISTS ix_altd_store_count_spider ON altd_store_count(spider, run_id);
CREATE TABLE IF NOT EXISTS altd_atp_run (
  run_id TEXT PRIMARY KEY,
  start_time TEXT,
  end_time TEXT,
  stats_url TEXT,
  spiders INTEGER,
  total_lines INTEGER,
  ingested_at TEXT NOT NULL
);
"""
# altd_store_count.country: '' = the spider's total; origin: stats (per-spider stats file), results (_results.json),
# absent (the spider is not in that run: count NULL). altd_app_rank.genre: '' = overall chart. altd_app_stat.genre:
# the iOS primary genre id (Play: the genre label); store: ios | android.

NOTE_STORES = {"pt": "Contagem de listagens nos localizadores de lojas (All the Places), não tráfego. Spiders quebram e "
                     "mudam de escopo: saltos acima de 5 % são marcados; antes de 2025-03-22 não há divisão por país "
                     "(a contagem de um país é estimada: total do spider × participação do país nas primeiras semanas "
                     "com divisão) e a data é o fim do run.",
               "en": "Store-locator listing counts (All the Places), not traffic. Spiders break and change scope: moves "
                     "above 5% are flagged; before 2025-03-22 there is no country split (a country's count is "
                     "estimated: spider total × the country's share in the first weeks with the split) and the date is "
                     "the run's end."}
NOTE_APPS = {"pt": "Capturado diariamente desde o início da captura: avaliações não são downloads; instalações do "
                   "Google Play são um contador global não documentado.",
             "en": "Captured daily since capture started: ratings are not downloads; Google Play installs are an "
                   "undocumented global counter."}
LABEL_RATINGS = {"pt": "fluxo de avaliações iOS (por dia)", "en": "iOS rating flow (per day)"}
LABEL_INSTALLS = {"pt": "instalações Android (fluxo do contador, por dia)", "en": "Android installs (counter flow, per day)"}
LABEL_RANK = {"pt": "posição na App Store (categoria)", "en": "App Store category rank"}

_tls = threading.local()
_write = threading.Lock()
_run_lock = threading.Lock()  # one capture pass at a time
_state: dict = {"poller": False, "last_run": None, "last_error": None, "last_stats": None}
_bf_lock = threading.Lock()
_bf: dict = {"running": False, "spiders": set(), "started_at": None, "finished_at": None, "error": None,
             "requests": 0, "runs_read": 0}
_sleep = time.sleep  # patchable in tests


def _db():  # zero-argument and defined here: the schema probe calls it
    conn = store.db()
    if getattr(_tls, "conn", None) is not conn:
        conn.executescript(SCHEMA)
        _tls.conn = conn
    return conn


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _today() -> str:
    return _utcnow().date().isoformat()


def _err(e: BaseException) -> str:
    return f"{type(e).__name__}: {e}"[:240]


def _num(v) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if f == f and f not in (float("inf"), float("-inf")) else None


# ------------------------------------------------------------------ pure cleaners (tested offline)

def clean_stock(points, max_jump: float = 0.05) -> dict:
    """Store counts: a zero, or a move above max_jump (fraction of the previous accepted value) that reverses at the
    next point, is replaced by the previous value and flagged ("zero" / "spike"); a move that does not reverse (it
    holds, or moves on) is kept and flagged "level_shift" (renames and scope changes stay in, flagged). The newest
    point cannot be confirmed yet: a big move there is held at the previous value and flagged "spike" with
    "pending": True until the next run. -> {"points": same dates, cleaned values, "flags": [{"date", "type", "from",
    "to"}]}. None stays None; a zero before any valid value becomes None."""
    pts = [[str(p[0]), _num(p[1])] for p in points or []]
    out, flags, prev = [], [], None
    for i, (d, v) in enumerate(pts):
        if v is None:
            out.append([d, None])
            continue
        if v <= 0:
            flags.append({"date": d, "type": "zero", "from": prev, "to": v})
            out.append([d, prev])
            continue
        if prev is None or abs(v - prev) <= max_jump * prev:
            out.append([d, v])
            prev = v
            continue
        nxt = next((w for _, w in pts[i + 1:] if w is not None and w > 0), None)
        if nxt is None:
            flags.append({"date": d, "type": "spike", "from": prev, "to": v, "pending": True})
            out.append([d, prev])
        elif abs(nxt - prev) <= max_jump * prev:
            flags.append({"date": d, "type": "spike", "from": prev, "to": v})
            out.append([d, prev])
        else:
            flags.append({"date": d, "type": "level_shift", "from": prev, "to": v})
            out.append([d, v])
            prev = v
    return {"points": out, "flags": flags}


def counter_flows(points, max_mult: float = 5.0, window: int = FLOW_WINDOW, min_history: int = 7) -> dict:
    """Cumulative counters (installs, ratings) -> daily flows: the diff of consecutive captures spread evenly over the
    days between them (a point per day, dated by the day). A negative diff (a reset) gives None for those days and a
    "reset" flag; a flow above max_mult x the median of the trailing `window` days (needs min_history of them) is
    kept, winsorized to that bound and flagged "winsorized". -> {"points": [[date, flow]], "flags": [...]}"""
    caps: dict[str, float] = {}
    for p in points or []:
        v = _num(p[1])
        if v is not None:
            caps[str(p[0])[:10]] = v  # a repeated date keeps the last capture
    days = sorted(caps)
    out, flags = [], []
    trail: deque = deque()  # (iso day, flow) of the days before the current one
    for a, b in zip(days, days[1:]):
        da, db = date.fromisoformat(a), date.fromisoformat(b)
        n = (db - da).days
        diff = caps[b] - caps[a]
        if diff < 0:
            flags.append({"date": b, "type": "reset", "from": caps[a], "to": caps[b]})
            out.extend([[(da + timedelta(days=k)).isoformat(), None] for k in range(1, n + 1)])
            continue
        flow = diff / n
        for k in range(1, n + 1):
            day = (da + timedelta(days=k)).isoformat()
            lo = (da + timedelta(days=k - window)).isoformat()
            while trail and trail[0][0] < lo:
                trail.popleft()
            v = flow
            if len(trail) >= min_history:
                med = statistics.median(f for _, f in trail)
                if med > 0 and v > max_mult * med:
                    flags.append({"date": day, "type": "winsorized", "from": round(v, 3), "to": round(max_mult * med, 3)})
                    v = max_mult * med
            out.append([day, round(v, 3)])
            trail.append((day, v))
    return {"points": out, "flags": flags}


# ------------------------------------------------------------------ universe (altd_entities, WP5)

def _cc(x) -> str | None:
    try:
        return appstores.norm_cc(x)
    except ValueError:
        return None


def universe(mappings: list[dict]) -> dict:
    """Pure: entity mappings (altd_entities.all_mappings()) -> what to capture: {"secs", "domains", "ios": {cc:
    [ids]}, "genres": {cc: [ids]}, "android": {package: gl}, "spiders": [names]}. Brands count like their entity;
    invalid entries are skipped. Apps without "cc" are captured in their entity's home storefront (br for a BR
    entity, else us); Play's gl is the first storefront."""
    u: dict = {"secs": [], "domains": [], "ios": {}, "genres": {}, "android": {}, "spiders": []}
    for e in mappings or []:
        if not isinstance(e, dict):
            continue
        sec = e.get("sec") or e.get("id")
        if sec and str(sec) not in u["secs"]:
            u["secs"].append(str(sec))
        # the storefront altd._apps_spec reads an app without "cc" from, for the entity and its brands alike: captured
        # anywhere else, its rows are never read (a B3 app saved from the editor's blank template never got a value)
        home = ["br"] if e.get("country") == "BR" else ["us"]
        for p in [e] + [b for b in (e.get("brands") or []) if isinstance(b, dict)]:
            for d in p.get("domains") or []:
                try:
                    dom = tranco.normalize_domain(d)
                except ValueError:
                    continue
                if dom not in u["domains"]:
                    u["domains"].append(dom)
            apps = p.get("apps") if isinstance(p.get("apps"), dict) else {}
            ccs = [c for c in (_cc(x) for x in (apps.get("cc") or home)) if c] or home
            for i in apps.get("ios") or []:
                try:
                    (app_id,) = appstores.norm_ids([i])
                except ValueError:
                    continue
                for cc in ccs:
                    lst = u["ios"].setdefault(cc, [])
                    if app_id not in lst:
                        lst.append(app_id)
            if apps.get("genre") and apps.get("ios"):
                try:
                    g = appstores.norm_genre(apps["genre"])
                except ValueError:
                    g = None
                for cc in ccs:
                    lst = u["genres"].setdefault(cc, [])
                    if g and g not in lst:
                        lst.append(g)
            for pkg in apps.get("android") or []:
                try:
                    u["android"].setdefault(appstores.norm_package(pkg), ccs[0])  # gl=br for Brazil-only apps
                except ValueError:
                    continue
            for s in p.get("atp") or []:
                name = s.get("spider") if isinstance(s, dict) else s
                try:
                    sp = alltheplaces.norm_spider(name)
                except ValueError:
                    continue
                if sp not in u["spiders"]:
                    u["spiders"].append(sp)
    return u


def _mappings() -> list[dict]:
    """altd_entities.all_mappings(), imported lazily (WP5 builds it); LookupError with a clear message when absent."""
    if importlib.util.find_spec(f"{__package__}.altd_entities") is None:
        raise LookupError("ALTD: módulo altd_entities ausente — sem universo de captura / altd_entities module missing "
                          "— no capture universe")
    from . import altd_entities
    fn = getattr(altd_entities, "all_mappings", None)
    if not callable(fn):
        raise LookupError("ALTD: altd_entities.all_mappings ausente / altd_entities.all_mappings missing")
    return [m for m in (fn() or []) if isinstance(m, dict)]


# ------------------------------------------------------------------ capture: web

def _web_done_today(dom: str, today: str) -> bool:
    r = _db().execute("SELECT 1 FROM altd_web_rank WHERE domain=? AND ingested_at >= ? LIMIT 1",
                      (dom, today + "T00:00:00")).fetchone()
    return r is not None


def _capture_web(u: dict) -> dict:
    out = {"captured": 0, "rows": 0, "skipped": 0, "not_ranked": [], "failed": {}}
    today = _today()
    for dom in u["domains"]:
        if _web_done_today(dom, today):
            out["skipped"] += 1
            continue
        try:
            got = tranco.ranks(dom, force=True)
        except (SourceError, ValueError, LookupError) as e:
            out["failed"][dom] = _err(e)
            continue
        if got.get("stale"):
            out["failed"][dom] = "stale: Tranco indisponível / unavailable"
            continue
        at = now_iso()
        rows = [(dom, d, int(r), at) for d, r in got["points"]]
        with _write:
            conn = _db()
            conn.executemany("INSERT OR REPLACE INTO altd_web_rank(domain, date, rank, ingested_at) VALUES (?, ?, ?, ?)",
                             rows)
            conn.commit()
        out["captured"] += 1
        out["rows"] += len(rows)
        if not rows:
            out["not_ranked"].append(dom)
    return out


# ------------------------------------------------------------------ capture: apps

def _stat_exists(day: str, st: str, app_id: str, cc: str) -> bool:
    return _db().execute("SELECT 1 FROM altd_app_stat WHERE date=? AND store=? AND app_id=? AND cc=?",
                         (day, st, app_id, cc)).fetchone() is not None


def _chart_exists(day: str, cc: str, chart: str, genre: str) -> bool:
    return _db().execute("SELECT 1 FROM altd_app_rank WHERE date=? AND store='ios' AND cc=? AND chart=? AND genre=? "
                         "LIMIT 1", (day, cc, chart, genre)).fetchone() is not None


def _put_stats(rows: list[tuple]) -> None:
    with _write:
        conn = _db()
        conn.executemany("INSERT OR REPLACE INTO altd_app_stat(date, store, app_id, cc, ratings, rating, installs, "
                         "min_installs, reviews, version, name, genre, ingested_at) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        conn.commit()


def _chart_genres(u: dict, cc: str, today: str) -> list[str]:
    """Genres charted in a storefront: the mapped ones plus the primary genres of the apps captured there today."""
    gs = set(u["genres"].get(cc, []))
    gs |= {r[0] for r in _db().execute("SELECT DISTINCT genre FROM altd_app_stat WHERE date=? AND store='ios' AND cc=? "
                                       "AND genre IS NOT NULL", (today, cc)) if str(r[0]).isdigit()}
    return sorted(gs)


def _capture_apps(u: dict) -> dict:
    out = {"captured": 0, "lookup": 0, "charts": 0, "play": 0, "skipped": 0, "failed": {}}
    today = _today()
    for cc, ids in sorted(u["ios"].items()):  # 1. iOS counters (<= 200 ids a call, 4 s apart)
        todo = [i for i in ids if not _stat_exists(today, "ios", i, cc)]
        out["skipped"] += len(ids) - len(todo)
        if not todo:
            continue
        try:
            got = appstores.ios_lookup(todo, cc, force=True)
        except (SourceError, ValueError, LookupError) as e:
            out["failed"][f"ios:{cc}"] = _err(e)
            continue
        if got.get("stale"):
            out["failed"][f"ios:{cc}"] = "stale: iTunes lookup indisponível / unavailable"
            continue
        at = now_iso()
        rows = [(today, "ios", i, cc, a.get("ratings"), a.get("rating"), None, None, None, a.get("version"),
                 a.get("name"), a.get("genre_id"), at) for i, a in got["apps"].items()]
        _put_stats(rows)
        out["lookup"] += len(rows)
        for i in got.get("missing") or []:
            out["failed"][f"ios:{cc}:{i}"] = "fora desta loja / not in this storefront"
    for cc in sorted(u["ios"]):  # 2. iOS charts: overall + genres, top free + top grossing
        for g in [None] + _chart_genres(u, cc, today):
            for chart in appstores.CHARTS:
                if _chart_exists(today, cc, chart, g or ""):
                    out["skipped"] += 1
                    continue
                label = f"chart:{cc}:{chart}:{g or 'all'}"
                try:
                    snap = appstores.chart_snapshot(cc, chart, g, force=True)
                except (SourceError, ValueError, LookupError) as e:
                    out["failed"][label] = _err(e)
                    continue
                if snap.get("stale"):
                    out["failed"][label] = "stale: chart indisponível / unavailable"
                    continue
                at = now_iso()
                with _write:
                    conn = _db()
                    conn.executemany("INSERT OR REPLACE INTO altd_app_rank(date, store, cc, chart, genre, rank, app_id, "
                                     "ingested_at) VALUES (?, 'ios', ?, ?, ?, ?, ?, ?)",
                                     [(today, cc, chart, g or "", int(r["rank"]), str(r["id"]), at) for r in snap["rows"]])
                    conn.commit()
                out["charts"] += 1
    for pkg, gl in sorted(u["android"].items()):  # 3. Google Play counters (2 s apart)
        if _stat_exists(today, "android", pkg, gl):
            out["skipped"] += 1
            continue
        try:
            d = appstores.play_details(pkg, gl, force=True)
        except (SourceError, ValueError, LookupError) as e:
            out["failed"][f"play:{pkg}"] = _err(e)
            continue
        if d.get("stale"):
            out["failed"][f"play:{pkg}"] = "stale: Google Play indisponível / unavailable"
            continue
        _put_stats([(today, "android", pkg, gl, d.get("ratings"), d.get("score"), d.get("real_installs"),
                     d.get("min_installs"), d.get("reviews"), d.get("version"), d.get("title"), d.get("genre"),
                     now_iso())])
        out["play"] += 1
    out["captured"] = out["lookup"] + out["charts"] + out["play"]
    return out


# ------------------------------------------------------------------ capture: stores (All the Places)

def _upsert_runs(runs: list[dict]) -> None:
    at = now_iso()
    rows = [(r["run_id"], r.get("start_time"), r.get("end_time"), r.get("stats_url"), r.get("spiders"),
             r.get("total_lines"), at) for r in runs if r and r.get("run_id")]
    with _write:
        conn = _db()
        conn.executemany("INSERT INTO altd_atp_run(run_id, start_time, end_time, stats_url, spiders, total_lines, "
                         "ingested_at) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(run_id) DO UPDATE SET "
                         "start_time=coalesce(excluded.start_time, start_time), "
                         "end_time=coalesce(excluded.end_time, end_time), "
                         "stats_url=coalesce(excluded.stats_url, stats_url), spiders=coalesce(excluded.spiders, spiders), "
                         "total_lines=coalesce(excluded.total_lines, total_lines)", rows)
        conn.commit()


def _store_history() -> list[dict]:
    """The run history (history.json, cached 24 h) into altd_atp_run; marks the backfill total as exact."""
    runs = alltheplaces.runs()
    _upsert_runs(runs)
    store.kv_set(HISTORY_KEY, now_iso())
    return runs


def _done_spiders(run_id: str, names: list[str]) -> set[str]:
    if not names:
        return set()
    q = ",".join("?" * len(names))
    return {r[0] for r in _db().execute(f"SELECT DISTINCT spider FROM altd_store_count WHERE run_id=? AND spider IN ({q})",
                                        (run_id, *names))}


def _results_row(rid: str, spider: str, r: dict | None, at: str) -> tuple:
    """A spider's altd_store_count row from its _results.json entry (None: the spider is not in the run)."""
    if r is None:
        return (rid, spider, "", None, None, None, None, "absent", at)
    return (rid, spider, "", r["features"], r["errors"], None, None, "results", at)


def _read_run(run: dict, spiders: list[str], also: list[str] | tuple = ()) -> dict:
    """Read one run's counts for `spiders` and store them: per-spider stats files from 2025-03-22 on (total + one row
    per country), the run's _results.json before (total only). A spider not in the run gets an 'absent' row, so a
    resumed backfill never asks again; a failed request leaves no row (asked again next time). A _results.json lists
    every spider of its run (up to 800 KB), so the spiders of `also` without a row in that run are stored from the
    same download: the backfill of an entity opened later does not fetch those files again."""
    rid = run["run_id"]
    at = now_iso()
    rows, absent, failed, extra = [], [], {}, []
    if rid[:10] >= alltheplaces.STATS_FROM:
        for s in spiders:
            try:
                st = alltheplaces.spider_stats(rid, s)
            except LookupError:
                rows.append((rid, s, "", None, None, None, None, "absent", at))
                absent.append(s)
                continue
            except (SourceError, ValueError) as e:
                failed[s] = _err(e)
                continue
            rows.append((rid, s, "", st["count"], st["errors"], st["finish_reason"], st["finish_time"], "stats", at))
            rows.extend((rid, s, cc, n, st["errors"], st["finish_reason"], st["finish_time"], "stats", at)
                        for cc, n in st["countries"].items())
    elif spiders:
        try:
            res = alltheplaces.run_results(rid)["spiders"]
        except LookupError:
            res = {}  # the run published no stats: every spider is absent from it
        except (SourceError, ValueError) as e:
            return {"captured": 0, "absent": [], "failed": {s: _err(e) for s in spiders}}
        for s in spiders:
            rows.append(_results_row(rid, s, res.get(s), at))
            if res.get(s) is None:
                absent.append(s)
        rest = [s for s in also if s not in spiders]
        done = _done_spiders(rid, rest)
        extra = [_results_row(rid, s, res.get(s), at) for s in rest if s not in done]
    if rows or extra:
        with _write:
            conn = _db()
            conn.executemany("INSERT OR REPLACE INTO altd_store_count(run_id, spider, country, count, errors, "
                             "finish_reason, finish_time, origin, ingested_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                             rows + extra)
            conn.commit()
    return {"captured": len({r[1] for r in rows if r[7] != "absent"}), "absent": absent, "failed": failed}


def _capture_stores(u: dict) -> dict:
    names = list(u["spiders"])
    if not names:
        return {"captured": 0, "failed": {}, "note": "nenhum spider mapeado / no mapped spider"}
    out = {"captured": 0, "absent": [], "failed": {}, "runs": [], "skipped": 0}
    warnings = []
    try:
        _store_history()  # 24 h cache: a run missed while the worker was off is still listed
    except SourceError as e:
        warnings.append(f"history.json: {_err(e)}")
    try:
        latest = alltheplaces.latest_run(force=True)
        _upsert_runs([latest])
        out["latest"] = latest["run_id"] + ("" if latest.get("end_time") else " (em andamento / running)")
    except SourceError as e:
        warnings.append(f"latest.json: {_err(e)}")
    if len(warnings) == 2:
        return {"error": "; ".join(warnings)}
    if warnings:
        out["warnings"] = warnings
    for run in reversed(_history_runs()[-CATCHUP_RUNS:]):  # newest finished first
        todo = [s for s in names if s not in _done_spiders(run["run_id"], names)]
        out["skipped"] += len(names) - len(todo)
        if not todo:
            continue
        res = _read_run(run, todo)
        out["runs"].append(run["run_id"])
        out["captured"] += res["captured"]
        out["absent"] += [f"{run['run_id']}:{s}" for s in res["absent"]]
        out["failed"].update({f"{run['run_id']}:{s}": m for s, m in res["failed"].items()})
    return out


# ------------------------------------------------------------------ capture: consensus (WP2)

def _capture_consensus(u: dict) -> dict:
    if importlib.util.find_spec(f"{__package__}.altd_truth") is None:
        return {"captured": 0, "failed": {}, "skipped": "altd_truth ausente / altd_truth missing"}
    from . import altd_truth
    fn = getattr(altd_truth, "capture_consensus", None)
    if not callable(fn):
        return {"captured": 0, "failed": {}, "skipped": "altd_truth.capture_consensus ausente / missing"}
    if not u["secs"]:
        return {"captured": 0, "failed": {}, "skipped": "nenhum ativo mapeado / no mapped security"}
    res = fn(list(u["secs"]))
    return res if isinstance(res, dict) else {"result": res}


_KIND_FN = {"apps": _capture_apps, "web": _capture_web, "stores": _capture_stores, "consensus": _capture_consensus}


# ------------------------------------------------------------------ job state, pass, poller

def _load_state() -> dict:
    try:
        st = json.loads(store.kv_get(STATE_KEY) or "{}")
    except ValueError:
        st = {}
    return st if isinstance(st, dict) else {}


def _save_state(st: dict) -> None:
    store.kv_set(STATE_KEY, json.dumps(st, ensure_ascii=False))


def _ok(res: dict) -> bool:
    """A kind's pass is the day's capture unless it raised, failed without capturing anything, or (a delegated
    capture: altd_truth.capture_consensus lists every security in "captured" even when nothing was stored) answered
    "ok": False."""
    return ("error" not in res and res.get("ok") is not False
            and not (res.get("failed") and not res.get("captured")))


def _brief(res: dict) -> dict:
    """The stats kept in the job state: scalars, lists cut to 10 items, at most 10 failures."""
    out = {}
    for k, v in res.items():
        if k == "failed":
            if v:
                out["failed"] = dict(list(v.items())[:10])
                out["n_failed"] = len(v)
        elif isinstance(v, list):
            out[k] = v[:10]
        elif not isinstance(v, dict):
            out[k] = v
    return out


def _mark(kind: str, res: dict) -> None:
    st = _load_state()
    k = st.setdefault("kinds", {}).setdefault(kind, {})
    today = _today()
    if k.get("tries_date") != today:
        k["tries_date"], k["tries"] = today, 0
    k["tries"] = k.get("tries", 0) + 1
    ok = _ok(res)
    k.update(at=now_iso(), ok=ok, stats=_brief(res))
    if ok:
        k["date"] = today
    _save_state(st)


def _due(kind: str, now: datetime | None = None) -> bool:
    """One successful pass per kind and UTC day, at most MAX_TRIES_DAY tries; app counters wait for APP_HOUR_UTC
    unless the last capture is older than yesterday (catch-up)."""
    now = now or _utcnow()
    today = now.date().isoformat()
    k = (_load_state().get("kinds") or {}).get(kind) or {}
    if k.get("date") == today:
        return False
    if k.get("tries_date") == today and k.get("tries", 0) >= MAX_TRIES_DAY:
        return False
    if kind == "apps" and now.hour < APP_HOUR_UTC and k.get("date"):
        try:
            return (now.date() - date.fromisoformat(k["date"])).days > 1
        except ValueError:
            return True
    return True


def _pass(kinds: list[str]) -> dict:
    if not _run_lock.acquire(blocking=False):
        return {"ok": False, "busy": True, "error": "captura em andamento / a capture is already running", "kinds": {}}
    try:
        at = now_iso()
        try:
            u = universe(_mappings())
        except LookupError as e:
            _state.update(last_run=at, last_error=str(e))
            return {"ok": False, "error": str(e), "kinds": {}, "at": at}
        out = {}
        for k in kinds:
            try:
                res = _KIND_FN[k](u)
            except (SourceError, LookupError, ValueError) as e:  # a provider down: recorded, no traceback
                res = {"error": _err(e)}
            except Exception as e:  # noqa: BLE001 — one failing kind must not stop the others
                traceback.print_exc()
                res = {"error": _err(e)}
            out[k] = res
            _mark(k, res)
        ok = all(_ok(r) for r in out.values())
        stats = {"ok": ok, "at": at, "kinds": {k: _brief(v) for k, v in out.items()},
                 "universe": {"secs": len(u["secs"]), "domains": len(u["domains"]),
                              "ios": sum(len(v) for v in u["ios"].values()), "android": len(u["android"]),
                              "spiders": len(u["spiders"])}}
        errors = [f"{k}: {v.get('error')}" for k, v in out.items() if v.get("error")]
        _state.update(last_run=at, last_stats=stats, last_error="; ".join(errors) or None)
        return stats
    finally:
        _run_lock.release()


def _pass_in_thread(kinds: list[str]) -> None:
    try:
        _pass(kinds)
    except Exception as e:  # noqa: BLE001 — recorded in status(), never raised out of the thread
        _state["last_error"] = _err(e)
        traceback.print_exc()
    finally:
        store.close()


def capture_once(what: str = "all", wait: bool = True) -> dict:
    """Run a capture pass now: what = all | apps | web | stores | consensus. Items already captured today are skipped
    (counters change at most daily). The pass is paced (tens of seconds to minutes): wait=False runs it in a thread
    and answers at once ({"ok": True, "started": True}; follow it in status()). Fixtures mode captures nothing.
    -> {"ok", "at", "kinds": {kind: stats}, "universe"} or {"ok": False, "error"} (no universe, or a pass running)."""
    w = str(what or "all").strip().lower()
    if w not in ("all",) + KINDS:
        raise ValueError(f"what inválido: {what!r} (all, {', '.join(KINDS)}) / invalid what: {what!r}")
    kinds = list(KINDS) if w == "all" else [w]
    if config.MODE == "fixtures":
        return {"ok": True, "fixture": True, "at": None, "kinds": {k: {"skipped": "fixtures"} for k in kinds},
                "note": {"pt": "modo fixtures: nada é capturado", "en": "fixtures mode: nothing is captured"}}
    if not wait:
        if _run_lock.locked():
            return {"ok": False, "busy": True, "error": "captura em andamento / a capture is already running",
                    "kinds": {}}
        threading.Thread(target=_pass_in_thread, args=(kinds,), daemon=True, name="altd-capture-now").start()
        return {"ok": True, "started": True, "kinds": {k: {} for k in kinds}}
    return _pass(kinds)


def auto_off() -> str | None:
    """Why the poller never starts by itself in this process, else None (pattern of tsstore.auto_off)."""
    if config.MODE == "fixtures":
        return "modo fixtures / fixtures mode"
    prof = os.environ.get("PERSONALBB_PROFILE", "").strip().lower()
    if prof in ("test", "dev") and os.environ.get("PERSONALBB_TEST_ALTD_CAPTURE", "").strip() != "1":
        return (f"perfil {prof}: captura ALTD desligada (PERSONALBB_TEST_ALTD_CAPTURE=1 liga) / "
                f"{prof} profile: ALTD capture off (PERSONALBB_TEST_ALTD_CAPTURE=1 turns it on)")
    return None


def _poll_once() -> dict | None:
    due = [k for k in KINDS if _due(k)]
    return _pass(due) if due else None


def start_poller(interval: float = POLL_SECONDS) -> None:
    """Daily capture thread (idempotent). No-op in fixtures mode and under the test / dev profiles unless
    PERSONALBB_TEST_ALTD_CAPTURE=1; no I/O before the thread starts; errors land in status(), never out of the
    thread."""
    if auto_off() or _state["poller"]:
        return
    _state["poller"] = True

    def loop():
        _sleep(START_DELAY)
        while True:
            try:
                _poll_once()
            except Exception as e:  # noqa: BLE001 — a failing pass must not stop the poller
                _state["last_error"] = _err(e)
                traceback.print_exc()
            _sleep(interval)

    threading.Thread(target=loop, daemon=True, name="altd-capture").start()


# ------------------------------------------------------------------ All the Places history backfill

def _history_runs() -> list[dict]:
    """Runs of the backfill window known locally (altd_atp_run) with stats, oldest first, without a run still in
    progress (the newest one, when it has no end time yet)."""
    rows = [dict(r) for r in _db().execute(
        "SELECT run_id, start_time, end_time, stats_url FROM altd_atp_run WHERE run_id >= ? AND stats_url IS NOT NULL "
        "ORDER BY run_id", (BACKFILL_FROM,))]
    if rows and not rows[-1]["end_time"] and rows[-1]["run_id"][:10] >= (_utcnow().date() - timedelta(days=10)).isoformat():
        rows.pop()
    return rows


def _runs_done(names: list[str], run_ids: set[str]) -> dict[str, int]:
    """Runs of `run_ids` already read for each spider."""
    if not names:
        return {}
    q = ",".join("?" * len(names))
    got: dict[str, int] = {s: 0 for s in names}
    for r in _db().execute(f"SELECT DISTINCT spider, run_id FROM altd_store_count WHERE run_id >= ? AND spider IN ({q})",
                           (BACKFILL_FROM, *names)):
        if r[1] in run_ids:
            got[r[0]] += 1
    return got


def _backfill_state(names: list[str]) -> dict:
    """{"state": done | running | missing, "done": runs read for every spider, "total": runs to read, "estimated":
    total is a weekly estimate until the run history was stored once}."""
    runs = _history_runs()
    known = bool(store.kv_get(HISTORY_KEY))
    total = len(runs) if known else max(len(runs), (_utcnow().date() - date.fromisoformat(BACKFILL_FROM)).days // 7)
    done = min(_runs_done(names, {r["run_id"] for r in runs}).values(), default=0)
    with _bf_lock:
        running = _bf["running"] and set(names) <= _bf["spiders"]
    state = "running" if running else ("done" if known and done >= total else "missing")
    return {"state": state, "done": min(done, total), "total": total, "estimated": not known}


def _yield_to_user() -> None:
    """Let queued interactive downloads go first (the backfill is a long, low-priority pass)."""
    from . import admission
    waited = 0.0
    while admission.DOWNLOADS.snapshot()["waiting"] > 0 and waited < YIELD_WAIT:
        _sleep(0.5)
        waited += 0.5


def _universe_spiders() -> list[str]:
    """The capture universe's spiders (none without altd_entities): what a run's _results.json is kept for."""
    try:
        return universe(_mappings())["spiders"]
    except LookupError:
        return []


def _backfill_loop() -> None:
    try:
        while True:
            _store_history()
            with _bf_lock:
                names = sorted(_bf["spiders"])
            also = _universe_spiders()  # stored from the old runs' _results.json read for `names` anyway
            fails = 0
            for run in reversed(_history_runs()):  # newest first: the recent history matters most
                done = _done_spiders(run["run_id"], names)
                pending = [s for s in names if s not in done]
                if not pending:
                    continue
                _yield_to_user()
                res = _read_run(run, pending, also)
                with _bf_lock:
                    _bf["requests"] += len(pending) if run["run_id"][:10] >= alltheplaces.STATS_FROM else 1
                    _bf["runs_read"] += 1
                fails = fails + 1 if res["failed"] and not res["captured"] and not res["absent"] else 0
                if fails >= BACKFILL_MAX_FAILS:
                    raise SourceError(alltheplaces.SOURCE, f"{fails} falhas seguidas; retomado na próxima chamada / "
                                                           f"{fails} failures in a row; resumes on the next call")
            with _bf_lock:
                if set(names) >= _bf["spiders"]:  # no spider was added meanwhile
                    _bf.update(running=False, finished_at=now_iso())
                    return
    except Exception as e:  # noqa: BLE001 — recorded in status(), never raised out of the thread
        with _bf_lock:
            _bf.update(running=False, error=_err(e), finished_at=now_iso())
        if not isinstance(e, (SourceError, LookupError)):
            traceback.print_exc()
    finally:
        store.close()


def _spec_list(spiders) -> list[tuple[str, str]]:
    """[{"spider", "country"?}] (or plain names) -> unique [(spider, CC or '')]; ValueError when invalid."""
    out: list[tuple[str, str]] = []
    for s in spiders or []:
        name, cc = (s.get("spider"), s.get("country")) if isinstance(s, dict) else (s, None)
        sp = alltheplaces.norm_spider(name)
        c = str(cc or "").strip().upper()
        if c and (len(c) != 2 or not c.isalpha()):
            raise ValueError(f"país inválido: {cc!r} (ex.: US) / invalid country: {cc!r} (e.g. US)")
        if (sp, c) not in out:
            out.append((sp, c))
    if not out:
        raise ValueError("informe ao menos um spider / give at least one spider")
    return out


def ensure_store_backfill(spiders: list[dict]) -> dict:
    """Start the one-off All the Places history backfill for these spiders in a background thread (resumable: runs
    already read are skipped; paced by net at 1 request/s; spiders added while it runs join it). Returns at once with
    the state {"state": "done"|"running"|"missing", "done", "total", "estimated", "fixture"}."""
    names = sorted({s for s, _ in _spec_list(spiders)})
    if config.MODE == "fixtures":
        n = len(alltheplaces._fixture_runs())
        return {"state": "done", "done": n, "total": n, "estimated": False, "fixture": True}
    st = _backfill_state(names)
    if st["state"] == "done":
        return {**st, "fixture": False}
    with _bf_lock:
        _bf["spiders"].update(names)
        start = not _bf["running"]
        if start:
            _bf.update(running=True, started_at=now_iso(), finished_at=None, error=None, requests=0, runs_read=0)
    if start:  # outside the lock: the loop takes it
        threading.Thread(target=_backfill_loop, daemon=True, name="altd-atp-backfill").start()
    return {**_backfill_state(names), "fixture": False}


# ------------------------------------------------------------------ readers

def _iso_date(s) -> str | None:
    t = str(s or "")[:10]
    try:
        return date.fromisoformat(t).isoformat()
    except ValueError:
        return None


def _invalid(row: dict, tot: dict) -> list[str]:
    """Why a run's row (the spider total `tot`, or one of its countries) is not a valid count: no listing, more errors
    than MAX_ERRORS and MAX_ERROR_SHARE of the spider total, or a finish_reason other than 'finished' (unknown before
    2025-03-22). The errors are the whole spider's (its stats file has one log_count/ERROR, copied onto every country
    row), so they are weighed against the spider total: a run gets one error verdict, whatever the country."""
    cnt, err, fin = row.get("count"), tot.get("errors"), row.get("finish_reason")
    reasons = []
    if not cnt or cnt <= 0:
        reasons.append("count=0")
    if err and err > max(MAX_ERRORS, MAX_ERROR_SHARE * (tot.get("count") or 0)):
        reasons.append(f"errors={err}")
    if fin not in (None, "finished"):
        reasons.append(f"finish_reason={fin}")
    return reasons


def _country_share(by_run: dict, country: str) -> tuple[float | None, int]:
    """A country's share of its spider total: the median over the first SPLIT_SHARE_RUNS runs with a country split
    where both counts are valid -> (share, runs used); (None, 0) without such a run."""
    shares = []
    for rid in sorted(by_run):
        tot, row = by_run[rid].get(""), by_run[rid].get(country)
        if not tot or not row or _invalid(tot, tot) or _invalid(row, tot):
            continue
        shares.append(row["count"] / tot["count"])
        if len(shares) == SPLIT_SHARE_RUNS:
            break
    return (statistics.median(shares), len(shares)) if shares else (None, 0)


def _spider_items(by_run: dict, country: str, meta: dict) -> tuple[list[tuple], dict | None]:
    """[(date, run_id, count, valid, reason)] of one spider (and country), oldest first, one per date (a later run
    wins), plus, for a country with runs before 2025-03-22, {"first", "through", "share", "share_runs"}: the dates of
    those runs' points and the scale they were put on.

    Those runs have only the spider total. Spliced as it is onto the country count, a multi-country spider steps down
    at the split and, for a year, every y/y whose base falls before it compares the total with the country
    (costco_ca_gb_us in the US: -18 % instead of +1 %; a small foreign share biases it under clean_stock's 5 %
    threshold, unflagged). Leaving those runs out would drop three years the KPI backtest needs, so they are put on
    the country's scale: the total times the country's median share in the first runs with the split. The y/y across
    the split then errs only by the drift of that share, the y/y before it is the spider total's, and the points are
    flagged "no_country_split" with the share. With no valid run to measure the share, the totals stay as they are
    (one scope throughout, flagged with share None)."""
    share, share_runs = _country_share(by_run, country) if country else (None, 0)
    items: dict[str, tuple] = {}
    pre = set()
    for rid in sorted(by_run):
        rws = by_run[rid]
        tot = rws.get("")
        if tot is None or tot["origin"] == "absent":
            continue
        row, scale = tot, None
        if country:
            if tot["origin"] == "results":
                pre.add(rid)
                scale = share
            else:
                row = rws.get(country) or {**tot, "count": 0}
        m = meta.get(rid) or {}
        d = _iso_date(row.get("finish_time")) or _iso_date(m.get("end_time")) or rid[:10]
        cnt = row.get("count")
        if cnt and scale is not None:
            cnt = round(cnt * scale, 1)
        reasons = _invalid(row, tot)
        items[d] = (d, rid, cnt, not reasons, ", ".join(reasons) or None)
    out = [items[d] for d in sorted(items)]
    dates = [it[0] for it in out if it[1] in pre]
    split = {"first": dates[0], "through": dates[-1], "share": None if share is None else round(share, 4),
             "share_runs": share_runs} if dates else None
    return out, split


def _fixture_store_counts(specs: list[tuple[str, str]]) -> dict:
    runs = alltheplaces._fixture_runs()
    per, total = {}, {}
    for s, cc in specs:
        pts = [[(date.fromisoformat(r["run_id"][:10]) + timedelta(days=3)).isoformat(),
                float(alltheplaces._fixture_count(s, r["run_id"]))] for r in runs]
        cl = clean_stock(pts)
        key = f"{s}:{cc}" if cc else s
        per[key] = {"spider": s, "country": cc or None, "points": cl["points"], "flags": cl["flags"],
                    "first": pts[0][0], "last": pts[-1][0], "latest": None}
        for d, v in cl["points"]:
            total[d] = total.get(d, 0.0) + v
    pts = sorted([[d, v] for d, v in total.items()])
    return {"points": pts, "flags": [], "per_spider": per,
            "backfill": {"state": "done", "done": len(runs), "total": len(runs), "estimated": False},
            "freq": "W", "kind": "stock", "since": pts[0][0] if pts else None, "label": alltheplaces.LABEL,
            "notes": [NOTE_STORES], "source": "FIXTURE (sintético)", "url": None, "fixture": True}


def store_counts(spiders: list[dict]) -> dict:
    """Weekly store counts of the mapped spiders: {"points": [[finish_date, count]] (sum over spiders), "flags",
    "per_spider": {spider[:CC]: {"spider", "country", "points", "flags", "first", "last", "latest"}}, "backfill":
    {"state", "done", "total", "estimated"}, "freq": "W", "kind": "stock", "since", "label", "notes", "source", "url",
    "fixture"}.

    A run is valid when count > 0, errors <= max(MAX_ERRORS, MAX_ERROR_SHARE * the spider total's count) (the errors
    are the spider's, also for a country) and finish_reason == 'finished' (unknown before 2025-03-22); an invalid run
    carries the spider's last valid value (flag "stale"; "invalid" when there is none yet). For a country, the runs
    before 2025-03-22 (spider total only) are put on the country's scale by its share in the first runs with the
    split (flag "no_country_split" with the share; see _spider_items). Each spider is cleaned with clean_stock (zero /
    spike / level_shift, renames included), then the spiders are summed per run, a spider missing from a run carried
    for up to MAX_CARRY_RUNS runs (a spider with no value is left out and flagged "partial"). Reads stored rows only:
    ensure_store_backfill fills the history."""
    specs = _spec_list(spiders)
    if config.MODE == "fixtures":
        return _fixture_store_counts(specs)
    names = sorted({s for s, _ in specs})
    q = ",".join("?" * len(names))
    by_spider: dict[str, dict] = {}
    for r in _db().execute(f"SELECT run_id, spider, country, count, errors, finish_reason, finish_time, origin "
                           f"FROM altd_store_count WHERE spider IN ({q})", names):
        by_spider.setdefault(r["spider"], {}).setdefault(r["run_id"], {})[r["country"]] = dict(r)
    meta = {r["run_id"]: dict(r) for r in _db().execute(
        "SELECT run_id, start_time, end_time FROM altd_atp_run WHERE run_id IN (SELECT DISTINCT run_id FROM "
        f"altd_store_count WHERE spider IN ({q}))", names)}
    per, flags, maps, keys = {}, [], [], []
    for s, cc in specs:
        key = f"{s}:{cc}" if cc else s
        items, split = _spider_items(by_spider.get(s, {}), cc, meta)
        raw, f_spider, last_valid = [], [], None
        for d, rid, cnt, valid, reason in items:
            if valid:
                raw.append((rid, d, float(cnt)))
                last_valid = float(cnt)
            elif last_valid is not None:
                raw.append((rid, d, last_valid))
                f_spider.append({"date": d, "type": "stale", "run_id": rid, "count": cnt, "reason": reason,
                                 "carried": last_valid})
            else:
                f_spider.append({"date": d, "type": "invalid", "run_id": rid, "count": cnt, "reason": reason})
        cl = clean_stock([[d, v] for _, d, v in raw])
        pts = cl["points"]
        f_spider.extend(cl["flags"])
        if split:
            note = ("estimado: total do spider × participação do país nos primeiros runs com divisão (share) / "
                    "estimated: spider total × the country's share in the first runs with the split (share)"
                    if split["share"] is not None else
                    "total do spider (sem divisão por país) / spider total (no country split)")
            f_spider.append({"type": "no_country_split", "country": cc, **split, "note": note})
        f_spider.sort(key=lambda f: f.get("date") or f.get("through") or "")
        flags.extend({**f, "spider": key} for f in f_spider)
        last = items[-1] if items else None
        per[key] = {"spider": s, "country": cc or None, "points": pts, "flags": f_spider,
                    "first": pts[0][0] if pts else None, "last": pts[-1][0] if pts else None,
                    "latest": {"date": last[0], "run_id": last[1], "count": last[2], "valid": last[3],
                               "reason": last[4]} if last else None}
        maps.append({rid: (p[0], p[1]) for (rid, _, _), p in zip(raw, pts)})
        keys.append(key)
    total: dict[str, float] = {}
    carried: list = [None] * len(maps)
    age = [0] * len(maps)
    partial: dict[str, list] = {}
    for rid in sorted({rid for m in maps for rid in m}):
        dates = []
        for k, m in enumerate(maps):
            if rid in m:
                dates.append(m[rid][0])
                age[k] = 0
                if m[rid][1] is not None:
                    carried[k] = m[rid][1]
            else:
                age[k] += 1
                if age[k] > MAX_CARRY_RUNS:
                    carried[k] = None
        vals = [v for v in carried if v is not None]
        if not dates or not vals:
            continue
        d = max(dates)
        total[d] = sum(vals)
        for k, v in enumerate(carried):
            if v is None:
                partial.setdefault(keys[k], []).append(d)
    for key, ds in partial.items():
        flags.append({"type": "partial", "spider": key, "first": min(ds), "last": max(ds),
                      "note": "spider sem valor nessas datas: fora da soma / spider without a value: left out of the sum"})
    points = [[d, total[d]] for d in sorted(total)]
    return {"points": points, "flags": flags, "per_spider": per, "backfill": _backfill_state(names), "freq": "W",
            "kind": "stock", "since": points[0][0] if points else None, "label": alltheplaces.LABEL,
            "notes": [NOTE_STORES], "source": alltheplaces.SOURCE, "url": alltheplaces.PAGE, "fixture": False}


def web_rank(domains: list[str]) -> dict:
    """Captured Tranco ranks: {"points": [[date, rank]] of the first given domain with data, "domain", "per_domain":
    {domain: {"points", "first", "last"}}, "since", "freq": "D", "kind": "rank", "label", "notes", "source", "url",
    "fixture"}. History starts with the capture (each call brings about 30 days); no network here."""
    doms = []
    for d in domains or []:
        x = tranco.normalize_domain(d)
        if x not in doms:
            doms.append(x)
    if not doms:
        raise ValueError("informe ao menos um domínio / give at least one domain")
    if config.MODE == "fixtures":
        per = {d: tranco.synthetic(d) for d in doms}
    else:
        q = ",".join("?" * len(doms))
        per = {d: [] for d in doms}
        for r in _db().execute(f"SELECT domain, date, rank FROM altd_web_rank WHERE domain IN ({q}) ORDER BY date", doms):
            per[r["domain"]].append([r["date"], r["rank"]])
    fixture = config.MODE == "fixtures"
    primary = next((d for d in doms if per[d]), None)
    firsts = [v[0][0] for v in per.values() if v]
    return {"points": per[primary] if primary else [], "domain": primary,
            "per_domain": {d: {"points": v, "first": v[0][0] if v else None, "last": v[-1][0] if v else None}
                           for d, v in per.items()},
            "since": min(firsts) if firsts else None, "freq": "D", "kind": "rank", "label": tranco.LABEL,
            "notes": [tranco.NOTE], "source": "FIXTURE (sintético)" if fixture else tranco.SOURCE,
            "url": None if fixture else tranco.PAGE, "fixture": fixture}


def _apps_spec(apps: dict) -> dict:
    """The checked app spec: {"ios", "android", "genre", "cc", "pairs"}. "pairs" ([iOS id, storefront], as
    altd._apps_spec gives them: each part's own ids in its own storefronts) are the iOS components read; without
    them, every iOS id in every storefront of "cc" (the shape of one app mapping)."""
    if not isinstance(apps, dict):
        raise ValueError("apps: objeto {ios, android, genre, cc} / apps: an {ios, android, genre, cc} object")
    ios = appstores.norm_ids(apps["ios"]) if apps.get("ios") else []
    android = []
    for p in apps.get("android") or []:
        x = appstores.norm_package(p)
        if x not in android:
            android.append(x)
    ccs = []
    for c in apps.get("cc") or ["us"]:
        x = appstores.norm_cc(c)
        if x not in ccs:
            ccs.append(x)
    if not ios and not android:
        raise ValueError("informe ao menos um app (ios ou android) / give at least one app (ios or android)")
    ccs = ccs or ["us"]
    if apps.get("pairs") is None:
        pairs = [[i, c] for i in ios for c in ccs]
    else:
        pairs = []
        if not isinstance(apps["pairs"], (list, tuple)):
            raise ValueError("apps.pairs: lista [[id, país], ...] / apps.pairs: a [[id, country], ...] list")
        for x in apps["pairs"]:
            if not isinstance(x, (list, tuple)) or len(x) != 2:
                raise ValueError("apps.pairs: lista [[id, país], ...] / apps.pairs: a [[id, country], ...] list")
            (i,) = appstores.norm_ids([x[0]])
            pair = [i, appstores.norm_cc(x[1])]
            if pair not in pairs:
                pairs.append(pair)
    return {"ios": ios, "android": android, "genre": appstores.norm_genre(apps.get("genre")), "cc": ccs,
            "pairs": pairs}


def _sum_daily(parts: list[list]) -> list[list]:
    """Sum of daily flow series on the days where every part has a value; other days None (trimmed at both ends)."""
    if not parts:
        return []
    maps = [{d: v for d, v in p} for p in parts]
    days = sorted(set().union(*maps))
    out = []
    for d in days:
        vals = [m.get(d) for m in maps]
        out.append([d, round(sum(vals), 3) if all(v is not None for v in vals) else None])
    while out and out[0][1] is None:
        out.pop(0)
    while out and out[-1][1] is None:
        out.pop()
    return out


def _last_flow(points: list) -> str | None:
    return next((d for d, v in reversed(points) if v is not None), None)


def _flow_series(label: dict, unit: str, comps: list[tuple[str, dict]], flags: list) -> dict:
    """The sum of the components on the days all of them have a value. A component whose last value is more than
    STOPPED_DAYS older than the newest component's (an app no longer captured in that storefront, or delisted) is
    left out of the whole line and flagged "stopped": kept, it would end the sum on its last day for good."""
    lasts = {name: _last_flow(c["points"]) for name, c in comps}
    newest = max((d for d in lasts.values() if d), default=None)
    keep = []
    for name, c in comps:
        d = lasts[name]
        if len(comps) > 1 and newest and (d is None or
                                          (date.fromisoformat(newest) - date.fromisoformat(d)).days > STOPPED_DAYS):
            flags.append({"type": "stopped", "component": name, "last": d,
                          "note": "componente sem valor recente ficou de fora da soma / component without a recent "
                                  "value left out of the sum"})
            continue
        keep.append((name, c))
    pts = _sum_daily([c["points"] for _, c in keep])
    for name, c in keep:
        flags.extend({**f, "component": name} for f in c["flags"])
    return {"freq": "D", "kind": "flow", "unit": unit, "label": label, "points": pts, "flags": flags,
            "components": [n for n, _ in keep], "first": pts[0][0] if pts else None,
            "last": pts[-1][0] if pts else None, "basis": "captured"}


def _fixture_app_series(spec: dict) -> dict:
    end = date.today() - timedelta(days=1)
    days = [(end - timedelta(days=399 - i)).isoformat() for i in range(400)]
    rng = random.Random("altd_capture:apps:" + ",".join(spec["ios"] + spec["android"]))
    base_r, base_i, base_k = rng.uniform(300, 3000), rng.uniform(1000, 10000), rng.randint(5, 60)
    week = [1.0, 0.95, 0.97, 1.0, 1.08, 1.2, 1.15]
    wd = [date.fromisoformat(d).weekday() for d in days]
    rat = [[d, round(base_r * week[w] * (1 + rng.gauss(0, 0.08)), 1)] for d, w in zip(days, wd)]
    ins = [[d, round(base_i * week[w] * (1 + rng.gauss(0, 0.06)), 1)] for d, w in zip(days, wd)]
    rk = [[d, max(1, int(base_k + rng.gauss(0, 3)))] for d in days]

    def flow(pts: list, label: dict, unit: str) -> dict:
        return {"freq": "D", "kind": "flow", "unit": unit, "label": label, "points": pts, "flags": [],
                "components": [], "first": pts[0][0] if pts else None, "last": pts[-1][0] if pts else None,
                "basis": "captured"}

    ranks = rk if spec["ios"] else []
    return {"ios_ratings": flow(rat if spec["ios"] else [], LABEL_RATINGS, "ratings/day"),
            "android_installs": flow(ins if spec["android"] else [], LABEL_INSTALLS, "installs/day"),
            "ios_rank": {"freq": "D", "kind": "rank", "unit": "rank", "label": LABEL_RANK, "points": ranks, "flags": [],
                         "chart": {"cc": spec["cc"][0], "chart": "topfree", "genre": spec["genre"],
                                   "genre_label": appstores.GENRES.get(spec["genre"] or "")},
                         "first": ranks[0][0] if ranks else None, "last": ranks[-1][0] if ranks else None,
                         "basis": "captured"},
            "since": days[0], "notes": [NOTE_APPS], "source": "FIXTURE (sintético)", "fixture": True}


def app_series(apps: dict) -> dict:
    """Series derived from the captured app counters: apps = {"ios": [ids], "android": [packages], "genre": id,
    "cc": ["us"], "pairs"?: [[id, cc]]} -> {"ios_ratings": series, "android_installs": series, "ios_rank": series,
    "since": first capture date, "notes", "source", "fixture"}. Flows come from counter_flows of each app's
    cumulative counter (per storefront for iOS: the "pairs" given, else every id in every storefront of "cc";
    realInstalls is global), summed on the days every component has a value (a component that stopped long before the
    others is left out: _flow_series); an iOS app whose median rating flow is under MIN_RATING_FLOW a day (it does
    not prompt for ratings) is left out and flagged. ios_rank: the best position of the mapped apps in the top-free
    chart of the genre (given, else the apps' own primary genre, else overall) of the first storefront; None =
    outside the top 100 that day (never 0)."""
    spec = _apps_spec(apps)
    if config.MODE == "fixtures":
        return _fixture_app_series(spec)
    conn = _db()
    firsts = []
    comps, flags = [], []
    for i, cc in spec["pairs"]:
        pts = [[r["date"], r["ratings"]] for r in conn.execute(
            "SELECT date, ratings FROM altd_app_stat WHERE store='ios' AND app_id=? AND cc=? AND ratings IS NOT NULL "
            "ORDER BY date", (i, cc))]
        if pts:
            firsts.append(pts[0][0])
        if len(pts) < 2:
            continue
        cf = counter_flows(pts)
        recent = [v for _, v in cf["points"][-FLOW_WINDOW:] if v is not None]
        if len(recent) >= 7 and statistics.median(recent) < MIN_RATING_FLOW:
            flags.append({"type": "excluded", "component": f"{i}:{cc}", "median": round(statistics.median(recent), 2),
                          "note": "app não pede avaliações (fluxo mediano baixo) / app does not prompt for ratings"})
            continue
        comps.append((f"{i}:{cc}", cf))
    ios_ratings = _flow_series(LABEL_RATINGS, "ratings/day", comps, flags)
    comps = []
    for pkg in spec["android"]:
        by_day: dict[str, int] = {}
        for r in conn.execute("SELECT date, installs FROM altd_app_stat WHERE store='android' AND app_id=? "
                              "AND installs IS NOT NULL ORDER BY date, ingested_at", (pkg,)):
            by_day[r["date"]] = r["installs"]
        pts = sorted(by_day.items())
        if pts:
            firsts.append(pts[0][0])
        if len(pts) >= 2:
            comps.append((pkg, counter_flows([list(p) for p in pts])))
    android = _flow_series(LABEL_INSTALLS, "installs/day", comps, [])
    cc = spec["cc"][0]
    genre = spec["genre"]
    rank_pts = []
    if spec["ios"]:
        q = ",".join("?" * len(spec["ios"]))
        if not genre:
            r = conn.execute(f"SELECT genre FROM altd_app_stat WHERE store='ios' AND cc=? AND app_id IN ({q}) "
                             "AND genre IS NOT NULL ORDER BY date DESC LIMIT 1", (cc, *spec["ios"])).fetchone()
            genre = r[0] if r and str(r[0]).isdigit() else None
        best = {r["date"]: r["rank"] for r in conn.execute(
            f"SELECT date, MIN(rank) AS rank FROM altd_app_rank WHERE store='ios' AND cc=? AND chart='topfree' "
            f"AND genre=? AND app_id IN ({q}) GROUP BY date", (cc, genre or "", *spec["ios"]))}
        days = [r["date"] for r in conn.execute("SELECT DISTINCT date FROM altd_app_rank WHERE store='ios' AND cc=? "
                                                "AND chart='topfree' AND genre=? ORDER BY date", (cc, genre or ""))]
        rank_pts = [[d, best.get(d)] for d in days]
        if rank_pts:
            firsts.append(rank_pts[0][0])
    ios_rank = {"freq": "D", "kind": "rank", "unit": "rank", "label": LABEL_RANK, "points": rank_pts, "flags": [],
                "chart": {"cc": cc, "chart": "topfree", "genre": genre,
                          "genre_label": appstores.GENRES.get(genre) if genre else None},
                "first": rank_pts[0][0] if rank_pts else None, "last": rank_pts[-1][0] if rank_pts else None,
                "basis": "captured"}
    return {"ios_ratings": ios_ratings, "android_installs": android, "ios_rank": ios_rank,
            "since": min(firsts) if firsts else None, "notes": [NOTE_APPS],
            "source": f"{appstores.LOOKUP_SOURCE} · {appstores.SOURCE} · {appstores.PLAY_SOURCE}", "fixture": False}


def status() -> dict:
    """State of the capture (the /api/altd/capture/status answer; job state, NEVER for the assistant): poller and why
    it is off, the pass running now, the last pass, per-kind job state, the store backfill, the Google Trends gate and
    the rows kept per table."""
    conn = _db()
    rows = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}
    with _bf_lock:
        bf = {k: (sorted(v) if isinstance(v, set) else v) for k, v in _bf.items()}
    if bf["spiders"]:
        bf["progress"] = _backfill_state(bf["spiders"])
    return {"poller": _state["poller"], "auto_off": auto_off(), "running": _run_lock.locked(),
            "last_run": _state["last_run"], "last_error": _state["last_error"], "last_stats": _state["last_stats"],
            "kinds": _load_state().get("kinds") or {}, "backfill": bf, "atp_history_at": store.kv_get(HISTORY_KEY),
            "gtrends": gtrends.gate(), "rows": rows, "fixture": config.MODE == "fixtures"}
