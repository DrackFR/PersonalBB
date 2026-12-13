"""OAS1 / AOAS / OASD / FIBC: option-adjusted spread of callable and putable bonds on our own curves (stdlib).

Model  Hull-White one-factor short rate on a trinomial tree (Hull & White 1994 construction): x = r − α(t) moves on a
       grid dx = σ√(3Δt) with mean reversion a; α(t) is fitted by forward induction so that the tree reprices the
       curve's discount factors exactly. σ is the absolute (normal) short-rate volatility, a the mean reversion.
Curves US: zero curve bootstrapped from the Treasury par curve (curves.h_curve "US", Treasury CSV), clock ACT/365.25.
       BR: B3 DI1 zero curve (coc._br_curve; fallback B3 swap PRE), clock DU/252 on the ANBIMA calendar. Beyond the
       last node the curve is extrapolated at its last zero rate (flagged in `assumptions`).
Bond   fixed coupon (US: c/freq per period; BR: (1+c)^(1/freq) − 1 per period, the NTN-F convention), face 100, flows
       counted back from maturity. Calls / puts: "YYYY-MM-DD:price,…" (clean, per 100). Bermudan = exercisable on the
       listed dates; American = from the first date on every tree step at the price of the latest listed date. At an
       exercise step the issuer pays (or the holder receives) the clean price plus the accrued coupon.
OAS    constant spread s added to every short rate when discounting (continuous compounding) so that the tree value
       equals the dirty market price. Option value = straight bond at the same OAS − callable bond. OAD / OAC: curve
       shifted ±25 bp in parallel with the OAS held fixed. Z-spread: the straight flows (to maturity) at the market price.
FIBC   yield to each call date (redemption at the call price) and to maturity from the same price; yield-to-worst.
σ      default from the history of the 2-year yield (US: Treasury par 2Y; BR: the Tesouro prefixado closest to 2 years):
       stdev of daily changes × √252, the market's normal vol — an estimate, not an implied swaption vol (no free
       swaption surface). The user can override it; the answer lists the OAS for 0.5σ … 2σ.
Limits no swaption calibration, no credit curve (the OAS carries credit + liquidity), no sinking funds or make-whole calls.
"""

import math
import statistics
from datetime import date, timedelta

from . import bonds, config, curves, ratesmath as M
from .calendar_br import business_days
from .net import SourceError, now_iso

DEFAULT_SIGMA = {"US": 0.010, "BR": 0.015}
DEFAULT_A = 0.03
STEPS_PER_YEAR = 24
MAX_STEPS = 360
VOL_GRID = (0.5, 0.75, 1.0, 1.5, 2.0)
OAS_GRID_BP = (-100, -50, 0, 50, 100, 200, 300)
SHIFT = 0.0025  # OAD / OAC bump


# ------------------------------------------------------------------ curve helpers (pure)

def df_fn(curve: M.Curve, shift: float = 0.0):
    """t -> DF on the curve (log-linear), flat-zero extrapolation beyond the last node, times exp(−shift·t)."""
    last = curve.last
    z_last = -math.log(curve.df(last)) / last if last > 0 else 0.0

    def f(t: float) -> float:
        if t <= 0:
            return 1.0
        d = curve.df(t) if t <= last else math.exp(-z_last * t)
        return d * math.exp(-shift * t)
    return f


# ------------------------------------------------------------------ Hull-White trinomial tree (pure)

