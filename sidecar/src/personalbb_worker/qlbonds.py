"""Bond "valor teórico" off a curve with QuantLib (pack "pricing"): Tesouro, debentures, US Treasuries / corporates.

Not BVAL: no dealer quotes or comparable trades go in — a theoretical value of the cash flows discounted on the curve
named in `curve`, plus the spread that reconciles it with a price or rate the user gives. Every answer lists its
inputs and assumptions.

BR (national ANBIMA calendar, DU/252, QuantLib Business252 on the same holidays as calendar_br):
  Tesouro  LTN / NTN-F (flows from bonds._flows, R$ per 1000 face) discounted on the DI1 curve: theoretical PU, the
           curve-implied rate, and — with a market rate or PU — the Z-spread over DI1 (252 compounding). NTN-B /
           NTN-B Principal: % of VNA on a real curve the user gives as `real_rate` (flat IPCA+); LFT: VNA × the
           discount of the Selic-over spread (flat at the given rate).
  Debentures  DI+ (CDI + spread), %CDI (p % of CDI) and IPCA+ (real coupon on the IPCA-corrected VNA), with periodic
           coupons (months between coupons) and a bullet or straight-line amortisation. Floating coupons are projected
           from the DI1 forwards (daily CDI = (1+f)^(1/252) − 1 between curve nodes); flows are discounted on DI1 plus a
           credit spread x in 252 compounding — ANBIMA's "taxa indicativa" convention for DI+ is the spread x; for %CDI
           the equivalent DI+ spread is reported. IPCA+ uses a flat real curve (`real_rate`, e.g. the NTN-B rate of
           the same duration) plus x. PU as % of the current VNA (100 = par).
US (Act/Act ICMA, semi-annual by default, US government bond calendar):
  Fixed-rate bond: clean/dirty price, yield (street convention), accrued, modified duration, convexity, DV01,
  theoretical price on the Treasury curve, Z-spread. Callable (call schedule "YYYY-MM-DD:price,…"): OAS from a
  Hull-White one-factor tree (a, σ inputs; defaults a = 3 %, σ = 1 %) fitted to the curve — the model, its parameters
  and the tree size are in the answer.
"""

from datetime import date

from . import bonds, calendar_br, qlcore
from .qlcore import num

KINDS_BR = ("LTN", "NTN-F", "NTN-B", "NTN-B-P", "LFT")
DEB_KINDS = ("DI+", "%CDI", "IPCA+")


# ------------------------------------------------------------------ helpers

def _pv_curve(Q, h, ref: date, flows: list[tuple[date, float]], spread: float = 0.0) -> float:
    """Σ cf × DF_curve(t) × (1+spread)^(−DU/252)."""
    tot = 0.0
    for d, cf in flows:
        if d <= ref:
            continue
        du = calendar_br.business_days(ref, d)
        tot += cf * h.discount(qlcore.qdate(d)) * (1 + spread) ** (-du / 252)
    return tot


def _solve(f, target: float, lo: float = -0.5, hi: float = 2.0, it: int = 200) -> float | None:
    """Root of f(x) = target for a decreasing f (bisection)."""
    flo, fhi = f(lo) - target, f(hi) - target
    if flo * fhi > 0:
        return None
    for _ in range(it):
        mid = (lo + hi) / 2
        fm = f(mid) - target
        if abs(fm) < 1e-12:
            return mid
        if (fm > 0) == (flo > 0):
            lo, flo = mid, fm
        else:
            hi = mid
    return (lo + hi) / 2


def _yield_pv(flows, ref: date, y: float) -> float:
    return sum(cf * (1 + y) ** (-calendar_br.business_days(ref, d) / 252) for d, cf in flows if d > ref)


def _duration(flows, ref: date, pv: float, curve_pv) -> dict:
    """Effective duration / DV01 by ±1 bp of the spread in curve_pv(spread)."""
    up, dn = curve_pv(1e-4), curve_pv(-1e-4)
    return {"dv01": (dn - up) / 2, "eff_duration": (dn - up) / (2 * pv * 1e-4) if pv else None,
            "convexity": (up + dn - 2 * pv) / (pv * 1e-8) if pv else None}


