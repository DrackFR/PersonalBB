"""HERMES (KRNS AI) — the KRNS brief delivered to the inbox, once a day, opt-in.

What it does
  * Settings (kv `hermes:settings`, off by default): enabled, hour (0–23, local wall clock of the computer), lang
    (pt | en) and content: `digest` (default, no AI, zero spend) or `ai` (the KRNS AI brief, the opt-in upgrade).
  * Once a day, after `hour`, the worker builds the day's brief and files it in the inbox (aiwatch.add_item: one item
    with the headline as title, the points as text and `link` "KRNS", so a click on it opens the KRNS screen). The
    scheduler entry point is `tick()`; `start()` runs it every TICK_S seconds in a daemon thread while the worker runs.
  * POST /api/hermes/run delivers now, on a click (same content rules; a click is interactive, see below).
  * History: table hermes_brief, one row per delivery (headline, points, the signal tiles of that day); the screen
    shows the last HISTORY_SHOWN, MAX_ROWS are kept.

The digest (content "digest": no AI, no key, nothing leaves the PC except the public data fetches the KRNS strip
already makes). The signal strip of today (krnsx.h_signals, every tile: Fed/ECB/Copom tone, port calls, chokepoint
transits, US payrolls, industry, UST 2Y, WTI, countries in an improving cycle phase) is compared with the strip of the
previous delivery (the newest row of hermes_brief with an earlier day) by `compare(prev, cur)`, a pure function on
two lists of tiles matched by id:
    Δ = cur − prev;  tol = max(abs_tol(unit), rel_tol(unit) · |prev|, 1e-9);  score = Δ / tol
    |score| ≥ 1 → "up" / "down" (moved beyond the unit's noise band), else "flat";
    the central-bank stance (tile note hawkish/neutral/dovish) changing → "stance";
    a value now and none before → "new"; none now and one before → "gone"; none in both → "missing".
Noise bands (UNIT_TOL): tone 0.05; UST 2Y 5 bp; industrial production 0.1 pp; payrolls 20 k; port calls 3 %;
chokepoint transits 5 %; WTI 1 %; cycle count 1 country. The digest is plain sentences from those numbers
(`digest()`): a headline (how many signals moved since <day> and the largest move), up to MAX_POINTS points ranked
by |score| (stance changes first), and what is unavailable today. With no earlier delivery it states today's levels
with each tile's own change window (chg, chg_unit). Several tiles are weekly or monthly series (7-day means of port
calls, monthly payrolls): "flat since yesterday" is the normal answer for them, and the digest says so.

The AI brief (content "ai"): always through krnsx.h_brief (its cache — one brief per day and language —, key, consent,
budget and prompt stay there). Rules:
  * scheduled (no click): the same gate as the other background AI jobs, checked before anything is fetched:
    aiwatch.auto_off() (test/dev profile), aiwatch.gate() (AF-5.0 consent, background switch `background_enabled`,
    background consent), the Anthropic key, and what is left of the background allowance (`background_usd` minus
    today's background spend and reservations, aiwatch._allowance_left()) ≥ BRIEF_RESERVE_USD. Any of them closed →
    nothing is generated and nothing is delivered; the status says why. h_brief is called with
    {"feature_class": "background"} so that, once krnsx.h_brief forwards it to ai.call (one-line change reported to the
    lead), the budget layer also books and caps it in the background class.
  * on a click: h_brief as the KRNS button calls it (interactive class, the daily ceiling). No key / no consent →
    {"disabled": reason}: nothing delivered, the status says why.
The AI brief is generated from public data only (the strip, central-bank readings, headlines).

Tables / kv here are never readable by the assistant (like ai_inbox): settings and a side-effect job.
"""

import json
import math
import threading
import time
from datetime import date, datetime, timedelta

from . import ai, aibudget, aiwatch, config, krnsx, store
from .net import SourceError, now_iso