class HWTree:
    """Hull-White 1F trinomial tree fitted to `df` (t -> discount factor) on n steps of dt."""

    def __init__(self, df, horizon: float, steps: int, a: float, sigma: float):
        self.n, self.dt = steps, horizon / steps
        dt = self.dt
        self.a, self.sigma = max(a, 1e-6), max(sigma, 1e-6)
        self.dx = self.sigma * math.sqrt(3 * dt)
        mm = -self.a * dt
        self.jmax = max(1, math.ceil(0.184 / (self.a * dt)))
        # branching per j: (k_up_target_offset, pu, pm, pd) with targets k+1, k, k-1 around k
        self.branch: dict[int, tuple[int, float, float, float]] = {}
        for j in range(-self.jmax, self.jmax + 1):
            j2m2 = j * j * mm * mm
            if j == self.jmax:
                self.branch[j] = (j - 1, 7 / 6 + (j2m2 + 3 * j * mm) / 2, -1 / 3 - j2m2 - 2 * j * mm, 1 / 6 + (j2m2 + j * mm) / 2)
            elif j == -self.jmax:
                self.branch[j] = (j + 1, 1 / 6 + (j2m2 - j * mm) / 2, -1 / 3 - j2m2 + 2 * j * mm, 7 / 6 + (j2m2 - 3 * j * mm) / 2)
            else:
                self.branch[j] = (j, 1 / 6 + (j2m2 + j * mm) / 2, 2 / 3 - j2m2, 1 / 6 + (j2m2 - j * mm) / 2)
        # forward induction: alpha per step
        self.alpha: list[float] = []
        q = {0: 1.0}
        for m in range(steps):
            s = sum(qj * math.exp(-j * self.dx * dt) for j, qj in q.items())
            p_next = df((m + 1) * dt)
            alpha = (math.log(s) - math.log(p_next)) / dt
            self.alpha.append(alpha)
            nq: dict[int, float] = {}
            for j, qj in q.items():
                k, pu, pm, pd = self.branch[j]
                w = qj * math.exp(-(alpha + j * self.dx) * dt)
                nq[k + 1] = nq.get(k + 1, 0.0) + w * pu
                nq[k] = nq.get(k, 0.0) + w * pm
                nq[k - 1] = nq.get(k - 1, 0.0) + w * pd
            q = nq

    def width(self, m: int) -> int:
        return min(m, self.jmax)

    def price(self, cash: dict[int, float], terminal: float, oas: float = 0.0,
              exercise: dict[int, tuple[float | None, float | None]] | None = None) -> float:
        """Value at step 0 of: `terminal` at step n, `cash` paid at steps (after any exercise), exercise[m] =
        (call strike or None, put strike or None) in dirty terms excluding the cash of step m."""
        dt = self.dt
        exercise = exercise or {}
        w = self.width(self.n)
        v = {j: terminal for j in range(-w, w + 1)}
        for m in range(self.n - 1, -1, -1):
            w = self.width(m)
            alpha = self.alpha[m]
            nv = {}
            for j in range(-w, w + 1):
                k, pu, pm, pd = self.branch[j]
                cont = pu * v[k + 1] + pm * v[k] + pd * v[k - 1]
                nv[j] = cont * math.exp(-(alpha + j * self.dx + oas) * dt)
            ex = exercise.get(m)
            if ex and m > 0:
                call, put = ex
                for j in nv:
                    if call is not None and nv[j] > call:
                        nv[j] = call
                    if put is not None and nv[j] < put:
                        nv[j] = put
            c = cash.get(m)
            if c and m > 0:
                for j in nv:
                    nv[j] += c
            v = nv
        return v[0]


# ------------------------------------------------------------------ bond description (pure)

def parse_schedule(spec: str | None) -> list[tuple[date, float]]:
    """'2028-06-15:100,2029-06-15:100' -> [(date, price)] sorted; a bare date means 100."""
    out = []
    for part in (spec or "").replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        d, _, p = part.partition(":")
        try:
            out.append((date.fromisoformat(d.strip()), float(p) if p.strip() else 100.0))
        except ValueError:
            raise ValueError(f"data/preço inválido em {part!r} (use AAAA-MM-DD:preço) / bad date/price in {part!r} "
                             f"(use YYYY-MM-DD:price)") from None
    return sorted(out)


def coupon_dates(maturity: date, settle: date, freq: int) -> tuple[list[date], date]:
    """Coupon dates after settle counted back from maturity, and the previous coupon date (accrual start)."""
    months = 12 // freq
    out, d = [], maturity
    while d > settle:
        out.append(d)
        d = bonds._add_months(d, -months)
    return sorted(out), d


class Clock:
    """Year fraction from settlement: ACT/365.25 (US) or DU/252 (BR)."""

    def __init__(self, market: str, settle: date):
        self.market, self.settle = market, settle

    def t(self, d: date) -> float:
        if d <= self.settle:
            return 0.0
        if self.market == "BR":
            return business_days(self.settle, d) / 252
        return (d - self.settle).days / 365.25


def coupon_amount(market: str, coupon: float, freq: int) -> float:
    return 100 * ((1 + coupon) ** (1 / freq) - 1) if market == "BR" else 100 * coupon / freq


