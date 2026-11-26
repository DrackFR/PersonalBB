"""VCON: volatility cones — the distribution of realised volatility by measurement window, with today's value on it.

Data: the daily bars of the CHART path (app.h_prices; brapi index rows for ^BVSP), adjusted for proceeds (adj_close,
the same closes as stats_api.closes / BETA / GARCH), over the last ?years (default 5, 1–20). Daily log returns
r_t = ln(P_t / P_{t−1}).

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
Range-based estimators (W2-3 / OB-1.5; ?est=cc|parkinson|gk|rs|yz, default cc). Per session t, from the bar's open
O, high H, low L and close C and the previous close C₋₁ (all adjusted, see below):
    o = ln(O/C₋₁) overnight,  c = ln(C/O) open-to-close,  u = ln(H/O),  d = ln(L/O),  hl = ln(H/L)
  Parkinson (1980)       σ² = mean[hl²] / (4 ln 2)                                   intraday range only
  Garman–Klass (1980)    σ² = mean[½ hl² − (2 ln 2 − 1) c²]                           intraday only, assumes no drift
  Rogers–Satchell (1991) σ² = mean[u(u − c) + d(d − c)]                               intraday only, drift-independent
  Yang–Zhang (2000)      σ² = V_o + k V_c + (1 − k) V_rs,  k = 0.34 / (1.34 + (m + 1)/(m − 1))
                         V_o, V_c = sample variances (m − 1, mean subtracted) of o and c; V_rs = the RS mean;
                         m = valid sessions in the window. Overnight + intraday: the only range estimator comparable
                         with close-to-close (c-to-c return = o + c exactly).
                         It assumes o and c independent: a gap that reverses in the session (o and c of opposite
                         sign) lifts YZ above close-to-close, whose variance includes the negative covariance.
Parkinson / GK / RS ignore the overnight gap (and GK / Parkinson assume zero drift), so on stocks they measure
open-to-close variance and sit BELOW close-to-close by roughly the overnight share; all range estimators are biased
down by discrete sampling of the true high/low (few trades, tick size, zero-range sessions of illiquid names).
Adjustment: a bar's O/H/L are multiplied by the same factor as its close (adj_close / close, as lean/feed.py does), so
every intrabar ratio (H/L, H/O, L/O, C/O) is unchanged by dividends and splits and only the overnight ratio O/C₋₁ uses
the adjustment — consistently with the adjusted close-to-close return. On a mixed basis (B3 COTAHIST raw + brapi in
current shares) an unadjusted split shows up as a huge overnight/close-to-close move: |ln return| > 0.25 is listed in
large_moves (it inflates CC and YZ; Parkinson/GK/RS are intrabar and unaffected).
Bar hygiene: O/H/L/C missing or ≤ 0 → session skipped; H below max(O, C) or L above min(O, C) → clipped to them
(counted as "repaired"). A window needs ≥ 80 % valid sessions. Series without real ranges (macro series, custom
indices: O = H = L = C on most bars) leave the range estimators unavailable.

Hodges–Tompkins (2002) (?ht=1, close-to-close only, the case the factor was derived for): overlapping windows make the
cone's statistics biased; each window's row (quantiles, mean, today) is multiplied by √m,
m = 1 / (1 − h/n + (h² − 1)/(3n²)), h = the window and n = the number of overlapping windows actually in that cone's
sample (T − h + 1 for T returns) — not the length of the whole price series, and never applied to a single rolling
value with a global n. Percentiles are unchanged (every value of the row is scaled alike). Unreliable when n < 2h.

Results are cached in memory per (ticker, years), keyed by the last bar date, the number of bars and the last close,
so the cones are recomputed once per new close.
"""

import math
from datetime import date, timedelta

import threading

from . import store
from .garch import quantile
from .net import now_iso

WINDOWS = (10, 21, 42, 63, 126, 252)
QS = (("min", 0.0), ("p10", 0.10), ("p25", 0.25), ("p50", 0.50), ("p75", 0.75), ("p90", 0.90), ("max", 1.0))
CACHE_VERSION = 2
ESTIMATORS = ("cc", "parkinson", "gk", "rs", "yz")
RANGE_EST = ESTIMATORS[1:]
LN2 = math.log(2.0)
YZ_ALPHA = 1.34          # Yang & Zhang (2000): k = (α − 1) / (α + (m + 1)/(m − 1)), α = 1.34 minimises the variance
MIN_VALID_SHARE = 0.80   # a window needs this share of valid OHLC sessions
LARGE_MOVE = 0.25        # |ln return| above this is listed (unadjusted split? genuine gap?)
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


