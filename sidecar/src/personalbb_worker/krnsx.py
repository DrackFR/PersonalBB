"""KRNS AI — the 2026-11-17 extensions of the dashboard (krns.py keeps its first data set).

* The reading archive (table krns_reading): every text the listener scores is kept, and the policy statements each
  bank still publishes are read once, in the background, so the tone has a history (Fed: the FOMC calendar page;
  ECB: the monetary-policy decisions index; Copom: the BCB statements list; Bank of England: the Monetary Policy
  Summary page of each month that has one; Bank of Japan: the yearly "Statements on Monetary Policy" indexes).
* Tone history per bank (the listener's 45-day weighted tone, recomputed for every day of the archive) and the
  market's move after hawkish and after dovish statements (2-year Treasury, euro-area 2-year AAA yield, DI1 1 year,
  UK 5-year zero-coupon gilt yield — the Bank of England publishes no keyless 2-year series —, 2-year JGB).
* The redline: the latest policy statement against the one before, sentence by sentence (difflib), each change
  marked hawkish/dovish by the same lexicon; an AI explanation on click.
* Chokepoint transits (IMF PortWatch Daily_Chokepoints_Data).
* The signal strip: one compact tile per signal, in three parts so the screen fills as each answers.
* The brief: one AI call over the strip and the newest readings, on click, cached per day and language.

Everything here reads public sources only. Nothing invents a value: a missing figure stays None and a source that
failed is named in `errors`."""

import bisect
import difflib
import hashlib
import json
import re
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from . import ai, config, krns, macroseries, store
from .kvcache import cached
from .net import SourceError, get_bytes, now_iso
from .sources import bcb_site, boe, boj, ecb, fed

# ------------------------------------------------------------------ the reading archive

SCHEMA = """
CREATE TABLE IF NOT EXISTS krns_reading (
  key TEXT PRIMARY KEY,          -- the listener's item key: sha1(url)[:16], copom-<n> or copom-ata-<n>
  bank TEXT NOT NULL,            -- FED | ECB | BCB
  kind TEXT NOT NULL,            -- statement | minutes | speech | ...
  published_at TEXT NOT NULL,    -- UTC ISO
  title TEXT, url TEXT, speaker TEXT,
  net REAL, confidence REAL, stance TEXT, hits INTEGER,
  basis TEXT,                    -- text (the document was read) | summary (title and feed summary only)
  origin TEXT NOT NULL,          -- listener | backfill
  first_seen TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_krns_reading_bank ON krns_reading(bank, published_at);
"""

_tls = threading.local()
_write = threading.Lock()


def _db():
    conn = store.db()
    if getattr(_tls, "conn", None) is not conn:
        conn.executescript(SCHEMA)
        _tls.conn = conn
    return conn


def key_of(url: str) -> str:
    """The listener's key of a Fed/ECB document."""
    return hashlib.sha1(url.encode()).hexdigest()[:16]


def archive(items: list[dict], origin: str) -> int:
    """Keep scored readings. A reading of the full text is never replaced by one of the title and summary only."""
    rows = [it for it in items if it.get("key") and it.get("published_at") and it.get("bank") in krns.BANKS and it.get("net") is not None]
    if not rows:
        return 0
    now = now_iso()
    with _write:
        conn = _db()
        for it in rows:
            conn.execute(
                "INSERT INTO krns_reading(key, bank, kind, published_at, title, url, speaker, net, confidence, stance, hits, basis,"
                " origin, first_seen, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(key) DO UPDATE SET kind=excluded.kind, published_at=excluded.published_at, title=excluded.title,"
                " url=excluded.url, speaker=excluded.speaker, net=excluded.net, confidence=excluded.confidence, stance=excluded.stance,"
                " hits=excluded.hits, basis=excluded.basis, updated_at=excluded.updated_at"
                " WHERE excluded.basis = 'text' OR COALESCE(krns_reading.basis, '') != 'text'",
                (it["key"], it["bank"], it.get("kind") or "other", it["published_at"], (it.get("title") or "")[:300], it.get("url"),
                 it.get("speaker"), float(it["net"]), float(it.get("confidence") or 0), it.get("stance"), int(it.get("hits") or 0),
                 it.get("basis") or "summary", origin, now, now))
        conn.commit()
    return len(rows)


def readings(bank: str | None = None) -> list[dict]:
    """Archived readings, oldest first ([] when the database cannot be read or written yet)."""
    try:
        cur = _db().execute("SELECT * FROM krns_reading" + (" WHERE bank = ?" if bank else "") + " ORDER BY published_at",
                            (bank,) if bank else ())
        return [dict(r) for r in cur.fetchall()]
    except sqlite3.Error:
        return []


# ------------------------------------------------------------------ the statements each bank publishes

LIST_TTL = 6 * 3600
ECB_MOPO = "https://www.ecb.europa.eu/press/govcdec/mopo/{y}/html/index_include.en.html"
BACKFILL_N = {"FED": 44, "ECB": 24, "BCB": 28, "BOE": 24, "BOJ": 24}  # about five years of FOMC meetings, three of the others
PUBLISH_UTC = {"FED": "18:00:00", "ECB": "12:15:00", "BCB": "21:30:00", "BOE": "12:00:00", "BOJ": boj.PUBLISH_UTC}  # BOE: 11:00 in BST (boe.uk_noon_utc)
# BCB publishes after the local close: the market answers on the next session. Fed, ECB and BoE publish during theirs;
# the BoJ around noon JST, in the Tokyo lunch break (the MoF yield is an end-of-day value, so the day itself counts).
AFTER_CLOSE = {"FED": False, "ECB": False, "BCB": True, "BOE": False, "BOJ": False}
BOE_YEARS = 4              # MPS pages are looked for in this many calendar years (this one included)
BOE_PAST_TTL = 30 * 86400  # a closed year's list of announcements does not change
BOJ_YEARS = 4


def parse_fomc_statements(html: str) -> list[dict]:
    """FOMC statement pages linked from the Fed's calendar page, newest first."""
    days = sorted(set(re.findall(r"/newsevents/pressreleases/monetary(\d{8})a\.htm", html or "")), reverse=True)
    out = []
    for d in days:
        iso = f"{d[:4]}-{d[4:6]}-{d[6:]}"
        url = f"https://www.federalreserve.gov/newsevents/pressreleases/monetary{d}a.htm"
        out.append({"key": key_of(url), "bank": "FED", "kind": "statement", "speaker": "FOMC", "source": fed.SOURCE, "url": url,
                    "title": f"FOMC statement ({iso})", "date": iso, "published_at": f"{iso}T{PUBLISH_UTC['FED']}Z", "decision": 0})
    return out