SETTINGS_KEY = "hermes:settings"   # {enabled, hour, lang, content}
STATE_KEY = "hermes:state"         # {day, attempts, last_at, status, note, trigger}
CONTENTS = ("digest", "ai")
DEFAULTS = {"enabled": False, "hour": 8, "lang": "pt", "content": "digest"}

MAX_ROWS = 60
HISTORY_SHOWN = 14
MAX_POINTS = 8
MAX_ATTEMPTS = 3          # scheduled tries a day (a source down, the gate closed)
RETRY_MIN = 30            # minutes between scheduled tries
TICK_S = 60
BRIEF_RESERVE_USD = 0.02  # ≈ 4× the worst case of one krns_brief call at Claude Haiku prices (≤ 40k chars in, 6k out)
INBOX_LINK = "KRNS"

# unit → (absolute tolerance, relative tolerance): the noise band of one tile between two deliveries
UNIT_TOL = {"tone": (0.05, 0.0), "calls/d": (0.0, 0.03), "transits/d": (0.0, 0.05), "%": (0.05, 0.0),
            "% y/y": (0.1, 0.0), "k/m": (20.0, 0.0), "US$": (0.0, 0.01), "": (1.0, 0.0)}
DEFAULT_TOL = (0.0, 0.01)
PCT_UNITS = {"calls/d", "transits/d", "US$"}   # moves said in % of the previous value
SNAP_KEYS = ("id", "group", "label", "value", "unit", "chg", "chg_unit", "dir", "note", "asof", "stale", "error")

DDL = """
CREATE TABLE IF NOT EXISTS hermes_brief (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  day TEXT NOT NULL,            -- local date of the delivery (YYYY-MM-DD)
  lang TEXT NOT NULL,           -- pt | en
  content TEXT NOT NULL,        -- digest | ai
  trigger TEXT NOT NULL,        -- schedule | manual
  ts TEXT NOT NULL,             -- UTC ISO
  headline TEXT NOT NULL,
  points TEXT NOT NULL,         -- JSON [{signal, text, direction}]
  watch TEXT NOT NULL,          -- JSON [str]
  since TEXT,                   -- day of the strip it was compared with (digest)
  tiles TEXT NOT NULL,          -- JSON: the signal tiles of that day (SNAP_KEYS), for the next comparison
  inbox_id TEXT, cost REAL, model TEXT);
CREATE INDEX IF NOT EXISTS ix_hermes_brief_day ON hermes_brief(day, lang);
"""

_tls = threading.local()
_run_lock = threading.Lock()
_threads = {"started": False}


class Busy(ValueError):
    """HTTP 409 (app._run sends `status` / `payload` of a ValueError)."""

    status = 409

    def __init__(self):
        super().__init__("uma entrega já está em andamento / a delivery is already running")
        self.payload = {"error": str(self), "code": "hermes_running"}


def _db():
    conn = store.db()
    if getattr(_tls, "conn", None) is not conn:
        conn.executescript(DDL)
        _tls.conn = conn
    return conn


def _kv(key: str) -> dict:
    try:
        d = json.loads(store.kv_get(key) or "null")
    except ValueError:
        d = None
    return d if isinstance(d, dict) else {}


def _now() -> datetime:
    return datetime.now().astimezone()


# ------------------------------------------------------------------ settings

def settings() -> dict:
    d = _kv(SETTINGS_KEY)
    hour = d.get("hour")
    return {"enabled": d.get("enabled") is True,
            "hour": hour if isinstance(hour, int) and not isinstance(hour, bool) and 0 <= hour <= 23 else DEFAULTS["hour"],
            "lang": "en" if d.get("lang") == "en" else "pt",
            "content": d.get("content") if d.get("content") in CONTENTS else DEFAULTS["content"]}


