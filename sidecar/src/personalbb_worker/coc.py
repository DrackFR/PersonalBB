"""COC: bond carry & roll-down, horizon scenarios (HZ1), duration / convexity / DV01 (DURA / CVXA), hedge ratios
(PDH1 / FIHG), yield history (GY) and spreads to the curve (ASW: Z-spread, I-spread, par-par asset swap).

BR  Tesouro prefixados (LTN, NTN-F) of the latest Tesouro Transparente session (keyless, STN): PU at the published buy
    rate (bonds.price, DU/252 on the ANBIMA calendar, settlement = the file's base date), DV01 per title (R$), Macaulay /
    modified duration, convexity (±1 bp), against the B3 DI1 curve (curves.br_curve; else the B3 swap PRE curve, keyless):
      Z-spread  s with Σ CF·(1 + z_DI(t) + s)^(−t) = PU (t = DU/252), I-spread = rate − DI zero at maturity,
      ASW       par-par: (PV of the flows on the DI curve − PU) / (1000 · Σ DF of an annual schedule) — a convention,
                not a quoted B3 product.
      Carry / roll over the horizon (h in DU): financing at the DI-implied CDI for the horizon (1/DF(h)); roll keeps the
                title's spread to DI constant, so its yield moves by DI(T−h) − DI(T); carry = return if the yield is
                unchanged, net of financing the PU.
      Hedge     DI1 contracts per 1,000 titles: DV01(1,000 titles) / DV01(one DI1 contract) on the DI1 maturity closest
                to the title's (PU = 100,000/(1+r)^(DU/252)). Selling DI1 rate = buying PU — the sign is in the label.
    IPCA+ titles get risk only (their carry depends on the inflation accrual: see ILBE).
US  Par bonds at the Treasury constant-maturity tenors (coupon = par yield, price 100, semiannual): FedInvest
    end-of-day prices of individual Treasuries refuse automated clients (HTTP 403), so the curve itself is the universe.
    Roll along the par curve (linear in maturity), financing at the latest SOFR (ACT/360, simple), hedge ratio vs the
    10-year par bond. No Z/ASW: a par bond on its own curve has none, and there is no free SOFR swap curve.
Scenarios (HZ1): parallel −100 … +100 bp, bull/bear steepener and flattener (±25 bp at ≤ 2 years, ∓25 bp at ≥ 10 years,
linear between), applied at the bond's remaining maturity on top of the roll-down.
"""

from datetime import date, timedelta

from . import bonds, config, curves, ratesmath as M, swaps
from .calendar_br import business_days
from .net import SourceError, now_iso
from .sources import tesouro_transparente as tt

US_TENORS = (1, 2, 3, 5, 7, 10, 20, 30)
HORIZONS = (1, 3, 6, 12)  # months
SCENARIOS = [("P-100", -100, 0), ("P-50", -50, 0), ("P-25", -25, 0), ("P0", 0, 0), ("P+25", 25, 0), ("P+50", 50, 0),
             ("P+100", 100, 0), ("STEEP", 0, 1), ("FLAT", 0, -1), ("BEARSTEEP", 25, 1), ("BULLFLAT", -25, -1)]


# ------------------------------------------------------------------ pure

def twist_bp(years: float, sign: int, size: float = 25.0, short: float = 2.0, long: float = 10.0) -> float:
    """Steepener (sign +1): −size bp at ≤ short, +size at ≥ long, linear between; flattener (−1) the reverse."""
    if sign == 0:
        return 0.0
    if years <= short:
        x = -size
    elif years >= long:
        x = size
    else:
        x = -size + 2 * size * (years - short) / (long - short)
    return sign * x


def scenario_shock(years: float, parallel: float, twist: int) -> float:
    return (parallel + twist_bp(years, twist)) / 1e4


def br_flows(kind: str, maturity: date, settle: date) -> list[tuple[float, float]]:
    fl = bonds._flows(kind, maturity, settle)
    dus = bonds._dus(settle, tuple(d for d, _ in fl))
    return [(du / 252, cf) for (_, cf), du in zip(fl, dus)]


def nearest_di(di: list[dict], du: int) -> dict | None:
    return min(di, key=lambda r: abs(r["du"] - du)) if di else None


