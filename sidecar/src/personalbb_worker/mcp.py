"""MCP: the worker side of the MCP bridge (OB-4.1/4.2) — what an MCP client may read, under the ASK exposure policy.

The stdio MCP server (scripts/pbb_mcp.py, a separate process that imports nothing from this package) is a thin HTTP
client of these routes:

  GET /api/mcp/catalogue  the routes a client may call: every GET route ASK lists without the user's permission
                          (ai_exposure.listed(pattern, False)) minus FactSet (licence: never leaves the app), the MCP
                          routes themselves, binary/streaming routes (/api/xl/*, /api/krns/img) and the API's own
                          meta routes; grouped in categories, with ~35 pinned tool names for the most useful ones.
  GET /api/mcp/get        runs one catalogued route through ai.api_get(path, allow_portfolio=False) — the same
                          normalisation, first-match resolution, class check (personal / never / side-effect queries /
                          CIX custom indices refused) and redaction ASK applies — and returns the size-capped JSON
                          text with the ASK provenance (source, as-of).
  GET /api/mcp/log        the last 200 calls (time, route pattern, status, duration, size) and the call caps.

Personal data is never served here (allow_portfolio is always False). Calls to /api/mcp/get are capped per minute and
per day (PERSONALBB_MCP_PER_MIN, PERSONALBB_MCP_PER_DAY) so a runaway client cannot burn provider quotas. The log
keeps no query values or payloads: they can be personal.

Errors that are not 200 / 400 / 502 are raised as HttpError (a ValueError, so an app without the dedicated except
clause still answers 400 with the message: fail closed).
"""

import collections
import os
import re
import sys
import threading
import time
import urllib.parse

from . import ai_exposure
from .net import SourceError

VERSION = 1
LOG_SIZE = 200
DEFAULT_PER_MIN = 60
DEFAULT_PER_DAY = 2000
MAX_PATH_CHARS = 4000


class HttpError(ValueError):
    """An answer with its own HTTP status: app._run sends `payload` with `status` (403 refused, 404 unknown route,
    429 over the call cap). A ValueError, so it degrades to 400 where app does not know it."""

    def __init__(self, status: int, message: str, **extra):
        super().__init__(message)
        self.status = status
        self.payload = {"error": message, **extra}


# ------------------------------------------------------------------ what the bridge serves

# Never in the catalogue and refused by /api/mcp/get, whatever their ASK class: FactSet data never leaves the app
# (licence), the bridge's own routes, the API's meta routes, and routes that answer bytes or a stream (docviewer.Raw /
# ai.Stream: the Excel add-in's text formats unless fmt=json, KRNS images).
_DENY_HEAD = (("api", "factset"), ("api", "mcp"))
_EXCLUDED = re.compile(r"^\^?/api/(?:factset|mcp|xl)(?:/|\$|\\|\(|$)|^\^?/api/(?:_routes|health|status|diag)(?:/|\$|\\|\(|$)"
                       r"|^\^?/api/krns/img\$?$|^\^?/api/newsimg\$?$", re.I)


def excluded(pattern: str) -> bool:
    """True for a route pattern the bridge never serves, whatever its ASK class."""
    return bool(_EXCLUDED.search(pattern))


def _denied_path(raw: str) -> bool:
    """True when a requested path names /api/factset… or /api/mcp… — any case, after up to three rounds of percent-
    decoding, with empty and '.' segments dropped. Checked before anything else (defence in depth: FactSet routes are
    also 'never' for ASK)."""
    s = str(raw or "")
    for _ in range(4):
        segs = [x for x in re.split(r"[/\\]+", re.split(r"[?#]", s, 1)[0].strip().lower()) if x not in ("", ".")]
        if any(tuple(segs[:2]) == head for head in _DENY_HEAD):
            return True
        u = urllib.parse.unquote(s)
        if u == s:
            break
        s = u
    return False


# Module (as apidoc names it) -> category; _PATH_CATEGORY overrides it for one path template.
CATEGORIES = [
    ("equities", "Equities & indices"),
    ("fundamentals", "Fundamentals & valuation"),
    ("macro", "Macro & economy"),
    ("rates", "Rates, curves & credit"),
    ("fx", "FX"),
    ("commodities", "Commodities"),
    ("crypto", "Crypto & DeFi"),
    ("funds", "Funds & FIIs"),
    ("derivatives", "Options, futures & vol"),
    ("news", "News & filings"),
    ("quant", "Quant & risk"),
    ("alt", "Alternative data"),
    ("reference", "Reference & tools"),
    ("other", "Other"),
]
_LABELS = dict(CATEGORIES)