def clean_settings(body: dict) -> dict:
    """The fields of a POST /api/hermes/settings body that are present, validated (ValueError → HTTP 400)."""
    body = body or {}
    out = {}
    if "enabled" in body:
        if not isinstance(body["enabled"], bool):
            raise ValueError("enabled: true ou false / enabled: true or false")
        out["enabled"] = body["enabled"]
    if "hour" in body:
        h = body["hour"]
        if isinstance(h, bool) or not isinstance(h, int) or not 0 <= h <= 23:
            raise ValueError("hour: 0 a 23 / hour: 0 to 23")
        out["hour"] = h
    if "lang" in body:
        if body["lang"] not in ("pt", "en"):
            raise ValueError("lang: pt ou en / lang: pt or en")
        out["lang"] = body["lang"]
    if "content" in body:
        if body["content"] not in CONTENTS:
            raise ValueError("content: digest ou ai / content: digest or ai")
        out["content"] = body["content"]
    return out


def h_settings(body: dict) -> dict:
    """POST /api/hermes/settings {enabled?, hour?, lang?, content?} → as GET /api/hermes."""
    s = {**settings(), **clean_settings(body)}
    store.kv_set(SETTINGS_KEY, json.dumps(s))
    return h_get({})


# ------------------------------------------------------------------ the comparison (pure)

def tolerance(unit: str | None) -> tuple[float, float]:
    return UNIT_TOL.get(unit or "", DEFAULT_TOL)


def move_scores(prev: list, cur: list, abs_tol: list[float], rel_tol: list[float]) -> list:
    """Kernel. Per index: None when either value is missing, else score = (cur − prev) / max(abs_tol,
    rel_tol·|prev|, 1e-9), set to 0.0 when |score| < 1 (inside the noise band). Lists of equal length."""
    out = []
    for p, c, a, r in zip(prev, cur, abs_tol, rel_tol):
        if p is None or c is None:
            out.append(None)
            continue
        tol = max(a, r * abs(p), 1e-9)
        s = (c - p) / tol
        out.append(s if abs(s) >= 1.0 else 0.0)
    return out


def rank_moves(scores: list) -> list[int]:
    """Kernel. Indexes of the non-zero scores, largest |score| first (ties: lower index first)."""
    idx = [i for i, s in enumerate(scores) if s is not None and s != 0.0]
    return sorted(idx, key=lambda i: (-abs(scores[i]), i))


def _num(v) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


ORDER = {"stance": 0, "up": 1, "down": 1, "gone": 2, "new": 3, "flat": 4, "missing": 5}


def compare(prev: list[dict], cur: list[dict]) -> list[dict]:
    """What changed between two lists of signal tiles (krnsx.h_signals shape), matched by id; pure.

    → one change per tile of `cur`, ordered stance, up/down (largest |score| first), gone, new, flat, missing:
    {id, label, unit, kind, prev, cur, delta, pct, score, prev_note, note, error}. `pct` = Δ / |prev| · 100 when
    prev ≠ 0. A tile whose value is None (or that has an error) counts as having no value."""
    before = {t.get("id"): t for t in prev or [] if isinstance(t, dict)}
    rows = []
    for t in cur or []:
        p = before.get(t.get("id")) or {}
        pv = None if p.get("error") else _num(p.get("value"))
        cv = None if t.get("error") else _num(t.get("value"))
        rows.append((t, p, pv, cv))
    tols = [tolerance(t.get("unit")) for t, _, _, _ in rows]
    scores = move_scores([r[2] for r in rows], [r[3] for r in rows], [a for a, _ in tols], [b for _, b in tols])
    out = []
    for (t, p, pv, cv), s in zip(rows, scores):
        if cv is None:
            kind = "gone" if pv is not None else "missing"
        elif pv is None:
            kind = "new"
        elif t.get("group") == "policy" and p.get("note") and t.get("note") and p.get("note") != t.get("note"):
            kind = "stance"
        else:
            kind = "up" if s and s > 0 else "down" if s and s < 0 else "flat"
        delta = None if pv is None or cv is None else cv - pv
        out.append({"id": t.get("id"), "label": t.get("label"), "unit": t.get("unit") or "", "kind": kind,
                    "prev": pv, "cur": cv, "delta": None if delta is None else round(delta, 6),
                    "pct": None if delta is None or not pv else round(delta / abs(pv) * 100, 2),
                    "score": None if s is None else round(s, 3), "prev_note": p.get("note"), "note": t.get("note"),
                    "error": t.get("error"), "chg": _num(t.get("chg")), "chg_unit": t.get("chg_unit") or ""})
    rank = {i: k for k, i in enumerate(rank_moves([c["score"] if c["kind"] in ("up", "down") else 0.0 for c in out]))}
    keyed = sorted(range(len(out)), key=lambda i: (ORDER[out[i]["kind"]], rank.get(i, 0), i))
    return [out[i] for i in keyed]


