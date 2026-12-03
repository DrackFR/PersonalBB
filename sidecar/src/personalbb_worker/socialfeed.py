"""Social feed for NTRD (newstrends.py): an archive of public StockTwits stream messages (id, symbol, time and the
author's own Bullish / Bearish label — never the text) and hourly ApeWisdom mention counts, filled by an on-demand
poller.

Privacy and politeness (user decision, 2026-12-03)
  * The poller runs only while an NTRD panel is open: each GET /api/ntrd?poll=1 (the UI sends it; the ASK never does —
    ai_exposure marks poll=1 as a side effect) keeps it alive, and it stops IDLE_STOP seconds after the last one.
    Nothing runs at boot, and nothing in fixtures mode or with the connector switched off in SOURCES.
  * The polled universe comes from public lists only: StockTwits' trending symbols, ApeWisdom's top tickers, US
    tickers in the last 24 h of news, and the ADRs (relsec.ADRS) of B3 companies in that news, capped at UNIVERSE_CAP.
    A watch list (@W, tickers=) never adds a symbol: listed names outside that universe stay n/a.
  * At most BUDGET_PER_HOUR StockTwits calls per hour (round-robin over the universe, least recently polled first),
    on top of the 2 s gap of net.MIN_INTERVAL. A symbol pages back (max MAX_PAGES pages of 30) until it reaches the last
    message already stored.

Coverage (never a fake zero)
  Each symbol keeps the spans of time its archive is complete: a poll that reaches the last stored message (or the end
  of the stream) extends the current span to now; one that does not (a busy symbol after a long pause) starts a new
  span at its oldest fetched message. A window counts only when one span holds it (with SPAN_SLACK after the span's
  end, the round-robin gap; the window is then counted up to the span's end and its base windows are cut by the same
  gap, so the lengths match); otherwise the value is n/a with the reason. Messages and spans are kept RETENTION_DAYS.
  A symbol without a stream (404) leaves the round-robin for MISSING_SKIP; FORBID_AFTER HTTP 403 in a row stop
  StockTwits for FORBID_PAUSE (ApeWisdom snapshots go on: the forum-mention fallback of social volume).

Measures (pure functions, used by newstrends.py)
  sentiment   (bull − bear) / (bull + bear) over the labelled messages of the window; n/a under MIN_LABELLED.
  volume      messages in the window.
  velocity    the window against the same clock slot on earlier days (spans decide which windows count):
              μ, σ of the covered base windows, z = (R − μ) / max(σ, √μ, 1), ratio = (R + 1) / (μ + 1); n/a under the
              minimum number of covered windows. For one day, ApeWisdom's mentions / mentions 24 h ago − 1 is the
              immediate alternative (its own rolling count).
"""

import json
import math
import statistics
import threading
import time
from bisect import bisect_right
from collections import deque

from . import config, store
from .net import SourceError

SCHEMA = """
CREATE TABLE IF NOT EXISTS social_msg (
  src TEXT NOT NULL,              -- 'stocktwits'
  id INTEGER NOT NULL,            -- the provider's message id
  symbol TEXT NOT NULL,           -- the stream it was read from (AAPL, PBR)
  at REAL NOT NULL,               -- created_at, epoch seconds (UTC)
  label INTEGER NOT NULL,         -- 1 Bullish, -1 Bearish, 0 none (the author's own label); the text is never stored
  PRIMARY KEY (src, id, symbol)
);
CREATE INDEX IF NOT EXISTS ix_social_msg_symbol_at ON social_msg(symbol, at);
CREATE TABLE IF NOT EXISTS social_mention (
  src TEXT NOT NULL,              -- 'apewisdom'
  ticker TEXT NOT NULL,
  at REAL NOT NULL,               -- the hour of the snapshot, epoch seconds
  mentions INTEGER, mentions_24h INTEGER, upvotes INTEGER, rank INTEGER, rank_24h INTEGER,
  PRIMARY KEY (src, ticker, at)
);
CREATE TABLE IF NOT EXISTS social_poll (
  symbol TEXT PRIMARY KEY,
  src TEXT NOT NULL,
  last_id INTEGER,                -- newest message id stored
  last_poll REAL,                 -- epoch of the last successful poll
  spans TEXT NOT NULL DEFAULT '[]',  -- JSON [[from, to], …]: the stretches where the archive is complete
  fails INTEGER NOT NULL DEFAULT 0,
  last_error TEXT
);
"""

