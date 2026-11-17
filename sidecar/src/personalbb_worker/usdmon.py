"""USD: the dollar monitor — broad dollar index, USD/BRL PTAX and its volatility, BCB contracted FX flow, cupom cambial.

Broad dollar: the Fed's nominal broad dollar index (FRED DTWEXBGS, goods & services trade weights, Jan 2006 = 100) with
  its advanced-foreign-economies (DTWEXAFEGS) and emerging-market (DTWEXEMEGS) sub-indices. It is NOT the ICE DXY
  (6 currencies, euro-heavy); no free DXY series exists in the worker's sources, so it is labelled as what it is.
  FRED publishes it weekly with a lag of about a week.
USD/BRL: PTAX venda (BCB SGS 1, daily closing fixing). Realised vol = sample stdev of the last 21 / 63 daily log
  returns × √252 (%); percentile = share of the window's days with vol ≤ today's.
Fluxo cambial (BCB SGS, daily, US$ million, published weekly with ~1 week lag; verified 2026-10-31 by the SGS web
  service names): 13961 "Movimento de câmbio contratado - saldo" (total), 13967 segment comercial saldo, 13970
  segment financeiro saldo. Note: SGS 22704/22705/22706 are the monthly balance of goods & services (BP), not the FX
  flow. Aggregated to weeks (Mon–Fri, labelled by the Friday) and calendar months; a first week / month cut by the
  start of the fetched window (today − 365·years, mid-month) is left out of the bars. 12-month sum = sum of the daily
  values over the 365 days up to the last observation (the same window as FLOW's last12m); its chart history is the
  rolling sum of 12 consecutive calendar months. YTD.
Cupom cambial: B3 DDI futures settlements (brapi Pro term structure, same source as FUT). B3 quotes DDI as a linear
  rate, 360 days: PU = 100 000 / (1 + i·DC/360), DC = calendar days to expiry. It is the "cupom sujo" (against the
  previous business day's PTAX), so after a big FX move the short end jumps by the move annualised over few days.
  "Limpo (aprox.)": the dirty factor re-based from PTAX(D−1) to PTAX(D) — (1 + i_sujo·DC/360)·PTAX(D)/PTAX(D−1) − 1
  (from F = S·(1+DI)/(1+cupom) on both bases), annualised linear 360 — using the session's PTAX as the spot proxy (B3's clean coupon uses the spot; this is an
  approximation and is labelled so). Contracts under 30 DC are flagged and kept out of the fixed tenors (30…1080 DC,
  linear in DC between the two contracts around them, never extrapolated). Δ bp vs the contract's previous stored session.
"""

import math
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import config
from .credit import compact, percentile_of, series_stats
from .net import SourceError
from .sources import bcb, brapi_futures, fred

BROAD = [("DTWEXBGS", "Dólar amplo (Fed, nominal)", "Broad dollar (Fed, nominal)"),
         ("DTWEXAFEGS", "Dólar × economias avançadas (Fed)", "Dollar vs advanced economies (Fed)"),
         ("DTWEXEMEGS", "Dólar × emergentes (Fed)", "Dollar vs emerging markets (Fed)")]
PTAX = "1"
FLOW = [("13961", "total", "Total", "Total"), ("13967", "comercial", "Comercial", "Commercial"),
        ("13970", "financeiro", "Financeiro", "Financial")]
VOL_WINDOWS = (21, 63)
PCT_CHANGES = {"1W": 7, "1M": 30, "3M": 91, "YTD": None, "1Y": 365}
DDI_TENORS = [30, 90, 180, 360, 720, 1080]
DDI_SHORT_DC = 30
MAX_YEARS = 20


# ------------------------------------------------------------------ pure helpers

def pct_changes(points: list[tuple[str, float]]) -> dict:
    """% change of the last value vs the value on or before each calendar offset (YTD: last of the previous year)."""
    import bisect
    if not points:
        return {}
    dates = [d for d, _ in points]
    day, last = points[-1]
    d0 = date.fromisoformat(day)
    out = {}
    for k, n in PCT_CHANGES.items():
        ref = f"{d0.year - 1}-12-31" if n is None else (d0 - timedelta(days=n)).isoformat()
        i = bisect.bisect_right(dates, ref) - 1
        out[f"p{k}"] = (last / points[i][1] - 1) * 100 if i >= 0 and points[i][1] and dates[i] < day else None
    return out