# ------------------------------------------------------------------ the digest (plain sentences from the numbers)

W = {
    "pt": {"up": "subiu", "down": "caiu", "from": "de", "to": "para", "first": "Primeira entrega do Hermes: os níveis de hoje de {n} sinais.",
           "moved": "{k} de {n} sinais mudaram desde {d}. Maior movimento — {top}",
           "still": "Nada se moveu além do ruído desde {d} ({n} sinais comparados).",
           "stance": "{l}: postura mudou de {a} para {b} (tom {x} → {y})", "new": "{l}: voltou a ter dado — {v}",
           "level": "{l}: {v}", "chg": " ({c} em {w})", "nodata": "Sem dado hoje: {xs}.", "stale": "Dado atrasado: {xs}.",
           "flat": "{k} sinais sem mudança relevante (vários são semanais ou mensais).", "none": "nenhum sinal disponível"},
    "en": {"up": "rose", "down": "fell", "from": "from", "to": "to", "first": "Hermes' first delivery: today's levels of {n} signals.",
           "moved": "{k} of {n} signals moved since {d}. Largest move — {top}",
           "still": "Nothing moved beyond the noise since {d} ({n} signals compared).",
           "stance": "{l}: stance changed from {a} to {b} (tone {x} → {y})", "new": "{l}: has data again — {v}",
           "level": "{l}: {v}", "chg": " ({c} over {w})", "nodata": "No data today: {xs}.", "stale": "Stale data: {xs}.",
           "flat": "{k} signals without a relevant change (several are weekly or monthly).", "none": "no signal available"},
}


def fmt_num(v: float | None, lang: str, dec: int | None = None) -> str:
    if v is None:
        return "—"
    if dec is None:
        dec = 0 if abs(v) >= 100 else 2
    s = f"{v:,.{dec}f}"
    return s.replace(",", "\x00").replace(".", ",").replace("\x00", ".") if lang == "pt" else s


def _signed(v: float, lang: str, dec: int | None = None) -> str:
    return ("+" if v > 0 else "") + fmt_num(v, lang, dec)


def _val(v: float | None, unit: str, lang: str) -> str:
    if unit == "tone":
        return _signed(v, lang, 2) if v is not None else "—"
    s = fmt_num(v, lang)
    return f"{s} {unit}".strip() if unit and unit != "%" else f"{s}%" if unit == "%" else s


def _label(c: dict, lang: str) -> str:
    lab = c.get("label")
    if isinstance(lab, list) and lab:
        return str(lab[1] if lang == "en" and len(lab) > 1 else lab[0])
    return str(lab or c.get("id") or "?")


def _day(d: str | None, lang: str) -> str:
    if not d:
        return "—"
    try:
        x = date.fromisoformat(d[:10])
    except ValueError:
        return d
    return f"{x:%d/%m/%Y}" if lang == "pt" else x.isoformat()


