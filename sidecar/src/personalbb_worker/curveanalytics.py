"""CURVE BR analytics (Regime / Risco / PU / Modelo tabs) on the B3 DI1 pré curve.

Curve history at fixed vertices
  Every stored DI1 daily bar (brapi_fut_bar: term-structure sessions + contract histories, ~1 year per contract
  from brapi) is grouped by session. On each session the rate at the vertices 63, 126, 252, 504, 756, 1260 and
  2520 DU (3M … 10A) is the flat-forward interpolation (futures.interp_flat_forward, DU/252) of that session's
  settlement rates (settlementRate; the close only when B3 published no settlement, as on the FUT board), with DU
  counted from the session to the rule expiry (futures.expiry_for, verified for DI1). A vertex is filled only when
  two contracts of that session bracket it (DU ≤ V ≤ DU) no further apart than max(66, 0,35·V) DU — no extrapolation
  and no interpolation across a hole left by contracts the app never stored. Nothing is invented: sessions the app
  has not seen stay out. `?refresh=1` backfills a bounded number (BACKFILL) of contract histories per call, chosen
  to bracket the vertices on sessions of the last year (listed contracts + monthly ones that expired within it).

Regime
  level = mean(1A, 2A, 5A); slope = 5A − 1A (bp); slope10 = 10A − 1A (bp); curvature (belly) = 2·2A − 1A − 5A (bp).
  Curve label by slope: ≥ +25 bp "Inclinada", ≤ −25 bp "Invertida", otherwise "Flat"; shape by curvature: ≤ −25 bp
  "em vale" (belly below the wings), ≥ +25 bp "em corcova" (belly above), otherwise none. Percentiles = share of the
  stored history at or below today's value.
  Moves (1D vs the B3 session right before, 1S vs five sessions back or the latest stored on/before it):
  Δs = Δslope, Δm = (Δ1A + Δ5A)/2, threshold θ = 2 bp (1D) / 5 bp (1S).
    |Δs| < θ and |Δm| < θ  → stable;  |Δs| < θ → parallel shift up / down;
    Δ1A and Δ5A of opposite signs, both ≥ θ/2 in size → twist (steepening / flattening);
    else Δs > 0 → bear steepening (Δm > 0) / bull steepening (Δm < 0); Δs < 0 → bear / bull flattening.
    Belly: |Δcurvature| ≥ θ → belly up (2A rises vs the wings) / belly down.

Risco: DV01 per contract = PU·(DU/252)/(1+i)·0,0001 (R$ per contract per bp, futures.dv01); key-rate vertices with
  the DV01 of R$ 1 mi of present value at each one and, per contract, the linear split of its DV01 between the two
  key vertices around its DU (all on the first / last vertex outside them) — the UI scales positions.
PU: per contract DU, rate, PU = 100 000/(1+i)^(DU/252), B3 settlement PU, ΔPU vs the session right before (only when
  that settlement is stored), split into carry (old rate, today's DU) and rate effect.
Modelo: Nelson–Siegel y(t) = β0 + β1·(1−e^(−t/τ))/(t/τ) + β2·((1−e^(−t/τ))/(t/τ) − e^(−t/τ)), t in years (DU/252),
  fitted to today's contract rates (DU ≥ FIT_MIN_DU) by ordinary least squares for each τ on a log grid from 0.1 years to min(15, half the
  longest maturity) (then a finer grid around the best, clamped to that range: past it the loadings are nearly collinear
  and flat curves get absurd offsetting betas); residual = market − model in bp (> +3 bp: rate above the model, "barato" in PU; < −3 bp: "caro").
"""

import bisect
import hashlib
import json
import math
import time
from datetime import date, timedelta

from . import config, curves, futures, store
from .calendar_br import is_business_day
from .net import SourceError
from .sources import brapi_futures

VERTICES = [(63, "3M"), (126, "6M"), (252, "1A"), (504, "2A"), (756, "3A"), (1260, "5A"), (2520, "10A")]
BACKFILL = 30            # contract histories fetched per ?refresh=1 call (~0.25 s each on brapi Pro)
REGIME_BP = 25           # slope / curvature thresholds of the curve label
MOVE_BP = {"1D": 2.0, "1S": 5.0}
RICH_CHEAP_BP = 3.0
FIT_MIN_DU = 21           # contracts closer to expiry than this stay out of the Nelson–Siegel fit (residual still shown)
CACHE_KEY = "curveanalytics:di1:history"
CACHE_VERSION = 1