def describe(market: str, coupon: float, maturity: date, settle: date, freq: int) -> dict:
    """Flows [(date, t, cf)], accrued at settle and an accrued(t) function (linear inside each period)."""
    clk = Clock(market, settle)
    ds, prev = coupon_dates(maturity, settle, freq)
    c = coupon_amount(market, coupon, freq)
    flows = [(d, clk.t(d), c + (100.0 if d == maturity else 0.0)) for d in ds]
    starts = [prev] + ds[:-1]
    periods = [(clk.t(s) if s > settle else -_back(market, s, settle), clk.t(e)) for s, e in zip(starts, ds)]

    def accrued(t: float) -> float:
        for t0, t1 in periods:
            if t0 - 1e-12 <= t < t1 - 1e-12:
                return c * (t - t0) / (t1 - t0) if t1 > t0 else 0.0
        return 0.0
    return {"flows": flows, "coupon_amount": c, "accrued0": accrued(0.0), "accrued": accrued, "clock": clk}


def _back(market: str, start: date, settle: date) -> float:
    """Year fraction from an accrual start before settlement up to settlement (positive)."""
    if market == "BR":
        return business_days(start, settle) / 252
    return (settle - start).days / 365.25


def build_exercise(market: str, desc: dict, tree: HWTree, calls: list[tuple[date, float]],
                   puts: list[tuple[date, float]], style: str) -> dict[int, tuple[float | None, float | None]]:
    """Step -> (call dirty strike, put dirty strike) excluding the coupon of that step."""
    clk, dt, acc = desc["clock"], tree.dt, desc["accrued"]
    out: dict[int, list] = {}
    coupon_steps = {round(t / dt) for _, t, _ in desc["flows"]}

    def strike(px: float, m: int) -> float:
        # on a coupon step the coupon is added after exercise: accrued is 0 for the holder at that instant
        return px + (0.0 if m in coupon_steps else acc(m * dt))

    def put_in(sched, slot):
        if not sched:
            return
        if style == "american" and slot == 0:
            ts = [(clk.t(d), p) for d, p in sched]
            first = round(ts[0][0] / dt)
            for m in range(max(first, 1), tree.n):
                t = m * dt
                px = ([p for tt, p in ts if tt <= t + dt / 2] or [ts[0][1]])[-1]
                out.setdefault(m, [None, None])[slot] = strike(px, m)
        else:
            for d, px in sched:
                m = round(clk.t(d) / dt)
                if 0 < m < tree.n:
                    out.setdefault(m, [None, None])[slot] = strike(px, m)
    put_in(calls, 0)
    put_in(puts, 1)
    return {m: (c, p) for m, (c, p) in out.items()}


def cash_steps(desc: dict, tree: HWTree) -> tuple[dict[int, float], float]:
    """Coupons mapped to tree steps (the last flow is the terminal value)."""
    cash: dict[int, float] = {}
    flows = desc["flows"]
    terminal = flows[-1][2]
    for _, t, cf in flows[:-1]:
        m = round(t / tree.dt)
        if m >= tree.n:
            terminal += cf
        else:
            cash[m] = cash.get(m, 0.0) + cf
    return cash, terminal


def solve_oas(price_at, target: float, lo: float = -0.05, hi: float = 0.20) -> float | None:
    """Spread s with price_at(s) = target (price decreasing in s): secant with a bisection safeguard."""
    flo, fhi = price_at(lo) - target, price_at(hi) - target
    if flo * fhi > 0:
        return None
    a, b, fa, fb = lo, hi, flo, fhi
    for _ in range(60):
        s = b - fb * (b - a) / (fb - fa) if fb != fa else (a + b) / 2
        if not (min(a, b) < s < max(a, b)):
            s = (a + b) / 2
        fs = price_at(s) - target
        if abs(fs) < 1e-9:
            return s
        if (fs > 0) == (fa > 0):
            a, fa = s, fs
        else:
            b, fb = s, fs
        if abs(b - a) < 1e-10:
            break
    return (a + b) / 2


def yield_to(flows: list[tuple[float, float]], dirty: float, market: str, freq: int) -> float | None:
    comp = "ann" if market == "BR" else freq
    return M.yield_from_price(flows, dirty, comp)


