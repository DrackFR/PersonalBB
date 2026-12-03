"""Google Trends search interest (ALTD web signals): the UNOFFICIAL web API, paced and cached (checked live 2026-12-03).

Flow (what trends.google.com's own page does):
  1. GET https://trends.google.com/trends/?geo=US -> the NID session cookie (without it explore answers HTTP 429).
  2. GET /trends/api/explore?hl=en-US&tz=0&req={"comparisonItem": [{"keyword", "geo", "time"} x <= 5], ...}
     -> ")]}'" + JSON; the TIMESERIES widget carries the request and token of step 3.
  3. GET /trends/api/widgetdata/multiline?req=<widget request>&token=<token> -> ")]}'," + JSON:
     default.timelineData = [{"time": epoch of the period start, "value": [v per term], "hasData": [...],
     "isPartial"?}], values 0-100 relative to the highest point of the whole request.

Politeness: one request sequence at a time (module lock), >= 8 s between calls (net.MIN_INTERVAL; the only 429 seen
came at a 2 s gap), at most MAX_CALLS_DAY calls a UTC day, 24 h cache. net never retries these calls: an HTTP 429
starts a 60 s back-off (no call at all), and two 429s in a row stop the calls until the next UTC day; meanwhile
kvcache serves the stale copy. /trends/api/ is not disallowed by robots.txt; the risk is breakage (canary) and the
grey-zone terms, hence the tiny volume. Google also marks a session it takes for automation in the explore answer
(widget request "userConfig": {"userType": "USER_TYPE_SCRAPER"}) and then answers 429 to the data call: seen on every
try from the dev PC on 2026-12-03. The module then makes no data call and stops until the next UTC day; it does not
try to pass for a browser. Values are sampled (re-queries differ by a few points) and mix news and investor interest
with consumer demand: "search interest", never traffic. The official Google Trends API (alpha) can replace this
backend with the same output shape.
"""

import json
import math
import random
import re
import threading
import time
import urllib.parse
from datetime import date, datetime, timedelta, timezone

from .. import config, fixtures, kvcache, net
from ..net import SourceError

SOURCE = "Google Trends"
HOME = "https://trends.google.com/trends/"
API = "https://trends.google.com/trends/api"
TTL = 24 * 3600
MIN_GAP = 8.0
net.MIN_INTERVAL.setdefault(SOURCE, MIN_GAP)
BACKOFF = 60.0  # seconds without any call after an HTTP 429
MAX_CALLS_DAY = 30  # requests per UTC day (a full fetch is 2-3 of them)
COOKIE_TTL = 3600.0
MAX_TERMS = 5
UA = net.USER_AGENT  # the app says what it is (no browser string): when Google classifies the session as automated,
# the calls stop for the day (_on_robot) instead of trying to look like a browser
TIMEFRAMES = ("today 5-y", "today 12-m", "today 3-m", "today 1-m", "all")
FREQ = {"WEEK": "W", "DAY": "D", "MONTH": "M"}
LABEL = {"pt": "interesse de busca (Google Trends, 0-100)", "en": "search interest (Google Trends, 0-100)"}
NOTE = {"pt": "Google Trends (API não oficial): índice 0-100 relativo ao pico de cada consulta, amostrado; inclui "
              "interesse de notícias e investidores — não é tráfego.",
        "en": "Google Trends (unofficial API): 0-100 index relative to each request's peak, sampled; includes news and "
              "investor interest — not traffic."}

_RANGE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{4}-\d{2}-\d{2}$")
_GEO = re.compile(r"^(?:[A-Z]{2}(?:-[A-Z0-9]{1,3})?)?$")
_MID = re.compile(r"^/[mg]/[0-9a-z_]+$")

_lock = threading.Lock()  # one request sequence at a time
_gate: dict = {"cookie": None, "cookie_at": 0.0, "backoff_until": 0.0, "consecutive_429": 0, "blocked_day": None,
               "day": None, "calls": 0}
_now = time.time  # patchable in tests


# ------------------------------------------------------------------ input checks

