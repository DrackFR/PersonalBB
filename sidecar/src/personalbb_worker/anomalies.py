"""ANOM: abnormal moves on the last session over a universe (W lists and/or the most traded B3 stocks).

Per security, from the CHART bars (app.h_prices: open/close/volume, dividend-adjusted closes for returns):
  z        = r_t / σ60       r_t = ln(adj_t / adj_{t−1}); σ60 = sample sd of the 60 log returns BEFORE t
  relvol   = V$_t / ADTV20   V$ = volume × close (financial volume); ADTV20 = mean of the 20 sessions before t
  gap      = open_t / prev close − 1, the previous close restated to today's adjustment (adj_{t−1} / (adj_t/close_t))
             so an ex-dividend date is not a gap; gap_z = ln(1 + gap) / σ60
  vol jump = σ5 / σ60       realised sd of the last 5 returns (t included) over σ60 (≥ 2: volatility doubled)
Flags at the thresholds of the query (defaults |z| ≥ 2.5, relvol ≥ 2, |gap| ≥ 2 %, vol jump ≥ 2). Rank: number of
flags, then the largest of |z|, |gap_z|, relvol/2 and jump (so one huge move beats several marginal ones within the
same flag count). Only securities whose last bar is the universe's latest session are ranked; the others are listed
as stale (no trade today, or the provider is behind). Indices and series without volume get no relvol.
Delayed data (brapi ~15 min, US via Finnhub/Tiingo, COTAHIST end of day): not real time. During the session today's
bar is partial (monitorflags.final_close): z and gap are "so far" values, and relvol compares the volume traded so far
with 20 full sessions, so it is marked provisional and gets no volume flag (nor counts in the rank) until the close.
Metrics are cached 10 minutes per universe; thresholds are applied on every call.
"""

import math
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from . import kvcache
from .corrmap import parse_tickers
from .monitorflags import final_close

SIGMA_N = 60
ADTV_N = 20
JUMP_N = 5
WORKERS = 4
MAX_UNIVERSE = 80
TTL = 10 * 60
DEFAULTS = {"z": 2.5, "relvol": 2.0, "gap": 2.0, "jump": 2.0}


def _sd(xs: list[float]) -> float | None:
    if len(xs) < 2:
        return None
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def metrics(bars: list[dict]) -> dict:
    """Last-session metrics from ascending bars ({date, open, close, adj_close?, volume}). Pure."""
    bs = [b for b in bars if b.get("close") and b["close"] > 0]
    if len(bs) < SIGMA_N + 2:
        raise ValueError(f"histórico curto: {len(bs)} pregões (mínimo {SIGMA_N + 2}) / short history: {len(bs)} sessions (minimum {SIGMA_N + 2})")
    adj = [b.get("adj_close") or b["close"] for b in bs]
    rets = [math.log(b / a) for a, b in zip(adj, adj[1:])]
    r = rets[-1]
    s60 = _sd(rets[-SIGMA_N - 1:-1])
    s5 = _sd(rets[-JUMP_N:])
    last, prev = bs[-1], bs[-2]
    f_t = adj[-1] / last["close"]
    prev_close = adj[-2] / f_t            # previous close restated to today's adjustment basis
    gap = last["open"] / prev_close - 1 if last.get("open") and prev_close else None
    fin = [(b.get("volume") or 0) * b["close"] for b in bs]
    hist = [v for v in fin[-ADTV_N - 1:-1] if v > 0]
    adtv = sum(hist) / len(hist) if len(hist) >= ADTV_N // 2 else None
    relvol = fin[-1] / adtv if adtv and fin[-1] > 0 else None
    ok = s60 is not None and s60 > 1e-12
    return {"date": last["date"], "prev_date": prev["date"], "close": last["close"], "open": last.get("open"),
            "ret": math.exp(r) - 1, "z": r / s60 if ok else None, "sigma60": s60 * math.sqrt(252) if s60 else None,
            "gap": gap, "gap_z": math.log(1 + gap) / s60 if ok and gap is not None and gap > -1 else None,
            "relvol": relvol, "traded": fin[-1] or None, "adtv20": adtv,
            "jump": s5 / s60 if ok and s5 is not None else None,
            "spark": [round(c, 4) for c in adj[-21:]]}


def flag(m: dict, thr: dict) -> dict:
    """Flags and rank score for one metrics row at thresholds thr (z, relvol, gap in %, jump)."""
    f = []
    if m.get("z") is not None and abs(m["z"]) >= thr["z"]:
        f.append("z_up" if m["z"] > 0 else "z_down")
    prov = bool(m.get("provisional"))   # today's bar before the close: its volume is only what traded so far
    if not prov and m.get("relvol") is not None and m["relvol"] >= thr["relvol"]:
        f.append("volume")
    if m.get("gap") is not None and abs(m["gap"]) * 100 >= thr["gap"]:
        f.append("gap_up" if m["gap"] > 0 else "gap_down")
    if m.get("jump") is not None and m["jump"] >= thr["jump"]:
        f.append("vol_jump")
    mag = max(abs(m.get("z") or 0), abs(m.get("gap_z") or 0), 0 if prov else (m.get("relvol") or 0) / 2, m.get("jump") or 0)
    return {"flags": f, "score": len(f) + min(mag, 50) / 100}