def parse_ecb_statements(html: str) -> list[dict]:
    """ECB monetary-policy decision pages of one year's index, newest first."""
    seen, out = set(), []
    for path, ymd in re.findall(r'href="(/press/pr/date/\d{4}/html/ecb\.mp(\d{6})~[0-9a-f]+\.en\.html)"', html or ""):
        iso = f"20{ymd[:2]}-{ymd[2:4]}-{ymd[4:]}"
        if iso in seen:
            continue
        seen.add(iso)
        url = f"https://www.ecb.europa.eu{path}"
        out.append({"key": key_of(url), "bank": "ECB", "kind": "statement", "speaker": "ECB", "source": "ECB", "url": url,
                    "title": f"Monetary policy decisions ({iso})", "date": iso, "published_at": f"{iso}T{PUBLISH_UTC['ECB']}Z", "decision": 0})
    return sorted(out, key=lambda s: s["date"], reverse=True)


def copom_statements(rows: list[dict]) -> list[dict]:
    """bcb_site.statements rows → statements newest first, with the decision (+1 hike, −1 cut) from the Selic change."""
    st = sorted((r for r in rows if r.get("meeting") is not None and r.get("date")), key=lambda r: r["date"])
    out = []
    for i, r in enumerate(st):
        prev = st[i - 1].get("selic") if i else None
        chg = round((r["selic"] - prev) * 100) if r.get("selic") is not None and prev is not None else None
        n = int(r["meeting"])
        out.append({"key": f"copom-{n}", "bank": "BCB", "kind": "statement", "speaker": "Copom", "source": "BCB", "url": bcb_site.URL,
                    "title": r.get("title") or f"Copom {n}", "date": r["date"], "published_at": f"{r['date']}T{PUBLISH_UTC['BCB']}Z",
                    "meeting": n, "decision": 1 if chg and chg > 0 else -1 if chg and chg < 0 else 0, "selic": r.get("selic"), "chg_bp": chg})
    return out[::-1]


def boe_statements(pages: list[dict]) -> list[dict]:
    """boe.parse_mps rows → Monetary Policy Summaries newest first, one per announcement day. decision stays 0, as for
    the Fed and the ECB: the Summary itself says what the MPC voted for (the lexicon reads it); dir and rate from the
    title are kept for display."""
    seen, out = set(), []
    for p in sorted((p for p in pages if p and p.get("date")), key=lambda p: p["date"], reverse=True):
        if p["date"] in seen:
            continue
        seen.add(p["date"])
        out.append({"key": key_of(p["url"]), "bank": "BOE", "kind": "statement", "speaker": "MPC", "source": boe.SOURCE,
                    "url": p["url"], "title": p["title"], "date": p["date"],
                    "published_at": f"{p['date']}T{boe.uk_noon_utc(p['date'])}Z", "decision": 0, "dir": p.get("dir"),
                    "rate": p.get("rate")})
    return out


def boj_statements(rows: list[dict]) -> list[dict]:
    """boj.parse_statements rows (any number of yearly indexes) → statements newest first, one per meeting day."""
    seen, out = set(), []
    for r in sorted(rows, key=lambda r: r["date"], reverse=True):
        if r["date"] in seen:
            continue
        seen.add(r["date"])
        out.append({"key": key_of(r["url"]), "bank": "BOJ", "kind": "statement", "speaker": "BoJ", "source": boj.SOURCE,
                    "url": r["url"], "title": f"{r['title']} ({r['date']})", "date": r["date"],
                    "published_at": f"{r['date']}T{PUBLISH_UTC['BOJ']}Z", "decision": 0})
    return out


def _boe_month(year: int, month: int) -> dict | None:
    try:  # a pool thread: its own store connection, closed when done
        return boe.mps_page(year, month)
    finally:
        store.close()