_MODULE_CATEGORY = {
    "comps": "fundamentals", "estimates": "fundamentals", "wacc": "fundamentals", "dcf": "fundamentals",
    "pitshares": "fundamentals", "iperatings": "news",
    "options": "derivatives", "futures": "derivatives", "ivhist": "derivatives", "volsurface": "derivatives",
    "optbacktest": "derivatives",
    "fii": "funds", "funds": "funds", "cvmfunds": "funds",
    "insiders": "equities", "totalreturn": "equities", "movers": "equities", "worldmarkets": "equities",
    "holders": "equities", "members": "equities", "marketmap": "equities", "lending": "equities", "relsec": "equities",
    "events": "equities", "quotes": "equities", "flow": "equities", "anomalies": "equities", "sectorpanel": "equities",
    "breadth": "equities", "geqs": "equities", "liquidity": "equities",
    "tesouro": "rates", "curves": "rates", "curveanalytics": "rates", "ratepath": "rates", "swaps": "rates",
    "debentures": "rates", "credit": "rates", "termprem": "rates",
    "fx": "fx", "usdmon": "fx",
    "focus": "macro", "ecst": "macro", "econcal": "macro", "gmm": "macro", "cbank": "macro", "vintages": "macro",
    "cycles": "macro", "inflation": "macro", "nowcast": "macro", "globalseries": "macro",
    "commodities": "commodities",
    "perps": "crypto", "defi": "crypto",
    "nse": "news", "docviewer": "news", "mna": "news",
    "stats_api": "quant", "optimiser": "quant", "backtest": "quant", "factors": "quant", "garch": "quant",
    "regimes": "quant", "volcones": "quant", "regimemap": "quant", "rrg": "quant", "corrmap": "quant",
    "drawsignal": "quant", "hypo": "quant", "rulebt": "quant", "vtgt": "quant", "pairs": "quant", "brfactors": "quant",
    "seasstats": "quant", "nefin": "quant", "era": "quant", "forecast": "quant", "algo": "quant",
    "aircraft": "alt", "vessels": "alt", "altdata": "alt", "krns": "alt", "predmkt": "alt", "weather": "alt",
    "fields": "reference", "monitorfields": "reference", "markethours": "reference", "calc": "reference",
    # Roadmap waves 1–5 (W5-3)
    "cotscreen": "derivatives", "optagg": "derivatives", "optionsus": "derivatives", "optstrat": "derivatives",
    "earnmove": "derivatives", "fscores": "fundamentals", "football": "fundamentals", "dcfmc": "fundamentals",
    "xbrlscreen": "fundamentals", "techscreen": "equities", "techind": "reference", "newssignals": "news",
    "newspages": "news", "datawire": "news", "newstrends": "news", "briefing": "news", "aiod": "equities",
    "surprise": "macro", "auctions": "rates", "memorystats": "quant",
}
_PATH_CATEGORY = {
    "/api/search": "reference", "/api/security/{ticker}": "equities", "/api/fin/{ticker}": "fundamentals",
    "/api/prices/{ticker}": "equities", "/api/div/{ticker}": "equities", "/api/docs/{ticker}": "news",
    "/api/series/{sid}": "macro", "/api/macro/{region}": "macro", "/api/bond": "rates", "/api/screen": "equities",
    "/api/monitor": "equities", "/api/news": "news", "/api/crypto/markets": "crypto", "/api/bars/{ticker}": "equities",
    "/api/pro-list": "reference", "/api/events/{ticker}": "equities", "/api/liq/global": "macro",
    "/api/td/history": "rates", "/api/td/curve": "rates", "/api/krns/news": "news",
}

