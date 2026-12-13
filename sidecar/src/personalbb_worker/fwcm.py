"""FWCM: forward matrix, curve-history surface (GC3D) and curve comparisons (ICVS / FMCI / CMX) for US, EU and BR.

Curves (all free, read through the modules that already serve CURVE):
  US  Treasury daily par yields (curves._ust: one official CSV per year). Zero curve by bootstrapping the par curve
      (ratesmath.bootstrap_par: bills as semiannual zeros, par yields interpolated linearly on a semiannual grid).
  EU  ECB Svensson spot curve of AAA (or all) euro-area governments; the ECB's spot rates are continuously
      compounded zero rates, so DF = e^(−z·t) and the curve is used as published (3M … 30Y nodes, log-linear DF between).
  BR  B3 DI1 settlement rates (curves.br_curve: DU/252, annual compounding). DI is a zero-coupon curve: DF =
      (1 + r)^(−DU/252), log-linear DF between vertices = B3's flat-forward interpolation.

Forward matrix (GET /api/fwcm?region=&kind=): rows = start (forward-start in years), columns = tenor. kind=par (default
US/EU): the par rate of a forward-starting bullet paying semiannually (US) or annually (EU) —
(DF(s) − DF(s+T)) / Σ τ·DF; kind=zero: the zero forward between s and s+T in the market's compounding (US semiannual
bond-equivalent, EU continuous converted to annual, BR annual DU/252). BR is always zero (the DI curve has no coupons).
Cells past the curve's last node are blank (no extrapolation). The `curve` block lists the zero curve and the 3-month
forward at a grid of maturities for the chart.

Surface (GET /api/fwcm/surface?region=&years=&step=): date × tenor matrix of the published rates (US par, EU spot,
BR DI at fixed vertices from curveanalytics' local history of stored DI1 settlements), one date per week (the week's last
session) or month. Comparison (GET /api/fwcm/compare?region=&dates=): the curves on up to six dates (the latest session
on or before each) and their changes in bp vs the first; regions=US,EU,BR compares the latest curves of several regions
at common tenors (spreads in bp vs the first region).

Swap curves (since 2026-12-12): every route also takes a swap / OIS curve id of swapcurves.CURVES as the region
(USD-SOFR, EUR-ESTR, EUR-EURIBOR, GBP-SONIA, JPY-TONA, …): the curve bootstrapped from the DTCC SDR prints of the latest
session (annual fixed leg; forwards par with an annual coupon, zero forwards annual), the surface and the dates
comparison from the stored sessions (swapcurves.sessions: at most BACKFILL downloads a call, the answer counts the rest
as pending), and region comparisons mixing government and swap curves (swap spreads in bp vs the first one).
"""

from datetime import date, timedelta

from . import config, curves, ratesmath as M, swapcurves as SW
from .kvcache import cached
from .net import SourceError, now_iso
from .sources import ecb, ust

TTL = 6 * 3600
STARTS = [0, 0.25, 0.5, 1, 2, 3, 5, 7, 10]
TENORS = [1, 2, 3, 5, 7, 10, 20, 30]
GRID = [0.25, 0.5, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 15, 20, 25, 30]
MAX_DATES = 6
REGIONS = ("US", "EU", "BR")
COMP_LABEL = {"US": "semestral (bond-equivalent)", "EU": "anual (efetiva)", "BR": "anual, DU/252"}


# ------------------------------------------------------------------ curve builders (pure)

def us_zero_curve(tenors: list[list], values: list[float | None]) -> M.Curve:
    """Bootstrap one day of Treasury par yields (% per tenor) into a zero curve."""
    pts = [(y, v / 100) for (_, y), v in zip(tenors, values) if y and v is not None]
    return M.bootstrap_par(pts, freq=2)


def eu_zero_curve(points: list[tuple[float, float]]) -> M.Curve:
    """ECB spot (continuous, %) [(years, rate)] → curve."""
    return M.curve_from_zeros([(t, r / 100) for t, r in points if r is not None], "cont")


def br_zero_curve(vertices: list[tuple[int, float]]) -> M.Curve:
    """DI1 [(DU, rate %)] → curve on t = DU/252, annual compounding."""
    return M.curve_from_zeros([(du / 252, r / 100) for du, r in vertices if du > 0 and r is not None], "ann")


