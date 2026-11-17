"""DRAW: drawdown / stress signal for the market (Ibovespa, default) or a security — a transparent composite.

Components, each turned into a 0–100 stress score (higher = more stress), on the security's daily closes over the
last ?years (default 10):
  vol      GARCH(1,1) conditional σ (garch.garch_for, the GARCH/VOLS fit): expanding percentile of σ_t among σ_1…σ_t
           (no look-ahead in the ranking; the GARCH parameters are fitted on the whole sample). State Calmo /
           Transição / Estresse as in VOLS.
  hmm      Gaussian HMM, K = 4 (regimes.fit, as REGM daily): FILTERED probability (forward pass only, not the smoothed
           one REGM draws) of the Baixa + Crash states × 100. The HMM parameters are fitted on the whole sample.
  momentum 3-month (63-session) return: expanding percentile of −return (a weaker 3-month return = higher score).
  credit   US high-yield OAS (FRED BAMLH0A0HYM2, ICE BofA): expanding percentile; the value dated the day BEFORE each
           session is used (FRED publishes with a lag). FRED carries only the last ~3 years of ICE data, so this
           component starts ~3 years back and its percentile is relative to that window.
  curve    Brazil only (B3 securities and the Ibovespa): DI1 slope 5A − 1A (curveanalytics: flat-forward vertices from
           the stored DI1 settlements; the history is only what this computer has stored, about a year). Fixed map,
           not a percentile, because the history is short: score = clamp(50 − slope_bp, 0, 100) — +50 bp or steeper
           → 0, flat → 50, inverted by 50 bp or more → 100.
Percentile components need 252 prior observations (credit: 126) before they count. The DI curve applies only to B3
securities, the Ibovespa and the Brazilian ^ indices (never ^GSPC / ^IXIC / ^DJI).
Composite = plain average of the components available on each date (rank-average; equal weights). Levels:
< 40 Baixo, 40–60 Moderado, 60–75 Elevado, ≥ 75 Alto.

History of the signal vs subsequent drawdowns: for each session t with a full horizon h (default 63 sessions) ahead,
the forward drawdown is min(close_{t+1…t+h}) / close_t − 1; an event is a forward drawdown ≤ −dd (default 10 %).
Reported: base rate, and for score thresholds 50/60/70/80 the number of signal days, hit rate P(event | score ≥ x),
lift over the base rate and the share of event days the signal caught; also per score bucket. Only dates where vol,
hmm and momentum are all present are evaluated (eval_start), so the HMM-only start of the sample is left out. Episodes: a signal
episode starts on a day ≥ x after h sessions without one, so overlapping windows are not counted again. All of this is
IN-SAMPLE (GARCH and HMM parameters see the whole history; overlapping forward windows are not independent): it
describes, it does not validate a trading rule.
"""

import math
from bisect import bisect_left, bisect_right
from datetime import date, timedelta

from . import kvcache

HORIZON = 63
DD = 10.0
MOM_N = 63
MIN_PCT = 252
MIN_PCT_CREDIT = 126
HY_SERIES = "BAMLH0A0HYM2"
THRESHOLDS = (50, 60, 70, 80)
BUCKETS = ((0, 20), (20, 40), (40, 60), (60, 80), (80, 101))
LEVELS = ((75, "high", "Alto", "High"), (60, "elevated", "Elevado", "Elevated"), (40, "moderate", "Moderado", "Moderate"),
          (0, "low", "Baixo", "Low"))
TTL = 6 * 3600
CORE = ("vol", "hmm", "momentum")   # the backtest needs all of these on a date (when they are available at all)
COMPONENTS = {
    "vol": ("Volatilidade (GARCH)", "Volatility (GARCH)"),
    "hmm": ("Regime HMM (Baixa + Crash)", "HMM regime (Bear + Crash)"),
    "momentum": ("Momento 3 meses", "3-month momentum"),
    "credit": ("Crédito EUA (HY OAS)", "US credit (HY OAS)"),
    "curve": ("Curva DI (5A − 1A)", "DI curve (5Y − 1Y)"),
}


