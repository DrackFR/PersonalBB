"""RRG: relative rotation graph of a list of securities against a benchmark (default Ibovespa, ^BVSP).

The RS-Ratio / RS-Momentum of Julius de Kempenaer's RRG are proprietary; this is the open approximation used by most
public implementations, stated in full so the numbers can be checked:
  RS_t      = 100 · P_t / B_t                       (weekly: last close of each ISO week; ?freq=D for daily)
  RS-Ratio  = 100 + (RS_t − mean(RS, w)) / sd(RS, w)                      (trailing window w, default 14 periods)
  ROC_t     = 100 · (RS-Ratio_t / RS-Ratio_{t−1} − 1)
  RS-Mom    = 100 + (ROC_t − mean(ROC, w)) / sd(ROC, w)
Both are centred on 100 with one trailing standard deviation as the unit. Quadrants: Leading (Líder, ratio ≥ 100 and
momentum ≥ 100), Weakening (Enfraquecendo, ratio ≥ 100, momentum < 100), Lagging (Atrasado, both < 100) and
Improving (Melhorando, ratio < 100, momentum ≥ 100); the usual clockwise rotation is Improving → Leading → Weakening →
Lagging. Prices: dividend-adjusted closes through stats_api.closes (the CHART path), joined on dates both traded.
The last weekly point is the current, possibly incomplete, week (dated on its last close).
"""

import math
from datetime import date, timedelta

from . import kvcache
from .corrmap import load_closes, parse_tickers
from .stats import resample_last

WINDOW = 14
TAIL = 8
FREQS = {"W": 52, "D": 252}
QUADS = {"leading": ("Líder", "Leading"), "weakening": ("Enfraquecendo", "Weakening"),
         "lagging": ("Atrasado", "Lagging"), "improving": ("Melhorando", "Improving")}
MAX_TICKERS = 30
TTL = 15 * 60


def _zscore(xs: list[float | None], w: int) -> list[float | None]:
    """100 + (x_t − trailing mean)/trailing sd over the last w values (None until w valid values; None if sd = 0)."""
    out: list[float | None] = []
    for i, x in enumerate(xs):
        win = xs[i - w + 1:i + 1] if i >= w - 1 else []
        if x is None or len(win) < w or any(v is None for v in win):
            out.append(None)
            continue
        m = sum(win) / w
        sd = math.sqrt(sum((v - m) ** 2 for v in win) / (w - 1))
        out.append(100 + (x - m) / sd if sd > 1e-12 else None)
    return out


def quadrant(ratio: float, mom: float) -> str:
    if ratio >= 100:
        return "leading" if mom >= 100 else "weakening"
    return "improving" if mom >= 100 else "lagging"


def rrg_series(sec: dict[str, float], bench: dict[str, float], freq: str = "W", window: int = WINDOW) -> list[tuple[str, float, float]]:
    """[(date, rs_ratio, rs_momentum)] ascending, only where both are defined (pure)."""
    common = sorted(d for d in set(sec) & set(bench) if sec[d] and bench[d] and sec[d] > 0 and bench[d] > 0)
    a = resample_last({d: sec[d] for d in common}, freq)
    b = resample_last({d: bench[d] for d in common}, freq)
    ds = sorted(set(a) & set(b))
    rs = [100 * a[d] / b[d] for d in ds]
    ratio = _zscore(rs, window)
    roc: list[float | None] = [None] + [100 * (y / x - 1) if x is not None and y is not None else None
                                        for x, y in zip(ratio, ratio[1:])]
    mom = _zscore(roc, window)
    return [(d, r, m) for d, r, m in zip(ds, ratio, mom) if r is not None and m is not None]


def summarise(pts: list[tuple[str, float, float]], sec: dict[str, float], bench: dict[str, float], tail: int) -> dict:
    """Tail, quadrant, heading and the periods spent in the current quadrant."""
    last = pts[-1]
    q = quadrant(last[1], last[2])
    run = 0
    for p in reversed(pts):
        if quadrant(p[1], p[2]) != q:
            break
        run += 1
    prev = pts[-2] if len(pts) > 1 else None
    heading = math.degrees(math.atan2(last[2] - prev[2], last[1] - prev[1])) % 360 if prev else None
    speed = math.hypot(last[1] - prev[1], last[2] - prev[2]) if prev else None

    def rel(days: int) -> float | None:
        ds = sorted(d for d in set(sec) & set(bench) if sec[d] and bench[d])
        if not ds:
            return None
        cut = (date.fromisoformat(ds[-1]) - timedelta(days=days)).isoformat()
        base = next((d for d in reversed(ds) if d <= cut), None)
        if not base:
            return None
        return (sec[ds[-1]] / sec[base]) / (bench[ds[-1]] / bench[base]) - 1
    return {"date": last[0], "ratio": last[1], "momentum": last[2], "quadrant": q, "periods_in_quadrant": run,
            "heading": heading, "speed": speed, "distance": math.hypot(last[1] - 100, last[2] - 100),
            "rel_4w": rel(28), "rel_13w": rel(91), "rel_52w": rel(365),
            "tail": [[d, round(r, 4), round(m, 4)] for d, r, m in pts[-(tail + 1):]]}