def _boe_year(year: int) -> list[dict]:
    """The MPS pages of one year (every month asked, four at a time; a month without one answers 404). A failure other
    than 404 raises, so a half-read year is never cached."""
    today = date.today()
    months = [m for m in range(1, 13) if (year, m) <= (today.year, today.month)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        pages = list(pool.map(lambda m: _boe_month(year, m), months))
    return [p for p in pages if p]


def _boe_list() -> list[dict]:
    pages, errs = [], []
    this = date.today().year
    for y in range(this, this - BOE_YEARS, -1):
        try:
            got, _, _ = cached(f"krns:boe:mps:v1:{y}", LIST_TTL if y == this else BOE_PAST_TTL, lambda y=y: _boe_year(y))
            pages += got
        except SourceError as e:
            errs.append(str(e))
    if not pages and errs:
        raise SourceError(boe.SOURCE, errs[0])
    return boe_statements(pages)


def _boj_list() -> list[dict]:
    rows, errs = [], []
    for y in range(date.today().year, date.today().year - BOJ_YEARS, -1):
        try:
            rows += boj.parse_statements(get_bytes(boj.STATE_INDEX.format(y=y), boj.SOURCE, timeout=40).decode("utf-8", "replace"))
        except SourceError as e:  # a new year's index may not exist yet in January
            errs.append(str(e))
    if not rows and errs:
        raise SourceError(boj.SOURCE, errs[0])
    return boj_statements(rows)


def _list(bank: str) -> list[dict]:
    if bank == "FED":
        rows = parse_fomc_statements(get_bytes(fed.URL, fed.SOURCE, timeout=40).decode("utf-8", "replace"))
    elif bank == "BOE":
        rows = _boe_list()
    elif bank == "BOJ":
        rows = _boj_list()
    elif bank == "ECB":
        rows, errs = [], []
        for y in range(date.today().year, date.today().year - 4, -1):
            try:
                rows += parse_ecb_statements(get_bytes(ECB_MOPO.format(y=y), "ECB", timeout=40).decode("utf-8", "replace"))
            except SourceError as e:
                errs.append(str(e))
        if not rows and errs:
            raise SourceError("ECB", errs[0])
    else:
        rows = copom_statements(bcb_site.statements(BACKFILL_N["BCB"] + 1))
    today = date.today().isoformat()
    rows = [r for r in rows if r["date"] <= today]
    if not rows:
        raise SourceError(krns.BANKS[bank][1], "lista de comunicados vazia / empty statement list")
    return rows


def statement_list(bank: str) -> list[dict]:
    """The bank's policy statements, newest first (cached 6 h)."""
    return cached(f"krns:stlist:v1:{bank}", LIST_TTL, lambda: _list(bank))[0]


def statement_text(st: dict) -> str | None:
    if st["bank"] == "BCB":
        return krns.copom_text("comunicado", st["meeting"]) or None
    return krns.doc_text(st["url"], st["source"])


# ------------------------------------------------------------------ backfill (once per bank and process, in a thread)

_state: dict = {"backfill": {}}
_bf_lock = threading.Lock()
BACKFILL_PAUSE = 0.5       # seconds between documents: a polite reader, and no burst of work on the user's machine
BACKFILL_RETRY = 600       # a failed backfill may be tried again after this many seconds


def backfill(bank: str, pause: float = BACKFILL_PAUSE) -> dict:
    """Read and score the statements of the bank's list that the archive does not hold as full text yet."""
    sts = statement_list(bank)[:BACKFILL_N[bank]]
    have = {r["key"] for r in readings(bank) if r.get("basis") == "text"}
    items, failed = [], 0
    for st in sts:
        if st["key"] in have:
            continue
        try:
            text = statement_text(st)
        except (SourceError, LookupError, ValueError):
            text = None
        if not text:
            failed += 1
            continue
        it = {k: st.get(k) for k in ("key", "bank", "kind", "speaker", "title", "url", "published_at")}
        it.update(krns.score_text(text, st.get("decision") or 0, bank=st["bank"]), basis="text")
        items.append(it)
        if pause:
            time.sleep(pause)
    archive(items, "backfill")
    return {"listed": len(sts), "read": len(items), "failed": failed, "had": len(have)}


def backfill_state(bank: str) -> dict:
    """Where the bank's backfill stands, without starting it ({"state": "idle"} when it never ran in this worker)."""
    if config.MODE == "fixtures":
        return {"state": "off"}
    s = _state["backfill"].get(bank)
    return {k: v for k, v in s.items() if k != "epoch"} if s else {"state": "idle"}


def side_effect_query(q: dict) -> bool:
    """/api/krns/tone?backfill=1 starts a background download-and-store job: not a read (ai_exposure)."""
    return str((q or {}).get("backfill") or "").strip() not in ("", "0")


def start_backfill(bank: str) -> dict:
    """Start the bank's backfill unless it is running, done, or failed less than ten minutes ago. Off in fixtures mode."""
    if config.MODE == "fixtures":
        return {"state": "off"}
    with _bf_lock:
        s = _state["backfill"].get(bank)
        if s and (s["state"] in ("running", "done") or time.time() - s.get("epoch", 0) < BACKFILL_RETRY):
            return {k: v for k, v in s.items() if k != "epoch"}
        _state["backfill"][bank] = {"state": "running", "at": now_iso(), "epoch": time.time()}

    def run():
        try:
            r = backfill(bank)
            _state["backfill"][bank] = {"state": "done", **r, "at": now_iso(), "epoch": time.time()}
        except Exception as e:  # noqa: BLE001 — a thread: the reason goes to the payload, never to a crash
            _state["backfill"][bank] = {"state": "error", "error": str(e)[:200], "at": now_iso(), "epoch": time.time()}
        finally:
            store.close()

    threading.Thread(target=run, name=f"krns-backfill-{bank}", daemon=True).start()
    return {"state": "running"}


# ------------------------------------------------------------------ tone history

TONE_DAYS_DEFAULT, TONE_DAYS_MIN, TONE_DAYS_MAX = 730, 60, 2200
TONE_WINDOW = 45


def tone_series(rows: list[dict], bank: str, start: date, end: date, window: int = TONE_WINDOW) -> list[list]:
    """[[date, tone, readings]] for each day from start to end on which at least one reading of the last `window` days
    carries a signal: the listener's weighted tone (krns.bank_tone) as it stood at the end of that day."""
    rows = sorted((r for r in rows if r["bank"] == bank and r.get("stance") is not None), key=lambda r: r["published_at"])
    stamps = [r["published_at"][:10] for r in rows]
    out = []
    d = start
    while d <= end:
        iso = d.isoformat()
        lo = bisect.bisect_left(stamps, (d - timedelta(days=window)).isoformat())
        hi = bisect.bisect_right(stamps, iso)
        if hi > lo:
            now = datetime(d.year, d.month, d.day, 23, 59, 59, tzinfo=timezone.utc)
            t = krns.bank_tone(rows[lo:hi][::-1], bank, now, window)
            if t["n"]:
                out.append([iso, t["score"], t["n"]])
        d += timedelta(days=1)
    return out


# ------------------------------------------------------------------ the market after a statement

MARKET = {
    "FED": {"label": ["Treasury 2 anos", "2-year Treasury"], "unit": "%"},
    "ECB": {"label": ["Zona do euro 2 anos (AAA)", "Euro area 2-year (AAA)"], "unit": "%"},
    "BCB": {"label": ["DI1 1 ano", "DI1 1 year"], "unit": "%"},
    # The BoE's database has no keyless 2-year gilt series: its 5-year zero-coupon estimate, under its own name.
    "BOE": {"label": ["Gilt 5 anos (cupom zero, BoE)", "5-year gilt (zero coupon, BoE)"], "unit": "%",
            "note": ["Sem série pública de 2 anos sem chave: usa o juro de 5 anos da curva estimada pelo BoE.",
                     "No keyless 2-year series: uses the 5-year yield of the BoE's estimated curve."]},
    "BOJ": {"label": ["JGB 2 anos (MoF)", "2-year JGB (MoF)"], "unit": "%"},
}
GILT_FROM = date(2015, 1, 1)   # the gilt and JGB series are fetched once from here and cut to the window asked
JGB_FROM = date(2015, 1, 1)
MARKET_TTL = 12 * 3600
HORIZONS = (1, 5, 20)   # sessions after the statement
EXPECT = {"hawkish": 1, "dovish": -1}


def _market_points(bank: str, start: date) -> tuple[list[list], str]:
    if bank == "FED":
        rows, _, _ = macroseries._fred_csv("DGS2")
        return [[d, v] for d, v in rows if v is not None and d >= start.isoformat()], "FRED DGS2"
    if bank == "ECB":
        curve, _, _ = cached(f"krns:ecb2y:v1:{start.isoformat()}", MARKET_TTL, lambda: ecb.yield_curve(start).get("2Y") or {})
        return [[d, v] for d, v in sorted(curve.items()) if v is not None], "ECB (YC, AAA spot 2Y)"
    if bank == "BOE":
        pts, _, _ = cached("krns:gilt5y:v1", MARKET_TTL, lambda: boe.gilt_points(GILT_FROM))
        return [p for p in pts if p[0] >= start.isoformat()], f"Bank of England IADB {boe.GILT_5Y}"
    if bank == "BOJ":
        pts, _, _ = cached("krns:jgb2y:v1", MARKET_TTL, lambda: boj.jgb_2y_points(JGB_FROM))
        return [p for p in pts if p[0] >= start.isoformat()], "MoF Japan (JGB 2Y)"
    from . import scenarios  # lazy: scenarios pulls the curve modules
    levels, src = scenarios._di_levels()
    return [[d, round(v * 100, 4)] for d, v in sorted(levels.items()) if v is not None and d >= start.isoformat()], src


def market(bank: str, start: date) -> dict:
    """The bank's reference yield since `start`: {label, unit, source, points: [[date, %]], error}."""
    out = {**MARKET[bank], "source": None, "points": [], "error": None}
    try:
        out["points"], out["source"] = _market_points(bank, start)
        if not out["points"]:
            out["error"] = "sem histórico local" if bank == "BCB" else "sem observações"
    except (SourceError, ValueError, LookupError, KeyError, sqlite3.Error) as e:
        out["error"] = str(e)[:200]
    return out


def reactions(events: list[dict], points: list[list], after_close: bool) -> dict:
    """Yield change (basis points) 1, 5 and 20 sessions after each statement, and its mean by stance.

    The base is the last close the statement could not have moved: the session before the statement day, or the
    statement day's own close when the bank publishes after the market (after_close). hit = share of statements
    followed by a move in the lexicon's direction (hawkish: up, dovish: down). The move of a decision day carries
    the decision itself and everything else that happened: a description of the past, not a test of the lexicon."""
    dates = [p[0] for p in points]
    vals = [p[1] for p in points]
    rows = []
    for ev in sorted(events, key=lambda e: e["published_at"]):
        d = ev["published_at"][:10]
        base = (bisect.bisect_right(dates, d) if after_close else bisect.bisect_left(dates, d)) - 1
        if base < 0 or ev.get("stance") is None:
            continue
        moves = {str(h): round((vals[base + h] - vals[base]) * 100, 1) if base + h < len(vals) else None for h in HORIZONS}
        if all(m is None for m in moves.values()):
            continue
        rows.append({"date": d, "title": ev.get("title"), "stance": ev["stance"], "net": ev.get("net"), "base": dates[base], "moves": moves})
    by = {}
    for stance in ("hawkish", "neutral", "dovish"):
        grp = [r for r in rows if r["stance"] == stance]
        agg = {"n": len(grp), "mean": {}, "hit": {}}
        for h in HORIZONS:
            xs = [r["moves"][str(h)] for r in grp if r["moves"][str(h)] is not None]
            agg["mean"][str(h)] = round(sum(xs) / len(xs), 1) if xs else None
            sign = EXPECT.get(stance)
            agg["hit"][str(h)] = round(sum(1 for x in xs if x * sign > 0) / len(xs), 2) if xs and sign else None
        by[stance] = agg
    return {"horizons": list(HORIZONS), "by_stance": by, "events": rows[::-1], "n": len(rows)}


def h_tone(q):
    """Tone history of one central bank and the market's move after its statements.

    bank: FED | ECB | BCB | BOE | BOJ (default FED); days: 60–2200 (default 730). history: [[date, tone −1…+1, readings]] — the
    listener's 45-day weighted tone at the end of each day, from the archive of scored texts. readings: the archived
    statements and minutes, newest first. market: the reference yield (2-year Treasury, euro-area 2-year AAA, DI1 1
    year, UK 5-year zero-coupon gilt, 2-year JGB). reaction: yield change in basis points 1/5/20 sessions after hawkish, neutral and dovish statements.
    backfill: state of the one-off reading of older statements, which starts on the first call."""
    bank = (q.get("bank") or "FED").upper()
    if bank not in krns.BANKS:
        raise ValueError(f"banco desconhecido: {bank} ({', '.join(krns.BANKS)}) / unknown bank: {bank} ({', '.join(krns.BANKS)})")
    v = q.get("days") or ""
    days = int(v) if v.isdigit() else TONE_DAYS_DEFAULT
    if not TONE_DAYS_MIN <= days <= TONE_DAYS_MAX:
        raise ValueError(f"days deve estar entre {TONE_DAYS_MIN} e {TONE_DAYS_MAX} / days must be between {TONE_DAYS_MIN} and {TONE_DAYS_MAX}")
    bf = start_backfill(bank) if side_effect_query(q) else backfill_state(bank)
    rows = readings(bank)
    today = date.today()
    start = today - timedelta(days=days)
    hist = tone_series(rows, bank, start, today)
    mk = market(bank, start - timedelta(days=10))
    stm = [r for r in rows if r["kind"] == "statement" and r["published_at"][:10] >= start.isoformat()]
    docs = [r for r in rows if r["kind"] in ("statement", "minutes")][::-1][:60]
    return {"bank": bank, "label": krns.BANKS[bank], "days": days, "history": hist,
            "readings": [{k: r.get(k) for k in ("key", "kind", "published_at", "title", "url", "net", "stance", "confidence", "basis")} for r in docs],
            "counts": {"readings": len(rows), "statements": len([r for r in rows if r["kind"] == "statement"]),
                       "first": rows[0]["published_at"][:10] if rows else None},
            "market": mk, "reaction": reactions(stm, mk["points"], AFTER_CLOSE[bank]) if mk["points"] else None,
            "backfill": bf,
            "method": ["Tom: média ponderada (tipo de documento × confiança × recência) das leituras dos 45 dias anteriores, recalculada "
                       "para cada dia do arquivo. Reação: variação do juro em pontos-base 1, 5 e 20 pregões após o comunicado; a base é "
                       "o último fechamento que o comunicado não pôde afetar.",
                       "Tone: weighted mean (document type × confidence × recency) of the readings of the 45 days before, recomputed for "
                       "each day of the archive. Reaction: yield change in basis points 1, 5 and 20 sessions after the statement; the "
                       "base is the last close the statement could not have moved."],
            "caveats": [["O dia da decisão carrega a própria decisão e tudo o mais que aconteceu: descreve o passado, não testa o léxico.",
                         "A decision day carries the decision itself and everything else that happened: it describes the past, it does not test the lexicon."],
                        ["Poucos comunicados por postura: médias instáveis.", "Few statements per stance: unstable means."]],
            "fetched_at": now_iso()}


# ------------------------------------------------------------------ the redline

PAIR_MIN = 0.55        # similarity from which an old and a new sentence are one sentence reworded
_norm = lambda s: re.sub(r"[\W_]+", " ", s.lower()).strip()


def word_diff(old: str, new: str) -> list[list[str]]:
    """[[op, text]] over the words of two sentences: "=" kept, "-" removed, "+" added."""
    a, b = old.split(), new.split()
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            out.append(["=", " ".join(b[j1:j2])])
            continue
        if i2 > i1:
            out.append(["-", " ".join(a[i1:i2])])
        if j2 > j1:
            out.append(["+", " ".join(b[j1:j2])])
    return out


def sentence_tone(s: str | None, bank: str | None = None) -> str | None:
    """hawk | dove | mixed for a sentence with lexicon cues, else None (bank: that bank's own cues, see krns.score_text)."""
    if not s:
        return None
    ev = krns.score_text(s, past_damp=False, bank=bank)["evidence"]
    return ev[0]["dir"] if ev else None


def redline(old: str, new: str, bank: str | None = None) -> dict:
    """The new text against the old one, sentence by sentence: changes in the order of the new text, each
    {op: added | removed | changed, old, new, words (changed only), tone_old, tone_new}, and the counts."""
    a, b = krns.sentences(old), krns.sentences(new)
    na, nb = [_norm(x) for x in a], [_norm(x) for x in b]
    changes, same = [], 0
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, na, nb, autojunk=False).get_opcodes():
        if tag == "equal":
            same += i2 - i1
            continue
        used, pair = set(), {}
        for j in range(j1, j2):  # each new sentence takes the most similar unused old sentence of the same block
            best, best_r = None, PAIR_MIN
            for i in range(i1, i2):
                if i in used:
                    continue
                r = difflib.SequenceMatcher(None, na[i], nb[j], autojunk=False).ratio()
                if r >= best_r:
                    best, best_r = i, r
            if best is not None:
                used.add(best)
                pair[j] = best
        for i in range(i1, i2):
            if i not in used:
                changes.append({"op": "removed", "old": a[i], "new": None, "tone_old": sentence_tone(a[i], bank), "tone_new": None})
        for j in range(j1, j2):
            if j in pair:
                o = a[pair[j]]
                changes.append({"op": "changed", "old": o, "new": b[j], "words": word_diff(o, b[j]),
                                "tone_old": sentence_tone(o, bank), "tone_new": sentence_tone(b[j], bank)})
            else:
                changes.append({"op": "added", "old": None, "new": b[j], "tone_old": None, "tone_new": sentence_tone(b[j], bank)})
    count = lambda op: sum(1 for c in changes if c["op"] == op)
    return {"changes": changes, "stats": {"added": count("added"), "removed": count("removed"), "changed": count("changed"),
                                           "same": same, "old": len(a), "new": len(b)}}