def max_gap(v: int) -> float:
    return max(66.0, 0.35 * v)


# ------------------------------------------------------------------ DU index (fast business-day counts)

class DuIndex:
    """Cumulative business-day counts so DU(a, b) is two lookups (calendar_br.business_days loops day by day)."""

    def __init__(self, start: date, end: date):
        self.start = start
        self.cum = [0]
        d, n = start, 0
        while d <= end:
            n += is_business_day(d)
            self.cum.append(n)
            d += timedelta(days=1)

    def du(self, a: date, b: date) -> int:
        """Business days in [a, b) — same convention as futures.du."""
        if b <= a:
            return 0
        return self.cum[(b - self.start).days] - self.cum[(a - self.start).days]


# ------------------------------------------------------------------ pure maths

def bar_rate(bar: dict) -> float | None:
    r = bar.get("settle_rate")
    return r if r is not None else bar.get("close")


def vertex_rates(points: list[tuple[int, float]]) -> list[float | None]:
    """Rates (fractions) at VERTICES from one session's (DU, rate) contracts; None when not bracketed."""
    pts = sorted({du: r for du, r in points if du > 0 and r is not None}.items())
    dus = [p[0] for p in pts]
    out = []
    for v, _ in VERTICES:
        i = bisect.bisect_left(dus, v)
        if i < len(dus) and dus[i] == v:
            out.append(pts[i][1])
            continue
        if i == 0 or i == len(dus) or dus[i] - dus[i - 1] > max_gap(v):
            out.append(None)
            continue
        out.append(futures.interp_flat_forward(pts[i - 1:i + 1], v))
    return out


def factors(rates: list[float | None]) -> dict:
    """Level (%), slope / slope10 / curvature (bp) from vertex rates in % (VERTICES order)."""
    by = {lbl: rates[i] for i, (_, lbl) in enumerate(VERTICES)}
    y1, y2, y5, y10 = by["1A"], by["2A"], by["5A"], by["10A"]
    ok = y1 is not None and y2 is not None and y5 is not None
    return {"level": (y1 + y2 + y5) / 3 if ok else None,
            "slope": (y5 - y1) * 100 if y1 is not None and y5 is not None else None,
            "slope10": (y10 - y1) * 100 if y1 is not None and y10 is not None else None,
            "curvature": (2 * y2 - y1 - y5) * 100 if ok else None}


def percentile(values: list[float], x: float | None) -> float | None:
    vals = [v for v in values if v is not None]
    if x is None or not vals:
        return None
    return 100.0 * sum(1 for v in vals if v <= x) / len(vals)


def curve_label(slope: float | None, curvature: float | None) -> dict | None:
    if slope is None:
        return None
    if slope >= REGIME_BP:
        code, pt, en = "steep", "Inclinada", "Upward sloping"
    elif slope <= -REGIME_BP:
        code, pt, en = "inverted", "Invertida", "Inverted"
    else:
        code, pt, en = "flat", "Flat", "Flat"
    shape = None
    if curvature is not None and curvature <= -REGIME_BP:
        shape = {"code": "valley", "pt": "em vale", "en": "belly below the wings"}
    elif curvature is not None and curvature >= REGIME_BP:
        shape = {"code": "hump", "pt": "em corcova", "en": "humped belly"}
    return {"code": code, "pt": pt, "en": en, "shape": shape}


MOVE_TEXT = {
    "stable": ("Estável", "Stable"),
    "parallel_up": ("Paralelo para cima", "Parallel shift up"),
    "parallel_down": ("Paralelo para baixo", "Parallel shift down"),
    "twist_steepening": ("Inclinação com torção", "Twist steepening"),
    "twist_flattening": ("Achatamento com torção", "Twist flattening"),
    "bear_steepening": ("Bear steepening (inclinação, alta de taxas)", "Bear steepening"),
    "bull_steepening": ("Bull steepening (inclinação, queda de taxas)", "Bull steepening"),
    "bear_flattening": ("Bear flattening (achatamento, alta de taxas)", "Bear flattening"),
    "bull_flattening": ("Bull flattening (achatamento, queda de taxas)", "Bull flattening"),
    "belly_up": ("barriga sobe", "belly up"),
    "belly_down": ("barriga desce", "belly down"),
}


