"""Routes of the QuantLib pricers (pack "pricing"): CDSW, bond theoretical value (BOND/YAS QuantLib engine, DEB),
SWPM and the OVML exotics. Pure calculators: each answer depends only on the query and the public curves the app
already keeps (DI1, Treasury, SOFR); nothing the user types is stored. Without the pack every route answers 424
(packs.PackMissing) and the UI shows the install card.

    GET /api/cdsw     qlcds.h_cdsw
    GET /api/qlbond   market=br (kind=LTN|NTN-F|NTN-B|NTN-B-P|LFT|DI+|%CDI|IPCA+) or market=us
    GET /api/swpm     qlswaps.h_swpm
    GET /api/ovx      qlopts.h_ovx
"""

from . import qlbonds, qlcds, qlcore, qlopts, qlswaps
from .qlcore import num


def _pct(q, k):
    v = num(q.get(k))
    return v / 100 if v is not None else None


def h_cdsw(q):
    """CDSW: ISDA standard CDS — spread ↔ upfront, hazard, default probabilities, RPV01, CS01, IR01.
    q: spread_bp= | upfront_pct=, coupon_bp= (100), recovery= (0.4), tenor= years (5), notional=, side=buy|sell,
    model=isda|midpoint, curve=ust|sofr|flat, rate= % (flat)."""
    return qlcds.h_cdsw(q)


def h_qlbond(q):
    """Bond theoretical value off a curve (QuantLib; 'valor teórico', not BVAL).
    BR: kind=LTN|NTN-F|NTN-B|NTN-B-P|LFT&maturity=&rate=%|pu=&vna=&real_rate=% (curve=di|flat)
        kind=DI+|%CDI|IPCA+&maturity=&issue_spread=%&pct_cdi=%&coupon_real=%&months=6&amort=bullet|linear
        &accrual_start=&spread=% (market) | price=% of VNA &real_rate=% (IPCA+)
    US: market=us&coupon=%&maturity=&price=|ytm=%&freq=2&issue=&calls=YYYY-MM-DD:100,…&hw_a=&hw_sigma= (curve=ust|sofr|flat).
    Flat curve: curve=flat&curve_rate=% (&curve_date=)."""
    market = (q.get("market") or "br").lower()
    # the flat curve's rate is curve_rate= here: rate= is the bond's own market rate
    cq = {"curve": q.get("curve"), "rate": q.get("curve_rate"), "curve_date": q.get("curve_date")}
    maturity = qlcore.pdate(q.get("maturity"))
    if not maturity:
        raise ValueError("informe maturity=YYYY-MM-DD / give maturity=YYYY-MM-DD")
    if market == "us":
        h, info, ref = qlcore.curve(cq, "USD")
        settle = qlcore.pdate(q.get("settle"), ref)
        coupon = _pct(q, "coupon")
        if coupon is None:
            raise ValueError("informe coupon= (% a.a.) / give coupon= (% p.a.)")
        return qlbonds.us_bond(coupon=coupon, maturity=maturity, settle=settle, h=h, curve_info=info,
                               price=num(q.get("price")), ytm=_pct(q, "ytm"), freq=int(num(q.get("freq"), 2)),
                               issue=qlcore.pdate(q.get("issue")), calls=q.get("calls"),
                               hw_a=num(q.get("hw_a"), 0.03), hw_sigma=num(q.get("hw_sigma"), 0.01))
    if market != "br":
        raise ValueError("market ∈ ['br', 'us']")
    kind = (q.get("kind") or "LTN").upper().replace(" ", "+")
    h, info, ref = qlcore.curve(cq, "BRL")
    settle = qlcore.pdate(q.get("settle"), ref)
    if kind in qlbonds.KINDS_BR:
        return qlbonds.tesouro(kind, maturity, settle, h, info, rate=_pct(q, "rate"), pu=num(q.get("pu")),
                               vna=num(q.get("vna")), real_rate=_pct(q, "real_rate"))
    if kind in qlbonds.DEB_KINDS:
        pct_cdi = _pct(q, "pct_cdi")
        return qlbonds.debenture(kind, maturity, settle, h, info, issue_spread=_pct(q, "issue_spread") or 0.0,
                                 pct_cdi=pct_cdi if pct_cdi is not None else 1.0,
                                 coupon_real=_pct(q, "coupon_real") or 0.0, months=int(num(q.get("months"), 6)),
                                 amort="linear" if (q.get("amort") or "").lower() == "linear" else "bullet",
                                 accrual_start=qlcore.pdate(q.get("accrual_start")),
                                 market_spread=_pct(q, "spread"), price_pct=num(q.get("price")),
                                 real_rate=_pct(q, "real_rate"))
    raise ValueError(f"kind ∈ {list(qlbonds.KINDS_BR + qlbonds.DEB_KINDS)}")


def h_swpm(q):
    """SWPM: DI × pré (type=dipre) or SOFR OIS (type=sofr) — PV, par rate, DV01, cash flows, cross-checks."""
    return qlswaps.h_swpm(q)


def h_ovx(q):
    """OVML exotics: European / American (FD) / barrier / digital / Asian with Greeks."""
    return qlopts.h_ovx(q)


ROUTES_GET = [
    (r"^/api/cdsw$", h_cdsw),
    (r"^/api/qlbond$", h_qlbond),
    (r"^/api/swpm$", h_swpm),
    (r"^/api/ovx$", h_ovx),
]