def _pair(bank: str) -> tuple[dict, dict, str, str]:
    sts = statement_list(bank)
    if len(sts) < 2:
        raise LookupError("é preciso ter dois comunicados para comparar / two statements are needed to compare")
    new, old = sts[0], sts[1]
    tn, to = statement_text(new), statement_text(old)
    if not tn or not to:
        raise SourceError(krns.BANKS[bank][1], "texto do comunicado indisponível / statement text unavailable")
    return new, old, tn, to


def _head(st: dict, text: str) -> dict:
    sc = krns.score_text(text, st.get("decision") or 0, bank=st.get("bank"))
    return {"key": st["key"], "title": st["title"], "date": st["date"], "url": st["url"], "net": sc["net"], "stance": sc["stance"],
            "chg_bp": st.get("chg_bp"), "selic": st.get("selic")}


def h_redline(q):
    """The latest policy statement of a bank against the previous one, sentence by sentence.

    bank: FED | ECB | BCB | BOE | BOJ (default FED). latest / previous: title, date, url and the lexicon's reading. changes: in the
    order of the new text — added, removed or changed sentences (changed ones with a word-level diff) and the lexicon's
    tone of each side. shift: latest tone − previous tone (+ = more hawkish). stats: the counts."""
    bank = (q.get("bank") or "FED").upper()
    if bank not in krns.BANKS:
        raise ValueError(f"banco desconhecido: {bank} ({', '.join(krns.BANKS)}) / unknown bank: {bank} ({', '.join(krns.BANKS)})")
    new, old, tn, to = _pair(bank)
    hn, ho = _head(new, tn), _head(old, to)
    return {"bank": bank, "label": krns.BANKS[bank], "latest": hn, "previous": ho, "shift": round(hn["net"] - ho["net"], 3),
            **redline(to, tn, bank),
            "method": ["Sentenças comparadas com difflib; uma sentença nova com ≥ 55% de semelhança com uma antiga do mesmo trecho conta "
                       "como reescrita. O tom de cada lado vem do léxico do listener.",
                       "Sentences compared with difflib; a new sentence at least 55% similar to an old one of the same block counts as "
                       "reworded. The tone of each side comes from the listener's lexicon."],
            "fetched_at": now_iso()}


