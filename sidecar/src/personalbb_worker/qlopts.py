"""OVML extensions with QuantLib (pack "pricing"): European, American, barrier, digital and Asian options on an equity
or FX underlying under Black-Scholes(-Merton) / Garman-Kohlhagen, with Greeks.

Inputs (all stated back in `inputs`): spot, strike, expiry (years or a date; Act/365F, or Act/360 with day_count=act360), domestic rate r and the carry
yield q (equity: dividend yield; FX: the base currency's rate — Garman-Kohlhagen), volatility (the user's, or the one
OVML / HIVG shows: the caller passes the number and its source in `vol_source`), flat continuous-compounded rates.
Engines: European analytic (BS); American finite differences (Crank-Nicolson, FdBlackScholesVanillaEngine) with the
Barone-Adesi-Whaley approximation beside it; single barriers (in/out, up/down, rebate) analytic (Merton / Reiner-
Rubinstein, continuous monitoring); digitals cash-or-nothing / asset-or-nothing (analytic, European); Asians —
geometric continuous (Kemna-Vorst, analytic), arithmetic discrete (Turnbull-Wakeman approximation; fixings evenly
spaced to expiry). Greeks: the engine's when it has them, otherwise central bumps (spot ±1 %, vol ±1 pt, 1 day,
rate ±1 bp), flagged per Greek. A theoretical value, not a dealer quote.
"""

from datetime import date, timedelta

from . import qlcore
from .qlcore import num

STYLES = ("european", "american", "barrier", "digital", "asian")
BARRIERS = ("downout", "downin", "upout", "upin")


def _setup(Q, ref, spot, r, q, vol, day_count="act365"):
    dc = Q.Actual360() if day_count == "act360" else Q.Actual365Fixed()
    cal = Q.NullCalendar()
    s = Q.SimpleQuote(spot)
    rq, qq, vq = Q.SimpleQuote(r), Q.SimpleQuote(q), Q.SimpleQuote(vol)
    proc = Q.BlackScholesMertonProcess(
        Q.QuoteHandle(s),
        Q.YieldTermStructureHandle(Q.FlatForward(ref, Q.QuoteHandle(qq), dc)),
        Q.YieldTermStructureHandle(Q.FlatForward(ref, Q.QuoteHandle(rq), dc)),
        Q.BlackVolTermStructureHandle(Q.BlackConstantVol(ref, cal, Q.QuoteHandle(vq), dc)))
    return proc, {"spot": s, "r": rq, "q": qq, "vol": vq}


def _instrument(Q, proc, style, call, strike, expiry, ref, *, barrier=None, barrier_type="downout", rebate=0.0,
                digital="cash", cash=1.0, average="arithmetic", fixings=12, fd_grid=(400, 400)):
    otype = Q.Option.Call if call else Q.Option.Put
    euro = Q.EuropeanExercise(expiry)
    if style == "european":
        opt = Q.VanillaOption(Q.PlainVanillaPayoff(otype, strike), euro)
        opt.setPricingEngine(Q.AnalyticEuropeanEngine(proc))
        return opt, "Black-Scholes-Merton analítico / analytic"
    if style == "american":
        opt = Q.VanillaOption(Q.PlainVanillaPayoff(otype, strike), Q.AmericanExercise(ref, expiry))
        t_steps, x_steps = fd_grid
        opt.setPricingEngine(Q.FdBlackScholesVanillaEngine(proc, t_steps, x_steps))
        return opt, f"diferenças finitas Crank-Nicolson ({t_steps}×{x_steps}) / finite differences"
    if style == "barrier":
        if barrier is None:
            raise ValueError("barreira: informe barrier= / barrier option: give barrier=")
        bt = {"downout": Q.Barrier.DownOut, "downin": Q.Barrier.DownIn, "upout": Q.Barrier.UpOut,
              "upin": Q.Barrier.UpIn}[barrier_type]
        opt = Q.BarrierOption(bt, barrier, rebate, Q.PlainVanillaPayoff(otype, strike), euro)
        opt.setPricingEngine(Q.AnalyticBarrierEngine(proc))
        return opt, "barreira analítica (Merton/Reiner-Rubinstein), monitoramento contínuo / analytic barrier, continuous monitoring"
    if style == "digital":
        payoff = Q.CashOrNothingPayoff(otype, strike, cash) if digital == "cash" else Q.AssetOrNothingPayoff(otype, strike)
        opt = Q.VanillaOption(payoff, euro)
        opt.setPricingEngine(Q.AnalyticEuropeanEngine(proc))
        return opt, ("digital cash-or-nothing analítica" if digital == "cash" else "digital asset-or-nothing analítica")
    if style == "asian":
        payoff = Q.PlainVanillaPayoff(otype, strike)
        if average == "geometric":
            opt = Q.ContinuousAveragingAsianOption(Q.Average.Geometric, payoff, euro)
            opt.setPricingEngine(Q.AnalyticContinuousGeometricAveragePriceAsianEngine(proc))
            return opt, "asiática geométrica contínua (Kemna-Vorst, analítica)"
        n = max(2, min(int(fixings), 400))
        span = expiry - ref
        dates = [ref + int(round(span * (i + 1) / n)) for i in range(n)]
        opt = Q.DiscreteAveragingAsianOption(Q.Average.Arithmetic, dates, payoff, euro)
        opt.setPricingEngine(Q.TurnbullWakemanAsianEngine(proc))
        return opt, f"asiática aritmética discreta, {n} fixações (Turnbull-Wakeman) / arithmetic discrete"
    raise ValueError(f"style ∈ {list(STYLES)}")