def classify_move(d1: float, d5: float, dcurv: float | None, thr: float) -> dict:
    """Move label from Δ1A, Δ5A and Δcurvature in bp (rules in the module docstring)."""
    ds, dm = d5 - d1, (d1 + d5) / 2
    if abs(ds) < thr:
        code = "stable" if abs(dm) < thr else ("parallel_up" if dm > 0 else "parallel_down")
    elif d1 * d5 < 0 and min(abs(d1), abs(d5)) >= thr / 2:
        code = "twist_steepening" if ds > 0 else "twist_flattening"
    elif ds > 0:
        code = "bear_steepening" if dm > 0 else "bull_steepening"
    else:
        code = "bear_flattening" if dm > 0 else "bull_flattening"
    belly = None
    if dcurv is not None and abs(dcurv) >= thr:
        belly = "belly_up" if dcurv > 0 else "belly_down"
    out = {"code": code, "pt": MOVE_TEXT[code][0], "en": MOVE_TEXT[code][1], "d_slope": ds, "d_mid": dm, "threshold": thr}
    if belly:
        out["belly"] = {"code": belly, "pt": MOVE_TEXT[belly][0], "en": MOVE_TEXT[belly][1]}
    return out


def move_rule(thr: float) -> dict:
    return {"pt": f"Δinclinação = Δ5A − Δ1A; Δmédia = (Δ1A + Δ5A)/2; limiar {thr:g} bp. |Δinclinação| < limiar: paralelo (ou "
                  f"estável se |Δmédia| < limiar). 1A e 5A em sentidos opostos (ambos ≥ {thr / 2:g} bp): torção. Senão: "
                  "inclinação (Δinclinação > 0) ou achatamento, bear se Δmédia > 0 (taxas sobem), bull se < 0. Barriga: "
                  f"|Δ(2·2A − 1A − 5A)| ≥ {thr:g} bp.",
            "en": f"Δslope = Δ5Y − Δ1Y; Δmid = (Δ1Y + Δ5Y)/2; threshold {thr:g} bp. |Δslope| < threshold: parallel (or "
                  f"stable if |Δmid| < threshold). 1Y and 5Y moving in opposite directions (both ≥ {thr / 2:g} bp): twist. "
                  "Otherwise steepening (Δslope > 0) or flattening, bear if Δmid > 0 (rates up), bull if < 0. Belly: "
                  f"|Δ(2·2Y − 1Y − 5Y)| ≥ {thr:g} bp."}


def _solve(a: list[list[float]], b: list[float]) -> list[float] | None:
    """Gaussian elimination with partial pivoting (small dense systems)."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(m[r][c]))
        if abs(m[p][c]) < 1e-12:
            return None
        m[c], m[p] = m[p], m[c]
        for r in range(c + 1, n):
            f = m[r][c] / m[c][c]
            for k in range(c, n + 1):
                m[r][k] -= f * m[c][k]
    x = [0.0] * n
    for r in range(n - 1, -1, -1):
        x[r] = (m[r][n] - sum(m[r][k] * x[k] for k in range(r + 1, n))) / m[r][r]
    return x


def ns_loadings(t: float, tau: float) -> tuple[float, float, float]:
    x = t / tau
    e = math.exp(-x)
    f1 = (1 - e) / x if x > 1e-9 else 1.0 - x / 2
    return 1.0, f1, f1 - e


def ns_value(t: float, beta: list[float], tau: float) -> float:
    l0, l1, l2 = ns_loadings(t, tau)
    return beta[0] * l0 + beta[1] * l1 + beta[2] * l2


def _ns_ols(pts: list[tuple[float, float]], tau: float) -> tuple[float, list[float]] | None:
    xtx = [[0.0] * 3 for _ in range(3)]
    xty = [0.0] * 3
    rows = [ns_loadings(t, tau) for t, _ in pts]
    for row, (_, y) in zip(rows, pts):
        for i in range(3):
            xty[i] += row[i] * y
            for j in range(3):
                xtx[i][j] += row[i] * row[j]
    beta = _solve(xtx, xty)
    if beta is None:
        return None
    sse = sum((y - sum(b * l for b, l in zip(beta, row))) ** 2 for row, (_, y) in zip(rows, pts))
    return sse, beta


def ns_fit(pts: list[tuple[float, float]], tau_min: float = 0.1, tau_max: float = 15.0, n: int = 120) -> dict | None:
    """Nelson–Siegel by OLS per τ over a log grid (then a finer grid around the best). pts: (years, rate %).
    τ is capped at half the longest observed maturity (beyond it the three loadings are nearly collinear and OLS returns
    huge offsetting betas on flat/near-linear curves) and the refinement never leaves [tau_min, tau_max]."""
    pts = [(t, y) for t, y in pts if t > 0 and y is not None]
    if len(pts) < 4:
        return None
    tau_max = max(min(tau_max, 0.5 * max(t for t, _ in pts)), tau_min * 1.01)
    step = math.log(tau_max / tau_min) / (n - 1)
    grid = [tau_min * math.exp(step * i) for i in range(n)]
    best = None
    for tau in grid:
        r = _ns_ols(pts, tau)
        if r and (best is None or r[0] < best[0]):
            best = (r[0], r[1], tau)
    if best is None:
        return None
    lo, hi = max(tau_min, best[2] * math.exp(-step)), min(tau_max, best[2] * math.exp(step))
    for i in range(41):
        tau = lo * (hi / lo) ** (i / 40)
        r = _ns_ols(pts, tau)
        if r and r[0] < best[0]:
            best = (r[0], r[1], tau)
    sse, beta, tau = best
    return {"beta": beta, "tau": tau, "lambda": 1 / tau, "rmse_bp": math.sqrt(sse / len(pts)) * 100, "n": len(pts)}


def key_weights(du: int) -> list[list]:
    """Linear split of a contract's DU between the key vertices around it: [[vertex index, weight], …]."""
    vs = [v for v, _ in VERTICES]
    if du <= vs[0]:
        return [[0, 1.0]]
    if du >= vs[-1]:
        return [[len(vs) - 1, 1.0]]
    i = bisect.bisect_left(vs, du)
    if vs[i] == du:
        return [[i, 1.0]]
    w = (du - vs[i - 1]) / (vs[i] - vs[i - 1])
    return [[i - 1, 1 - w], [i, w]]