def realised_vol(points: list[tuple[str, float]], window: int) -> list[tuple[str, float]]:
    """Rolling annualised vol (%) of daily log returns, one value per date once `window` returns exist."""
    rets = [(points[i][0], math.log(points[i][1] / points[i - 1][1]))
            for i in range(1, len(points)) if points[i][1] > 0 and points[i - 1][1] > 0]
    out = []
    s = s2 = 0.0
    for i, (d, r) in enumerate(rets):
        s += r
        s2 += r * r
        if i >= window:
            old = rets[i - window][1]
            s -= old
            s2 -= old * old
        if i >= window - 1:
            n = window
            var = max(0.0, (s2 - s * s / n) / (n - 1))
            out.append((d, math.sqrt(var * 252) * 100))
    return out


def friday_of(day: str) -> str | None:
    d = date.fromisoformat(day)
    if d.weekday() > 4:
        return None
    return (d + timedelta(days=4 - d.weekday())).isoformat()


def aggregate(points: list[tuple[str, float]], how: str) -> list[tuple[str, float, int]]:
    """Sum daily values per week (key = Friday) or month (key = YYYY-MM): [(key, sum, days)]."""
    out: dict[str, list] = {}
    for d, v in points:
        k = friday_of(d) if how == "W" else d[:7]
        if k is None or v is None:
            continue
        cur = out.setdefault(k, [0.0, 0])
        cur[0] += v
        cur[1] += 1
    return [(k, s, n) for k, (s, n) in sorted(out.items())]


def rolling_sum(months: list[tuple[str, float, int]], n: int = 12) -> list[tuple[str, float]]:
    """Sum of the last n consecutive calendar months ending at each month (skipped while fewer than n exist)."""
    vals = {k: s for k, s, _ in months}
    out = []
    for k, _, _ in months:
        y, m = int(k[:4]), int(k[5:7])
        keys = []
        for j in range(n):
            mm = m - j
            yy = y + (mm - 1) // 12
            mm = (mm - 1) % 12 + 1
            keys.append(f"{yy:04d}-{mm:02d}")
        if all(x in vals for x in keys):
            out.append((k, sum(vals[x] for x in keys)))
    return out


def full_start(cut: date | None, how: str) -> str | None:
    """First date of the first complete week (Monday) or month (the 1st) on or after `cut`."""
    if cut is None:
        return None
    if how == "W":
        return (cut + timedelta(days=(7 - cut.weekday()) % 7)).isoformat()
    if cut.day == 1:
        return cut.isoformat()
    return (date(cut.year + 1, 1, 1) if cut.month == 12 else date(cut.year, cut.month + 1, 1)).isoformat()


def trailing_sum(points: list[tuple[str, float]], days: int = 365, cut: date | None = None) -> float | None:
    """Sum of the daily values over the `days` calendar days up to the last observation; None when the fetched window
    (starting at `cut`) does not cover them."""
    if not points:
        return None
    end = date.fromisoformat(points[-1][0])
    start = (end - timedelta(days=days)).isoformat()
    if cut is not None and start < (cut - timedelta(days=1)).isoformat():
        return None
    return sum(v for d, v in points if d > start and v is not None)


def ddi_rate(c: dict, dc: int) -> float | None:
    """% a.a. linear 360 of a DDI contract: brapi's settlementRate, else implied from the settlement PU."""
    if c.get("settle_rate") is not None:
        return c["settle_rate"] * 100
    pu = c.get("settle")
    if pu and dc > 0:
        return (100000.0 / pu - 1) * 360 / dc * 100
    return None


def clean_coupon(dirty: float, dc: int, ptax_prev: float, ptax_now: float) -> float:
    """Approximate clean coupon (% a.a., linear 360) from the dirty one, re-basing PTAX(D−1) → PTAX(D)."""
    return ((1 + dirty / 100 * dc / 360) * ptax_now / ptax_prev - 1) * 360 / dc * 100


def interp_linear(pts: list[tuple[int, float]], x: int) -> float | None:
    """Linear in x between the bracketing points; None outside (no extrapolation)."""
    pts = sorted(pts)
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x0 <= x <= x1:
            return y0 if x1 == x0 else y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return None