def sentence(c: dict, lang: str) -> str:
    """One plain sentence for one change of compare()."""
    w = W[lang]
    lab, unit = _label(c, lang), c["unit"]
    if c["kind"] == "stance":
        return w["stance"].format(l=lab, a=c["prev_note"], b=c["note"], x=_val(c["prev"], unit, lang), y=_val(c["cur"], unit, lang))
    if c["kind"] in ("up", "down"):
        if unit in PCT_UNITS and c["pct"] is not None:
            d = f"{_signed(c['pct'], lang, 1)}%"
        elif unit == "%":
            d = f"{_signed(c['delta'] * 100, lang, 0)} bp"
        else:
            d = _signed(c["delta"], lang, 2 if unit == "tone" or abs(c["delta"]) < 100 else 0)
        return f"{lab}: {w[c['kind']]} {w['from']} {_val(c['prev'], unit, lang)} {w['to']} {_val(c['cur'], unit, lang)} ({d})"
    if c["kind"] == "new":
        return w["new"].format(l=lab, v=_val(c["cur"], unit, lang))
    s = w["level"].format(l=lab, v=_val(c["cur"], unit, lang))
    if c.get("chg") is not None and c.get("chg_unit"):
        s += w["chg"].format(c=_signed(c["chg"], lang, 1 if abs(c["chg"]) < 100 else 0), w=c["chg_unit"])
    return s + (f" — {c['note']}" if c.get("note") and unit == "tone" else "")


def digest(changes: list[dict], since: str | None, lang: str, stale: list[str] | None = None) -> dict:
    """The deterministic brief from compare()'s output: {headline, points: [{signal, text, direction}], watch}.
    `direction` is the direction of the number (up / down / neutral), not a reading for risk assets."""
    lang = "en" if lang == "en" else "pt"
    w = W[lang]
    have = [c for c in changes if c["cur"] is not None]
    gone = [_label(c, lang) for c in changes if c["kind"] in ("gone", "missing")]
    pts = []
    if since is None:
        headline = w["first"].format(n=len(have)) if have else w["none"]
        for c in have[:MAX_POINTS]:
            pts.append({"signal": _label(c, lang), "text": sentence({**c, "kind": "flat"}, lang),
                        "direction": "up" if (c.get("chg") or 0) > 0 else "down" if (c.get("chg") or 0) < 0 else "neutral"})
    else:
        moved = [c for c in changes if c["kind"] in ("stance", "up", "down", "new")]
        for c in moved[:MAX_POINTS]:
            pts.append({"signal": _label(c, lang), "text": sentence(c, lang),
                        "direction": "up" if c["kind"] == "up" or (c["kind"] == "stance" and (c["delta"] or 0) > 0) else
                                     "down" if c["kind"] == "down" or (c["kind"] == "stance" and (c["delta"] or 0) < 0) else "neutral"})
        if moved:
            headline = w["moved"].format(k=len(moved), n=len(have), d=_day(since, lang), top=sentence(moved[0], lang))
        else:
            headline = w["still"].format(d=_day(since, lang), n=len(have)) if have else w["none"]
        flat = sum(1 for c in changes if c["kind"] == "flat")
        if flat and len(pts) < MAX_POINTS:
            room = MAX_POINTS - len(pts)
            for c in [c for c in changes if c["kind"] == "flat"][:min(room, 3 if moved else 4)]:
                pts.append({"signal": _label(c, lang), "text": sentence(c, lang), "direction": "neutral"})
    watch = []
    if since is not None:
        flat = sum(1 for c in changes if c["kind"] == "flat")
        if flat:
            watch.append(w["flat"].format(k=flat))
    if gone:
        watch.append(w["nodata"].format(xs=", ".join(gone)))
    if stale:
        watch.append(w["stale"].format(xs=", ".join(stale)))
    return {"headline": headline[:400], "points": pts, "watch": watch}


# ------------------------------------------------------------------ storage

def _snap(tiles: list[dict]) -> list[dict]:
    return [{k: t.get(k) for k in SNAP_KEYS} for t in tiles if isinstance(t, dict)]


def _row(r: dict, with_tiles: bool = False) -> dict:
    out = {k: r[k] for k in ("id", "day", "lang", "content", "trigger", "ts", "headline", "since", "inbox_id", "cost", "model")}
    out["points"] = json.loads(r["points"] or "[]")
    out["watch"] = json.loads(r["watch"] or "[]")
    if with_tiles:
        out["tiles"] = json.loads(r["tiles"] or "[]")
    return out


