"""NTRD — news trends: securities ranked by one measure over a trend period, next to their price change, their volume
against the usual volume at this time of day and the notable headline of the period.

Measures (measure=)
  read    Reader activity: Wikipedia daily human pageviews of the company's explicitly mapped article
          (sources/wikimedia.py). Daily data with about a day of lag, so periods under one day show the last full UTC
          day (the answer says so): value = last day / mean of the 28 days before − 1 (z in the tooltip); 1W = mean of the
          last 7 days / mean of the days before − 1.
  nsent   News sentiment: every story of the period (newspages.stories: the NEWS Brazil feed and the enabled
          international / research feeds, one row per story) scored by PHEME's lexicon (sentiment.score_item: headline
          and lead, pt + en, in (−1, 1)). Value = mean score of the scored stories of the ticker; stories with no
          lexicon hit count in n but not in the mean; no scored story = n/a.
  ssent   Social sentiment: (bull − bear) / (bull + bear) over the StockTwits messages of the period that carry the
          author's own label (socialfeed.py); n/a under 5 labelled messages or when the archive does not cover the
          whole period.
  nvol    News volume: distinct stories of the period (news_item + bi_item, clusters merged with identical
          normalised headlines; a story counts at its first item). Baseline as NSIG (newssignals.acceleration): the same
          clock slot on each of the previous 28 days (1W: the 7 previous weeks), windows with low feed coverage
          dropped; z = (R − μ) / max(σ, √μ, 1), ratio = (R + 1)/(μ + 1); short history = n/a, never zero.
  svol    Social volume: StockTwits messages of the period (the archive's covered windows only).
  svel    Social velocity: messages of the period against the same clock slot on earlier days, value = ratio − 1;
          for 1D, while that history is short, ApeWisdom's mentions / mentions 24 h ago − 1.

Sides (side=): pos = highest value first, neg = lowest first; for the volumes neg = the largest drop against the
baseline (z ascending). Ties by n. The feed ranking leaves out rows without a value; a list (tickers=, the UI's @W)
keeps every listed name, n/a with the reason.

Market columns (one TradingView scanner POST for the rows shown, cached PX_TTL; unofficial, ~15 min delayed)
  Δ Price  1H = change of the last 60-minute bar, 4H = of the last 240-minute bar, 8H = from 1-hour bars (last close
           against the close at or before now − 8 h; intraday.fetch, the first PX8_ROWS rows), 1D = the day's change,
           1W = the week's performance. Each cell says its basis.
  Δ AVAT   relative_volume_intraday|5 − 1: today's volume so far against the average volume up to this time of day
           (the full day's value outside the session). The same for every period.

News summary: the ticker's story of the period with the highest TOP rank score (newspages.rank); for the sentiment
tabs the story whose score points most in the side's direction, so the headline explains the number.
"""

import math
import re
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone

from . import config
from .net import SourceError, now_iso

PERIODS = {"1h": 1, "4h": 4, "8h": 8, "1d": 24, "1w": 168}
MEASURES = ("read", "nsent", "ssent", "nvol", "svol", "svel")
SIDES = ("neg", "pos")
KIND = {"read": "pct", "nsent": "score", "ssent": "score", "nvol": "count", "svol": "count", "svel": "pct"}
LIMIT, LIMIT_MIN, LIMIT_MAX = 50, 10, 100
LIST_MAX = 200
CACHE_TTL = 40
PX_TTL = 120
PX8_TTL = 600
PX8_ROWS = 25
PX8_DEADLINE = 12.0
NEWS_BASE_DAYS = 28
WEEK_BASE_DAYS = 49
WEEK_MIN_BASE = 5
ITEMS_TTL = 120
READER_TTL = 6 * 3600
READER_CAP = 80
READER_DAYS = 60
SCORE_CACHE_MAX = 60_000
B3_RX = re.compile(r"^[A-Z]{4}\d{1,2}$")
US_PLAIN_RX = re.compile(r"^[A-Z][A-Z.\-]{0,5}$")
SCAN_COLS = ["description", "close", "change", "change|60", "change|240", "Perf.W", "relative_volume_intraday|5", "update_mode", "currency"]
BASIS = {"1h": "60m", "4h": "240m", "8h": "8h", "1d": "day", "1w": "week"}

_mem: dict = {}
_mem_lock = threading.Lock()
_scores: dict = {}
_px: dict[str, tuple[float, dict]] = {}
_px8: dict[str, tuple[float, float | None, str | None]] = {}
_px8_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="ntrd-px8")  # no `with`: leaving it would wait for all
_px8_pending: set[str] = set()
_px8_lock = threading.Lock()
_inflight: dict = {}  # h_ntrd single-flight: cache key -> threading.Event of the compute in progress
_items: dict = {}
_reader: dict[str, tuple[float, dict]] = {}
_warm = {"on": False, "done": 0, "total": 0}
_warm_lock = threading.Lock()


# ------------------------------------------------------------------ small pure helpers

def period_hours(p: str | None) -> int:
    k = (p or "8h").strip().lower()
    if k not in PERIODS:
        raise ValueError(f"período inválido: {p} (use {', '.join(PERIODS)}) / invalid period: {p} (use {', '.join(PERIODS)})")
    return PERIODS[k]


def check_choice(name: str, v: str | None, allowed: tuple, dflt: str) -> str:
    x = (v or dflt).strip().lower()
    if x not in allowed:
        raise ValueError(f"{name} inválido: {v} (use {', '.join(allowed)}) / invalid {name}: {v} (use {', '.join(allowed)})")
    return x


def code_of(ticker: str) -> str:
    from .newssignals import code_of as c
    return c(ticker)


def norm_id(t: str) -> str:
    """A typed or tagged ticker as a PersonalBB id: B3 classes and suffixed ids as they are; a plain US symbol gets .US."""
    s = (t or "").strip().upper()
    if B3_RX.match(s) or ("." in s[1:] and s.rsplit(".", 1)[1] in ("US", "YF", "CRYPTO", "IDX", "FX", "CMD", "PERP", "CIX")):
        return s
    return f"{s}.US" if US_PLAIN_RX.match(s) else s


def representative(tickers) -> str:
    from .newssignals import representative as r
    return r(tickers)


def avat(rv) -> float | None:
    """Relative volume at this time of day (1.89 = 89 % above the usual volume by now) as a change: rv − 1."""
    if rv is None or isinstance(rv, bool) or not isinstance(rv, (int, float)) or not math.isfinite(rv):
        return None
    return rv - 1


def _pct(x) -> float | None:
    return x / 100 if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) else None


def change_8h(bars: list[dict], now: float, step: float = 3600) -> float | None:
    """Last close against the close of the last bar that ended at or before now − 8 h (overnight and weekend gaps
    included: that is the move over those 8 hours). None without such a bar. Pure."""
    bs = sorted((b for b in bars or [] if b.get("close") and b.get("time") is not None and b["time"] <= now), key=lambda b: b["time"])
    if not bs:
        return None
    ref = [b for b in bs if b["time"] + step <= now - 8 * 3600]
    if not ref or not ref[-1]["close"]:
        return None
    return bs[-1]["close"] / ref[-1]["close"] - 1


def idle_8h(bars: list[dict], now: float, step: float = 3600) -> bool:
    """True when no bar ended inside the last 8 hours (the market was closed): the 8H change is then a real 0, but the
    cell says why. Pure."""
    ts = [b["time"] for b in bars or [] if b.get("close") and b.get("time") is not None and b["time"] <= now]
    return bool(ts) and max(ts) + step <= now - 8 * 3600


