"""VINT: data revision history (vintages) for macro series — "what did we know, and when".

Series ids are the SERIES ids (`/api/series/<id>`): FRED:GDPC1, SGS:433, IPEA:<code>, IMF:<ind>.<ISO3>.

* FRED ids → ALFRED, the St. Louis Fed's vintage archive, through the same FRED API key
  (config.FRED_API_KEY). One `fred/series/vintagedates` call lists the vintages; `fred/series/observations`
  with realtime_start/realtime_end returns every value of every observation together with the real-time
  period in which it was the published figure (inclusive on both ends; 9999-12-31 = still current). FRED
  allows at most 2000 vintage dates per real-time period in JSON, so long daily histories are fetched in
  chunks and the pieces are merged back. Requests are throttled to FRED's 120/min per key, cached in the
  `vintage_obs` table and refreshed every 6 h; on a refresh the observations are only re-downloaded when
  the vintage list changed.
* BCB SGS, Ipeadata (IBGE and others) and the IMF WEO table have no vintage API → local capture.
  `record_vintage(sid, points, fetched_at)` stores, per series and observation date, each run of identical
  values with when it was first and last seen; every fetch the worker makes then extends the revision
  history from the first capture onwards. `wrap(app._series)` installs that as one line in app.py.
  Daily series (fixings, policy rates) and PTAX/ECB fixings are not revised and are not captured.

First-seen times of local captures are fetch times (UTC), not official release times: a revision is dated
when the terminal first saw it.
"""

import bisect
import functools
import json
import math
import threading
import time
import traceback
import urllib.parse
from datetime import date, datetime, timedelta

from . import config, store
from .kvcache import cached
from .net import MIN_INTERVAL, SourceError, get_json, now_iso

SOURCE = "ALFRED"
API = "https://api.stlouisfed.org/fred"
TTL = 6 * 3600
WEEK = 7 * 86400
MAX_YEARS = 80
DEFAULT_YEARS = 10
MAX_VINTAGES = 1900   # FRED: at most 2000 vintage dates per real-time period (JSON); keep a margin
OBS_LIMIT = 100000    # FRED maximum page size for series/observations
VD_LIMIT = 10000      # FRED maximum page size for series/vintagedates
OPEN_END = "9999-12-31"
RELEASE_GAP_DAYS = 35  # a captured value counts as "seen at release" if the previous capture is this recent
NO_CAPTURE = {"FRED", "PTAX", "ECB"}  # FRED: ALFRED has the history; PTAX/ECB fixings are never revised
SKIP_FREQS = {"D"}
NO_KEY = ("FRED_API_KEY não configurada — o ALFRED (vintages dos EUA) usa a chave gratuita do FRED "
          "(fred.stlouisfed.org/docs/api/api_key.html); cadastre-a em SOURCES")

MIN_INTERVAL.setdefault(SOURCE, 0.5)  # FRED documents 120 requests/minute per key

SCHEMA = """
CREATE TABLE IF NOT EXISTS vintage_obs (
  sid TEXT NOT NULL,          -- SERIES id, e.g. SGS:433, FRED:GDPC1
  date TEXT NOT NULL,         -- observation date
  value REAL NOT NULL,
  first_seen TEXT NOT NULL,   -- ALFRED: realtime_start (day); capture: first fetch time (UTC ISO)
  last_seen TEXT NOT NULL,    -- ALFRED: realtime_end (inclusive, 9999-12-31 = current); capture: last fetch that showed it
  origin TEXT NOT NULL,       -- ALFRED | capture | cache (backfilled from macro_obs)
  PRIMARY KEY (sid, date, first_seen)
);
CREATE TABLE IF NOT EXISTS vintage_capture (
  sid TEXT NOT NULL, fetched_at TEXT NOT NULL, origin TEXT NOT NULL,
  n_obs INTEGER NOT NULL, obs_from TEXT, obs_to TEXT, n_new INTEGER NOT NULL, n_revised INTEGER NOT NULL,
  PRIMARY KEY (sid, fetched_at)
);
"""

_tls = threading.local()
_write = threading.Lock()
_glock = threading.Lock()
_locks: dict[str, threading.Lock] = {}
_memo: dict[str, tuple[str, str]] = {}   # sid -> (fetched_at, obs_from) of the last capture recorded
_backfilled: set[str] = set()


