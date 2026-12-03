"""All the Places (ALTD store footprint): weekly store-locator runs and per-spider counts, keyless (checked live
2026-12-03).

  GET https://data.alltheplaces.xyz/runs/latest.json    metadata of the latest run: run_id (its start time), end_time
                                                         (missing while it runs), stats_url, spiders, total_lines
  GET https://data.alltheplaces.xyz/runs/history.json   every run since 2017 (stats_url from 2021-11-13)
  GET https://alltheplaces-data.openaddresses.io/runs/{run_id}/stats/_results.json
        {"count", "results": [{"spider", "features", "errors", ...}]}: every spider of the run, no country split
  GET https://alltheplaces-data.openaddresses.io/runs/{run_id}/stats/{spider}.json
        the spider's Scrapy stats (from the 2025-03-22 run on): item_scraped_count, atp/country/<CC>, finish_reason,
        finish_time (the true as-of date: spiders run 0-8 days after the run starts), log_count/ERROR

Some objects come back with Content-Encoding 'aws-chunked', so every request asks for Accept-Encoding: identity.
Counts are store-locator listings ("store count"), never visits; spiders break and get renamed (starbucks ->
starbucks_us, walmart -> walmart_us): altd_capture.clean_stock flags those moves. One request per second.
"""

import json
import random
import re
from datetime import date, datetime, timedelta, timezone

from .. import config, fixtures, kvcache, net
from ..net import SourceError

SOURCE = "All the Places"
BASE = "https://data.alltheplaces.xyz"
DATA = "https://alltheplaces-data.openaddresses.io"
PAGE = "https://www.alltheplaces.xyz/"
LATEST_TTL = 6 * 3600
HISTORY_TTL = 24 * 3600
MIN_GAP = 1.0
net.MIN_INTERVAL.setdefault(SOURCE, MIN_GAP)
STATS_FROM = "2025-03-22"  # first run with per-spider stats files (country split)
HEADERS = {"Accept-Encoding": "identity", "Accept": "application/json"}
LABEL = {"pt": "contagem de lojas (listagens dos localizadores de lojas, All the Places)",
         "en": "store count (store-locator listings, All the Places)"}

_RUN = re.compile(r"^\d{4}-\d{2}-\d{2}-\d{2}-\d{2}-\d{2}$")
_SPIDER = re.compile(r"^[a-z0-9_]{2,80}$")


def norm_run(run_id) -> str:
    s = str(run_id or "").strip()
    if not _RUN.match(s):
        raise ValueError(f"run_id inválido: {run_id!r} (AAAA-MM-DD-hh-mm-ss) / invalid run_id: {run_id!r}")
    return s


def norm_spider(spider) -> str:
    s = str(spider or "").strip().lower()
    if not _SPIDER.match(s):
        raise ValueError(f"spider inválido: {spider!r} (ex.: wingstop, starbucks_us) / invalid spider: {spider!r}")
    return s


def _int(v) -> int | None:
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


# ------------------------------------------------------------------ pure parsers

def parse_run(r) -> dict | None:
    """One run's metadata (latest.json, or a history.json row) -> a flat dict, None when unusable."""
    if not isinstance(r, dict) or not _RUN.match(str(r.get("run_id") or "")):
        return None
    stats = r.get("stats_url")
    return {"run_id": r["run_id"], "start_time": r.get("start_time"), "end_time": r.get("end_time"),
            "stats_url": stats if isinstance(stats, str) and stats.startswith("https://") else None,
            "spiders": _int(r.get("spiders")), "total_lines": _int(r.get("total_lines"))}


def parse_latest(payload) -> dict:
    run = parse_run(payload)
    if run is None:
        raise SourceError(SOURCE, "latest.json sem run_id — o formato mudou / latest.json without run_id — format changed")
    return run


def parse_history(payload) -> list[dict]:
    if not isinstance(payload, list):
        raise SourceError(SOURCE, "history.json não é uma lista — o formato mudou / history.json is not a list")
    runs = [r for r in (parse_run(x) for x in payload) if r]
    return sorted(runs, key=lambda r: r["run_id"])


