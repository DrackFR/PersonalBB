"""Fixed-income math shared by RFR, FWCM, ILBE, COC and ASW (pure functions, stdlib, rates as decimals).

Discount curves
  `Curve` holds nodes (t in years, discount factor) with DF(0) = 1 and interpolates log-linearly in DF, i.e. flat
  continuously-compounded forwards between nodes (the same as B3's flat-forward on DU/252 when t = DU/252). No
  extrapolation: past the last node DF is None.
  Compounding codes: "cont" (e^-rt), "ann" (annual effective, (1+r)^-t — DU/252 for BRL), or an int m (periodic,
  (1+r/m)^-mt — 2 for US Treasury bond-equivalent yields).

Par → zero bootstrap (US Treasury constant-maturity par curve)
  Tenors ≤ 0.5 y are bills: their bond-equivalent yield is used as a semiannual zero rate. From 1 y on the par
  yields are interpolated linearly in maturity on a semiannual grid and each grid point solves
  1 = (c/2)·Σ_{k<n} DF(k/2) + (1 + c/2)·DF(n/2). This approximates the Treasury's own monotone-convex fit; the 1-year
  CMT (a bill yield) is treated as a par yield.

Forwards
  forward_rate: the zero forward between t1 and t2 in the chosen compounding (ann: (DF1/DF2)^(1/τ) − 1).
  forward_par: the par rate of a forward-starting bullet bond / fixed leg paying `freq` times a year,
  (DF(s) − DF(s+T)) / Σ (1/freq)·DF(s + k/freq).

Bonds (flows as [(t years, cash flow)] from settlement; price per the flows' face)
  dirty price at a yield, modified / Macaulay duration, convexity and DV01 by a central ±1 bp bump; horizon return
  decomposed into carry (yield unchanged), roll-down (yield moves along the unchanged curve to the shorter maturity)
  and the shock; Z-spread (additive on the zero rate in the curve's compounding), I-spread, par-par asset-swap spread
  ((PV on the curve − dirty price) / annuity of the float leg) and DV01 hedge ratios, plus the B3 DI1 contract DV01.
"""

import math
from bisect import bisect_left

BP = 1e-4


# ------------------------------------------------------------------ compounding

def df_from_rate(r: float, t: float, comp="ann") -> float:
    if t <= 0:
        return 1.0
    if comp == "cont":
        return math.exp(-r * t)
    if comp == "ann":
        return (1 + r) ** -t
    m = int(comp)
    return (1 + r / m) ** (-m * t)


def rate_from_df(df: float, t: float, comp="ann") -> float | None:
    if t <= 0 or df is None or df <= 0:
        return None
    if comp == "cont":
        return -math.log(df) / t
    if comp == "ann":
        return df ** (-1 / t) - 1
    m = int(comp)
    return m * (df ** (-1 / (m * t)) - 1)


def convert(r: float, t: float, src, dst) -> float | None:
    return rate_from_df(df_from_rate(r, t, src), t, dst)


# ------------------------------------------------------------------ curves

class Curve:
    """Discount curve on nodes (t, DF); log-linear DF interpolation, no extrapolation."""

    def __init__(self, nodes: list[tuple[float, float]]):
        pts = sorted({round(t, 10): df for t, df in nodes if t > 0 and df and df > 0}.items())
        self.t = [0.0] + [t for t, _ in pts]
        self.lndf = [0.0] + [math.log(df) for _, df in pts]

    @property
    def last(self) -> float:
        return self.t[-1]

    def df(self, t: float) -> float | None:
        if t < 0 or t > self.last + 1e-12:
            return None
        if t == 0:
            return 1.0
        i = bisect_left(self.t, t)
        if i < len(self.t) and abs(self.t[i] - t) < 1e-12:
            return math.exp(self.lndf[i])
        t0, t1 = self.t[i - 1], self.t[i]
        w = (t - t0) / (t1 - t0)
        return math.exp(self.lndf[i - 1] + w * (self.lndf[i] - self.lndf[i - 1]))

    def zero(self, t: float, comp="ann") -> float | None:
        d = self.df(t)
        return rate_from_df(d, t, comp) if d is not None else None