def _db():
    conn = store.db()
    if getattr(_tls, "conn", None) is not conn:
        conn.executescript(SCHEMA)
        _tls.conn = conn
    return conn


def _lock_for(key: str) -> threading.Lock:
    with _glock:
        return _locks.setdefault(key, threading.Lock())


def _num(x) -> float | None:
    if x is None or x in (".", ""):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _same(a: float, b: float) -> bool:
    return abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))


def _day(x: str | None) -> str | None:
    """YYYY-MM-DD from a query value (an '@' prefix is accepted); ValueError when malformed."""
    if not x:
        return None
    x = x.strip().lstrip("@")
    try:
        return date.fromisoformat(x[:10]).isoformat()
    except ValueError:
        raise ValueError(f"data inválida: {x!r} (use AAAA-MM-DD) / invalid date: {x!r} (use YYYY-MM-DD)") from None


def _next_day(d: str) -> str:
    return OPEN_END if d >= OPEN_END else (date.fromisoformat(d[:10]) + timedelta(days=1)).isoformat()


def norm_sid(sid: str) -> str:
    sid = urllib.parse.unquote(sid).strip().upper()
    if ":" not in sid:
        raise ValueError("id de série no formato do SERIES, ex.: FRED:GDPC1, SGS:433, IPEA:<código> / series id in the SERIES format, e.g. FRED:GDPC1, SGS:433, IPEA:<code>")
    return sid


def _years(q: dict) -> int:
    y = (q.get("years") or "").strip().upper().removesuffix("Y")
    if y == "MAX":
        return MAX_YEARS
    try:
        return max(1, min(int(y or DEFAULT_YEARS), MAX_YEARS))
    except ValueError:
        raise ValueError("years: número de anos (1–80) ou MAX / years: number of years (1–80) or MAX") from None


# ------------------------------------------------------------------ local capture (BCB SGS, Ipeadata, IMF WEO)

def _latest_runs(conn, sid: str) -> dict[str, dict]:
    rows = conn.execute(
        "SELECT v.date, v.value, v.first_seen, v.last_seen FROM vintage_obs v "
        "JOIN (SELECT date, MAX(first_seen) fs FROM vintage_obs WHERE sid=? GROUP BY date) m "
        "ON v.date = m.date AND v.first_seen = m.fs WHERE v.sid=?", (sid, sid)).fetchall()
    return {r["date"]: dict(r) for r in rows}


def record_vintage(sid: str, points, fetched_at: str, origin: str = "capture") -> dict:
    """Record one fetch of a series. `points`: [{"date", "value"}] or [(date, value)]; `fetched_at`: when the
    values were fetched (ISO; use the series' ingested_at). Per observation date a new run starts when the
    value differs from the latest run; an unchanged value only moves last_seen forward. A fetch older than
    what is already known for a date is ignored for that date. Missing values are skipped."""
    sid = sid.upper()
    pts: dict[str, float] = {}
    for p in points:
        d, v = (p.get("date"), p.get("value")) if isinstance(p, dict) else (p[0], p[1])
        v = _num(v)
        if d and v is not None:
            pts[str(d)[:10]] = v
    stats = {"sid": sid, "fetched_at": fetched_at, "n_obs": len(pts), "new": 0, "revised": 0, "unchanged": 0, "ignored": 0}
    if not pts:
        return stats
    with _write:
        conn = _db()
        latest = _latest_runs(conn, sid)
        ins, touch = [], []
        for d, v in sorted(pts.items()):
            r = latest.get(d)
            if r is None:
                ins.append((sid, d, v, fetched_at, fetched_at, origin))
                stats["new"] += 1
            elif fetched_at < r["last_seen"]:
                stats["ignored"] += 1
            elif _same(r["value"], v):
                if fetched_at > r["last_seen"]:
                    touch.append((fetched_at, sid, d, r["first_seen"]))
                stats["unchanged"] += 1
            else:
                ins.append((sid, d, v, fetched_at, fetched_at, origin))  # same fetch time as the run: replaced
                stats["revised"] += 1
        conn.executemany("INSERT OR REPLACE INTO vintage_obs VALUES (?,?,?,?,?,?)", ins)
        conn.executemany("UPDATE vintage_obs SET last_seen=? WHERE sid=? AND date=? AND first_seen=?", touch)
        dates = sorted(pts)
        if stats["ignored"] < len(pts):  # a fetch older than everything it touches is not a capture
            conn.execute(
                "INSERT INTO vintage_capture VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(sid, fetched_at) DO UPDATE SET "
                "n_obs=max(n_obs, excluded.n_obs), obs_from=min(obs_from, excluded.obs_from), "
                "obs_to=max(obs_to, excluded.obs_to), n_new=n_new+excluded.n_new, n_revised=n_revised+excluded.n_revised",
                (sid, fetched_at, origin, len(pts), dates[0], dates[-1], stats["new"], stats["revised"]))
        conn.commit()
    return stats