def ytw_table(market: str, desc: dict, dirty: float, calls: list[tuple[date, float]], freq: int) -> list[dict]:
    """Yield to each call date (redeemed at the call price, coupons up to it) and to maturity."""
    clk = desc["clock"]
    rows = []
    for d, px in calls:
        t = clk.t(d)
        if t <= 0:
            continue
        fl = [(tt, cf - (100.0 if dd == desc["flows"][-1][0] else 0.0)) for dd, tt, cf in desc["flows"] if tt <= t + 1e-9]
        acc_at = desc["accrued"](t)
        on_coupon = any(abs(tt - t) < 1e-9 for _, tt, _ in desc["flows"])
        fl.append((t, px + (0.0 if on_coupon else acc_at)))
        fl = [(tt, cf) for tt, cf in fl if cf]
        y = yield_to(fl, dirty, market, freq)
        rows.append({"to": "call", "date": d.isoformat(), "price": px, "years": t, "yield": y * 100 if y is not None else None})
    mat = desc["flows"][-1][0]
    y = yield_to([(t, cf) for _, t, cf in desc["flows"]], dirty, market, freq)
    rows.append({"to": "maturity", "date": mat.isoformat(), "price": 100.0, "years": desc["flows"][-1][1],
                 "yield": y * 100 if y is not None else None})
    ys = [r["yield"] for r in rows if r["yield"] is not None]
    worst = min(ys) if ys else None
    for r in rows:
        r["worst"] = worst is not None and r["yield"] == worst
    return rows


def analyse(market: str, curve: M.Curve, *, coupon: float, maturity: date, settle: date, freq: int,
            calls: list[tuple[date, float]], puts: list[tuple[date, float]], style: str, a: float, sigma: float,
            clean: float | None = None, oas: float | None = None, steps: int | None = None, grids: bool = True) -> dict:
    """The whole OAS analysis (rates decimal, prices per 100). Give `clean` (market price) or `oas` (to price)."""
    desc = describe(market, coupon, maturity, settle, freq)
    flows = desc["flows"]
    if not flows:
        raise ValueError("título já venceu / bond already matured")
    T = flows[-1][1]
    n = steps or max(30, min(MAX_STEPS, round(T * STEPS_PER_YEAR)))
    base_df = df_fn(curve)

    def tree_for(df, sig):
        return HWTree(df, T, n, a, sig)

    tree = tree_for(base_df, sigma)
    cash, terminal = cash_steps(desc, tree)
    ex = build_exercise(market, desc, tree, calls, puts, style)

    def val(tr, s, with_options=True):
        return tr.price(cash, terminal, s, ex if with_options else None)

    acc0 = desc["accrued0"]
    if clean is not None:
        dirty = clean + acc0
        oas_v = solve_oas(lambda s: val(tree, s), dirty)
        if oas_v is None:
            raise ValueError("preço fora do intervalo do modelo (OAS entre −500 e +2000 bp) / price outside the model "
                             "range (OAS between −500 and +2000 bp)")
    else:
        oas_v = oas if oas is not None else 0.0
        dirty = val(tree, oas_v)
        clean = dirty - acc0
    straight = val(tree, oas_v, False)
    tree_up, tree_dn = tree_for(df_fn(curve, SHIFT), sigma), tree_for(df_fn(curve, -SHIFT), sigma)
    p_up, p_dn = val(tree_up, oas_v), val(tree_dn, oas_v)
    s_up, s_dn = val(tree_up, oas_v, False), val(tree_dn, oas_v, False)
    comp = "ann" if market == "BR" else freq
    # one node past maturity: Curve rounds node times to 1e-10, which could leave the last flow just beyond its end
    zc = M.Curve([(t, base_df(t)) for t in sorted({tt for _, tt, _ in flows} | {T + 1.0})])
    z = M.z_spread([(t, cf) for _, t, cf in flows], zc, dirty, comp)
    out = {
        "settle": settle.isoformat(), "maturity": maturity.isoformat(), "years": T, "coupon": coupon * 100, "freq": freq,
        "clean": clean, "dirty": dirty, "accrued": acc0, "oas_bp": oas_v * 1e4, "z_spread_bp": z * 1e4 if z is not None else None,
        "straight_value": straight - acc0, "option_value": straight - dirty,
        "oad": (p_dn - p_up) / (2 * dirty * SHIFT), "oac": (p_up + p_dn - 2 * dirty) / (dirty * SHIFT * SHIFT),
        "dv01": (p_dn - p_up) / (2 * SHIFT) * 1e-4, "straight_duration": (s_dn - s_up) / (2 * straight * SHIFT),
        "callable": bool(calls), "putable": bool(puts),
        "flows": [{"date": d.isoformat(), "years": t, "cf": cf, "df": base_df(t)} for d, t, cf in flows],
        "steps": n, "dt": tree.dt, "jmax": tree.jmax,
    }
    out["ytw"] = ytw_table(market, desc, dirty, calls, freq)
    ws = [r for r in out["ytw"] if r["worst"]]
    out["yield_to_worst"] = ws[0] if ws else None
    if grids:
        vg = []
        for k in VOL_GRID:
            tr = tree_for(base_df, sigma * k)
            o = solve_oas(lambda s, tr=tr: val(tr, s), dirty)
            vg.append({"mult": k, "sigma": sigma * k * 100, "oas_bp": o * 1e4 if o is not None else None,
                       "option_value": (val(tr, o, False) - dirty) if o is not None else None})
        out["oas_by_vol"] = vg
        out["price_by_oas"] = [{"oas_bp": b, "clean": val(tree, b / 1e4) - acc0,
                                "straight": val(tree, b / 1e4, False) - acc0} for b in OAS_GRID_BP]
        bump = val(tree_for(base_df, sigma + 0.001), oas_v)
        out["vega_10bp"] = bump - dirty
    return out


