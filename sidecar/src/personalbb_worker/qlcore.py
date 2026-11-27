"""Shared plumbing of the QuantLib pricers (pack "pricing"): pack detection, the Brazilian calendar and DU/252 day
count, and the discount curves the pricers use, built from data the app already has — nothing new is fetched here.

Curves (every pricer answer carries `curve`: name, date, source, day count, interpolation, points):
  di    BRL pré curve from B3 DI1 settlements (curves.br_curve, the CURVE BR vertices). Discount factors
        (1 + r)^(−DU/252) at each vertex, the vertex date = session + DU business days on the national calendar
        (calendar_br, the same calendar BOND/SWAP use), log-linear in DF over Business252 time = flat-forward on
        business days, exactly the interpolation futures.interp_flat_forward uses. No extrapolation is claimed:
        past the last vertex the curve is flat-forward on the last forward (QuantLib extrapolation), flagged.
  ust   USD Treasury curve bootstrapped from the CMT par yields (curves.us_curve, official Treasury CSV): each tenor
        is a par bond (semi-annual coupon = the par yield, price 100, Act/Act ICMA), piecewise log-linear discount.
        CMT yields are constant-maturity fits, so this is an approximation of the Treasury zero curve.
  sofr  there is no free SOFR OIS curve (swaps.py): flat at the latest SOFR fixing (FRED) when a key is set, else
        the user's rate; always labelled as a proxy.
  flat  a flat rate typed by the user (annual compounding; Business252 for BRL, Act/365F for USD).

Third-party code is imported only inside functions, after need("pricing") (tests/test_no_toplevel_deps.py).
"""

import importlib.machinery
from datetime import date, timedelta

from . import calendar_br, config, packs

PRICING, PDF = "pricing", "pdf"
_IMPORTS = {PRICING: "QuantLib", PDF: "pdfplumber"}
_SIZE = {PRICING: {"download": 18, "disk": 60}, PDF: {"download": 9, "disk": 30}}  # shown only until packs.json has the pack
CURVES_BR = ("di", "flat")
CURVES_US = ("ust", "sofr", "flat")


# ------------------------------------------------------------------ packs

def _known(pack: str) -> bool:
    try:
        return pack in packs.manifest()["packs"]
    except (OSError, ValueError, KeyError):
        return False


def have(pack: str) -> bool:
    """Whether the pack is usable. A pack not yet in packs.json (the manifest entry lands separately) counts as present
    only when its module is importable from sys.path (a system install), without importing it."""
    if _known(pack):
        return packs.available(pack)
    try:
        return importlib.machinery.PathFinder.find_spec(_IMPORTS[pack]) is not None
    except (ImportError, ValueError, AttributeError):
        return False


def need(pack: str) -> None:
    """packs.require, or the same PackMissing (HTTP 424 + install card) for a pack the manifest does not list yet."""
    if _known(pack):
        packs.require(pack)
        return
    if not have(pack):
        name = {PRICING: ("Precificação de instrumentos (QuantLib)", "Instrument pricing (QuantLib)"),
                PDF: ("Extração de PDF (pdfplumber)", "PDF extraction (pdfplumber)")}[pack]
        raise packs.PackMissing(pack, _SIZE[pack],
                                f"O pacote “{name[0]}” não está instalado: instale em SOURCES → Packs. / "
                                f"The “{name[1]}” pack is not installed: install it in SOURCES → Packs.")


def ql():
    """The QuantLib module (raises PackMissing without the pack)."""
    need(PRICING)
    import QuantLib  # noqa: PLC0415  (pack "pricing": never at module level)
    return QuantLib


# ------------------------------------------------------------------ dates, calendars, day counts

def qdate(d: date):
    return ql().Date(d.day, d.month, d.year)


def pydate(qd) -> date:
    return date(qd.year(), qd.month(), qd.dayOfMonth())


def iso(qd) -> str:
    return pydate(qd).isoformat()


_BR_CAL = {}