def _freq(s: dict, obs: list[dict]) -> str:
    if s.get("freq"):
        return s["freq"]
    from .ecst import infer_freq  # lazy: ecst pulls in fx/bcb
    return infer_freq(obs)


def _capturable(sid: str) -> bool:
    return config.MODE != "fixtures" and sid.split(":", 1)[0].upper() not in NO_CAPTURE


def capture(s: dict) -> dict:
    """Record a series dict as returned by app._series (keys id, obs, ingested_at, freq). Returns `s`
    unchanged and never raises, so it can sit in the SERIES path. Repeat calls for the same fetch are free."""
    try:
        _capture(s)
    except Exception:  # never break SERIES/ECON/CALC over the revision log
        traceback.print_exc()
    return s


def _capture(s: dict) -> dict | None:
    sid = (s or {}).get("id") or ""
    fetched = s.get("ingested_at") if s else None
    if not sid or not fetched or not _capturable(sid) or str(s.get("source", "")).startswith("FIXTURE"):
        return None
    obs = [o for o in s.get("obs") or [] if o.get("value") is not None]
    if not obs or _freq(s, obs) in SKIP_FREQS:
        return None
    sid = sid.upper()
    lo = min(o["date"] for o in obs)
    m = _memo.get(sid)
    if m and m[0] == fetched and m[1] <= lo:
        return None
    _db()
    seen = store.one("SELECT obs_from FROM vintage_capture WHERE sid=? AND fetched_at=?", (sid, fetched))
    if seen and seen["obs_from"] and seen["obs_from"] <= lo:
        _memo[sid] = (fetched, seen["obs_from"])
        return None
    st = record_vintage(sid, obs, fetched)
    _memo[sid] = (fetched, lo)
    return st


def backfill(sid: str) -> int:
    """Seed the revision log from the macro_obs cache, once per series and only while the series has no
    vintage rows yet: the cached values become the first vintage, dated by their ingestion time. Call it
    before a fetch that may overwrite the cache (wrap() does)."""
    sid = sid.upper()
    if sid in _backfilled or not _capturable(sid):
        return 0
    _db()
    if store.one("SELECT 1 AS x FROM vintage_obs WHERE sid=? LIMIT 1", (sid,)):
        _backfilled.add(sid)
        return 0
    rows = store.rows("SELECT date, value, ingested_at FROM macro_obs WHERE series=? AND value IS NOT NULL ORDER BY date", (sid,))
    _backfilled.add(sid)
    if not rows or _freq({}, rows) in SKIP_FREQS:
        return 0
    groups: dict[str, list] = {}
    for r in rows:
        groups.setdefault(r["ingested_at"], []).append(r)
    n = 0
    for ing in sorted(groups):
        n += record_vintage(sid, groups[ing], ing, origin="cache")["new"]
    return n


def wrap(fn):
    """Decorate app._series so every fetch is captured: `_series = vintages.wrap(_series)` right after its def."""
    if getattr(fn, "_vint_wrapped", False):
        return fn

    @functools.wraps(fn)
    def series(sid: str, years: int):
        if not _capturable(sid):
            return fn(sid, years)
        try:
            backfill(sid)  # before the fetch overwrites macro_obs
        except Exception:
            traceback.print_exc()
        return capture(fn(sid, years))

    series._vint_wrapped = True
    return series


