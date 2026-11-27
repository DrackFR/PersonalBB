"""SWPM-like swap valuation with QuantLib (pack "pricing"): BRL DI × pré and USD SOFR fixed × float (OIS).

BRL DI × pré (B3 convention): one exchange at maturity. Fixed leg N·(1+K)^(DU/252); floating leg N·Π(1+CDI_d)^(1/252)
over the business days (projected by the DI1 curve: 1/DF(T) from today). PV (pay fixed) = N·[F_proj − (1+K)^(DU/252)]·DF(T)
with F_proj = accrued CDI factor × DF(start)/DF(T); par rate = the curve's DU/252 rate at T for a swap starting today.
DV01 = PV change for +1 bp on every DI1 vertex rate (252 compounding). Cross-check: the B3 "Taxas de Mercado para Swaps"
PRE curve (the SWAP screen) at the same calendar days, when that file is available.

USD SOFR OIS: QuantLib MakeOIS on a SOFR overnight index projected and discounted on the chosen curve (annual fixed
and floating payments, Act/360, 2-day payment lag, compounded SOFR). There is no free SOFR OIS curve (see swaps.py): the
curve is the Treasury bootstrap, a flat SOFR or a typed rate, stated in `curve`. PV, par rate, DV01 (fixed-leg BPS), and
both legs' cash flows. Cross-check: the analytic par rate (1 − DF(T)) / Σ τᵢ·DF(tᵢ) on the same curve, and the
Treasury par yield of the nearest SWAP tenor (the swap spread).
"""

from datetime import date, timedelta

from . import calendar_br, config, qlcore
from .qlcore import num


def di_pre(*, notional: float, maturity: date, h, curve_info: dict, ref: date, fixed: float | None = None,
           side: str = "pay", start: date | None = None, cdi_accrued: float = 1.0, points=None, b3_check: bool = False) -> dict:
    """DI × pré valued on the BRL curve h (reference date ref). side: pay|receive the fixed leg. b3_check: compare the
    par rate with the B3 swap curve (SWAP), meaningful on the DI1 curve only (may download that session's file)."""
    Q = qlcore.ql()
    qlcore.ref_date(ref)
    start = start or ref
    if maturity <= ref:
        raise ValueError("vencimento depois da data da curva / maturity after the curve date")
    du = calendar_br.business_days(start, maturity)
    du_rem = calendar_br.business_days(ref, maturity)
    df_t = h.discount(qlcore.qdate(maturity))
    par = df_t ** (-252 / du_rem) - 1 if start <= ref else None
    k = fixed if fixed is not None else par
    if k is None:
        raise ValueError("swap a termo: informe fixed= / forward-start swap: give fixed=")
    sign = 1 if side == "pay" else -1

    def value(curve_df_t: float, df_s: float = 1.0) -> float:
        float_leg = cdi_accrued * df_s / curve_df_t if start > ref else cdi_accrued / curve_df_t
        return sign * notional * (float_leg - (1 + k) ** (du / 252)) * curve_df_t

    df_s = h.discount(qlcore.qdate(start)) if start > ref else 1.0
    pv = value(df_t, df_s)
    pts = sorted(points or [])
    if pts:  # DV01: +1 bp on every vertex, curve rebuilt the same way
        hb, _ = qlcore.br_curve_from_points(ref, [(d, r + 1e-4) for d, r in pts])
        dv01 = value(hb.discount(qlcore.qdate(maturity)), hb.discount(qlcore.qdate(start)) if start > ref else 1.0) - pv
    else:
        r_t = df_t ** (-252 / du_rem) - 1
        bumped = (1 + r_t + 1e-4) ** (-du_rem / 252)
        dv01 = value(bumped, df_s) - pv
    fixed_amt = notional * (1 + k) ** (du / 252)
    float_amt = notional * (cdi_accrued * df_s / df_t if start > ref else cdi_accrued / df_t)
    out = {"engine": "QuantLib", "type": "DI × pré", "side": side, "notional": notional, "start": start.isoformat(),
           "maturity": maturity.isoformat(), "du": du, "du_remaining": du_rem, "fixed_rate": k, "par_rate": par,
           "pv": pv, "dv01": dv01, "df_maturity": df_t,
           "cashflows": [{"date": maturity.isoformat(), "leg": "fixed", "amount": -sign * fixed_amt, "df": df_t,
                          "pv": -sign * fixed_amt * df_t},
                         {"date": maturity.isoformat(), "leg": "DI (projetado / projected)", "amount": sign * float_amt,
                          "df": df_t, "pv": sign * float_amt * df_t}],
           "curve": curve_info,
           "inputs": {"notional": notional, "maturity": maturity.isoformat(), "fixed": fixed, "side": side,
                      "start": start.isoformat(), "cdi_accrued": cdi_accrued},
           "assumptions": [{"pt": "Convenção B3: troca única no vencimento, DU/252 no calendário nacional; DI projetado pela curva DI1 (flat-forward).",
                            "en": "B3 convention: single exchange at maturity, DU/252 on the national calendar; DI projected by the DI1 curve (flat-forward)."},
                           {"pt": "Desconto na própria curva DI1 (sem ajuste de convexidade ou de colateral).",
                            "en": "Discounting on the DI1 curve itself (no convexity or collateral adjustment)."}]}
    out["check"] = _b3_check(maturity, ref, par) if b3_check else None
    return out