def curve_from_zeros(points: list[tuple[float, float]], comp="ann") -> Curve:
    """Curve from (t, zero rate) points in the given compounding."""
    return Curve([(t, df_from_rate(r, t, comp)) for t, r in points if r is not None and t > 0])


def bootstrap_par(points: list[tuple[float, float]], freq: int = 2, bill_max: float = 0.5) -> Curve:
    """Zero curve from par yields [(t years, par)] (see the module docstring). Grid step 1/freq beyond bill_max."""
    pts = sorted((t, r) for t, r in points if r is not None and t > 0)
    if not pts:
        return Curve([])
    nodes = [(t, df_from_rate(r, t, freq)) for t, r in pts if t <= bill_max + 1e-9]
    coupons = [(t, r) for t, r in pts if t > bill_max + 1e-9]
    if not coupons:
        return Curve(nodes)
    ts = [t for t, _ in pts]
    rs = [r for _, r in pts]

    def par_at(t: float) -> float:
        if t <= ts[0]:
            return rs[0]
        i = bisect_left(ts, t)
        if i < len(ts) and abs(ts[i] - t) < 1e-12:
            return rs[i]
        return rs[i - 1] + (rs[i] - rs[i - 1]) * (t - ts[i - 1]) / (ts[i] - ts[i - 1])

    step = 1 / freq
    n_max = int(round(coupons[-1][0] * freq))
    curve = Curve(nodes)
    known: dict[int, float] = {}
    for n in range(1, n_max + 1):
        t = n * step
        if t <= bill_max + 1e-9:
            d = curve.df(t)
            if d is None:  # a grid point inside the bill range not covered by a bill: interpolate the par as a zero
                d = df_from_rate(par_at(t), t, freq)
            known[n] = d
            continue
        c = par_at(t)
        s = sum(known[k] for k in range(1, n))
        known[n] = (1 - c / freq * s) / (1 + c / freq)
    return Curve(nodes + [(k * step, d) for k, d in known.items() if k * step > bill_max + 1e-9])


def forward_rate(curve: Curve, t1: float, t2: float, comp="ann") -> float | None:
    if t2 <= t1:
        return None
    d1, d2 = curve.df(t1), curve.df(t2)
    if d1 is None or d2 is None:
        return None
    return rate_from_df(d2 / d1, t2 - t1, comp)


def forward_par(curve: Curve, start: float, tenor: float, freq: int) -> float | None:
    n = int(round(tenor * freq))
    if n <= 0:
        return None
    ds, de = curve.df(start), curve.df(start + tenor)
    if ds is None or de is None:
        return None
    ann = 0.0
    for k in range(1, n + 1):
        d = curve.df(start + k / freq)
        if d is None:
            return None
        ann += d / freq
    return (ds - de) / ann


def forward_matrix(curve: Curve, starts: list[float], tenors: list[float], kind: str = "zero", comp="ann",
                   freq: int = 1) -> list[list[float | None]]:
    """rows = starts, columns = tenors. kind "zero": forward_rate in `comp`; "par": forward_par with `freq`."""
    out = []
    for s in starts:
        row = []
        for t in tenors:
            row.append(forward_par(curve, s, t, freq) if kind == "par" else forward_rate(curve, s, s + t, comp))
        out.append(row)
    return out


# ------------------------------------------------------------------ bonds

def bullet_flows(years: float, coupon: float, freq: int, face: float = 100.0) -> list[tuple[float, float]]:
    """Fixed-coupon bullet from settlement: coupon dates counted back from maturity every 1/freq years."""
    if years <= 0:
        return []
    out = []
    t = years
    while t > 1e-9:
        out.append((t, face * coupon / freq))
        t -= 1 / freq
    out.sort()
    out[-1] = (out[-1][0], out[-1][1] + face)
    return out