# ------------------------------------------------------------------ ALFRED (FRED vintages)

def _fred(path: str, **params) -> dict:
    key = config.FRED_API_KEY
    if not key:
        raise SourceError(SOURCE, NO_KEY)
    params.update(api_key=key, file_type="json")
    try:
        return get_json(f"{API}/{path}?{urllib.parse.urlencode(params)}", SOURCE, timeout=60)
    except SourceError as e:  # messages never carry the URL (it holds the key)
        if e.status == 429:
            raise SourceError(SOURCE, "limite do FRED excedido (120 requisições/min por chave) — tente de novo em 1 minuto / FRED limit exceeded (120 requests/min per key) — try again in 1 minute", 429) from None
        if e.status == 400:
            raise SourceError(SOURCE, f"FRED recusou a consulta de {params.get('series_id')} (HTTP 400: série inexistente ou parâmetro inválido) / FRED refused the query for {params.get('series_id')} (HTTP 400: nonexistent series or invalid parameter)", 400) from None
        raise


def vintage_dates(code: str) -> list[str]:
    out, offset = [], 0
    while True:
        d = _fred("series/vintagedates", series_id=code, limit=VD_LIMIT, offset=offset)
        got = d.get("vintage_dates") or []
        out += got
        offset += len(got)
        if not got or offset >= int(d.get("count") or 0):
            return out


def merge_runs(rows: list[dict]) -> list[list]:
    """ALFRED rows → [date, value, realtime_start, realtime_end] runs; joins pieces split at chunk borders."""
    out: list[list] = []
    for r in sorted(rows, key=lambda r: (r["date"], r["realtime_start"])):
        v = _num(r.get("value"))
        if v is None:
            continue
        last = out[-1] if out else None
        if last and last[0] == r["date"] and _same(last[1], v) and _next_day(last[3]) >= r["realtime_start"]:
            last[3] = max(last[3], r["realtime_end"])
            continue
        out.append([r["date"], v, r["realtime_start"], r["realtime_end"]])
    return out


def realtime_runs(code: str, obs_start: str, vdates: list[str]) -> list[list]:
    """Every value of every observation since obs_start, with its real-time period, in ≤ MAX_VINTAGES chunks."""
    if not vdates:
        return []
    vs = vdates[max(0, bisect.bisect_left(vdates, obs_start) - 1):]
    groups = [vs[k:k + MAX_VINTAGES] for k in range(0, len(vs), MAX_VINTAGES)]
    rows: list[dict] = []
    for gi, g in enumerate(groups):
        end = OPEN_END if gi == len(groups) - 1 else (date.fromisoformat(groups[gi + 1][0]) - timedelta(days=1)).isoformat()
        offset = 0
        while True:
            d = _fred("series/observations", series_id=code, realtime_start=g[0], realtime_end=end,
                      observation_start=obs_start, limit=OBS_LIMIT, offset=offset)
            got = d.get("observations") or []
            rows += got
            offset += len(got)
            if not got or offset >= int(d.get("count") or 0):
                break
    return merge_runs(rows)


def alfred_refresh(code: str, years: int) -> dict:
    """Bring the ALFRED cache of one series up to date; returns its meta (+ stale/error on a failed refresh)."""
    code = code.upper()
    sid, key = f"FRED:{code}", f"alfred:{code}"
    with _lock_for(sid):
        raw = store.kv_get(key)
        meta = json.loads(raw) if raw else None
        if meta and time.time() - meta["epoch"] < TTL and meta["years"] >= years:
            return {**meta, "stale": False, "error": None}
        want = min(MAX_YEARS, max(years, meta["years"] if meta else 0))
        try:
            vd = vintage_dates(code)
            if meta and meta["years"] >= want and vd and vd[-1] == meta.get("last_vintage") and len(vd) == meta.get("n_vintages"):
                meta["epoch"] = time.time()  # nothing released since the last download
                store.kv_set(key, json.dumps(meta))
                return {**meta, "stale": False, "error": None}
            obs_start = (date.today() - timedelta(days=int(365.25 * want))).isoformat()
            runs = realtime_runs(code, obs_start, vd)
            with _write:
                conn = _db()
                conn.execute("DELETE FROM vintage_obs WHERE sid=? AND origin=? AND date>=?", (sid, SOURCE, obs_start))
                conn.executemany("INSERT OR REPLACE INTO vintage_obs VALUES (?,?,?,?,?,?)",
                                 [(sid, d, v, rs, re, SOURCE) for d, v, rs, re in runs])
                conn.commit()
            meta = {"epoch": time.time(), "ingested_at": now_iso(), "years": want, "obs_start": obs_start,
                    "first_vintage": vd[0] if vd else None, "last_vintage": vd[-1] if vd else None, "n_vintages": len(vd)}
            store.kv_set(f"alfred-vd:{code}", json.dumps(vd))
            store.kv_set(key, json.dumps(meta))
            return {**meta, "stale": False, "error": None}
        except SourceError as e:
            if meta:
                return {**meta, "stale": True, "error": str(e)}
            raise


