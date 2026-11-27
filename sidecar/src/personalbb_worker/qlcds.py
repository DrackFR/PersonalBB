"""CDSW: single-name / sovereign CDS under the ISDA standard model (QuantLib IsdaCdsEngine; MidPointCdsEngine as an
option), pack "pricing".

Standard contract (ISDA 2009 "Big Bang" + 2015 roll): fixed running coupon (100 or 500 bp, or any typed), quarterly
IMM schedule (CDS2015 rule, 20 Mar/Jun/Sep/Dec, weekends-only calendar, Following), Act/360 premium accrual with the
last period including the maturity day, accrued paid on default, accrual rebate at the step-in date (T+1), cash
settlement T+3, a flat hazard rate bootstrapped from the quoted (conventional) spread — the convention behind the
"spread ↔ upfront" conversion. Inputs: quoted spread OR upfront (% of notional), recovery (40 % senior / sovereign,
25 % subordinated by convention), tenor or maturity, notional, side, discount curve (USD: Treasury bootstrap / SOFR
proxy / flat; the ISDA model proper uses the IBOR/OIS swap curve, which has no free source — stated in `assumptions`).

Outputs: upfront (% and amount) and clean price (100 − upfront points), accrued, par spread, flat hazard rate,
survival and default probabilities by year, risky PV01 (the premium leg per 1 bp), CS01 (PV change for +1 bp of
quoted spread), IR01 (PV change for +1 bp parallel shift of the discount curve), jump-to-default.
Quotes are the user's or a proxy (EMBI / sovereign spread from other screens): the answer never claims a dealer quote.
"""

from datetime import date

from . import qlcore
from .qlcore import num

MODELS = ("isda", "midpoint")
RECOVERY_DEFAULT = 0.40


def _schedule(Q, td, mat):
    return Q.Schedule(td, mat, Q.Period(Q.Quarterly), Q.WeekendsOnly(), Q.Following, Q.Unadjusted,
                      Q.DateGeneration.CDS2015, False)


def _cds(Q, side, notional, upfront, coupon, sched, td):
    return Q.CreditDefaultSwap(side, notional, upfront, coupon, sched, Q.Following, Q.Actual360(), True, True,
                               td + 1, Q.WeekendsOnly().advance(td, 3, Q.Days), Q.FaceValueClaim(), Q.Actual360(True),
                               True, td, 3)


def _engine(Q, model, h, recovery, disc):
    if model == "midpoint":
        return Q.MidPointCdsEngine(h, recovery, disc)
    return Q.IsdaCdsEngine(h, recovery, disc)


def _hazard(Q, td, tenor_period, recovery, disc, model, spread=None, upfront=None, coupon=None):
    """Flat hazard curve from a conventional spread, or from an upfront with its running coupon."""
    pm = Q.CreditDefaultSwap.Midpoint if model == "midpoint" else Q.CreditDefaultSwap.ISDA
    cal = Q.WeekendsOnly()
    if spread is not None:
        helper = Q.SpreadCdsHelper(spread, tenor_period, 1, cal, Q.Quarterly, Q.Following, Q.DateGeneration.CDS2015,
                                   Q.Actual360(), recovery, disc, True, True, Q.Date(), Q.Actual360(True), True, pm)
    else:
        helper = Q.UpfrontCdsHelper(upfront, coupon, tenor_period, 1, cal, Q.Quarterly, Q.Following,
                                    Q.DateGeneration.CDS2015, Q.Actual360(), recovery, disc, 3, True, True, Q.Date(),
                                    Q.Actual360(True), True, pm)
    curve = Q.PiecewiseFlatHazardRate(td, [helper], Q.Actual365Fixed())
    curve.enableExtrapolation()
    return Q.DefaultProbabilityTermStructureHandle(curve)