def rank(rows: list[dict], thr: dict) -> dict:
    """Split ok rows into current-session (ranked) and stale ones; errors pass through. Pure."""
    good = [r for r in rows if "error" not in r]
    # latest session = the newest date shared by at least a fifth of the universe (one early print can't define it)
    counts = Counter(r["date"] for r in good)
    need = max(1, len(good) // 5)
    latest = max((d for d, n in counts.items() if n >= need), default=None)
    cur, stale = [], []
    for r in good:
        (cur if r["date"] == latest else stale).append({**r, **flag(r, thr)})
    cur.sort(key=lambda r: (-r["score"], r["ticker"]))
    return {"session": latest, "rows": cur, "stale": stale, "errors": [r for r in rows if "error" in r],
            "flagged": sum(1 for r in cur if r["flags"])}


def _prices(t: str) -> dict:
    from .app import h_prices  # lazy: app imports every module
    return h_prices({"years": "1"}, t)


def scan(tickers: list[str], prices_fn=None) -> list[dict]:
    fn = prices_fn or _prices

    def one(t):
        try:
            d = fn(t)
            sec = d.get("security") or {}
            bars = d.get("bars") or []
            m = metrics(bars)
            return {"ticker": sec.get("ticker") or t, "name": sec.get("name"), **m,
                    "provisional": not final_close(bars[-1]), "source": " + ".join(d.get("sources") or [])}
        except Exception as e:
            return {"ticker": t, "error": str(e)[:200]}
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        return list(pool.map(one, tickers))


def _thr(q) -> dict:
    out = {}
    for k, dflt in DEFAULTS.items():
        v = q.get(k)
        try:
            x = float(v) if v not in (None, "") else dflt
        except ValueError:
            raise ValueError(f"{k} numérico / {k} must be numeric") from None
        if not math.isfinite(x) or x <= 0 or x > 100:
            raise ValueError(f"{k} entre 0 e 100 / {k} in (0, 100]")
        out[k] = x
    return out


def h_anom(q):
    thr = _thr(q)
    tickers = parse_tickers(q.get("tickers"), MAX_UNIVERSE)
    notes = []
    top = q.get("top")
    n_top = int(top) if (top or "").isdigit() else (0 if tickers else 40)
    if n_top:
        n_top = max(5, min(n_top, MAX_UNIVERSE))
        from . import quantdata
        try:
            liquid = [r["ticker"] for r in quantdata.universe(n_top)]
            tickers = (tickers + [t for t in liquid if t not in tickers])[:MAX_UNIVERSE]
            notes.append({"pt": f"inclui as {len(liquid)} ações mais negociadas hoje na B3 (brapi, uma classe por empresa)",
                          "en": f"includes the {len(liquid)} most traded B3 stocks today (brapi, one class per company)"})
        except Exception as e:
            notes.append({"pt": f"lista de mais negociadas indisponível: {e}", "en": f"most-traded list unavailable: {e}"})
    if not tickers:
        raise ValueError("universo vazio: informe tickers ou top=N / empty universe: give tickers or top=N")
    key = f"anom:v2:{','.join(tickers)}"
    rows, ingested, stale = kvcache.cached(key, 0 if q.get("refresh") == "1" else TTL, lambda: scan(tickers))
    out = rank(rows, thr)
    return {**out, "thresholds": thr, "universe": len(tickers), "computed_at": ingested, "stale_cache": stale,
            "notes": notes, "sources": sorted({r["source"] for r in rows if r.get("source")}),
            "rule": {"pt": "z = retorno log do dia / σ dos 60 retornos anteriores; vol. relativo = volume financeiro / média de "
                           "20 pregões anteriores; gap = abertura / fechamento anterior (ajustado a proventos) − 1; salto de vol = "
                           "σ 5 dias / σ 60 dias. Vol. relativo parcial até o fechamento (volume do dia até agora / média de 20 pregões cheios): sem sinal de volume antes do fechamento. Dados com atraso (brapi ~15 min) — não é tempo real.",
                     "en": "z = today's log return / σ of the previous 60 returns; relative volume = traded value / mean of the "
                           "previous 20 sessions; gap = open / previous close (dividend-adjusted) − 1; vol jump = 5-day σ / "
                           "60-day σ. Relative volume is partial until the close (today's volume so far / mean of 20 full sessions): no volume flag before the close. Delayed data (brapi ~15 min) — not real time."}}


ROUTES_GET = [(r"^/api/anom$", h_anom)]