def parse_results(payload) -> dict[str, dict]:
    """_results.json -> {spider: {"features", "errors"}}."""
    rows = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise SourceError(SOURCE, "_results.json sem 'results' — o formato mudou / _results.json without 'results'")
    out = {}
    for r in rows:
        if isinstance(r, dict) and isinstance(r.get("spider"), str):
            out[r["spider"]] = {"features": _int(r.get("features")), "errors": _int(r.get("errors"))}
    return out


def parse_spider_stats(payload) -> dict:
    """A spider's stats JSON -> {"count", "countries": {CC: n}, "errors", "finish_reason", "finish_time",
    "start_time"}. A spider that scraped nothing has no item_scraped_count: count 0."""
    if not isinstance(payload, dict) or not ("finish_reason" in payload or "start_time" in payload):
        raise SourceError(SOURCE, "estatísticas do spider ilegíveis — o formato mudou / unreadable spider stats")
    countries = {}
    for k, v in payload.items():
        if k.startswith("atp/country/") and _int(v) is not None:
            cc = k.rsplit("/", 1)[1].strip().upper()
            if re.fullmatch(r"[A-Z]{2}", cc):
                countries[cc] = int(v)
    return {"count": _int(payload.get("item_scraped_count")) or 0, "countries": countries,
            "errors": _int(payload.get("log_count/ERROR")) or 0, "finish_reason": payload.get("finish_reason"),
            "finish_time": payload.get("finish_time"), "start_time": payload.get("start_time")}


# ------------------------------------------------------------------ fixtures

def _fixture_runs(n: int = 260) -> list[dict]:
    """Weekly fictitious runs (Saturdays 13:32 UTC), oldest first, the latest finished last Wednesday."""
    today = date.today()
    last_sat = today - timedelta(days=(today.weekday() + 2) % 7 + 7)
    out = []
    for i in range(n):
        d = last_sat - timedelta(weeks=n - 1 - i)
        rid = f"{d.isoformat()}-13-32-00"
        out.append({"run_id": rid, "start_time": f"{d.isoformat()}T13:32:00Z",
                    "end_time": f"{(d + timedelta(days=4)).isoformat()}T19:00:00Z",
                    "stats_url": f"{DATA}/runs/{rid}/stats/_results.json", "spiders": 5000, "total_lines": 40_000_000})
    return out


def _fixture_count(spider: str, run_id: str) -> int:
    rng = random.Random(f"atp:{spider}")
    base, growth = rng.uniform(800, 8000), rng.uniform(-0.0005, 0.002)
    weeks = (date.fromisoformat(run_id[:10]) - date(2021, 11, 13)).days / 7
    return int(base * (1 + growth) ** weeks)


# ------------------------------------------------------------------ public API

def latest_run(force: bool = False) -> dict:
    """The latest run's metadata plus "fetched_at", "stale", "fixture", "source" (cached LATEST_TTL)."""
    if config.MODE == "fixtures":
        return {**_fixture_runs(1)[-1], "fetched_at": None, "stale": False, "fixture": True, "source": fixtures.SOURCE}
    run, at, stale = kvcache.cached("alltheplaces:latest:v1", 0 if force else LATEST_TTL,
                                    lambda: parse_latest(net.get_json(f"{BASE}/runs/latest.json", SOURCE, timeout=30,
                                                                      headers=HEADERS)))
    return {**run, "fetched_at": at, "stale": stale, "fixture": False, "source": SOURCE}


def runs(force: bool = False) -> list[dict]:
    """Every run (history.json), oldest first, cached HISTORY_TTL: [{"run_id", "start_time", "end_time", "stats_url",
    "spiders", "total_lines"}]."""
    if config.MODE == "fixtures":
        return _fixture_runs()
    rows, _, _ = kvcache.cached("alltheplaces:history:v1", 0 if force else HISTORY_TTL,
                                lambda: parse_history(net.get_json(f"{BASE}/runs/history.json", SOURCE, timeout=60,
                                                                   headers=HEADERS)))
    return rows