RL_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["shift", "summary", "changes", "watch"],
             "properties": {"shift": {"type": "string", "enum": ["hawkish", "dovish", "neutral"]}, "summary": {"type": "string"},
                            "changes": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["what", "meaning"],
                                                                   "properties": {"what": {"type": "string"}, "meaning": {"type": "string"}}}},
                            "watch": {"type": "string"}}}
RL_SYSTEM = """You compare two consecutive monetary-policy statements of one central bank for a market terminal. You get the
list of sentences that were removed (-), added (+) or reworded (~ old → new). Return: shift (did the new statement move
hawkish, dovish or neither, for the path of the policy rate), summary (2–3 sentences on what changed in the guidance),
changes (up to 5: what changed, in a few words, and what it means for the rate path), watch (one sentence: what to look
for at the next meeting). Write in {lang}. Use only the text given; if the changes are editorial, say so."""


def _changes_text(changes: list[dict], limit: int = 30_000) -> str:
    lines = []
    for c in changes:
        lines.append(f"- {c['old']}" if c["op"] == "removed" else f"+ {c['new']}" if c["op"] == "added" else f"~ {c['old']}\n  → {c['new']}")
    return "\n".join(lines)[:limit]


def h_redline_ai(body):
    """AI explanation of a bank's redline (Claude Haiku, the user's key and daily budget): shift, summary, up to five
    changes with their meaning, what to watch. Body: {bank, lang}. Cached per pair of statements and language."""
    bank = str(body.get("bank") or "FED").upper()
    if bank not in krns.BANKS:
        raise ValueError(f"banco desconhecido: {bank} / unknown bank: {bank}")
    lang = "en" if body.get("lang") == "en" else "pt"
    new, old, tn, to = _pair(bank)
    ck = f"krns:redline:ai:v1:{new['key']}:{old['key']}:{lang}"
    hit = store.kv_get(ck)
    if hit:
        return {**json.loads(hit), "cached": True}
    try:
        ai._key()
        ai.require_consent()
    except ValueError as e:
        return {"disabled": str(e)}
    rl = redline(to, tn, bank)
    if not rl["changes"]:
        return {"shift": "neutral", "summary": "", "changes": [], "watch": "", "identical": True, "cached": False}
    req = {**ai.base_body(krns.AI_MODEL, krns.AI_EFFORT, 6_000),
           "system": [{"type": "text", "text": RL_SYSTEM.replace("{lang}", "Brazilian Portuguese" if lang == "pt" else "English")}],
           "messages": [{"role": "user", "content": f"<statements bank=\"{bank}\" previous=\"{old['date']}\" latest=\"{new['date']}\">\n"
                                                    f"{_changes_text(rl['changes'])}\n</statements>"}]}
    req["output_config"] = {**req["output_config"], "format": {"type": "json_schema", "schema": RL_SCHEMA}}
    msg = ai.call("krns_redline", req, ref=new["key"])
    if msg.get("stop_reason") == "refusal":
        raise ValueError("a IA recusou este texto / the AI refused this text")
    try:
        r = json.loads(ai.text_of(msg))
    except ValueError:
        raise ValueError("a IA devolveu uma leitura inválida / the AI returned an invalid reading") from None
    out = {"bank": bank, "shift": r.get("shift") if r.get("shift") in ("hawkish", "dovish", "neutral") else None,
           "summary": str(r.get("summary") or "")[:1200],
           "changes": [{"what": str(x.get("what") or "")[:200], "meaning": str(x.get("meaning") or "")[:300]} for x in (r.get("changes") or [])[:5]],
           "watch": str(r.get("watch") or "")[:300], "model": krns.AI_MODEL, "cost": msg.get("_cost"), "at": now_iso(), "note": ai.NOTE_AI}
    store.kv_set(ck, json.dumps(out, ensure_ascii=False))
    return {**out, "cached": False}