def _term(t) -> str:
    s = re.sub(r"\s+", " ", str(t or "")).strip()
    if not s or len(s) > 100:
        raise ValueError(f"termo inválido: {t!r} / invalid term: {t!r}")
    return s if _MID.match(s) else s.lower()  # topic ids keep their case; search terms are case-insensitive


def norm_terms(terms, anchor: str | None = None) -> list[str]:
    """Validated terms (1 to 5, duplicates dropped, order kept); a given anchor is appended when missing."""
    if isinstance(terms, str):
        terms = [x for x in terms.split(",")]
    out: list[str] = []
    for t in terms or []:
        s = _term(t)
        if s not in out:
            out.append(s)
    if anchor:
        a = _term(anchor)
        if a not in out:
            out.append(a)
    if not out:
        raise ValueError("informe ao menos um termo / give at least one term")
    if len(out) > MAX_TERMS:
        raise ValueError(f"no máximo {MAX_TERMS} termos por consulta / at most {MAX_TERMS} terms per request")
    return out


def norm_geo(geo) -> str:
    g = str(geo if geo is not None else "US").strip().upper()
    if g in ("WW", "WORLD", "GLOBAL"):
        g = ""
    if not _GEO.match(g):
        raise ValueError(f"geo inválido: {geo!r} (ex.: US, BR, US-CA) / invalid geo: {geo!r} (e.g. US, BR, US-CA)")
    return g


def norm_timeframe(tf) -> str:
    s = re.sub(r"\s+", " ", str(tf or "today 5-y")).strip().lower()
    if s in TIMEFRAMES or _RANGE.match(s):
        return s
    raise ValueError(f"timeframe inválido: {tf!r} ({', '.join(TIMEFRAMES)} ou 'AAAA-MM-DD AAAA-MM-DD') / "
                     f"invalid timeframe: {tf!r} ({', '.join(TIMEFRAMES)} or 'YYYY-MM-DD YYYY-MM-DD')")


# ------------------------------------------------------------------ pure parsers

def _json_after_prefix(raw) -> dict:
    """Google prefixes its JSON with ")]}'" (explore) or ")]}'," (widgetdata) against JSON hijacking."""
    txt = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else str(raw or "")
    i = txt.find("{")
    if i < 0:
        raise SourceError(SOURCE, "resposta sem JSON — o formato mudou / answer without JSON — format changed")
    try:
        obj, _ = json.JSONDecoder().raw_decode(txt, i)
    except ValueError as e:
        raise SourceError(SOURCE, "JSON inválido na resposta / invalid JSON in the answer") from e
    if not isinstance(obj, dict):
        raise SourceError(SOURCE, "JSON inesperado / unexpected JSON")
    return obj


def parse_explore(raw) -> dict:
    """explore answer -> {"request", "token"} of the TIMESERIES widget."""
    j = _json_after_prefix(raw)
    for w in j.get("widgets") or []:
        if isinstance(w, dict) and w.get("id") == "TIMESERIES" and w.get("token") and isinstance(w.get("request"), dict):
            return {"request": w["request"], "token": str(w["token"])}
    raise SourceError(SOURCE, "explore sem o widget TIMESERIES — o formato mudou / explore without the TIMESERIES "
                              "widget — format changed")


def flagged_as_robot(widget: dict) -> bool:
    """Pure: Google marks the widget request of a session it takes for automation ("userConfig": {"userType":
    "USER_TYPE_SCRAPER"}); the data call of such a widget answers HTTP 429 (checked live 2026-12-03). The module does
    not try to look like a browser to avoid it: it stops (see _fetch)."""
    uc = (widget.get("request") or {}).get("userConfig") if isinstance(widget, dict) else None
    return isinstance(uc, dict) and uc.get("userType") == "USER_TYPE_SCRAPER"


def _period_end(start: date, freq: str) -> date:
    if freq == "W":
        return start + timedelta(days=6)  # Google's weeks run Sunday..Saturday; a W point ends on its last day
    if freq == "M":
        nxt = date(start.year + (start.month == 12), start.month % 12 + 1, 1)
        return nxt - timedelta(days=1)
    return start


