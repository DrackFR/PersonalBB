"""RVC / RVH: relative value of a company against its peer group, on two metrics (scatter + OLS) or one (histogram).

  GET /api/rvc/<ID>?x=roe&y=pvp&peers=industry|sector|<list>&n=30&trim=0|1
  GET /api/rvh/<ID>?metric=pe&peers=…&n=30&trim=0|1

No data source of its own: rows and metrics are COMP's. Industry peers come from the keyless TradingView screen
(compfree.py, any market). Sector peers or a list of B3 tickers for a B3 company come from brapi Pro (comps.py) when it
answers, else TradingView. Fixtures mode uses comps' fictitious DEMO3 group.

The group statistics use the peers only (the company is excluded, like COMP's median), so it never pulls its own
reference. Outliers: modified z-score 0.6745·|v − median| / MAD > 3.5 (Iglewicz–Hoaglin) among the peers (on ln v for size
metrics); flagged, and left out of the statistics only with trim=1."""

import math
import re
import statistics

from . import compfree, comps, config, fixtures
from .net import SourceError

MAX_N = 30
OUTLIER_Z = 3.5
MAX_BINS = 40
SIZE = {"market_cap", "ev"}
_UNIT = {"multiple": "x", "ratio": "x", "pct": "%", "money": "money"}
# Price levels, counts and text do not compare across companies.
CATALOGUE = {k: {"key": k, "pt": pt, "en": en, "unit": _UNIT[kind], "size": k in SIZE}
             for k, pt, en, kind in comps.METRICS + comps.OPTIONAL_METRICS if kind in _UNIT}


# ------------------------------------------------------------------ statistics (pure)

def fit(xs: list[float], ys: list[float]) -> dict | None:
    """OLS y = a + b·x; s = residual standard error (n − 2). None with fewer than 3 points or a constant x."""
    n = len(xs)
    if n < 3:
        return None
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx <= 0 or max(xs) == min(xs):
        return None
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    a = my - b * mx
    sse = sum((y - a - b * x) ** 2 for x, y in zip(xs, ys))
    sst = sum((y - my) ** 2 for y in ys)
    return {"a": a, "b": b, "r2": max(0.0, 1 - sse / sst) if sst > 0 else None, "s": math.sqrt(sse / (n - 2)), "n": n}


def residual(model: dict | None, x: float | None, y: float | None) -> dict | None:
    """The company against a fit: fitted value, residual y − fitted and z = residual / s."""
    if model is None or x is None or y is None:
        return None
    hat = model["a"] + model["b"] * x
    e = y - hat
    s = model["s"]
    # An (almost) exact fit has no dispersion to measure the residual against.
    return {"fitted": hat, "residual": e, "z": e / s if s > 1e-12 * (abs(model["a"]) + abs(hat) + 1e-12) else None}


def outliers(values: list[float]) -> list[bool]:
    """Modified z-score on the median absolute deviation; nothing is flagged when the MAD is 0 or n < 4."""
    if len(values) < 4:
        return [False] * len(values)
    med = statistics.median(values)
    mad = statistics.median(abs(v - med) for v in values)
    if mad <= 0:
        return [False] * len(values)
    return [0.6745 * abs(v - med) / mad > OUTLIER_Z for v in values]


def quartiles(values: list[float]) -> tuple[float, float, float] | None:
    """Q1, median, Q3 by linear interpolation between order statistics (inclusive method)."""
    if not values:
        return None
    if len(values) == 1:
        return (values[0],) * 3
    return tuple(statistics.quantiles(values, n=4, method="inclusive"))


def percentile(values: list[float], v: float | None) -> float | None:
    """Mid-rank percentile of v within values: (below + ½·equal) / n · 100."""
    if v is None or not values:
        return None
    below = sum(1 for x in values if x < v)
    equal = sum(1 for x in values if x == v)
    return (below + equal / 2) / len(values) * 100