def _fred_info(code: str) -> dict:
    from .ecst import US_PANEL
    from .sources import fred
    for _, sid, pt, en, _kind, unit in US_PANEL:
        if sid == f"FRED:{code}":
            return {"label": pt, "label_en": en, "unit": unit, "freq": None}
    if code in fred.CATALOG:
        return {"label": fred.CATALOG[code][0], "unit": fred.CATALOG[code][1], "freq": None}
    try:
        s, _, _ = cached(f"alfred-info:{code}", WEEK, lambda: (_fred("series", series_id=code).get("seriess") or [{}])[0])
        return {"label": s.get("title") or code, "unit": s.get("units_short") or "", "freq": s.get("frequency_short")}
    except SourceError:
        return {"label": code, "unit": "", "freq": None}


# ------------------------------------------------------------------ reading

def _runs(sid: str, start: str) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for r in store.rows("SELECT date, value, first_seen, last_seen, origin FROM vintage_obs WHERE sid=? AND date>=? "
                        "ORDER BY date, first_seen", (sid, start)):
        out.setdefault(r["date"], []).append(r)
    return out


def _captures(sid: str) -> list[dict]:
    return store.rows("SELECT fetched_at, origin, n_obs, obs_from, obs_to, n_new, n_revised FROM vintage_capture "
                      "WHERE sid=? ORDER BY fetched_at", (sid,))


def _series_fn():
    """app._series (wrapped or not); a function so tests can patch it without importing app."""
    from . import app  # lazy: app imports this module
    return app._series


def load(sid: str, years: int) -> dict:
    """Refresh what can be refreshed and return everything the views need for one series."""
    sid = norm_sid(sid)
    src, code = sid.split(":", 1)
    start = (date.today() - timedelta(days=int(365.25 * years))).isoformat()
    _db()
    d = {"id": sid, "years": years, "start": start, "stale": False, "error": None, "ingested_at": None, "captures": []}
    if src == "FRED":
        d.update(kind="alfred", source=SOURCE, url=f"https://alfred.stlouisfed.org/series?seid={code}", **_fred_info(code))
        try:
            meta = alfred_refresh(code, years)
            d.update(ingested_at=meta["ingested_at"], stale=meta["stale"], error=meta["error"],
                     first_vintage=meta.get("first_vintage"))
        except SourceError as e:
            d.update(error=str(e), stale=True)
        vd = json.loads(store.kv_get(f"alfred-vd:{code}") or "[]")
        d["n_vintages_total"] = len(vd)
        d["first_vintage"] = d.get("first_vintage") or (vd[0] if vd else None)
        d["vintages"] = vd[max(0, bisect.bisect_left(vd, start) - 1):] if vd else []
    elif src in NO_CAPTURE:
        d.update(kind="none", source=src, label=sid, unit="", freq="D", vintages=[])
    else:
        try:
            backfill(sid)
        except Exception:
            traceback.print_exc()
        try:
            s = capture(_series_fn()(sid, years))
            d.update(label=s.get("label") or sid, unit=s.get("unit") or "", freq=s.get("freq") or None, source=s.get("source"),
                     url=s.get("url"), ingested_at=s.get("ingested_at"), stale=bool(s.get("stale")), error=s.get("error"))
            if config.MODE == "fixtures":
                d["error"] = "modo FIXTURE: sem captura de vintages"
            obs = [o for o in s.get("obs") or [] if o.get("value") is not None]
            d["daily"] = bool(obs) and _freq(s, obs) in SKIP_FREQS
        except (SourceError, ValueError, LookupError) as e:
            d.update(label=sid, unit="", freq=None, source=src, error=str(e), stale=True)
        d["kind"] = "none" if d.get("daily") else "capture"
        d["captures"] = _captures(sid)
        d.setdefault("vintages", [])
    d["runs"] = _runs(sid, start) if d["kind"] != "none" else {}
    if d["kind"] == "capture":
        d["vintages"] = sorted({r["first_seen"][:10] for rs in d["runs"].values() for r in rs})
        first = store.one("SELECT MIN(first_seen) AS f FROM vintage_obs WHERE sid=?", (sid,))
        d["since"] = (first or {}).get("f")
    else:
        d["since"] = d.get("first_vintage")
    return d