# ---------------------------------------------------------------- pure helpers

class _Sorted:
    """Expanding sorted list for percentiles (bisect insert: O(n) per insert, fine for ~2,500 points)."""

    def __init__(self):
        self.xs: list[float] = []

    def add(self, x: float):
        self.xs.insert(bisect_left(self.xs, x), x)

    def pct(self, x: float) -> float:
        return bisect_right(self.xs, x) / len(self.xs) * 100


def expanding_pct(values: list[float | None], min_n: int) -> list[float | None]:
    """Percentile (share ≤ x, in %) of each value among all values up to and including it; None before min_n."""
    s, out = _Sorted(), []
    for x in values:
        if x is None:
            out.append(None)
            continue
        s.add(x)
        out.append(s.pct(x) if len(s.xs) >= min_n else None)
    return out


def curve_score(slope_bp: float | None) -> float | None:
    return None if slope_bp is None else max(0.0, min(100.0, 50.0 - slope_bp))


def level(score: float | None) -> dict | None:
    if score is None:
        return None
    for lo, key, pt, en in LEVELS:
        if score >= lo:
            return {"key": key, "pt": pt, "en": en}
    return None


def asof(obs: list[tuple[str, float]], strict: bool = False):
    """value_on(day): last observation on or before day (strictly before when strict)."""
    ds = [d for d, _ in obs]
    vs = [v for _, v in obs]

    def on(day: str):
        i = (bisect_left(ds, day) if strict else bisect_right(ds, day)) - 1
        return vs[i] if i >= 0 else None
    return on


def forward_dd(closes: list[float], h: int) -> list[float | None]:
    """min(close_{t+1..t+h}) / close_t − 1, None when fewer than h sessions follow."""
    n = len(closes)
    out: list[float | None] = []
    for t in range(n):
        if t + h >= n:
            out.append(None)
            continue
        out.append(min(closes[t + 1:t + h + 1]) / closes[t] - 1)
    return out


def composite(rows: list[dict], keys: list[str]) -> list[float | None]:
    out = []
    for r in rows:
        xs = [r[k] for k in keys if r.get(k) is not None]
        out.append(sum(xs) / len(xs) if xs else None)
    return out


def evaluate(scores: list[float | None], fdd: list[float | None], dd: float, h: int) -> dict:
    """Hit rates of score thresholds and buckets against forward drawdowns ≤ −dd (fractions). Pure."""
    pts = [(s, f) for s, f in zip(scores, fdd) if s is not None and f is not None]
    n = len(pts)
    if not n:
        return {"n": 0, "base_rate": None, "thresholds": [], "buckets": [], "episodes": []}
    ev = [f <= -dd for _, f in pts]
    n_ev = sum(ev)
    base = n_ev / n
    th = []
    for x in THRESHOLDS:
        sig = [e for (s, _), e in zip(pts, ev) if s >= x]
        hits = sum(sig)
        th.append({"threshold": x, "signals": len(sig), "hits": hits, "hit_rate": hits / len(sig) if sig else None,
                   "lift": (hits / len(sig)) / base if sig and base else None, "coverage": hits / n_ev if n_ev else None})
    bk = []
    for lo, hi in BUCKETS:
        sel = [(f, e) for (s, f), e in zip(pts, ev) if lo <= s < hi]
        bk.append({"lo": lo, "hi": min(hi, 100), "n": len(sel), "hit_rate": sum(e for _, e in sel) / len(sel) if sel else None,
                   "mean_fdd": sum(f for f, _ in sel) / len(sel) if sel else None})
    eps = []
    for x in THRESHOLDS:
        last_sig, n_ep, hit_ep = -10 ** 9, 0, 0
        idx = [i for i, (s, f) in enumerate(zip(scores, fdd)) if s is not None and f is not None]
        for i in idx:
            if scores[i] >= x:
                if i - last_sig > h:
                    n_ep += 1
                    hit_ep += fdd[i] <= -dd
                last_sig = i
        eps.append({"threshold": x, "episodes": n_ep, "hits": hit_ep, "hit_rate": hit_ep / n_ep if n_ep else None})
    return {"n": n, "events": n_ev, "base_rate": base, "thresholds": th, "buckets": bk, "episodes": eps}


