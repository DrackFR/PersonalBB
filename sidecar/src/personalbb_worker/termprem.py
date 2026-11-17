"""TERMP: term premium and policy-rate gauges.

ACM (NY Fed, sources/nyfed.py): the US Treasury term premium by maturity, the model-fitted yield and the risk-neutral
yield (expected average short rate); latest curve 1–10 years, 10-year changes over 1 month / 1 year and the 10-year
premium's percentile in the window.
Brazil ex-ante real rate: 1-year pré rate (B3 swap DI × pré 360 days, BCB SGS 7806, % a.a.) deflated by the Focus
median IPCA expected for the next 12 months (smoothed, 30-day base), Fisher: (1 + i) ÷ (1 + π_e) − 1.
Taylor rule for Brazil, monthly: i* = r* + π_e + a_π (π_e − π*) + a_y · gap, with r* the neutral real rate (input,
default 5% — around the BCB's recent estimates), π_e the Focus 12-month-ahead IPCA, π* the CMN target of the year and
the output gap = 100 × (ln IBC-Br SA − ln HP trend), λ = 129 600 (Ravn–Uhlig monthly). gap=one (default) is the real-time
one-sided gap (each month's trend from data up to it — cycles.one_sided_gap); gap=two the full-sample two-sided filter
(revised with hindsight, end-point bias). Months after the last IBC-Br print carry its last gap (flagged). Compared
with the Selic target at each month's end; stance = ex-ante real rate − r* (positive = contractionary).
Sections fail independently (errors). Fixtures mode is synthetic (FIXTURE).
"""

import bisect
import math
import random
from datetime import date, timedelta

from . import config, cycles, fixtures
from .altdata import month_shift
from .calendar_br import is_business_day
from .curves import on_or_before
from .kvcache import cached
from .net import SourceError
from .sources import bcb, bcb_olinda as O, nyfed

DI1Y = "7806"
SELIC = "432"
IBC = "24364"
TTL = 6 * 3600
WINDOWS = {"5Y": 5, "10Y": 10, "20Y": 20, "MAX": 60}
CHART_POINTS = 1200
# CMN inflation target by calendar year (continuous 3% target from 2025).
TARGETS = [(2005, 4.5), (2019, 4.25), (2020, 4.0), (2021, 3.75), (2022, 3.5), (2023, 3.25), (2024, 3.0)]
DEFAULTS = {"r_star": 5.0, "a_pi": 0.5, "a_y": 0.5}


# ---------------------------------------------------------------- pure computation

def fisher(nominal: float, infl: float) -> float:
    return ((1 + nominal / 100) / (1 + infl / 100) - 1) * 100


def target_for(year: int) -> float:
    return next((v for y, v in reversed(TARGETS) if year >= y), TARGETS[0][1])


def thin(n: int, cap: int = CHART_POINTS) -> list[int]:
    """Indices that keep at most `cap` evenly spaced points, always the last one."""
    if n <= cap:
        return list(range(n))
    step = n / cap
    return sorted({int(k * step) for k in range(cap)} | {n - 1})


def percentile(xs: list[float], v: float) -> float | None:
    s = sorted(x for x in xs if x is not None)
    return bisect.bisect_right(s, v) / len(s) if s else None


def acm_view(t: dict, years: int) -> dict:
    cut = (date.fromisoformat(t["dates"][-1]) - timedelta(days=round(365.25 * years))).isoformat()
    i0 = bisect.bisect_left(t["dates"], cut)
    dates = t["dates"][i0:]
    keep = thin(len(dates))
    i = len(t["dates"]) - 1

    def chg(k: str, days: int) -> float | None:
        then = on_or_before(t["dates"], (date.fromisoformat(t["dates"][i]) - timedelta(days=days)).isoformat())
        a = t[k][10][i]
        b = t[k][10][t["dates"].index(then)] if then else None
        return (a - b) * 100 if a is not None and b is not None else None

    tp10 = t["TP"][10][i0:]
    return {
        "dates": [dates[k] for k in keep],
        "lines": {f"{k}{n}": [t[k][n][i0 + j] for j in keep] for k in ("Y", "RNY", "TP") for n in (2, 5, 10)},
        "latest": {"date": t["dates"][i],
                   "curve": [{"n": n, "y": t["Y"][n][i], "rny": t["RNY"][n][i], "tp": t["TP"][n][i]} for n in nyfed.MATURITIES],
                   "chg_bp": {k: {"1M": chg(k, 30), "1Y": chg(k, 365)} for k in ("Y", "RNY", "TP")},
                   "tp10_pctl": percentile(tp10, t["TP"][10][i]) if t["TP"][10][i] is not None else None,
                   "tp10_min": min((x for x in tp10 if x is not None), default=None),
                   "tp10_max": max((x for x in tp10 if x is not None), default=None)},
    }