def bins(values: list[float], mark: float | None = None) -> tuple[list[dict], dict]:
    """Freedman–Diaconis bins: width 2·IQR·n^(−1/3) (Sturges when the IQR is 0), at most MAX_BINS. The axis also
    spans `mark` (the company), which is not counted."""
    if not values:
        return [], {"rule": "freedman-diaconis", "count": 0, "width": None}
    lo, hi = min(values), max(values)
    if mark is not None:
        lo, hi = min(lo, mark), max(hi, mark)
    n = len(values)
    q1, _, q3 = quartiles(values)
    h = 2 * (q3 - q1) / n ** (1 / 3)
    rule = "freedman-diaconis"
    if hi <= lo:
        return [{"lo": lo, "hi": hi, "count": n}], {"rule": rule, "count": 1, "width": 0.0}
    if h > 0:
        k = math.ceil((hi - lo) / h)
    else:
        k, rule = math.ceil(math.log2(n)) + 1, "sturges"
    k = max(1, min(k, MAX_BINS))
    w = (hi - lo) / k
    out = [{"lo": lo + i * w, "hi": hi if i == k - 1 else lo + (i + 1) * w, "count": 0} for i in range(k)]
    for v in values:
        out[min(k - 1, int((v - lo) / w))]["count"] += 1
    return out, {"rule": rule, "count": k, "width": w}


def flags(values: list[float], size: bool = False) -> list[bool]:
    """outliers() on the values, on their logs for a size metric (sizes are skewed by orders of magnitude)."""
    if size and values and min(values) > 0:
        values = [math.log(v) for v in values]
    return outliers(values)


# ------------------------------------------------------------------ peers (COMP's)

def check_metric(key: str | None, default: str) -> str:
    key = (key or default).strip().lower()
    if key not in CATALOGUE:
        ok = ", ".join(CATALOGUE)
        raise ValueError(f"métrica inválida: {key} (use {ok}) / invalid metric: {key} (use {ok})")
    return key


def load(ticker: str, q: dict) -> tuple[dict, str]:
    """(COMP payload, peers mode: industry | sector | explicit)."""
    raw = (q.get("peers") or "industry").strip()
    mode = raw.lower() if raw.lower() in ("industry", "sector") else "explicit"
    peers = [p for p in re.split(r"[,;\s]+", raw) if p] if mode == "explicit" else []
    if mode == "explicit" and not peers:
        raise ValueError("informe os pares / provide the peers")
    n = max(3, min(int(q.get("n") or MAX_N), MAX_N))
    tid = ticker.upper()
    if config.MODE == "fixtures" or tid == fixtures.TICKER:
        return comps.comps(tid, ",".join(peers) or None, n), mode
    b3 = compfree._B3
    brapi_error = None
    if b3.match(tid) and mode != "industry" and all(b3.match(p.upper()) for p in peers):
        try:
            return comps.comps(tid, ",".join(peers) or None, n), mode
        except (LookupError, SourceError, ValueError) as e:  # no token or no answer: the keyless source
            brapi_error = str(e)
    args = {"peers": ",".join(peers), "n": str(n), "by": "sector" if mode == "sector" else "industry"}
    if peers:  # market caps of different markets are only comparable converted
        us = tid.endswith(".US")
        markets = {compfree.market_of(compfree.canonical(p, us)) for p in [tid, *peers]}
        if len(markets) > 1:
            args["ccy"] = "USD"
    d = compfree.view(tid, args)
    if brapi_error:
        d = {**d, "errors": [*(d.get("errors") or []), f"brapi Pro: {brapi_error}"]}
    return d, mode


def _available(d: dict) -> list[dict]:
    """The metrics this peer source provides, with how many rows of the group have a value."""
    return [{**CATALOGUE[m["key"]], "n": sum(1 for r in d["rows"] if r.get(m["key"]) is not None)}
            for m in d["metrics"] if m["key"] in CATALOGUE]


def _why(row: dict, key: str) -> str:
    """COMP nulls a non-positive multiple and says so in the row's notes; anything else is simply missing."""
    return "not_meaningful" if any(n.startswith(f"{key}:") for n in row.get("notes") or []) else "missing"


def _meta(d: dict, mode: str, trim: bool) -> dict:
    return {"ticker": d["ticker"], "name": d["target"].get("name"), "peers_mode": mode, "selection": d.get("selection"),
            "currency": d.get("currency") or d["target"].get("currency"), "metrics": _available(d), "trim": trim,
            "outlier_rule": {"method": "modified z-score (median / MAD)", "threshold": OUTLIER_Z},
            "errors": d.get("errors") or [], "notes": d.get("notes") or [], "pending": d.get("pending") or [],
            "source": d.get("source"), "ingested_at": d.get("ingested_at"), "stale": d.get("stale", False),
            "fixture": bool(d.get("fixture"))}