def br_calendar(first: int | None = None, last: int | None = None):
    """A QuantLib calendar with exactly calendar_br's national holidays (ANBIMA), so DU counts agree with BOND/SWAP."""
    Q = ql()
    y0 = first or date.today().year - 3
    y1 = last or date.today().year + 45
    key = (y0, y1)
    if key not in _BR_CAL:
        cal = Q.BespokeCalendar("BR-ANBIMA")
        cal.addWeekend(Q.Saturday)
        cal.addWeekend(Q.Sunday)
        for y in range(y0, y1 + 1):
            for h in calendar_br.holidays(y):
                if h.weekday() < 5:
                    cal.addHoliday(qdate(h))
        _BR_CAL[key] = cal
    return _BR_CAL[key]


def bus252():
    Q = ql()
    return Q.Business252(br_calendar())


def ref_date(d: date | None = None):
    """Set QuantLib's evaluation date and return it."""
    Q = ql()
    qd = qdate(d or date.today())
    Q.Settings.instance().evaluationDate = qd
    return qd


def num(x, default=None) -> float | None:
    if x is None or x == "":
        return default
    v = float(x)
    if v != v or v in (float("inf"), float("-inf")):
        raise ValueError(f"número inválido / invalid number: {x!r}")
    return v


def pdate(s, default: date | None = None) -> date | None:
    if not s:
        return default
    return date.fromisoformat(str(s)[:10])


# ------------------------------------------------------------------ curves

def br_curve_from_points(ref: date, points: list[tuple[int, float]], info: dict | None = None):
    """(handle, info) of the BRL pré curve: points are (DU, rate as a decimal, 252 compounding)."""
    Q = ql()
    pts = sorted({du: r for du, r in points if du and du > 0 and r is not None}.items())
    if not pts:
        raise LookupError("curva DI sem vértices / DI curve has no vertices")
    dates, dfs = [qdate(ref)], [1.0]
    for du, r in pts:
        dates.append(qdate(calendar_br.add_business_days(ref, int(du))))
        dfs.append((1 + r) ** (-du / 252))
    curve = Q.DiscountCurve(dates, dfs, bus252(), br_calendar())
    curve.enableExtrapolation()
    handle = Q.YieldTermStructureHandle(curve)
    handle._pbb_nodes = (dates, dfs, "br")
    meta = {"name": "DI1", "date": ref.isoformat(), "day_count": "DU/252 (Business252, calendário nacional ANBIMA)",
            "interpolation": "flat-forward em dias úteis (log-linear no fator de desconto) / flat-forward on business days",
            "points": len(pts), "last_du": pts[-1][0], "extrapolation": "flat-forward após o último vértice / beyond the last vertex",
            **(info or {})}
    return handle, meta


def us_curve_from_par(ref: date, tenors: list[tuple[float, float]], info: dict | None = None):
    """(handle, info) of a USD curve bootstrapped from par yields: tenors are (years, par yield as a decimal)."""
    Q = ql()
    qref = ref_date(ref)
    cal = Q.UnitedStates(Q.UnitedStates.GovernmentBond)
    helpers, seen = [], set()
    for years, y in sorted(tenors):
        if y is None or years <= 0:
            continue
        # CMT tenors 1M, 1.5M, 2M…: weeks below three months so each tenor gets its own pillar
        per = Q.Period(int(round(years * 52)), Q.Weeks) if years < 0.25 else Q.Period(max(1, int(round(years * 12))), Q.Months)
        mat = cal.advance(qref, per)
        if mat in seen:
            continue
        seen.add(mat)
        sched = Q.Schedule(qref, mat, Q.Period(Q.Semiannual), cal, Q.Unadjusted, Q.Unadjusted,
                           Q.DateGeneration.Backward, False)
        helpers.append(Q.FixedRateBondHelper(Q.QuoteHandle(Q.SimpleQuote(100.0)), 0, 100.0, sched, [y],
                                             Q.ActualActual(Q.ActualActual.ISMA), Q.Unadjusted))
    if not helpers:
        raise LookupError("curva US sem vértices / US curve has no points")
    boot = Q.PiecewiseLogLinearDiscount(qref, helpers, Q.Actual365Fixed())
    boot.enableExtrapolation()
    # Bootstrapped now, while the evaluation date is the curve date, then frozen as plain nodes: the curve no longer
    # depends on the evaluation date (pricing happens on another day) and stays log-linear (the ISDA engine needs it).
    nodes = boot.nodes()
    dates, dfs = [d for d, _ in nodes], [v for _, v in nodes]
    curve = Q.DiscountCurve(dates, dfs, Q.Actual365Fixed())
    curve.enableExtrapolation()
    meta = {"name": "UST", "date": ref.isoformat(), "day_count": "Act/365F (curva); títulos Act/Act ICMA semestrais",
            "interpolation": "bootstrap de par yields CMT, log-linear no desconto / CMT par-yield bootstrap, log-linear discount",
            "points": len(helpers), "approximation": "CMT par yields ≈ curva zero do Tesouro / CMT par yields ≈ Treasury zero curve",
            **(info or {})}
    handle = Q.YieldTermStructureHandle(curve)
    handle._pbb_nodes = (dates, dfs, "us")
    return handle, meta