# Friendly MCP tool names for the most useful public routes: tool -> path template (as apidoc writes it). A tool is
# kept only when its route is catalogued, strictly public (not personal-unless-query) and its example path resolves
# to it; the rest are dropped.
PINNED = [
    ("symbol_search", "/api/search"),
    ("security_description", "/api/security/{ticker}"),
    ("quote_history", "/api/prices/{ticker}"),
    ("multi_asset_quotes", "/api/quotes"),
    ("financials", "/api/fin/{ticker}"),
    ("comps", "/api/comps/{ticker}"),
    ("estimates", "/api/estimates/{ticker}"),
    ("dividends", "/api/div/{ticker}"),
    ("macro_series", "/api/series/{sid}"),
    ("yield_curve", "/api/curve/{region}"),
    ("focus_survey", "/api/focus/summary"),
    ("economic_calendar", "/api/calendar"),
    ("fx_cross", "/api/fx/cross"),
    ("world_indices", "/api/wei"),
    ("news_search", "/api/nse"),
    ("filings", "/api/docs/{ticker}"),
    ("screen", "/api/screen"),
    ("options_chain", "/api/opt/{ticker}"),
    ("vol_state", "/api/vols/{ticker}"),
    ("fields_search", "/api/fields"),
    # Roadmap waves 1–5 (W5-3). FFLD, the NSIG ranking and XSCR are personal when given the user's cases / list, so
    # they stay reachable through get_data (public form only) but are not pinned.
    ("fundamental_scores", "/api/fscore/{ticker}/summary"),
    ("dcf_monte_carlo", "/api/dcfmc/{ticker}"),
    ("cftc_positioning", "/api/cftc/screen"),
    ("technical_screen", "/api/tscr"),
    ("options_analytics", "/api/opta/{ticker}"),
    ("option_strategy", "/api/ostr/{ticker}"),
    ("earnings_implied_move", "/api/ernm/{ticker}"),
    ("us_options_chain", "/api/optus/{sym}"),
    ("vix_futures_curve", "/api/vxc"),
    ("news_signals", "/api/nsig/{ticker}"),
    ("macro_surprise", "/api/surprise/overview"),
    ("treasury_auctions", "/api/auct/us"),
    ("series_diagnostics", "/api/mstats"),
    ("chart_studies", "/api/studies"),
]


def _category(module: str, path: str) -> str:
    return _PATH_CATEGORY.get(path) or _MODULE_CATEGORY.get(module) or "other"


def _slug(path: str) -> str:
    """'/api/prices/{ticker}' -> 'prices_ticker' (stable while the path template is)."""
    p = path[len("/api/"):] if path.startswith("/api/") else path.lstrip("/")
    return re.sub(r"[^a-z0-9]+", "_", p.lower()).strip("_") or "root"


def served(pattern: str) -> bool:
    """Whether /api/mcp/get may run this route pattern at all (its query is still checked per call)."""
    return ai_exposure.listed(pattern, False) and not excluded(pattern)


_cat_lock = threading.Lock()
_cat_cache: tuple[tuple, dict] | None = None


def catalogue() -> dict:
    """The routes an MCP client may call (see the module doc), built from app.ROUTES_GET and apidoc.describe."""
    global _cat_cache
    from . import apidoc, app
    key = tuple((p, id(fn)) for p, fn in app.ROUTES_GET)
    with _cat_lock:
        if _cat_cache is not None and _cat_cache[0] == key:
            return _cat_cache[1]
    by_path = {path: tool for tool, path in PINNED}
    routes, ids, pinned = [], set(), []
    for pattern, fn in app.ROUTES_GET:
        if not served(pattern):
            continue
        it = apidoc.describe("GET", pattern, fn)
        rid = base = _slug(it["path"])
        n = 2
        while rid in ids:
            rid, n = f"{base}_{n}", n + 1
        ids.add(rid)
        tool = by_path.get(it["path"])
        if tool:
            hit = ai_exposure.resolve(it["example_path"], app.ROUTES_GET)
            if not (hit and hit[0] == pattern and ai_exposure.route_class(pattern) == ai_exposure.PUBLIC):
                tool = None
        if tool and any(p["tool"] == tool for p in pinned):  # a template served by two patterns: the first wins
            tool = None
        cat = _category(it["module"], it["path"])
        routes.append({"id": rid, "pattern": pattern, "path": it["path"], "example_path": it["example_path"],
                       "path_params": list(it["path_params"]), "query": list(it["query"]),
                       "params_doc": dict(it.get("params_doc") or {}), "summary": it["summary"], "module": it["module"],
                       "category": cat, "pinned": tool})
        if tool:
            pinned.append({"tool": tool, "id": rid, "path": it["path"], "pattern": pattern, "summary": it["summary"]})
    order = {t: i for i, (t, _) in enumerate(PINNED)}
    pinned.sort(key=lambda p: order[p["tool"]])
    counts = collections.Counter(r["category"] for r in routes)
    cats = [{"key": k, "label": label, "count": counts[k]} for k, label in CATEGORIES if counts.get(k)]
    try:
        from . import fields
        fields_count = len(fields.catalogue())
    except Exception:  # the FLDS dictionary is a nicety here; the catalogue must not fail on it
        fields_count = None
    out = {"version": VERSION, "routes": routes, "categories": cats, "pinned": pinned, "fields_count": fields_count}
    with _cat_lock:
        _cat_cache = (key, out)
    return out