# ------------------------------------------------------------------ chokepoints (IMF PortWatch)

CHOKE_IDS = tuple(f"chokepoint{i}" for i in range(1, 9))  # the eight largest by PortWatch's own numbering
CHOKE_DAYS = 120
CHOKE_TYPES = {"total": "n_total", "containers": "n_container", "tankers": "n_tanker", "bulkers": "n_dry_bulk"}


def chokepoint_rows(attrs: list[dict]) -> list[dict]:
    """PortWatch daily chokepoint rows → one entry per chokepoint, busiest first: {id, name, dates, total, ma7,
    summary: {total, containers, tankers, bulkers} (last 7 days vs the 28 before, transits a day), latest}."""
    by: dict[str, dict] = {}
    for a in attrs:
        d = str(a.get("date") or "")[:10]
        pid = a.get("portid")
        if not pid or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
            continue
        g = by.setdefault(str(pid), {"id": str(pid), "name": a.get("portname") or str(pid), "days": {}})
        g["days"][d] = {k: krns._num(a.get(f)) for k, f in CHOKE_TYPES.items()}
    out = []
    for g in by.values():
        dates = sorted(g["days"])
        series = {k: [g["days"][d][k] for d in dates] for k in CHOKE_TYPES}
        if not any(v is not None for v in series["total"]):
            continue
        out.append({"id": g["id"], "name": g["name"], "dates": dates, "total": series["total"], "ma7": krns.moving_avg(series["total"]),
                    "summary": {k: krns.summary(series[k]) for k in CHOKE_TYPES}, "latest": dates[-1]})
    return sorted(out, key=lambda c: -(c["summary"]["total"]["avg"] or 0))


def _fetch_chokepoints() -> list[dict]:
    since = krns._since(CHOKE_DAYS)
    ids = ",".join(f"'{i}'" for i in CHOKE_IDS)
    attrs = krns._pw_rows("Daily_Chokepoints_Data", {"where": f"portid IN ({ids}) AND {krns.month_filter(since)}",
                                                     "outFields": "date,portid,portname," + ",".join(CHOKE_TYPES.values()),
                                                     "returnGeometry": "false"}, max_pages=3)
    rows = chokepoint_rows([a for a in attrs if str(a.get("date") or "")[:10] >= since])
    if not rows:
        raise SourceError(krns.PW_SOURCE, "chokepoints: sem observações / chokepoints: no observations")
    return rows


def h_chokepoints(q):
    """Daily transits through the main maritime chokepoints (Suez, Panama, Hormuz, Bab el-Mandeb, Malacca, the Cape,
    Bosporus, Gibraltar), IMF PortWatch: per chokepoint the dates, vessels a day and their 7-day mean, and the last 7
    days against the 28 before for all vessels, containers, tankers and dry bulk. About a week behind; cached 12 h."""
    rows, ing, stale = cached("krns:choke:v1", krns.PW_TTL, _fetch_chokepoints)
    latest = max((r["latest"] for r in rows), default=None)
    return {"chokepoints": rows, "latest": latest, "lag_days": (date.today() - date.fromisoformat(latest)).days if latest else None,
            "source": krns.PW_SOURCE, "url": krns.PW_URL, "ingested_at": ing, "stale": stale,
            "note": ["Navios que cruzaram o ponto por dia (AIS); valor = média de 7 dias, variação vs os 28 dias anteriores.",
                     "Vessels crossing the point a day (AIS); value = 7-day mean, change against the 28 days before."]}


# ------------------------------------------------------------------ the signal strip

SIGNAL_PARTS = ("policy", "logistics", "macro")
LOGISTICS_TILES = ("CHN", "USWC", "BRA")
CHOKE_TILES = 3
SPARK = 90


def _tile(tid: str, group: str, label: list[str], **kw) -> dict:
    return {"id": tid, "group": group, "label": label, "value": None, "unit": "", "chg": None, "chg_unit": "", "dir": None,
            "note": None, "spark": [], "asof": None, "error": None, "stale": False, **kw}