def parse_multiline(raw, terms: list[str], resolution: str = "WEEK") -> dict:
    """widgetdata/multiline answer -> {"freq", "points": {term: [[end, value|None]]}, "partial": end|None}.

    Each point is dated by the last day of its period (series model: a W point covers the 7 days ending on it).
    hasData false -> None (missing, never 0). The running period (isPartial) is dropped and its end reported."""
    freq = FREQ.get(str(resolution or "").upper())
    if not freq:
        raise SourceError(SOURCE, f"resolução {resolution!r} não suportada / unsupported resolution {resolution!r}")
    j = _json_after_prefix(raw)
    tl = (j.get("default") or {}).get("timelineData") if isinstance(j.get("default"), dict) else None
    if not isinstance(tl, list):
        raise SourceError(SOURCE, "resposta sem timelineData — o formato mudou / answer without timelineData — "
                                  "format changed")
    pts: dict[str, list] = {t: [] for t in terms}
    seen: set[str] = set()
    partial = None
    for p in tl:
        if not isinstance(p, dict):
            continue
        try:
            start = datetime.fromtimestamp(int(p.get("time")), timezone.utc).date()
        except (TypeError, ValueError, OverflowError, OSError):
            continue
        end = _period_end(start, freq).isoformat()
        if p.get("isPartial"):
            partial = end
            continue
        if end in seen:
            continue
        seen.add(end)
        vals = p.get("value") if isinstance(p.get("value"), list) else []
        has = p.get("hasData") if isinstance(p.get("hasData"), list) else []
        for k, t in enumerate(terms):
            v = vals[k] if k < len(vals) else None
            ok = bool(has[k]) if k < len(has) else v is not None
            good = ok and isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
            pts[t].append([end, float(v) if good else None])
    return {"freq": freq, "points": pts, "partial": partial}


# ------------------------------------------------------------------ network (net._send: pacing, breaker, STATS)

def _utc_day(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).date().isoformat()


def gate() -> dict:
    """Copy of the request gate (back-off, daily block, calls today) for status screens; no cookie value."""
    g = dict(_gate)
    g["cookie"] = bool(g.get("cookie"))
    return g


def _admit() -> None:
    now = _now()
    day = _utc_day(now)
    g = _gate
    if g["day"] != day:
        g.update(day=day, calls=0)
    if g["blocked_day"] == day:
        raise SourceError(SOURCE, "o Google Trends recusou as chamadas de hoje (HTTP 429 duas vezes seguidas, ou sessão "
                                  "marcada como automatizada): sem novas chamadas até amanhã (UTC) / Google Trends "
                                  "refused today's calls (HTTP 429 twice in a row, or a session marked as automated): no "
                                  "more calls until tomorrow (UTC)", 429)
    if now < g["backoff_until"]:
        raise SourceError(SOURCE, f"em espera após HTTP 429 (mais {int(g['backoff_until'] - now) + 1} s) / backing "
                                  f"off after HTTP 429 ({int(g['backoff_until'] - now) + 1} s left)", 429)
    if g["calls"] >= MAX_CALLS_DAY:
        raise SourceError(SOURCE, f"cota diária de {MAX_CALLS_DAY} chamadas usada / daily budget of {MAX_CALLS_DAY} "
                                  "calls used", 429)
    g["calls"] += 1


def _on_429() -> None:
    g = _gate
    now = _now()
    g["consecutive_429"] += 1
    g["backoff_until"] = now + BACKOFF
    g["cookie"] = None  # a fresh session on the next try
    if g["consecutive_429"] >= 2:
        g["blocked_day"] = _utc_day(now)


def _on_robot() -> None:
    """The session was classified as automation: its data call would answer 429, so it is not made, and no call
    follows until the next UTC day (the same stop as two 429s in a row). SOURCES shows why."""
    now = _now()
    _gate.update(cookie=None, backoff_until=now + BACKOFF, blocked_day=_utc_day(now))
    net.record_error(SOURCE, "sessão classificada como automatizada (USER_TYPE_SCRAPER) / session classified as "
                             "automated (USER_TYPE_SCRAPER)")


def _read_with_cookies(resp):
    with resp:
        return resp.read(), resp.headers.get_all("Set-Cookie") or []


