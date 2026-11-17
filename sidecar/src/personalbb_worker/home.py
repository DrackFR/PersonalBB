"""HOME: the start-of-day screen — one aggregation route over what the worker already knows.

    GET /api/home?sections=pnl,alerts,calendar,news&tickers=PETR4,AAPL.US&since=2026-11-16T21:40:00Z&today=2026-11-17&lang=pt

Four sections, each built from an existing module (nothing here re-implements their logic) and each independent: one
failing or empty never blanks the others, and the UI may ask for a single section (`sections=`) so every card fills in
as soon as its own data is ready.

  pnl       ledger.positions(): market value, unrealized and realized P&L, income, the last session's move. Prices are
            the ones the worker already holds (price_bar, what LEDGER/PORT show): HOME never fetches on its own.
  alerts    what fired since `since` (the UI passes the last time the app was seen; default: the last 24 h, never more
            than 30 days): ALRT filings first seen after it (alerts.items) and SALT triggers (salt.listing).
  calendar  today's official BR/US economic events (econcal.h_calendar) and the earnings dates of the next 7 days for
            the watch list and the held securities (events.h_ern).
  news      the NEWS feed of the last 24 h (newsfeed.feed), ranked by the stored AI relevance verdicts when there are
            any (aidocs news_ai: read only, no model call here), else alerts, then stories carried by more outlets.

`tickers` is the W lists the UI sends; without it the watch set the UI last synced to ALRT (alert_watch) is used, which
is what ASK reads. Every section answers {state: ok|empty|error, reason?, …}: `reason` is a code the UI words in its own
language (no_ledger, no_prices, no_watch, none_new, no_events, no_stories, error); `error` carries the module's message.

The route is classified personal in ai_exposure.py (the ledger, the watch list and the alert log are the user's own):
ASK reads it only with the opt-in, and "HOME" is in ai.PERSONAL_FNS. It makes no model call and writes nothing.
"""

import contextvars
import math
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from . import alerts, ledger, store
from .net import now_iso

SECTIONS = ("pnl", "alerts", "calendar", "news")
DEFAULT_SINCE_HOURS = 24
MAX_SINCE_DAYS = 30
EARNINGS_DAYS = 7
MAX_EARNINGS_TICKERS = 30
NEWS_HOURS = 24
NEWS_SHOWN = 6
EVENTS_SHOWN = 8
EARNINGS_SHOWN = 10
ALERTS_SHOWN = 8
TICKER_RX = re.compile(r"^[A-Z0-9][A-Z0-9.\-^=]{0,24}$")


# ------------------------------------------------------------------ helpers

def _num(x) -> float | None:
    """A finite number or None (never NaN/inf in the answer)."""
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) else None


def _tickers(raw) -> list[str]:
    out: list[str] = []
    for t in re.split(r"[,\s;]+", str(raw or "").upper()):
        if t and TICKER_RX.match(t) and t not in out:
            out.append(t)
    return out[:80]


def _parse_since(raw: str | None, now: datetime) -> tuple[datetime, str]:
    """(instant, source): the UI's last-seen time, clamped to the last MAX_SINCE_DAYS; else the last 24 h."""
    floor = now - timedelta(days=MAX_SINCE_DAYS)
    default = now - timedelta(hours=DEFAULT_SINCE_HOURS)
    if raw:
        try:
            t = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
            t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
            t = t.astimezone(timezone.utc)
            if t <= now:
                return (floor, "clamped") if t < floor else (t, "client")
        except ValueError:
            pass
    return default, "default"


def _at(iso: str | None) -> datetime | None:
    try:
        t = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


class _Ctx:
    """What the four sections share for one request: the watch set, today, and the ledger replay (done once)."""

    def __init__(self, q: dict):
        self.now = datetime.now(timezone.utc)
        try:
            self.today = date.fromisoformat(q["today"]) if q.get("today") else None
        except ValueError:
            self.today = None
        if self.today is None:
            from . import salt
            self.today = date.fromisoformat(salt.today_brt(self.now))
        self.lang = "en" if str(q.get("lang") or "").lower() == "en" else "pt"
        self.since, self.since_source = _parse_since(q.get("since"), self.now)
        asked = _tickers(q.get("tickers"))
        self.watch_given = bool(asked)
        self._asked = asked
        self._lock = threading.Lock()
        self._ledger: dict | None = None
        self._watch: list[str] | None = None

    def ledger(self) -> dict:
        with self._lock:
            if self._ledger is None:
                self._ledger = ledger.positions()
            return self._ledger

    def watch(self) -> list[str]:
        """The W lists from the UI, else the set last synced to ALRT."""
        with self._lock:
            if self._watch is None:
                self._watch = self._asked or [w["ticker"] for w in alerts._watch()]
            return self._watch

    def held(self) -> list[str]:
        """The open positions' tickers; [] when the ledger cannot be replayed (the P&L card reports that, not these)."""
        try:
            return [p["ticker"] for p in self.ledger()["positions"] if abs(p.get("qty") or 0) > 1e-9]
        except Exception:  # noqa: BLE001
            return []