SRC_ST = "stocktwits"
SRC_APE = "apewisdom"
RETENTION_DAYS = 30
RETENTION_S = RETENTION_DAYS * 86400  # sources_inventory cache declaration (social_msg kept 30 days)
UNIVERSE_CAP = 60
UNIVERSE_TTL = 900
BUDGET_PER_HOUR = 150
MAX_PAGES = 4
FIRST_PAGES = 2
IDLE_STOP = 600
SPAN_SLACK = 45 * 60
MIN_LABELLED = 5
MIN_BASE_DAY = 14
MIN_BASE_WEEK = 3
BASE_DAYS = 28
BASE_DAYS_WEEK = 21
APE_TOP_IN_UNIVERSE = 30
TRENDING_IN_UNIVERSE = 20
APE_MIN_BASE = 3      # ApeWisdom velocity: mentions 24 h ago at least this ...
APE_MIN_NOW = 10      # ... and mentions now at least this (84 against 1 is noise, not +8300 %)
MISSING_SKIP = 24 * 3600   # a symbol without a StockTwits stream (404) leaves the round-robin for a day
FORBID_AFTER = 3           # this many HTTP 403 in a row (different symbols) ...
FORBID_PAUSE = 6 * 3600    # ... stop calling StockTwits for 6 hours

_tls = threading.local()
_lock = threading.Lock()
_poller = {"on": False, "last_request": 0.0, "started": None, "error": None, "universe": [], "universe_at": 0.0,
           "forbidden": 0, "blocked_until": 0.0}
_calls: deque = deque()
_tried: dict[str, float] = {}   # symbol -> time of the last attempt (success or failure): the round-robin moves on
_missing: dict[str, float] = {}  # symbol -> skipped until (no StockTwits stream: 404)


def _db():
    conn = store.db()
    if getattr(_tls, "conn", None) is not conn:
        conn.executescript(SCHEMA)
        _tls.conn = conn
    return conn


def _epoch(iso: str | None) -> float | None:
    from datetime import datetime, timezone
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()


# ------------------------------------------------------------------ spans (pure)

def merge_spans(spans: list, cutoff: float | None = None) -> list[list[float]]:
    """Sorted, overlapping spans merged; spans that end before `cutoff` dropped (and starts clipped to it)."""
    xs = sorted([float(a), float(b)] for a, b in spans if b >= a)
    out: list[list[float]] = []
    for a, b in xs:
        if cutoff is not None:
            if b < cutoff:
                continue
            a = max(a, cutoff)
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def extend_spans(spans: list, start: float, end: float, joined: bool, cutoff: float | None = None) -> list[list[float]]:
    """After a poll: `joined` (it reached the last stored message) extends the last span to `end`; otherwise a new span
    [start, end] begins."""
    xs = [list(s) for s in spans]
    if joined and xs:
        xs[-1][1] = max(xs[-1][1], end)
    else:
        xs.append([min(start, end), end])
    return merge_spans(xs, cutoff)


def covered(spans: list, a: float, b: float, slack: float = SPAN_SLACK) -> bool:
    """Whether one span holds the window (a, b] (its end may be `slack` before b: the round-robin gap)."""
    return any(s <= a and b <= e + slack for s, e in spans)


# ------------------------------------------------------------------ measures (pure)

def social_sentiment(labels: list[int], min_n: int = MIN_LABELLED) -> dict:
    """(bull − bear) / (bull + bear) over the labelled messages; value None under min_n with the reason."""
    bull = sum(1 for x in labels if x > 0)
    bear = sum(1 for x in labels if x < 0)
    n = bull + bear
    out = {"value": None, "bull": bull, "bear": bear, "n": n, "msgs": len(labels), "status": "ok", "reason": None}
    if n < min_n:
        return {**out, "status": "few_labels",
                "reason": {"pt": f"{n} mensagens com rótulo (mínimo {min_n})", "en": f"{n} labelled messages (minimum {min_n})"}}
    return {**out, "value": (bull - bear) / n}