# ---------------------------------------------------------------- component inputs (I/O)

def _hmm_filtered(rets: list[float]) -> tuple[list[float], dict]:
    """P(Baixa) + P(Crash) per return from the forward (filtered) pass at the full-sample K = 4 fit."""
    from . import regimes as R
    f = R.fit(rets, 4)
    sds = [math.sqrt(v) for v in f["vars"]]
    keys = R.label_states(f["means"], sds)
    alpha, _, _, _ = R._forward_backward(R._emissions(f["x_fit"], f["means"], f["vars"], f["mask"]), f["A"], f["pi"])
    bad = [j for j, k in enumerate(keys) if k in ("baixa", "crash")]
    states = [{"key": R._base(k), "mu_ann": f["means"][j] * 252, "sigma_ann": sds[j] * math.sqrt(252)} for j, k in enumerate(keys)]
    cur = max(range(len(keys)), key=lambda j: alpha[-1][j])
    return [sum(a[j] for j in bad) for a in alpha], {"states": states, "current": R._base(keys[cur]),
                                                     "current_prob": alpha[-1][cur], "converged": f["converged"]}


BR_INDICES = {"^BVSP", "^IFIX", "^SMLL", "^IBXX", "^IBXL", "^IDIV", "^IMOB", "^IFNC", "^ICON", "^IEEX", "^INDX", "^UTIL"}


def _is_br(ticker: str) -> bool:
    from . import markets
    t = ticker.upper()
    if t in ("IBOV", "IBOV.IDX"):
        return True
    if t.startswith("^"):   # only Brazilian indices — ^GSPC / ^IXIC / ^DJI must not get the DI curve
        return t in BR_INDICES
    r = markets.route(t)
    return r is None or r.id in ("IBOV.IDX", "USDBRL.FX", "CDI.IDX", "SELIC.IDX")   # B3 securities and Brazilian series


def _credit() -> tuple[list[tuple[str, float]], dict]:
    from .sources import fred
    d = fred.series(HY_SERIES, 30)
    obs = [(o["date"], o["value"]) for o in d["obs"] if o["value"] is not None]
    if not obs:
        raise LookupError(d.get("error") or "sem observações / no observations")
    return obs, {"source": f"FRED {HY_SERIES}", "ingested_at": d.get("ingested_at"), "stale": d.get("stale"),
                 "first": obs[0][0], "last": obs[-1][0]}


def _curve() -> tuple[list[tuple[str, float]], dict]:
    from . import curveanalytics as ca
    try:
        a = ca.analytics()
        hist = a["regime"]["history"]
        src = a.get("source")
    except Exception:
        hist = ca.regime(ca.history(ca._stored_di_bars()))["history"]   # stored sessions only (no network)
        src = "B3 DI1 (armazenado)"
    obs = [(h["date"], h["slope"]) for h in hist if h.get("slope") is not None]
    if not obs:
        raise LookupError("sem histórico da curva DI armazenado (abra CURVE BR para baixar) / no stored DI curve history (open CURVE BR to download)")
    return obs, {"source": src, "first": obs[0][0], "last": obs[-1][0], "n": len(obs)}


# ---------------------------------------------------------------- build