def compute(series: dict[str, dict[str, float]], bench: dict[str, float], freq: str, window: int, tail: int) -> dict:
    """{ticker: summary | {"error"}} for every series (pure)."""
    out = {}
    for t, c in series.items():
        pts = rrg_series(c, bench, freq, window)
        if len(pts) < 2:
            out[t] = {"error": f"histórico comum curto ({len(pts)} pontos com RS-Ratio e RS-Momentum; mínimo 2) / "
                               "short common history"}
            continue
        out[t] = summarise(pts, c, bench, tail)
    return out


def _int(q, key, default, lo, hi) -> int:
    v = q.get(key)
    if v in (None, ""):
        return default
    if not str(v).isdigit() or not lo <= int(v) <= hi:
        raise ValueError(f"{key} deve ser um inteiro entre {lo} e {hi} / {key} must be an integer in {lo}..{hi}")
    return int(v)


def h_rrg(q):
    freq = (q.get("freq") or "W").upper()
    if freq not in FREQS:
        raise ValueError("freq ∈ W, D")
    window = _int(q, "window", WINDOW, 5, 52)
    tail = _int(q, "tail", TAIL, 1, 26)
    bench_id = (q.get("bench") or "^BVSP").strip().upper()
    tickers = [t for t in parse_tickers(q.get("tickers"), MAX_TICKERS) if t != bench_id]
    notes: list[str] = []
    if (q.get("universe") or "").lower() == "top":
        from . import quantdata
        n = _int(q, "n", 15, 3, MAX_TICKERS)
        top = [r["ticker"] for r in quantdata.universe(n)]
        tickers = [t for t in tickers + top if t != bench_id][:MAX_TICKERS] if tickers else top
        notes.append(f"universo: {len(top)} ações mais negociadas hoje na B3 (uma classe por empresa; brapi) / "
                     f"top {len(top)} most traded B3 stocks today")
    if not tickers:
        raise ValueError("informe tickers (tickers=PETR4,VALE3,…) ou universe=top / give tickers or universe=top")

    def run():
        series, errors, sources = load_closes([bench_id] + tickers)
        if bench_id not in series:
            pt, _, en = str(errors.get(bench_id, "")).partition(" / ")  # a "pt / en" pair (or plain text)
            raise LookupError(f"benchmark {bench_id} sem preços: {pt} / benchmark {bench_id} has no prices: {en or pt}")
        bench = series.pop(bench_id)
        res = compute(series, bench, freq, window, tail)
        for t, e in errors.items():
            if t != bench_id:
                res[t] = {"error": e}
        return {"items": [{"ticker": t, **res[t]} for t in tickers if t in res],
                "bench_last": max(bench), "sources": sorted(set(sources.values()))}
    key = f"rrg:v1:{bench_id}:{freq}:{window}:{tail}:{','.join(tickers)}"
    data, ingested, stale = kvcache.cached(key, TTL, run)
    from .stats_api import label
    for it in data["items"]:
        if "quadrant" in it:
            it["quadrant_pt"], it["quadrant_en"] = QUADS[it["quadrant"]]
    return {**data, "bench": bench_id, "bench_label": label(bench_id), "freq": freq, "window": window, "tail": tail,
            "computed_at": ingested, "stale": stale, "notes": notes,
            "quadrants": {k: {"pt": v[0], "en": v[1]} for k, v in QUADS.items()},
            "rule": {"pt": f"Aproximação aberta do RRG (a fórmula JdK é proprietária): RS = 100·P/B; RS-Ratio = 100 + z-escore "
                           f"de RS em {window} períodos; RS-Momentum = 100 + z-escore da variação do RS-Ratio em {window} períodos. "
                           "Fechamentos ajustados, semanas ISO (último fechamento); a última semana pode estar incompleta.",
                     "en": f"Open RRG approximation (the JdK formula is proprietary): RS = 100·P/B; RS-Ratio = 100 + z-score of "
                           f"RS over {window} periods; RS-Momentum = 100 + z-score of the RS-Ratio change over {window} periods. "
                           "Adjusted closes, ISO weeks (last close); the last week may be incomplete."}}


ROUTES_GET = [(r"^/api/rrg$", h_rrg)]