def _state(state: str, reason: str | None = None, **rest) -> dict:
    return {"state": state, "reason": reason, **rest}


# ------------------------------------------------------------------ pnl

def _prev_close(ticker: str, before: str) -> float | None:
    r = store.one("SELECT close FROM price_bar WHERE ticker=? AND date<? AND close>0 ORDER BY date DESC LIMIT 1", (ticker, before))
    return _num(r["close"]) if r else None


def pnl(ctx: _Ctx) -> dict:
    """Portfolio P&L in BRL from the ledger (ledger.positions). Foreign positions are converted at the latest PTAX the
    ledger used for them, so the currency leg of their P&L is not included (`fx_note`)."""
    n = (store.one("SELECT COUNT(*) AS n FROM ledger_txn") or {"n": 0})["n"]
    if not n:
        return _state("empty", "no_ledger")
    led = ctx.ledger()
    rate = lambda cur: 1.0 if (cur or "BRL").upper() == "BRL" else _num(((led.get("fx") or {}).get((cur or "").upper()) or {}).get("rate"))  # noqa: E731
    realized, realized_ok = 0.0, True
    for p in led["positions"]:
        r = rate(p.get("currency"))
        if not p.get("realized"):
            continue
        if r is None:
            realized_ok = False
        else:
            realized += p["realized"] * r
    base = {"realized": realized if realized_ok else None, "income": _num(led.get("income")), "entries": n,
            "market_value_reason": led.get("market_value_reason")}
    open_ = [p for p in led["positions"] if abs(p.get("qty") or 0) > 1e-9]
    if not open_:
        return _state("empty", "no_open_positions", **base)
    rows, unpriced, unconverted = [], [], []
    for p in open_:
        if "mv" not in p:
            unpriced.append(p["ticker"])
            continue
        fx = _num(p.get("fx_rate"))
        if fx is None or _num(p.get("mv_brl")) is None:
            unconverted.append(p["ticker"])
            continue
        cost, unreal, mv = p["cost"] * fx, p["unrealized"] * fx, p["mv_brl"]
        prev = _prev_close(p["ticker"], p["last_date"])
        day = p["qty"] * (p["last"] - prev) * fx if prev else None
        rows.append({"ticker": p["ticker"], "account": p["account"], "currency": (p.get("currency") or "BRL").upper(),
                     "qty": _num(p["qty"]), "last": _num(p["last"]), "last_date": p["last_date"], "mv": _num(mv), "cost": _num(cost),
                     "unrealized": _num(unreal), "unrealized_pct": _num(unreal / cost) if cost else None,
                     "day": _num(day), "day_pct": _num(p["last"] / prev - 1) if prev else None})
    if not rows:
        return _state("empty", "no_prices", held=[p["ticker"] for p in open_][:60], unpriced=unpriced, unconverted=unconverted, **base)
    mv = sum(r["mv"] for r in rows)
    cost = sum(r["cost"] for r in rows)
    unreal = sum(r["unrealized"] for r in rows)
    with_day = [r for r in rows if r["day"] is not None]
    day = sum(r["day"] for r in with_day) if with_day else None
    day_base = sum(r["mv"] - r["day"] for r in with_day) if with_day else 0
    for r in rows:
        r["weight"] = _num(r["mv"] / mv) if mv else None
    rows.sort(key=lambda r: -(r["mv"] or 0))
    dates = sorted(r["last_date"] for r in rows)
    foreign = sorted({r["currency"] for r in rows} - {"BRL"})
    return _state("ok", None, **base, base_currency="BRL", market_value=_num(mv), cost=_num(cost), unrealized=_num(unreal),
                  unrealized_pct=_num(unreal / cost) if cost else None, day=_num(day),
                  day_pct=_num(day / day_base) if day is not None and day_base else None,
                  day_covered=len(with_day), priced=len(rows), open=len(open_), held=[p["ticker"] for p in open_][:60],
                  unpriced=unpriced, unconverted=unconverted,
                  asof=dates[-1], oldest=dates[0], positions=rows[:12],
                  movers=sorted(with_day, key=lambda r: -abs(r["day"]))[:3],
                  fx_note=bool(foreign), foreign=foreign)