def _call(url: str, cookie: str | None, referer: str | None = None) -> tuple[bytes, list[str]]:
    """One GET through net's single request path (fixtures guard, SOURCES switch, pacing, breaker, STATS), never
    retried by net: a 429 is handled here (back-off, daily block). The API calls carry the explore page as Referer,
    as the browser's do."""
    _admit()
    headers = {"User-Agent": UA, "Accept": "application/json, text/plain, */*", "Accept-Language": "en-US,en;q=0.9"}
    if cookie:
        headers["Cookie"] = cookie
    if referer:
        headers["Referer"] = referer
    req = net._request(SOURCE, url, headers=headers)
    try:
        data, cookies = net._send(req, SOURCE, 30, False, _read_with_cookies)
    except SourceError as e:
        if e.status == 429:
            _on_429()
            err = SourceError(SOURCE, "limite do Google Trends (HTTP 429): pausa de 60 s / Google Trends rate limit "
                                      "(HTTP 429): 60 s back-off", 429)
            err.retry_after = BACKOFF
            raise err from e
        raise
    net.record_ok(SOURCE)
    _gate["consecutive_429"] = 0
    return net._gunzip(data), cookies


def merge_cookies(current: str | None, set_cookies: list[str]) -> str | None:
    """Pure: a Cookie header updated with Set-Cookie answers (name=value only, a later value wins), like a jar."""
    pairs: dict[str, str] = {}
    for part in [p for p in (current or "").split(";")] + [c.split(";", 1)[0] for c in set_cookies or []]:
        name, sep, value = part.strip().partition("=")
        if sep and name:
            pairs[name] = value
    return "; ".join(f"{k}={v}" for k, v in pairs.items()) or None


def _cookie(geo: str) -> str:
    g = _gate
    if g["cookie"] and _now() - g["cookie_at"] < COOKIE_TTL:
        return g["cookie"]
    _, cookies = _call(f"{HOME}?geo={(geo or 'US')[:2]}", None)
    jar = merge_cookies(None, cookies)
    if not jar or not any(p.startswith("NID=") for p in jar.split("; ")):
        raise SourceError(SOURCE, "o Google Trends não abriu sessão (cookie NID ausente) — o endpoint pode ter mudado / "
                                  "Google Trends did not open a session (no NID cookie) — the endpoint may have changed")
    g.update(cookie=jar, cookie_at=_now())
    return jar


def _explore_url(terms: list[str], geo: str, timeframe: str) -> str:
    req = {"comparisonItem": [{"keyword": t, "geo": geo, "time": timeframe} for t in terms], "category": 0,
           "property": ""}
    return f"{API}/explore?" + urllib.parse.urlencode(
        {"hl": "en-US", "tz": "0", "req": json.dumps(req, separators=(",", ":"))})


def _multiline_url(widget: dict) -> str:
    return f"{API}/widgetdata/multiline?" + urllib.parse.urlencode(
        {"hl": "en-US", "tz": "0", "req": json.dumps(widget["request"], separators=(",", ":")),
         "token": widget["token"]})


def _fetch(terms: list[str], geo: str, timeframe: str) -> dict:
    ref = page_url(terms, geo, timeframe)
    with _lock:
        cookie = _cookie(geo)
        raw, set_cookies = _call(_explore_url(terms, geo, timeframe), cookie, ref)
        if set_cookies:  # the session cookies explore adds go with the widget call, as a browser's jar would send them
            cookie = merge_cookies(cookie, set_cookies)
            _gate["cookie"] = cookie
        widget = parse_explore(raw)
        if flagged_as_robot(widget):
            _on_robot()
            raise SourceError(SOURCE, "o Google Trends classificou esta sessão como automatizada (USER_TYPE_SCRAPER) e "
                                      "recusa os dados: sem novas chamadas até amanhã (UTC) / Google Trends classified "
                                      "this session as automated (USER_TYPE_SCRAPER) and refuses the data: no more "
                                      "calls until tomorrow (UTC)", 429)
        raw, _ = _call(_multiline_url(widget), cookie, ref)
        return parse_multiline(raw, terms, widget["request"].get("resolution") or "WEEK")


