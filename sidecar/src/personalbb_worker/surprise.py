"""SURP (ECSU): macro surprise monitor — actual vs the consensus known BEFORE the release, the history of surprises
per indicator, and how chosen assets moved around each release.

Point-in-time consensus. A consensus read today says nothing about what the market expected before a past release,
so the history is built forwards: a poller (every POLL_SECONDS, see start_poller) reads the CAL calendar
(econcal.h_calendar, Brazil + US with the market feeds: IBGE, BCB/Copom, FRED, Fed, the Focus median, TradingView's
forecast, ForexFactory's as cross-check) and, for every release whose cut-off is still ahead, stores each consensus
it carries in `surprise_consensus` (one row per release and source) with the capture time. A later capture replaces
an earlier one only while it is still strictly before the cut-off (minus GUARD_SECONDS for clock skew), so the row
always holds the LAST snapshot taken before the release; nothing is written into a snapshot once the release time
has passed, and a row whose capture time is not before the cut-off (a release rescheduled earlier) is ignored when
read. Cut-off = the published release time (UTC); without a published time, the start of the release day in the
country's time zone (BRT = UTC−3, no DST since 2019; US Eastern with DST; other countries UTC+14, the earliest).

Actual values are recorded the first time CAL shows one after the release (first print, never updated afterwards;
`actual_seen_at` says when). A FRED-derived actual whose period equals the previous release's is a series not yet
updated and is skipped until it changes; the prior such a row carries after the cut-off (one period too early) is
ignored too, neither stored nor taken as a revised prior.

Prior and revised prior. `prior` is the pre-release prior: each capture before the cut-off replaces it (the last value
seen before the release, like the consensus snapshots — a weekly row seen two weeks ahead first shows a prior that the
next release supersedes), and nothing overwrites it once the cut-off has passed (`prior_seen_at` says when it was
taken; a release first seen after its cut-off keeps the first prior seen then). After the cut-off a different prior —
TradingView's `previous` is already the revised figure — or a source's own `revised` (FXStreet) is stored apart in
`prior_revised` (+ unit, `prior_revised_seen_at`), latest wins.

Backfill, labelled by origin (never the current consensus used as a past one):
* backfill:focus — Focus median (BCB Olinda) for the IPCA of the reference month (ExpectativaMercadoMensais) and the
  Selic at each Copom meeting (ExpectativasMercadoSelic), as of the latest survey date already PUBLIC before the
  release: a survey date d is taken as published on the first business day of the following week at 08:30 BRT
  (the weekly Focus report), so the Tuesday IPCA and the Wednesday Copom use the previous Friday's median. Actuals:
  SGS 433 for the IPCA month, the Copom statement (or SGS 432 the day after the decision) for the Selic.
* backfill:tradingview — the forecast field TradingView's calendar still shows for past weeks (with its actual). It
  is the source's archived figure, not one this terminal saw before the release; the UI says so.

Surprise of release i of an indicator: s_i = actual_i − consensus_i (consensus by source preference Focus →
TradingView → ForexFactory; only when the units agree). Standardised: z_i = s_i / sd(s_1 … s_{i−1}), the sample
standard deviation (n−1) of that indicator's EARLIER surprises only (no look-ahead), null with fewer than MIN_N
earlier surprises or sd = 0.

Asset reaction (association only, no causal claim). Daily: from the last close before the release to the first
close after it (d0) and to the second close after it (d1); returns in % (Ibovespa, PTAX, S&P 500, extra tickers) or
changes in bp (DI1 rate, US 10-year yield). Closing times are assumptions per asset (ASSETS). Intraday (recent
releases only, where CHART has 5-minute bars): last bar ending before the release → +30 and +60 minutes.
"""

import json
import math
import re
import sqlite3
import threading
import time
import traceback
import unicodedata
from datetime import date, datetime, timedelta, timezone

from . import config, store
from .net import SourceError

SOURCE = "SURP"
POLL_SECONDS = 15 * 60
START_DELAY = 150      # seconds after boot (the UI's first burst and CAL's own caches go first)
GUARD_SECONDS = 60     # a snapshot must be at least this far before the cut-off
WINDOW_BACK, WINDOW_AHEAD = 10, 14  # days of CAL read on each capture (back: actuals of recent releases)
MIN_N = 8              # earlier surprises needed for the standardised surprise
STALE_AFTER = 45       # days: a Focus survey older than this before the release is not used as its consensus
SOURCE_ORDER = ("Focus", "TradingView", "ForexFactory")
KINDS = ("release", "decision")  # CAL kinds that have an actual to compare (not minutes, surveys, holidays)
FOCUS_PUBLISH = "08:30"  # BRT, first business day of the week after the survey date (weekly Focus report)

SCHEMA = """
CREATE TABLE IF NOT EXISTS surprise_release (
  rid TEXT PRIMARY KEY,          -- <indicator>@<date>
  indicator TEXT NOT NULL,       -- BR:IPCA, US:CPI (CAL key) or US:tv:<title slug> (market-calendar row)
  country TEXT NOT NULL,
  title_pt TEXT, title_en TEXT,
  date TEXT NOT NULL,            -- release day as CAL lists it
  release_at TEXT,               -- UTC ISO; NULL = time not published
  cutoff_at TEXT NOT NULL,       -- snapshots count only when taken strictly before this (UTC ISO)
  ref TEXT, importance INTEGER, cal_id TEXT,
  actual REAL, actual_unit TEXT, actual_period TEXT, actual_source TEXT, actual_seen_at TEXT, actual_origin TEXT,
  prior REAL, prior_unit TEXT,
  first_seen TEXT NOT NULL, last_seen TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_surprise_release_ind ON surprise_release(indicator, date);
CREATE TABLE IF NOT EXISTS surprise_consensus (
  rid TEXT NOT NULL,
  source TEXT NOT NULL,          -- Focus | TradingView | ForexFactory
  value REAL NOT NULL,
  unit TEXT,
  captured_at TEXT NOT NULL,     -- capture: last snapshot before the cut-off; backfill: import time
  first_captured_at TEXT NOT NULL,
  n_captures INTEGER NOT NULL,
  origin TEXT NOT NULL,          -- capture | backfill:focus | backfill:tradingview
  asof TEXT,                     -- date of the source's figure (Focus survey date), when it has one
  detail TEXT,
  PRIMARY KEY (rid, source)
);
"""