def _seen_at_release(d: dict, obs_date: str, fs: str, cap_times: list[str]) -> bool:
    if d["kind"] == "alfred":
        return bool(d.get("first_vintage")) and fs > d["first_vintage"]
    i = bisect.bisect_left(cap_times, fs) - 1  # the capture before the one that first showed the value
    if i < 0:
        return False
    prev = d["captures"][i]
    gap = (datetime.fromisoformat(fs) - datetime.fromisoformat(prev["fetched_at"])).total_seconds() / 86400
    return bool(prev["obs_to"]) and prev["obs_to"] < obs_date and gap <= RELEASE_GAP_DAYS


def revisions(d: dict) -> list[dict]:
    cap_times = [c["fetched_at"] for c in d["captures"]]
    out = []
    for od, runs in d["runs"].items():
        first, last = runs[0], runs[-1]
        n = sum(1 for a, b in zip(runs, runs[1:]) if not _same(a["value"], b["value"]))
        delta = last["value"] - first["value"]
        out.append({
            "date": od, "first": first["value"], "first_seen": first["first_seen"][:10],
            "seen_at_release": _seen_at_release(d, od, first["first_seen"], cap_times),
            "latest": last["value"], "latest_seen": last["first_seen"][:10],
            "current": d["kind"] != "alfred" or last["last_seen"] >= OPEN_END,
            "delta": delta, "delta_pct": delta / abs(first["value"]) * 100 if first["value"] else None,
            "n_revisions": n, "last_revised": last["first_seen"][:10] if n else None,
            "path": [[r["first_seen"][:10], r["value"]] for r in runs],
        })
    return out


def as_of(d: dict, day: str) -> list[dict]:
    """The series as published on `day` (ALFRED: real-time period containing the day; capture: the latest
    run first seen on or before the day, UTC)."""
    out = []
    for od, runs in d["runs"].items():
        if d["kind"] == "alfred":
            r = next((r for r in runs if r["first_seen"] <= day <= r["last_seen"]), None)
        else:
            c = [r for r in runs if r["first_seen"][:10] <= day]
            r = c[-1] if c else None
        if r:
            out.append({"date": od, "value": r["value"], "since": r["first_seen"][:10]})
    return out


def _vintage_on(d: dict, day: str) -> str | None:
    i = bisect.bisect_right(d.get("vintages") or [], day)
    return d["vintages"][i - 1] if i else None


def _coverage(d: dict) -> dict:
    caps = d["captures"]
    return {"kind": d["kind"], "since": (d.get("since") or "")[:10] or None, "n_vintages": len(d.get("vintages") or []),
            "n_vintages_total": d.get("n_vintages_total"), "first_vintage": d.get("first_vintage"),
            "n_captures": len(caps), "last_capture": caps[-1]["fetched_at"] if caps else None}


