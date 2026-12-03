"""NSIG — news signals: coverage acceleration per ticker, repeated themes and multi-source events of the NEWS Brazil
feed, and their co-occurrence with price and volume. Reads only what newsfeed.py stored (news_item: on-topic items of
the sources the user enabled in NEWS); the one network call is the CHART daily bars of a ticker (app.h_prices).

Units
  item     a stored headline: on topic (newsfeed's filter), from a source enabled in NEWS.
  event    newsfeed's story cluster (cluster_key), merged with any cluster carrying an identical normalised headline.
  article  one (event, independent publisher) pair, dated by that publisher's first independent item in the event.
           A publisher is independent in an event when at least one of its headlines there is not a near-copy (token
           Jaccard ≥ 0.8) of an earlier headline from another publisher: same-outlet updates and syndicated copies
           count once (wire copies are listed, not counted).
  ticker   a B3 company code (PETR = PETR3 + PETR4). newsfeed tags by name and by symbol and a name tags every class,
           so classes are merged; a row shows a representative class (units 11, then 4, 3, 6, 5…). Tickers exist only
           as the feed's own dictionary tagging found them.

Acceleration (per ticker, window h ∈ {6, 12, 24} hours, as of now)
  R       = articles in (now − h, now]
  base    = articles in K earlier windows of the same length: for h < 24 the same clock slot on each of the previous
            28 days (news has a strong time-of-day pattern), for h = 24 each of the previous 28 days.
            A window whose whole-feed item count is under 25 % of the median of those windows (or zero) is dropped:
            the worker was off or sources failed — that is missing coverage, not quiet news.
  μ, σ    = mean and sample sd of the kept baseline counts
  z       = (R − μ) / max(σ, √μ, 1)     Poisson floor: a few articles over a quiet baseline are not a spike
  ratio   = (R + 1) / (μ + 1)
  signal  = z ≥ 2 and R ≥ 3. Needs ≥ 14 kept baseline windows; with less, z / ratio / signal are null with the
            reason — insufficient history is never reported as zero.

Themes (whole feed, or one ticker's events): terms = title unigrams and bigrams (stop words skipped) after accent
folding and lower case, pt + en stop words, ≥ 3 letters, no numbers or ticker symbols. df = events whose headlines
carry the term; recent = last 7 days, base = the 21 days before. A term repeats when df_recent ≥ 3 (2 for a ticker);
lift = ((df_r + 0.5) / (N_r + 1)) / ((df_b + 0.5) / (N_b + 1)), N = events in each period. With N_b ≥ 10 a term needs
lift ≥ 1.5 (otherwise words that are always there, such as the company's own name, would lead). Terms are grouped
greedily by event-set Jaccard ≥ 0.5 with a theme's first term; score = df_r · log2(1 + lift).

Multi-source events: events whose independent publishers within 24 h of their first item reach N (default 3).

Price and volume (ticker detail): CHART daily bars (1 year). ret = adj_t / adj_{t−1} − 1; traded = volume × close;
relvol = traded / mean of the 20 previous sessions (≥ 10 with volume); abnormal when relvol ≥ 2. Each article goes to
the session it can first affect: its own date (Brasília, UTC−3) when published before 18:00 on a session day, else
the next session; later ones are "pending". Sessions before the feed's history or with low feed coverage get no
count (null). Co-occurrence: mean |ret| and mean relvol on sessions with high coverage (articles ≥ max(3, μ + 2σ)
over the covered sessions shown) against the others. Co-occurrence only, no causality: news follows moves as often as
it precedes them.
"""

import json
import math
import re
import statistics
import time
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from . import newsfeed, store

BRT = timezone(timedelta(hours=-3))  # Brasília (no DST since 2019), as newsfeed
WINDOWS = (6, 12, 24)
BASE_DAYS = 28
MIN_BASE = 14
Z_SIGNAL = 2.0
MIN_RECENT = 3
LOW_COVERAGE = 0.25
NEAR_COPY = 0.8
EVENT_SOURCES = 3
EVENT_HOURS = 24
THEME_RECENT_DAYS = 7
THEME_BASE_DAYS = 21
THEME_LIFT = 1.5
THEME_JOIN = 0.5
SESSION_CUTOFF_HOUR = 18
RELVOL_N = 20
RELVOL_ABNORMAL = 2.0
PRICE_ROWS = 12
PRICE_TTL = 10 * 60
CLASS_ORDER = ("11", "4", "3", "6", "5", "8", "7")
SYMBOL_RX = re.compile(r"^([A-Z]{4})(\d{1,2})$")