# ------------------------------------------------------------------ curves and σ (I/O)

def us_curve() -> tuple[M.Curve, dict]:
    c = curves.h_curve({}, "US")
    pts = [(t["years"], t["now"] / 100) for t in c["tenors"] if t.get("years") and t.get("now") is not None]
    if len(pts) < 4:
        raise LookupError("US: curva par incompleta / incomplete par curve")
    curve = M.bootstrap_par(pts, 2)
    return curve, {"name": "UST zero (bootstrap da curva par)", "source": c.get("source"), "date": c.get("date"),
                   "day_count": "ACT/365.25", "points": len(pts), "fixture": bool(c.get("fixture"))}


def br_curve() -> tuple[M.Curve, dict]:
    from . import coc
    di, _, src, d = coc._br_curve()
    curve = M.Curve([(r["du"] / 252, M.df_from_rate(r["rate"] / 100, r["du"] / 252, "ann")) for r in di])
    return curve, {"name": "DI1 zero", "source": src, "date": d, "day_count": "DU/252", "points": len(di),
                   "fixture": config.MODE == "fixtures"}


def curve_for(market: str) -> tuple[M.Curve, dict]:
    return br_curve() if market == "BR" else us_curve()


def realized_normal_vol(points: list[float]) -> float | None:
    """stdev of daily changes (decimal yields) × √252; None with fewer than 20 changes."""
    ch = [b - a for a, b in zip(points, points[1:]) if a is not None and b is not None]
    if len(ch) < 20:
        return None
    return statistics.pstdev(ch) * math.sqrt(252)


def sigma_hint(market: str) -> dict:
    """Normal vol of the ~2-year yield over the last year, else the default."""
    dflt = {"sigma": DEFAULT_SIGMA[market], "source": None, "label": "padrão / default", "estimated": False}
    if config.MODE == "fixtures":
        return dflt
    try:
        cut = (date.today() - timedelta(days=370)).isoformat()
        if market == "US":
            from . import fwcm
            tbl, _, _, source = fwcm.table("US", 1)
            idx = next((i for i, (_, y) in enumerate(tbl["tenors"]) if y == 2), None)
            if idx is None:
                return dflt
            pts = [v[idx] / 100 for d, v in sorted(tbl["rows"].items()) if d >= cut and v[idx] is not None]
            label = "UST 2Y"
        else:
            from .sources import tesouro_transparente as tt
            data = tt.titles()
            today = date.today()
            best = min((t for t in data["titles"].values() if t["kind"] == "LTN" and t["maturity"] > today.isoformat()),
                       key=lambda t: abs((date.fromisoformat(t["maturity"]) - today).days - 730), default=None)
            if best is None:
                return dflt
            pts = [r[0] / 100 for d, r in sorted(best["rows"].items()) if d >= cut and r[0] is not None]
            source, label = data["meta"]["source"], best["name"]
        s = realized_normal_vol(pts)
        if s is None:
            return dflt
        return {"sigma": s, "source": source, "label": f"{label}: σ normal realizado 1 ano / 1-year realized normal vol",
                "estimated": True, "points": len(pts)}
    except (SourceError, LookupError, ValueError, KeyError, OSError):
        return dflt


# ------------------------------------------------------------------ route

def _f(q, key, default=None, lo=None, hi=None):
    raw = q.get(key)
    if raw in (None, ""):
        return default
    try:
        x = float(str(raw).replace(",", "."))
    except ValueError:
        raise ValueError(f"{key}: número inválido / {key}: invalid number") from None
    if (lo is not None and x < lo) or (hi is not None and x > hi):
        raise ValueError(f"{key}: fora do intervalo [{lo}, {hi}] / {key}: out of range [{lo}, {hi}]")
    return x