def analyse(flows: list[tuple[float, float]], y: float, curve: M.Curve | None, comp, h: float, fin_factor: float,
            y_curve_now: float | None, y_curve_roll: float | None, face: float, reinvest: float | None = None) -> dict:
    """Risk, carry / roll, scenarios and spreads of one bond (rates decimal, h in the flows' years). Coupons paid inside
    the horizon are reinvested at `reinvest` (annual effective; the financing rate)."""
    r = M.risk(flows, y, comp)
    out = {"price": r["price"], "modified": r["modified"], "macaulay": r["macaulay"], "convexity": r["convexity"],
           "dv01": r["dv01"]}
    mat = flows[-1][0]
    y_roll = y + (y_curve_roll - y_curve_now) if y_curve_now is not None and y_curve_roll is not None else None
    if y_roll is not None and mat > h:
        hz = M.horizon(flows, y, y_roll, y_roll, h, fin_factor, comp, reinvest)
        dv = r["dv01"] or None
        out.update(carry=hz["carry"], roll=hz["roll"], carry_roll=hz["carry"] + hz["roll"],
                   carry_bp=hz["carry"] / dv if dv else None, roll_bp=hz["roll"] / dv if dv else None,
                   total_pct=hz["total_pct"], y_roll=y_roll)
        sc = {}
        for name, par, tw in SCENARIOS:
            s = M.horizon(flows, y, y_roll, y_roll + scenario_shock(mat - h, par, tw), h, fin_factor, comp, reinvest)
            sc[name] = s["total_pct"]
        out["scenarios"] = sc
    else:
        out.update(carry=None, roll=None, carry_roll=None, carry_bp=None, roll_bp=None, total_pct=None, y_roll=None, scenarios=None)
    if curve is not None:
        out["z_spread_bp"] = (lambda z: z * 1e4 if z is not None else None)(M.z_spread(flows, curve, r["price"], comp))
        zc = curve.zero(mat, comp)
        out["i_spread_bp"] = (y - zc) * 1e4 if zc is not None else None
        a = M.asw_par(flows, curve, r["price"], face=face, float_freq=1)
        out["asw_bp"] = a * 1e4 if a is not None else None
    return out


# ------------------------------------------------------------------ BR

def _br_curve() -> tuple[list[dict], M.Curve, str, str | None]:
    """DI1 vertices (du, rate %, symbol) and curve; falls back to the B3 swap PRE curve."""
    try:
        c = curves.br_curve()
        di = [{"du": r["du"], "rate": r["rate"], "symbol": r["symbol"]} for r in c["di"] if r.get("rate") is not None]
        if len(di) >= 3:
            return di, M.curve_from_zeros([(r["du"] / 252, r["rate"] / 100) for r in di], "ann"), "B3 DI1", c.get("date")
    except (SourceError, LookupError, ValueError, KeyError):
        pass
    f = swaps.latest(date.today())
    if not f:
        raise LookupError("sem curva DI1 nem arquivo de swaps da B3 / no DI1 curve nor B3 swap file")
    pre = f["curves"]["PRE"]
    di = [{"du": du, "rate": r, "symbol": None} for _, du, r in pre if du > 0]
    return di, M.curve_from_zeros([(r["du"] / 252, r["rate"] / 100) for r in di], "ann"), swaps.SOURCE, f["date"]


def br(months: int) -> dict:
    data = tt.titles()
    titles = data["titles"]
    last = max((d for t in titles.values() if t["kind"] in ("LTN", "NTN-F") for d in t["rows"]), default=None)
    if not last:
        raise LookupError("Tesouro Transparente: sem prefixados / no prefixed titles")
    settle = date.fromisoformat(last)
    di, curve, curve_src, curve_date = _br_curve()
    hd = round(21 * months)
    h = hd / 252
    df_h = curve.df(h)
    fin = 1 / df_h if df_h else None
    rows = []
    for slug, t in titles.items():
        if t["kind"] not in ("LTN", "NTN-F", "NTN-B", "NTN-B-P") or t["maturity"] <= last or last not in t["rows"]:
            continue
        rate = t["rows"][last][0]
        if rate is None:
            continue
        mat = date.fromisoformat(t["maturity"])
        y = rate / 100
        flows = br_flows(t["kind"], mat, settle)
        if not flows:
            continue
        T = flows[-1][0]
        nominal = t["kind"] in ("LTN", "NTN-F")
        row = {"symbol": slug, "name": t["name"], "kind": t["kind"], "maturity": t["maturity"], "du": round(T * 252),
               "rate": rate, "face": 1000 if nominal else 100, "unit": "R$" if nominal else "% VNA"}
        if nominal:
            zc_now, zc_roll = curve.zero(T, "ann"), curve.zero(T - h, "ann") if T > h else None
            a = analyse(flows, y, curve, "ann", h, fin or 1.0, zc_now, zc_roll, 1000.0,
                        fin ** (1 / h) - 1 if fin and h else None)
            n = nearest_di(di, row["du"])
            if n and n.get("rate") is not None:
                dv = M.di1_dv01(n["rate"] / 100, n["du"])
                row["hedge"] = {"contract": n.get("symbol"), "du": n["du"], "di_rate": n["rate"], "dv01_contract": dv,
                                "contracts_per_1000": M.hedge_ratio(1000 * a["dv01"], dv)}
            row["di_at_maturity"] = zc_now * 100 if zc_now is not None else None
        else:
            a = analyse(flows, y, None, "ann", h, 1.0, None, None, 100.0)
        row.update(a)
        rows.append(row)
    rows.sort(key=lambda r: (r["kind"] not in ("LTN", "NTN-F"), r["maturity"]))
    return {"market": "BR", "date": last, "settle": last, "horizon_months": months, "horizon_du": hd,
            "financing": {"rate": (fin ** (1 / h) - 1) * 100 if fin and h else None, "label": "CDI implícito no DI1 para o horizonte"},
            "curve": {"source": curve_src, "date": curve_date}, "rows": rows, "source": data["meta"]["source"],
            "url": data["meta"].get("url"), "fixture": data.get("fixture", False)}