STOP = set((
    # pt
    "a o e de da do das dos em no na nos nas um uma uns umas para pra por pelo pela pelos pelas com sem sob sobre "
    "apos ate entre como mais menos muito muita muitos muitas que quem qual quais quando onde porque pois tambem ja "
    "nao sim ser sao foi era sera seria estar esta estao esse essa isso este isto aquele aquela seu sua seus suas "
    "ele ela eles elas tem ter teve tera vai vao pode podem deve devem diz dizem disse afirma segundo contra desde "
    "ainda apenas hoje ontem amanha agora ano anos dia dias mes meses semana semanas veja entenda saiba confira "
    "como fica ficam sobe sobem cai caem novo nova novos novas faz fazer outro outra outros outras mesmo mesma "
    "brasil brasileiro brasileira brasileiros governo empresa empresas companhia acao acoes mercado mercados bolsa "
    "quase maior menor melhor pior primeiro primeira ultimo ultima grande grandes onde enquanto antes depois "
    "r$ us$ mil milhao milhoes bilhao bilhoes bi mi tri pontos ponto alta baixa queda "
    # en
    "the and for with from that this these those into over after before about than then their there what which "
    "who whom will would could should can may might are was were been being has have had not but its also more "
    "most new says said say per amid vs year years day days week weeks month months today shares stock stocks "
    "market markets company companies"
).split()) | newsfeed.TITLE_STOP
_TICKERISH = re.compile(r"^[a-z]{4}\d{1,2}$")

_price_cache: dict[str, tuple[float, dict]] = {}


# ------------------------------------------------------------------ text

def norm_title(title: str) -> str:
    t = re.sub(r"[^a-z0-9]+", " ", newsfeed.strip_accents(title or "").lower())
    return re.sub(r"\s+", " ", t).strip()


def title_tokens(title: str) -> set[str]:
    return set(norm_title(title).split())


def jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def terms_of(title: str) -> set[str]:
    """Unigrams and bigrams of a headline (stop words, numbers and ticker symbols dropped; a bigram may skip them)."""
    toks = [w for w in norm_title(title).split()
            if len(w) >= 3 and w not in STOP and not any(c.isdigit() for c in w) and not _TICKERISH.match(w)]
    return set(toks) | {f"{a} {b}" for a, b in zip(toks, toks[1:]) if a != b}


def code_of(ticker: str) -> str:
    t = (ticker or "").upper()
    m = SYMBOL_RX.match(t)
    return m.group(1) if m else t


def representative(tickers) -> str:
    """The class shown for a company code: units (11) first, then PN (4), ON (3)…"""
    ts = sorted(set(tickers))
    rank = lambda t: (CLASS_ORDER.index(SYMBOL_RX.match(t).group(2)) if SYMBOL_RX.match(t) and SYMBOL_RX.match(t).group(2)
                      in CLASS_ORDER else len(CLASS_ORDER), t)
    return min(ts, key=rank) if ts else ""


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _epoch(iso: str | None) -> float | None:
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _local(epoch: float) -> datetime:
    return datetime.fromtimestamp(epoch, BRT)


# ------------------------------------------------------------------ data

def load_items(since: float) -> tuple[list[dict], list[dict]]:
    """On-topic items of enabled sources published since `since` (epoch), oldest first; and the enabled sources."""
    newsfeed._db()
    state = newsfeed._state()
    enabled = {s[0]: s for s in newsfeed.SOURCES if state.get(s[0], {}).get("enabled", 1)}
    slack = datetime.fromtimestamp(since - 86400, timezone.utc).isoformat()
    raw = store.rows("SELECT key, source, category, title, url, summary, published_at, collected_at, topics, tickers, cluster_key "
                     "FROM news_item WHERE off_topic IS NULL AND coalesce(published_at, collected_at) >= ?", (slack,))
    items = []
    for r in raw:
        src = enabled.get(r["source"])
        at = _epoch(r["published_at"]) or _epoch(r["collected_at"])
        if not src or at is None or at < since:
            continue
        items.append(item_of(r, src[1], src[4], at))
    items.sort(key=lambda x: x["at"])
    sources = [{"id": s[0], "publisher": s[1], "kind": s[4]} for s in enabled.values()]
    return items, sources


def item_of(r: dict, publisher: str, kind: str, at: float) -> dict:
    tickers = r["tickers"] if isinstance(r.get("tickers"), list) else json.loads(r.get("tickers") or "[]")
    topics = r["topics"] if isinstance(r.get("topics"), list) else json.loads(r.get("topics") or "[]")
    return {"key": r["key"], "source": r["source"], "publisher": publisher, "kind": kind, "category": r.get("category"),
            "title": r["title"], "url": r["url"], "summary": r.get("summary"), "published_at": r.get("published_at"),
            "collected_at": r.get("collected_at"), "at": at, "tickers": tickers, "topics": topics,
            "cluster": r.get("cluster_key") or r["key"]}