# ------------------------------------------------------------------ blocks

def _fred(sid: str, years: int) -> tuple[list, dict]:
    s = fred.series(sid, years)
    return [(o["date"], o["value"]) for o in s["obs"] if o["value"] is not None], s


def _sgs(code: str, years: int) -> tuple[list, dict]:
    s = bcb.series(code, years)
    return [(o["date"], o["value"]) for o in s["obs"] if o["value"] is not None], s


def _meta(s: dict) -> dict:
    return {"ingested_at": s.get("ingested_at"), "stale": bool(s.get("stale")), "error": s.get("error")}


def broad_block(data: dict) -> dict:
    rows, hist = [], {}
    for sid, pt, en in BROAD:
        pts, s = data[sid]
        st = series_stats(pts)
        rows.append({"id": sid, "name": [pt, en], **st, **pct_changes(pts), **_meta(s), "cmd": f"SERIES FRED:{sid}"})
        hist[sid] = compact(pts)
    return {"rows": rows, "history": hist}


def ptax_block(pts: list, s: dict) -> dict:
    vols = {w: realised_vol(pts, w) for w in VOL_WINDOWS}
    vol_now = {}
    for w, v in vols.items():
        vals = [x for _, x in v]
        vol_now[w] = {"now": vals[-1] if vals else None, "percentile": percentile_of(vals, vals[-1]) if vals else None,
                      "mean": sum(vals) / len(vals) if vals else None}
    d1 = (pts[-1][1] / pts[-2][1] - 1) * 100 if len(pts) > 1 and pts[-2][1] else None
    return {"id": "SGS:1", **series_stats(pts), **pct_changes(pts), "p1D": d1, **_meta(s),
            "history": compact(pts), "vol": {str(w): compact(v) for w, v in vols.items()}, "vol_now": {str(w): x for w, x in vol_now.items()}}


def flow_block(data: dict, cut: date | None = None) -> dict:
    """cut: first date of the fetched window (bcb.series: today − 365·years); a week / month it cuts is dropped."""
    daily = {key: data[code][0] for code, key, _, _ in FLOW}
    w0, m0 = full_start(cut, "W"), full_start(cut, "M")
    weeks = {key: aggregate([x for x in p if not w0 or x[0] >= w0], "W") for key, p in daily.items()}
    months = {key: aggregate([x for x in p if not m0 or x[0] >= m0], "M") for key, p in daily.items()}
    last = max((p[-1][0] for p in daily.values() if p), default=None)
    out = {"last_date": last, "series": [{"code": c, "key": k, "name": [pt, en], **_meta(data[c][1])} for c, k, pt, en in FLOW],
           "weekly": {}, "monthly": {}, "sum12m": {}, "ytd": {}, "last_week": {}, "last_month": {}}
    year = last[:4] if last else None
    for key in daily:
        out["weekly"][key] = [[k, round(s, 2), n] for k, s, n in weeks[key]]
        out["monthly"][key] = [[k, round(s, 2), n] for k, s, n in months[key]]
        roll = rolling_sum(months[key])   # chart history only: the headline is a true trailing 365-day sum
        pts = daily[key]
        out["sum12m"][key] = {"value": trailing_sum(pts, 365, cut), "to": pts[-1][0] if pts else None,
                              "history": [[k, round(v, 2)] for k, v in roll]}
        out["ytd"][key] = sum(v for d, v in daily[key] if year and d.startswith(year)) if year else None
        out["last_week"][key] = weeks[key][-1][1] if weeks[key] else None
        out["last_month"][key] = months[key][-1][1] if months[key] else None
    out["last_week_end"] = weeks["total"][-1][0] if weeks["total"] else None
    out["last_month_key"] = months["total"][-1][0] if months["total"] else None
    return out


def _ptax_pair(ptax: list[tuple[str, float]], session: str) -> tuple[float, float] | None:
    """(PTAX of the business day before `session`, PTAX of `session`) when both are published."""
    m = dict(ptax)
    if session not in m:
        return None
    prev = [d for d, _ in ptax if d < session]
    return (m[prev[-1]], m[session]) if prev else None