# ------------------------------------------------------------------ alerts

def alerts_since(ctx: _Ctx) -> dict:
    """ALRT filings first seen, and SALT triggers fired, after ctx.since."""
    from . import salt
    since = ctx.since
    watch = alerts._watch()
    filings, total_unread = [], 0
    if watch:
        d = alerts.items(limit=500)
        total_unread = d["unread_count"]
        for r in d["items"]:
            at = _at(r["first_seen_at"])
            if r["backfill"] or at is None or at <= since:
                continue
            filings.append({"id": r["id"], "ticker": r["ticker"], "company": r["company"], "source": r["source"],
                            "category": r["category"], "type": r["type"], "subject": r["subject"], "delivered": r["delivered"],
                            "link": r["link"], "importance": r["importance"], "read": r["read"], "seen_at": r["first_seen_at"]})
    filings.sort(key=lambda r: r["seen_at"], reverse=True)
    filings.sort(key=lambda r: r["importance"] != "high")
    trig_all = salt.listing(days=MAX_SINCE_DAYS + 1, limit=500)
    triggers = [{"id": t["id"], "ticker": t["ticker"], "kind": t["kind"], "message": t["message"], "at": t["at"],
                 "link": t.get("link"), "acked": t["acked"]}
                for t in trig_all["triggers"] if (a := _at(t["at"])) is not None and a > since]
    out = dict(since=since.isoformat(timespec="seconds"), since_source=ctx.since_source, watch=len(watch),
               rules=len(trig_all["rules"]), unread_total=total_unread, unacked_total=trig_all["unacked_count"],
               filings=filings[:ALERTS_SHOWN], filings_total=len(filings), triggers=triggers[:ALERTS_SHOWN],
               triggers_total=len(triggers), high=sum(1 for f in filings if f["importance"] == "high"))
    if not watch and not trig_all["rules"]:
        return _state("empty", "no_watch", **out)
    if not filings and not triggers:
        return _state("empty", "none_new", **out)
    return _state("ok", None, **out)


# ------------------------------------------------------------------ calendar

def _econ(ctx: _Ctx) -> dict:
    from . import econcal
    d = econcal.h_calendar({"from": ctx.today.isoformat(), "to": ctx.today.isoformat(), "region": "ALL"})
    evs = [e for e in d["events"] if e.get("date") == ctx.today.isoformat()]
    evs.sort(key=lambda e: (-(e.get("importance") or 0), e.get("at") or ""))
    keep = ("key", "at", "date", "country", "title", "importance", "ref", "time_known", "prior", "actual", "consensus", "cmd")
    shown = [{k: e.get(k) for k in keep} for e in evs[:EVENTS_SHOWN]]
    shown.sort(key=lambda e: e["at"] or "")
    errs = sorted({str(v["error"]) for v in (d.get("sources") or {}).values() if v.get("error")})
    needs_key = ["fred"] if any("FRED_API_KEY" in e for e in errs) else []  # the US agenda needs it (SOURCES)
    return _state("ok" if shown else "empty", None if shown else "no_events", items=shown, total=len(evs), fixture=bool(d.get("fixture")),
                  source_errors=errs[:3], needs_key=needs_key)


def _earnings(ctx: _Ctx) -> dict:
    from . import events
    watch, held = ctx.watch(), ctx.held()
    pool = [t for t in dict.fromkeys([*held, *watch]) if alerts.market_of(t)][:MAX_EARNINGS_TICKERS]
    if not pool:
        return _state("empty", "no_watch", tickers=0)
    d = events.h_ern({"tickers": ",".join(pool), "days": str(EARNINGS_DAYS), "today": ctx.today.isoformat()})
    held_set, watch_set = set(held), set(watch)
    rows = [{"ticker": r["ticker"], "name": r.get("name"), "market": r.get("market"), "date": r["date"], "days": r["days"],
             "kind": r["kind"], "status": r.get("status"), "hour": r.get("hour"), "period": r.get("period"), "source": r.get("source"),
             "held": r["ticker"] in held_set, "watch": r["ticker"] in watch_set}
            for r in d["rows"] if r["days"] >= 0]
    rows.sort(key=lambda r: (r["date"], not r["held"], r["ticker"]))
    out = dict(tickers=len(pool), items=rows[:EARNINGS_SHOWN], total=len(rows), skipped=len(d.get("errors") or {}), days=EARNINGS_DAYS)
    return _state("ok" if rows else "empty", None if rows else "no_earnings", **out)