def base_windows(now: float, window_h: int, base_days: int) -> list[tuple[float, float]]:
    h = window_h * 3600
    step = 86400 if window_h < 24 else h
    k = int(base_days * 86400 // step)
    return [(now - h - i * step, now - i * step) for i in range(1, k + 1)]


def _count(ts: list[float], a: float, b: float) -> int:
    return bisect_right(ts, b) - bisect_right(ts, a)


def window_stats(times: list[float], spans: list, now: float, window_h: int, base_days: int | None = None,
                 min_base: int | None = None, slack: float = SPAN_SLACK) -> dict:
    """Messages in the window and its acceleration against covered earlier windows (formula in the docstring). Pure.
    `times` sorted ascending."""
    week = window_h >= 168
    base_days = base_days or (BASE_DAYS_WEEK if week else BASE_DAYS)
    need = min_base or (MIN_BASE_WEEK if week else MIN_BASE_DAY)
    h = window_h * 3600
    out = {"window_h": window_h, "recent": None, "covered_now": False, "base_n": 0, "mean": None, "sd": None, "z": None,
           "ratio": None, "gap": 0.0, "status": "ok", "reason": None}
    end = max((e for s, e in spans if s <= now - h and now <= e + slack), default=None)
    if end is None:
        return {**out, "status": "not_covered",
                "reason": {"pt": "o arquivo social não cobre a janela inteira (coleta só com o NTRD aberto)",
                           "en": "the social archive does not cover the whole window (collected only while NTRD is open)"}}
    # the archive ends `gap` seconds before now (the round-robin lag): messages after it were never fetched, so the
    # window is counted up to the span's end and every base window is cut by the same gap (equal lengths)
    gap = max(0.0, min(now - end, slack))
    recent = _count(times, now - h, now - gap)
    out.update(recent=recent, covered_now=True, gap=gap)
    base = [_count(times, a, b - gap) for a, b in base_windows(now, window_h, base_days) if covered(spans, a, b - gap, 0)]
    out["base_n"] = len(base)
    if len(base) < need:
        return {**out, "status": "insufficient_history",
                "reason": {"pt": f"histórico social curto: {len(base)} janelas com cobertura (mínimo {need})",
                           "en": f"short social history: {len(base)} covered windows (minimum {need})"}}
    mu = sum(base) / len(base)
    sd = statistics.stdev(base) if len(base) > 1 else 0.0
    return {**out, "mean": mu, "sd": sd, "z": (recent - mu) / max(sd, math.sqrt(mu), 1.0), "ratio": (recent + 1) / (mu + 1)}


def ape_velocity(m: dict | None) -> float | None:
    """ApeWisdom's own 24 h change: mentions / mentions 24 h ago − 1 (None without both counts or a zero base)."""
    if not m or not m.get("mentions_24h") or m.get("mentions") is None:
        return None
    return m["mentions"] / m["mentions_24h"] - 1


def ape_velocity_row(m: dict | None, min_base: int = APE_MIN_BASE, min_now: int = APE_MIN_NOW) -> dict:
    """{value, status, reason} of the ApeWisdom 24 h change for a ranking: n/a ('small_base') under min_base mentions
    24 h ago or min_now mentions now (a tiny base gives absurd percentages). Pure."""
    v = ape_velocity(m)
    if v is None:
        return {"value": None, "status": "no_data", "reason": {"pt": "sem contagem do ApeWisdom de 24 h antes", "en": "no ApeWisdom count from 24 h earlier"}}
    now_n, base_n = m["mentions"], m["mentions_24h"]
    if base_n < min_base or now_n < min_now:
        return {"value": None, "status": "small_base",
                "reason": {"pt": f"base pequena: {now_n} menções agora, {base_n} 24 h antes (mínimo {min_now} e {min_base})",
                           "en": f"small base: {now_n} mentions now, {base_n} 24 h earlier (minimum {min_now} and {min_base})"}}
    return {"value": v, "status": "ok", "reason": None}


def ape_volume(series: list[dict], now: float, days: int, tol: float = 3 * 3600) -> dict:
    """Forum mentions (ApeWisdom) over the last `days` days from the hourly snapshots of its rolling 24 h count. Day k
    (the 24 h ending now − k days) comes from the snapshot near now − k days (mentions) or, failing that, the one near
    now − (k − 1) days (mentions 24 h ago); `tol` seconds either way. {value, days_found, base}: value None unless every
    day was found; base = the day before the window (for 1 day: mentions 24 h ago), None when unknown. Pure."""
    snaps = sorted((r for r in series if r.get("at") is not None), key=lambda r: r["at"])

    def near(t: float) -> dict | None:
        best = min(snaps, key=lambda r: abs(r["at"] - t), default=None)
        return best if best is not None and abs(best["at"] - t) <= tol else None

    def day(k: int) -> int | None:
        a = near(now - k * 86400)
        if a is not None and a.get("mentions") is not None:
            return a["mentions"]
        b = near(now - (k - 1) * 86400) if k >= 1 else None
        return b.get("mentions_24h") if b is not None else None
    got = [day(k) for k in range(days)]
    found = sum(1 for x in got if x is not None)
    base = day(days) if days == 1 else None
    return {"value": sum(got) if found == days else None, "days_found": found, "base": base}


# ------------------------------------------------------------------ the archive

def save_messages(symbol: str, msgs: list[dict]) -> int:
    """Store parsed messages ({id, at, label}; anything else is ignored, so no text can reach the table)."""
    rows = []
    for m in msgs:
        at = _epoch(m.get("at"))
        if at is None or not isinstance(m.get("id"), int):
            continue
        rows.append((SRC_ST, m["id"], symbol.upper(), at, int(m.get("label") or 0)))
    if not rows:
        return 0
    conn = _db()
    with _lock:
        cur = conn.executemany("INSERT OR IGNORE INTO social_msg(src, id, symbol, at, label) VALUES (?,?,?,?,?)", rows)
        conn.commit()
    return cur.rowcount if cur.rowcount is not None and cur.rowcount >= 0 else len(rows)


def save_mentions(rows: list[dict], at: float | None = None) -> int:
    """One ApeWisdom snapshot per hour (a later fetch in the same hour replaces it)."""
    hour = math.floor((at or time.time()) / 3600) * 3600
    data = [(SRC_APE, r["ticker"], hour, r.get("mentions"), r.get("mentions_24h"), r.get("upvotes"), r.get("rank"), r.get("rank_24h"))
            for r in rows if r.get("ticker")]
    if not data:
        return 0
    conn = _db()
    with _lock:
        conn.executemany("INSERT OR REPLACE INTO social_mention(src, ticker, at, mentions, mentions_24h, upvotes, rank, rank_24h) "
                         "VALUES (?,?,?,?,?,?,?,?)", data)
        conn.commit()
    return len(data)


def poll_state(symbol: str) -> dict | None:
    _db()
    r = store.one("SELECT * FROM social_poll WHERE symbol = ?", (symbol.upper(),))
    if r:
        r["spans"] = json.loads(r["spans"] or "[]")
    return r


def _save_state(symbol: str, last_id, last_poll, spans, fails: int, error: str | None) -> None:
    conn = _db()
    with _lock:
        conn.execute("INSERT INTO social_poll(symbol, src, last_id, last_poll, spans, fails, last_error) VALUES (?,?,?,?,?,?,?) "
                     "ON CONFLICT(symbol) DO UPDATE SET last_id=excluded.last_id, last_poll=excluded.last_poll, spans=excluded.spans, "
                     "fails=excluded.fails, last_error=excluded.last_error",
                     (symbol.upper(), SRC_ST, last_id, last_poll, json.dumps(spans), fails, error))
        conn.commit()


def poll_symbol(symbol: str, fetch=None, now: float | None = None) -> dict:
    """Read a symbol's stream back to the last stored message (at most MAX_PAGES pages, FIRST_PAGES on a first poll),
    store the new messages and the coverage span. Returns {symbol, calls, new, joined, error}."""
    if fetch is None:
        from .sources import stocktwits
        fetch = stocktwits.stream
    sym = symbol.upper()
    st = poll_state(sym) or {"last_id": None, "last_poll": None, "spans": [], "fails": 0}
    last_id = st["last_id"]
    limit = MAX_PAGES if last_id else FIRST_PAGES
    calls, got, max_id, joined = 0, [], None, False
    try:
        while calls < limit:
            calls += 1
            d = fetch(sym, max_id)
            ms = d["messages"]
            new = [m for m in ms if last_id is None or m["id"] > last_id]
            got += new
            if last_id is not None and len(new) < len(ms):
                joined = True
                break
            if not ms or not d["cursor"]["more"]:
                joined = True  # the whole stream is read: nothing older is missing
                break
            max_id = d["cursor"]["max"] or min(m["id"] for m in ms)
    except (SourceError, LookupError, ValueError, KeyError, TypeError) as e:
        if not got:
            # last_poll stays (it is where the continuous span starts); the loop records the attempt in _tried
            _save_state(sym, last_id, st["last_poll"], st["spans"], int(st.get("fails") or 0) + 1, str(e)[:200])
            return {"symbol": sym, "calls": calls, "new": 0, "joined": False, "error": str(e)[:200],
                    "missing": isinstance(e, LookupError), "http": getattr(e, "status", None)}
        joined = False  # partial read: what was fetched is real, the stretch before it is unknown
    now = time.time() if now is None else now
    save_messages(sym, got)
    times = [t for t in (_epoch(m["at"]) for m in got) if t is not None]
    if last_id is not None and joined:
        # continuous since the previous poll (and since the newest stored message before it)
        start = min([st["last_poll"] or now, *times])
        spans = extend_spans(st["spans"], start, now, True, now - RETENTION_DAYS * 86400)
    else:
        # first poll, or a gap: complete only from the oldest message read
        spans = extend_spans(st["spans"], min(times) if times else now, now, False, now - RETENTION_DAYS * 86400)
    newest = max([m["id"] for m in got] + ([last_id] if last_id else []), default=None)
    _save_state(sym, newest, now, spans, 0, None)
    return {"symbol": sym, "calls": calls, "new": len(got), "joined": joined, "error": None, "missing": False, "http": None}


def prune(now: float | None = None) -> None:
    cut = (time.time() if now is None else now) - RETENTION_DAYS * 86400
    conn = _db()
    with _lock:
        conn.execute("DELETE FROM social_msg WHERE at < ?", (cut,))
        conn.execute("DELETE FROM social_mention WHERE at < ?", (cut,))
        conn.commit()


def messages(symbols: list[str], since: float) -> dict[str, list[tuple[float, int]]]:
    """{symbol: [(at, label)] ascending} since `since`."""
    syms = sorted({s.upper() for s in symbols if s})
    if not syms:
        return {}
    _db()
    out: dict[str, list] = {s: [] for s in syms}
    for i in range(0, len(syms), 400):
        chunk = syms[i:i + 400]
        for r in store.rows(f"SELECT symbol, at, label FROM social_msg WHERE at >= ? AND symbol IN ({','.join('?' * len(chunk))}) "
                            "ORDER BY at", (since, *chunk)):
            out[r["symbol"]].append((r["at"], r["label"]))
    return out


def all_spans() -> dict[str, list]:
    _db()
    return {r["symbol"]: json.loads(r["spans"] or "[]") for r in store.rows("SELECT symbol, spans FROM social_poll")}


def polled_symbols() -> list[str]:
    _db()
    return [r["symbol"] for r in store.rows("SELECT symbol FROM social_poll ORDER BY symbol")]


def latest_mentions() -> dict[str, dict]:
    """The latest ApeWisdom snapshot (within the last 3 hours): {ticker: {mentions, mentions_24h, upvotes, rank, rank_24h, at}}."""
    _db()
    r = store.one("SELECT MAX(at) AS at FROM social_mention WHERE src = ?", (SRC_APE,))
    at = r["at"] if r else None
    if not at or time.time() - at > 3 * 3600:
        return {}
    return {x["ticker"]: x for x in store.rows("SELECT ticker, at, mentions, mentions_24h, upvotes, rank, rank_24h FROM social_mention "
                                               "WHERE src = ? AND at = ?", (SRC_APE, at))}


def mention_history(tickers: list[str], since: float) -> dict[str, list[dict]]:
    """{ticker: [{at, mentions, mentions_24h}] ascending} since `since` (one query per 400 tickers)."""
    ts = sorted({t.upper() for t in tickers if t})
    out: dict[str, list] = {t: [] for t in ts}
    if not ts:
        return out
    _db()
    for i in range(0, len(ts), 400):
        chunk = ts[i:i + 400]
        for r in store.rows(f"SELECT ticker, at, mentions, mentions_24h FROM social_mention WHERE src = ? AND at >= ? "
                            f"AND ticker IN ({','.join('?' * len(chunk))}) ORDER BY at", (SRC_APE, since, *chunk)):
            out[r["ticker"]].append(r)
    return out


def mention_series(ticker: str, since: float) -> list[dict]:
    _db()
    return store.rows("SELECT at, mentions, mentions_24h FROM social_mention WHERE src = ? AND ticker = ? AND at >= ? ORDER BY at",
                      (SRC_APE, ticker.upper(), since))


# ------------------------------------------------------------------ universe and poller

def build_universe(trending: list[dict], ape: list[dict], news_tickers: list[str], adrs: dict, cap: int = UNIVERSE_CAP) -> list[str]:
    """The polled symbols (pure): trending first, then ApeWisdom's top, US tickers in the news, ADRs of B3 companies in the
    news; valid stream symbols only, unique, at most `cap`. Never a user list."""
    from .sources import stocktwits
    from . import newssignals
    cands: list[str] = []
    cands += [t["symbol"] for t in trending[:TRENDING_IN_UNIVERSE] if (t.get("kind") or "Stock") in ("Stock", "ETF")]
    cands += [r["ticker"] for r in ape[:APE_TOP_IN_UNIVERSE]]
    for t in news_tickers:
        t = (t or "").upper()
        if t.endswith(".US"):
            cands.append(t[:-3].replace("-", "."))
        else:
            root = newssignals.code_of(t)
            cands += [a.replace("-", ".") for a, _, _ in adrs.get(root, [])][:1]
    out: list[str] = []
    for s in cands:
        s = (s or "").upper()
        if stocktwits.valid_symbol(s) and s not in out:
            out.append(s)
        if len(out) >= cap:
            break
    return out


def universe(force: bool = False) -> list[str]:
    """Public universe (cached UNIVERSE_TTL): stores the ApeWisdom snapshot on the way."""
    if not force and _poller["universe"] and time.time() - _poller["universe_at"] < UNIVERSE_TTL:
        return _poller["universe"]
    from . import kvcache, newspages, relsec
    from .sources import apewisdom, stocktwits
    trending, ape, news = [], [], []
    if not blocked():
        try:
            trending = kvcache.cached("stocktwits:trending", UNIVERSE_TTL, stocktwits.trending)[0]
        except Exception as e:  # noqa: BLE001 — one list failing leaves the others
            _poller["error"] = f"StockTwits trending: {e}"[:200]
    try:
        top = apewisdom.top()
        ape = top["rows"]
        if top.get("stale"):
            # the cached copy of an earlier fetch (ApeWisdom down): it still feeds the universe, but saving it would
            # stamp an old count with this hour
            _poller["error"] = "ApeWisdom: cópia antiga (fonte sem resposta) / stale copy (source not answering)"
        else:
            save_mentions(ape)
    except Exception as e:  # noqa: BLE001
        _poller["error"] = f"ApeWisdom: {e}"[:200]
    try:
        news = [t for s in newspages.stories(24) for t in s.get("tickers") or []]
    except Exception:  # noqa: BLE001
        news = []
    u = build_universe(trending, ape, news, relsec.ADRS)
    _poller.update(universe=u, universe_at=time.time())
    return u


def budget_left(now: float | None = None) -> int:
    now = time.time() if now is None else now
    while _calls and now - _calls[0] > 3600:
        _calls.popleft()
    return BUDGET_PER_HOUR - len(_calls)


def next_symbol(universe_: list[str], states: dict[str, float | None]) -> str | None:
    """Least recently polled first (never polled = first of all), ties by the universe's order. Pure."""
    if not universe_:
        return None
    return min(universe_, key=lambda s: (states.get(s) or 0.0, universe_.index(s)))


def connector_off() -> bool:
    try:
        from . import connectors
        return "stocktwits" in connectors.disabled()
    except Exception:  # noqa: BLE001
        return False


def kick() -> bool:
    """An NTRD panel asked (poll=1): keep the poller alive for IDLE_STOP more seconds, starting it when needed. No-op in
    fixtures mode or with the StockTwits connector off. Returns whether the poller is (now) running."""
    if config.MODE == "fixtures" or connector_off():
        return False
    with _lock:
        _poller["last_request"] = time.time()
        if _poller["on"]:
            return True
        _poller.update(on=True, started=time.time())
    threading.Thread(target=_loop, daemon=True, name="social-poller").start()
    return True


def error_pause(fails: int, spacing: float) -> float:
    """Seconds to wait after the fails-th failed poll in a row: 4 spacings, doubling per further failure, at most 30 min
    (a blocked or broken source is not hammered). Pure."""
    if fails <= 0:
        return spacing
    return min(1800.0, spacing * 4 * 2 ** min(fails - 1, 8))


def blocked(now: float | None = None) -> bool:
    """StockTwits refused repeatedly (HTTP 403): no call until blocked_until."""
    return (time.time() if now is None else now) < (_poller.get("blocked_until") or 0.0)


def choose(universe_: list[str], now: float | None = None) -> str | None:
    """The next symbol: least recently tried (a success or a failure), symbols without a stream left out for MISSING_SKIP."""
    now = time.time() if now is None else now
    cand = [s for s in universe_ if _missing.get(s, 0.0) <= now]
    if not cand:
        return None
    _db()
    last = {r["symbol"]: r["last_poll"] for r in store.rows("SELECT symbol, last_poll FROM social_poll")}
    return next_symbol(cand, {s: max(last.get(s) or 0.0, _tried.get(s, 0.0)) for s in cand})


def after_poll(sym: str, res: dict, fails: int, now: float | None = None) -> int:
    """Book a poll's outcome; returns the source-level failures in a row (they drive error_pause). A symbol without a
    stream (404) is set aside, not counted against the source; FORBID_AFTER HTTP 403 in a row stop StockTwits for
    FORBID_PAUSE."""
    now = time.time() if now is None else now
    _tried[sym] = now
    if len(_tried) > 4 * UNIVERSE_CAP:
        for k in sorted(_tried, key=_tried.get)[:len(_tried) - 2 * UNIVERSE_CAP]:
            _tried.pop(k, None)
    _poller["error"] = res.get("error")
    if not res.get("error"):
        _poller["forbidden"] = 0
        return 0
    if res.get("missing"):
        _missing[sym] = now + MISSING_SKIP
        return 0  # the source answered: not a reason to slow down
    if res.get("http") == 403:
        _poller["forbidden"] = int(_poller.get("forbidden") or 0) + 1
        if _poller["forbidden"] >= FORBID_AFTER:
            _poller.update(forbidden=0, blocked_until=now + FORBID_PAUSE,
                           error="StockTwits: HTTP 403 (acesso recusado; pausa de 6 h) / HTTP 403 (access refused; 6 h pause)")
    else:
        _poller["forbidden"] = 0
    return fails + 1


def _loop() -> None:
    spacing = 3600 / BUDGET_PER_HOUR
    pruned = 0.0
    fails = 0
    try:
        while time.time() - _poller["last_request"] < IDLE_STOP:
            try:
                if time.time() - pruned > 3600:
                    prune()
                    pruned = time.time()
                u = universe()  # also stores the ApeWisdom snapshot (the forum fallback), blocked or not
                if blocked():
                    time.sleep(60)
                    continue
                sym = choose(u) if budget_left() > 0 else None
                if not sym:
                    time.sleep(spacing)
                    continue
                _tried[sym] = time.time()
                res = poll_symbol(sym)
                for _ in range(res["calls"]):
                    _calls.append(time.time())
                fails = after_poll(sym, res, fails)
                time.sleep(error_pause(fails, spacing) if fails else spacing * max(1, res["calls"]))
            except Exception as e:  # noqa: BLE001 — the next round tries again
                _poller["error"] = str(e)[:200]
                time.sleep(60)
    finally:
        with _lock:
            _poller["on"] = False
        store.close()


def status() -> dict:
    _db()
    r = store.one("SELECT COUNT(*) AS n, MIN(at) AS first FROM social_msg") or {}
    p = store.one("SELECT COUNT(*) AS n, MAX(last_poll) AS last FROM social_poll") or {}
    return {"polling": bool(_poller["on"]), "symbols": p.get("n") or 0, "msgs": r.get("n") or 0, "first_at": r.get("first"),
            "last_poll": p.get("last"), "calls_last_hour": BUDGET_PER_HOUR - budget_left(), "budget_per_hour": BUDGET_PER_HOUR,
            "universe": len(_poller["universe"]), "error": _poller["error"], "off": connector_off(),
            "blocked_until": _poller["blocked_until"] if blocked() else None}