# Columns added after SURP's first schema (schema.CATALOGUE "surprise_release.<col>"); literal statements so
# schema.py's source scan reads them.
ADDED_COLUMNS = (
    ("prior_seen_at", "ALTER TABLE surprise_release ADD COLUMN prior_seen_at TEXT"),
    ("prior_revised", "ALTER TABLE surprise_release ADD COLUMN prior_revised REAL"),
    ("prior_revised_unit", "ALTER TABLE surprise_release ADD COLUMN prior_revised_unit TEXT"),
    ("prior_revised_seen_at", "ALTER TABLE surprise_release ADD COLUMN prior_revised_seen_at TEXT"),
    ("relevance", "ALTER TABLE surprise_release ADD COLUMN relevance INTEGER"),
)

_tls = threading.local()
_write = threading.Lock()
_state: dict = {"poller": False, "last_run": None, "last_error": None, "last_stats": None, "backfill": {}}


def _db():
    conn = store.db()
    if getattr(_tls, "conn", None) is not conn:
        conn.executescript(SCHEMA)
        have = {r[1] for r in conn.execute("PRAGMA table_info(surprise_release)")}
        for col, ddl in ADDED_COLUMNS:
            if col not in have:
                try:
                    conn.execute(ddl)
                except sqlite3.OperationalError as e:  # another thread added it first
                    if "duplicate column" not in str(e).lower():
                        raise
        conn.commit()
        _tls.conn = conn
    return conn


# ------------------------------------------------------------------ time helpers (pure)

def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def local_to_utc(d: date, hhmm: str, tz: str) -> datetime:
    """A wall-clock time in BRT (UTC−3), ET (US Eastern, DST) or UTC as an aware UTC datetime."""
    from .econcal import us_eastern_offset
    h, m = map(int, hhmm.split(":"))
    off = {"BRT": 3, "UTC": 0}.get(tz)
    if off is None:
        off = us_eastern_offset(d) if tz == "ET" else 0
    return datetime(d.year, d.month, d.day, h, m, tzinfo=timezone.utc) + timedelta(hours=off)


def cutoff_at(e: dict) -> str:
    """When a snapshot of this release stops counting as pre-release (UTC ISO)."""
    if e.get("at"):
        return _iso(_parse(e["at"]))
    d = date.fromisoformat(e["date"])
    if e.get("country") == "BR":
        return _iso(local_to_utc(d, "00:00", "BRT"))
    if e.get("country") == "US":
        return _iso(local_to_utc(d, "00:00", "ET"))
    return _iso(datetime(d.year, d.month, d.day, tzinfo=timezone.utc) - timedelta(hours=14))


# ------------------------------------------------------------------ identities and units (pure)

def slug(text: str) -> str:
    s = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:60] or "x"


def indicator_id(e: dict) -> str:
    if e.get("key"):
        return f"{e['country']}:{e['key']}"
    title = e["title"][1] if isinstance(e.get("title"), (list, tuple)) else str(e.get("title") or "")
    return f"{e['country']}:tv:{slug(title)}"


def release_id(e: dict) -> str:
    return f"{indicator_id(e)}@{e['date']}"


def unit_of(v: dict | None) -> str | None:
    if not v:
        return None
    u = (v.get("unit") or "").strip()
    sc = v.get("scale")
    return f"{u} {sc}".strip() if sc else (u or None)


def _norm_unit(u: str | None) -> str:
    u = (u or "").strip()
    if u.startswith("%"):
        return "%"
    return u.replace("Δ", "").strip().lower()


def units_agree(a: str | None, b: str | None) -> bool:
    """Same unit up to the period label ("% a.m." = "% m/m" = "%") and the Δ prefix ("Δ mil" = "mil")."""
    return _norm_unit(a) == _norm_unit(b)


def official_unit(country: str, key: str) -> str | None:
    """Unit CAL gives the values of an official row (econcal), to convert archived market values into it."""
    from . import econcal
    from .sources import bcb
    if country == "BR":
        if key == "COPOM":
            return "% a.a."
        spec = next((v for v in econcal.BR_RELEASES.values() if v[0] == key), None)
        if spec and spec[4] and spec[4].startswith("SGS:"):
            return (bcb.CATALOG.get(spec[4][4:]) or (None, None))[1]
        return None
    if country == "US":
        if key == "FOMC":
            return econcal.UNITS.get("FRED:DFEDTARU")
        spec = next((v for v in econcal.US_RELEASES.values() if v[0] == key), None)
        if not spec or not spec[5]:
            return None
        series, transform = spec[5], spec[6]
        if transform == "mom":
            return "% m/m"
        base = econcal.UNITS.get(series)
        if transform == "diff":
            return f"Δ {base or ''}".strip()
        return base
    return None


# ------------------------------------------------------------------ capture (pure over a connection)

def _consensus_values(e: dict) -> list[dict]:
    """The consensus figures a CAL row carries: its consensus (Focus / TradingView / ForexFactory) and FF's xcheck."""
    out = []
    for v in (e.get("consensus"), e.get("xcheck")):
        if not v or v.get("value") is None:
            continue
        src = str(v.get("source") or e.get("source") or "?").split(" + ")[0]
        if any(o["source"] == src for o in out):
            continue
        detail = None
        if v.get("resp") or v.get("date"):
            detail = json.dumps({k: v.get(k) for k in ("resp", "date") if v.get(k) is not None})
        out.append({"source": src, "value": float(v["value"]), "unit": unit_of(v), "asof": v.get("date"), "detail": detail})
    return out