def pv_dv01(rate: float, du: int, pv: float = 1e6) -> float:
    """R$ per bp of a zero-coupon position of present value `pv` at DU (rate as a fraction)."""
    return pv * (du / 252) / (1 + rate) * 1e-4


# ------------------------------------------------------------------ history

def _stored_di_bars() -> list[dict]:
    brapi_futures._db()  # creates the tables on a fresh database
    return store.rows("SELECT symbol, date, settle_rate, close FROM brapi_fut_bar WHERE symbol LIKE 'DI1%' ORDER BY date")


def _fixture_bars(contracts: list[dict]) -> list[dict]:
    out = []
    for c in contracts:
        for b in brapi_futures.history(c["symbol"])["bars"]:
            out.append({"symbol": c["symbol"], "date": b["date"], "settle_rate": b.get("settle_rate"), "close": b.get("close")})
    return out


def build_history(bars: list[dict]) -> list[dict]:
    """[{date, rates: [% per vertex or None], n}] ascending, one row per session with at least one vertex."""
    expiries, by_day = {}, {}
    for b in bars:
        r = bar_rate(b)
        if r is None or not b.get("date"):
            continue
        sym = b["symbol"]
        if sym not in expiries:
            try:
                expiries[sym] = futures.expiry_for(sym)
            except ValueError:
                expiries[sym] = None
        if expiries[sym] is None:
            continue
        by_day.setdefault(b["date"], []).append((sym, r))
    if not by_day:
        return []
    days = sorted(by_day)
    idx = DuIndex(date.fromisoformat(days[0]), max(e for e in expiries.values() if e) + timedelta(days=1))
    out = []
    for d in days:
        on = date.fromisoformat(d)
        pts = [(idx.du(on, expiries[s]), r) for s, r in by_day[d] if expiries[s] > on]
        rates = vertex_rates(pts)
        if any(x is not None for x in rates):
            out.append({"date": d, "rates": [x * 100 if x is not None else None for x in rates], "n": len(pts)})
    return out


def history(bars: list[dict], use_cache: bool = True) -> list[dict]:
    """build_history cached in the kv table, keyed by a hash of the bar values (catches bars replaced in place:
    an intraday close later overwritten by the settlement, or a backfill rewriting an older session)."""
    h = hashlib.sha1(json.dumps([(b["symbol"], b["date"], b.get("settle_rate"), b.get("close")) for b in bars])
                     .encode()).hexdigest()
    sig = f"{CACHE_VERSION}:{len(bars)}:{h}"
    if use_cache:
        hit = store.kv_get(CACHE_KEY)
        if hit:
            c = json.loads(hit)
            if c.get("sig") == sig:
                return c["rows"]
    rows = build_history(bars)
    if use_cache:
        store.kv_set(CACHE_KEY, json.dumps({"sig": sig, "rows": rows}))
    return rows