def market(region: str) -> dict:
    """Compounding of the quoted forwards and the coupon frequency of the par forwards per region (swaps: annual)."""
    return {"US": {"comp": 2, "freq": 2}, "EU": {"comp": "ann", "freq": 1}, "BR": {"comp": "ann", "freq": 1}}.get(
        region, {"comp": "ann", "freq": 1})


SWAP_TENORS = ["3M", "6M", "1Y", "2Y", "3Y", "4Y", "5Y", "7Y", "10Y", "12Y", "15Y", "20Y", "25Y", "30Y"]


def is_swap(region: str) -> bool:
    return region in SW.CURVES


def swap_table_from(sessions: list[dict], cid: str) -> dict:
    """Stored SDR sessions → {"tenors": [[label, years]], "rows": {date: [rate % or None]}} (pure)."""
    tenors = [[t, SW.YEARS[t]] for t in SWAP_TENORS]
    rows = {}
    for s in sessions:
        cur = (s.get("curves") or {}).get(cid) or {}
        vals = [(cur.get(t) or {}).get("rate") for t in SWAP_TENORS]
        if any(v is not None for v in vals):
            rows[s["date"]] = vals
    return {"tenors": tenors, "rows": dict(sorted(rows.items()))}


def _swap_table(cid: str, years: float) -> tuple[dict, str | None, bool, int]:
    last = date.fromisoformat(SW.latest()["date"])
    n = 1 if years < 0.05 else max(5, min(SW.MAX_SESSIONS, int(round(261 * years))))
    got, pending = SW.sessions(last, n)
    return swap_table_from(got, cid), None, False, pending


def matrix(curve: M.Curve, region: str, kind: str, starts=STARTS, tenors=TENORS) -> list[dict]:
    mk = market(region)
    if region == "BR":
        kind = "zero"
    if is_swap(region) and kind == "par":  # the fixed leg's own accrual (ACT/360 → τ = 365/360 a year)
        tau = SW.tau_of(region)
        m = [[SW.forward_swap(curve, s, s + t, tau)[0] for t in tenors] for s in starts]
    else:
        m = M.forward_matrix(curve, starts, tenors, kind=kind, comp=mk["comp"], freq=mk["freq"])
    return [{"start": s, "rates": [r * 100 if r is not None else None for r in row]} for s, row in zip(starts, m)]


def curve_table(curve: M.Curve, region: str, grid=GRID) -> list[dict]:
    mk = market(region)
    out = []
    for t in grid:
        if t > curve.last + 1e-9:
            break
        z = curve.zero(t, mk["comp"])
        f = M.forward_rate(curve, t, t + 0.25, mk["comp"])
        if is_swap(region):
            p = SW.forward_swap(curve, 0, t, SW.tau_of(region))[0] if t >= 1 else None
        else:
            p = M.forward_par(curve, 0, t, mk["freq"]) if region != "BR" and t >= 1 / mk["freq"] else None
        out.append({"years": t, "zero": z * 100 if z is not None else None, "fwd3m": f * 100 if f is not None else None,
                    "par": p * 100 if p is not None else None})
    return out


def sample_dates(dates: list[str], step: str) -> list[str]:
    """The last date of each ISO week (W) or month (M), ascending."""
    keep: dict[str, str] = {}
    for d in sorted(dates):
        dd = date.fromisoformat(d)
        k = f"{dd.isocalendar()[0]}-{dd.isocalendar()[1]:02d}" if step == "W" else d[:7]
        keep[k] = d
    return sorted(keep.values())


def pick_dates(available: list[str], wanted: list[str]) -> list[str | None]:
    return [curves.on_or_before(available, w) for w in wanted]


# ------------------------------------------------------------------ data