def flat_curve(ref: date, rate: float, ccy: str = "USD"):
    Q = ql()
    qref = ref_date(ref)
    dc = bus252() if ccy == "BRL" else Q.Actual365Fixed()
    curve = Q.FlatForward(qref, rate, dc, Q.Compounded, Q.Annual)
    meta = {"name": "flat", "date": ref.isoformat(), "rate": rate,
            "day_count": "DU/252" if ccy == "BRL" else "Act/365F", "compounding": "anual / annual",
            "interpolation": "—", "points": 1, "source": "digitada pelo usuário / typed by the user"}
    return Q.YieldTermStructureHandle(curve), meta


def anchored(h, d: date):
    """The curve seen from date d (forwards unchanged): DF_d(t) = DF(t) / DF(d), nodes after d kept. The pricers value
    on the trade / settlement date, the market curve is dated its last session; QuantLib engines want the two equal."""
    Q = ql()
    qd = qdate(d)
    if h.referenceDate() == qd:
        return h
    base = h.discount(qd)
    node = getattr(h, "_pbb_nodes", None)  # node dates / discount factors of a curve built here
    if node:
        dates, dfs, kind = node
        pts = [(x, v / base) for x, v in zip(dates, dfs) if x > qd]
    else:
        kind = "us"
        pts = [(qd + Q.Period(m, Q.Months), h.discount(qd + Q.Period(m, Q.Months)) / base) for m in range(1, 41 * 12 + 1)]
    dates, dfs = [qd] + [x for x, _ in pts], [1.0] + [v for _, v in pts]
    c = Q.DiscountCurve(dates, dfs, bus252(), br_calendar()) if kind == "br" else Q.DiscountCurve(dates, dfs, Q.Actual365Fixed())
    c.enableExtrapolation()
    out = Q.YieldTermStructureHandle(c)
    out._pbb_nodes = (dates, dfs, kind)
    return out


def _di_live() -> tuple[date, list[tuple[int, float]], dict]:
    from . import curves  # lazy: curves pulls the brapi sources
    c = curves.br_curve()
    session = c.get("session") or c.get("date")
    if not session or not c.get("di"):
        raise LookupError("curva DI1 indisponível / DI1 curve unavailable")
    src = (c.get("sources") or {}).get("DI1") or {}
    return (date.fromisoformat(session), [(r["du"], r["rate"] / 100) for r in c["di"]],
            {"source": src.get("source") or "B3 DI1", "ingested_at": src.get("ingested_at"), "stale": src.get("stale"),
             "fixture": c.get("fixture", False)})


def _ust_live() -> tuple[date, list[tuple[float, float]], dict]:
    from . import curves
    c = curves.h_curve({}, "US")
    if not c.get("date") or not c.get("tenors"):
        raise LookupError("curva do Tesouro dos EUA indisponível / US Treasury curve unavailable")
    pts = [(t["years"], t["now"] / 100) for t in c["tenors"] if t.get("now") is not None and t.get("years")]
    return (date.fromisoformat(c["date"]), pts,
            {"source": c.get("source") or "US Treasury", "ingested_at": c.get("ingested_at"), "stale": c.get("stale"),
             "fixture": c.get("fixture", False)})