# ------------------------------------------------------------------ backfill

def _expired_monthly(today: date, days: int = 380) -> list[str]:
    out, d = [], today - timedelta(days=days)
    y, m = d.year, d.month
    while date(y, m, 1) <= today:
        s = futures.symbol("DI1", y, m)
        e = futures.expiry_for(s)
        if today - timedelta(days=days) < e <= today:
            out.append(s)
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def backfill_plan(listed: list[str], today: date, sample_every: int = 5) -> list[str]:
    """Contracts whose histories bracket the vertices on sessions of the last year, most useful first."""
    cands = {}
    for s in dict.fromkeys(listed + _expired_monthly(today)):
        try:
            e = futures.expiry_for(s)
        except ValueError:
            continue
        if e:
            cands[s] = e
    if not cands:
        return []
    start = today - timedelta(days=365)
    idx = DuIndex(start, max(cands.values()) + timedelta(days=1))
    sessions, d, k = [], today, 0
    while d >= start:
        if futures.is_trading_day(d):
            if k % sample_every == 0:
                sessions.append(d)
            k += 1
        d -= timedelta(days=1)
    score = {}
    for s_day in sessions:
        alive = sorted((idx.du(s_day, e), s) for s, e in cands.items() if e > s_day)
        dus = [a[0] for a in alive]
        for v, _ in VERTICES:
            i = bisect.bisect_left(dus, v)
            for j in (i - 1, i):
                if 0 <= j < len(alive):
                    score[alive[j][1]] = score.get(alive[j][1], 0) + 1
    return sorted(score, key=lambda s: (-score[s], cands[s]))


FAIL_TTL_404 = 7 * 86400     # brapi has no history for the contract: skip it for a week
FAIL_TTL_ERR = 6 * 3600      # transient source error: retry after a few hours


def _fetched(sym: str) -> bool:
    return brapi_futures._snap_get(f"hist:{sym}") is not None


def _fail_key(sym: str) -> str:
    return f"curveanalytics:bf_fail:{sym}"


def _failed_recently(sym: str, now: float | None = None) -> bool:
    raw = store.kv_get(_fail_key(sym))
    if not raw:
        return False
    try:
        c = json.loads(raw)
        return (now if now is not None else time.time()) - float(c["t"]) < float(c["ttl"])
    except (ValueError, KeyError, TypeError):
        return False


def _todo(listed: list[str], today: date) -> list[str]:
    return [s for s in backfill_plan(listed, today) if not _fetched(s) and not _failed_recently(s)]


def backfill(listed: list[str], today: date, limit: int = BACKFILL) -> dict:
    """Fetch up to `limit` missing contract histories, most useful first. Failures are recorded (kv, with a TTL) and
    skipped by later calls, so a contract brapi cannot serve does not block the rest of the plan."""
    plan = _todo(listed, today)
    done, errors = [], []
    for s in plan[:limit]:
        try:
            brapi_futures.history(s)
            done.append(s)
        except (SourceError, LookupError) as e:
            ttl = FAIL_TTL_404 if isinstance(e, LookupError) else FAIL_TTL_ERR
            store.kv_set(_fail_key(s), json.dumps({"t": time.time(), "ttl": ttl}))
            errors.append(f"{s}: {e}")
    return {"fetched": done, "errors": errors, "remaining": max(0, len(plan) - limit)}


def pending_backfill(listed: list[str], today: date) -> int:
    return len(_todo(listed, today))


# ------------------------------------------------------------------ tabs

def _on_or_before(dates: list[str], day: str) -> int | None:
    i = bisect.bisect_right(dates, day)
    return i - 1 if i else None