def real_rate(di: list[tuple[str, float]], infl: dict[str, float]) -> dict:
    """Daily ex-ante real rate where both legs exist (the Focus value on or before each DI date)."""
    days = sorted(infl)
    rows = []
    for d, i in di:
        e = on_or_before(days, d)
        if e is not None:
            rows.append((d, i, infl[e], fisher(i, infl[e])))
    keep = thin(len(rows))
    return {"dates": [rows[k][0] for k in keep], "di": [rows[k][1] for k in keep], "infl": [rows[k][2] for k in keep],
            "real": [rows[k][3] for k in keep],
            "latest": {"date": rows[-1][0], "di": rows[-1][1], "infl": rows[-1][2], "real": rows[-1][3]} if rows else None}


def month_end(points: list[tuple[str, float]]) -> dict[str, float]:
    out = {}
    for d, v in points:
        out[d[:7]] = v  # ascending input: the month's last observation wins
    return out


def output_gap(ibc: dict[str, float], two_sided: bool) -> dict[str, float]:
    obs = sorted(ibc.items())
    if two_sided:
        logs = [math.log(v) for _, v in obs]
        trend = cycles.hp_trend(logs)
        return {m: 100 * (lg - tr) for (m, _), lg, tr in zip(obs, logs, trend)}
    return dict(cycles.one_sided_gap(obs))


def taylor(months: list[str], selic: dict[str, float], infl: dict[str, float], gap: dict[str, float],
           di: dict[str, float], r_star: float, a_pi: float, a_y: float) -> dict:
    last_gap = max(gap) if gap else None
    rows = []
    for m in months:
        if m not in selic or m not in infl or last_gap is None or m < min(gap):
            continue
        g = gap.get(m, gap[last_gap] if m > last_gap else None)
        if g is None:
            continue
        pi, tgt = infl[m], target_for(int(m[:4]))
        rule = r_star + pi + a_pi * (pi - tgt) + a_y * g
        real = fisher(di[m], pi) if m in di else None
        rows.append({"month": m, "selic": selic[m], "taylor": rule, "gap_pp": rule - selic[m], "infl": pi, "target": tgt,
                     "gap": g, "gap_carried": m > last_gap, "real": real, "stance": real - r_star if real is not None else None})
    return {"rows": rows, "latest": rows[-1] if rows else None, "last_gap": last_gap,
            "params": {"r_star": r_star, "a_pi": a_pi, "a_y": a_y}}


# ---------------------------------------------------------------- data

def _walk(seed: str, days: list[str], base: float, vol: float, lo: float, hi: float) -> list[tuple[str, float]]:
    rng, v, out = random.Random(seed), base, []
    for d in days:
        v = min(hi, max(lo, v + rng.gauss(0, vol)))
        out.append((d, round(v, 4)))
    return out


def synthetic(years: int) -> dict:
    end = date.today() - timedelta(days=1)
    days, d = [], end - timedelta(days=round(365.25 * (years + 4)))
    while d <= end:
        if is_business_day(d):
            days.append(d.isoformat())
        d += timedelta(days=1)
    di = _walk("di", days, 11.0, 0.06, 2.0, 16.0)
    selic = [(d, round(max(2.0, v - 0.4) * 4) / 4) for d, v in di]
    infl = dict(_walk("ipca12", days, 4.5, 0.02, 2.5, 9.0))
    ibc, lv, rng = {}, 130.0, random.Random("ibc")
    last = month_shift(end.isoformat()[:7], -2)
    m = days[0][:7]
    while m <= last:
        lv *= math.exp((0.15 + rng.gauss(0, 0.7)) / 100)
        ibc[m] = lv
        m = month_shift(m, 1)
    return {"di": di, "selic": selic, "infl": infl, "ibc": ibc}