def accrued(years: float, coupon: float, freq: int, face: float = 100.0) -> float:
    """Accrued coupon at settlement: the elapsed share of the current period."""
    if coupon == 0 or years <= 0:
        return 0.0
    period = 1 / freq
    left = years % period
    if left < 1e-9:
        return 0.0
    return face * coupon / freq * (1 - left / period)


def price(flows: list[tuple[float, float]], y: float, comp="ann") -> float:
    return sum(cf * df_from_rate(y, t, comp) for t, cf in flows if t > 0)


def risk(flows: list[tuple[float, float]], y: float, comp="ann") -> dict:
    """Dirty price, modified and Macaulay duration, convexity and DV01 (per the flows' face) by ±1 bp."""
    p = price(flows, y, comp)
    up, dn = price(flows, y + BP, comp), price(flows, y - BP, comp)
    mod = (dn - up) / (2 * BP * p) if p else None
    conv = (up + dn - 2 * p) / (p * BP * BP) if p else None
    if mod is None:
        mac = None
    elif comp == "cont":
        mac = mod
    elif comp == "ann":
        mac = mod * (1 + y)
    else:
        mac = mod * (1 + y / int(comp))
    return {"price": p, "modified": mod, "macaulay": mac, "convexity": conv, "dv01": (dn - up) / 2}


def yield_from_price(flows: list[tuple[float, float]], target: float, comp="ann", lo: float = -0.5,
                     hi: float = 2.0) -> float | None:
    if not flows or target <= 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        if price(flows, mid, comp) > target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def shift(flows: list[tuple[float, float]], h: float) -> list[tuple[float, float]]:
    return [(t - h, cf) for t, cf in flows if t - h > 1e-9]


def horizon(flows: list[tuple[float, float]], y0: float, y_roll: float, y_end: float, h: float, fin_factor: float,
            comp="ann", reinvest: float | None = None) -> dict:
    """Return over a horizon h (years, same clock as the flows) per the flows' face.

    y0     yield today; y_roll the yield at the horizon if the curve does not move (its value at the shorter
    maturity); y_end the yield at the horizon after the shock. fin_factor = growth of 1 unit of cash over h at the
    financing rate (carry is net of financing the dirty price). Coupons paid inside h are reinvested at `reinvest`
    (annual effective, default: no reinvestment)."""
    p0 = price(flows, y0, comp)
    paid = [(t, cf) for t, cf in flows if 0 < t <= h + 1e-9]
    coupons = sum(cf * ((1 + reinvest) ** (h - t) if reinvest is not None else 1.0) for t, cf in paid)
    rest = shift(flows, h)
    p_carry = price(rest, y0, comp)
    p_roll = price(rest, y_roll, comp)
    p_end = price(rest, y_end, comp)
    fin = p0 * (fin_factor - 1)
    carry = p_carry + coupons - p0 - fin
    roll = p_roll - p_carry
    shock = p_end - p_roll
    total = carry + roll + shock
    return {"p0": p0, "p_end": p_end, "coupons": coupons, "financing": fin, "carry": carry, "roll": roll,
            "shock": shock, "total": total, "total_pct": total / p0 * 100 if p0 else None}


def z_spread(flows: list[tuple[float, float]], curve: Curve, dirty: float, comp="ann") -> float | None:
    """s with Σ cf · DF_s(t) = dirty, DF_s(t) the curve's zero rate in `comp` plus s. None past the curve's end."""
    zs = []
    for t, cf in flows:
        z = curve.zero(t, comp)
        if z is None:
            return None
        zs.append((t, cf, z))
    if not zs or dirty <= 0:
        return None

    def pv(s):
        return sum(cf * df_from_rate(z + s, t, comp) for t, cf, z in zs)

    lo, hi = -0.5, 1.0
    for _ in range(200):
        mid = (lo + hi) / 2
        if pv(mid) > dirty:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def i_spread(y: float, curve_rate_at_maturity: float | None) -> float | None:
    return y - curve_rate_at_maturity if curve_rate_at_maturity is not None else None