def _try(f):
    try:
        v = f()
        return v if v == v else None
    except RuntimeError:
        return None


def price(*, style: str, call: bool, spot: float, strike: float, expiry: date | None = None, years: float | None = None,
          r: float, q: float = 0.0, vol: float, ref: date | None = None, underlying: str = "equity",
          vol_source: str | None = None, day_count: str = "act365", **kw) -> dict:
    Q = qlcore.ql()
    style = style.lower()
    if spot is None or strike is None or vol is None:
        raise ValueError("informe spot, strike e vol / give spot, strike and vol")
    basis = {"act365": 365, "act360": 360}.get(day_count)
    if basis is None:
        raise ValueError("day_count ∈ ['act365', 'act360']")
    if style not in STYLES:
        raise ValueError(f"style ∈ {list(STYLES)}")
    if not (spot > 0 and strike > 0 and vol > 0):
        raise ValueError("spot, strike e vol > 0 / spot, strike and vol > 0")
    ref = ref or date.today()
    qref = qlcore.ref_date(ref)
    if expiry is None:
        if not years or years <= 0:
            raise ValueError("informe expiry= ou years= / give expiry= or years=")
        expiry = ref + timedelta(days=max(1, int(round(years * basis))))
    if expiry <= ref:
        raise ValueError("vencimento depois de hoje / expiry after today")
    qexp = qlcore.qdate(expiry)
    proc, quotes = _setup(Q, qref, spot, r, q, vol, day_count)
    opt, engine = _instrument(Q, proc, style, call, strike, qexp, qref, **kw)
    npv = opt.NPV()

    def bump(quote, h):
        x0 = quote.value()
        quote.setValue(x0 + h)
        up = opt.NPV()
        quote.setValue(x0 - h)
        dn = opt.NPV()
        quote.setValue(x0)
        return up, dn

    greeks, bumped = {}, []
    for name, f in (("delta", opt.delta), ("gamma", opt.gamma), ("vega", opt.vega), ("theta", opt.theta),
                    ("rho", opt.rho)):
        greeks[name] = _try(f)
    hs = spot * 0.01
    if greeks["delta"] is None or greeks["gamma"] is None:
        up, dn = bump(quotes["spot"], hs)
        greeks["delta"] = (up - dn) / (2 * hs)
        greeks["gamma"] = (up - 2 * npv + dn) / hs ** 2
        bumped += ["delta", "gamma"]
    if greeks["vega"] is None:
        up, dn = bump(quotes["vol"], 0.01)
        greeks["vega"] = (up - dn) / 0.02  # per unit of vol (×0.01 = per vol point)
        bumped.append("vega")
    if greeks["rho"] is None:
        up, dn = bump(quotes["r"], 1e-4)
        greeks["rho"] = (up - dn) / 2e-4
        bumped.append("rho")
    if greeks["theta"] is None and expiry - ref > timedelta(days=1):
        Q.Settings.instance().evaluationDate = qref + 1
        later = opt.NPV()
        Q.Settings.instance().evaluationDate = qref
        greeks["theta"] = (later - npv) * basis  # per year, like the analytic engines
        bumped.append("theta")
    out = {"engine": "QuantLib", "method": engine, "style": style, "call": call, "npv": npv, "pct_spot": npv / spot * 100,
           "greeks": greeks, "greeks_units": {"vega": "por 1,00 de vol (÷100 = por ponto) / per 1.00 of vol (÷100 = per point)",
                                              "theta": "por ano (÷365 = por dia) / per year (÷365 = per day)",
                                              "rho": "por 1,00 de taxa (÷10000 = por bp) / per 1.00 of rate"},
           "greeks_bumped": bumped, "expiry": expiry.isoformat(), "years": (expiry - ref).days / basis, "day_count": "Act/360" if basis == 360 else "Act/365F",
           "inputs": {"style": style, "call": call, "spot": spot, "strike": strike, "r": r, "q": q, "vol": vol,
                      "vol_source": vol_source, "underlying": underlying, "valuation_date": ref.isoformat(),
                      **{k: v for k, v in kw.items() if k != "fd_grid"}},
           "assumptions": [{"pt": "Volatilidade e taxas planas, contínuas, " + ("Act/360" if basis == 360 else "Act/365F") + "; " + (
                                "FX: Garman-Kohlhagen (q = taxa da moeda base)." if underlying == "fx" else "ação: q = dividend yield contínuo."),
                            "en": "Flat volatility and rates, continuous, " + ("Act/360" if basis == 360 else "Act/365F") + "; " + (
                                "FX: Garman-Kohlhagen (q = base-currency rate)." if underlying == "fx" else "equity: q = continuous dividend yield.")},
                           {"pt": "Valor teórico do modelo, não cotação de dealer.", "en": "Model value, not a dealer quote."}]}
    if style == "american":
        euro, _ = _instrument(Q, proc, "european", call, strike, qexp, qref)
        baw = Q.VanillaOption(Q.PlainVanillaPayoff(Q.Option.Call if call else Q.Option.Put, strike),
                              Q.AmericanExercise(qref, qexp))
        baw.setPricingEngine(Q.BaroneAdesiWhaleyApproximationEngine(proc))
        out["compare"] = {"european": euro.NPV(), "baw": baw.NPV(), "early_exercise_premium": npv - euro.NPV()}
    elif style == "barrier":
        euro, _ = _instrument(Q, proc, "european", call, strike, qexp, qref)
        out["compare"] = {"european": euro.NPV()}
    return out