def previous(day: str) -> dict | None:
    """The newest delivery of a day before `day`, with its tiles (the strip to compare with)."""
    r = _db().execute("SELECT * FROM hermes_brief WHERE day < ? ORDER BY day DESC, id DESC LIMIT 1", (day,)).fetchone()
    return _row(dict(r), True) if r else None


def delivered(day: str, lang: str) -> dict | None:
    r = _db().execute("SELECT * FROM hermes_brief WHERE day=? AND lang=? ORDER BY id DESC LIMIT 1", (day, lang)).fetchone()
    return _row(dict(r)) if r else None


def history(limit: int = HISTORY_SHOWN) -> list[dict]:
    return [_row(dict(r)) for r in _db().execute("SELECT * FROM hermes_brief ORDER BY ts DESC, id DESC LIMIT ?", (limit,))]


def _save(row: dict) -> int:
    conn = _db()
    with store._transaction(conn):
        cur = conn.execute(
            "INSERT INTO hermes_brief (day, lang, content, trigger, ts, headline, points, watch, since, tiles, inbox_id, cost, model) "
            "VALUES (:day, :lang, :content, :trigger, :ts, :headline, :points, :watch, :since, :tiles, :inbox_id, :cost, :model)",
            {**row, "points": json.dumps(row["points"], ensure_ascii=False), "watch": json.dumps(row["watch"], ensure_ascii=False),
             "tiles": json.dumps(row["tiles"], ensure_ascii=False)})
        conn.execute("DELETE FROM hermes_brief WHERE id NOT IN (SELECT id FROM hermes_brief ORDER BY ts DESC, id DESC LIMIT ?)", (MAX_ROWS,))
    return int(cur.lastrowid)


def _set_state(day: str, status: str, note: str | None, trigger: str, count_attempt: bool) -> dict:
    st = _kv(STATE_KEY)
    if st.get("day") != day:
        st = {"day": day, "attempts": 0}
    if count_attempt:
        st["attempts"] = int(st.get("attempts") or 0) + 1
    st.update(last_at=now_iso(), status=status, note=note, trigger=trigger)
    store.kv_set(STATE_KEY, json.dumps(st, ensure_ascii=False))
    return st


# ------------------------------------------------------------------ the inbox item

def inbox_kind() -> str:
    """"brief" once aiwatch.KINDS has it (and the inbox UI a label for it), else "note" (accepted today)."""
    return "brief" if "brief" in aiwatch.KINDS else "note"


def inbox_text(points: list[dict], watch: list[str], lang: str, footer: str | None = None) -> str:
    lines = []
    for p in points:
        sig, txt = str(p.get("signal") or ""), str(p.get("text") or "")
        lines.append(f"• {txt}" if not sig or txt.startswith(sig) else f"• {sig}: {txt}")
    if watch:
        lines.append(("A observar: " if lang == "pt" else "Watch: ") + " · ".join(watch))
    if footer:
        lines.append(footer)
    return "\n".join(lines)[:4000]


# ------------------------------------------------------------------ delivery

def ai_ready() -> str | None:
    """Why the AI brief cannot be generated at all (no key, no consent), else None."""
    try:
        ai._key()
        ai.require_consent()
    except ValueError as e:
        return str(e)
    return None


def background_block() -> str | None:
    """Why a scheduled AI brief may not run now (the rule of every background AI job), else None."""
    why = aiwatch.auto_off() or aiwatch.gate() or ai_ready()
    if why:
        return why
    if aiwatch._allowance_left() < BRIEF_RESERVE_USD:
        cap = aiwatch.allowance()["cap_usd"]
        return (f"limite diário de IA em segundo plano (US$ {cap:.2f}) sem folga para o resumo / the daily background AI "
                f"allowance (US$ {cap:.2f}) has no room left for the brief")
    return None