def page_url(terms: list[str], geo: str, timeframe: str) -> str:
    """The human page of the same comparison (a link for the user, never fetched)."""
    q = {"date": timeframe, "q": ",".join(terms)}
    if geo:
        q["geo"] = geo
    return "https://trends.google.com/trends/explore?" + urllib.parse.urlencode(q)


# ------------------------------------------------------------------ public API

def synthetic(terms: list[str], geo: str, timeframe: str) -> dict:
    """Deterministic fixture series in the live shape: weekly (5 years / 12 months) or daily (3 months / 1 month)."""
    daily = timeframe in ("today 3-m", "today 1-m")
    n = {"today 5-y": 261, "today 12-m": 52, "today 3-m": 90, "today 1-m": 30}.get(timeframe, 261)
    today = date.today()
    if daily:
        ends = [today - timedelta(days=n - i) for i in range(n)]
    else:
        last_sat = today - timedelta(days=(today.weekday() + 2) % 7 or 7)
        ends = [last_sat - timedelta(weeks=n - 1 - i) for i in range(n)]
    pts = {}
    for t in terms:
        rng = random.Random(f"gtrends:{geo}:{t}")
        base, trend = rng.uniform(20, 70), rng.uniform(-0.002, 0.004)
        row = []
        for i, e in enumerate(ends):
            season = 1 + 0.15 * math.sin(2 * math.pi * e.timetuple().tm_yday / 365.25)
            row.append([e.isoformat(), round(max(0.0, base * (1 + trend) ** i * season * (1 + rng.gauss(0, 0.05))), 1)])
        pts[t] = row
    peak = max((v for row in pts.values() for _, v in row), default=0) or 1.0
    pts = {t: [[d, round(100 * v / peak)] for d, v in row] for t, row in pts.items()}
    return {"freq": "D" if daily else "W", "points": pts, "partial": None}


def interest(terms: list[str], geo: str = "US", timeframe: str = "today 5-y", anchor: str | None = None,
             force: bool = False) -> dict:
    """{"freq": "W"|"D"|"M", "points": {term: [[end, value]]}, "anchor", "terms", "geo", "timeframe", "partial",
    "fetched_at", "stale", "fixture", "source", "url", "label", "notes"}: one request of up to 5 terms, all scaled
    0-100 together. `anchor` (optional) is a fixed reference term added to the request when missing; without it the
    first term is the anchor. Cached 24 h; a provider failure (429 back-off included) serves the stale copy."""
    t = norm_terms(terms, anchor)
    g = norm_geo(geo)
    tf = norm_timeframe(timeframe)
    anchor_t = _term(anchor) if anchor else t[0]
    base = {"anchor": anchor_t, "terms": t, "geo": g, "timeframe": tf, "label": LABEL, "notes": [NOTE]}
    if config.MODE == "fixtures":
        return {**synthetic(t, g, tf), **base, "fetched_at": None, "stale": False, "fixture": True,
                "source": fixtures.SOURCE, "url": None}
    key = f"gtrends:{g or 'WW'}:{tf}:{'|'.join(t)}:v1"
    data, at, stale = kvcache.cached(key, 0 if force else TTL, lambda: _fetch(t, g, tf))
    return {**data, **base, "fetched_at": at, "stale": stale, "fixture": False, "source": SOURCE,
            "url": page_url(t, g, tf)}


def check(out: dict, min_points: int = 50) -> str:
    """Pure canary validator: the control term has at least min_points non-missing points."""
    pts = (out.get("points") or {}) if isinstance(out, dict) else {}
    term = (out.get("terms") or [None])[0] if isinstance(out, dict) else None
    rows = [p for p in pts.get(term, []) if p[1] is not None]
    if len(rows) < min_points:
        raise AssertionError(f"Google Trends: {len(rows)} pontos para {term!r} (< {min_points}) / points for {term!r}")
    return f"{term} ({out.get('geo') or 'WW'}, {out.get('timeframe')}): {len(rows)} pontos, último {rows[-1][0]}"


def test() -> str:
    """Live canary: 'netflix' in the US over 12 months returns >= 50 weekly points (2-3 paced calls)."""
    return check(interest(["netflix"], "US", "today 12-m", force=True))