# ------------------------------------------------------------------ events and articles

def build_events(items: list[dict]) -> list[dict]:
    """Merge newsfeed clusters that share an identical normalised headline, then mark each publisher independent or
    copy-only inside every event (near-copy = token Jaccard ≥ NEAR_COPY with an earlier headline of another outlet)."""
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
        nt = norm_title(it["title"])
        if nt in by_title:
            a, b = find(c), find(by_title[nt])
            if a != b:
                parent[a] = b
        else:
            by_title[nt] = c
    groups: dict[str, list] = defaultdict(list)
    for it in items:
        groups[find(it["cluster"])].append(it)
    events = []
    for root, its in groups.items():
        its.sort(key=lambda x: x["at"])
        seen: list[tuple[set, str]] = []
        indep: dict[str, float] = {}
        copies: list[dict] = []
        for it in its:
            tk = title_tokens(it["title"])
            orig = next((p for tk0, p in seen if p != it["publisher"] and jaccard(tk, tk0) >= NEAR_COPY), None)
            seen.append((tk, it["publisher"]))
            if orig is None:
                indep.setdefault(it["publisher"], it["at"])
            else:
                copies.append({"publisher": it["publisher"], "of": orig})
        tickers = sorted({t for x in its for t in x["tickers"]})
        events.append({"id": root, "items": its, "first": its[0]["at"], "last": its[-1]["at"], "indep": indep,
                       "copies": copies, "tickers": tickers, "codes": sorted({code_of(t) for t in tickers})})
    events.sort(key=lambda e: e["first"])
    return events


def independent_within(ev: dict, hours: float = EVENT_HOURS) -> list[str]:
    lim = ev["first"] + hours * 3600
    return [p for p, at in sorted(ev["indep"].items(), key=lambda kv: kv[1]) if at <= lim]


def story_row(ev: dict) -> dict:
    """An event in NEWS's group format, so the story reader (storyreader.ts) can open it."""
    lead = ev["items"][0]
    seen, others = {lead["publisher"]}, []
    for x in ev["items"][1:]:
        if x["publisher"] not in seen:
            seen.add(x["publisher"])
            others.append({"publisher": x["publisher"], "title": x["title"], "url": x["url"]})
    return {**{k: lead[k] for k in ("key", "source", "publisher", "kind", "category", "title", "url", "summary", "published_at",
                                     "collected_at", "topics")},
            "alert": lead["category"] in newsfeed.ALERT_CATEGORIES, "tickers": ev["tickers"], "others": others,
            "latest": _iso(ev["last"])}


def event_out(ev: dict, hours: float = EVENT_HOURS) -> dict:
    within = independent_within(ev, hours)
    srcs = []
    for p in sorted(ev["indep"], key=ev["indep"].get):
        it = next(x for x in ev["items"] if x["publisher"] == p and x["at"] == ev["indep"][p])
        srcs.append({"publisher": p, "at": _iso(ev["indep"][p]), "title": it["title"], "url": it["url"],
                     "within": p in within})
    return {"id": ev["id"], "title": ev["items"][0]["title"], "url": ev["items"][0]["url"], "first": _iso(ev["first"]),
            "last": _iso(ev["last"]), "n_sources": len(within), "n_items": len(ev["items"]), "sources": srcs,
            "copies": ev["copies"], "tickers": ev["tickers"], "story": story_row(ev)}


def articles_by_code(events: list[dict]) -> dict[str, list[float]]:
    out: dict[str, list[float]] = defaultdict(list)
    for ev in events:
        for at in ev["indep"].values():
            for c in ev["codes"]:
                out[c].append(at)
    for ts in out.values():
        ts.sort()
    return out


# ------------------------------------------------------------------ acceleration

def _count(ts: list[float], a: float, b: float) -> int:
    """Sorted timestamps in (a, b]."""
    return bisect_right(ts, b) - bisect_right(ts, a)