# ------------------------------------------------------------------ BR: Tesouro

def tesouro(kind: str, maturity: date, settle: date, h, curve_info: dict, rate: float | None = None,
            pu: float | None = None, vna: float | None = None, real_rate: float | None = None) -> dict:
    """Theoretical value of a Tesouro bond on the DI1 curve (LTN/NTN-F) or on a flat real / LFT rate."""
    Q = qlcore.ql()
    kind = kind.upper()
    if kind not in KINDS_BR:
        raise ValueError(f"kind ∈ {list(KINDS_BR)}")
    h = qlcore.anchored(h, settle)
    qlcore.ref_date(settle)
    flows = bonds._flows(kind, maturity, settle, "simple")
    du = calendar_br.business_days(settle, maturity)
    out = {"engine": "QuantLib", "label": {"pt": "valor teórico (não é BVAL)", "en": "theoretical value (not BVAL)"},
           "kind": kind, "maturity": maturity.isoformat(), "settle": settle.isoformat(), "du": du,
           "inputs": {"rate": rate, "pu": pu, "vna": vna, "real_rate": real_rate}}
    if kind in ("LTN", "NTN-F"):
        theo = _pv_curve(Q, h, settle, flows)
        implied = _solve(lambda y: _yield_pv(flows, settle, y), theo)
        mkt_pu = pu if pu is not None else (_yield_pv(flows, settle, rate) if rate is not None else None)
        z = _solve(lambda s: _pv_curve(Q, h, settle, flows, s), mkt_pu, -0.2, 0.5) if mkt_pu is not None else None
        out.update(curve=curve_info, theoretical_pu=theo, curve_rate=implied, market_pu=mkt_pu,
                   market_rate=rate if rate is not None else (_solve(lambda y: _yield_pv(flows, settle, y), pu) if pu else None),
                   z_spread_bp=z * 1e4 if z is not None else None,
                   **_duration(flows, settle, theo, lambda s: _yield_pv(flows, settle, implied + s)))
        out["assumptions"] = [
            {"pt": "Fluxos do Tesouro (bonds.py) descontados na curva DI1 (flat-forward em DU); sem truncamentos da STN.",
             "en": "Tesouro flows (bonds.py) discounted on the DI1 curve (flat-forward in DU); no STN truncation."},
            {"pt": "Z-spread em capitalização 252 sobre o DI1: o prêmio do título público sobre o DI futuro.",
             "en": "Z-spread in 252 compounding over DI1: the government bond's premium over DI futures."}]
    else:
        base = real_rate if kind != "LFT" else (rate if rate is not None else 0.0)
        if base is None:
            raise ValueError("NTN-B: informe real_rate (% a.a., IPCA+) / NTN-B: give real_rate (% p.a., IPCA+)")
        quote = _yield_pv(flows, settle, base)
        mkt_q = _yield_pv(flows, settle, rate) if rate is not None and kind != "LFT" else None
        out.update(curve={"name": "flat real" if kind != "LFT" else "flat (ágio/deságio sobre a Selic)", "rate": base,
                          "day_count": "DU/252", "date": settle.isoformat()},
                   theoretical_quote=quote, theoretical_pu=quote * vna / 100 if vna else None, market_quote=mkt_q,
                   spread_bp=(rate - base) * 1e4 if rate is not None and kind != "LFT" else None,
                   **_duration(flows, settle, quote, lambda s: _yield_pv(flows, settle, base + s)))
        out["assumptions"] = [{"pt": "Curva real plana na taxa informada (IPCA+); PU = cotação × VNA.",
                               "en": "Flat real curve at the given rate (IPCA+); PU = quote × VNA."}]
    return out


# ------------------------------------------------------------------ BR: debentures

def _schedule(settle: date, maturity: date, months: int) -> tuple[list[date], date]:
    """Coupon dates after settle, counted back from maturity, and the last one on or before settle."""
    out, d = [], maturity
    while d > settle:
        out.append(d)
        d = bonds._add_months(d, -months)
    return sorted(out), d