def _policy_tiles() -> list[dict]:
    try:
        data = krns.h_listener({})
        err = None
    except (SourceError, ValueError) as e:
        data, err = None, str(e)
    today = date.today()
    out = []
    for bank, name in krns.BANKS.items():
        t = _tile(f"tone:{bank}", "policy", name, unit="tone", open={"view": "policy", "bank": bank})
        if data:
            b = data["banks"].get(bank) or {}
            t.update(value=b.get("score"), note=b.get("stance"), asof=(b.get("last") or "")[:10] or None, stale=bool(data.get("stale")))
            t["dir"] = "up" if b.get("stance") == "hawkish" else "down" if b.get("stance") == "dovish" else "flat" if b.get("stance") else None
            t["count"] = b.get("n")
        else:
            t["error"] = err
        hist = tone_series(readings(bank), bank, today - timedelta(days=180), today)
        t["spark"] = [h[1] for h in hist][-SPARK:]
        if hist and t["value"] is not None:  # 30 calendar days back (a gap in the series must not stretch the window)
            cut = (today - timedelta(days=30)).isoformat()
            prior = [h for h in hist if h[0] <= cut and h[1] is not None]
            if prior:
                t["chg"], t["chg_unit"] = round(t["value"] - prior[-1][1], 2), "30d"
        out.append(t)
    return out


def _total(daily: dict) -> list:
    n = len(daily[krns.TYPES[0]])
    return [None if any(daily[t][i] is None for t in krns.TYPES) else sum(daily[t][i] for t in krns.TYPES) for i in range(n)]


def _logistics_tiles() -> list[dict]:
    out = []
    for gid in LOGISTICS_TILES:
        g = krns.GROUPS[gid]
        t = _tile(f"calls:{gid}", "logistics", g["label"], unit="calls/d", chg_unit="% 7d/28d", open={"view": "logistics", "group": gid})
        try:
            d = krns.h_logistics({"group": gid})
            s = d["summary"]["total"]
            t.update(value=s["last7"], chg=s["chg_pct"], dir=s["trend"], asof=d["latest"], stale=bool(d["stale"]),
                     spark=krns.moving_avg(_total(d["daily"]))[-SPARK:])
        except (SourceError, ValueError) as e:
            t["error"] = str(e)
        out.append(t)
    try:
        ch = h_chokepoints({})
        for c in ch["chokepoints"][:CHOKE_TILES]:
            s = c["summary"]["total"]
            out.append(_tile(f"choke:{c['id']}", "logistics", [c["name"], c["name"]], unit="transits/d", chg_unit="% 7d/28d", value=s["last7"],
                             chg=s["chg_pct"], dir=s["trend"], asof=c["latest"], stale=bool(ch["stale"]), spark=c["ma7"][-SPARK:],
                             open={"view": "logistics", "choke": c["id"]}))
    except (SourceError, ValueError) as e:
        out.append(_tile("choke", "logistics", ["Chokepoints", "Chokepoints"], unit="transits/d", error=str(e), open={"view": "logistics"}))
    return out


def _macro_tiles() -> list[dict]:
    out = []
    try:
        tr = {x["id"]: x for x in krns.h_trends({})["tiles"]}
        j, i = tr["jobs"], tr["industry"]
        out.append(_tile("jobs", "macro", j["label"], unit="k/m", value=j["payrolls"]["value"], dir=j["payrolls"]["trend"], asof=j["payrolls"]["date"],
                         note=None if j["unemployment"]["value"] is None else f"U {j['unemployment']['value']:.1f}%",
                         spark=[p[1] for p in j["payrolls"]["spark"]], open={"fn": "SERIES", "tails": ["FRED:PAYEMS"]}))
        out.append(_tile("industry", "macro", ["Indústria EUA", "US industry"], unit="% y/y", value=i["production"]["value"], dir=i["production"]["trend"],
                         asof=i["production"]["date"], spark=[p[1] for p in i["production"]["spark"]], open={"fn": "SERIES", "tails": ["FRED:INDPRO"]}))
        u = tr["fed"]["ust2y"]
        out.append(_tile("ust2y", "macro", ["Treasury 2A", "UST 2Y"], unit="%", value=u["value"], asof=u["date"],
                         chg=None if u["chg"] is None else round(u["chg"] * 100), chg_unit="bp 1M",
                         dir=None if u["chg"] is None else "up" if u["chg"] > 0 else "down" if u["chg"] < 0 else "flat",
                         open={"fn": "SERIES", "tails": ["FRED:DGS2"]}))
    except (SourceError, ValueError, KeyError) as e:
        out.append(_tile("trends", "macro", ["Tendências EUA", "US trends"], error=str(e)))
    oil = _tile("wti", "macro", ["Petróleo WTI", "WTI"], unit="US$", chg_unit="% 1M", open={"fn": "CHART", "tails": ["WTI.CMD"]})
    try:
        bars = [b for b in macroseries.prices("WTI.CMD", 1)["bars"] if b.get("close") is not None]
        if bars:
            last, ref = bars[-1], bars[-23] if len(bars) > 22 else None
            chg = round((last["close"] / ref["close"] - 1) * 100, 1) if ref and ref["close"] else None
            oil.update(value=round(last["close"], 2), chg=chg, asof=last["date"], spark=[b["close"] for b in bars[-SPARK:]],
                       dir=None if chg is None else "up" if chg > 0 else "down" if chg < 0 else "flat")
        else:
            oil["error"] = "sem observações"
    except (SourceError, ValueError, LookupError) as e:
        oil["error"] = str(e)
    out.append(oil)
    cyc = _tile("cycle", "macro", ["Ciclo em alta", "Cycle up"], unit="", open={"view": "cycle"})
    try:
        from . import cycles  # lazy: only this tile needs it
        rows = [c for c in cycles.h_cycl({"trail": "1"})["countries"] if c.get("phase")]
        phases = {p: sum(1 for c in rows if c["phase"] == p) for p in ("recovery", "expansion", "slowdown", "recession")}
        improving = phases["recovery"] + phases["expansion"]
        cyc.update(value=improving, note=f"/{len(rows)}", phases=phases, asof=max((c.get("date") or "" for c in rows), default=None) or None)
    except (SourceError, ValueError, LookupError, KeyError) as e:
        cyc["error"] = str(e)
    out.append(cyc)
    return out