def asw_par(flows: list[tuple[float, float]], curve: Curve, dirty: float, face: float = 100.0,
            float_freq: int = 1) -> float | None:
    """Par-par asset-swap spread (decimal): (PV of the bond's flows on the curve − dirty) / (face · annuity), the
    float-leg annuity on a schedule every 1/float_freq years counted back from maturity."""
    if not flows:
        return None
    pv = 0.0
    for t, cf in flows:
        d = curve.df(t)
        if d is None:
            return None
        pv += cf * d
    mat = flows[-1][0]
    ann, t, prev = 0.0, mat, None
    pts = []
    while t > 1e-9:
        pts.append(t)
        t -= 1 / float_freq
    pts.sort()
    prev = 0.0
    for t in pts:
        d = curve.df(t)
        if d is None:
            return None
        ann += (t - prev) * d
        prev = t
    return (pv - dirty) / (face * ann) if ann else None


def hedge_ratio(dv01_position: float, dv01_hedge: float) -> float | None:
    """Units of the hedge that offset the position's DV01 (sign: sell when the position is long duration)."""
    return dv01_position / dv01_hedge if dv01_hedge else None


def di1_pu(rate: float, du: int) -> float:
    """B3 DI1 contract PU (R$, face R$ 100,000 at expiry) at an annual DU/252 rate."""
    return 100000.0 / (1 + rate) ** (du / 252)


def di1_dv01(rate: float, du: int) -> float:
    """R$ change of one DI1 contract's PU for 1 bp in its rate: PU · (DU/252) / (1 + r) · 1e-4."""
    return di1_pu(rate, du) * (du / 252) / (1 + rate) * BP


# ------------------------------------------------------------------ overnight compounding

def compounded_average(fixings: list[tuple[str, float]], start: str, end: str, basis: int) -> dict | None:
    """Compounded-in-arrears average of an overnight rate over [start, end) (ISO days), each fixing applying until
    the next fixing date (weekends and holidays take the previous fixing): R = (Π(1 + r_i·d_i/basis) − 1)·basis/D,
    D the calendar days. Fixings in % a.a. sorted by day; the first must be on or before `start`."""
    from datetime import date
    s, e = date.fromisoformat(start), date.fromisoformat(end)
    days = (e - s).days
    if days <= 0:
        return None
    idx = [i for i, (d, _) in enumerate(fixings) if d <= start]
    if not idx:
        return None
    i = idx[-1]
    factor, cur, used = 1.0, s, 0
    while cur < e:
        rate = fixings[i][1]
        nxt = date.fromisoformat(fixings[i + 1][0]) if i + 1 < len(fixings) else e
        stop = min(nxt, e)
        d = (stop - cur).days
        if d > 0:
            factor *= 1 + rate / 100 * d / basis
            used += 1
        cur = stop
        i += 1
        if i >= len(fixings) and cur < e:
            return None
    return {"rate": (factor - 1) * basis / days * 100, "factor": factor, "days": days, "fixings": used}


def compounded_bd(fixings: list[tuple[str, float]], start: str, end: str) -> dict | None:
    """CDI-style: Π over the business-day fixings in [start, end) of (1 + r_i)^(1/252), annualized on 252 business
    days: (Π)^(252/n) − 1. Fixings in % a.a. (annual effective, DU/252)."""
    use = [r for d, r in fixings if start <= d < end]
    if not use:
        return None
    factor = 1.0
    for r in use:
        factor *= (1 + r / 100) ** (1 / 252)
    return {"rate": (factor ** (252 / len(use)) - 1) * 100, "factor": factor, "days": len(use), "fixings": len(use)}