def _b3_check(maturity: date, ref: date, par: float | None) -> dict | None:
    """The B3 swap-curve PRE rate at the same calendar days (SWAP screen), when the file is at hand."""
    if par is None or config.MODE == "fixtures":
        return None
    try:
        from . import swaps
        f = swaps.latest(ref)
    except Exception:  # noqa: BLE001  (cross-check only: network, parse or missing file)
        return None
    if not f or not (f.get("curves") or {}).get("PRE"):
        return None
    r, du, interp = swaps.rate_at(f["curves"]["PRE"], (maturity - date.fromisoformat(f["date"])).days)
    if r is None:
        return None
    return {"source": swaps.SOURCE, "date": f["date"], "rate": r / 100, "interpolated": interp,
            "diff_bp": (par - r / 100) * 1e4}


def sofr_ois(*, notional: float, tenor_years: float, h, curve_info: dict, ref: date, fixed: float | None = None,
             side: str = "pay") -> dict:
    """USD SOFR OIS fixed × float on curve h."""
    Q = qlcore.ql()
    qref = qlcore.ref_date(ref)
    months = int(round(tenor_years * 12))
    if not 1 <= months <= 50 * 12:
        raise ValueError("prazo 1 mês–50 anos / tenor 1 month–50 years")
    idx = Q.Sofr(h)
    swap_type = Q.OvernightIndexedSwap.Payer if side == "pay" else Q.OvernightIndexedSwap.Receiver
    probe = Q.MakeOIS(Q.Period(months, Q.Months), idx, 0.0, Q.Period(0, Q.Days), discountingTermStructure=h,
                      nominal=notional)
    par = probe.fairRate()
    k = par if fixed is None else fixed
    swap = Q.MakeOIS(Q.Period(months, Q.Months), idx, k, Q.Period(0, Q.Days), swapType=swap_type,
                     discountingTermStructure=h, nominal=notional)
    rows = []
    annuity = 0.0
    for c in swap.fixedLeg():
        cp = Q.as_fixed_rate_coupon(c)
        df = h.discount(c.date())
        annuity += cp.accrualPeriod() * df
        rows.append({"date": qlcore.iso(c.date()), "leg": "fixed", "accrual": cp.accrualPeriod(),
                     "rate": cp.rate(), "amount": c.amount() * (-1 if side == "pay" else 1), "df": df,
                     "pv": c.amount() * df * (-1 if side == "pay" else 1)})
    for c in swap.overnightLeg():
        df = h.discount(c.date())
        cp = Q.as_floating_rate_coupon(c)
        rows.append({"date": qlcore.iso(c.date()), "leg": "SOFR (projetado / projected)",
                     "accrual": cp.accrualPeriod() if cp else None, "rate": cp.rate() if cp else None,
                     "amount": c.amount() * (1 if side == "pay" else -1), "df": df,
                     "pv": c.amount() * df * (1 if side == "pay" else -1)})
    rows.sort(key=lambda r: (r["date"], r["leg"]))
    start, end = swap.startDate(), swap.maturityDate()
    analytic = (h.discount(start) - h.discount(end)) / annuity if annuity else None
    out = {"engine": "QuantLib", "type": "SOFR OIS", "side": side, "notional": notional, "tenor_years": tenor_years,
           "start": qlcore.iso(start), "maturity": qlcore.iso(end), "fixed_rate": k, "par_rate": par,
           "pv": swap.NPV(), "dv01": abs(swap.fixedLegBPS()), "fixed_leg_pv": swap.fixedLegNPV(),
           "float_leg_pv": swap.overnightLegNPV(), "analytic_par_rate": analytic, "cashflows": rows,
           "curve": curve_info,
           "inputs": {"notional": notional, "tenor_years": tenor_years, "fixed": fixed, "side": side},
           "assumptions": [{"pt": "SOFR composto diariamente (MakeOIS), pagamentos anuais Act/360, início T+2; projeção e desconto na mesma curva.",
                            "en": "Daily-compounded SOFR (MakeOIS), annual Act/360 payments, T+2 start; projection and discounting on one curve."},
                           {"pt": "Sem curva OIS SOFR gratuita: a curva usada está em 'curva' (aproximação).",
                            "en": "No free SOFR OIS curve: the curve used is under 'curve' (approximation)."}]}
    out["check"] = {"analytic_par_rate": analytic, "diff_bp": (par - analytic) * 1e4 if analytic else None}
    return out