def baseline_windows(now: float, window_h: int, base_days: int = BASE_DAYS) -> list[tuple[float, float]]:
    h = window_h * 3600
    step = 86400 if window_h < 24 else h
    k = int(base_days * 86400 // step)
    return [(now - h - i * step, now - i * step) for i in range(1, k + 1)]


def covered(feed_times: list[float], wins: list[tuple[float, float]]) -> tuple[list[bool], float]:
    """Which windows the feed covered (item count > 0 and ≥ LOW_COVERAGE × the median of the non-empty windows), and the
    threshold."""
    counts = [_count(feed_times, a, b) for a, b in wins]
    pos = [c for c in counts if c > 0]
    med = statistics.median(pos) if pos else 0
    thr = LOW_COVERAGE * med
    return [c > 0 and c >= thr for c in counts], thr


def acceleration(article_times: list[float], feed_times: list[float], now: float, window_h: int = 24,
                 base_days: int = BASE_DAYS, *, any_window: bool = False, min_base: int | None = None) -> dict:
    """Recent coverage of one ticker against its own baseline (formula in the module docstring). Pure.

    any_window (NTRD, newstrends.py): accept any window of 1 to 24 hours (same clock slot on each earlier day) or 168
    hours (the previous weeks), instead of NSIG's WINDOWS; min_base overrides MIN_BASE (a weekly base has few windows)."""
    if any_window:
        if not (isinstance(window_h, int) and (1 <= window_h <= 24 or window_h == 168)):
            raise ValueError(f"janela inválida: {window_h} h (use 1 a 24 ou 168) / invalid window (use 1 to 24 or 168)")
    elif window_h not in WINDOWS:
        raise ValueError(f"janela inválida: {window_h} h (use {', '.join(map(str, WINDOWS))}) / invalid window")
    need = MIN_BASE if min_base is None else min_base
    h = window_h * 3600
    recent = _count(article_times, now - h, now)
    wins = baseline_windows(now, window_h, base_days)
    ok, thr = covered(feed_times, wins)
    base = [_count(article_times, a, b) for (a, b), keep in zip(wins, ok) if keep]
    recent_feed = _count(feed_times, now - h, now)
    out = {"window_h": window_h, "recent": recent, "base_n": len(base), "base_windows": len(wins),
           "mean": None, "sd": None, "z": None, "ratio": None, "signal": None,
           "low_coverage_now": bool(recent_feed == 0 or (thr and recent_feed < thr))}
    if len(base) < need:
        return {**out, "status": "insufficient_history",
                "reason": {"pt": f"histórico curto: {len(base)} janelas com cobertura (mínimo {need})",
                           "en": f"short history: {len(base)} covered windows (minimum {need})"}}
    mu = sum(base) / len(base)
    sd = statistics.stdev(base) if len(base) > 1 else 0.0
    z = (recent - mu) / max(sd, math.sqrt(mu), 1.0)
    return {**out, "status": "ok", "mean": mu, "sd": sd, "z": z, "ratio": (recent + 1) / (mu + 1),
            "signal": z >= Z_SIGNAL and recent >= MIN_RECENT}


# ------------------------------------------------------------------ themes

def themes(events: list[dict], now: float, min_df: int = 3, recent_days: int = THEME_RECENT_DAYS,
           base_days: int = THEME_BASE_DAYS, limit: int = 12) -> dict:
    """Repeated title terms across distinct events (recent period vs the base period before it). Pure."""
    r0, b0 = now - recent_days * 86400, now - (recent_days + base_days) * 86400
    recent = [e for e in events if r0 < e["first"] <= now]
    base = [e for e in events if b0 < e["first"] <= r0]
    # outlet names in headlines ("…, diz Valor") are not themes
    outlets = {w for e in recent + base for x in e["items"] for w in norm_title(f'{x["publisher"]} {x["source"]}').split()}
    terms_ev = {e["id"]: {w for x in e["items"] for w in terms_of(x["title"]) if not outlets.intersection(w.split())}
                for e in recent + base}
    df_r: dict[str, set] = defaultdict(set)
    df_b: Counter = Counter()
    for e in recent:
        for w in terms_ev[e["id"]]:
            df_r[w].add(e["id"])
    for e in base:
        df_b.update(terms_ev[e["id"]])
    nr, nb = len(recent), len(base)
    with_base = nb >= 10
    cands = []
    for w, evs in df_r.items():
        if len(evs) < min_df:
            continue
        lift = ((len(evs) + 0.5) / (nr + 1)) / ((df_b[w] + 0.5) / (nb + 1))
        if with_base and lift < THEME_LIFT:
            continue
        cands.append((len(evs) * math.log2(1 + lift), " " in w, w, evs, lift))
    cands.sort(key=lambda c: (-c[0], not c[1], c[2]))
    by_id = {e["id"]: e for e in recent}
    out: list[dict] = []
    for score, _, w, evs, lift in cands:
        home = next((t for t in out if jaccard(evs, t["_seed"]) >= THEME_JOIN), None)
        if home:
            if len(home["terms"]) < 4 and not any(w in x or x in w for x in home["terms"]):
                home["terms"].append(w)
            home["_all"] |= evs
            continue
        if len(out) >= limit:
            continue
        out.append({"terms": [w], "score": score, "events": len(evs), "base_events": df_b[w], "lift": lift,
                    "_seed": evs, "_all": set(evs)})
    for t in out:
        evs = sorted((by_id[i] for i in t.pop("_all")), key=lambda e: -e["last"])
        t.pop("_seed")
        codes = Counter(c for e in evs for c in e["codes"])
        tick = {c: representative([x for e in evs for x in e["tickers"] if code_of(x) == c]) for c in codes}
        t.update(label=" · ".join(t["terms"]), sources=sorted({x["publisher"] for e in evs for x in e["items"]}),
                 tickers=[tick[c] for c, _ in codes.most_common(6)], first=_iso(min(e["first"] for e in evs)),
                 last=_iso(max(e["last"] for e in evs)), stories=[story_row(e) for e in evs[:8]])
    return {"themes": out, "recent_events": nr, "base_events": nb, "lift_applied": with_base,
            "recent_days": recent_days, "base_days": base_days, "min_events": min_df}


# ------------------------------------------------------------------ prices

def price_frame(bars: list[dict]) -> list[dict]:
    """Daily return, traded value and relative volume per session. Pure."""
    bs = [b for b in bars if b.get("close") and b["close"] > 0 and b.get("date")]
    out = []
    traded_hist: list[float] = []
    prev_adj = None
    for b in bs:
        adj = b.get("adj_close") or b["close"]
        traded = (b.get("volume") or 0) * b["close"]
        hist = [v for v in traded_hist[-RELVOL_N:] if v > 0]
        avg = sum(hist) / len(hist) if len(hist) >= RELVOL_N // 2 else None
        relvol = traded / avg if avg and traded > 0 else None
        out.append({"date": b["date"][:10], "close": b["close"], "ret": adj / prev_adj - 1 if prev_adj else None,
                    "traded": traded or None, "adtv20": avg, "relvol": relvol,
                    "abnormal": relvol is not None and relvol >= RELVOL_ABNORMAL})
        traded_hist.append(traded)
        prev_adj = adj
    return out


def session_of(epoch: float, sessions: list[str]) -> str | None:
    """The first session an article can affect (see the docstring); None when it is after the last session."""
    loc = _local(epoch)
    d = loc.date().isoformat()
    i = bisect_right(sessions, d) if loc.hour >= SESSION_CUTOFF_HOUR else bisect_left(sessions, d)
    return sessions[i] if i < len(sessions) else None


def align(frame: list[dict], article_times: list[float], event_firsts: list[float], feed_times: list[float]) -> dict:
    """News counts per session next to return and volume; sessions without feed coverage get null counts. Pure."""
    sessions = [r["date"] for r in frame]
    arts, stories, feed = Counter(), Counter(), Counter()
    pending = 0
    for at in article_times:
        s = session_of(at, sessions)
        if s is None:
            pending += 1
        else:
            arts[s] += 1
    for at in event_firsts:
        if (s := session_of(at, sessions)) is not None:
            stories[s] += 1
    for at in feed_times:
        if (s := session_of(at, sessions)) is not None:
            feed[s] += 1
    first_feed = session_of(feed_times[0], sessions) if feed_times else None
    pos = [feed[s] for s in sessions if feed[s] > 0]
    thr = LOW_COVERAGE * statistics.median(pos) if pos else 0
    rows = []
    for r in frame:
        s = r["date"]
        cov = bool(first_feed) and s >= first_feed and feed[s] > 0 and feed[s] >= thr
        rows.append({**r, "covered": cov, "articles": arts[s] if cov else None, "stories": stories[s] if cov else None,
                     "feed_items": feed[s]})
    return {"rows": rows, "pending": pending, "cooccurrence": cooccurrence(rows)}


def cooccurrence(rows: list[dict]) -> dict:
    cov = [r for r in rows if r["covered"] and r.get("ret") is not None]
    if len(cov) < 10:
        return {"status": "insufficient_history", "sessions": len(cov),
                "reason": {"pt": f"{len(cov)} pregões com cobertura do feed (mínimo 10)",
                           "en": f"{len(cov)} sessions with feed coverage (minimum 10)"}}
    counts = [r["articles"] for r in cov]
    mu = sum(counts) / len(counts)
    sd = statistics.stdev(counts)
    thr = max(MIN_RECENT, mu + 2 * sd)
    hi = [r for r in cov if r["articles"] >= thr]
    lo = [r for r in cov if r["articles"] < thr]
    mean = lambda xs: sum(xs) / len(xs) if xs else None
    rv = lambda rs: [r["relvol"] for r in rs if r.get("relvol") is not None]
    return {"status": "ok", "sessions": len(cov), "threshold": thr, "high_sessions": len(hi), "other_sessions": len(lo),
            "high_dates": [r["date"] for r in hi],
            "abs_ret_high": mean([abs(r["ret"]) for r in hi]), "abs_ret_other": mean([abs(r["ret"]) for r in lo]),
            "relvol_high": mean(rv(hi)), "relvol_other": mean(rv(lo)),
            "abnormal_vol_high": sum(1 for r in hi if r["abnormal"]), "abnormal_vol_other": sum(1 for r in lo if r["abnormal"])}


def _prices(ticker: str) -> dict:
    from .app import h_prices  # lazy: app imports every module
    return h_prices({"years": "1"}, ticker)


def _price_cached(ticker: str, fn=None) -> dict:
    hit = _price_cache.get(ticker)
    if fn is None and hit and time.time() - hit[0] < PRICE_TTL:
        return hit[1]
    d = (fn or _prices)(ticker)
    if fn is None:
        _price_cache[ticker] = (time.time(), d)
    return d


def last_session(ticker: str, fn=None) -> dict:
    try:
        d = _price_cached(ticker, fn)
        fr = price_frame(d.get("bars") or [])
        if not fr:
            return {"price_error": "sem pregões / no sessions"}
        r = fr[-1]
        return {"session": r["date"], "ret": r["ret"], "relvol": r["relvol"], "abnormal": r["abnormal"],
                "spark": [round(x["close"], 4) for x in fr[-21:]]}
    except Exception as e:
        return {"price_error": str(e)[:160]}


# ------------------------------------------------------------------ ranking and detail

def rank(items: list[dict], now: float, window_h: int = 24, codes_filter: set[str] | None = None,
         min_sources: int = EVENT_SOURCES, event_hours: int = 72, base_days: int = BASE_DAYS) -> dict:
    """Tickers by coverage acceleration, multi-source events and feed-wide themes. Pure (prices added by the route)."""
    events = build_events(items)
    feed_times = [it["at"] for it in items]
    arts = articles_by_code(events)
    h = window_h * 3600
    names: dict[str, set] = defaultdict(set)
    by_code: dict[str, list] = defaultdict(list)
    for ev in events:
        for t in ev["tickers"]:
            names[code_of(t)].add(t)
        for c in ev["codes"]:
            by_code[c].append(ev)
    multi = [e for e in events if e["first"] > now - event_hours * 3600 and len(independent_within(e)) >= min_sources]
    rows = []
    for code in sorted(set(arts) | (codes_filter or set())):
        if codes_filter is not None and code not in codes_filter:
            continue
        ts = arts.get(code, [])
        acc = acceleration(ts, feed_times, now, window_h, base_days)
        if codes_filter is None and acc["recent"] == 0:
            continue
        evs = [e for e in by_code.get(code, ()) if any(now - h < at <= now for at in e["indep"].values())]
        latest = max(evs, key=lambda e: e["last"]) if evs else None
        rows.append({"code": code, "ticker": representative(names.get(code) or {code}), "tickers": sorted(names.get(code) or ()),
                     **acc, "stories": len(evs), "multi_events": sum(1 for e in multi if code in e["codes"]),
                     "headline": latest["items"][-1]["title"] if latest else None,
                     "last_at": _iso(latest["last"]) if latest else None})
    rows.sort(key=lambda r: (not r["signal"], r["z"] is None, -(r["z"] or 0), -r["recent"], r["code"]))
    first = items[0]["at"] if items else None
    return {"rows": rows, "window_h": window_h,
            "events": [event_out(e) for e in sorted(multi, key=lambda e: (-len(independent_within(e)), -e["last"]))[:40]],
            "themes": themes(events, now),
            "coverage": {"items": len(items), "events": len(events), "first_item": _iso(first) if first else None,
                         "history_days": round((now - first) / 86400, 1) if first else 0},
            "params": {"min_sources": min_sources, "event_hours": event_hours, "base_days": base_days,
                       "z": Z_SIGNAL, "min_recent": MIN_RECENT, "min_base": MIN_BASE}}


def detail(ticker: str, items: list[dict], now: float, bars: list[dict] | None = None, price_error: str | None = None,
           days: int = 60, min_sources: int = EVENT_SOURCES) -> dict:
    """One ticker: acceleration in every window, daily and hourly counts, sessions with return and volume,
    co-occurrence summary, its events and themes. Pure."""
    code = code_of(ticker)
    events = build_events(items)
    feed_times = [it["at"] for it in items]
    mine = [e for e in events if code in e["codes"]]
    ts = sorted(at for e in mine for at in e["indep"].values())
    acc = {str(w): acceleration(ts, feed_times, now, w) for w in WINDOWS}
    # daily (Brasília calendar days)
    today = _local(now).date()
    d0 = today - timedelta(days=days - 1)
    day_arts, day_stories, day_feed = Counter(), Counter(), Counter()
    for at in ts:
        day_arts[_local(at).date()] += 1
    for e in mine:
        day_stories[_local(e["first"]).date()] += 1
    for at in feed_times:
        day_feed[_local(at).date()] += 1
    pos = [n for n in day_feed.values() if n > 0]
    thr = LOW_COVERAGE * statistics.median(pos) if pos else 0
    first_day = _local(feed_times[0]).date() if feed_times else None
    daily = []
    for i in range(days):
        d = d0 + timedelta(days=i)
        cov = bool(first_day) and d >= first_day and day_feed[d] > 0 and (day_feed[d] >= thr or d == today)
        daily.append({"date": d.isoformat(), "covered": cov, "articles": day_arts[d] if cov else None,
                      "stories": day_stories[d] if cov else None, "feed_items": day_feed[d]})
    # hourly: last 48 h, and the mean per hour of day over covered baseline days
    hour0 = math.floor(now / 3600) * 3600
    hourly = [{"start": _iso(a), "articles": bisect_left(ts, a + 3600) - bisect_left(ts, a)}
              for a in (hour0 - k * 3600 for k in range(47, -1, -1))]
    base_wins = baseline_windows(now, 24)
    ok, _ = covered(feed_times, base_wins)
    prof = [0.0] * 24
    nd = sum(ok)
    if nd >= MIN_BASE:
        for (a, b), keep in zip(base_wins, ok):
            if keep:
                for at in ts[bisect_right(ts, a):bisect_right(ts, b)]:
                    prof[_local(at).hour] += 1 / nd
    for hrow in hourly:
        hrow["expected"] = prof[_local(_epoch(hrow["start"])).hour] if nd >= MIN_BASE else None
    sessions = None
    if bars:
        cut = (d0 - timedelta(days=7)).isoformat()
        sessions = align([r for r in price_frame(bars) if r["date"] >= cut], ts, [e["first"] for e in mine], feed_times)
    names = sorted({t for e in mine for t in e["tickers"] if code_of(t) == code})
    return {"ticker": ticker.upper(), "code": code, "tickers": names, "acceleration": acc, "daily": daily, "hourly": hourly,
            "sessions": sessions, "price_error": price_error,
            "events": [event_out(e) for e in sorted(mine, key=lambda e: -e["last"])[:60]],
            "multi_events": sum(1 for e in mine if len(independent_within(e)) >= min_sources),
            "themes": themes(mine, now, min_df=2, limit=8),
            "stories": [story_row(e) for e in sorted(mine, key=lambda e: -e["last"])[:120]],
            "coverage": {"items": len(items), "first_item": _iso(feed_times[0]) if feed_times else None,
                         "ticker_items": sum(len(e["items"]) for e in mine)},
            "params": {"min_sources": min_sources, "z": Z_SIGNAL, "min_recent": MIN_RECENT, "min_base": MIN_BASE}}


# ------------------------------------------------------------------ routes

RULE = {
    "pt": ("Contagem = artigos independentes: um por evento (grupo de matérias do NEWS) e veículo; atualizações do mesmo "
           "veículo e cópias quase idênticas (Jaccard de palavras ≥ 0,8) de outro veículo contam uma vez. Aceleração: R = "
           "artigos na janela (6, 12 ou 24 h); base = a mesma janela em cada um dos 28 dias anteriores (mesmo horário), "
           "descartando janelas em que o feed inteiro teve < 25 % da mediana (worker desligado ou fonte com falha); "
           "z = (R − μ) / max(σ, √μ, 1); razão = (R + 1)/(μ + 1); sinal com z ≥ 2 e R ≥ 3. Com menos de 14 janelas de base "
           "não há sinal (n/d, nunca zero). Evento multifonte: ≥ N veículos independentes em 24 h. Temas: termos de "
           "título (palavras e pares, sem stop words pt/en) repetidos em ≥ 3 eventos nos últimos 7 dias, com lift ≥ 1,5 "
           "sobre os 21 dias anteriores. Preço e volume mostram coocorrência, não causalidade."),
    "en": ("Count = independent articles: one per event (NEWS story group) and outlet; updates by the same outlet and "
           "near-identical copies (word Jaccard ≥ 0.8) by another outlet count once. Acceleration: R = articles in the "
           "window (6, 12 or 24 h); base = the same window on each of the 28 previous days (same clock time), dropping "
           "windows where the whole feed had < 25 % of the median (worker off or source failing); z = (R − μ) / max(σ, √μ, 1); "
           "ratio = (R + 1)/(μ + 1); signal when z ≥ 2 and R ≥ 3. With fewer than 14 baseline windows there is no signal "
           "(n/a, never zero). Multi-source event: ≥ N independent outlets within 24 h. Themes: title terms (words and "
           "pairs, pt/en stop words removed) repeated in ≥ 3 events over the last 7 days, with lift ≥ 1.5 over the 21 days "
           "before. Price and volume show co-occurrence, not causation."),
}
CAVEAT = {
    "pt": ("Cobertura: só as fontes do feed Brasil do NEWS que estão ativadas (RSS de veículos e releases oficiais; só "
           "manchete e lead). Tickers vêm da marcação por dicionário do próprio feed (nome da empresa ou código): matérias "
           "que não citam o nome não contam, e nomes ambíguos ficam de fora. O feed guarda 60 dias; dias com o worker "
           "desligado aparecem sem cobertura."),
    "en": ("Coverage: only the NEWS Brazil feed sources that are enabled (outlet RSS and official releases; headline and "
           "lead only). Tickers come from the feed's own dictionary tagging (company name or symbol): stories that do not "
           "name the company do not count, and ambiguous names are left out. The feed keeps 60 days; days with the worker "
           "off show as not covered."),
}


def _int(q: dict, key: str, dflt: int, lo: int, hi: int) -> int:
    v = q.get(key)
    if v in (None, ""):
        return dflt
    try:
        x = int(v)
    except ValueError:
        raise ValueError(f"{key} inteiro / {key} must be an integer") from None
    if not lo <= x <= hi:
        raise ValueError(f"{key} entre {lo} e {hi} / {key} in [{lo}, {hi}]")
    return x


def _window(q: dict) -> int:
    w = _int(q, "window", 24, 1, 24)
    if w not in WINDOWS:
        raise ValueError(f"window: {', '.join(map(str, WINDOWS))}")
    return w


def h_nsig(q, prices_fn=None):
    window = _window(q)
    min_sources = _int(q, "min_sources", EVENT_SOURCES, 2, 10)
    hours = _int(q, "hours", 72, 6, 24 * 14)
    from .corrmap import parse_tickers
    listed = parse_tickers(q.get("tickers"), 200)
    codes = {code_of(t) for t in listed} or None
    now = time.time()
    items, sources = load_items(now - (BASE_DAYS + 2) * 86400 - 24 * 3600)
    out = rank(items, now, window, codes, min_sources, hours)
    typed = {code_of(t): t for t in listed}
    for r in out["rows"]:
        if not r["tickers"] and r["code"] in typed:  # a listed name the feed never tagged: show it as typed
            r["ticker"] = typed[r["code"]]
    if q.get("prices") != "0":
        top = out["rows"][:PRICE_ROWS]
        with ThreadPoolExecutor(max_workers=4) as pool:
            for r, p in zip(top, pool.map(lambda r: last_session(r["ticker"], prices_fn), top)):
                r.update(p)
    return {**out, "as_of": _iso(now), "sources": sources, "universe": "list" if codes else "feed",
            "rule": RULE, "caveat": CAVEAT, "source": "NEWS (newsfeed) + CHART (brapi/COTAHIST)"}


def h_nsig_ticker(q, ticker, prices_fn=None):
    days = _int(q, "days", 60, 7, 60)
    min_sources = _int(q, "min_sources", EVENT_SOURCES, 2, 10)
    now = time.time()
    items, sources = load_items(now - max(days, BASE_DAYS + 2) * 86400 - 24 * 3600)
    bars, err, src = None, None, None
    if q.get("prices") != "0":
        try:
            d = _price_cached(ticker.upper(), prices_fn)
            bars = d.get("bars") or []
            src = " + ".join(d.get("sources") or [])
        except Exception as e:
            err = str(e)[:200]
    out = detail(ticker, items, now, bars, err, days, min_sources)
    return {**out, "as_of": _iso(now), "sources": sources, "price_source": src, "rule": RULE, "caveat": CAVEAT,
            "source": "NEWS (newsfeed) + CHART (brapi/COTAHIST)"}


ROUTES_GET = [
    (r"^/api/nsig$", h_nsig),
    (r"^/api/nsig/([A-Za-z0-9.\-^]+)$", h_nsig_ticker),
]