def _us_table(years: int) -> tuple[dict, str | None, bool]:
    """Treasury par yields of the last `years` calendar years, tenor sets aligned as in curves._ust_merged."""
    if config.MODE == "fixtures":
        return _fixture_table("US", years), None, False
    y0 = date.today().year
    parts, ing, stale = [], None, False
    for y in range(y0 - max(1, years), y0 + 1):
        t, i, s = curves._ust("nominal", y)
        parts.append(t)
        ing = ing or i
        stale = stale or s
    tenors = parts[-1]["tenors"] or parts[-2]["tenors"]
    labels = [t[0] for t in tenors]
    rows = {}
    for tbl in parts:
        idx = {t[0]: i for i, t in enumerate(tbl["tenors"])}
        for d, v in tbl["rows"].items():
            rows[d] = [v[idx[l]] if l in idx else None for l in labels]
    return {"tenors": tenors, "rows": dict(sorted(rows.items()))}, ing, stale


def _eu_table(years: int, issuers: str = "A") -> tuple[dict, str | None, bool]:
    if config.MODE == "fixtures":
        return _fixture_table("EU", years), None, False
    start = date.today() - timedelta(days=365 * years + 10)
    data, ing, stale = cached(f"fwcm:ecb:{issuers}:{years}", TTL, lambda: ecb.yield_curve(start, issuers))
    tenors = [[k, v] for k, v in ecb.YC_TENORS.items() if k in data]
    days = sorted({d for s in data.values() for d in s})
    return {"tenors": tenors, "rows": {d: [data[k].get(d) for k, _ in tenors] for d in days}}, ing, stale


def _br_table(years: int) -> tuple[dict, str | None, bool]:
    from . import curveanalytics as ca
    from .sources import brapi_futures
    fixture = config.MODE == "fixtures"
    bars = ca._fixture_bars(brapi_futures.term_structure("DI1")["contracts"]) if fixture else ca._stored_di_bars()
    hist = ca.history(bars, use_cache=not fixture)
    cut = (date.today() - timedelta(days=365 * years)).isoformat()
    tenors = [[lbl, du / 252] for du, lbl in ca.VERTICES]
    return {"tenors": tenors, "rows": {h["date"]: h["rates"] for h in hist if h["date"] >= cut}}, None, False


def _fixture_table(region: str, years: int) -> dict:
    tenors = [["3M", 0.25], ["6M", 0.5], ["1Y", 1], ["2Y", 2], ["3Y", 3], ["5Y", 5], ["7Y", 7], ["10Y", 10], ["20Y", 20], ["30Y", 30]]
    base = {"US": 4.0, "EU": 2.4}[region]
    rows, d = {}, date.today() - timedelta(days=365 * max(1, years))
    i = 0
    while d <= date.today():
        if d.weekday() < 5:
            rows[d.isoformat()] = [round(base + 0.35 * y ** 0.5 + 0.2 * ((i % 120) / 120), 4) for _, y in tenors]
            i += 1
        d += timedelta(days=1)
    return {"tenors": tenors, "rows": rows}


def table(region: str, years: int) -> tuple[dict, str | None, bool, str]:
    if is_swap(region):
        t, i, st, _pending = _swap_table(region, max(years, 0.02))
        return t, i, st, SW.SOURCE if config.MODE != "fixtures" else "FIXTURE (sintético)"
    if region == "US":
        t, i, s = _us_table(years)
        return t, i, s, ust.SOURCE
    if region == "EU":
        t, i, s = _eu_table(years)
        return t, i, s, ecb.SOURCE
    t, i, s = _br_table(years)
    return t, i, s, "B3 DI1 (ajustes guardados / stored settlements)"


def curve_on(region: str, tbl: dict, day: str) -> M.Curve:
    vals = tbl["rows"][day]
    if is_swap(region):
        return SW.bootstrap([(y, v) for (_, y), v in zip(tbl["tenors"], vals) if v is not None], SW.tau_of(region))
    if region == "US":
        return us_zero_curve(tbl["tenors"], vals)
    if region == "EU":
        return eu_zero_curve([(y, v) for (_, y), v in zip(tbl["tenors"], vals)])
    return br_zero_curve([(round(y * 252), v) for (_, y), v in zip(tbl["tenors"], vals)])


def _live_br() -> tuple[M.Curve, str | None, dict]:
    c = curves.br_curve()
    vs = [(r["du"], r["rate"]) for r in c["di"]]
    return br_zero_curve(vs), c.get("date"), c["sources"]["DI1"]