def results_url(run_id: str) -> str:
    return f"{DATA}/runs/{norm_run(run_id)}/stats/_results.json"


def _stats_json(url: str, what: str):
    """GET a stats file of a finished run. LookupError (no data for that run) when S3 answers 403/404 (its answer for a
    missing object), or the complete answer is empty or not JSON: the 2021-11-13 run's _results.json is an empty 200
    (checked 2026-12-03), and a resumable backfill must record such a run and move on, not ask again forever."""
    try:
        raw = net.get_bytes(url, SOURCE, timeout=120, headers=HEADERS)
    except SourceError as e:
        if e.status in (403, 404):
            raise LookupError(f"All the Places: sem {what} / no {what}") from None
        raise
    if not raw.strip():
        raise LookupError(f"All the Places: {what} vazio / empty {what}")
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise LookupError(f"All the Places: {what} ilegível / unreadable {what}") from None


def run_results(run_id: str) -> dict:
    """A run's per-spider counts: {"run_id", "spiders": {spider: {"features", "errors"}}, "fixture"}. Not cached (up
    to 800 KB; altd_capture keeps the mapped spiders' rows). LookupError when the run has no usable stats."""
    rid = norm_run(run_id)
    if config.MODE == "fixtures":
        names = ("wingstop", "starbucks_us", "chipotle", "dominos_pizza_us", "pague_menos_br")
        return {"run_id": rid, "spiders": {s: {"features": _fixture_count(s, rid), "errors": 0} for s in names},
                "fixture": True}
    payload = _stats_json(results_url(rid), f"_results.json do run {rid} / for run {rid}")
    return {"run_id": rid, "spiders": parse_results(payload), "fixture": False}


def spider_stats(run_id: str, spider: str) -> dict:
    """One spider's stats in one run (runs from 2025-03-22 on): parse_spider_stats fields plus "run_id", "spider",
    "fixture". LookupError when the run predates the per-spider files or the spider has none in that run."""
    rid, sp = norm_run(run_id), norm_spider(spider)
    if rid[:10] < STATS_FROM:
        raise LookupError(f"All the Places: sem estatísticas por spider antes de {STATS_FROM} / no per-spider stats "
                          f"before {STATS_FROM}")
    if config.MODE == "fixtures":
        n = _fixture_count(sp, rid)
        d = date.fromisoformat(rid[:10]) + timedelta(days=3)
        return {"count": n, "countries": {"US": n}, "errors": 0, "finish_reason": "finished",
                "finish_time": f"{d.isoformat()}T08:00:00+00:00", "start_time": f"{d.isoformat()}T07:00:00+00:00",
                "run_id": rid, "spider": sp, "fixture": True}
    payload = _stats_json(f"{DATA}/runs/{rid}/stats/{sp}.json",
                          f"estatísticas de {sp} no run {rid} / stats of {sp} in run {rid}")
    return {**parse_spider_stats(payload), "run_id": rid, "spider": sp, "fixture": False}


def check(run: dict, max_age_days: int = 21) -> str:
    """Pure canary validator of latest.json: a run id, recent, with thousands of spiders."""
    if not isinstance(run, dict) or not _RUN.match(str(run.get("run_id") or "")):
        raise AssertionError("All the Places: latest.json sem run_id / without run_id")
    age = (datetime.now(timezone.utc).date() - date.fromisoformat(run["run_id"][:10])).days
    if age > max_age_days:
        raise AssertionError(f"All the Places: último run {run['run_id']} tem {age} dias / latest run is {age} days old")
    if (run.get("spiders") or 0) < 1000:
        raise AssertionError(f"All the Places: só {run.get('spiders')} spiders / only {run.get('spiders')} spiders")
    return f"run {run['run_id']}: {run['spiders']} spiders" + ("" if run.get("end_time") else " (em andamento / running)")


def test() -> str:
    """Live canary: latest.json answers a recent run."""
    return check(latest_run(force=True))