def _num(v) -> float | None:
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def _upsert_release(conn, e: dict, now: str, stale: bool = False) -> tuple[str, str]:
    """Insert or refresh a release row. The prior follows the module docstring: replaced by every capture before the
    cut-off, frozen after it; a later different prior (or the source's `revised`) goes to prior_revised. `stale`: the
    row's actual is the previous release's (series not updated yet), so after the cut-off its prior is one period too
    early and is neither stored nor taken as a revision."""
    rid, ind, cut = release_id(e), indicator_id(e), cutoff_at(e)
    title = e.get("title") or ["", ""]
    prior = e.get("prior") or {}
    pv, pu = _num(prior.get("value")), unit_of(prior)
    old = conn.execute("SELECT prior, prior_unit FROM surprise_release WHERE rid=?", (rid,)).fetchone()
    pre = now < cut
    if stale and not pre:
        pv, pu = None, None
    conn.execute(
        "INSERT INTO surprise_release (rid, indicator, country, title_pt, title_en, date, release_at, cutoff_at, ref, importance, "
        "cal_id, prior, prior_unit, prior_seen_at, first_seen, last_seen, relevance) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(rid) DO UPDATE SET title_pt=excluded.title_pt, title_en=excluded.title_en, release_at=excluded.release_at, "
        "cutoff_at=excluded.cutoff_at, ref=COALESCE(excluded.ref, ref), importance=excluded.importance, cal_id=excluded.cal_id, "
        "last_seen=excluded.last_seen, relevance=COALESCE(excluded.relevance, relevance)",
        (rid, ind, e["country"], title[0], title[1], e["date"], _iso(_parse(e["at"])) if e.get("at") else None, cut, e.get("ref"),
         e.get("importance"), e.get("id"), pv, pu, now if pv is not None else None, now, now, e.get("relevance")))
    if old is None:
        return rid, cut
    if pv is not None and (pre or old["prior"] is None):
        # before the release: the latest prior seen is the pre-release prior; after it, only an empty one is filled
        conn.execute("UPDATE surprise_release SET prior=?, prior_unit=?, prior_seen_at=? WHERE rid=?", (pv, pu, now, rid))
    elif pv is not None and not pre and old["prior"] is not None and (abs(pv - old["prior"]) > 1e-9 or pu != old["prior_unit"]):
        conn.execute("UPDATE surprise_release SET prior_revised=?, prior_revised_unit=?, prior_revised_seen_at=? WHERE rid=?",
                     (pv, pu, now, rid))
    rev = e.get("revised") or {}
    rv = _num(rev.get("value"))
    if rv is not None and not pre:
        conn.execute("UPDATE surprise_release SET prior_revised=?, prior_revised_unit=?, prior_revised_seen_at=? WHERE rid=?",
                     (rv, unit_of(rev), now, rid))
    return rid, cut


def _previous_actual_period(conn, indicator: str, day: str) -> str | None:
    r = conn.execute("SELECT actual_period FROM surprise_release WHERE indicator=? AND date<? AND actual IS NOT NULL "
                     "ORDER BY date DESC LIMIT 1", (indicator, day)).fetchone()
    return r["actual_period"] if r else None


def record(conn, events: list[dict], now: datetime) -> dict:
    """Store the pre-release consensus snapshots and the first actuals of CAL rows seen at `now` (aware UTC)."""
    stats = {"releases": 0, "snapshots": 0, "kept": 0, "late": 0, "actuals": 0, "stale_actuals": 0}
    now_s = _iso(now)
    for e in events:
        if e.get("kind") not in KINDS or not e.get("date") or not e.get("country"):
            continue
        if not e.get("key") and not any(e.get(k) for k in ("consensus", "xcheck", "actual", "prior")):
            continue  # market-calendar row that never carries a figure (speeches, auctions without a forecast)
        a = e.get("actual")
        period = a.get("period") if a and a.get("value") is not None else None
        stale = bool(period) and period == _previous_actual_period(conn, indicator_id(e), e["date"])
        rid, cut = _upsert_release(conn, e, now_s, stale)
        stats["releases"] += 1
        before = now <= _parse(cut) - timedelta(seconds=GUARD_SECONDS)
        for c in _consensus_values(e):
            if not before:
                stats["late"] += 1
                continue
            old = conn.execute("SELECT captured_at, origin FROM surprise_consensus WHERE rid=? AND source=?", (rid, c["source"])).fetchone()
            if old and old["origin"] == "capture" and old["captured_at"] >= now_s:
                stats["kept"] += 1
                continue
            conn.execute(
                "INSERT INTO surprise_consensus VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(rid, source) DO UPDATE SET value=excluded.value, "
                "unit=excluded.unit, captured_at=excluded.captured_at, n_captures=CASE WHEN origin='capture' THEN n_captures+1 ELSE 1 END, "
                "first_captured_at=CASE WHEN origin='capture' THEN first_captured_at ELSE excluded.first_captured_at END, "
                "origin='capture', asof=excluded.asof, detail=excluded.detail",
                (rid, c["source"], c["value"], c["unit"], now_s, now_s, 1, "capture", c["asof"], c["detail"]))
            stats["snapshots"] += 1
        if a and a.get("value") is not None and now >= _parse(cut):
            have = conn.execute("SELECT actual FROM surprise_release WHERE rid=?", (rid,)).fetchone()
            if have["actual"] is None:
                if stale:
                    stats["stale_actuals"] += 1  # the series has not been updated for this release yet
                    continue
                src = str(a.get("source") or e.get("source") or "").split(" + ")[0] or None
                conn.execute("UPDATE surprise_release SET actual=?, actual_unit=?, actual_period=?, actual_source=?, actual_seen_at=?, "
                             "actual_origin='capture' WHERE rid=?", (float(a["value"]), unit_of(a), period, src, now_s, rid))
                stats["actuals"] += 1
    conn.commit()
    return stats