def h_swpm(q: dict) -> dict:
    """SWPM: GET /api/swpm?type=dipre|sofr&notional=&maturity=YYYY-MM-DD (dipre) | tenor=years (sofr)&fixed=% &side=pay|receive
    &curve=di|ust|sofr|flat&rate=% (flat)."""
    kind = (q.get("type") or "dipre").lower()
    side = "receive" if (q.get("side") or "").lower().startswith("rec") else "pay"
    notional = num(q.get("notional"), 10_000_000.0)
    fixed = num(q.get("fixed"))
    fixed = fixed / 100 if fixed is not None else None
    if kind == "dipre":
        h, info, ref = qlcore.curve(q, "BRL")
        mat = qlcore.pdate(q.get("maturity")) or ref + timedelta(days=365)
        pts = getattr(h, "_pbb_points", None) if info.get("name") == "DI1" else None
        return di_pre(notional=notional, maturity=mat, h=h, curve_info=info, ref=ref, fixed=fixed, side=side,
                      points=pts, b3_check=pts is not None)
    if kind == "sofr":
        h, info, ref = qlcore.curve(q, "USD")
        out = sofr_ois(notional=notional, tenor_years=num(q.get("tenor"), 5.0), h=h, curve_info=info, ref=ref,
                       fixed=fixed, side=side)
        if info.get("name") != "UST":
            try:
                _, pts, _ = qlcore._ust_live()
                near = min(pts, key=lambda p: abs(p[0] - out["tenor_years"])) if pts else None
                if near:
                    out["check"]["ust_par"] = {"years": near[0], "yield": near[1], "swap_spread_bp": (out["par_rate"] - near[1]) * 1e4}
            except Exception:  # noqa: BLE001  (cross-check only)
                pass
        return out
    raise ValueError("type ∈ ['dipre', 'sofr']")