def _note(d: dict) -> list[str]:
    since = (d.get("since") or "")[:10]
    if d["kind"] == "alfred":
        return [f"ALFRED (arquivo de vintages do FRED, Fed de St. Louis): cada valor com o período em que esteve publicado. "
                f"{d.get('n_vintages_total') or 0} vintages desde {d.get('first_vintage') or '—'}; 1ª divulgação exata para "
                "observações publicadas depois do primeiro vintage arquivado. Revisões abrangentes podem trocar o ano-base "
                "(ex.: US$ de 2012 → 2017) e aparecem como revisão de nível: compare pelo Δ%.",
                f"ALFRED (FRED's vintage archive, St. Louis Fed): every value with the period it was published. "
                f"{d.get('n_vintages_total') or 0} vintages since {d.get('first_vintage') or '—'}; exact first release for "
                "observations published after the first archived vintage. Comprehensive revisions can change the base year "
                "(e.g. 2012 → 2017 dollars) and show up as level revisions: compare by Δ%."]
    if d["kind"] == "none" and d.get("daily"):
        return ["Série diária (taxas e cotações de mercado): não é revisada, por isso não é capturada. Vintages valem para "
                "séries mensais, trimestrais e anuais (IPCA, IBC-Br, PIB, crédito, fiscal…).",
                "Daily series (market rates and fixings): not revised, so not captured. Vintages apply to monthly, quarterly "
                "and annual series (IPCA, IBC-Br, GDP, credit, fiscal…)."]
    if d["kind"] == "none":
        return ["Cotações/fixings (PTAX, BCE) não são revisadas: não há vintages.",
                "Fixings (PTAX, ECB) are never revised: there are no vintages."]
    if not since:
        return ["Sem captura ainda: BCB SGS, IBGE e Ipeadata não publicam vintages; o terminal grava cada busca a partir de agora.",
                "No capture yet: BCB SGS, IBGE and Ipeadata publish no vintages; the terminal records every fetch from now on."]
    return [f"Captura local desde {since}: o BCB/IBGE/Ipeadata não publicam vintages, então cada busca do terminal grava valores "
            f"novos e revisados. Datas = quando o terminal viu o valor (UTC), não a divulgação oficial; • = visto em até "
            f"{RELEASE_GAP_DAYS} dias da divulgação (1ª divulgação provável).",
            f"Local capture since {since}: BCB/IBGE/Ipeadata publish no vintages, so every fetch the terminal makes records new "
            f"and revised values. Dates = when the terminal saw the value (UTC), not the official release; • = seen within "
            f"{RELEASE_GAP_DAYS} days of release (likely first print)."]


def summary(d: dict) -> dict:
    revs = revisions(d)
    revised = [r for r in revs if r["n_revisions"]]
    worst = max(revised, key=lambda r: abs(r["delta"]), default=None)
    return {
        "id": d["id"], "label": d.get("label"), "label_en": d.get("label_en"), "unit": d.get("unit"), "freq": d.get("freq"),
        "source": d.get("source"), "url": d.get("url"), "kind": d["kind"], "years": d["years"], "start": d["start"],
        "coverage": _coverage(d), "note": _note(d), "vintages": d.get("vintages") or [], "revisions": revs,
        "stats": {"n_obs": len(revs), "n_revised": len(revised),
                  "mean_abs_delta": sum(abs(r["delta"]) for r in revised) / len(revised) if revised else None,
                  "max_abs_delta": {"date": worst["date"], "delta": worst["delta"]} if worst else None},
        "ingested_at": d.get("ingested_at"), "stale": d.get("stale", False), "error": d.get("error"),
    }


def series_asof(sid: str, day: str, years: int = DEFAULT_YEARS) -> dict:
    """SERIES-shaped dict (id, label, unit, freq, obs, source, ingested_at, stale, error) for the series as
    known on `day` — for a SERIES/CALC `@AAAA-MM-DD` tail."""
    day = _day(day)
    d = load(sid, years)
    obs = [{"date": o["date"], "value": o["value"]} for o in as_of(d, day)]
    return {"id": d["id"], "label": f"{d.get('label')} (vintage {day})", "unit": d.get("unit"), "freq": d.get("freq"),
            "obs": obs, "source": d.get("source"), "ingested_at": d.get("ingested_at"), "stale": d.get("stale", False),
            "error": d.get("error") if obs else (d.get("error") or f"nada conhecido em {day} (cobertura desde {(d.get('since') or '—')[:10]}) / nothing known at {day} (coverage since {(d.get('since') or '—')[:10]})"),
            "asof": day, "vintage": _vintage_on(d, day)}