def deliver(trigger: str = "manual", lang: str | None = None, content: str | None = None, now: datetime | None = None) -> dict:
    """Build today's brief and file it in the inbox. trigger: schedule | manual. → {status: delivered | skipped |
    failed, note?, brief?, item?}. A busy delivery → Busy (409)."""
    if not _run_lock.acquire(blocking=False):
        raise Busy()
    try:
        return _deliver(trigger, lang, content, now or _now())
    finally:
        _run_lock.release()


def _deliver(trigger: str, lang: str | None, content: str | None, now: datetime) -> dict:
    s = settings()
    lang = lang if lang in ("pt", "en") else s["lang"]
    content = content if content in CONTENTS else s["content"]
    day = now.date().isoformat()
    sched = trigger == "schedule"
    if content == "ai" and sched:
        why = background_block()
        if why:
            _set_state(day, "skipped", why, trigger, True)
            return {"status": "skipped", "note": why}
    try:
        tiles = krnsx.h_signals({})["tiles"]
    except (SourceError, ValueError, LookupError) as e:
        note = f"faixa de sinais indisponível / signal strip unavailable: {e}"[:400]
        _set_state(day, "failed", note, trigger, sched)
        return {"status": "failed", "note": note}
    prev = previous(day)
    changes = compare(prev["tiles"] if prev else [], tiles)
    dg = digest(changes, prev["day"] if prev else None, lang,
                stale=[_label(t, lang) for t in tiles if t.get("stale") and not t.get("error")])
    cost = model = None
    if content == "ai":
        body = {"lang": lang, **({"feature_class": aibudget.BACKGROUND} if sched else {})}
        try:
            r = krnsx.h_brief(body)
        except (SourceError, ValueError) as e:
            note = str(e)[:400]
            _set_state(day, "failed", note, trigger, sched)
            return {"status": "failed", "note": note}
        if r.get("disabled"):
            _set_state(day, "skipped", r["disabled"], trigger, sched)
            return {"status": "skipped", "note": r["disabled"]}
        headline = r.get("headline") or dg["headline"]
        points = [{"signal": p.get("signal"), "text": p.get("text"), "direction": p.get("direction")} for p in r.get("points") or []]
        watch = list(r.get("watch") or [])
        model = r.get("model")
        cost = None if r.get("cached") else r.get("cost")
        footer = ("Desde a entrega anterior: " if lang == "pt" else "Since the previous delivery: ") + dg["headline"] if prev else None
        text = inbox_text(points, watch, lang, footer)
    else:
        headline, points, watch = dg["headline"], dg["points"], dg["watch"]
        text = inbox_text(points, watch, lang, "Sem IA: números da faixa de sinais do KRNS." if lang == "pt" else
                          "No AI: numbers of the KRNS signal strip.")
    item = aiwatch.add_item(inbox_kind(), f"Hermes · {headline}", text, link=INBOX_LINK, cost=cost,
                            ref=f"hermes:{day}:{lang}", basis=content)
    row = {"day": day, "lang": lang, "content": content, "trigger": trigger, "ts": now_iso(), "headline": headline,
           "points": points, "watch": watch, "since": prev["day"] if prev else None, "tiles": _snap(tiles),
           "inbox_id": item["id"], "cost": cost, "model": model}
    row["id"] = _save(row)
    _set_state(day, "delivered", None, trigger, sched)
    out = {k: v for k, v in row.items() if k != "tiles"}
    return {"status": "delivered", "brief": out, "item": item, "changes": changes}


# ------------------------------------------------------------------ scheduling

def is_due(enabled: bool, hour: int, now_hour: int, done_today: bool, attempts: int, minutes_since_last: float | None) -> bool:
    """Pure: the daily job runs once after `hour` (local), at most MAX_ATTEMPTS tries RETRY_MIN minutes apart."""
    if not enabled or done_today or now_hour < hour or attempts >= MAX_ATTEMPTS:
        return False
    return minutes_since_last is None or minutes_since_last >= RETRY_MIN