def h_ovx(q: dict) -> dict:
    """OVML exotics: GET /api/ovx?style=european|american|barrier|digital|asian&type=call|put&spot=&strike=&years=|expiry=
    &r=% &q=% &vol=% [&barrier=&barrier_type=downout|downin|upout|upin&rebate=] [&digital=cash|asset&cash=]
    [&average=arithmetic|geometric&fixings=] &underlying=equity|fx &vol_source=."""
    style = (q.get("style") or "european").lower()
    kw = {}
    if style == "barrier":
        bt = (q.get("barrier_type") or "downout").lower()
        if bt not in BARRIERS:
            raise ValueError(f"barrier_type ∈ {list(BARRIERS)}")
        kw.update(barrier=num(q.get("barrier")), barrier_type=bt, rebate=num(q.get("rebate"), 0.0))
    elif style == "digital":
        kw.update(digital="asset" if (q.get("digital") or "").lower() == "asset" else "cash", cash=num(q.get("cash"), 1.0))
    elif style == "asian":
        kw.update(average="geometric" if (q.get("average") or "").lower() == "geometric" else "arithmetic",
                  fixings=int(num(q.get("fixings"), 12)))
    pct = lambda k, d=None: (num(q.get(k)) / 100) if q.get(k) not in (None, "") else d  # noqa: E731
    return price(style=style, call=(q.get("type") or "call").lower() != "put", spot=num(q.get("spot")),
                 strike=num(q.get("strike")), expiry=qlcore.pdate(q.get("expiry")), years=num(q.get("years")),
                 r=pct("r", 0.0), q=pct("q", 0.0), vol=pct("vol"), underlying=(q.get("underlying") or "equity").lower(),
                 vol_source=q.get("vol_source"), day_count=(q.get("day_count") or "act365").lower(), **kw)