# ------------------------------------------------------------------ US

def us(months: int) -> dict:
    c = curves.h_curve({}, "US")
    pts = [(t["years"], t["now"] / 100) for t in c["tenors"] if t.get("years") and t.get("now") is not None]
    if len(pts) < 4:
        raise LookupError("US: curva par incompleta / incomplete par curve")
    ts, ys = [p[0] for p in pts], [p[1] for p in pts]

    def par_at(t):
        if t <= ts[0]:
            return ys[0]
        for (t0, y0), (t1, y1) in zip(pts, pts[1:]):
            if t <= t1:
                return y0 + (y1 - y0) * (t - t0) / (t1 - t0)
        return None

    h = months / 12
    sofr = None
    try:
        from . import rfr
        r = rfr.row("SOFR")
        sofr = r.get("last")
    except (SourceError, LookupError, ValueError, KeyError):
        pass
    fin = 1 + (sofr / 100) * h * 365.25 / 360 if sofr is not None else 1.0
    rows = []
    ten = None
    for T in US_TENORS:
        y = par_at(T)
        if y is None:
            continue
        flows = M.bullet_flows(T, y, 2)
        a = analyse(flows, y, None, 2, h, fin, y, par_at(T - h) if T > h else None, 100.0,
                    (1 + sofr / 100 / 360) ** 365.25 - 1 if sofr is not None else None)
        row = {"symbol": f"UST{T}Y", "name": f"Treasury par {T}Y", "kind": "PAR", "years": T, "rate": y * 100, "coupon": y * 100,
               "face": 100, "unit": "US$ / 100", **a}
        rows.append(row)
        if T == 10:
            ten = row
    for row in rows:
        row["hedge"] = {"vs": "UST10Y", "ratio": M.hedge_ratio(row["dv01"], ten["dv01"]) if ten else None}
    return {"market": "US", "date": c.get("date"), "horizon_months": months,
            "financing": {"rate": sofr, "label": "SOFR (último fixing, ACT/360)" if sofr is not None else "sem SOFR: sem custo de carregamento"},
            "curve": {"source": c.get("source"), "date": c.get("date")}, "rows": rows, "source": c.get("source"),
            "url": c.get("url"), "fixture": c.get("fixture", False)}


# ------------------------------------------------------------------ routes

def _months(q) -> int:
    try:
        m = int(q.get("months") or 3)
    except ValueError:
        raise ValueError("months: 1, 3, 6 ou 12 / months: 1, 3, 6 or 12") from None
    if m not in HORIZONS:
        raise ValueError("months: 1, 3, 6 ou 12 / months: 1, 3, 6 or 12")
    return m


def h_coc(q):
    market = (q.get("market") or "BR").upper()
    months = _months(q)
    if market == "BR":
        out = br(months)
    elif market == "US":
        out = us(months)
    else:
        raise ValueError("market: BR ou US / market: BR or US")
    out["scenarios"] = [{"id": n, "parallel_bp": p, "twist": t} for n, p, t in SCENARIOS]
    out["fetched_at"] = now_iso()
    return out


def h_history(q):
    """GY: yield history of one Tesouro title (Tesouro Transparente, buy rate) or one US par tenor (Treasury CSV)."""
    market = (q.get("market") or "BR").upper()
    try:
        years = max(1, min(20, int(q.get("years") or 3)))
    except ValueError:
        raise ValueError("years: 1 a 20 / years: 1 to 20") from None
    cut = (date.today() - timedelta(days=365 * years)).isoformat()
    if market == "BR":
        sym = (q.get("symbol") or "").strip().lower()
        data = tt.titles()
        t = data["titles"].get(sym)
        if not t:
            raise LookupError(f"título {sym!r} não encontrado / title {sym!r} not found")
        pts = [{"date": d, "value": r[0]} for d, r in sorted(t["rows"].items()) if d >= cut and r[0] is not None]
        return {"market": "BR", "symbol": sym, "name": t["name"], "maturity": t["maturity"], "points": pts,
                "source": data["meta"]["source"], "url": data["meta"].get("url")}
    if market == "US":
        try:
            T = float(q.get("tenor") or 10)
        except ValueError:
            raise ValueError("tenor: anos / tenor: years") from None
        from . import fwcm
        tbl, ing, stale, source = fwcm.table("US", years)
        idx = next((i for i, (_, y) in enumerate(tbl["tenors"]) if y == T), None)
        if idx is None:
            raise LookupError(f"prazo {T} não publicado / tenor {T} not published")
        pts = [{"date": d, "value": v[idx]} for d, v in tbl["rows"].items() if d >= cut and v[idx] is not None]
        return {"market": "US", "symbol": f"UST{T:g}Y", "name": f"Treasury par {T:g}Y", "points": pts, "source": source,
                "ingested_at": ing, "stale": stale}
    raise ValueError("market: BR ou US / market: BR or US")


ROUTES_GET = [(r"^/api/coc$", h_coc), (r"^/api/coc/history$", h_history)]