def capture_once(now: datetime | None = None) -> dict:
    """One capture run over CAL (Brazil + US, official rows with the market feeds)."""
    from . import econcal
    now = now or now_utc()
    today = now.date()
    cal = econcal.h_calendar({"from": (today - timedelta(days=WINDOW_BACK)).isoformat(),
                              "to": (today + timedelta(days=WINDOW_AHEAD)).isoformat(), "region": "ALL", "feeds": "1"})
    if cal.get("fixture"):
        return {"skipped": "fixtures"}
    with _write:
        stats = record(_db(), cal["events"], now)
    stats["sources"] = {k: v.get("error") for k, v in (cal.get("sources") or {}).items() if v.get("error")}
    _state.update(last_run=_iso(now), last_stats=stats, last_error=None)
    return stats


def start_poller(interval: float = POLL_SECONDS) -> None:
    """Capture the CAL consensus every `interval` seconds (idempotent; off in fixtures mode)."""
    if config.MODE == "fixtures" or _state["poller"]:
        return
    _state["poller"] = True

    def loop():
        time.sleep(START_DELAY)
        while True:
            try:
                capture_once()
            except Exception as e:  # noqa: BLE001 — a failing source must not stop the poller
                _state["last_error"] = f"{type(e).__name__}: {e}"
                traceback.print_exc()
            time.sleep(interval)

    threading.Thread(target=loop, daemon=True, name="surprise-poller").start()


# ------------------------------------------------------------------ backfill (pure parts)

def focus_public_at(survey_day: str) -> datetime:
    """When a Focus survey date became public: first business day of the following week, 08:30 BRT."""
    from .econcal import first_business_day_of_week
    d = date.fromisoformat(survey_day)
    monday = d - timedelta(days=d.weekday()) + timedelta(days=7)
    return local_to_utc(first_business_day_of_week(monday), FOCUS_PUBLISH, "BRT")


def focus_asof(points: dict[str, dict], release_at: datetime) -> tuple[str, dict] | None:
    """(survey date, row) of the latest survey already public before the release, within STALE_AFTER days."""
    best = None
    for d in sorted(points):
        if focus_public_at(d) < release_at:
            best = d
    if best is None or (release_at.date() - date.fromisoformat(best)).days > STALE_AFTER:
        return None
    return best, points[best]


def store_backfill(conn, rel: dict, cons: dict | None, actual: dict | None, origin: str, now: datetime) -> dict:
    """Insert a past release with a dated consensus. Never replaces a captured snapshot nor an earlier backfill of the
    same source; an actual only fills an empty one. `rel`: CAL-like row (country, key or title, date, at, ref…)."""
    out = {"release": 0, "consensus": 0, "actual": 0}
    now_s = _iso(now)
    rid, cut = release_id(rel), cutoff_at(rel)
    if not conn.execute("SELECT 1 FROM surprise_release WHERE rid=?", (rid,)).fetchone():
        _upsert_release(conn, {**rel, "prior": None}, now_s)
        out["release"] = 1
    if cons and cons.get("value") is not None:
        cur = conn.execute("INSERT OR IGNORE INTO surprise_consensus VALUES (?,?,?,?,?,?,?,?,?,?)",
                           (rid, cons["source"], float(cons["value"]), cons.get("unit"), now_s, now_s, 1, origin,
                            cons.get("asof"), cons.get("detail")))
        out["consensus"] = cur.rowcount
    if actual and actual.get("value") is not None and now >= _parse(cut):
        cur = conn.execute("UPDATE surprise_release SET actual=?, actual_unit=?, actual_period=?, actual_source=?, actual_seen_at=?, "
                           "actual_origin=? WHERE rid=? AND actual IS NULL",
                           (float(actual["value"]), actual.get("unit"), actual.get("period"), actual.get("source"), now_s, origin, rid))
        out["actual"] = cur.rowcount
    return out


def _sum(a: dict, b: dict) -> dict:
    return {k: a.get(k, 0) + b.get(k, 0) for k in set(a) | set(b)}


# ------------------------------------------------------------------ backfill (loaders)

def _sgs_by_date(code: str, years: int) -> dict[str, float]:
    from .app import _series  # lazy: app imports this module
    s = _series(f"SGS:{code}", years)
    return {o["date"]: o["value"] for o in s.get("obs", []) if o.get("value") is not None}


IPCA_TITLE = "Índice Nacional de Preços ao Consumidor Amplo"


def _ipca_releases(lo: date, hi: date) -> list[dict]:
    from .sources import ibge
    out, d = [], lo
    while d <= hi:
        e = min(hi, d + timedelta(days=120))
        out += [r for r in ibge.releases(d, e) if r["title"] == IPCA_TITLE and r.get("ref_month")]
        d = e + timedelta(days=1)
    return list({r["id"]: r for r in out}.values())


