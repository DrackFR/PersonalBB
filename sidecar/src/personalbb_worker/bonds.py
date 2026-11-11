"""Tesouro Nacional federal bond pricing under DU/252 (LTN, NTN-F, NTN-B, NTN-B Principal, LFT).

Two methods:

  method="simple" (default, unchanged API): float arithmetic, PU truncated to 6
      decimals and the cotação to 4; NTN-B coupon 2.9563 % of VNA.
  method="stn": the full STN rule table ("Metodologia de Cálculo dos Títulos
      Públicos Federais Ofertados nos Leilões", Tabela 3) in Decimal arithmetic:
      rate T-6 (in %), exponent du/252 T-14, discounted flows A-9 (NTN-F) /
      A-10 (NTN-B), NTN-B coupon 2.956301 (100 × ((1,06)^½ − 1) A-6 — the value
      in the STN worked example), PU T-6, cotação T-4, VNA T-6. It reproduces the
      STN worked examples (settlement 21/05/2008) digit for digit and the
      Tesouro Direto published PUs to the cent (see tesouro.py / test_tesouro.py).

The simple NTN-B coupon (2.9563) is 1e-6 % of VNA short per flow; on long NTN-Bs
that moves the PU by up to ~R$ 0.005 and is visible against Tesouro Direto
(NTN-B 2032 buy 26/10/2026: simple 4395.116258 vs published 4395.12). The
default stays "simple" only because tests/test_calendar_bonds.py pins 2.9563.

Rust kernels (native.py; sidecar/native/src/bonds.rs), bit-identical to the `_py` references: the float present
value `_pv` and its scenario batch, the bisection of yield_from_price and the DU walk `_dus`. The STN Decimal
arithmetic (`_pv_stn`, trunc/dtrunc/dround) stays Python.
"""

from datetime import date, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, localcontext
from functools import lru_cache

from . import native
from .calendar_br import add_business_days, business_days

NTNF_COUPON = 48.80885          # 1000 * (1.10^(1/2) - 1), A-5, as published
NTNB_COUPON_RATE = 0.029563     # simple method (legacy; see module docstring)
NTNB_COUPON_STN = "2.956301"    # 100 * (1.06^(1/2) - 1), A-6, STN worked example

KINDS = ("LTN", "NTN-F", "NTN-B", "NTN-B-P", "LFT")
METHODS = ("simple", "stn")


def trunc(x: float, places: int) -> float:
    q = Decimal(1).scaleb(-places)
    return float(Decimal(repr(x)).quantize(q, rounding=ROUND_DOWN))


def dtrunc(x, places: int) -> Decimal:
    """Truncate (T-n in the STN tables) a Decimal/str/float to `places` decimals."""
    d = x if isinstance(x, Decimal) else Decimal(repr(x) if isinstance(x, float) else str(x))
    return d.quantize(Decimal(1).scaleb(-places), rounding=ROUND_DOWN)


def dround(x, places: int) -> Decimal:
    """Round half up (A-n in the STN tables)."""
    d = x if isinstance(x, Decimal) else Decimal(repr(x) if isinstance(x, float) else str(x))
    return d.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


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


def _flows(kind: str, maturity: date, settle: date, method: str = "simple") -> list[tuple[date, float]]:
    """Cash flows per unit: LTN/NTN-F in R$ per 1000 face, NTN-B/LFT as % of VNA."""
    if kind == "LTN":
        return [(maturity, 1000.0)]
    if kind == "NTN-F":
        ds = coupon_dates(maturity, settle)
        return [(d, NTNF_COUPON + (1000.0 if d == maturity else 0.0)) for d in ds]
    if kind == "NTN-B":
        ds = coupon_dates(maturity, settle)
        c = float(NTNB_COUPON_STN) if method == "stn" else NTNB_COUPON_RATE * 100
        return [(d, c + (100.0 if d == maturity else 0.0)) for d in ds]
    if kind in ("NTN-B-P", "LFT"):
        return [(maturity, 100.0)]
    raise ValueError(f"unknown bond kind {kind}")


@lru_cache(maxsize=2048)
def _dus(settle: date, dates: tuple[date, ...]) -> tuple[int, ...]:
    """DU from settle to each (ascending) date, counted incrementally: one calendar walk per
    bond instead of one per flow per scenario (a 2060 NTN-B took >1 s otherwise)."""
    nat = native.module()
    kernel = getattr(nat, "bonds_dus", None)  # built with the calendar_br feature only
    if kernel is not None and type(settle) is date and all(type(d) is date for d in dates):
        return tuple(kernel(settle.toordinal(), [d.toordinal() for d in dates]))
    return _dus_py(settle, dates)


def _dus_py(settle: date, dates: tuple[date, ...]) -> tuple[int, ...]:
    """Reference implementation of the Rust twin (native/src/bonds.rs, bonds_dus) that _dus runs when the extension
    is built (native.py). Change both together; test_native_bonds checks that they agree exactly."""
    out, acc, prev = [], 0, settle
    for d in dates:
        if d > prev:
            acc += business_days(prev, d)
            prev = d
        out.append(acc)
    return tuple(out)


def _num(x) -> bool:
    """A float, or an int the kernels convert exactly (|x| < 2**53): the inputs bonds.rs twins bit for bit."""
    return type(x) is float or (type(x) is int and -(1 << 53) < x < 1 << 53)