def build(ticker: str, dates: list[str], closes: list[float], garch: dict | None, hmm, credit, curve,
          horizon: int = HORIZON, dd: float = DD) -> dict:
    """Pure assembly from the inputs (each optional input is (data, meta) or an error string)."""
    n = len(dates)
    rows = [{"date": d} for d in dates]
    comps, notes = [], []
    # vol: garch vol series is dated on return dates (dates[1:])
    if isinstance(garch, dict):
        vmap = dict(zip(garch["dates"], garch["vol"]))
        vols = [vmap.get(d) for d in dates]
        vp = expanding_pct(vols, MIN_PCT)
        for r, x in zip(rows, vp):
            r["vol"] = x
        from .garch import quantile, state_of
        srt = sorted(v for v in garch["vol"])
        st = state_of(garch["now"], quantile(srt, 0.5), quantile(srt, 0.85))
        comps.append({"key": "vol", "value": garch["now"], "unit": "% a.a.", "score": rows[-1].get("vol"),
                      "as_of": garch["as_of"], "detail": {"state": ("calm", "transition", "stress")[st],
                                                          "percentile_full": garch["percentile"]},
                      "source": f"GARCH(1,1) · {garch.get('source')}"})
    else:
        comps.append({"key": "vol", "error": garch})
    if isinstance(hmm, tuple):
        probs, meta = hmm
        for r, p in zip(rows[1:], probs):   # probs per return → dated on dates[1:]
            r["hmm"] = p * 100
        comps.append({"key": "hmm", "value": probs[-1] * 100, "unit": "%", "score": rows[-1].get("hmm"), "as_of": dates[-1],
                      "detail": meta, "source": "HMM K=4 (regimes.py)"})
    else:
        comps.append({"key": "hmm", "error": hmm})
    mom = [None] * n
    for i in range(MOM_N, n):
        mom[i] = -(closes[i] / closes[i - MOM_N] - 1)
    mp = expanding_pct(mom, MIN_PCT)
    for r, x in zip(rows, mp):
        r["momentum"] = x
    comps.append({"key": "momentum", "value": -mom[-1] * 100 if mom[-1] is not None else None, "unit": "%",
                  "score": rows[-1].get("momentum"), "as_of": dates[-1], "source": "fechamentos / closes"})
    if isinstance(credit, tuple):
        obs, meta = credit
        on = asof(obs, strict=True)
        start = obs[0][0]
        vals = [on(d) if d > start else None for d in dates]
        cp = expanding_pct(vals, MIN_PCT_CREDIT)
        for r, x in zip(rows, cp):
            r["credit"] = x
        comps.append({"key": "credit", "value": obs[-1][1], "unit": "%", "score": rows[-1].get("credit"),
                      "as_of": obs[-1][0], "detail": meta, "source": meta["source"]})
        notes.append({"pt": f"HY OAS: o FRED só publica ~3 anos da série ICE (desde {meta['first']}); percentil relativo a essa janela.",
                      "en": f"HY OAS: FRED only carries ~3 years of the ICE series (since {meta['first']}); percentile relative to that window."})
    else:
        comps.append({"key": "credit", "error": credit})
    if curve is not None:
        if isinstance(curve, tuple):
            obs, meta = curve
            on = asof(obs)
            first = obs[0][0]
            for r in rows:
                if r["date"] >= first:
                    r["curve"] = curve_score(on(r["date"]))
            comps.append({"key": "curve", "value": obs[-1][1], "unit": "bp", "score": curve_score(obs[-1][1]),
                          "as_of": obs[-1][0], "detail": meta, "source": meta.get("source")})
            notes.append({"pt": f"Curva DI: histórico local de {meta['n']} pregões (desde {meta['first']}); antes disso o componente não entra.",
                          "en": f"DI curve: local history of {meta['n']} sessions (since {meta['first']}); before that the component is left out."})
        else:
            comps.append({"key": "curve", "error": curve})
    keys = [c["key"] for c in comps if "error" not in c]
    score = composite(rows, keys)
    fdd = forward_dd(closes, horizon)
    for c in comps:
        c["pt"], c["en"] = COMPONENTS[c["key"]]
        c["available"] = "error" not in c
    now_score = score[-1]
    used_now = [k for k in keys if rows[-1].get(k) is not None]
    # The backtest only uses dates where the core components (vol, hmm, momentum) all exist: before that the score is
    # just the HMM probability (near 0 or 100, the most in-sample component) and does not describe the signal shown.
    core = [k for k in CORE if k in keys]
    eval_score = [s if all(r.get(k) is not None for k in core) else None for r, s in zip(rows, score)]
    ev = evaluate(eval_score, fdd, dd / 100, horizon)
    first_full = next((r["date"] for r, s in zip(rows, score) if s is not None), None)
    eval_start = next((r["date"] for r, s in zip(rows, eval_score) if s is not None), None)
    return {"ticker": ticker, "as_of": dates[-1], "score": now_score, "level": level(now_score), "used_now": used_now,
            "components": comps, "horizon": horizon, "dd": dd,
            "history": [[r["date"], round(s, 2) if s is not None else None, c,
                         round(f * 100, 3) if f is not None else None, sum(1 for k in keys if r.get(k) is not None)]
                        for r, s, c, f in zip(rows, score, closes, fdd)],
            "components_history": {k: [round(r[k], 2) if r.get(k) is not None else None for r in rows] for k in keys},
            "eval": ev, "eval_core": core, "first_score": first_full, "eval_start": eval_start, "notes": notes}