def backfill_focus(years: int = 3, now: datetime | None = None) -> dict:
    """IPCA (monthly Focus median of the reference month) and Copom (Selic median per meeting), as of the survey public
    before each release. Actuals: SGS 433 / Copom statement or SGS 432."""
    from .sources import bcb_olinda as O, bcb_site
    from . import econcal
    now = now or now_utc()
    years = max(1, min(int(years), 10))
    lo, hi = now.date() - timedelta(days=365 * years), now.date()
    since = (lo - timedelta(days=STALE_AFTER + 10)).isoformat()
    stats, errors = {"release": 0, "consensus": 0, "actual": 0}, []
    # IPCA
    try:
        rels = [r for r in _ipca_releases(lo, hi) if _parse(r["at"]) < now]
        rows = O.focus("ExpectativaMercadoMensais", f"Indicador eq 'IPCA' and Data ge '{since}' and baseCalculo eq 0",
                       "Data,DataReferencia,Mediana,numeroRespondentes")
        by_ref: dict[str, dict[str, dict]] = {}
        for r in rows:
            by_ref.setdefault(r["DataReferencia"], {})[r["Data"]] = r
        actual = _sgs_by_date("433", years + 1)
        unit = official_unit("BR", "IPCA")
        with _write:
            conn = _db()
            for ev in econcal.ibge_events(rels):
                ref = ev.get("ref")
                hit = focus_asof(by_ref.get(ref, {}), _parse(ev["at"]))
                cons = None
                if hit:
                    d, row = hit
                    cons = {"source": "Focus", "value": row["Mediana"], "unit": "% a.m.", "asof": d,
                            "detail": json.dumps({"resp": row.get("numeroRespondentes"), "public_at": _iso(focus_public_at(d))})}
                key = f"{ev['ref_year']}-{ev['ref_month']:02d}-01"
                act = {"value": actual[key], "unit": unit, "period": key, "source": "SGS 433"} if key in actual else None
                stats = _sum(stats, store_backfill(conn, ev, cons, act, "backfill:focus", now))
            conn.commit()
    except (SourceError, ValueError, KeyError, LookupError) as e:
        errors.append(f"IPCA: {e}")
    # Copom
    try:
        y = now.year
        notices = [n for n in bcb_site.calendar_notices(limit=4 + 2 * years) if y - years <= n["year"] <= y]
        cals = []
        for n in notices:
            meetings = bcb_site.parse_meetings(bcb_site.notice_text(n["number"]), n["year"])
            cals.append({**n, "meetings": [(a.isoformat(), b.isoformat()) for a, b in meetings]})
        try:
            sts = bcb_site.statements(min(60, 8 * years + 4))
        except SourceError:
            sts = []
        rows = O.focus("ExpectativasMercadoSelic", f"Data ge '{since}' and baseCalculo eq 0", "Data,Reuniao,Mediana,numeroRespondentes")
        by_meeting: dict[str, dict[str, dict]] = {}
        for r in rows:
            by_meeting.setdefault(r["Reuniao"], {})[r["Data"]] = r
        selic = _sgs_by_date("432", years + 1)
        with _write:
            conn = _db()
            for ev in econcal.copom_events(cals, sts):
                if ev["key"] != "COPOM" or _parse(ev["at"]) >= now or ev["date"] < lo.isoformat():
                    continue
                hit = focus_asof(by_meeting.get(ev["ref"], {}), _parse(ev["at"]))
                cons = None
                if hit:
                    d, row = hit
                    cons = {"source": "Focus", "value": row["Mediana"], "unit": "% a.a.", "asof": d,
                            "detail": json.dumps({"resp": row.get("numeroRespondentes"), "public_at": _iso(focus_public_at(d))})}
                act = None
                if ev.get("actual"):
                    act = {"value": ev["actual"]["value"], "unit": "% a.a.", "period": ev["date"], "source": "Comunicado Copom"}
                else:
                    nxt = (date.fromisoformat(ev["date"]) + timedelta(days=1)).isoformat()
                    later = sorted(k for k in selic if k >= nxt)
                    if later and (date.fromisoformat(later[0]) - date.fromisoformat(nxt)).days <= 5:
                        act = {"value": selic[later[0]], "unit": "% a.a.", "period": later[0], "source": "SGS 432"}
                stats = _sum(stats, store_backfill(conn, ev, cons, act, "backfill:focus", now))
            conn.commit()
    except (SourceError, ValueError, KeyError, LookupError) as e:
        errors.append(f"Copom: {e}")
    return {**stats, "errors": errors}


def backfill_tradingview(weeks: int = 26, now: datetime | None = None) -> dict:
    """Past weeks of TradingView's calendar (Brazil + US): rows with an archived forecast AND an actual."""
    from . import globalcal
    now = now or now_utc()
    weeks = max(1, min(int(weeks), 104))
    end = now.date() - timedelta(days=1)
    start = end - timedelta(days=7 * weeks)
    market, status = globalcal.load(("BR", "US"), start, end, now.date())
    stats = {"release": 0, "consensus": 0, "actual": 0}
    with _write:
        conn = _db()
        for m in market:
            if not m.get("at") or _parse(m["at"]) >= now or m.get("kind") != "release" or not m.get("consensus"):
                continue
            if "TradingView" not in str(m["consensus"].get("source")):
                continue  # ForexFactory rows of this week only: its forecast is not an archive
            key = _official_key(m)
            rel = {**m, "key": key}
            unit = official_unit(m["country"], key) if key else None
            cons = globalcal.convert(m["consensus"], unit)
            act = globalcal.convert(m.get("actual"), unit)
            stats = _sum(stats, store_backfill(
                conn, rel, {"source": "TradingView", "value": cons["value"], "unit": unit_of(cons), "asof": None,
                            "detail": json.dumps({"archive": True})},
                {**act, "unit": unit_of(act), "source": "TradingView"} if act else None, "backfill:tradingview", now))
        conn.commit()
    errors = [f"{k}: {v['error']}" for k, v in status.items() if v.get("error")]
    return {**stats, "errors": errors}


def _official_key(m: dict) -> str | None:
    from .globalcal import OFFICIAL_MATCH
    for key, pat in OFFICIAL_MATCH.get(m["country"], {}).items():
        if re.match(rf"^(?:{pat})$", m["title"][1], re.I):
            return key
    return None