def cupom_block(ptax: list[tuple[str, float]] | None = None) -> dict:
    if config.MODE == "fixtures":
        return {"available": False, "note": {"pt": "Modo fixtures: sem futuros DDI.", "en": "Fixtures mode: no DDI futures."}}
    try:
        ts = brapi_futures.term_structure("DDI")
    except (SourceError, LookupError) as e:
        return {"available": False, "note": {"pt": f"Futuros DDI indisponíveis: {e}", "en": f"DDI futures unavailable: {e}"}}
    rows = []
    for c in ts["contracts"]:
        if not c.get("expiry") or not c.get("date"):
            continue
        on, exp = date.fromisoformat(c["date"]), date.fromisoformat(c["expiry"])
        dc = (exp - on).days
        if dc <= 0:
            continue
        r = ddi_rate(c, dc)
        if r is None:
            continue
        p = brapi_futures.previous_bar(c["symbol"], c["date"])
        pr = ddi_rate(p, (exp - date.fromisoformat(p["date"])).days) if p else None
        rows.append({"symbol": c["symbol"], "expiry": c["expiry"], "date": c["date"], "dc": dc, "rate": r, "pu": c.get("settle"),
                     "chg_bp": (r - pr) * 100 if pr is not None else None, "chg_from": p["date"] if pr is not None else None,
                     "volume": c.get("volume"), "short": dc < DDI_SHORT_DC})
    rows.sort(key=lambda x: x["dc"])
    session = max((r["date"] for r in rows), default=None)
    pair = _ptax_pair(ptax or [], session) if session else None
    for r in rows:
        r["clean"] = clean_coupon(r["rate"], r["dc"], *pair) if pair and r["date"] == session else None
    live = [r for r in rows if not r["short"] and r["date"] == session]
    dirty = [(r["dc"], r["rate"]) for r in live]
    clean = [(r["dc"], r["clean"]) for r in live if r["clean"] is not None]
    tenors = [{"dc": t, "rate": interp_linear(dirty, t), "clean": interp_linear(clean, t)} for t in DDI_TENORS]
    return {"available": bool(rows), "session": session, "rows": rows, "tenors": tenors, "source": ts["source"],
            "ptax_prev": pair[0] if pair else None, "ptax_now": pair[1] if pair else None,
            "ingested_at": ts.get("ingested_at"), "stale": ts.get("stale"), "errors": ts.get("errors") or []}


def usdmon(years: int = 5) -> dict:
    years = max(1, min(MAX_YEARS, years))
    flow_years = max(2, years)   # the trailing 12-month flow sum needs more than one year of daily data
    jobs = [("fred", sid) for sid, _, _ in BROAD] + [("sgs", PTAX)] + [("sgs", c) for c, _, _, _ in FLOW]
    flow_codes = {c for c, _, _, _ in FLOW}

    def one(job):
        kind, code = job
        try:
            return job, (_fred(code, years) if kind == "fred" else _sgs(code, flow_years if code in flow_codes else years))
        except SourceError as e:
            return job, ([], {"error": str(e), "stale": True, "ingested_at": None})

    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        res = dict(pool.map(one, jobs))
    fred_data = {sid: res[("fred", sid)] for sid, _, _ in BROAD}
    sgs_data = {code: res[("sgs", code)] for code in [PTAX] + [c for c, _, _, _ in FLOW]}
    errors = {f"{k[0].upper()}:{k[1]}": v[1]["error"] for k, v in res.items() if v[1].get("error")}
    ptax_pts, ptax_s = sgs_data[PTAX]
    return {"years": years, "broad": broad_block(fred_data), "ptax": ptax_block(ptax_pts, ptax_s) if ptax_pts else None,
            "flow": flow_block(sgs_data, date.today() - timedelta(days=365 * flow_years)), "cupom": cupom_block(ptax_pts), "errors": errors, "fixture": config.MODE == "fixtures",
            "source": "FRED (Fed H.10) · BCB SGS · B3 DDI via brapi Pro"}


def h_usdmon(q):
    """q: years= history window (1–20, default 5)."""
    try:
        years = int(q.get("years") or 5)
    except ValueError:
        raise ValueError("years: inteiro de 1 a 20 / years: integer from 1 to 20")
    return usdmon(years)


ROUTES_GET = [(r"^/api/usdmon$", h_usdmon)]