def price(*, spread_bp: float | None = None, upfront_pct: float | None = None, coupon_bp: float = 100.0,
          recovery: float = RECOVERY_DEFAULT, tenor_years: int = 5, notional: float = 10_000_000.0, side: str = "buy",
          trade: date | None = None, model: str = "isda", disc=None, curve_info: dict | None = None) -> dict:
    """One CDS priced. Exactly one of spread_bp / upfront_pct. `disc` is a YieldTermStructureHandle (default flat 4 %)."""
    Q = qlcore.ql()
    if (spread_bp is None) == (upfront_pct is None):
        raise ValueError("informe spread_bp OU upfront_pct / give spread_bp OR upfront_pct")
    if model not in MODELS:
        raise ValueError(f"model ∈ {list(MODELS)}")
    if not 0 <= recovery < 1:
        raise ValueError("recovery entre 0 e 1 / recovery between 0 and 1")
    if not 1 <= tenor_years <= 30:
        raise ValueError("tenor 1–30 anos / tenor 1–30 years")
    if spread_bp is not None and not 0 < spread_bp < 10_000:
        raise ValueError("spread_bp entre 0 e 10000 / spread_bp between 0 and 10000")
    trade = trade or date.today()
    td = qlcore.ref_date(trade)
    if disc is None:
        disc, curve_info = qlcore.flat_curve(trade, 0.04, "USD")
    disc = qlcore.anchored(disc, trade)
    period = Q.Period(int(tenor_years), Q.Years)
    mat = Q.cdsMaturity(td, period, Q.DateGeneration.CDS2015)
    sched = _schedule(Q, td, mat)
    coupon = coupon_bp / 1e4
    side_q = Q.Protection.Buyer if side == "buy" else Q.Protection.Seller

    def build(spread=None, upfront=None, curve=None):
        h = _hazard(Q, td, period, recovery, curve or disc, model, spread=spread, upfront=upfront, coupon=coupon)
        par = _cds(Q, side_q, notional, 0.0, coupon, sched, td)
        par.setPricingEngine(_engine(Q, model, h, recovery, curve or disc))
        return h, par

    if spread_bp is not None:
        h, par = build(spread=spread_bp / 1e4)
        quoted = spread_bp / 1e4
    else:
        # The conventional spread whose flat-hazard bootstrap gives this upfront (bisection; upfront rises with spread)
        target, lo, hi = upfront_pct / 100, 1e-6, 0.5
        for _ in range(80):
            mid = (lo + hi) / 2
            if build(spread=mid)[1].fairUpfront() < target:
                lo = mid
            else:
                hi = mid
            if hi - lo < 1e-10:
                break
        quoted = (lo + hi) / 2
        h, par = build(spread=quoted)
    up = par.fairUpfront()  # fraction of notional paid by the protection buyer
    deal = _cds(Q, side_q, notional, up, coupon, sched, td)
    deal.setPricingEngine(_engine(Q, model, h, recovery, disc))
    rpv01 = abs(par.couponLegBPS())  # premium leg PV per 1 bp of running coupon (currency)
    pv_at_coupon = par.NPV()  # value of the contract struck at `coupon` without upfront (buyer's view if side=buy)

    # CS01: +1 bp of quoted spread (hazard rebuilt), IR01: +1 bp parallel on the discount curve, both on the no-upfront
    # contract (the value change of a position that paid today's upfront).
    _, bump = build(spread=quoted + 1e-4)
    cs01 = bump.NPV() - pv_at_coupon
    shifted = qlcore.shifted(disc, trade, 1.0)
    h_ir = h  # hazard held fixed: IR01 at constant default probabilities
    ir = _cds(Q, side_q, notional, 0.0, coupon, sched, td)
    ir.setPricingEngine(_engine(Q, model, h_ir, recovery, shifted))
    ir01 = ir.NPV() - pv_at_coupon

    years = []
    for y in range(1, int(tenor_years) + 1):
        d = Q.cdsMaturity(td, Q.Period(y, Q.Years), Q.DateGeneration.CDS2015)
        s = h.survivalProbability(d)
        years.append({"year": y, "date": qlcore.iso(d), "survival": s, "default_cum": 1 - s,
                      "default_marginal": (years[-1]["survival"] if years else 1.0) - s, "df": disc.discount(d)})
    acc_days = Q.Actual360(True).dayCount(sched[0], td + 1) if sched[0] < td + 1 else 0
    accrued = coupon * acc_days / 360 * notional
    sign = 1 if side == "buy" else -1
    hazard = h.hazardRate(1.0)
    return {
        "model": "ISDA standard (IsdaCdsEngine)" if model == "isda" else "Mid-point (MidPointCdsEngine)",
        "side": side, "notional": notional, "trade_date": trade.isoformat(), "maturity": qlcore.iso(mat),
        "schedule_start": qlcore.iso(sched[0]), "step_in": qlcore.iso(td + 1),
        "coupon_bp": coupon_bp, "quoted_spread_bp": quoted * 1e4, "par_spread_bp": par.fairSpread() * 1e4,
        "upfront_pct": up * 100, "upfront_amount": up * notional * sign, "points": up * 100,
        "clean_price": 100 - up * 100, "accrued_days": acc_days, "accrued_amount": accrued * sign,
        "cash_settlement": (up * notional - accrued) * sign,
        "hazard_rate": hazard, "credit_triangle": quoted / (1 - recovery),
        "rpv01": rpv01, "pv_at_coupon": pv_at_coupon, "pv_with_upfront": deal.NPV(),
        "cs01": cs01, "ir01": ir01, "jump_to_default": sign * (notional * (1 - recovery) - up * notional),
        "default_prob_maturity": 1 - h.survivalProbability(mat), "years": years,
        "inputs": {"spread_bp": spread_bp, "upfront_pct": upfront_pct, "coupon_bp": coupon_bp, "recovery": recovery,
                   "tenor_years": tenor_years, "notional": notional, "side": side, "trade_date": trade.isoformat()},
        "curve": curve_info,
        "assumptions": [
            {"pt": "Taxa de risco (hazard) plana calibrada ao spread cotado (convenção ISDA do spread convencional).",
             "en": "Flat hazard rate calibrated to the quoted spread (ISDA conventional-spread convention)."},
            {"pt": f"Recuperação {recovery:.0%} (convenção: 40 % sênior/soberano, 25 % subordinado).",
             "en": f"Recovery {recovery:.0%} (convention: 40% senior/sovereign, 25% subordinated)."},
            {"pt": "Cupom trimestral em datas IMM (regra CDS2015), Act/360, accrued pago no default, step-in T+1, liquidação T+3.",
             "en": "Quarterly coupon on IMM dates (CDS2015 rule), Act/360, accrued paid on default, step-in T+1, cash settle T+3."},
            {"pt": "O modelo ISDA usa a curva de swaps IBOR/OIS; aqui a curva de desconto é a indicada em 'curva' (aproximação).",
             "en": "The ISDA model uses the IBOR/OIS swap curve; the discount curve here is the one under 'curve' (approximation)."},
            {"pt": "Spread informado pelo usuário ou proxy (EMBI/soberano): não é cotação de dealer.",
             "en": "Spread typed by the user or a proxy (EMBI/sovereign): not a dealer quote."},
        ],
    }


def h_cdsw(q: dict) -> dict:
    """CDSW: GET /api/cdsw?spread_bp=150&coupon_bp=100&recovery=0.4&tenor=5&notional=10000000&side=buy&model=isda
    &curve=ust|sofr|flat&rate=4 (flat %) — or upfront_pct= instead of spread_bp."""
    disc, info, ref = qlcore.curve(q, "USD")
    trade = qlcore.pdate(q.get("trade"), date.today())
    if trade != ref:
        info = {**info, "note": f"curva de {ref.isoformat()} vista de {trade.isoformat()} (forwards mantidos) / "
                                f"curve of {ref} seen from {trade} (forwards kept)"}
    return price(spread_bp=num(q.get("spread_bp")), upfront_pct=num(q.get("upfront_pct")),
                 coupon_bp=num(q.get("coupon_bp"), 100.0), recovery=num(q.get("recovery"), RECOVERY_DEFAULT),
                 tenor_years=int(num(q.get("tenor"), 5)), notional=num(q.get("notional"), 10_000_000.0),
                 side="sell" if (q.get("side") or "").lower() == "sell" else "buy",
                 trade=trade, model=(q.get("model") or "isda").lower(), disc=disc, curve_info=info)