def _point(r: dict) -> dict:
    return {"ticker": r["ticker"], "name": r.get("name"), "mcap": r.get("market_cap"), "role": r.get("role", "peer"),
            "outlier": False, "excluded": False}


def _count(dropped: dict, reason: str, n: int = 1) -> None:
    if n:
        dropped[reason] = dropped.get(reason, 0) + n


# ------------------------------------------------------------------ views

def scatter(d: dict, mode: str, x: str, y: str, trim: bool = False) -> dict:
    points, dropped = [], {}
    _count(dropped, "no_data", len(d.get("missing") or []))
    company = None
    for r in d["rows"]:
        vx, vy = r.get(x), r.get(y)
        if r.get("role") == "target":
            company = {**_point(r), "x": vx, "y": vy}
        if vx is None or vy is None:
            _count(dropped, f"{_why(r, x)}_x" if vx is None else f"{_why(r, y)}_y")
            continue
        points.append(company if r.get("role") == "target" else {**_point(r), "x": vx, "y": vy})
    peers = [p for p in points if p["role"] != "target"]
    for axis in ("x", "y"):
        for p, flag in zip(peers, flags([p[axis] for p in peers], {"x": x, "y": y}[axis] in SIZE)):
            p["outlier"] = p["outlier"] or flag
    for p in peers:
        p["excluded"] = trim and p["outlier"]
    used = [p for p in peers if not p["excluded"]]
    model = fit([p["x"] for p in used], [p["y"] for p in used])
    log_model, log_company = None, None
    if x in SIZE:
        pos = [p for p in used if p["x"] > 0]
        log_model = fit([math.log(p["x"]) for p in pos], [p["y"] for p in pos])
        cx = company.get("x")
        log_company = residual(log_model, math.log(cx) if cx and cx > 0 else None, company.get("y"))
    return {**_meta(d, mode, trim), "x": CATALOGUE[x], "y": CATALOGUE[y], "points": points, "company": company,
            "dropped": dropped, "n_peers": len(used), "fit": model, "residual": residual(model, company["x"], company["y"]),
            "log_fit": log_model, "log_residual": log_company}


def histogram(d: dict, mode: str, key: str, trim: bool = False) -> dict:
    points, dropped = [], {}
    _count(dropped, "no_data", len(d.get("missing") or []))
    company = None
    for r in d["rows"]:
        v = r.get(key)
        if r.get("role") == "target":
            company = {**_point(r), "value": v}
        if v is None:
            _count(dropped, _why(r, key))
            continue
        if r.get("role") != "target":
            points.append({**_point(r), "value": v})
    for p, flag in zip(points, flags([p["value"] for p in points], key in SIZE)):
        p["outlier"], p["excluded"] = flag, trim and flag
    values = [p["value"] for p in points if not p["excluded"]]
    q = quartiles(values)
    cv = company["value"]
    hist, rule = bins(values, cv)
    return {**_meta(d, mode, trim), "metric": CATALOGUE[key], "points": points, "company": company, "dropped": dropped,
            "n_peers": len(values), "bins": hist, "bin_rule": rule, "mean": statistics.fmean(values) if values else None,
            "median": q[1] if q else None, "q1": q[0] if q else None, "q3": q[2] if q else None,
            "percentile": percentile(values, cv)}


# ------------------------------------------------------------------ routes

def h_rvc(q, ticker):
    x, y = check_metric(q.get("x"), "roe"), check_metric(q.get("y"), "pvp")  # before any fetch
    d, mode = load(ticker, q)
    return scatter(d, mode, x, y, q.get("trim") == "1")


def h_rvh(q, ticker):
    key = check_metric(q.get("metric"), "pe")
    d, mode = load(ticker, q)
    return histogram(d, mode, key, q.get("trim") == "1")


ROUTES_GET = [
    (r"^/api/rvc/([A-Za-z0-9._^=\-]+)$", h_rvc),
    (r"^/api/rvh/([A-Za-z0-9._^=\-]+)$", h_rvh),
]