# ------------------------------------------------------------------ handlers

def h_index(q):
    _db()
    local = store.rows("SELECT sid, MIN(fetched_at) AS since, MAX(fetched_at) AS last, COUNT(*) AS n_captures, "
                       "SUM(n_revised) AS n_revised FROM vintage_capture GROUP BY sid ORDER BY sid")
    alfred = []
    for r in store.rows("SELECT k, v FROM kv WHERE k LIKE 'alfred:%'"):
        m = json.loads(r["v"])
        alfred.append({"sid": f"FRED:{r['k'].split(':', 1)[1]}", "first_vintage": m.get("first_vintage"),
                       "last_vintage": m.get("last_vintage"), "n_vintages": m.get("n_vintages"), "ingested_at": m.get("ingested_at")})
    return {"captured": local, "alfred": alfred, "fred_key": bool(config.FRED_API_KEY)}


def h_vint(q, sid):
    d = load(sid, _years(q))
    out = summary(d)
    days = [_day(x) for x in (q.get("asof") or "").split(",") if x.strip()][:8]
    if days:
        out["curves"] = {x: {"vintage": _vintage_on(d, x), "obs": as_of(d, x)} for x in days}
    return out


def h_asof(q, sid):
    day = _day(q.get("date")) or date.today().isoformat()
    d = load(sid, _years(q))
    obs = as_of(d, day)
    since = (d.get("since") or "")[:10] or None
    return {"id": d["id"], "label": d.get("label"), "unit": d.get("unit"), "kind": d["kind"], "asof": day,
            "vintage": _vintage_on(d, day), "obs": obs, "known": bool(obs), "since": since,
            "note": None if obs else [f"Nada conhecido em {day}: cobertura desde {since or '—'}.", f"Nothing known on {day}: coverage since {since or '—'}."],
            "source": d.get("source"), "ingested_at": d.get("ingested_at"), "stale": d.get("stale"), "error": d.get("error")}


def h_compare(q, sid):
    d = load(sid, _years(q))
    a = _day(q.get("a")) or (d["vintages"][0] if d.get("vintages") else (d.get("since") or date.today().isoformat())[:10])
    b = _day(q.get("b")) or date.today().isoformat()
    A = {o["date"]: o for o in as_of(d, a)}
    B = {o["date"]: o for o in as_of(d, b)}
    rows = []
    for od in sorted(set(A) | set(B)):
        va, vb = A.get(od, {}).get("value"), B.get(od, {}).get("value")
        diff = vb - va if va is not None and vb is not None else None
        rows.append({"date": od, "a": va, "b": vb, "a_since": A.get(od, {}).get("since"), "b_since": B.get(od, {}).get("since"),
                     "diff": diff, "diff_pct": diff / abs(va) * 100 if diff is not None and va else None})
    both = [r for r in rows if r["diff"] is not None]
    changed = [r for r in both if not _same(r["a"], r["b"])]
    return {"id": d["id"], "label": d.get("label"), "unit": d.get("unit"), "kind": d["kind"], "a": a, "b": b,
            "a_vintage": _vintage_on(d, a), "b_vintage": _vintage_on(d, b), "rows": rows,
            "stats": {"n_common": len(both), "n_changed": len(changed), "only_a": sum(1 for r in rows if r["b"] is None),
                      "only_b": sum(1 for r in rows if r["a"] is None),
                      "mean_abs_diff": sum(abs(r["diff"]) for r in changed) / len(changed) if changed else None,
                      "max_abs_diff": max(({"date": r["date"], "diff": r["diff"]} for r in changed), key=lambda x: abs(x["diff"]), default=None)},
            "source": d.get("source"), "ingested_at": d.get("ingested_at"), "stale": d.get("stale"), "error": d.get("error")}


ROUTES_GET = [
    (r"^/api/vint$", h_index),
    (r"^/api/vint/([A-Za-z0-9:%_.\-]+)/asof$", h_asof),
    (r"^/api/vint/([A-Za-z0-9:%_.\-]+)/compare$", h_compare),
    (r"^/api/vint/([A-Za-z0-9:%_.\-]+)$", h_vint),
]