def _cone_rows(rdates: list[str], rv_by_n: dict, windows) -> tuple[list[dict], dict]:
    """Cone rows and the (most recent) rolling series from {window: rolling vol list aligned with rdates}."""
    rows, series = [], {}
    for n in windows:
        rv = rv_by_n[n]
        idx = [i for i, x in enumerate(rv) if x is not None]
        xs = [rv[i] for i in idx]
        if len(xs) < 2:
            rows.append({"window": n, "n": len(xs), "available": False})
            continue
        srt = sorted(xs)
        now = xs[-1]
        row = {"window": n, "n": len(xs), "available": True, "now": now,
               "percentile": sum(1 for x in xs if x <= now) / len(xs) * 100,
               "mean": sum(xs) / len(xs), "since": rdates[idx[0]], "now_date": rdates[idx[-1]]}
        for k, q in QS:
            row[k] = quantile(srt, q)
        rows.append(row)
        series[str(n)] = [round(x, 3) if x is not None else None for x in rv[-SERIES_POINTS:]]
    return rows, series


def cone(dates: list[str], closes: list[float], ann: int = 252, windows=WINDOWS) -> dict:
    """The close-to-close cone from ascending dates/positive closes (pure)."""
    if len(closes) - 1 < MIN_RETURNS:
        raise ValueError(f"histórico curto: {max(len(closes) - 1, 0)} retornos (mínimo {MIN_RETURNS}) / short history: {max(len(closes) - 1, 0)} returns (minimum {MIN_RETURNS})")
    rets = log_returns(closes)
    rdates = dates[1:]
    rows, series = _cone_rows(rdates, {n: rolling_vol(rets, n, ann) for n in windows}, windows)
    return {"windows": rows, "dates": rdates[-SERIES_POINTS:], "series": series, "n_returns": len(rets),
            "first": dates[0], "as_of": dates[-1], "per_year": ann}


# ---------------------------------------------------------------- range-based estimators (pure)

def ohlc_terms(bars: list[tuple]) -> dict:
    """Per-session terms from ascending adjusted bars (date, open, high, low, close), aligned with the returns
    (session i ≥ 1 against the close of i − 1). Returns {valid, o, c, hl2, rs, counts…, has_range}."""
    valid, o_, c_, hl2, rs = [], [], [], [], []
    repaired = invalid = zero = ranged = 0
    for prev, bar in zip(bars, bars[1:]):
        pc = prev[4]
        _, o, h, l, c = bar
        if not all(x is not None and x > 0 for x in (o, h, l, c, pc)):
            invalid += 1
            valid.append(False)
            for arr in (o_, c_, hl2, rs):
                arr.append(0.0)
            continue
        hi, lo = max(h, o, c), min(l, o, c)
        if hi > h * (1 + 1e-9) or lo < l * (1 - 1e-9):
            repaired += 1
        u, d, cc = math.log(hi / o), math.log(lo / o), math.log(c / o)
        hl = math.log(hi / lo)
        if hl <= 0:
            zero += 1
        else:
            ranged += 1
        valid.append(True)
        o_.append(math.log(o / pc))
        c_.append(cc)
        hl2.append(hl * hl)
        rs.append(u * (u - cc) + d * (d - cc))
    n_valid = sum(valid)
    return {"valid": valid, "o": o_, "c": c_, "hl2": hl2, "rs": rs, "repaired": repaired, "invalid": invalid,
            "zero_range": zero, "n_valid": n_valid,
            # a real intraday range on most sessions; flat O = H = L = C bars (macro series, custom indices) do not count
            "has_range": n_valid >= 2 and ranged >= 0.5 * n_valid}


def _var_from_sums(est: str, m: int, s: dict) -> float | None:
    """Daily variance of one estimator from window sums s (keys hl2, gk, rs, o, o2, c, c2) over m valid sessions."""
    if est == "parkinson":
        return s["hl2"] / m / (4 * LN2)
    if est == "gk":
        return s["gk"] / m
    if est == "rs":
        return s["rs"] / m
    if est == "yz":
        if m < 3:
            return None
        vo = (s["o2"] - s["o"] * s["o"] / m) / (m - 1)
        vc = (s["c2"] - s["c"] * s["c"] / m) / (m - 1)
        k = yz_k(m)
        return max(vo, 0.0) + k * max(vc, 0.0) + (1 - k) * s["rs"] / m
    raise ValueError(est)