# ------------------------------------------------------------------ surprises (pure)

def pick_consensus(snaps: list[dict], cutoff: str) -> dict | None:
    """The consensus a release is compared with: valid snapshots only (captures strictly before the cut-off; dated
    backfills), by SOURCE_ORDER."""
    ok = [s for s in snaps if s["origin"] != "capture" or s["captured_at"] < cutoff]
    rank = {s: i for i, s in enumerate(SOURCE_ORDER)}
    ok.sort(key=lambda s: rank.get(s["source"], len(rank)))
    return ok[0] if ok else None


def sample_sd(xs: list[float]) -> float | None:
    if len(xs) < 2:
        return None
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def surprises(rows: list[dict], min_n: int = MIN_N) -> list[dict]:
    """Rows of one indicator, oldest first, each with `actual`, `actual_unit` and `consensus` ({value, unit} or None):
    adds s = actual − consensus (units must agree), z = s / sd(earlier s), n_prev and sd."""
    past: list[float] = []
    out = []
    for r in rows:
        c = r.get("consensus")
        s = None
        reason = None
        if r.get("actual") is None:
            reason = "no_actual"
        elif not c:
            reason = "no_consensus"
        elif not units_agree(r.get("actual_unit"), c.get("unit")):
            reason = "units"
        else:
            s = r["actual"] - c["value"]
        sd = sample_sd(past) if len(past) >= min_n else None
        z = s / sd if s is not None and sd else None
        out.append({**r, "s": s, "z": z, "n_prev": len(past), "sd": sd, "reason": reason})
        if s is not None:
            past.append(s)
    return out