def _region(q) -> str:
    region = (q.get("region") or "US").upper()
    if region not in REGIONS and not is_swap(region):
        raise ValueError("region: US, EU, BR, " + ", ".join(SW.CURVES))
    return region


def _int(q, key, default, lo, hi) -> int:
    try:
        return max(lo, min(hi, int(q.get(key) or default)))
    except ValueError:
        raise ValueError(f"{key}: inteiro de {lo} a {hi} / integer from {lo} to {hi}") from None


# ------------------------------------------------------------------ routes

def h_fwcm(q):
    region = _region(q)
    kind = (q.get("kind") or ("zero" if region == "BR" else "par")).lower()
    if kind not in ("par", "zero"):
        raise ValueError("kind: par ou zero / kind: par or zero")
    if is_swap(region):
        sess = SW.latest()
        curve = SW.built_curve(sess, region)
        if curve is None:
            raise LookupError(f"{region}: sem negócios suficientes na sessão / not enough prints in the session")
        day, source, ing, stale = sess["date"], SW.SOURCE if not sess.get("fixture") else "FIXTURE (sintético)", sess.get("ingested_at"), False
    elif region == "BR":
        curve, day, src = _live_br()
        source, ing, stale = src.get("source"), src.get("ingested_at"), src.get("stale")
    else:
        tbl, ing, stale, source = table(region, 0)
        dates = sorted(d for d, v in tbl["rows"].items() if sum(x is not None for x in v) >= 3)
        if not dates:
            raise LookupError(f"{region}: sem curva publicada / no published curve")
        day = dates[-1]
        curve = curve_on(region, tbl, day)
    mk = market(region)
    return {"region": region, "date": day, "kind": "zero" if region == "BR" else kind, "starts": STARTS, "tenors": TENORS,
            "matrix": matrix(curve, region, kind), "curve": curve_table(curve, region), "last_years": curve.last,
            "compounding": COMP_LABEL.get(region, "anual (efetiva)"), "par_freq": mk["freq"], "source": source, "ingested_at": ing,
            "stale": stale, "fixture": config.MODE == "fixtures", "swap": is_swap(region),
            "method": {"pt": "Curva zero: " + {"US": "bootstrap da curva par do Treasury (aproximação linear do par)",
                                                 "EU": "spot Svensson do BCE (composição contínua)",
                                                 "BR": "DI1 flat-forward DU/252"}.get(region, "bootstrap dos swaps negociados no repositório DTCC (perna fixa anual)") + "; sem extrapolação.",
                       "en": "Zero curve: " + {"US": "bootstrap of the Treasury par curve (linear par interpolation)",
                                                 "EU": "ECB Svensson spot (continuous compounding)",
                                                 "BR": "DI1 flat-forward DU/252"}.get(region, "bootstrap of the swaps traded on the DTCC repository (annual fixed leg)") + "; no extrapolation."}}


def h_surface(q):
    region = _region(q)
    years = _int(q, "years", 1, 1, 10 if region in ("US", "EU") else 3 if region == "BR" else 1)
    step = (q.get("step") or "W").upper()
    if step not in ("W", "M", "D"):
        raise ValueError("step: D, W ou M / step: D, W or M")
    pending = 0
    if is_swap(region):
        tbl, ing, stale, pending = _swap_table(region, years)
        source = SW.SOURCE if config.MODE != "fixtures" else "FIXTURE (sintético)"
    else:
        tbl, ing, stale, source = table(region, years)
    cut = (date.today() - timedelta(days=365 * years)).isoformat()
    dates = [d for d, v in tbl["rows"].items() if d >= cut and any(x is not None for x in v)]
    picked = sorted(dates) if step == "D" else sample_dates(dates, step)
    picked = picked[-800:]
    return {"region": region, "years": years, "step": step, "tenors": tbl["tenors"], "dates": picked,
            "values": [tbl["rows"][d] for d in picked], "kind": {"US": "par", "EU": "spot zero", "BR": "DI1 (vértices fixos)"}.get(region, "swap (DTCC)"),
            "source": source, "ingested_at": ing, "stale": stale, "fixture": config.MODE == "fixtures", "pending": pending}