def yz_k(m: int) -> float:
    """Yang–Zhang weight of the open-to-close variance for m sessions."""
    return (YZ_ALPHA - 1) / (YZ_ALPHA + (m + 1) / (m - 1))


def _components(terms: dict) -> dict:
    gk = [0.5 * h - (2 * LN2 - 1) * c * c for h, c in zip(terms["hl2"], terms["c"])]
    return {"hl2": terms["hl2"], "gk": gk, "rs": terms["rs"], "o": terms["o"], "o2": [x * x for x in terms["o"]],
            "c": terms["c"], "c2": [x * x for x in terms["c"]], "_n": [1.0 if ok else 0.0 for ok in terms["valid"]]}


def _prefix(xs: list[float]) -> list[float]:
    p, s = [0.0], 0.0
    for x in xs:
        s += x
        p.append(s)
    return p


def range_vol(terms: dict, est: str, ann: int = 252) -> float | None:
    """One estimate over every valid session of the sample (annualised %)."""
    comp = _components(terms)
    m = int(sum(comp["_n"]))
    if m < 1:
        return None
    var = _var_from_sums(est, m, {k: math.fsum(xs) for k, xs in comp.items() if k != "_n"})  # invalid terms are 0
    return None if var is None else math.sqrt(max(var, 0.0) * ann) * 100


def rolling_range(terms: dict, est: str, n: int, ann: int = 252, comp: dict | None = None,
                  pre: dict | None = None) -> list[float | None]:
    """Rolling estimator over n sessions after each return (annualised %), None until the window holds ≥ 80 % valid
    sessions. Prefix sums: O(len) per window."""
    comp = comp or _components(terms)
    pre = pre or {k: _prefix(xs) for k, xs in comp.items()}
    need = max(2, math.ceil(MIN_VALID_SHARE * n))
    out: list[float | None] = []
    for i in range(len(terms["valid"])):
        if i < n - 1:
            out.append(None)
            continue
        lo, hi = i - n + 1, i + 1
        m = int(round(pre["_n"][hi] - pre["_n"][lo]))
        if m < need:
            out.append(None)
            continue
        var = _var_from_sums(est, m, {k: p[hi] - p[lo] for k, p in pre.items() if k != "_n"})
        out.append(None if var is None else math.sqrt(max(var, 0.0) * ann) * 100)
    return out


def ht_factor(h: int, n: int) -> float | None:
    """Hodges–Tompkins (2002) vol multiplier √m, m = 1/(1 − h/n + (h² − 1)/(3n²)); n = overlapping windows in the
    sample (T − h + 1), h = window length. None when the window is longer than that count (the expansion in h/n
    no longer holds: the factor would come back near 1 again) or the denominator is not positive."""
    if h < 1 or n < h:
        return None
    den = 1 - h / n + (h * h - 1) / (3 * n * n)
    return 1 / math.sqrt(den) if den > 0 else None


def apply_ht(row: dict) -> dict:
    """The cone row scaled by the Hodges–Tompkins factor of its own window and sample (percentile unchanged)."""
    if not row.get("available"):
        return row
    f = ht_factor(row["window"], row["n"])
    if f is None:
        return row | {"ht": None, "ht_reliable": False}
    keys = ["now", "mean"] + [k for k, _ in QS]
    return row | {k: row[k] * f for k in keys} | {"ht": f, "ht_reliable": row["n"] >= 2 * row["window"]}


def large_moves(rdates: list[str], rets: list[float]) -> list[dict]:
    return [{"date": d, "ret": r} for d, r in zip(rdates, rets) if abs(r) > LARGE_MOVE][-20:]


def cones_all(bars: list[tuple], ann: int = 252, windows=WINDOWS) -> dict:
    """Every estimator's cone from ascending adjusted bars (date, open, high, low, close); pure. The close-to-close part
    equals cone() on the closes."""
    dates = [b[0] for b in bars]
    closes = [b[4] for b in bars]
    base = cone(dates, closes, ann, windows)
    rets = log_returns(closes)
    rdates = dates[1:]
    terms = ohlc_terms(bars)
    mu = math.fsum(rets) / len(rets)
    est = {"cc": {"available": True, "windows": base["windows"], "series": base["series"],
                  "full": math.sqrt(math.fsum((r - mu) ** 2 for r in rets) / (len(rets) - 1) * ann) * 100}}
    if terms["has_range"]:
        comp = _components(terms)
        pre = {k: _prefix(xs) for k, xs in comp.items()}
        for e in RANGE_EST:
            rows, series = _cone_rows(rdates, {n: rolling_range(terms, e, n, ann, comp, pre) for n in windows}, windows)
            est[e] = {"available": any(r["available"] for r in rows), "windows": rows, "series": series,
                      "full": range_vol(terms, e, ann)}
    else:
        for e in RANGE_EST:
            est[e] = {"available": False, "windows": [], "series": {}, "full": None}
    return base | {"estimators": est, "large_moves": large_moves(rdates, rets),
                   "ohlc": {"sessions": len(terms["valid"]), "valid": terms["n_valid"], "invalid": terms["invalid"],
                            "repaired": terms["repaired"], "zero_range": terms["zero_range"],
                            "has_range": terms["has_range"]}}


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
        raise ValueError("years entre 1 e 20 / years between 1 and 20")
    return int(y)


