"""VCON: volatility cones — the distribution of realised volatility by measurement window, with today's value on it.

Data: dividend-adjusted closes (stats_api.closes: the CHART / BETA / GARCH path) over the last ?years (default 5,
1–20). Daily log returns r_t = ln(P_t / P_{t−1}).

For each window n ∈ {10, 21, 42, 63, 126, 252} sessions: the rolling realised vol
    RV_n(t) = sample stdev (n − 1) of r_{t−n+1..t} × √A × 100   (A = 365 for crypto, else 252)
is computed at every session where the window fills (overlapping windows, so consecutive values share n − 1 returns:
the quantiles are those of a highly autocorrelated series, not of independent draws). The cone is the min, p10, p25,
p50, p75, p90 and max of RV_n over the sample (linear-interpolation quantiles); "now" is RV_n at the last close and its
percentile is the share of RV_n values ≤ now.

Implied vol point (only when a free series exists for the security, as in HIVG / ivhist.py, read-only here):
  - US securities mapped to a Cboe index (SPY → VIX9D / VIX / VIX3M at 9, 30 and 93 calendar days ≈ 6, 21 and 63
    sessions; QQQ → VXN, GLD → GVZ, AAPL → VXAPL, … at 30 days ≈ 21 sessions): the last close of the index;
  - B3 underlyings: the last ATM IV snapshot stored by HIVG (21-DU constant maturity, or the front expiry), with its
    date — HIVG builds that history locally, VCON never takes a snapshot itself;
  - BOVA11 / ^BVSP / IBOV: VXEWZ is shown as a proxy only (the 30-day IV of EWZ, in US dollars), flagged as such.
IV is returned in % per year like the realised vol (Cboe and HIVG store decimals).
Results are cached in the kv table per (ticker, years), keyed by the last bar date, the number of closes and the last
close, so the cone is recomputed once per new close.
"""

import json
import math
from datetime import date, timedelta

from . import store
from .garch import quantile
from .net import now_iso

WINDOWS = (10, 21, 42, 63, 126, 252)
QS = (("min", 0.0), ("p10", 0.10), ("p25", 0.25), ("p50", 0.50), ("p75", 0.75), ("p90", 0.90), ("max", 1.0))
CACHE_VERSION = 1
MIN_RETURNS = 60
SERIES_POINTS = 1600   # rolling series sent to the UI (most recent)
# Cboe index → (calendar days, ≈ sessions); the term points SPY has
CBOE_TENOR = {"VIX9D": (9, 6), "VIX": (30, 21), "VIX3M": (93, 63)}
SPY_TERM = ("VIX9D", "VIX", "VIX3M")
PROXY_ONLY = {"BOVA11", "^BVSP", "IBOV.IDX"}   # VXEWZ is EWZ (USD), not the security itself


def per_year(ticker: str) -> int:
    return 365 if ticker.upper().endswith(".CRYPTO") else 252


def log_returns(closes: list[float]) -> list[float]:
    return [math.log(b / a) for a, b in zip(closes, closes[1:])]


def rolling_vol(rets: list[float], n: int, ann: int = 252) -> list[float | None]:
    """RV_n after each return (annualised %), None until the window fills; O(len) running sums, re-anchored."""
    out: list[float | None] = []
    s = s2 = 0.0
    for i, r in enumerate(rets):
        s += r
        s2 += r * r
        if i >= n:
            o = rets[i - n]
            s -= o
            s2 -= o * o
        if i % 500 == 0 and i >= n:   # re-anchor: running sums drift on long series
            win = rets[i - n + 1:i + 1]
            s, s2 = sum(win), sum(x * x for x in win)
        if i >= n - 1:
            v = (s2 - s * s / n) / (n - 1)
            out.append(math.sqrt(max(v, 0.0) * ann) * 100)
        else:
            out.append(None)
    return out


def cone(dates: list[str], closes: list[float], ann: int = 252, windows=WINDOWS) -> dict:
    """The cone from ascending dates/positive closes (pure)."""
    if len(closes) - 1 < MIN_RETURNS:
        raise ValueError(f"histórico curto: {max(len(closes) - 1, 0)} retornos (mínimo {MIN_RETURNS})")
    rets = log_returns(closes)
    rdates = dates[1:]
    rows, series = [], {}
    for n in windows:
        rv = rolling_vol(rets, n, ann)
        xs = [x for x in rv if x is not None]
        if len(xs) < 2:
            rows.append({"window": n, "n": len(xs), "available": False})
            continue
        srt = sorted(xs)
        now = xs[-1]
        row = {"window": n, "n": len(xs), "available": True, "now": now,
               "percentile": sum(1 for x in xs if x <= now) / len(xs) * 100,
               "mean": sum(xs) / len(xs), "since": rdates[n - 1]}
        for k, q in QS:
            row[k] = quantile(srt, q)
        rows.append(row)
        series[str(n)] = [round(x, 3) if x is not None else None for x in rv[-SERIES_POINTS:]]
    return {"windows": rows, "dates": rdates[-SERIES_POINTS:], "series": series, "n_returns": len(rets),
            "first": dates[0], "as_of": dates[-1], "per_year": ann}