# ------------------------------------------------------------------ call caps and log

_now = time.time  # tests patch it
_lock = threading.Lock()
_minute: collections.deque = collections.deque()  # times of the calls in the last 60 s
_day = {"key": None, "n": 0}
_log: collections.deque = collections.deque(maxlen=LOG_SIZE)


def _env_int(name: str, default: int) -> int:
    try:
        v = int(str(os.environ.get(name, "")).strip())
    except ValueError:
        return default
    return v if v >= 1 else default


def limits() -> dict:
    """{per_min, per_day}: PERSONALBB_MCP_PER_MIN / PERSONALBB_MCP_PER_DAY (integers ≥ 1), else 60 / 2000."""
    return {"per_min": _env_int("PERSONALBB_MCP_PER_MIN", DEFAULT_PER_MIN),
            "per_day": _env_int("PERSONALBB_MCP_PER_DAY", DEFAULT_PER_DAY)}


def _day_key(t: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(t))


def _take(t: float) -> None:
    """Counts one call, or HttpError 429 when the minute or the day cap is reached (that call is not counted)."""
    lim = limits()
    with _lock:
        while _minute and _minute[0] <= t - 60:
            _minute.popleft()
        if _day["key"] != _day_key(t):
            _day.update(key=_day_key(t), n=0)
        if _day["n"] >= lim["per_day"]:
            raise HttpError(429, f"limite diário de chamadas MCP atingido ({lim['per_day']}/dia; "
                                 "PERSONALBB_MCP_PER_DAY) / daily MCP call cap reached", limit="day",
                            per_day=lim["per_day"])
        if len(_minute) >= lim["per_min"]:
            wait = max(1, int(_minute[0] + 60 - t + 0.999))
            raise HttpError(429, f"limite de chamadas MCP por minuto atingido ({lim['per_min']}/min; "
                                 f"PERSONALBB_MCP_PER_MIN) — tente em {wait} s / per-minute MCP call cap reached, "
                                 f"retry in {wait} s", limit="minute", per_min=lim["per_min"], retry_after=wait)
        _minute.append(t)
        _day["n"] += 1


def _record(t: float, route: str | None, status: int, ms: float, chars: int) -> None:
    entry = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t)), "route": route, "status": status,
             "ms": round(ms, 1), "chars": chars}
    with _lock:
        _log.append(entry)


def reset() -> None:
    """Clears the counters and the log (tests)."""
    global _cat_cache
    with _lock:
        _minute.clear()
        _day.update(key=None, n=0)
        _log.clear()
    with _cat_lock:
        _cat_cache = None


# ------------------------------------------------------------------ handlers

def h_catalogue(q):
    """MCP bridge: the GET routes an MCP client may call, by category, with pinned tool names (public data only).

    q: (none)"""
    return catalogue()


def _status_of(e: BaseException) -> int:
    if isinstance(e, HttpError):
        return e.status
    if isinstance(e, SourceError):
        return 502
    if isinstance(e, (ValueError, KeyError, LookupError)):
        return 400
    return 500