def calendar(ctx: _Ctx) -> dict:
    """Today's economic events and the next week's earnings for the watch list and the holdings; the two halves
    fail apart (`econ.state` / `earnings.state` may be error while the other shows)."""
    halves = {}
    for name, fn in (("econ", _econ), ("earnings", _earnings)):
        try:
            halves[name] = fn(ctx)
        except Exception as e:  # noqa: BLE001 — a source down is that half's error, not the card's
            halves[name] = _state("error", "error", error=f"{type(e).__name__}: {e}"[:200])
    if all(h["state"] == "error" for h in halves.values()):
        return _state("error", "error", today=ctx.today.isoformat(), **halves, error=halves["econ"]["error"])
    ok = any(h["state"] == "ok" for h in halves.values())
    return _state("ok" if ok else "empty", None if ok else "no_events", today=ctx.today.isoformat(), **halves)


# ------------------------------------------------------------------ news

def news(ctx: _Ctx) -> dict:
    """The feed's last 24 h, top stories first. The AI verdicts are only read (never requested) from news_ai."""
    from . import ai, aidocs, newsfeed  # noqa: F401 — ai first: aidocs and ai import each other (the app imports ai first)
    feed = newsfeed.feed(hours=NEWS_HOURS, limit=120)
    groups = feed["groups"]
    if not groups:
        return _state("empty", "no_stories", hours=NEWS_HOURS, total=0)
    try:
        verdicts = aidocs._rank_known(aidocs._rank_db(), [g["key"] for g in groups], ctx.lang)
    except Exception:  # noqa: BLE001 — no ratings table yet / locked: the plain ranking below
        verdicts = {}
    mine = set(ctx.watch()) | set(ctx.held())
    rows = []
    for g in groups:
        v = verdicts.get(g["key"]) or {}
        score = v.get("score") if isinstance(v.get("score"), int) else None
        rows.append({"key": g["key"], "title": g["title"], "tr": v.get("tr") or None, "url": g["url"], "publisher": g["publisher"],
                     "when": g.get("published_at") or g.get("latest"), "score": score, "why": v.get("why") or None,
                     "alert": bool(g.get("alert")), "outlets": 1 + len(g.get("others") or []), "tickers": (g.get("tickers") or [])[:4],
                     "watch": bool(mine.intersection(g.get("tickers") or [])), "latest": g.get("latest") or ""})
    rows.sort(key=lambda r: (r["score"] or 0, r["watch"], r["alert"], r["outlets"], r["latest"]), reverse=True)
    ranked = sum(1 for r in rows if r["score"] is not None)
    for r in rows:
        r.pop("latest")
    return _state("ok", None, hours=NEWS_HOURS, items=rows[:NEWS_SHOWN], total=len(rows), ranked=ranked, by="ai" if ranked else "plain")


# ------------------------------------------------------------------ route

_BUILD = {"pnl": pnl, "alerts": alerts_since, "calendar": calendar, "news": news}


def _run(ctx: _Ctx, name: str, pooled: bool = False) -> dict:
    try:
        return _BUILD[name](ctx)
    except Exception as e:  # noqa: BLE001 — one section failing never blanks the screen
        return _state("error", "error", error=f"{type(e).__name__}: {e}"[:200])
    finally:
        if pooled:
            store.close()  # a pool thread's own sqlite connection


def h_home(q: dict) -> dict:
    """GET /api/home — the start-of-day screen: the P&L, what fired since the last visit, today's calendar and the top news.

    q: sections= pnl,alerts,calendar,news (default all); tickers= the W lists (default: the watch set synced to ALRT);
    since= ISO time the app was last seen (default 24 h ago, at most 30 days); today= YYYY-MM-DD; lang= pt|en
    """
    want = [s for s in re.split(r"[,\s]+", str(q.get("sections") or "").lower()) if s]
    bad = [s for s in want if s not in SECTIONS]
    if bad:
        raise ValueError(f"sections: {', '.join(SECTIONS)} / unknown: {', '.join(bad)}")
    names = [s for s in SECTIONS if not want or s in want]
    ctx = _Ctx(q)
    if len(names) == 1:
        out = {names[0]: _run(ctx, names[0])}
    else:
        with ThreadPoolExecutor(max_workers=len(names)) as pool:
            futs = {n: pool.submit(contextvars.copy_context().run, _run, ctx, n, True) for n in names}
        out = {n: f.result() for n, f in futs.items()}
    return {"generated_at": now_iso(), "today": ctx.today.isoformat(), "lang": ctx.lang, "sections": names, **out}


ROUTES_GET = [(r"^/api/home$", h_home)]