def _cdi_factor(h, d0: date, d1: date, pct: float = 1.0) -> float:
    """Projected CDI factor between two dates from the curve: p % of each day's forward CDI, compounded daily."""
    if d1 <= d0:
        return 1.0
    du = calendar_br.business_days(d0, d1)
    if du <= 0:
        return 1.0
    fwd = h.discount(qlcore.qdate(d0)) / h.discount(qlcore.qdate(d1))  # (1+f)^(du/252)
    if pct == 1.0:
        return fwd
    daily = fwd ** (1 / du) - 1  # flat forward over the period: one daily rate
    return (1 + pct * daily) ** du


def debenture(kind: str, maturity: date, settle: date, h, curve_info: dict, *, issue_spread: float = 0.0,
              pct_cdi: float = 1.0, coupon_real: float = 0.0, months: int = 6, amort: str = "bullet",
              accrual_start: date | None = None, market_spread: float | None = None, price_pct: float | None = None,
              real_rate: float | None = None) -> dict:
    """PU (% of VNA, 100 = par) of a DI+ / %CDI / IPCA+ debenture, its spread or its price."""
    qlcore.ql()
    kind = kind.upper()
    if kind not in DEB_KINDS:
        raise ValueError(f"kind ∈ {list(DEB_KINDS)}")
    if not 1 <= months <= 120:
        raise ValueError("months entre 1 e 120 / months between 1 and 120")
    h = qlcore.anchored(h, settle)
    qlcore.ref_date(settle)
    dates, prev = _schedule(settle, maturity, months)
    start = accrual_start or prev
    n = len(dates)
    amort_w = [1.0 / n] * n if amort == "linear" else [0.0] * (n - 1) + [1.0]
    outstanding, flows, rows = 100.0, [], []
    d0 = start
    for i, d in enumerate(dates):
        du_p = calendar_br.business_days(d0, d)
        if kind == "IPCA+":
            factor = (1 + coupon_real) ** (du_p / 252)
        elif kind == "DI+":
            # The accrued part of the current period (before settle) is unknown CDI history: projected from settle,
            # with the past days at the curve's first forward (stated in assumptions).
            factor = _cdi_factor(h, max(d0, settle), d, 1.0)
            if d0 < settle:
                factor *= (1 + h.zeroRate(qlcore.qdate(dates[0]), qlcore.bus252(), qlcore.ql().Compounded,
                                          qlcore.ql().Annual).rate()) ** (calendar_br.business_days(d0, settle) / 252)
            factor *= (1 + issue_spread) ** (du_p / 252)
        else:  # %CDI
            factor = _cdi_factor(h, max(d0, settle), d, pct_cdi)
            if d0 < settle:
                r0 = h.zeroRate(qlcore.qdate(dates[0]), qlcore.bus252(), qlcore.ql().Compounded, qlcore.ql().Annual).rate()
                factor *= (1 + pct_cdi * ((1 + r0) ** (1 / 252) - 1)) ** calendar_br.business_days(d0, settle)
        interest = outstanding * (factor - 1)
        am = 100.0 * amort_w[i]
        flows.append((d, interest + am))
        rows.append({"date": d.isoformat(), "du": calendar_br.business_days(settle, d), "interest": interest,
                     "amortisation": am, "flow": interest + am, "outstanding_after": outstanding - am})
        outstanding -= am
        d0 = d

    if kind == "IPCA+":
        if real_rate is None:
            raise ValueError("IPCA+: informe real_rate (% a.a., p.ex. NTN-B de prazo próximo) / give real_rate")

        def pv(x):
            return _yield_pv(flows, settle, real_rate + x)

        def pv_flow(d, cf, x):
            return _yield_pv([(d, cf)], settle, real_rate + x)
        disc_note = {"pt": f"Desconto: curva real plana {real_rate:.4%} (NTN-B) + spread x, DU/252.",
                     "en": f"Discount: flat real curve {real_rate:.4%} (NTN-B) + spread x, DU/252."}
    else:
        Q = qlcore.ql()

        def pv(x):
            return _pv_curve(Q, h, settle, flows, x)

        def pv_flow(d, cf, x):
            return _pv_curve(Q, h, settle, [(d, cf)], x)
        disc_note = {"pt": "Desconto: curva DI1 × (1 + x)^(−DU/252); juros projetados pelos forwards do DI1.",
                     "en": "Discount: DI1 curve × (1 + x)^(−DU/252); interest projected from the DI1 forwards."}
    if price_pct is not None:
        x = _solve(pv, price_pct, -0.2, 0.5)
        value = price_pct
    else:
        x = market_spread if market_spread is not None else 0.0
        value = pv(x)
    for r, (d, cf) in zip(rows, flows):
        r["pv"] = pv_flow(d, cf, x) if x is not None else None
    out = {"engine": "QuantLib", "label": {"pt": "valor teórico (não é BVAL)", "en": "theoretical value (not BVAL)"},
           "kind": kind, "maturity": maturity.isoformat(), "settle": settle.isoformat(), "months": months, "amort": amort,
           "price_pct": value, "spread_bp": x * 1e4 if x is not None else None, "flows": rows,
           "curve": curve_info if kind != "IPCA+" else {"name": "flat real", "rate": real_rate, "day_count": "DU/252"},
           "inputs": {"issue_spread": issue_spread, "pct_cdi": pct_cdi, "coupon_real": coupon_real,
                      "market_spread": market_spread, "price_pct": price_pct, "real_rate": real_rate,
                      "accrual_start": start.isoformat()},
           "assumptions": [disc_note,
                           {"pt": "PU em % do VNA atualizado (100 = par); calendário nacional ANBIMA; cupons a cada "
                                  f"{months} meses contados do vencimento; amortização {amort}.",
                            "en": f"PU as % of the current VNA (100 = par); ANBIMA national calendar; coupons every "
                                  f"{months} months back from maturity; amortisation {amort}."},
                           {"pt": "Dias do período já decorridos (antes da liquidação) estimados pelo primeiro forward "
                                  "da curva, não pelo CDI realizado.",
                            "en": "Days of the current period already elapsed (before settlement) estimated at the "
                                  "curve's first forward, not the realised CDI."}]}
    if x is not None:
        out.update(_duration(flows, settle, value, lambda s: pv(x + s)))
    if kind == "%CDI" and x is not None:
        out["equivalent"] = {"pt": "spread DI+ equivalente", "en": "equivalent DI+ spread", "spread_bp": x * 1e4}
    return out