def tick(now: datetime | None = None) -> dict | None:
    """One scheduler round (the hook the worker calls): deliver today's brief when it is due. → deliver()'s result
    or None when nothing was due. Never raises."""
    try:
        now = now or _now()
        s = settings()
        day = now.date().isoformat()
        st = _kv(STATE_KEY)
        same = st.get("day") == day
        last = None
        if same and isinstance(st.get("last_at"), str):
            try:
                last = (now - datetime.fromisoformat(st["last_at"].replace("Z", "+00:00"))).total_seconds() / 60
            except (ValueError, TypeError):
                last = None
        if not is_due(s["enabled"], s["hour"], now.hour, delivered(day, s["lang"]) is not None,
                      int(st.get("attempts") or 0) if same else 0, last if same and st.get("trigger") == "schedule" else None):
            return None
        return deliver("schedule", now=now)
    except Busy:
        return None
    except Exception as e:  # noqa: BLE001 — the scheduler never dies
        return {"status": "failed", "note": f"{type(e).__name__}: {e}"[:300]}


def _loop():
    time.sleep(30)  # let the worker settle first
    while True:
        try:
            tick()
        finally:
            store.close()
        time.sleep(TICK_S)


def start() -> None:
    """The daily job's thread while the worker runs (idempotent; app._start_pollers, never the unit tests; no-op in
    fixtures mode)."""
    if config.MODE == "fixtures" or _threads["started"]:
        return
    _threads["started"] = True
    threading.Thread(target=_loop, daemon=True, name="hermes").start()


def next_at(s: dict, now: datetime, done_today: bool) -> str | None:
    if not s["enabled"]:
        return None
    slot = datetime.combine(now.date() + timedelta(days=1 if done_today else 0), datetime.min.time().replace(hour=s["hour"]), tzinfo=now.tzinfo)
    return slot.isoformat(timespec="minutes")


# ------------------------------------------------------------------ routes

def h_get(q: dict) -> dict:
    """GET /api/hermes → {settings, status, today, history, note}. status: {state (the last try today: status, note,
    trigger, attempts), next_at, ai (why the AI brief cannot run, or null), background (why a scheduled AI brief
    cannot run, or null), allowance}. today: the newest delivery of today in the settings' language. history: the
    last HISTORY_SHOWN deliveries. Reads only; nothing is fetched or generated."""
    s = settings()
    now = _now()
    day = now.date().isoformat()
    today = delivered(day, s["lang"])
    st = _kv(STATE_KEY)
    try:
        allowance = aiwatch.allowance()
    except Exception:  # noqa: BLE001
        allowance = None
    return {"settings": s, "today": today, "history": history(),
            "status": {"state": st if st.get("day") == day else None, "next_at": next_at(s, now, today is not None),
                       "ai": ai_ready(), "background": background_block() if s["content"] == "ai" else None,
                       "allowance": allowance, "auto_off": aiwatch.auto_off(), "busy": _run_lock.locked()},
            "day": day, "inbox_kind": inbox_kind(),
            "note": ["Resumo diário da faixa de sinais do KRNS na caixa de entrada (WATCH). Sem IA por padrão: o que mudou desde a entrega anterior, dos números.",
                     "Daily brief of the KRNS signal strip in the inbox (WATCH). No AI by default: what changed since the previous delivery, from the numbers."]}


def h_run(body: dict) -> dict:
    """POST /api/hermes/run {lang?, content?} → {result: deliver()'s result, ...GET /api/hermes}. Delivers now, on a
    click: a new inbox item even when today's brief was already delivered."""
    body = body or {}
    clean = clean_settings({k: body[k] for k in ("lang", "content") if k in body})
    res = deliver("manual", clean.get("lang"), clean.get("content"))
    res.pop("changes", None)
    return {"result": res, **h_get({})}


ROUTES_GET = [
    (r"^/api/hermes$", h_get),
]
ROUTES_POST = [
    (r"^/api/hermes/settings$", h_settings),
    (r"^/api/hermes/run$", h_run),
]