def h_signals(q):
    """The dashboard's signal strip, one compact tile per signal. part: policy | logistics | macro (default: all).

    policy: the 45-day tone of the Fed, the ECB, the Copom, the BoE and the BoJ (value −1…+1, stance, 30-day change, six-month
    sparkline). logistics: port calls a day in China, the US West Coast and Brazil, and transits through the three
    busiest chokepoints (7-day mean, change against the 28 days before; IMF PortWatch). macro: US payrolls and
    industrial production, the 2-year Treasury, WTI and how many countries are in recovery or expansion (CYCL).
    Each tile: id, group, label, value, unit, chg, chg_unit, dir, note, spark, asof, stale, error, open (the view or
    function behind it). A source that failed gives its tile an error instead of a value."""
    part = (q.get("part") or "").lower()
    if part and part not in SIGNAL_PARTS:
        raise ValueError(f"part desconhecida: {part} ({', '.join(SIGNAL_PARTS)}) / unknown part: {part} ({', '.join(SIGNAL_PARTS)})")
    build = {"policy": _policy_tiles, "logistics": _logistics_tiles, "macro": _macro_tiles}
    tiles = [t for p in SIGNAL_PARTS if not part or p == part for t in build[p]()]
    return {"part": part or None, "tiles": tiles, "fetched_at": now_iso()}


# ------------------------------------------------------------------ the brief (one AI call, on click)

BRIEF_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["headline", "points", "watch"],
                "properties": {"headline": {"type": "string"},
                               "points": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                                                     "required": ["signal", "text", "direction"],
                                                                     "properties": {"signal": {"type": "string"}, "text": {"type": "string"},
                                                                                    "direction": {"type": "string", "enum": ["up", "down", "neutral"]}}}},
                               "watch": {"type": "array", "items": {"type": "string"}}}}
BRIEF_SYSTEM = """You write the morning brief of a macro dashboard for one investor. You get the dashboard's current signals as
JSON: central-bank tone (−1 dovish … +1 hawkish, with the 30-day change), port calls and chokepoint transits (7-day
mean against the 28 days before), US macro tiles, oil, the count of countries in an improving cycle phase, the newest
central-bank readings with the sentence the score came from, and a few headlines. Return: headline (one sentence: the
single most important thing today), points (4 to 6: the signal's name as given, one sentence on what changed and why
it matters, direction up/down/neutral for risk assets), watch (2 to 4 short items to check next). Write in {lang}.
Use only the numbers given and quote them; say when a signal is missing or stale; no advice to buy or sell."""


def _brief_pack() -> dict:
    tiles = h_signals({})["tiles"]
    pack = {"date": date.today().isoformat(),
            "signals": [{k: t.get(k) for k in ("id", "label", "value", "unit", "chg", "chg_unit", "dir", "note", "asof", "stale", "error")} for t in tiles]}
    try:
        items = [x for x in krns.h_listener({})["items"] if x.get("stance")][:8]
        pack["readings"] = [{"bank": x["bank"], "kind": x["kind"], "speaker": x.get("speaker"), "date": (x.get("published_at") or "")[:10],
                             "title": x["title"], "stance": x["stance"], "net": x["net"],
                             "sentence": (x.get("evidence") or [{}])[0].get("text")} for x in items]
    except (SourceError, ValueError):
        pack["readings"] = []
    heads = {}
    for topic in ("CHUS", "OIL"):
        try:
            heads[topic] = [x["title"] for x in krns.h_news({"topic": topic})["items"][:3]]
        except (SourceError, ValueError):
            pass
    pack["headlines"] = heads
    return pack


def _brief_key(lang: str) -> str:
    return f"krns:brief:v1:{date.today().isoformat()}:{lang}"


def h_brief_get(q):
    """Today's brief when one was already generated (POST /api/krns/brief makes it): {brief} or {brief: null}. No AI call."""
    lang = "en" if q.get("lang") == "en" else "pt"
    hit = store.kv_get(_brief_key(lang))
    return {"brief": json.loads(hit) if hit else None, "lang": lang}


def h_brief(body):
    """The brief of the dashboard (Claude Haiku, the user's key and daily budget): headline, 4–6 points (signal, what
    changed, direction) and what to watch. Body: {lang, force}. One per day and language unless force is set.
    feature_class "background" (HERMES scheduled delivery) books the call in the background AI allowance."""
    lang = "en" if body.get("lang") == "en" else "pt"
    ck = _brief_key(lang)
    hit = None if body.get("force") else store.kv_get(ck)
    if hit:
        return {**json.loads(hit), "cached": True}
    try:
        ai._key()
        ai.require_consent()
    except ValueError as e:
        return {"disabled": str(e)}
    pack = _brief_pack()
    req = {**ai.base_body(krns.AI_MODEL, krns.AI_EFFORT, 6_000),
           "system": [{"type": "text", "text": BRIEF_SYSTEM.replace("{lang}", "Brazilian Portuguese" if lang == "pt" else "English")}],
           "messages": [{"role": "user", "content": "<dashboard>\n" + json.dumps(pack, ensure_ascii=False)[:40_000] + "\n</dashboard>"}]}
    req["output_config"] = {**req["output_config"], "format": {"type": "json_schema", "schema": BRIEF_SCHEMA}}
    msg = ai.call("krns_brief", req, ref=date.today().isoformat(), feature_class=body.get("feature_class") if body.get("feature_class") == "background" else None)
    if msg.get("stop_reason") == "refusal":
        raise ValueError("a IA recusou o resumo / the AI refused the summary")
    try:
        r = json.loads(ai.text_of(msg))
    except ValueError:
        raise ValueError("a IA devolveu um resumo inválido / the AI returned an invalid summary") from None
    out = {"date": pack["date"], "lang": lang, "headline": str(r.get("headline") or "")[:400],
           "points": [{"signal": str(x.get("signal") or "")[:80], "text": str(x.get("text") or "")[:400],
                       "direction": x.get("direction") if x.get("direction") in ("up", "down", "neutral") else "neutral"}
                      for x in (r.get("points") or [])[:6]],
           "watch": [str(x)[:200] for x in (r.get("watch") or [])[:4]],
           "signals_used": len(pack["signals"]), "missing": [s["id"] for s in pack["signals"] if s.get("error")],
           "model": krns.AI_MODEL, "cost": msg.get("_cost"), "at": now_iso(), "note": ai.NOTE_AI}
    store.kv_set(ck, json.dumps(out, ensure_ascii=False))
    return {**out, "cached": False}


ROUTES_GET = [
    (r"^/api/krns/tone$", h_tone),
    (r"^/api/krns/redline$", h_redline),
    (r"^/api/krns/chokepoints$", h_chokepoints),
    (r"^/api/krns/signals$", h_signals),
    (r"^/api/krns/brief$", h_brief_get),
]
ROUTES_POST = [
    (r"^/api/krns/redline/ai$", h_redline_ai),
    (r"^/api/krns/brief$", h_brief),
]