# ------------------------------------------------------------------ US

def _calls(spec: str | None) -> list[tuple[date, float]]:
    out = []
    for part in (spec or "").split(","):
        part = part.strip()
        if not part:
            continue
        d, _, p = part.partition(":")
        out.append((date.fromisoformat(d.strip()), float(p or 100)))
    return sorted(out)


def us_bond(*, coupon: float, maturity: date, settle: date, h, curve_info: dict, price: float | None = None,
            ytm: float | None = None, freq: int = 2, issue: date | None = None, calls: str | None = None,
            hw_a: float = 0.03, hw_sigma: float = 0.01, steps: int = 200) -> dict:
    """US fixed-rate bond (clean price per 100) with Z-spread off the curve and, with a call schedule, OAS."""
    Q = qlcore.ql()
    h = qlcore.anchored(h, settle)
    qset = qlcore.ref_date(settle)
    cal = Q.UnitedStates(Q.UnitedStates.GovernmentBond)
    dc = Q.ActualActual(Q.ActualActual.ISMA)
    frequency = {1: Q.Annual, 2: Q.Semiannual, 4: Q.Quarterly, 12: Q.Monthly}[freq]
    qmat = qlcore.qdate(maturity)
    start = qlcore.qdate(issue) if issue else qmat - Q.Period(int((maturity.year - settle.year + 1) * 12), Q.Months)
    sched = Q.Schedule(start, qmat, Q.Period(frequency), cal, Q.Unadjusted, Q.Unadjusted, Q.DateGeneration.Backward, False)
    bond = Q.FixedRateBond(0, 100.0, sched, [coupon], dc)
    bond.setPricingEngine(Q.DiscountingBondEngine(h))
    theo_clean = bond.cleanPrice()
    if price is None and ytm is not None:
        price = Q.BondFunctions.cleanPrice(bond, ytm, dc, Q.Compounded, frequency, qset)
    mkt = price if price is not None else theo_clean
    y = Q.BondFunctions.bondYield(bond, Q.BondPrice(mkt, Q.BondPrice.Clean), dc, Q.Compounded, frequency, qset)
    ir = Q.InterestRate(y, dc, Q.Compounded, frequency)
    z = Q.BondFunctions.zSpread(bond, Q.BondPrice(mkt, Q.BondPrice.Clean), h.currentLink(), dc, Q.Compounded,
                                frequency, qset)
    accrued = bond.accruedAmount(qset)
    out = {"engine": "QuantLib", "label": {"pt": "valor teórico (não é BVAL)", "en": "theoretical value (not BVAL)"},
           "coupon": coupon, "maturity": maturity.isoformat(), "settle": settle.isoformat(), "freq": freq,
           "clean_price": mkt, "dirty_price": mkt + accrued, "accrued": accrued, "ytm": y,
           "theoretical_clean": theo_clean, "theoretical_ytm": Q.BondFunctions.bondYield(
               bond, Q.BondPrice(theo_clean, Q.BondPrice.Clean), dc, Q.Compounded, frequency, qset),
           "z_spread_bp": z * 1e4,
           "modified_duration": Q.BondFunctions.duration(bond, ir, Q.Duration.Modified, qset),
           "macaulay_duration": Q.BondFunctions.duration(bond, ir, Q.Duration.Macaulay, qset),
           "convexity": Q.BondFunctions.convexity(bond, ir, qset),
           "dv01": Q.BondFunctions.basisPointValue(bond, ir, qset),
           "flows": [{"date": qlcore.iso(c.date()), "amount": c.amount(),
                      "df": h.discount(c.date()), "pv": c.amount() * h.discount(c.date())}
                     for c in bond.cashflows() if c.date() > qset],
           "curve": curve_info,
           "inputs": {"coupon": coupon, "price": price, "ytm": ytm, "freq": freq, "calls": calls},
           "assumptions": [{"pt": "Act/Act ICMA, cupons não ajustados, calendário de títulos do governo dos EUA; preço limpo por 100.",
                            "en": "Act/Act ICMA, unadjusted coupons, US government bond calendar; clean price per 100."},
                           {"pt": "Z-spread: spread constante (composto na frequência do cupom) sobre a curva que reprecifica o título.",
                            "en": "Z-spread: constant spread (compounded at the coupon frequency) over the curve that reprices the bond."}]}
    cs = _calls(calls)
    if cs:
        cal_sched = Q.CallabilitySchedule()
        for d, p in cs:
            cal_sched.append(Q.Callability(Q.BondPrice(p, Q.BondPrice.Clean), Q.Callability.Call, qlcore.qdate(d)))
        cb = Q.CallableFixedRateBond(0, 100.0, sched, [coupon], dc, Q.Following, 100.0, start, cal_sched)
        model = Q.HullWhite(h, hw_a, hw_sigma)
        cb.setPricingEngine(Q.TreeCallableFixedRateBondEngine(model, steps))
        oas = cb.OAS(mkt, h, dc, Q.Compounded, frequency, qset)
        out.update(callable=True, calls=[{"date": d.isoformat(), "price": p} for d, p in cs],
                   oas_bp=oas * 1e4, option_value=bond.cleanPrice() - cb.cleanPrice(),
                   callable_theoretical_clean=cb.cleanPrice(),
                   model={"name": "Hull-White 1F (árvore trinomial)", "a": hw_a, "sigma": hw_sigma, "steps": steps})
        out["assumptions"].append({"pt": f"OAS com Hull-White a={hw_a}, σ={hw_sigma} calibrado só à curva (sem superfície de swaptions).",
                                   "en": f"OAS with Hull-White a={hw_a}, σ={hw_sigma} fitted to the curve only (no swaption surface)."})
    return out