def _add_years(d: date, y: int) -> date:
    return bonds._add_months(d, 12 * y)


def h_oas(q):
    market = (q.get("market") or "US").upper()
    if market not in ("US", "BR"):
        raise ValueError("market: US ou BR / market: US or BR")
    today = date.today()
    settle = date.fromisoformat(q["settle"]) if q.get("settle") else today
    example = not q.get("maturity")
    maturity = date.fromisoformat(q["maturity"]) if q.get("maturity") else _add_years(settle, 10)
    if maturity <= settle:
        raise ValueError("vencimento deve ser posterior à liquidação / maturity must be after settlement")
    freq = int(_f(q, "freq", 2 if market == "US" else 2))
    if freq not in (1, 2, 4, 12):
        raise ValueError("freq: 1, 2, 4 ou 12 / freq: 1, 2, 4 or 12")
    coupon = _f(q, "coupon", 5.0 if market == "US" else 13.0, -5, 50) / 100
    calls_spec = q.get("calls")
    if calls_spec is None and example:
        calls_spec = f"{_add_years(settle, 3).isoformat()}:100"
    calls, puts = parse_schedule(calls_spec), parse_schedule(q.get("puts"))
    style = (q.get("style") or ("american" if example else "bermudan")).lower()
    if style not in ("bermudan", "american"):
        raise ValueError("style: bermudan ou american / style: bermudan or american")
    hint = sigma_hint(market)
    sig_in = _f(q, "sigma", None, 0.01, 10)
    sigma = sig_in / 100 if sig_in is not None else hint["sigma"]
    a = _f(q, "a", DEFAULT_A * 100, 0.01, 50) / 100
    clean = _f(q, "price", None, 1, 300)
    oas_in = _f(q, "oas", None, -500, 2000)
    steps = q.get("steps")
    curve, info = curve_for(market)
    r = analyse(market, curve, coupon=coupon, maturity=maturity, settle=settle, freq=freq, calls=calls, puts=puts,
                style=style, a=a, sigma=sigma, clean=clean, oas=oas_in / 1e4 if oas_in is not None and clean is None else None,
                steps=int(steps) if steps else None)
    notes = [
        {"pt": "Modelo Hull-White 1 fator em árvore trinomial ajustada à curva; OAS somado à taxa curta (capitalização contínua).",
         "en": "Hull-White one-factor trinomial tree fitted to the curve; OAS added to the short rate (continuous compounding)."},
        {"pt": "σ é volatilidade normal (absoluta) da taxa curta; sem superfície de swaptions gratuita, estimada pela volatilidade realizada da taxa de 2 anos.",
         "en": "σ is the normal (absolute) short-rate vol; with no free swaption surface it is estimated from the 2-year yield's realized vol."},
        {"pt": "Exercício paga o preço limpo mais o cupom corrido; sem aviso prévio, make-whole ou amortização.",
         "en": "Exercise pays the clean price plus accrued; no notice period, make-whole or sinking fund."},
        {"pt": "Além do último vértice a curva é estendida pela última taxa zero.",
         "en": "Beyond the last node the curve is extended at its last zero rate."},
    ]
    if example:
        notes.insert(0, {"pt": "Exemplo: título de 10 anos, resgatável a 100 a partir de 3 anos (americano). Informe os termos do seu título.",
                         "en": "Example: 10-year bond callable at 100 from year 3 (American). Enter your bond's terms."})
    return {"market": market, **r, "style": style, "calls": [{"date": d.isoformat(), "price": p} for d, p in calls],
            "puts": [{"date": d.isoformat(), "price": p} for d, p in puts], "example": example,
            "model": {"name": "Hull-White 1F (árvore trinomial)", "a": a * 100, "sigma": sigma * 100,
                      "sigma_hint": {**hint, "sigma": hint["sigma"] * 100}, "sigma_from": "user" if sig_in is not None else hint["label"]},
            "curve": info, "inputs": {"coupon": coupon * 100, "price": clean if q.get("price") else None,
                                      "oas": oas_in if clean is None else None, "calls": calls_spec, "puts": q.get("puts")},
            "assumptions": notes, "label": {"pt": "valor teórico (modelo), não é cotação", "en": "theoretical (model) value, not a quote"},
            "source": f"{info.get('source')} · modelo HW", "fixture": info.get("fixture", False), "fetched_at": now_iso()}


ROUTES_GET = [(r"^/api/oas$", h_oas)]