def regime(hist: list[dict]) -> dict:
    rows = [{"date": h["date"], "rates": h["rates"], **factors(h["rates"])} for h in hist]
    if not rows:
        return {"now": None, "history": [], "moves": {}, "label": None}
    last = rows[-1]
    dates = [r["date"] for r in rows]
    ld = date.fromisoformat(last["date"])
    moves = {}
    for key, back in (("1D", 1), ("1S", 5)):
        target = futures.add_trading_days(ld, -back).isoformat()
        i = _on_or_before(dates[:-1], target)
        prev = rows[i] if i is not None else None
        if key == "1D" and prev and prev["date"] != target:
            prev = None  # a 1-day move needs the session right before
        thr = MOVE_BP[key]
        if not prev:
            moves[key] = {"vs": None, "rule": move_rule(thr), "target": target}
            continue
        d = [(a - b) * 100 if a is not None and b is not None else None for a, b in zip(last["rates"], prev["rates"])]
        by = {lbl: d[i] for i, (_, lbl) in enumerate(VERTICES)}
        dc = (last["curvature"] - prev["curvature"]) if last["curvature"] is not None and prev["curvature"] is not None else None
        m = {"vs": prev["date"], "target": target, "rule": move_rule(thr), "d": d,
             "d_level": (last["level"] - prev["level"]) * 100 if last["level"] is not None and prev["level"] is not None else None,
             "d_curvature": dc}
        if by["1A"] is not None and by["5A"] is not None:
            m["class"] = classify_move(by["1A"], by["5A"], dc, thr)
        moves[key] = m
    slopes = [r["slope"] for r in rows]
    now = {**last,
           "pct": {"slope": percentile(slopes, last["slope"]), "level": percentile([r["level"] for r in rows], last["level"]),
                   "curvature": percentile([r["curvature"] for r in rows], last["curvature"])},
           "range": {"from": rows[0]["date"], "to": last["date"], "n": len(rows)}}
    return {"now": now, "label": curve_label(last["slope"], last["curvature"]), "moves": moves,
            "history": [{k: r[k] for k in ("date", "level", "slope", "slope10", "curvature")} for r in rows],
            "rule": {"pt": f"Nível = média(1A, 2A, 5A); inclinação = 5A − 1A; barriga = 2·2A − 1A − 5A. Inclinada ≥ +{REGIME_BP} bp, "
                           f"Invertida ≤ −{REGIME_BP} bp, senão Flat; em vale se barriga ≤ −{REGIME_BP} bp, em corcova se ≥ +{REGIME_BP} bp. "
                           "Percentil = parcela do histórico guardado com valor menor ou igual ao de hoje.",
                     "en": f"Level = mean(1Y, 2Y, 5Y); slope = 5Y − 1Y; belly = 2·2Y − 1Y − 5Y. Upward sloping ≥ +{REGIME_BP} bp, "
                           f"inverted ≤ −{REGIME_BP} bp, else flat; valley if belly ≤ −{REGIME_BP} bp, humped if ≥ +{REGIME_BP} bp. "
                           "Percentile = share of the stored history at or below today's value."}}


def contracts_table(board: dict, di: list[dict], fixture: bool) -> list[dict]:
    """PU / Risco rows from the DI1 board (same rows and Δ rule as CURVE BR)."""
    raw = {r["symbol"]: r for r in board["rows"]}
    out = []
    for r in di:
        b = raw[r["symbol"]]
        rate = r["rate"] / 100
        pu = futures.pu_from_rate(rate, r["du"])
        row = {"symbol": r["symbol"], "expiry": r["expiry"], "du": r["du"], "years": r["du"] / 252, "rate": r["rate"],
               "pu": pu, "pu_b3": b.get("settle"), "dv01": futures.dv01(rate, r["du"]),
               "chg_bp": r.get("chg_bp"), "prev_date": r.get("chg_from"), "key_weights": key_weights(r["du"]),
               "d_pu": None, "carry": None, "rate_effect": None, "prev_pu": None}
        if r.get("chg_from") and not fixture:
            p = brapi_futures.previous_bar(r["symbol"], r["date"])
            pr = bar_rate(p) if p else None
            if p and p.get("date") == r["chg_from"] and pr is not None:
                pdu = futures.du(date.fromisoformat(p["date"]), date.fromisoformat(r["expiry"]))
                prev_pu = p["settle"] if p.get("settle") is not None else futures.pu_from_rate(pr, pdu)
                held = futures.pu_from_rate(pr, r["du"])
                row.update(prev_pu=prev_pu, d_pu=pu - prev_pu, carry=held - prev_pu, rate_effect=pu - held)
        out.append(row)
    return out


