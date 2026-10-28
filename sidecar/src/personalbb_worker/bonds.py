"""Tesouro Nacional federal bond pricing under DU/252 (LTN, NTN-F, NTN-B, NTN-B Principal, LFT).

Follows the published Tesouro Direto methodology: truncation of the quote to 4
decimals and of the PU to 6. Results still need validation against Tesouro's
worked examples before being relied on (blueprint acceptance criterion).
"""

from datetime import date, timedelta
from decimal import ROUND_DOWN, Decimal

from .calendar_br import add_business_days, business_days

NTNF_COUPON = 48.80885          # 1000 * (1.10^(1/2) - 1), as published
NTNB_COUPON_RATE = 0.029563     # (1.06^(1/2) - 1), as published

KINDS = ("LTN", "NTN-F", "NTN-B", "NTN-B-P", "LFT")


def trunc(x: float, places: int) -> float:
    q = Decimal(1).scaleb(-places)
    return float(Decimal(repr(x)).quantize(q, rounding=ROUND_DOWN))


def _add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    last = (date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)).day
    return date(year, month, min(d.day, last))


def coupon_dates(maturity: date, settle: date) -> list[date]:
    out = []
    d = maturity
    while d > settle:
        out.append(d)
        d = _add_months(d, -6)
    return sorted(out)


def _flows(kind: str, maturity: date, settle: date) -> list[tuple[date, float]]:
    """Cash flows per unit: LTN/NTN-F in R$ per 1000 face, NTN-B/LFT as % of VNA."""
    if kind == "LTN":
        return [(maturity, 1000.0)]
    if kind == "NTN-F":
        ds = coupon_dates(maturity, settle)
        return [(d, NTNF_COUPON + (1000.0 if d == maturity else 0.0)) for d in ds]
    if kind == "NTN-B":
        ds = coupon_dates(maturity, settle)
        return [(d, NTNB_COUPON_RATE * 100 + (100.0 if d == maturity else 0.0)) for d in ds]
    if kind in ("NTN-B-P", "LFT"):
        return [(maturity, 100.0)]
    raise ValueError(f"unknown bond kind {kind}")


def _pv(flows, settle: date, y: float):
    table = []
    total = 0.0
    for d, cf in flows:
        du = business_days(settle, d)
        disc = (1 + y) ** (du / 252)
        pv = cf / disc
        total += pv
        table.append({"date": d.isoformat(), "du": du, "cf": cf, "pv": pv, "t": du / 252})
    return total, table


def price(kind: str, maturity: date, rate: float, settle: date | None = None, vna: float | None = None) -> dict:
    kind = kind.upper()
    settle = settle or add_business_days(date.today(), 1)
    flows = _flows(kind, maturity, settle)
    total, table = _pv(flows, settle, rate)

    result = {"kind": kind, "maturity": maturity.isoformat(), "settle": settle.isoformat(), "rate": rate,
              "flows": table, "vna": vna}
    if kind in ("LTN", "NTN-F"):
        pu = trunc(total, 6)
        result.update(pu=pu, quote=None)
    else:
        quote = trunc(total, 4)  # cotação, % of VNA
        result.update(quote=quote, pu=trunc(vna * quote / 100, 6) if vna else None)

    # Duration and DV01 on the untruncated present value.
    mac = sum(f["t"] * f["pv"] for f in table) / total if total else 0.0
    mod = mac / (1 + rate)
    result.update(
        macaulay=mac,
        modified=mod,
        dv01=mod * (result["pu"] or total) * 1e-4,
        du=business_days(settle, maturity),
        scenarios=[
            {"bp": bp, "value": _pv(flows, settle, rate + bp / 10000)[0]}
            for bp in (-100, -50, -25, 0, 25, 50, 100)
        ],
    )
    return result


def yield_from_price(kind: str, maturity: date, target: float, settle: date | None = None) -> float:
    """Solve the rate from a PU (LTN/NTN-F) or a cotação % (NTN-B, NTN-B-P, LFT) by bisection."""
    settle = settle or add_business_days(date.today(), 1)
    flows = _flows(kind.upper(), maturity, settle)
    lo, hi = -0.5, 2.0
    for _ in range(200):
        mid = (lo + hi) / 2
        if _pv(flows, settle, mid)[0] > target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2