def ohlc_bars(ticker: str) -> tuple[list[tuple], str]:
    """Ascending adjusted bars (date, open, high, low, close) of the CHART path. O/H/L take the bar's own adjustment
    factor adj_close / close (intrabar ratios unchanged, overnight ratio consistent with the adjusted closes)."""
    t = ticker.upper()
    if t.startswith("^"):   # brapi index: stats_api.closes refreshes price_bar; indices have no proceeds
        from .stats_api import closes
        _, src = closes(t)
        rows = store.rows("SELECT date, open, high, low, close FROM price_bar WHERE ticker=? ORDER BY date", (t,))
        by = {r["date"]: (r["date"], r["open"], r["high"], r["low"], r["close"]) for r in rows if r["close"]}
        return [by[d] for d in sorted(by)], src
    from .app import h_prices  # lazy: app imports this module
    d = h_prices({}, t)
    out = []
    for b in d["bars"]:
        c = b.get("close")
        if not c or c <= 0:
            continue
        a = b.get("adj_close") or c
        f = a / c

        def sc(x, f=f):
            return x * f if x is not None and x > 0 else None
        out.append((b["date"], sc(b.get("open")), sc(b.get("high")), sc(b.get("low")), a))
    return out, " + ".join(d["sources"])


_cache: dict[tuple, tuple[str, dict]] = {}
_lock = threading.Lock()


def vcon_for(ticker: str, years: int = 5, closes_fn=None, bars_fn=None) -> dict:
    """Every estimator's cone for the security (cached per new close). closes_fn (tests, closes only) leaves the range
    estimators unavailable; bars_fn returns (bars, source) like ohlc_bars."""
    t = ticker.upper()
    if closes_fn is not None and bars_fn is None:
        cl, src = closes_fn(t)
        bars = [(d, None, None, None, cl[d]) for d in sorted(cl) if cl[d] and cl[d] > 0]
    else:
        bars, src = (bars_fn or ohlc_bars)(t)
        bars = [b for b in bars if b[4] and b[4] > 0]
    if not bars:
        raise LookupError("sem preços / no prices")
    since = (date.fromisoformat(bars[-1][0]) - timedelta(days=round(365.25 * years))).isoformat()
    bars = [b for b in bars if b[0] >= since]
    key = (CACHE_VERSION, t, years)
    sig = f"{bars[-1][0]}|{len(bars)}|{bars[-1][4]:.8g}|{bars[-1][2]}|{bars[-1][3]}"
    with _lock:
        hit = _cache.get(key)
    if hit and hit[0] == sig:
        return hit[1] | {"cached": True}
    data = cones_all(bars, per_year(t)) | {"ticker": t, "years": years, "source": src, "computed_at": now_iso()}
    with _lock:
        if len(_cache) > 24:
            _cache.clear()
        _cache[key] = (sig, data)
    return data | {"cached": False}


EST_LABEL = {"cc": ("Fechamento a fechamento", "Close-to-close"), "parkinson": ("Parkinson", "Parkinson"),
             "gk": ("Garman–Klass", "Garman–Klass"), "rs": ("Rogers–Satchell", "Rogers–Satchell"),
             "yz": ("Yang–Zhang", "Yang–Zhang")}