def default_dates(latest: str) -> list[str]:
    d = date.fromisoformat(latest)
    return [latest] + [(d - timedelta(days=n)).isoformat() for n in (30, 182, 365)]


def h_compare(q):
    regions = [r.strip().upper() for r in (q.get("regions") or "").split(",") if r.strip()]
    if regions:
        if any(r not in REGIONS and not is_swap(r) for r in regions) or len(regions) > 6:
            raise ValueError("regions: até 6 de US, EU, BR ou curvas de swap (USD-SOFR…) / up to 6 of US, EU, BR or swap curves")
        series, errors = [], {}
        for r in regions:
            try:
                tbl, ing, stale, source = table(r, 0 if r not in ("BR",) and not is_swap(r) else 1 if r == "BR" else 0.02)
                dates = sorted(d for d, v in tbl["rows"].items() if sum(x is not None for x in v) >= 3)
                day = dates[-1]
                series.append({"label": r, "region": r, "date": day,
                               "points": [{"tenor": lbl, "years": y, "rate": v} for (lbl, y), v in zip(tbl["tenors"], tbl["rows"][day])],
                               "source": source})
            except (SourceError, LookupError, IndexError, ValueError) as e:
                errors[r] = str(e)
        return {"mode": "regions", "series": series, "spreads": spreads(series), "errors": errors, "fetched_at": now_iso()}
    region = _region(q)
    want = [d.strip() for d in (q.get("dates") or "").split(",") if d.strip()][:MAX_DATES]
    for d in want:
        date.fromisoformat(d)
    years = 1
    if want:
        oldest = min(want)
        years = max(1, min(10, (date.today() - date.fromisoformat(oldest)).days // 365 + 1))
    if is_swap(region):
        tbl, ing, stale, source = _swap_dates_table(region, want)
    else:
        tbl, ing, stale, source = table(region, years if region != "BR" else min(years, 3))
    available = sorted(d for d, v in tbl["rows"].items() if any(x is not None for x in v))
    if not available:
        raise LookupError(f"{region}: sem histórico / no history")
    want = want or default_dates(available[-1])
    picked = pick_dates(available, want)
    series = []
    for w, d in zip(want, picked):
        series.append({"label": w, "region": region, "date": d,
                       "points": [{"tenor": lbl, "years": y, "rate": v} for (lbl, y), v in zip(tbl["tenors"], tbl["rows"][d])] if d else []})
    return {"mode": "dates", "region": region, "series": series, "spreads": spreads(series), "source": source,
            "ingested_at": ing, "stale": stale, "fixture": config.MODE == "fixtures"}


def _swap_dates_table(cid: str, want: list[str]) -> tuple[dict, str | None, bool, str]:
    """Stored sessions on or before each wanted date (default dates: latest, 1M, 6M, 1Y back), downloading at most
    one session per wanted date that is not stored yet."""
    last = date.fromisoformat(SW.latest()["date"])
    targets = [date.fromisoformat(w) for w in want] or [last - timedelta(days=n) for n in (0, 30, 182, 365)]
    got = []
    for d in targets:
        for back in SW._weekdays_back(min(d, last), 4):
            s = SW.session_rates(back)
            if s:
                got.append(s)
                break
    src = SW.SOURCE if config.MODE != "fixtures" else "FIXTURE (sintético)"
    return swap_table_from(got, cid), None, False, src


def spreads(series: list[dict]) -> list[dict]:
    """Per later series: bp difference vs the first at the tenors (years) both have."""
    if not series:
        return []
    first = {p["years"]: p["rate"] for p in series[0]["points"]}
    out = []
    for s in series[1:]:
        pts = []
        for p in s["points"]:
            a = first.get(p["years"])
            pts.append({"tenor": p["tenor"], "years": p["years"],
                        "bp": (p["rate"] - a) * 100 if a is not None and p["rate"] is not None else None})
        out.append({"label": s["label"], "vs": series[0]["label"], "points": [p for p in pts if p["years"] in first]})
    return out


ROUTES_GET = [
    (r"^/api/fwcm$", h_fwcm),
    (r"^/api/fwcm/surface$", h_surface),
    (r"^/api/fwcm/compare$", h_compare),
]