def px_change(period: str, scan: dict | None, bars: list[dict] | None = None, now: float | None = None) -> dict:
    """{chg, basis, delayed}: the Δ Price of a row for a period (see the module docstring). Pure."""
    scan = scan or {}
    basis = BASIS[period]
    delayed = scan.get("update_mode")
    if period == "8h":
        chg = change_8h(bars or [], now or time.time()) if bars is not None else None
    else:
        col = {"1h": "change|60", "4h": "change|240", "1d": "change", "1w": "Perf.W"}[period]
        chg = _pct(scan.get(col))
    return {"chg": chg, "basis": basis, "delayed": delayed if isinstance(delayed, str) else None}


def order(rows: list[dict], side: str, measure: str) -> list[dict]:
    """Rows by value (pos: descending, neg: ascending); volumes on neg by z ascending; rows without the sort key last;
    ties by n (more first), then ticker. Pure."""
    by_z = side == "neg" and measure in ("nvol", "svol")

    def key(r):
        v = r.get("z") if by_z else r.get("value")
        if v is None:
            return (1, 0.0, -(r.get("n") or 0), r["ticker"])
        return (0, (v if side == "neg" else -v), -(r.get("n") or 0), r["ticker"])
    return sorted(rows, key=key)


def one_sided(rows: list[dict], side: str, measure: str) -> list[dict]:
    """The feed ranking keeps only its own end: Most Positive the values above zero, Most Negative those below (volumes on
    neg: z below zero; Most Active keeps every count). A watch list keeps every name instead. Pure."""
    if side == "pos" and KIND[measure] == "count":
        return rows
    key = "z" if side == "neg" and measure in ("nvol", "svol") else "value"
    return [r for r in rows if r.get(key) is not None and (r[key] > 0 if side == "pos" else r[key] < 0)]


def bar_scale(rows: list[dict]) -> float | None:
    """The largest |value| on screen (the bar cells are scaled to it)."""
    xs = [abs(r["value"]) for r in rows if r.get("value") is not None]
    return max(xs) if xs and max(xs) > 0 else None


# ------------------------------------------------------------------ news: stories, counts, sentiment (pure parts)

def story_groups(items: list[dict]) -> list[dict]:
    """Items ({key, cluster, at, tickers, title}) of both stores as stories: one per cluster, clusters merged when they
    carry an identical normalised headline (≥ 12 characters). {first, codes, tickers, n_items}. Pure."""
    from .newssignals import norm_title
    parent: dict[str, str] = {}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    by_title: dict[str, str] = {}
    for it in items:
        c = it["cluster"]
        parent.setdefault(c, c)
        nt = norm_title(it.get("title") or "")
        if len(nt) < 12:
            continue
        if nt in by_title:
            a, b = find(c), find(by_title[nt])
            if a != b:
                parent[a] = b
        else:
            by_title[nt] = c
    groups: dict[str, dict] = {}
    for it in items:
        g = groups.setdefault(find(it["cluster"]), {"first": it["at"], "tickers": set(), "n_items": 0})
        g["first"] = min(g["first"], it["at"])
        g["tickers"].update(t.upper() for t in it["tickers"] if t)
        g["n_items"] += 1
    out = []
    for g in groups.values():
        out.append({"first": g["first"], "tickers": sorted(g["tickers"]), "codes": sorted({code_of(t) for t in g["tickers"]}),
                    "n_items": g["n_items"]})
    out.sort(key=lambda g: g["first"])
    return out


def story_counts(groups: list[dict]) -> tuple[dict[str, list[float]], dict[str, set]]:
    """({code: sorted first times}, {code: tickers seen}). Pure."""
    times: dict[str, list[float]] = defaultdict(list)
    names: dict[str, set] = defaultdict(set)
    for g in groups:
        for c in g["codes"]:
            times[c].append(g["first"])
        for t in g["tickers"]:
            names[code_of(t)].add(t)
    for ts in times.values():
        ts.sort()
    return times, names


def sentiment_by_ticker(stories: list[dict], scorer) -> dict[str, dict]:
    """{code: {value, n, n_scored, best_pos, best_neg, tickers}}: value = mean of the scored stories (scorer → float, or
    None for a story with no lexicon hit), None when none was scored. best_* = (score, story). Pure."""
    acc: dict[str, dict] = {}
    for s in stories:
        codes = {code_of(t) for t in s.get("tickers") or [] if t}
        if not codes:
            continue
        sc = scorer(s)
        for c in codes:
            a = acc.setdefault(c, {"sum": 0.0, "n": 0, "n_scored": 0, "best_pos": None, "best_neg": None, "tickers": set()})
            a["n"] += 1
            a["tickers"].update(t.upper() for t in s["tickers"] if code_of(t) == c)
            if sc is None:
                continue
            a["n_scored"] += 1
            a["sum"] += sc
            if sc > 0 and (a["best_pos"] is None or sc > a["best_pos"][0]):
                a["best_pos"] = (sc, s)
            if sc < 0 and (a["best_neg"] is None or sc < a["best_neg"][0]):
                a["best_neg"] = (sc, s)
    return {c: {"value": a["sum"] / a["n_scored"] if a["n_scored"] else None, "n": a["n"], "n_scored": a["n_scored"],
                "best_pos": a["best_pos"], "best_neg": a["best_neg"], "tickers": sorted(a["tickers"])} for c, a in acc.items()}


def pick_headline(stories: list[dict], side: str | None = None, sent: dict | None = None) -> dict | None:
    """The row's headline: for a sentiment row the story whose score points most in the side's direction; otherwise the
    story with the highest TOP rank score (then the newest). None when there is none. Pure."""
    if sent is not None and side in SIDES:
        best = sent.get("best_pos" if side == "pos" else "best_neg")
        if best:
            return best[1]
    if not stories:
        return None
    return max(stories, key=lambda s: (((s.get("rank") or {}).get("score")) or 0.0, s.get("latest") or s.get("published_at") or ""))


def score_story(s: dict) -> float | None:
    """PHEME's lexicon score of a story's headline and lead, cached by (key, LEX_VERSION); None with no lexicon hit."""
    from . import sentiment
    k = (s.get("key"), sentiment.LEX_VERSION, s.get("title"))
    if k in _scores:
        return _scores[k]
    r = sentiment.score_item(s.get("title") or "", s.get("summary"))
    v = r["score"] if r["hits"] else None
    if len(_scores) > SCORE_CACHE_MAX:
        _scores.clear()
    _scores[k] = v
    return v


# ------------------------------------------------------------------ news: data

def _epoch(iso: str | None) -> float | None:
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()


def load_items(since: float) -> list[dict]:
    """Light rows of both stores since `since`: on-topic Brazil feed items of enabled sources, and news items of the
    enabled international / research feeds (as TOP: no opinion, research papers, speeches or podcasts). Ascending."""
    import json
    from . import ai_exposure, bi_feed, newsfeed, newspages, store
    newsfeed._db()
    bi_feed._db()
    free = ai_exposure.history_free()
    st = {} if free else newsfeed._state()
    nf_on = {s[0] for s in newsfeed.SOURCES if free or st.get(s[0], {}).get("enabled", 1)}
    bst = None if free else bi_feed.state()
    bi_on = ({f["id"] for f in bi_feed.enabled_feeds(bst)} | {f["id"] for f in newspages.world_enabled(bst)}) - newspages.DUPLICATED
    slack = datetime.fromtimestamp(since - 86400, timezone.utc).isoformat()
    out = []
    for r in store.rows("SELECT key, source, title, published_at, collected_at, tickers, cluster_key FROM news_item "
                        "WHERE off_topic IS NULL AND coalesce(published_at, collected_at) >= ?", (slack,)):
        at = _epoch(r["published_at"]) or _epoch(r["collected_at"])
        if r["source"] not in nf_on or at is None or at < since:
            continue
        out.append({"key": r["key"], "cluster": r["cluster_key"] or r["key"], "at": at, "title": r["title"],
                    "tickers": json.loads(r["tickers"] or "[]")})
    for r in store.rows("SELECT key, feed, kind, title, published_at, collected_at, tickers, cluster_key FROM bi_item "
                        "WHERE future = 0 AND coalesce(published_at, collected_at) >= ?", (slack,)):
        if r["feed"] not in bi_on or r["kind"] in ("paper", "analysis", "speech", "opinion", "podcast"):
            continue
        at = _epoch(r["published_at"]) or _epoch(r["collected_at"])
        if at is None or at < since:
            continue
        out.append({"key": r["key"], "cluster": "bi:" + (r["cluster_key"] or r["key"]), "at": at, "title": r["title"],
                    "tickers": json.loads(r["tickers"] or "[]")})
    out.sort(key=lambda x: x["at"])
    return out