def _sofr_live() -> tuple[str, float] | None:
    if not config.FRED_API_KEY or config.MODE == "fixtures":
        return None
    from . import store
    from .sources import fred
    store.db()
    obs = [o for o in fred.series("SOFR", 1)["obs"] if o["value"] is not None]
    return (obs[-1]["date"], obs[-1]["value"] / 100) if obs else None


def curve(q: dict, ccy: str, ref: date | None = None):
    """(handle, info, ref date) for a pricer request. q: curve= di|flat (BRL) or ust|sofr|flat (USD); rate= the flat
    rate in % (also the SOFR fallback); curve_date= reference date of a flat curve (default today)."""
    ccy = ccy.upper()
    kind = (q.get("curve") or ("di" if ccy == "BRL" else "ust")).lower()
    allowed = CURVES_BR if ccy == "BRL" else CURVES_US
    if kind not in allowed:
        raise ValueError(f"curve ∈ {list(allowed)} para {ccy}")
    rate = num(q.get("rate"))
    if kind == "flat":
        if rate is None:
            raise ValueError("curva flat precisa de rate= (% a.a.) / flat curve needs rate= (% p.a.)")
        d = ref or pdate(q.get("curve_date"), date.today())
        h, info = flat_curve(d, rate / 100, ccy)
        return h, info, d
    if kind == "di":
        d, pts, meta = _di_live()
        h, info = br_curve_from_points(d, pts, meta)
        h._pbb_points = pts  # the DI1 vertices, for a DV01 that bumps them (SWPM)
        return h, info, d
    if kind == "sofr":
        s = _sofr_live()
        if s is None and rate is None:
            raise LookupError("SOFR indisponível (sem chave FRED): informe rate= / SOFR unavailable (no FRED key): give rate=")
        d = date.today()
        h, info = flat_curve(d, s[1] if s else rate / 100, "USD")
        info.update({"name": "SOFR (proxy flat)", "source": f"FRED SOFR {s[0]}" if s else "digitada / typed",
                     "approximation": "sem curva OIS SOFR gratuita: curva plana na última SOFR / no free SOFR OIS curve: flat at the last SOFR"})
        return h, info, d
    d, pts, meta = _ust_live()
    h, info = us_curve_from_par(d, pts, meta)
    return h, info, d


def shifted(h, ref: date, bp: float = 1.0, years: int = 41):
    """The curve under a parallel shift of `bp` basis points (continuous zero rates), rebuilt as a log-linear discount
    curve on a monthly grid: the ISDA engine only accepts flat-forward-interpolated curves."""
    Q = ql()
    qref = h.referenceDate()
    dates, dfs = [qref], [1.0]
    dc = Q.Actual365Fixed()
    for m in range(1, years * 12 + 1):
        d = qref + Q.Period(m, Q.Months)
        dates.append(d)
        dfs.append(h.discount(d) * pow(2.718281828459045, -bp / 1e4 * dc.yearFraction(qref, d)))
    c = Q.DiscountCurve(dates, dfs, dc)
    c.enableExtrapolation()
    return Q.YieldTermStructureHandle(c)


def zero_table(h, ref: date, years=(0.25, 0.5, 1, 2, 3, 5, 7, 10, 15, 20, 30)) -> list[dict]:
    """Discount factors and annual-compounded zero rates of a curve at a few horizons (for display)."""
    Q = ql()
    out = []
    for y in years:
        d = qdate(ref + timedelta(days=int(round(y * 365.25))))
        try:
            df = h.discount(d)
            z = h.zeroRate(d, Q.Actual365Fixed(), Q.Compounded, Q.Annual).rate()
        except RuntimeError:
            continue
        out.append({"years": y, "date": iso(d), "df": df, "zero": z})
    return out