def _redacted(e: BaseException, status: int) -> Exception | None:
    """The same error (same HTTP status) without a local path or the user name in its text — an OSError deep in a
    handler names the user's profile folder (C:/Users/<name>/…), and app._run sends the text to the MCP client — or
    None when it has none."""
    if not isinstance(e, Exception):
        return None
    from .manifest import redact
    msg = str(e) if status != 500 else f"{type(e).__name__}: {e}"
    clean = redact(msg)
    if clean == msg:
        return None
    if isinstance(e, SourceError):
        out = SourceError(e.source, "", e.status)
        out.args = (clean,)
        return out
    if isinstance(e, HttpError):
        out = HttpError(e.status, clean)
        out.payload = {**e.payload, "error": clean}
        return out
    if 400 <= status < 500:
        return HttpError(status, clean)
    return RuntimeError(clean)


def h_get(q):
    """MCP bridge: runs one public GET route under the ASK policy (no personal data) and returns its JSON as size-capped text with source and as-of.

    q: path= local API path with its query, URL-encoded once (e.g. %2Fapi%2Fprices%2FPETR4%3Frange%3D1y); only this field is read"""
    from . import ai
    t0, at = time.perf_counter(), _now()
    route: str | None = None
    status, chars = 200, 0
    try:
        _take(at)
        raw = str(q.get("path") or "").strip()
        if not raw:
            raise ValueError("informe path=/api/… / path=/api/… is required")
        if len(raw) > MAX_PATH_CHARS:
            raise ValueError(f"path longo demais (máx. {MAX_PATH_CHARS}) / path too long")
        if _denied_path(raw):
            raise HttpError(403, "rota não disponível via MCP / route not available through MCP")
        norm, q2 = ai_exposure.normalize(raw)
        try:
            route = ai._resolve_route(norm, q2, False)[0]
        except PermissionError as e:
            raise HttpError(403, str(e)) from None
        except LookupError as e:
            raise HttpError(404, str(e)) from None
        if not served(route):
            raise HttpError(403, "rota não disponível via MCP / route not available through MCP")
        from . import contracts  # C08: stamping mode here, NaN-safe text below
        try:
            how = "off" if contracts.in_process_mode() == "off" else "lenient"  # PERSONALBB_CONTRACTS=off wins
            out = ai.api_get(raw, False, contract=True, how=how)  # C08: contract + metadata, never a 500
        except PermissionError as e:  # a result naming a CIX custom index, refused by ai_exposure.redact
            if e.errno is not None:  # an OS access/sharing error from the handler (file lock, AV): not a policy
                # refusal, so a 500 the client may retry, and without the local path that str(e) would carry
                raise RuntimeError("erro temporário de acesso a arquivo; tente de novo / "
                                   "temporary file access error, retry") from None
            raise HttpError(403, str(e)) from None
        full = contracts.dumps(out, norm, compact=True)  # C08: NaN/±Inf become null (logged), uncontracted too  # (ai.compact below nulls them as well)
        text = full if len(full) <= ai.TOOL_RESULT_CHARS else ai.compact(out)
        src, asof = ai.provenance(out)
        chars = len(text)
        return {"ok": True, "route": route, "source": src, "asof": asof, "text": text, "truncated": text != full,
                "chars": chars}
    except BaseException as e:
        status = _status_of(e)
        clean = _redacted(e, status)
        if clean is not None:
            raise clean from None
        raise
    finally:
        _record(at, route, status, (time.perf_counter() - t0) * 1000, chars)


def h_log(q):
    """MCP bridge: the last 200 calls to /api/mcp/get (time, route pattern, status, ms, size; never query values) and the call caps.

    q: (none)"""
    from . import config
    t = _now()
    lim = limits()
    with _lock:
        calls = list(reversed(_log))
        minute = sum(1 for x in _minute if x > t - 60)
        day = _day["n"] if _day["key"] == _day_key(t) else 0
    return {"calls": calls, "size": LOG_SIZE, "limits": lim, "used": {"minute": minute, "day": day},
            # how to start the bridge on this computer: the Python running this worker (the bundled python.exe of an
            # installed app) and the folder that holds the personalbb_worker package (for PYTHONPATH)
            "launch": {"python": sys.executable, "module": "personalbb_worker.mcp_server",
                       "pythonpath": os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       # this worker's port: a dev/test worker (not 18100) needs PERSONALBB_WORKER_URL in the snippet
                       "port": config.PORT}}


ROUTES_GET = [
    (r"^/api/mcp/catalogue$", h_catalogue),
    (r"^/api/mcp/get$", h_get),
    (r"^/api/mcp/log$", h_log),
]
ROUTES_POST: list = []