def _closes(ticker: str, years: int) -> tuple[list[str], list[float], str]:
    from .stats_api import closes
    c, src = closes(ticker)
    ds = sorted(d for d, v in c.items() if v and v > 0)
    if not ds:
        raise LookupError("sem preços / no prices")
    cut = (date.fromisoformat(ds[-1]) - timedelta(days=round(365.25 * years))).isoformat()
    ds = [d for d in ds if d >= cut]
    return ds, [c[d] for d in ds], src


def signal(ticker: str, years: int = 10, horizon: int = HORIZON, dd: float = DD) -> dict:
    t = ticker.upper()
    ds, cs, src = _closes(t, years)
    if len(ds) < MIN_PCT + MOM_N + 20:
        raise ValueError(f"histórico curto: {len(ds)} pregões (mínimo {MIN_PCT + MOM_N + 20}) / short history: {len(ds)} sessions (minimum {MIN_PCT + MOM_N + 20})")
    key = f"draw:v2:{t}:{years}:{horizon}:{dd:g}:{ds[-1]}:{len(ds)}:{cs[-1]:.6g}"

    def run():
        from . import garch as G
        try:
            g = G.garch_for(t, years)
        except Exception as e:
            g = f"{e}"[:200]
        rets = [math.log(b / a) for a, b in zip(cs, cs[1:])]
        try:   # the HMM fit is the slow part (~3 s): cached apart so other horizons / drops reuse it
            got, _, _ = kvcache.cached(f"draw:hmm:v1:{t}:{years}:{ds[-1]}:{len(ds)}:{cs[-1]:.6g}", TTL,
                                       lambda: _hmm_filtered(rets))
            hmm = (got[0], got[1])
        except Exception as e:
            hmm = f"{e}"[:200]
        try:
            credit = _credit()
        except Exception as e:
            credit = f"{e}"[:200]
        curve = None
        if _is_br(t):
            try:
                curve = _curve()
            except Exception as e:
                curve = f"{e}"[:200]
        return build(t, ds, cs, g, hmm, credit, curve, horizon, dd)
    data, ingested, stale = kvcache.cached(key, TTL, run)
    from .stats_api import label
    return {**data, "label": label(t), "source": src, "years": years, "computed_at": ingested, "stale": stale}


def _num(q, key, default, lo, hi, cast=int):
    v = q.get(key)
    if v in (None, ""):
        return default
    try:
        x = cast(v)
    except ValueError:
        raise ValueError(f"{key} inválido / invalid {key}") from None
    if not lo <= x <= hi:
        raise ValueError(f"{key} entre {lo} e {hi} / {key} in {lo}..{hi}")
    return x


def h_draw(q, ticker=None):
    t = (ticker or q.get("ticker") or "^BVSP").upper()
    if t in ("IBOV", "IBOVESPA"):
        t = "^BVSP"
    return signal(t, _num(q, "years", 10, 3, 30), _num(q, "h", HORIZON, 5, 252), _num(q, "dd", DD, 1.0, 50.0, float))


ROUTES_GET = [
    (r"^/api/draw$", h_draw),
    (r"^/api/draw/([A-Za-z0-9.\-^]+)$", h_draw),
]