def _sgs_points(code: str, years: int) -> list[tuple[str, float]]:
    s = bcb.series(code, years)
    pts = [(o["date"], o["value"]) for o in s["obs"] if o["value"] is not None]
    if not pts:
        raise SourceError(bcb.SOURCE, s.get("error") or f"série {code} vazia / series {code} is empty")
    return pts


def _focus12(years: int) -> dict[str, float]:
    since = (date.today() - timedelta(days=round(365.25 * years) + 40)).isoformat()

    def load():
        rows = O.focus("ExpectativasMercadoInflacao12Meses",
                       f"Indicador eq 'IPCA' and baseCalculo eq 0 and Suavizada eq 'S' and Data ge '{since}'", "Data,Mediana")
        return {r["Data"]: r["Mediana"] for r in rows if r.get("Mediana") is not None}
    data, _, _ = cached(f"termprem:focus12:{since[:7]}", TTL, load)
    if not data:
        raise SourceError(O.SOURCE_FOCUS, "Focus sem expectativas de IPCA 12 meses no período / Focus has no 12-month IPCA expectations in the period")
    return dict(sorted(data.items()))


def _float(q, k: str, lo: float, hi: float) -> float:
    try:
        v = float(q.get(k) if q.get(k) not in (None, "") else DEFAULTS[k])
    except ValueError:
        raise ValueError(f"{k}: número entre {lo} e {hi} / {k}: number between {lo} and {hi}") from None
    if not lo <= v <= hi:
        raise ValueError(f"{k}: número entre {lo} e {hi} / {k}: number between {lo} and {hi}")
    return v


def h_termp(q):
    """ACM term premium, Brazil ex-ante real rate and Taylor rule.

    q: window= 5Y|10Y|20Y|MAX (default 10Y); gap= one|two; r_star= neutral real rate % (default 5); a_pi=, a_y= weights
    (default 0.5)"""
    window = (q.get("window") or "10Y").upper()
    if window not in WINDOWS:
        raise ValueError(f"window: {' | '.join(WINDOWS)}")
    years = WINDOWS[window]
    gap_mode = (q.get("gap") or "one").lower()
    if gap_mode not in ("one", "two"):
        raise ValueError("gap: one | two")
    r_star, a_pi, a_y = _float(q, "r_star", -5, 15), _float(q, "a_pi", 0, 3), _float(q, "a_y", 0, 3)
    fixture = config.MODE == "fixtures"
    out, errors = {"window": window, "gap_mode": gap_mode, "fixture": fixture}, {}
    try:
        t = nyfed.acm()
        out["acm"] = {**acm_view(t, years), "fixture": t["fixture"], "meta": t["meta"]}
    except (SourceError, LookupError) as e:
        errors["acm"] = str(e)
    br_years = min(years, 25)
    try:
        if fixture:
            syn = synthetic(br_years)
            di, selic, infl, ibc = syn["di"], syn["selic"], syn["infl"], syn["ibc"]
        else:
            di, selic, infl = _sgs_points(DI1Y, br_years + 4), _sgs_points(SELIC, br_years + 4), _focus12(br_years + 4)
            ibc = {d[:7]: v for d, v in _sgs_points(IBC, br_years + 4)}
        cut = (date.today() - timedelta(days=round(365.25 * br_years))).isoformat()
        out["real"] = real_rate([p for p in di if p[0] >= cut], infl)
        gap = output_gap(ibc, gap_mode == "two")
        months = sorted(m for m in month_end(selic) if m >= cut[:7])
        out["taylor"] = taylor(months, month_end(selic), month_end(sorted(infl.items())), gap, month_end(di), r_star, a_pi, a_y)
        src = fixtures.SOURCE if fixture else f"{bcb.SOURCE} (SGS {DI1Y}, {SELIC}, {IBC}) · {O.SOURCE_FOCUS}"
        out["br_meta"] = {"source": src, "url": None if fixture else O.URL_FOCUS}
    except (SourceError, LookupError) as e:
        errors["br"] = str(e)
    if not out.get("acm") and not out.get("taylor"):
        raise LookupError("; ".join(errors.values()))
    out["errors"] = errors
    out["targets"] = TARGETS
    return out


ROUTES_GET = [(r"^/api/termp$", h_termp)]