def key_rates(hist_last: dict | None) -> list[dict]:
    out = []
    for i, (v, lbl) in enumerate(VERTICES):
        r = hist_last["rates"][i] if hist_last else None
        out.append({"du": v, "label": lbl, "rate": r,
                    "pu": futures.pu_from_rate(r / 100, v) if r is not None else None,
                    "mod_duration": (v / 252) / (1 + r / 100) if r is not None else None,
                    "dv01_1mm": pv_dv01(r / 100, v) if r is not None else None})
    return out


def model(rows: list[dict]) -> dict | None:
    fit = ns_fit([(r["years"], r["rate"]) for r in rows if r["du"] >= FIT_MIN_DU])
    if not fit:
        return None
    beta, tau = fit["beta"], fit["tau"]
    pts = []
    for r in rows:
        m = ns_value(r["years"], beta, tau)
        res = (r["rate"] - m) * 100
        tag = "cheap" if res > RICH_CHEAP_BP else "rich" if res < -RICH_CHEAP_BP else "fair"
        pts.append({"symbol": r["symbol"], "du": r["du"], "years": r["years"], "rate": r["rate"], "model": m, "resid_bp": res, "tag": tag,
                    "in_fit": r["du"] >= FIT_MIN_DU})
    last_t = max(r["years"] for r in rows)
    grid = [{"years": t, "rate": ns_value(t, beta, tau)} for t in [0.05 * i for i in range(1, int(last_t / 0.05) + 1)] + [last_t]]
    return {**fit, "b0": beta[0], "b1": beta[1], "b2": beta[2], "short": beta[0] + beta[1], "points": pts, "grid": grid,
            "rule": {"pt": f"Nelson–Siegel por mínimos quadrados (τ em grade log de 0,1 ano até min(15, metade do vértice mais longo); contratos com menos de {FIT_MIN_DU} DU fora do ajuste). Resíduo = mercado − modelo; "
                           f"> +{RICH_CHEAP_BP:g} bp: taxa acima do modelo (barato em PU); < −{RICH_CHEAP_BP:g} bp: caro.",
                     "en": f"Nelson–Siegel by least squares (τ on a log grid from 0.1 years to min(15, half the longest maturity); contracts under {FIT_MIN_DU} DU left out of the fit). Residual = market − model; "
                           f"> +{RICH_CHEAP_BP:g} bp: rate above the model (cheap in PU); < −{RICH_CHEAP_BP:g} bp: rich."}}


# ------------------------------------------------------------------ route

def analytics(refresh: bool = False) -> dict:
    fixture = config.MODE == "fixtures"
    ts = brapi_futures.term_structure("DI1")
    listed = [c["symbol"] for c in ts["contracts"]]
    today = date.today()
    fill = None
    if refresh and not fixture and config.BRAPI_TOKEN:
        fill = backfill(listed, today)
    board, di = curves._di_board(ts, fixture)
    bars = _fixture_bars(ts["contracts"]) if fixture else _stored_di_bars()
    hist = history(bars, use_cache=not fixture)
    reg = regime(hist)
    rows = contracts_table(board, di, fixture)
    pending = 0 if fixture or not config.BRAPI_TOKEN else (fill["remaining"] if fill else pending_backfill(listed, today))
    return {"session": board["session"], "date": max((r["date"] for r in di if r.get("date")), default=None),
            "vertices": [{"du": v, "label": l} for v, l in VERTICES],
            "regime": reg, "contracts": rows, "key_rates": key_rates(hist[-1] if hist else None), "model": model(rows),
            "history_note": {"pt": f"Histórico local: {len(hist)} pregões com ao menos um vértice ({len(bars)} ajustes DI1 guardados). "
                                   "Vértices só com dois contratos do mesmo pregão em volta (sem extrapolação).",
                             "en": f"Local history: {len(hist)} sessions with at least one vertex ({len(bars)} stored DI1 settlements). "
                                   "Vertices only with two contracts of the same session around them (no extrapolation)."},
            "backfill": {"pending": pending, "last": fill, "per_call": BACKFILL},
            "source": ts["source"], "ingested_at": ts.get("ingested_at"), "stale": ts.get("stale"), "fixture": fixture,
            "method": "flat-forward DU/252 sobre ajustes DI1 (B3 via brapi Pro)"}


def h_analytics(q):
    return analytics(refresh=q.get("refresh") == "1")


ROUTES_GET = [(r"^/api/curve/br/analytics$", h_analytics)]
