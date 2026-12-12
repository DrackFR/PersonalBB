"""HSE / SGIP / ISGP: spreads of two securities on intraday bars, with the math of hsx.py (HSN / HSP / SGP).

Data: the CHART intraday bars (ibars.load), inner-joined on the bar's start floored to the bar size; `dropped` counts
the bars only one security had. Prices are as traded (no dividend adjustment) and each security stays in its own
currency. A window spans several sessions, so returns and the rolling statistics include the overnight gaps.

mode=price  spread = A − B (price units) and ratio A / B.
mode=norm   both rebased to 100 on the first common bar; spread = A* − B* (hsx.norm_spread).
mode=pct    (A/B − 1)·100 and ln(A/B) (hsx.pct_spread).
mode=stat   hedge ratio OLS / TLS on log prices, rolling mean ±σ bands, z, AR(1) half-life (in bars), Engle–Granger
            (hsx.stat_spread).
"""

from __future__ import annotations

from datetime import datetime, timezone

from . import hsx, ibars
from .net import now_iso

MODES = ("price", "norm", "pct", "stat")


def _key(ts: int, step: int) -> str:
    """Sortable ISO key of the bucket (hsx.align compares strings)."""
    return datetime.fromtimestamp(ts - ts % step, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def keyed(bars: list[dict], step: int) -> dict[str, float]:
    return {_key(int(b["time"]), step): float(b["close"]) for b in bars}


def params(q) -> dict:
    mode = (q.get("mode") or "price").lower()
    if mode not in MODES:
        raise ValueError(f"mode ∈ {', '.join(MODES)}")
    # hsx.params validates the window and the hedge ratio the same way as the daily screens
    p = hsx.params({"mode": "stat", "window": q.get("window"), "hedge": q.get("hedge")})
    return {"mode": mode, "interval": ibars.parse_interval(q, "5m"), "range": ibars.parse_range(q, "5d"),
            "window": p["window"], "hedge": p["hedge"]}


def price_spread(pa: list[float], pb: list[float]) -> dict:
    return {"spread": [x - y for x, y in zip(pa, pb)], "ratio": [x / y for x, y in zip(pa, pb)]}


def analyse(pa: list[float], pb: list[float], p: dict) -> dict:
    if p["mode"] != "price":
        return hsx.analyse(pa, pb, p)
    if len(pa) < 2:
        raise ValueError("sem barras em comum no período / no common bars in the range")
    r = price_spread(pa, pb)
    return {**r, "stats": hsx.summary(r["spread"]), "ratio_stats": hsx.summary(r["ratio"])}


def sessions(sec: str, times: list[int]) -> list[int]:
    """Index of the first bar of each trading day (the first security's exchange clock)."""
    out, last = [], None
    for i, ts in enumerate(times):
        d = ibars.local(sec, ts).date()
        if d != last:
            out.append(i)
            last = d
    return out


def h_hsxi(q, a, b):
    """Intraday spread of two securities: price difference and ratio (HSE, ISGP), rebased, percentage / log ratio or
    statistical pair spread (SGIP).

    GET /api/hsxi/PETR4/PETR3?mode=price|norm|pct|stat&interval=1m|2m|5m|15m|30m|1h|90m&range=1d|5d|1mo|3mo&window=60&hedge=ols|tls"""
    a, b = a.upper(), b.upper()
    if a == b:
        raise ValueError("os dois ativos são iguais / the two securities are the same")
    p = params(q)
    step = ibars.SECONDS[p["interval"]]
    la, lb = ibars.load(a, p["interval"], p["range"]), ibars.load(b, p["interval"], p["range"])
    for sec, d in ((a, la), (b, lb)):
        if not d["bars"]:
            raise LookupError(f"{sec}: sem barras intradiárias no período / no intraday bars in the range")
    ds, pa, pb, dropped = hsx.align(keyed(la["bars"], step), keyed(lb["bars"], step))
    res = analyse(pa, pb, p)
    times = [int(datetime.strptime(k, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()) for k in ds]
    starts = sessions(a, times)
    spread = res.get("spread") or res.get("pct")
    return {"a": a, "b": b, **p, "times": times, "n": len(times), "dropped": dropped, "a_close": pa, "b_close": pb,
            "sessions": starts, "today": ibars.local(a, times[-1]).date().isoformat(),
            "today_change": spread[-1] - spread[starts[-1]] if spread else None,
            "half_life_min": res["half_life"] * step / 60 if res.get("half_life") else None,
            "sources": [la["source"], lb["source"]], "notes": [n for n in (la["note"], lb["note"]) if n],
            "computed_at": now_iso(), **res}


ROUTES_GET = [
    (r"^/api/hsxi/([A-Za-z0-9._^=\-]+)/([A-Za-z0-9._^=\-]+)$", h_hsxi),
]
