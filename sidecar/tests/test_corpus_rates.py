from _isolation import TMP as _TMP  # noqa: F401

# Financial corpus (C10), DU/252 and CDI accrual: corpus/rates.json. Closed forms evaluated here; DU counted by a
# separate weekday loop over the holiday lists typed in corpus/calendars.json.

import unittest
from datetime import date, timedelta
from decimal import Decimal, localcontext

from corpus import check, check_all, load
from personalbb_worker import bonds, futures, quantdata

CASES = load("rates")
BR = {int(y): {date.fromisoformat(d) for d in ds} for y, ds in load("calendars")["CAL-BR-HOLIDAYS"]["expected"].items()}


def ref_business_days(a: date, n: int) -> list[date]:
    """n consecutive Brazilian business days from a (inclusive), by the corpus holiday lists."""
    out, d = [], a
    while len(out) < n:
        if d.weekday() < 5 and d not in BR[d.year]:
            out.append(d)
        d += timedelta(days=1)
    return out


def ref_du(a: date, b: date) -> int:
    return sum(1 for k in range((b - a).days) if (d := a + timedelta(days=k)).weekday() < 5 and d not in BR[d.year])


def ltn_pu_exact(rate: str, du: int) -> Decimal:
    """1000 / (1 + rate)^(du/252) in 50-digit decimal arithmetic from the decimal rate (no binary float anywhere)."""
    with localcontext() as ctx:
        ctx.prec = 50
        return Decimal(1000) / ((1 + Decimal(rate)).ln() * du / 252).exp()


def trunc6(x: Decimal) -> float:
    """Truncation to 6 decimals as integer arithmetic (floor of x * 10^6), not the product's Decimal.quantize."""
    return int(x * 10 ** 6) / 10 ** 6


def round6(x: Decimal) -> float:
    return int(x * 10 ** 6 + Decimal("0.5")) / 10 ** 6


class Di1Test(unittest.TestCase):
    def test_pu_dv01_and_round_trip(self):
        c = CASES["RT-DI1-PU"]
        i, e = c["inputs"], c["expected"]
        check(self, futures.pu_from_rate(i["rate"], i["du"]), e["pu"], c, msg="pu")
        check(self, futures.dv01(i["rate"], i["du"]), e["dv01"], c, msg="dv01 (analytic: product convention)")
        check(self, futures.rate_from_pu(e["pu"], i["du"]), i["rate"], c, msg="rate")
        # aux: the documented hand values
        self.assertAlmostEqual(100000 / 1.1, e["pu"], delta=1e-9)
        self.assertAlmostEqual(100000 / 1.1 / 1.1 * 1e-4, e["dv01"], delta=1e-13)

    def test_forward_and_flat_forward(self):
        c = CASES["RT-FORWARD"]
        (d1, r1), (d2, r2), at = c["inputs"]["v1"], c["inputs"]["v2"], c["inputs"]["at"]
        curve = [(d1, r1), (d2, r2)]
        check(self, futures.forward_rate(d1, r1, d2, r2), c["expected"]["forward"], c, msg="forward")
        check(self, 1.11 ** 2 / 1.10 - 1, c["expected"]["forward"], c, msg="hand forward")
        check(self, futures.interp_flat_forward(curve, at), 1.1 ** (1 / 3) * 1.11 ** (2 / 3) - 1, c, msg="flat-forward")
        check(self, futures.interp_flat_forward(curve, 50), r1, c, msg="before the first vertex")
        self.assertIsNone(futures.interp_flat_forward(curve, 300))                        # no extrapolation
        check(self, futures.interp_flat_forward(curve, d2), r2, c, msg="at a vertex")


class LtnTest(unittest.TestCase):
    def test_ltn_pu_is_truncated_not_rounded(self):
        c = CASES["RT-LTN"]
        i, e = c["inputs"], c["expected"]
        settle, mat = date.fromisoformat(i["settle"]), date.fromisoformat(i["maturity"])
        self.assertEqual(ref_du(settle, mat), e["du"])
        out = bonds.price("LTN", mat, i["rate"], settle=settle)
        self.assertEqual(out["du"], e["du"])
        check(self, out["pu"], e["pu"], c)
        # the case separates the two rules: truncation 892.857142, rounding 892.857143 (exact decimal arithmetic)
        exact = ltn_pu_exact(str(i["rate"]), e["du"])
        self.assertEqual(trunc6(exact), e["pu"])
        self.assertEqual(round6(exact), e["pu_if_rounded"])
        self.assertNotEqual(e["pu"], e["pu_if_rounded"])

    def test_ltn_second_settle(self):
        # A fractional exponent (130/252): the hand value is pinned in the case and re-derived here in exact decimal
        # arithmetic, so neither the float power nor the truncation helper is shared with bonds.py.
        c = CASES["RT-LTN"]
        i, e = c["inputs"], c["expected"]["second_settle"]
        s, mat = date.fromisoformat(e["settle"]), date.fromisoformat(i["maturity"])
        self.assertEqual(ref_du(s, mat), e["du"])
        self.assertEqual(trunc6(ltn_pu_exact(str(i["rate"]), e["du"])), e["pu"])
        out = bonds.price("LTN", mat, i["rate"], settle=s)
        self.assertEqual(out["du"], e["du"])
        check(self, out["pu"], e["pu"], c, msg="settle 2025-07-01")


class CdiTest(unittest.TestCase):
    def test_constant_rate_compounds_to_the_annual_rate(self):
        c = CASES["RT-CDI-CONSTANT"]
        i = c["inputs"]
        days = ref_business_days(date.fromisoformat(i["start"]), i["business_days"] + 1)
        daily = (1 + i["annual"]) ** (1 / 252) - 1
        idx = quantdata.cdi_index([d.isoformat() for d in days], {d.isoformat(): daily for d in days})
        self.assertEqual(idx[0], 1.0)
        check(self, idx[-1], c["expected"]["index_after_252_du"], c)

    def test_rate_of_a_day_accrues_into_the_next(self):
        # Product convention (see the case): Friday's rate shows on Carnaval Monday, a date only another market traded.
        c = CASES["RT-CDI-TIMING"]
        i = c["inputs"]
        idx = quantdata.cdi_index(i["dates"], i["rates"])
        want = [1.0, 1.0004, 1.0004 * 1.0005, 1.0004 * 1.0005, 1.0004 * 1.0005 * 1.0006]
        check_all(self, idx, want, c)
        check_all(self, want, c["expected"]["index"], c, msg="documented decimals")


if __name__ == "__main__":
    unittest.main()