# ---------------------------------------------------------------- implied vol (read-only, from ivhist)

def implied_points(ticker: str) -> tuple[list[dict], list[str]]:
    """IV points for the security, as HIVG has them. Returns (points, notes); never takes a snapshot."""
    from . import ivhist, markets
    t = ticker.upper()
    r = markets.route(t)
    pts, notes = [], []

    def cboe(sym: str, proxy: bool):
        s = ivhist.cboe_series(sym)
        if not s["points"]:
            return
        d, x = s["points"][-1]
        cal, sess = CBOE_TENOR.get(sym, (30, 21))
        pts.append({"source": "Cboe", "index": sym, "date": d, "iv": x * 100, "days": cal, "sessions": sess, "proxy": proxy,
                    "label": ivhist.INDICES[sym][0], "label_en": ivhist.INDICES[sym][1]})

    if r is not None and r.market == "US":
        idx = ivhist.SECURITY_INDEX.get(r.symbol)
        if not idx:
            notes.append("sem índice de volatilidade implícita gratuito para este ativo (Cboe)")
        for sym in (SPY_TERM if idx == "VIX" else (idx,) if idx else ()):
            cboe(sym, False)
        return pts, notes
    if r is not None and r.market != "INDEX":
        notes.append("sem série gratuita de volatilidade implícita para este ativo")
        return pts, notes
    if r is None and not t.startswith("^"):   # B3: HIVG's local ATM snapshots
        b3 = ivhist.b3_points(t)
        if b3:
            p = b3[-1]
            iv, cm = (p.get("iv_cm"), True) if p.get("iv_cm") else (p.get("iv_front"), False)
            pts.append({"source": "HIVG (B3)", "index": None, "date": p["trade_date"], "iv": iv * 100,
                        "days": None, "sessions": 21 if cm else p.get("du_front"), "proxy": False,
                        "label": "IV no dinheiro (21 DU)" if cm else "IV no dinheiro (vencimento mais próximo)",
                        "label_en": "ATM IV (21 business days)" if cm else "ATM IV (front expiry)"})
        else:
            notes.append("sem IV histórica gravada para este ativo — abra HIVG para começar a série")
    if t in PROXY_ONLY or (r is not None and r.id in PROXY_ONLY):
        cboe("VXEWZ", True)
    if not pts and not notes:
        notes.append("sem série gratuita de volatilidade implícita para este ativo")
    return pts, notes


# ---------------------------------------------------------------- data, cache and route

def _years(q) -> int:
    y = q.get("years") or "5"
    if not str(y).isdigit() or not 1 <= int(y) <= 20:
        raise ValueError("years entre 1 e 20")
    return int(y)


def vcon_for(ticker: str, years: int = 5, closes_fn=None) -> dict:
    t = ticker.upper()
    if closes_fn is None:
        from .stats_api import closes as closes_fn  # lazy: stats_api imports app
    cl, src = closes_fn(t)
    ds = sorted(d for d, c in cl.items() if c and c > 0)
    if not ds:
        raise LookupError("sem preços")
    since = (date.fromisoformat(ds[-1]) - timedelta(days=round(365.25 * years))).isoformat()
    ds = [d for d in ds if d >= since]
    cs = [cl[d] for d in ds]
    key = f"vcon:v{CACHE_VERSION}:{t}:{years}"
    sig = f"{ds[-1]}|{len(ds)}|{cs[-1]:.8g}"
    hit = store.kv_get(key)
    if hit:
        old = json.loads(hit)
        if old.get("sig") == sig:
            return old["data"] | {"cached": True}
    data = cone(ds, cs, per_year(t)) | {"ticker": t, "years": years, "source": src, "computed_at": now_iso()}
    store.kv_set(key, json.dumps({"sig": sig, "data": data}, ensure_ascii=False))
    return data | {"cached": False}


def h_vcon(q, ticker):
    out = vcon_for(ticker, _years(q))
    errors = []
    try:
        iv, notes = implied_points(ticker)
    except Exception as e:  # noqa: BLE001 — the implied point is optional context
        iv, notes = [], []
        errors.append(f"IV: {e}")
    return {**out, "implied": iv, "implied_notes": notes, "errors": errors,
            "method": {"pt": "Vol realizada = desvio-padrão amostral dos log-retornos diários na janela × √"
                             f"{out['per_year']}; janelas sobrepostas (valores consecutivos compartilham n−1 retornos).",
                       "en": "Realised vol = sample stdev of daily log returns in the window × √"
                             f"{out['per_year']}; overlapping windows (consecutive values share n−1 returns)."}}


ROUTES_GET = [(r"^/api/vcon/([A-Za-z0-9.\-^]+)$", h_vcon)]