def _cached_items(base_days: int, hours: int) -> list[dict]:
    from . import ai_exposure, bi_feed
    key = (base_days, hours, ai_exposure.history_free(), bi_feed._version)
    hit = _items.get(key)
    if hit and time.time() - hit[0] < ITEMS_TTL:
        return hit[1]
    items = load_items(time.time() - base_days * 86400 - hours * 3600 - 3600)
    if len(_items) > 6:
        _items.clear()
    _items[key] = (time.time(), items)
    return items


def period_stories(hours: int) -> list[dict]:
    from . import newspages
    return newspages.stories(max(1, hours))


def stories_by_code(stories: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = defaultdict(list)
    for s in stories:
        for c in {code_of(t) for t in s.get("tickers") or [] if t}:
            out[c].append(s)
    return out


# ------------------------------------------------------------------ market columns

def parse_scan(rows: list[dict], ask: dict[str, list[str]]) -> dict[str, dict]:
    """Scanner rows by PersonalBB id: the first exchange that answered; null columns stay null. Pure."""
    by = {r["symbol"]: r for r in rows}
    out = {}
    for i, syms in ask.items():
        r = next((by[s] for s in syms if s in by), None)
        if r is not None:
            out[i] = {c: r.get(c) for c in SCAN_COLS}
    return out


def scan(ids: list[str], post=None) -> dict[str, dict]:
    """One scanner POST for the ids not cached (PX_TTL): {id: {column: value}}. Unmapped ids are absent."""
    from . import wsboards
    from .sources import tradingview_scanner as tvs
    now = time.time()
    out = {i: h[1] for i in ids if (h := _px.get(i)) and now - h[0] < PX_TTL}
    ask = {i: syms for i in ids if i not in out and (syms := wsboards.tv_symbols(i))}
    if ask:
        want = list(dict.fromkeys(s for syms in ask.values() for s in syms))
        b = tvs.body(SCAN_COLS, [], None, True, len(want) + 10, "global", False, {"tickers": want})
        del b["markets"]
        if post is None:
            from .net import post_json
            post = lambda body: post_json(tvs.API.format(market="global"), body, tvs.SOURCE, timeout=30, headers=tvs.HEADERS, idempotent=True)  # noqa: E731
        _, rows = tvs.parse(post(b), SCAN_COLS)
        got = parse_scan(rows, ask)
        if len(_px) > 4000:
            _px.clear()
        for i in ask:
            _px[i] = (now, got.get(i) or {})
            out[i] = _px[i][1]
    return out


def px8(ids: list[str], fetch=None, deadline: float | None = None) -> dict[str, tuple]:
    """8-hour change from 1-hour bars, cached PX8_TTL per id: {id: (chg, error, idle)} (idle: see idle_8h). Waits at most
    `deadline` (PX8_DEADLINE) seconds: the fetches still running finish in the background (one per id at a time) and the
    rows say 'loading' until the next refresh picks them up."""
    if fetch is None:
        from . import intraday
        fetch = lambda i: intraday.fetch(i, "1h", "5d")["bars"]  # noqa: E731
    now = time.time()
    out = {}
    todo = []
    for i in ids:
        h = _px8.get(i)
        if h and now - h[0] < PX8_TTL:
            out[i] = (h[1], h[2], h[3])
        else:
            todo.append(i)

    def one(i):
        try:
            bars, t = fetch(i), time.time()
            return i, change_8h(bars, t), None, idle_8h(bars, t)
        except Exception as e:  # noqa: BLE001 — one security without bars never fails the screen
            return i, None, str(e)[:160], False
    if todo:
        def done(f, i):
            _, chg, err, idle = f.result()  # one() never raises
            _px8[i] = (time.time(), chg, err, idle)
            with _px8_lock:
                _px8_pending.discard(i)
        futs = []
        for i in todo:
            with _px8_lock:
                if i in _px8_pending:
                    continue  # already being fetched for an earlier request
                _px8_pending.add(i)
            f = _px8_pool.submit(one, i)
            f.add_done_callback(lambda f, i=i: done(f, i))
            futs.append(f)
        if futs:
            wait(futs, timeout=PX8_DEADLINE if deadline is None else deadline)
        for i in todo:
            h = _px8.get(i)
            with _px8_lock:
                pending = i in _px8_pending
            out[i] = (h[1], h[2], h[3]) if h and not pending else (None, "carregando / loading", False)
    return out


def enrich_market(rows: list[dict], period: str, scan_fn=None, px8_fn=None) -> str | None:
    """Name, Δ Price and Δ AVAT of the rows (in place). Returns the error of the scanner call, if any."""
    ids = [r["ticker"] for r in rows]
    err = None
    try:
        sc = (scan_fn or scan)(ids)
    except Exception as e:  # noqa: BLE001 — prices are a column, not the screen
        sc, err = {}, str(e)[:200]
    p8 = {}
    if period == "8h":
        p8 = (px8_fn or px8)(ids[:PX8_ROWS])
    for r in rows:
        s = sc.get(r["ticker"])
        if s and s.get("description") and not r.get("name"):
            r["name"] = s["description"]
        if period == "8h":
            got = p8.get(r["ticker"], (None, "fora das primeiras linhas / beyond the first rows"))
            r["px"] = {"chg": got[0], "basis": "8h", "delayed": None, "error": got[1]}
            if len(got) > 2 and got[2]:
                r["px"]["idle"] = True
        else:
            r["px"] = {**px_change(period, s), "error": None if s else (err or "sem cotação / no quote")}
        r["avat"] = avat((s or {}).get("relative_volume_intraday|5"))
        r["currency"] = (s or {}).get("currency")
    return err


# ------------------------------------------------------------------ reader activity (Wikimedia, daily)

_universe_memo: dict = {}


def reader_universe(news_tickers: list[str]) -> list[str]:
    """DEFAULT_BASKET, the curated B3 classes and US names, then tickers in the news that map to an article; one ticker
    per article, at most READER_CAP (kept an hour in memory per set of news tickers)."""
    key = tuple(sorted({t.upper() for t in news_tickers}))
    hit = _universe_memo.get(key)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    out = _reader_universe(news_tickers)
    _universe_memo.clear()
    _universe_memo[key] = (time.time(), out)
    return out


def _reader_universe(news_tickers: list[str]) -> list[str]:
    from .sources import wikimedia
    cur = wikimedia.CURATED_EN
    roots = {k[:4] for k in cur if B3_RX.match(k)}
    cands = list(wikimedia.DEFAULT_BASKET)
    cands += [k for k in cur if B3_RX.match(k)]
    cands += [f"{k}.US" for k in cur if not any(ch.isdigit() for ch in k) and k not in roots and k not in ("BTC", "ETH", "SOL")
              and "-" not in k]
    cands += [t.upper() for t in news_tickers]
    out, seen_art = [], set()
    for t in cands:
        try:
            art, _ = wikimedia.resolve_article(t, allow_sp500_fetch=t.endswith(".US"))
        except LookupError:
            continue
        if art in seen_art or t in out:
            continue
        seen_art.add(art)
        out.append(t)
        if len(out) >= READER_CAP:
            break
    return out


def _reader_one(t: str) -> dict:
    from .sources import wikimedia
    try:
        art, _ = wikimedia.resolve_article(t)
        d = wikimedia.pageviews(art, days=READER_DAYS)
        st = wikimedia.compute_attention([{"date": r["date"], "views": r["views"]} for r in d["rows"]], daily=True)
        return {"article": art, "url": d["article_url"], **{k: st.get(k) for k in ("last_views", "last_date", "avg_7d", "avg_base", "z_7d",
                                                                                   "ratio_7d", "avg_base_1d", "z_1d", "ratio_1d")},
                "series": [[r["date"], r["views"]] for r in d["rows"][-30:]], "error": None}
    except (LookupError, SourceError, ValueError) as e:
        return {"article": None, "error": str(e)[:200]}


def warm_reader(tickers: list[str]) -> None:
    """Fill the reader cache for the tickers missing or older than READER_TTL, in a background thread (idempotent)."""
    now = time.time()
    todo = [t for t in tickers if not (h := _reader.get(t)) or now - h[0] > READER_TTL]
    if not todo or config.MODE == "fixtures":
        return
    with _warm_lock:
        if _warm["on"]:
            return
        _warm.update(on=True, done=0, total=len(todo))

    def run():
        from . import store
        try:
            for t in todo:
                _reader[t] = (time.time(), _reader_one(t))
                _warm["done"] += 1
        finally:
            _warm["on"] = False
            store.close()
    threading.Thread(target=run, daemon=True, name="ntrd-reader").start()


def reader_row(d: dict, hours: int) -> dict:
    """Value of the reader measure for a period (pure): under 1D and 1D the last day against its base; 1W the 7-day mean."""
    if d.get("error") or not d.get("article"):
        return {"value": None, "z": None, "ratio": None, "base_mean": None, "n": None, "status": "unmapped",
                "reason": {"pt": "sem artigo mapeado na Wikipédia", "en": "no mapped Wikipedia article"}}
    if hours >= 168:
        z, ratio, base, n = d.get("z_7d"), d.get("ratio_7d"), d.get("avg_base"), d.get("avg_7d")
    else:
        z, ratio, base, n = d.get("z_1d"), d.get("ratio_1d"), d.get("avg_base_1d"), d.get("last_views")
    if ratio is None:
        return {"value": None, "z": z, "ratio": None, "base_mean": base, "n": n, "status": "insufficient_history",
                "reason": {"pt": "histórico de visualizações curto", "en": "short pageview history"}}
    return {"value": ratio - 1, "z": z, "ratio": ratio, "base_mean": base, "n": n, "status": "ok", "reason": None,
            "last_date": d.get("last_date"), "article": d.get("article")}


# ------------------------------------------------------------------ social (socialfeed.py)

def social_symbol(ticker: str) -> tuple[str | None, str | None]:
    """(stream symbol, via) of a row id: AAPL.US → AAPL; a B3 class → its ADR (the class it represents first), via = ADR."""
    from . import relsec
    t = (ticker or "").upper()
    if t.endswith(".US"):
        return t[:-3].replace("-", "."), None
    if B3_RX.match(t):
        adrs = relsec.ADRS.get(code_of(t)) or []
        pick = next((a for a, cls, _ in adrs if cls == t), adrs[0][0] if adrs else None)
        return (pick.replace("-", "."), pick.replace("-", ".")) if pick else (None, None)  # StockTwits writes PBR.A
    return None, None


def social_rows(measure: str, hours: int, now: float, tickers: list[str] | None, fixtures: bool = False) -> tuple[list[dict], dict]:
    from . import socialfeed as sf
    polled = set(sf.polled_symbols())
    ape = sf.latest_mentions()
    # forum mentions (ApeWisdom) stand in for social volume over 1D / 1W where StockTwits has no coverage
    forum = measure == "svol" and hours in (24, 168)
    ape_ok = forum or (measure == "svel" and hours == 24)
    if tickers:
        pairs = [(t, *social_symbol(t)) for t in tickers]
    else:
        syms = sorted(polled | (set(ape) if ape_ok else set()))
        # the stream writes a class with a dot (BRK.B); the PersonalBB id uses a dash (BRK-B.US), as social_symbol undoes
        pairs = [(f"{s.replace('.', '-')}.US", s, None) for s in syms]
    want = [s for _, s, _ in pairs if s]
    week = hours >= 168
    base_days = sf.BASE_DAYS_WEEK if week else sf.BASE_DAYS
    since = now - (hours * 3600 if measure == "ssent" else base_days * 86400 + hours * 3600) - 3600
    msgs = sf.messages(want, since)
    spans = sf.all_spans()
    hist = sf.mention_history([s for s in want if s in ape], now - 8 * 86400) if forum and week else {}
    n_forum = 0
    rows = []
    for ticker, sym, via in pairs:
        r = {"ticker": ticker, "code": code_of(ticker), "via": via, "n": None, "value": None, "z": None, "ratio": None,
             "base_mean": None, "status": "ok", "reason": None, "extra": {}}
        if not sym:
            r.update(status="no_social", reason={"pt": "sem fonte social (só ações dos EUA e ADRs)", "en": "no social source (US shares and ADRs only)"})
            rows.append(r)
            continue
        m = ape.get(sym)
        if m:
            r["extra"]["ape"] = {"mentions": m["mentions"], "mentions_24h": m["mentions_24h"], "rank": m["rank"]}
        if sym not in polled and not (ape_ok and m):
            r.update(status="not_polled", reason={"pt": "fora do universo social público (listas pessoais nunca são enviadas à fonte)",
                                                   "en": "outside the public social universe (personal lists are never sent to the source)"})
            rows.append(r)
            continue
        ms = msgs.get(sym, [])
        sp = spans.get(sym, [])
        if measure == "ssent":
            if not sf.covered(sp, now - hours * 3600, now):
                r.update(status="not_covered", reason={"pt": "o arquivo social não cobre o período inteiro", "en": "the social archive does not cover the whole period"})
            else:
                s = sf.social_sentiment([lab for at, lab in ms if now - hours * 3600 < at <= now])
                r.update(value=s["value"], n=s["n"], status=s["status"], reason=s["reason"])
                r["extra"].update(bull=s["bull"], bear=s["bear"], msgs=s["msgs"])
        else:
            ws = sf.window_stats([at for at, _ in ms], sp, now, hours)
            r.update(z=ws["z"], ratio=ws["ratio"], base_mean=ws["mean"], n=ws["recent"], status=ws["status"], reason=ws["reason"])
            if ws.get("gap"):
                r["extra"]["gap_min"] = round(ws["gap"] / 60)  # counted up to the archive's end, this many minutes ago
            if measure == "svol":
                r["value"] = ws["recent"]
                if ws["recent"] is None and forum and m:
                    fv = sf.ape_volume(hist.get(sym) or [m], now, 7 if week else 1)
                    if fv["value"] is not None:
                        b = fv["base"]
                        r.update(value=fv["value"], n=fv["value"], base_mean=b, status="ok", reason=None,
                                 z=(fv["value"] - b) / max(math.sqrt(b), 1.0) if b is not None else None,
                                 ratio=(fv["value"] + 1) / (b + 1) if b is not None else None)
                        r["extra"]["basis"] = "apewisdom_mentions"
                        n_forum += 1
                    else:
                        r.update(status="forum_short", reason={
                            "pt": f"StockTwits sem cobertura; menções em fóruns (ApeWisdom) só para {fv['days_found']} de 7 dias",
                            "en": f"no StockTwits coverage; forum mentions (ApeWisdom) for only {fv['days_found']} of 7 days"})
            elif ws["ratio"] is not None:
                r["value"] = ws["ratio"] - 1
                r["extra"]["basis"] = "stocktwits"
            elif hours == 24 and m:
                a = sf.ape_velocity_row(m)
                if a["status"] == "ok":
                    r.update(value=a["value"], status="ok", reason=None, n=m["mentions"])
                    r["extra"]["basis"] = "apewisdom_24h"
                elif a["status"] == "small_base":
                    r.update(status="small_base", reason=a["reason"], n=m["mentions"])
        rows.append(r)
    st = {**sf.status(), "forum_rows": n_forum}
    return rows, st


# ------------------------------------------------------------------ fixtures mode

FIXTURE_ROWS = [
    ("PETR4", "Petrobras PN", "Petrobras aprova novo programa de recompra de ações"),
    ("VALE3", "Vale ON", "Vale eleva projeção de produção de minério para o ano"),
    ("ITUB4", "Itaú Unibanco PN", "Itaú supera estimativas e lucro trimestral cresce"),
    ("NVDA.US", "NVIDIA Corp", "Nvidia shares climb as data-center demand stays strong"),
    ("AAPL.US", "Apple Inc", "Apple raises dividend and expands buyback"),
    ("WEGE3", "WEG ON", "WEG anuncia aquisição de fabricante de motores na Europa"),
    ("MSFT.US", "Microsoft Corp", "Microsoft cloud revenue growth beats estimates"),
    ("BBAS3", "Banco do Brasil ON", "Banco do Brasil revisa guidance de crédito rural"),
    ("TSLA.US", "Tesla Inc", "Tesla deliveries miss forecasts as price cuts weigh"),
    ("ORCL.US", "Oracle Corp", "Oracle signs multiyear cloud contract"),
    ("EMBR3", "Embraer ON", "Embraer recebe pedido de jatos comerciais"),
    ("CRM.US", "Salesforce Inc", "Salesforce maintains outlook after quarterly results"),
    ("MGLU3", "Magazine Luiza ON", "Magazine Luiza tem prejuízo maior no trimestre"),
    ("AMZN.US", "Amazon.com Inc", "Amazon expands same-day delivery network"),
    ("SUZB3", "Suzano ON", "Suzano anuncia reajuste no preço da celulose"),
    ("XOM.US", "Exxon Mobil Corp", "Exxon output rises in the Permian basin"),
    ("ABEV3", "Ambev ON", None),
    ("META.US", "Meta Platforms Inc", "Meta faces new regulatory probe in Europe"),
    ("RENT3", "Localiza ON", "Localiza vende frota usada com margem menor"),
    ("JPM.US", "JPMorgan Chase & Co", "JPMorgan and Wells Fargo beat on trading revenue"),
    ("SBSP3", "Sabesp ON", "Sabesp conclui etapa da privatização"),
    ("GGBR4", "Gerdau PN", "Gerdau reduz investimentos após queda na demanda"),
]


def fixture_answer(measure: str, period: str, side: str, limit: int) -> dict:
    """Deterministic rows for PERSONALBB_MODE=fixtures (screenshots, demos): no network, no database."""
    hours = PERIODS[period]
    now = datetime(2026, 12, 3, 15, 0, tzinfo=timezone.utc).timestamp()
    rows = []
    for i, (tk, name, hl) in enumerate(FIXTURE_ROWS):
        w = ((i * 37 + len(measure) * 11 + hours) % 97) / 96  # 0..1, stable per (row, measure, period)
        sgn = -1 if (i + len(measure)) % 6 == 1 else 1  # a few names on the negative end
        kind = KIND[measure]
        if kind == "score":
            value = round(sgn * (0.12 + 0.6 * w), 4)
            n = 1 + (i * 3 + hours) % 9
        elif kind == "count":
            value = 1 + int(w * 40)
            n = value
        else:
            value = round(0.05 + 2.4 * w if sgn > 0 else -(0.05 + 0.9 * w), 4)  # a change never falls below −100 %
            n = 100 + int(w * 900)
        if measure in ("ssent", "svol", "svel") and B3_RX.match(tk) and tk[:4] not in ("PETR", "VALE", "ITUB"):
            continue
        via = {"PETR4": "PBR-A", "VALE3": "VALE", "ITUB4": "ITUB"}.get(tk) if measure in ("ssent", "svol", "svel") else None
        z = round(sgn * (0.4 + 3.1 * w), 2)
        story = None
        if hl:
            story = {"key": f"fixture:{i}", "source": "fixture", "publisher": "Fixture Wire", "code": "FIX", "group": "press", "kind": "imprensa",
                     "category": None, "title": hl, "url": None, "summary": None, "published_at": datetime.fromtimestamp(now - (i + 1) * 1500, timezone.utc).isoformat(),
                     "collected_at": None, "latest": None, "topics": [], "cats": [], "tickers": [tk], "others": [], "outlets": 1 + i % 3,
                     "alert": False, "regions": [], "lang": "pt" if B3_RX.match(tk) else "en", "macro": False, "doc": None, "authors": []}
        px = None if i == 16 else round(sgn * ((i * 13) % 40) / 1000 * (1 if hours < 24 else 2.5), 4)
        rows.append({"ticker": tk, "code": code_of(tk), "name": name, "value": value, "n": n, "z": z,
                     "ratio": round(1 + value, 3) if kind == "pct" else None, "base_mean": round(n / (1.5 + w), 2), "status": "ok", "reason": None,
                     "via": via, "extra": {"bull": n, "bear": max(0, n // 3)} if measure == "ssent" else {},
                     "px": {"chg": px, "basis": BASIS[period], "delayed": "delayed_streaming_900", "error": None if px is not None else "sem cotação / no quote"},
                     "avat": None if i == 16 else 1710.1123 if i == 5 else round(0.05 + ((i * 29) % 50) / 10 * w if sgn > 0 else -min(0.99, 0.05 + ((i * 29) % 50) / 50 * w), 4),
                     "headline": story})
    rows = order(one_sided(rows, side, measure), side, measure)[:limit]
    for k, r in enumerate(rows, 1):
        r["rank"] = k
    return {"measure": measure, "period": period, "side": side, "rows": rows, "kind": KIND[measure], "scale": bar_scale(rows),
            "universe": "feed", "coverage": {"stories": 412, "tickers": len(FIXTURE_ROWS), "items": 9120, "history_days": 29.5,
                                             "social": {"polling": False, "symbols": 41, "msgs": 18230, "first_at": now - 12 * 86400},
                                             "reader": {"mapped": 60, "warmed": 60, "last_day": "2026-12-02"}},
            "collecting": None, "daily_only": measure == "read" and hours < 24, "rule": RULE[measure], "caveat": CAVEAT[measure],
            "source": "FIXTURE", "as_of": datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="seconds")}


# ------------------------------------------------------------------ texts

RULE = {
    "read": {"pt": "Leitores: visualizações humanas diárias do artigo da Wikipédia mapeado para a empresa. Valor = último dia completo (UTC) / média dos 28 dias anteriores − 1 (1S: média dos últimos 7 dias / média anterior − 1); z = (último − μ)/max(σ, √μ, 1). Dado diário: períodos menores que 1 dia mostram o último dia completo.",
             "en": "Readers: daily human views of the company's mapped Wikipedia article. Value = last full day (UTC) / mean of the 28 days before − 1 (1W: mean of the last 7 days / earlier mean − 1); z = (last − μ)/max(σ, √μ, 1). Daily data: periods under 1 day show the last full day."},
    "nsent": {"pt": "Sentimento: cada matéria do período (feed Brasil + fontes internacionais e de pesquisa ativadas, uma linha por história) pontuada pelo léxico do PHEME (título e lead, pt + en, de −1 a +1). Valor = média das matérias com algum termo do léxico; n = matérias do ativo no período. Sem matéria pontuada = n/d.",
              "en": "Sentiment: every story of the period (Brazil feed + the enabled international and research feeds, one row per story) scored by PHEME's lexicon (headline and lead, pt + en, −1 to +1). Value = mean of the stories with a lexicon hit; n = the security's stories in the period. No scored story = n/a."},
    "ssent": {"pt": "Sentimento social: (alta − baixa)/(alta + baixa) nas mensagens públicas do StockTwits do período que trazem o rótulo do próprio autor (Bullish/Bearish). Menos de 5 rotuladas, ou período não coberto pelo arquivo = n/d.",
              "en": "Social sentiment: (bull − bear)/(bull + bear) over the period's public StockTwits messages that carry the author's own label (Bullish/Bearish). Fewer than 5 labelled, or a period the archive does not cover = n/a."},
    "nvol": {"pt": "Volume de notícias: histórias distintas do período (grupos do feed, unidos por título idêntico). Base: a mesma faixa de horário em cada um dos 28 dias anteriores (1S: as 7 semanas anteriores), sem janelas de cobertura baixa; z = (R − μ)/max(σ, √μ, 1). Histórico curto = n/d, nunca zero.",
             "en": "News volume: distinct stories of the period (feed clusters, joined by identical headline). Base: the same clock slot on each of the 28 previous days (1W: the 7 previous weeks), low-coverage windows dropped; z = (R − μ)/max(σ, √μ, 1). Short history = n/a, never zero."},
    "svol": {"pt": "Volume social: mensagens públicas do StockTwits no período, só onde o arquivo está completo; z contra a mesma faixa de horário dos dias anteriores cobertos. Em 1D e 1S, onde o StockTwits não tem cobertura: menções em fóruns (ApeWisdom) — 1D a contagem de 24 h contra a de 24 h antes, 1S a soma de 7 dias de snapshots; a dica da célula diz a base.",
             "en": "Social volume: public StockTwits messages in the period, only where the archive is complete; z against the same clock slot on the covered earlier days. For 1D and 1W, where StockTwits has no coverage: forum mentions (ApeWisdom) — 1D the 24 h count against the one 24 h earlier, 1W the sum of 7 days of snapshots; the cell's tooltip names the basis."},
    "svel": {"pt": "Velocidade social: mensagens do período / média da mesma faixa de horário nos dias anteriores cobertos − 1 (razão (R + 1)/(μ + 1)). Em 1D, enquanto esse histórico é curto: menções do ApeWisdom / menções 24 h antes − 1 (só com pelo menos 10 menções agora e 3 antes; base menor = n/d).",
             "en": "Social velocity: messages in the period / mean of the same clock slot on the covered earlier days − 1 (ratio (R + 1)/(μ + 1)). For 1D, while that history is short: ApeWisdom mentions / mentions 24 h earlier − 1 (only with at least 10 mentions now and 3 before; a smaller base = n/a)."},
}
_MARKET = {"pt": " Δ Preço e Δ AVAT: screener do TradingView (não oficial, ~15 min de atraso); 8H a partir de barras de 1 hora.",
           "en": " Δ Price and Δ AVAT: TradingView screener (unofficial, ~15 min delayed); 8H from 1-hour bars."}
_NEWS_COV = {"pt": "Só as fontes ativadas no NEWS e no TOP; tickers vêm da marcação dos feeds (dicionário de empresas da B3 e nomes dos EUA conhecidos), então matérias que não citam a empresa não contam.",
             "en": "Only the sources enabled in NEWS and TOP; tickers come from the feeds' tagging (B3 company dictionary and known US names), so stories that do not name the company do not count."}
_SOCIAL_COV = {"pt": "Fontes não oficiais, uso pessoal (StockTwits e ApeWisdom, sem chave). A coleta só roda com um NTRD aberto, sobre uma lista pública (em alta, mais citados, nomes das notícias e ADRs); listas pessoais nunca são enviadas. Só ações dos EUA e ADRs: ativos da B3 aparecem pelo ADR. Nenhum texto de mensagem é guardado.",
               "en": "Unofficial sources, personal use (StockTwits and ApeWisdom, keyless). Collection runs only while an NTRD panel is open, over a public list (trending, most mentioned, names in the news and ADRs); personal lists are never sent. US shares and ADRs only: B3 names show through their ADR. No message text is stored."}
CAVEAT = {
    "read": {"pt": "Wikimedia Pageviews (CC0): só empresas com artigo mapeado (tabela revisada e S&P 500); atraso de cerca de um dia.",
             "en": "Wikimedia Pageviews (CC0): only companies with a mapped article (reviewed table and the S&P 500); about a day of lag."},
    "nsent": {"pt": _NEWS_COV["pt"] + " O léxico lê palavras, não contexto nem ironia.", "en": _NEWS_COV["en"] + " The lexicon reads words, not context or irony."},
    "nvol": _NEWS_COV,
    "ssent": _SOCIAL_COV, "svol": _SOCIAL_COV, "svel": _SOCIAL_COV,
}
SOURCE = {"read": "Wikimedia Pageviews", "nsent": "NEWS + TOP (RSS) · PHEME", "nvol": "NEWS + TOP (RSS)", "ssent": "StockTwits",
          "svol": "StockTwits + ApeWisdom", "svel": "StockTwits + ApeWisdom"}  # "unofficial, personal use" is in the Coverage note


# ------------------------------------------------------------------ routes

def _int(q: dict, key: str, dflt: int, lo: int, hi: int) -> int:
    v = q.get(key)
    if v in (None, ""):
        return dflt
    try:
        x = int(v)
    except ValueError:
        raise ValueError(f"{key} inteiro / {key} must be an integer") from None
    return max(lo, min(hi, x))


def _flag(q: dict, key: str) -> bool:
    return str(q.get(key) or "").strip().lower() in ("1", "true", "yes", "sim", "on")


def news_rows(measure: str, hours: int, now: float, codes: set | None) -> tuple[list[dict], dict, dict]:
    """Rows of nsent / nvol before sorting, the sentiment table (for the headlines) and coverage facts."""
    from . import newssignals
    stories = period_stories(hours)
    cov = {"stories": len(stories), "tickers": 0, "items": None, "history_days": None}
    if measure == "nsent":
        sent = sentiment_by_ticker(stories, score_story)
        cov["tickers"] = len(sent)
        rows = []
        for c, s in sent.items():
            if codes is not None and c not in codes:
                continue
            reason = None if s["value"] is not None else {"pt": f"{s['n']} matéria(s), nenhuma com termo do léxico", "en": f"{s['n']} story(ies), none with a lexicon term"}
            rows.append({"ticker": representative(s["tickers"]) or c, "code": c, "value": s["value"], "n": s["n"], "z": None, "ratio": None,
                         "base_mean": None, "status": "ok" if s["value"] is not None else "unscored", "reason": reason,
                         "extra": {"n_scored": s["n_scored"]}, "via": None})
        return rows, sent, cov
    week = hours >= 168
    base_days = WEEK_BASE_DAYS if week else NEWS_BASE_DAYS
    items = _cached_items(base_days, hours)
    groups = story_groups(items)
    times, names = story_counts(groups)
    feed_times = [it["at"] for it in items]
    first = feed_times[0] if feed_times else None
    cov.update(items=len(items), history_days=round((now - first) / 86400, 1) if first else 0, tickers=len(times))
    rows = []
    for c in sorted(set(times) | (codes or set())):
        if codes is not None and c not in codes:
            continue
        acc = newssignals.acceleration(times.get(c, []), feed_times, now, hours, base_days, any_window=True,
                                       min_base=WEEK_MIN_BASE if week else None)
        rows.append({"ticker": representative(names.get(c) or {c}), "code": c, "value": acc["recent"], "n": acc["recent"],
                     "z": acc["z"], "ratio": acc["ratio"], "base_mean": acc["mean"], "status": acc["status"],
                     "reason": acc.get("reason"), "extra": {"base_n": acc["base_n"], "low_coverage_now": acc["low_coverage_now"]}, "via": None})
    return rows, {}, cov


def compute(measure: str, period: str, side: str, limit: int, listed: list[str], min_n: int, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    hours = PERIODS[period]
    codes = {code_of(norm_id(t)) for t in listed} if listed else None
    typed = {code_of(norm_id(t)): norm_id(t) for t in listed}
    cov: dict = {}
    sent: dict = {}
    collecting = None
    errors: list[str] = []
    if measure in ("nsent", "nvol"):
        rows, sent, cov = news_rows(measure, hours, now, codes)
    elif measure == "read":
        news: list[str] = []
        if not listed:
            try:
                news = [t for s in period_stories(24) for t in s.get("tickers") or []]
            except Exception as e:  # noqa: BLE001 — the curated names still rank
                errors.append(f"news: {e}"[:200])
        uni = [norm_id(t) for t in listed] if listed else reader_universe(news)
        warm_reader(uni)
        rows = []
        warmed = 0
        for t in uni:
            h = _reader.get(t)
            if not h:
                rows.append({"ticker": t, "code": code_of(t), "value": None, "n": None, "z": None, "ratio": None, "base_mean": None,
                             "status": "collecting", "reason": {"pt": "carregando visualizações", "en": "loading pageviews"}, "extra": {}, "via": None})
                continue
            warmed += 1
            rr = reader_row(h[1], hours)
            rows.append({"ticker": t, "code": code_of(t), **rr, "extra": {"article": h[1].get("article"), "last_date": h[1].get("last_date"),
                                                                       "url": h[1].get("url")}, "via": None})
        last = max((h[1].get("last_date") or "" for t in uni if (h := _reader.get(t))), default="") or None
        cov = {"reader": {"mapped": len(uni), "warmed": warmed, "last_day": last}}
        if warmed < len(uni):
            collecting = {"pt": f"carregando visualizações da Wikipédia: {warmed}/{len(uni)}", "en": f"loading Wikipedia pageviews: {warmed}/{len(uni)}"}
    else:
        rows, st = social_rows(measure, hours, now, [norm_id(t) for t in listed] if listed else None)
        cov = {"social": st}
        if st.get("off"):
            collecting = {"pt": "StockTwits desativado em SOURCES", "en": "StockTwits is switched off in SOURCES"}
        elif st.get("blocked_until") or (st.get("error") and not st.get("msgs")):
            fb = ({"pt": " O volume social de 1D/1S usa menções em fóruns (ApeWisdom) enquanto isso.",
                   "en": " Social volume for 1D/1W uses forum mentions (ApeWisdom) meanwhile."} if st.get("forum_rows")
                  else {"pt": "", "en": ""})
            if st.get("blocked_until"):
                hhmm = datetime.fromtimestamp(st["blocked_until"], timezone.utc).strftime("%H:%M")
                collecting = {"pt": f"StockTwits recusou o acesso (HTTP 403); sem novas chamadas até {hhmm} UTC — as medidas do StockTwits mostram n/d.{fb['pt']}",
                              "en": f"StockTwits refused access (HTTP 403); no new calls until {hhmm} UTC — the StockTwits measures show n/a.{fb['en']}"}
            else:
                collecting = {"pt": f"fonte social sem resposta ({st['error']}); as abas sociais mostram n/d até ela voltar — nova tentativa em alguns minutos.{fb['pt']}",
                              "en": f"the social source is not answering ({st['error']}); the social tabs show n/a until it does — retrying in a few minutes.{fb['en']}"}
        elif st.get("polling") or not st.get("msgs"):
            collecting = {"pt": f"coletando mensagens sociais: {st.get('symbols', 0)} símbolo(s), {st.get('msgs', 0)} mensagens",
                          "en": f"collecting social messages: {st.get('symbols', 0)} symbol(s), {st.get('msgs', 0)} messages"}
    # list mode: the typed spelling, every listed name kept
    if listed:
        have = {r["code"] for r in rows}
        for c, t in typed.items():
            if c not in have:
                rows.append({"ticker": t, "code": c, "value": None, "n": 0 if measure in ("nsent", "nvol") else None, "z": None,
                             "ratio": None, "base_mean": None, "status": "no_data", "reason": {"pt": "sem dados no período", "en": "no data in the period"},
                             "extra": {}, "via": None})
        for r in rows:
            if r["code"] in typed:
                r["ticker"] = typed[r["code"]]  # the spelling the user listed (PETR3 stays PETR3)
    else:
        by_z = side == "neg" and measure in ("nvol", "svol")
        rows = [r for r in rows if (r["z"] if by_z else r["value"]) is not None and not (measure in ("nvol", "svol") and side == "pos" and not r["value"])]
        rows = one_sided(rows, side, measure)
    if min_n > 1:
        if listed:
            # a list keeps every listed name: under the minimum it stays, n/a with the reason
            for r in rows:
                if r.get("n") is not None and r["n"] < min_n and r["status"] != "no_data":
                    r.update(value=None, status="few_items",
                             reason={"pt": f"{r['n']} item(ns), abaixo do mínimo {min_n}", "en": f"{r['n']} item(s), below the minimum {min_n}"})
        else:
            rows = [r for r in rows if r.get("n") is None or r["n"] >= min_n]
    rows = order(rows, side, measure)[:limit]
    for k, r in enumerate(rows, 1):
        r["rank"] = k
    # headlines: the period's stories (at least a day for the tabs that are not about news)
    try:
        hl_hours = hours if measure in ("nsent", "nvol") else max(hours, 24)
        by_code = stories_by_code(period_stories(hl_hours))
        for r in rows:
            st_ = pick_headline(by_code.get(r["code"], []), side, sent.get(r["code"]) if measure == "nsent" else None)
            r["headline"] = st_
            if st_ is not None and measure == "nsent":
                r["headline_score"] = score_story(st_)
    except Exception as e:  # noqa: BLE001 — the headline column is optional
        errors.append(f"headlines: {e}"[:200])
        for r in rows:
            r.setdefault("headline", None)
    err = enrich_market(rows, period)
    if err:
        errors.append(f"TradingView: {err}")
    return {"measure": measure, "period": period, "side": side, "rows": rows, "kind": KIND[measure], "scale": bar_scale(rows),
            "universe": "list" if listed else "feed", "coverage": cov, "collecting": collecting,
            "daily_only": measure == "read" and hours < 24, "errors": errors, "rule": RULE[measure], "caveat": CAVEAT[measure],
            "market_note": _MARKET, "source": SOURCE[measure], "as_of": now_iso()}


def h_ntrd(q):
    """NTRD: securities ranked by a news or social measure over a trend period, with Δ price, Δ volume at this time of
    day and the period's notable headline.

    q: measure= read|nsent|ssent|nvol|svol|svel (nsent) &period= 1h|4h|8h|1d|1w (8h) &side= pos|neg (pos) &limit= (50;
    10–100) &tickers= (a list; makes the answer personal) &min_n= (1) &poll=1 (keep the social collection running while the
    screen is open; side effect) &refresh=1 (skip the 40 s cache)."""
    from .corrmap import parse_tickers
    measure = check_choice("measure", q.get("measure"), MEASURES, "nsent")
    period = (q.get("period") or "8h").strip().lower()
    period_hours(period)
    side = check_choice("side", q.get("side"), SIDES, "pos")
    limit = _int(q, "limit", LIMIT, LIMIT_MIN, LIMIT_MAX)
    min_n = _int(q, "min_n", 1, 1, 1000)
    listed = parse_tickers(q.get("tickers"), LIST_MAX)
    if config.MODE == "fixtures":
        return fixture_answer(measure, period, side, limit)
    if _flag(q, "poll"):
        from . import socialfeed
        socialfeed.kick()
    from . import ai_exposure
    key = (measure, period, side, limit, tuple(listed), min_n, ai_exposure.history_free())
    with _mem_lock:
        hit = _mem.get(key)
        if hit and time.time() - hit[0] < CACHE_TTL and not _flag(q, "refresh"):
            return hit[1]
        ev = _inflight.get(key)
        owner = ev is None
        if owner:
            ev = _inflight[key] = threading.Event()
    if not owner:
        # the same answer is being computed for another panel or request: wait for it instead of repeating it
        ev.wait(120)
        with _mem_lock:
            hit = _mem.get(key)
        if hit and time.time() - hit[0] < CACHE_TTL:
            return hit[1]
    try:
        out = compute(measure, period, side, limit, listed, min_n)
        with _mem_lock:
            if len(_mem) > 40:
                _mem.clear()
            _mem[key] = (time.time(), out)
        return out
    finally:
        if owner:
            with _mem_lock:
                _inflight.pop(key, None)
            ev.set()


# ------------------------------------------------------------------ one ticker: the GN popover

def bucket_series(times_values: list[tuple[float, float | None]], start: float, end: float, bucket_h: int, how: str,
                  covered=None) -> list[dict]:
    """[{t, value, n}] per bucket from (time, value) pairs: how = count | mean | net (bull − bear over labelled);
    covered(a, b) → False makes the bucket null (missing, not zero). Pure."""
    step = bucket_h * 3600
    first = math.floor(start / step) * step
    n_b = max(1, int(math.ceil((end - first) / step)))
    vals: list[list] = [[] for _ in range(n_b)]
    for at, v in times_values:
        i = int((at - first) // step)
        if 0 <= i < n_b:
            vals[i].append(v)
    out = []
    for i, xs in enumerate(vals):
        a = first + i * step
        t = datetime.fromtimestamp(a, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        if covered is not None and not covered(a, min(a + step, end)):
            out.append({"t": t, "value": None, "n": None})
            continue
        if how == "count":
            out.append({"t": t, "value": len(xs), "n": len(xs)})
        elif how == "mean":
            ys = [y for y in xs if y is not None]
            out.append({"t": t, "value": sum(ys) / len(ys) if ys else None, "n": len(xs)})
        else:
            lab = [y for y in xs if y]
            out.append({"t": t, "value": (sum(1 for y in lab if y > 0) - sum(1 for y in lab if y < 0)) / len(lab) if len(lab) >= 3 else None,
                        "n": len(lab)})
    return out


def fixture_series(ticker: str, measure: str, days: int) -> dict:
    end = datetime(2026, 12, 3, 15, 0, tzinfo=timezone.utc).timestamp()
    seed = sum(map(ord, ticker))
    if measure == "read":
        pts = [{"t": (datetime.fromtimestamp(end, timezone.utc) - timedelta(days=days - i)).date().isoformat(),
                "value": 2000 + (seed % 7) * 300 + (i % 7) * 120 + (1500 if i >= days - 2 else 0), "n": None} for i in range(days)]
        return {"bucket_h": 24, "series": pts}
    bucket = 6 if KIND[measure] == "score" else 1
    pts = []
    for i in range(days * 24 // bucket):
        a = end - (days * 24 - i * bucket) * 3600
        w = math.sin((i + seed) / 5.0)
        v = round(0.6 * w, 3) if KIND[measure] == "score" else max(0, int(4 + 4 * w + (i % 3)))
        pts.append({"t": datetime.fromtimestamp(a, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"), "value": v, "n": 3})
    return {"bucket_h": bucket, "series": pts}


def h_ntrd_ticker(q, ticker):
    """NTRD detail of one security (the GN popover): the series of a measure over the last days and its stories.

    q: measure= read|nsent|ssent|nvol|svol|svel (nsent) &days= (7; 1–14; read: 14–60 daily)."""
    measure = check_choice("measure", q.get("measure"), MEASURES, "nsent")
    tid = norm_id(ticker)
    code = code_of(tid)
    days = _int(q, "days", 30 if measure == "read" else 7, 14 if measure == "read" else 1, 60 if measure == "read" else 14)
    now = time.time()
    base = {"ticker": tid, "code": code, "measure": measure, "kind": KIND[measure], "days": days, "via": None,
            "rule": RULE[measure], "source": SOURCE[measure]}
    if config.MODE == "fixtures":
        return {**base, **fixture_series(tid, measure, days), "stories": [], "as_of": now_iso(), "source": "FIXTURE"}
    start = now - days * 86400
    stories: list[dict] = []
    try:
        stories = sorted(stories_by_code(period_stories(min(days, 7) * 24)).get(code, []), key=lambda s: -(((s.get("rank") or {}).get("score")) or 0))[:12]
    except Exception:  # noqa: BLE001 — the list under the chart is optional
        stories = []
    if measure == "read":
        d = _reader_one(tid)
        if d.get("error"):
            raise LookupError(d["error"])
        from .sources import wikimedia
        pv = wikimedia.pageviews(d["article"], days=days)
        return {**base, "bucket_h": 24, "article": d["article"], "url": d.get("url"),
                "series": [{"t": r["date"], "value": r["views"], "n": None} for r in pv["rows"]], "stories": stories, "as_of": now_iso()}
    if measure == "nsent":
        sts = period_stories(days * 24)
        mine = [s for s in sts if code in {code_of(t) for t in s.get("tickers") or []}]
        pts = [(_epoch(s.get("latest") or s.get("published_at")) or now, score_story(s)) for s in mine]
        series = bucket_series([p for p in pts if p[0] >= start], start, now, 6, "mean")
        return {**base, "bucket_h": 6, "series": series, "stories": stories, "as_of": now_iso()}
    if measure == "nvol":
        items = load_items(start)
        feed_times = [it["at"] for it in items]
        groups = [g for g in story_groups(items) if code in g["codes"]]
        from .newssignals import _count
        series = bucket_series([(g["first"], 1) for g in groups], start, now, 1, "count",
                               covered=lambda a, b: _count(feed_times, a, b) > 0)
        return {**base, "bucket_h": 1, "series": series, "stories": stories, "as_of": now_iso()}
    from . import socialfeed as sf
    sym, via = social_symbol(tid)
    if not sym:
        raise LookupError(f"{tid}: sem fonte social (só ações dos EUA e ADRs) / no social source (US shares and ADRs only)")
    spans = sf.all_spans().get(sym, [])
    ms = sf.messages([sym], start).get(sym, [])
    cov = lambda a, b: sf.covered(spans, a, b, 0)  # noqa: E731
    if measure == "ssent":
        series = bucket_series([(at, lab) for at, lab in ms], start, now, 6, "net", covered=cov)
        bucket = 6
    else:
        series = bucket_series([(at, 1) for at, _ in ms], start, now, 1, "count", covered=cov)
        bucket = 1
    return {**base, "via": via, "symbol": sym, "bucket_h": bucket, "series": series, "stories": stories,
            "mentions": [{"t": datetime.fromtimestamp(m["at"], timezone.utc).isoformat(timespec="seconds"), "mentions": m["mentions"],
                          "mentions_24h": m["mentions_24h"]} for m in sf.mention_series(sym, start)], "as_of": now_iso()}


ROUTES_GET = [
    (r"^/api/ntrd$", h_ntrd),
    (r"^/api/ntrd/([A-Za-z0-9.\-^]+)$", h_ntrd_ticker),
]