EST_METHOD = {
    "cc": ("desvio-padrão amostral dos log-retornos diários na janela",
           "sample stdev of daily log returns in the window"),
    "parkinson": ("Parkinson: média de ln(H/L)² ÷ 4 ln 2 — só a amplitude do pregão (sem o gap de abertura, supõe drift zero)",
                  "Parkinson: mean of ln(H/L)² ÷ 4 ln 2 — the session's range only (no opening gap, assumes zero drift)"),
    "gk": ("Garman–Klass: média de ½ ln(H/L)² − (2 ln 2 − 1) ln(C/O)² — só o pregão (sem o gap de abertura, supõe drift zero)",
           "Garman–Klass: mean of ½ ln(H/L)² − (2 ln 2 − 1) ln(C/O)² — the session only (no opening gap, assumes zero drift)"),
    "rs": ("Rogers–Satchell: média de ln(H/O)·ln(H/C) + ln(L/O)·ln(L/C) — só o pregão, robusto a drift",
           "Rogers–Satchell: mean of ln(H/O)·ln(H/C) + ln(L/O)·ln(L/C) — the session only, drift-robust"),
    "yz": ("Yang–Zhang: variância do gap (O/C₋₁) + k × variância de abertura→fechamento + (1 − k) × Rogers–Satchell, "
           "médias subtraídas, k = 0,34 / (1,34 + (m+1)/(m−1)) — inclui o gap noturno",
           "Yang–Zhang: overnight (O/C₋₁) variance + k × open-to-close variance + (1 − k) × Rogers–Satchell, means "
           "subtracted, k = 0.34 / (1.34 + (m+1)/(m−1)) — includes the overnight gap"),
}


def _pick(q, key, allowed, default):
    v = (q.get(key) or default).lower()
    if v not in allowed:
        raise ValueError(f"{key} ∈ {list(allowed)}")
    return v


def h_vcon(q, ticker):
    years = _years(q)
    est = _pick(q, "est", ESTIMATORS, "cc")
    ht = (q.get("ht") or "") in ("1", "true", "yes")
    rv = int(q["rv"]) if (q.get("rv") or "").isdigit() and int(q["rv"]) in WINDOWS else 21
    out = vcon_for(ticker, years)
    ests = out.pop("estimators")
    notes = []
    used = est
    if not ests[est]["available"]:
        used = "cc"
        notes.append({"pt": f"{EST_LABEL[est][0]} indisponível: sem máxima/mínima/abertura confiáveis nesta série — "
                            "mostrando fechamento a fechamento.",
                      "en": f"{EST_LABEL[est][1]} unavailable: no reliable high/low/open in this series — showing "
                            "close-to-close."})
    if ht and used != "cc":
        notes.append({"pt": "Hodges–Tompkins só se aplica ao fechamento a fechamento (o caso em que foi derivado).",
                      "en": "Hodges–Tompkins applies to close-to-close only (the case it was derived for)."})
    use_ht = ht and used == "cc"
    rows = [apply_ht(r) for r in ests[used]["windows"]] if use_ht else ests[used]["windows"]
    compare = []
    for e in ESTIMATORS:
        x = ests[e]
        compare.append({"est": e, "label": EST_LABEL[e][0], "label_en": EST_LABEL[e][1], "available": x["available"],
                        "full": x["full"], "overnight": e in ("cc", "yz"),
                        "windows": {str(r["window"]): {k: r.get(k) for k in ("now", "p50", "mean", "percentile")}
                                    for r in x["windows"] if r.get("available")}})
    errors = []
    try:
        iv, iv_notes = implied_points(ticker)
    except Exception as e:  # noqa: BLE001 — the implied point is optional context
        iv, iv_notes = [], []
        errors.append(f"IV: {e}")
    pm, em = EST_METHOD[used]
    ann = out["per_year"]
    return {**out, "windows": rows, "series": ests[used]["series"], "est": used, "est_requested": est, "ht": use_ht,
            "compare": compare, "compare_window": rv,
            "compare_series": {e: ests[e]["series"].get(str(rv)) for e in ESTIMATORS if ests[e]["available"]},
            "notes": notes, "implied": iv, "implied_notes": iv_notes, "errors": errors,
            "method": {"pt": f"Vol realizada = {pm} × √{ann}; janelas sobrepostas (valores consecutivos compartilham "
                             "n−1 sessões)." + (" Hodges–Tompkins: cada linha × √m, m = 1/(1 − h/n + (h²−1)/(3n²)), "
                                                "n = janelas sobrepostas da amostra." if use_ht else ""),
                       "en": f"Realised vol = {em} × √{ann}; overlapping windows (consecutive values share n−1 "
                             "sessions)." + (" Hodges–Tompkins: each row × √m, m = 1/(1 − h/n + (h²−1)/(3n²)), "
                                             "n = overlapping windows in the sample." if use_ht else "")}}


ROUTES_GET = [(r"^/api/vcon/([A-Za-z0-9._^=\-]+)$", h_vcon)]