def _pv(flows, settle: date, y: float):
    nat = native.module()
    if nat is not None and _num(y) and all(type(cf) is float for _, cf in flows):
        dus = _dus(settle, tuple(d for d, _ in flows))
        r = nat.bonds_pv([cf for _, cf in flows], list(dus), y)
        if r is not None:
            total, pvs = r
            return total, [{"date": d.isoformat(), "du": du, "cf": cf, "pv": pv, "t": du / 252}
                           for (d, cf), du, pv in zip(flows, dus, pvs)]
    return _pv_py(flows, settle, y)


def _pv_totals(flows, settle: date, ys: list) -> list[float]:
    """[_pv(flows, settle, y)[0] for y in ys] in one kernel call (price()'s rate scenarios)."""
    nat = native.module()
    if nat is not None and all(_num(y) for y in ys) and all(type(cf) is float for _, cf in flows):
        dus = _dus(settle, tuple(d for d, _ in flows))
        r = nat.bonds_pv_totals([cf for _, cf in flows], list(dus), ys)
        if r is not None:
            return r
    return [_pv_py(flows, settle, y)[0] for y in ys]


def _pv_py(flows, settle: date, y: float):
    """Reference implementation of the Rust twin (native/src/bonds.rs, pv) that _pv / _pv_totals run when the
    extension is built (native.py). Change both together; test_native_bonds checks that they agree exactly."""
    table = []
    total = 0.0
    dus = _dus(settle, tuple(d for d, _ in flows))
    for (d, cf), du in zip(flows, dus):
        disc = (1 + y) ** (du / 252)
        pv = cf / disc
        total += pv
        table.append({"date": d.isoformat(), "du": du, "cf": cf, "pv": pv, "t": du / 252})
    return total, table


# Discounted-flow rounding per STN Tabela 3 (None: single flow, truncated directly).
_STN_PV_ROUND = {"NTN-F": 9, "NTN-B": 10}


def _pv_stn(kind: str, flows, settle: date, rate: float) -> tuple[Decimal, list[dict]]:
    """Sum of discounted flows under the STN rules (Decimal, 40 significant digits)."""
    with localcontext() as ctx:
        ctx.prec = 40
        base = 1 + dtrunc(Decimal(repr(rate)) * 100, 6) / 100       # taxa % a.a. T-6
        places = _STN_PV_ROUND.get(kind)
        total = Decimal(0)
        table = []
        for (d, cf), du in zip(flows, _dus(settle, tuple(d for d, _ in flows))):
            expo = dtrunc(Decimal(du) / 252, 14)                     # exponencial de dias T-14
            dcf = dround(cf, 6) if kind != "NTN-F" else dround(cf, 5)
            pv = dcf / base ** expo
            if places:
                pv = dround(pv, places)
            total += pv
            table.append({"date": d.isoformat(), "du": du, "cf": float(dcf), "pv": float(pv), "t": float(expo)})
        return total, table


def price(kind: str, maturity: date, rate: float, settle: date | None = None, vna: float | None = None,
          method: str = "simple") -> dict:
    kind = kind.upper()
    if method not in METHODS:
        raise ValueError(f"method must be one of {METHODS}")
    settle = settle or add_business_days(date.today(), 1)
    flows = _flows(kind, maturity, settle, method)
    total, table = _pv(flows, settle, rate)

    result = {"kind": kind, "maturity": maturity.isoformat(), "settle": settle.isoformat(), "rate": rate,
              "flows": table, "vna": vna, "method": method}
    if method == "stn":
        exact, table = _pv_stn(kind, flows, settle, rate)
        result["flows"] = table
        if kind in ("LTN", "NTN-F"):
            result.update(pu=float(dtrunc(exact, 6)), quote=None)
        else:
            quote = dtrunc(exact, 4)
            result.update(quote=float(quote),
                          pu=float(dtrunc(dtrunc(vna, 6) * quote / 100, 6)) if vna else None)
    elif kind in ("LTN", "NTN-F"):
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
            {"bp": bp, "value": v}
            for bp, v in zip(_SCENARIO_BP, _pv_totals(flows, settle, [rate + bp / 10000 for bp in _SCENARIO_BP]))
        ],
    )
    return result


_SCENARIO_BP = (-100, -50, -25, 0, 25, 50, 100)


def yield_from_price(kind: str, maturity: date, target: float, settle: date | None = None,
                     method: str = "simple") -> float:
    """Solve the rate from a PU (LTN/NTN-F) or a cotação % (NTN-B, NTN-B-P, LFT) by bisection."""
    settle = settle or add_business_days(date.today(), 1)
    flows = _flows(kind.upper(), maturity, settle, method)
    nat = native.module()
    if nat is not None and _num(target) and all(type(cf) is float for _, cf in flows):
        dus = _dus(settle, tuple(d for d, _ in flows))
        y = nat.bonds_bisect([cf for _, cf in flows], list(dus), target, -0.5, 2.0, 200)
        if y is not None:
            return y
    return _bisect_py(flows, settle, target)


def _bisect_py(flows, settle: date, target: float) -> float:
    """Reference implementation of the Rust twin (native/src/bonds.rs, bonds_bisect) that yield_from_price runs when
    the extension is built (native.py). Change both together; test_native_bonds checks that they agree exactly."""
    lo, hi = -0.5, 2.0
    for _ in range(200):
        mid = (lo + hi) / 2
        if _pv_py(flows, settle, mid)[0] > target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2