def _snaps(conn, rids: list[str]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for i in range(0, len(rids), 500):
        chunk = rids[i:i + 500]
        for r in conn.execute(f"SELECT * FROM surprise_consensus WHERE rid IN ({','.join('?' * len(chunk))})", chunk):
            out.setdefault(r["rid"], []).append(dict(r))
    return out


def _row(r: dict, snaps: list[dict]) -> dict:
    c = pick_consensus(snaps, r["cutoff_at"])
    valid = [s for s in snaps if s["origin"] != "capture" or s["captured_at"] < r["cutoff_at"]]
    return {**r, "consensus": c, "consensus_all": valid, "invalid_snapshots": len(snaps) - len(valid)}


def history(conn, indicator: str) -> list[dict]:
    rels = [dict(r) for r in conn.execute("SELECT * FROM surprise_release WHERE indicator=? ORDER BY COALESCE(release_at, cutoff_at)",
                                          (indicator,))]
    snaps = _snaps(conn, [r["rid"] for r in rels])
    return surprises([_row(r, snaps.get(r["rid"], [])) for r in rels])


# ------------------------------------------------------------------ asset reaction (pure)

# key -> label pt, label en, price ids tried in order (app /api/prices ids), kind (ret % | bp), close (hh:mm, tz), intraday id
ASSETS = {
    "IBOV": ("Ibovespa", "Ibovespa", ("IBOV.IDX", "^BVSP.YF"), "ret", ("17:00", "BRT"), "^BVSP.YF"),
    "USDBRL": ("Dólar PTAX venda (fixing 13h)", "USD/BRL PTAX ask (13:00 fixing)", ("USDBRL.FX",), "ret", ("13:00", "BRT"), "BRL=X.YF"),
    "DI1": ("DI1 janeiro seguinte (≥ 6 meses, taxa)", "DI1 next January (≥ 6 months, rate)", (), "bp", ("16:00", "BRT"), None),
    "SPX": ("S&P 500", "S&P 500", ("^GSPC.YF",), "ret", ("16:00", "ET"), "^GSPC.YF"),
    "UST10": ("Treasury 10 anos (yield)", "US 10-year yield", ("^TNX.YF",), "bp", ("15:00", "ET"), "^TNX.YF"),
}
DEFAULT_ASSETS = tuple(ASSETS)
INTRADAY_DAYS = 28  # 5-minute bars cover about a month back
INTRADAY_WINDOWS = (30, 60)


def change(c0: float, c1: float, kind: str) -> float | None:
    if kind == "bp":
        return (c1 - c0) * 100
    return (c1 / c0 - 1) * 100 if c0 else None


def daily_reaction(bars: list[tuple[str, float]], release_at: datetime, close: tuple[str, str], kind: str,
                   max_gap_days: int = 5) -> dict | None:
    """Last close at or before the release → first (d0) and second (d1) close after it. bars: (day, close), any order."""
    pts = sorted((local_to_utc(date.fromisoformat(d), close[0], close[1]), d, c) for d, c in bars if c is not None)
    before = [p for p in pts if p[0] <= release_at]
    after = [p for p in pts if p[0] > release_at]
    if not before or not after:
        return None
    base = before[-1]
    if (after[0][0].date() - release_at.date()).days > max_gap_days or (release_at.date() - base[0].date()).days > max_gap_days:
        return None
    out = {"base": base[1], "d0_day": after[0][1], "d0": change(base[2], after[0][2], kind), "d1_day": None, "d1": None}
    if len(after) > 1 and (after[1][0].date() - release_at.date()).days <= max_gap_days + 3:
        out.update(d1_day=after[1][1], d1=change(base[2], after[1][2], kind))
    return out


def intraday_reaction(bars: list[dict], release_ts: float, step: int, kind: str, windows=INTRADAY_WINDOWS) -> dict | None:
    """bars: {time (bar start, Unix s), close}. Base = close of the last bar ending at or before the release; each
    window = close of the last bar ending at or before release + w minutes (that bar must end after the release)."""
    done = sorted((b["time"] + step, b["close"]) for b in bars if b.get("close") is not None)
    before = [b for b in done if b[0] <= release_ts]
    if not before or release_ts - before[-1][0] > 3 * step:
        return None
    base = before[-1][1]
    out = {}
    for w in windows:
        upto = [b for b in done if release_ts < b[0] <= release_ts + w * 60]
        out[f"i{w}"] = change(base, upto[-1][1], kind) if upto else None
    return out if any(v is not None for v in out.values()) else None


def correlation(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    return sxy / math.sqrt(sxx * syy) if sxx > 0 and syy > 0 else None


def di1_contract(day: str) -> str:
    """DI1 'next January' for a session day: January of next year, or of the year after from July on (always at least
    six months to expiry, so the contract still prices the next policy moves)."""
    from .futures import symbol
    d = date.fromisoformat(day)
    return symbol("DI1", d.year + (2 if d.month >= 7 else 1), 1)


# ------------------------------------------------------------------ asset loaders

def _daily_bars(asset: str, years: int, errors: list) -> dict:
    """{'id': price id used, 'bars': [(day, close)]} or for DI1 {'by_contract': {sym: [(day, rate)]}}."""
    from .app import h_prices  # lazy
    spec = ASSETS.get(asset)
    ids = spec[2] if spec else (asset,)
    for pid in ids:
        try:
            d = h_prices({"years": str(years)}, pid)
            bars = [(b["date"], b.get("close")) for b in d.get("bars") or [] if b.get("close") is not None]
            if bars:
                return {"id": pid, "bars": bars, "sources": d.get("sources")}
            errors.append(f"{pid}: sem barras")
        except Exception as e:  # noqa: BLE001 — one missing asset must not hide the others
            errors.append(f"{pid}: {e}")
    return {"id": None, "bars": []}


def _di1_bars(symbols: set[str], errors: list) -> dict[str, list[tuple[str, float]]]:
    from . import futures
    out = {}
    for s in sorted(symbols):
        try:
            h = futures.contract_history(s)
            # brapi quotes DI1 rates as fractions (0.1359 = 13.59 % a.a.): kept in % so change(..., "bp") gives bp
            out[s] = [(b["date"], r * 100) for b in h["bars"]
                      if (r := b.get("rate") if b.get("rate") is not None else b.get("close")) is not None]
        except Exception as e:  # noqa: BLE001
            errors.append(f"{s}: {e}")
    return out


def _close_for(asset: str) -> tuple[str, str]:
    if asset in ASSETS:
        return ASSETS[asset][4]
    from . import markets
    r = markets.route(asset)
    if r is None:
        return ("17:00", "BRT")
    if r.market == "US":
        return ("16:00", "ET")
    return ("23:59", "UTC")


def reactions(rows: list[dict], assets: list[str], years: int, intraday: bool = True) -> list[dict]:
    """Per asset: label, kind, close assumption and one point per release with a reaction (s, z, d0, d1, i30, i60)."""
    from . import intraday as intra
    now = now_utc()
    out = []
    for a in assets:
        errors: list[str] = []
        spec = ASSETS.get(a)
        kind = spec[3] if spec else "ret"
        close = _close_for(a)
        pts = []
        used = None
        if a == "DI1":
            need = {di1_contract(r["date"]) for r in rows}
            by = _di1_bars(need, errors)
            used = ", ".join(sorted(by)) or None
        else:
            got = _daily_bars(a, years, errors)
            used = got["id"]
        ibars = None
        iid = spec[5] if spec else a
        if intraday and iid and any(r.get("release_at") and (now - _parse(r["release_at"])).days <= INTRADAY_DAYS for r in rows):
            try:
                ibars = intra.bars(iid, "5m", "1mo")
            except Exception as e:  # noqa: BLE001
                errors.append(f"intraday {iid}: {e}")
        for r in rows:
            at = _parse(r["release_at"] or r["cutoff_at"])
            bars = by.get(di1_contract(r["date"]), []) if a == "DI1" else got["bars"]
            d = daily_reaction(bars, at, close, kind)
            p = {"rid": r["rid"], "date": r["date"], "s": r.get("s"), "z": r.get("z"), "time_known": bool(r.get("release_at")),
                 **(d or {"d0": None, "d1": None})}
            if ibars and r.get("release_at") and (now - at).days <= INTRADAY_DAYS:
                ir = intraday_reaction(ibars.get("bars") or [], at.timestamp(), 300, kind)
                if ir:
                    p.update(ir)
            if a == "DI1":
                p["contract"] = di1_contract(r["date"])
            if any(p.get(k) is not None for k in ("d0", "d1", "i30", "i60")):
                pts.append(p)
        out.append({"key": a, "label": list(spec[:2]) if spec else [a, a], "kind": kind, "unit": "bp" if kind == "bp" else "%",
                    "close": f"{close[0]} {close[1]}", "price_id": used, "points": pts, "errors": errors})
    return out


def scatter_stats(points: list[dict], x: str, y: str) -> dict:
    pairs = [(p[x], p[y]) for p in points if p.get(x) is not None and p.get(y) is not None]
    xs, ys = [a for a, _ in pairs], [b for _, b in pairs]
    return {"n": len(pairs), "corr": correlation(xs, ys)}


# ------------------------------------------------------------------ handlers

def _capture_info(conn) -> dict:
    r = conn.execute("SELECT MIN(first_captured_at) AS start, COUNT(*) AS n, MAX(captured_at) AS last FROM surprise_consensus "
                     "WHERE origin='capture'").fetchone()
    b = conn.execute("SELECT origin, COUNT(*) AS n, MIN(r.date) AS first FROM surprise_consensus c JOIN surprise_release r USING(rid) "
                     "WHERE origin<>'capture' GROUP BY origin").fetchall()
    return {"start": r["start"], "snapshots": r["n"], "last_snapshot": r["last"], "poller": _state["poller"],
            "last_run": _state["last_run"], "last_error": _state["last_error"], "last_stats": _state["last_stats"],
            "backfill": {x["origin"]: {"n": x["n"], "first": x["first"]} for x in b}, "interval_s": POLL_SECONDS}


def _meta() -> dict:
    return {"min_n": MIN_N, "guard_s": GUARD_SECONDS, "source_order": list(SOURCE_ORDER),
            "formula": "s = atual − consenso; z = s / dp(s anteriores do indicador), dp amostral (n−1), só com ≥ min_n surpresas anteriores",
            "formula_en": "s = actual − consensus; z = s / sd(earlier surprises of the indicator), sample sd (n−1), only with ≥ min_n earlier surprises",
            "fixture": config.MODE == "fixtures"}


def h_overview(q):
    conn = _db()
    now = now_utc()
    today = now.date()
    back = int(q.get("days") or 30)
    rels = [dict(r) for r in conn.execute("SELECT * FROM surprise_release WHERE date>=? ORDER BY COALESCE(release_at, cutoff_at)",
                                          ((today - timedelta(days=max(1, min(back, 400)))).isoformat(),))]
    snaps = _snaps(conn, [r["rid"] for r in rels])
    rows = [_row(r, snaps.get(r["rid"], [])) for r in rels]
    ahead = [r for r in rows if _parse(r["cutoff_at"]) > now]
    upcoming = [r for r in ahead if r["consensus"]]
    # recent: standardise with each indicator's full history; only releases compared with a consensus
    recent = []
    for ind in sorted({r["indicator"] for r in rows if _parse(r["cutoff_at"]) <= now and r["consensus"]}):
        recent += [h for h in history(conn, ind) if h["date"] >= rels[0]["date"] and _parse(h["cutoff_at"]) <= now and h["consensus"]]
    recent.sort(key=lambda r: r.get("release_at") or r["cutoff_at"], reverse=True)
    inds = [dict(r) for r in conn.execute(
        "SELECT r.indicator, MAX(r.country) AS country, MAX(r.title_pt) AS title_pt, MAX(r.title_en) AS title_en, COUNT(*) AS n, "
        "SUM(r.actual IS NOT NULL) AS n_actual, MIN(r.date) AS first, MAX(r.date) AS last, MAX(r.importance) AS importance, "
        "SUM(EXISTS(SELECT 1 FROM surprise_consensus c WHERE c.rid=r.rid)) AS n_consensus FROM surprise_release r GROUP BY r.indicator "
        "ORDER BY n_consensus > 0 DESC, MAX(r.importance) DESC, r.indicator")]
    return {"upcoming": upcoming, "upcoming_without_consensus": len(ahead) - len(upcoming), "recent": recent, "indicators": inds,
            "capture": _capture_info(conn), "now": _iso(now), **_meta()}


def h_history(q):
    ind = (q.get("ind") or "").strip()
    if not ind:
        raise ValueError("ind= obrigatório (ex.: BR:IPCA, US:CPI) / ind= is required (e.g. BR:IPCA, US:CPI)")
    conn = _db()
    rows = history(conn, ind)
    if not rows:
        raise LookupError(f"sem divulgações registradas de {ind} / no recorded releases for {ind}")
    with_s = [r["s"] for r in rows if r["s"] is not None]
    return {"indicator": ind, "rows": rows, "n": len(rows), "n_surprise": len(with_s), "sd_all": sample_sd(with_s),
            "capture": _capture_info(conn), **_meta()}


def h_reaction(q):
    ind = (q.get("ind") or "").strip()
    if not ind:
        raise ValueError("ind= obrigatório (ex.: BR:IPCA, US:CPI) / ind= is required (e.g. BR:IPCA, US:CPI)")
    assets = [a.strip().upper() for a in (q.get("assets") or ",".join(DEFAULT_ASSETS)).split(",") if a.strip()][:8]
    if not assets:
        raise ValueError("assets= vazio / assets= is empty")
    for a in assets:
        if a not in ASSETS and not re.match(r"^[A-Z0-9._^=\-]{1,24}$", a):
            raise ValueError(f"ativo inválido: {a} / invalid asset: {a}")
    conn = _db()
    rows = [r for r in history(conn, ind) if r["s"] is not None and _parse(r["cutoff_at"]) <= now_utc()]
    if not rows:
        return {"indicator": ind, "assets": [], "n_releases": 0, **_meta(),
                "note": "nenhuma divulgação com surpresa calculada ainda / no release with a surprise yet"}
    years = max(1, min(10, (now_utc().date() - date.fromisoformat(rows[0]["date"])).days // 365 + 1))
    res = reactions(rows, assets, years, intraday=str(q.get("intraday") or "1") != "0")
    for a in res:
        a["stats"] = {f"{x}:{y}": scatter_stats(a["points"], x, y) for x in ("s", "z") for y in ("d0", "d1", "i30", "i60")}
    return {"indicator": ind, "assets": res, "n_releases": len(rows), **_meta(),
            "note": "associação estatística, sem afirmação de causalidade / statistical association, no causal claim"}


def p_capture(body):
    return capture_once()


def p_backfill(body):
    src = str(body.get("source") or "focus").lower()
    if src == "focus":
        out = backfill_focus(int(body.get("years") or 3))
    elif src == "tradingview":
        out = backfill_tradingview(int(body.get("weeks") or 26))
    else:
        raise ValueError("source must be focus or tradingview")
    _state["backfill"][src] = {"at": _iso(now_utc()), **{k: v for k, v in out.items() if k != "errors"}}
    return out


ROUTES_GET = [
    (r"^/api/surprise/overview$", h_overview),
    (r"^/api/surprise/history$", h_history),
    (r"^/api/surprise/reaction$", h_reaction),
]
ROUTES_POST = [
    (r"^/api/surprise/capture$", p_capture),
    (r"^/api/surprise/backfill$", p_backfill),
]
