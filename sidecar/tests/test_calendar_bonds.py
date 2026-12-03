"""Tests for personalbb_worker.calendar_br and personalbb_worker.bonds (stdlib unittest only).

Expected values are derived independently of the code under test: Easter dates and
holidays are hard-coded from the published calendar, DU counts use a local naive counter
over a hard-coded holiday list, and bond PVs are recomputed from the formulas by hand.
All pricing uses an explicit ``settle`` (never date.today()).
"""

import _isolation  # noqa: F401  (must stay the first import: pins state/data dirs and PROFILE=test)

import unittest
from datetime import date, timedelta
from decimal import ROUND_DOWN, Decimal

from personalbb_worker import bonds
from personalbb_worker.calendar_br import add_business_days, business_days, easter, holidays, is_business_day

# Independent hard-coded national holidays for 2025-06-02 .. 2027-05-15 (weekend ones omitted:
# the naive counter below skips weekends anyway).
_HOL = {
    date(2025, 6, 19),   # Corpus Christi
    date(2025, 11, 20),  # Consciencia Negra
    date(2025, 12, 25),
    date(2026, 1, 1),
    date(2026, 2, 16), date(2026, 2, 17),  # Carnival (Easter 2026-04-05)
    date(2026, 4, 3),    # Good Friday
    date(2026, 4, 21),
    date(2026, 5, 1),
    date(2026, 6, 4),    # Corpus Christi
    date(2026, 9, 7),
    date(2026, 10, 12),
    date(2026, 11, 2),
    date(2026, 11, 20),
    date(2026, 12, 25),
    date(2027, 1, 1),
    date(2027, 2, 8), date(2027, 2, 9),    # Carnival (Easter 2027-03-28)
    date(2027, 3, 26),   # Good Friday
    date(2027, 4, 21),
}


def _du(a: date, b: date) -> int:
    """Naive independent DU count over [a, b)."""
    n, d = 0, a
    while d < b:
        if d.weekday() < 5 and d not in _HOL:
            n += 1
        d += timedelta(days=1)
    return n


def _trunc_dec(x, places):
    return float(Decimal(repr(x)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_DOWN))


class EasterTests(unittest.TestCase):
    def test_known_years(self):
        known = {
            2000: date(2000, 4, 23),
            2019: date(2019, 4, 21),
            2024: date(2024, 3, 31),
            2025: date(2025, 4, 20),
            2026: date(2026, 4, 5),
            2027: date(2027, 3, 28),
            2038: date(2038, 4, 25),
        }
        for year, expected in known.items():
            with self.subTest(year=year):
                self.assertEqual(easter(year), expected)

    def test_always_sunday_in_range(self):
        for year in range(1990, 2061):
            with self.subTest(year=year):
                e = easter(year)
                self.assertEqual(e.weekday(), 6)
                self.assertTrue(date(year, 3, 22) <= e <= date(year, 4, 25))


class HolidaysTests(unittest.TestCase):
    def test_fixed_holidays(self):
        h = holidays(2025)
        for md in [(1, 1), (4, 21), (5, 1), (9, 7), (10, 12), (11, 2), (11, 15), (12, 25)]:
            self.assertIn(date(2025, *md), h)

    def test_movable_2024(self):
        h = holidays(2024)  # Easter 2024-03-31
        self.assertIn(date(2024, 2, 12), h)  # Carnival Monday
        self.assertIn(date(2024, 2, 13), h)  # Carnival Tuesday
        self.assertIn(date(2024, 3, 29), h)  # Good Friday
        self.assertIn(date(2024, 5, 30), h)  # Corpus Christi

    def test_movable_2025(self):
        h = holidays(2025)  # Easter 2025-04-20
        self.assertIn(date(2025, 3, 3), h)
        self.assertIn(date(2025, 3, 4), h)
        self.assertIn(date(2025, 4, 18), h)
        self.assertIn(date(2025, 6, 19), h)

    def test_movable_2026(self):
        h = holidays(2026)  # Easter 2026-04-05
        self.assertIn(date(2026, 2, 16), h)
        self.assertIn(date(2026, 2, 17), h)
        self.assertIn(date(2026, 4, 3), h)
        self.assertIn(date(2026, 6, 4), h)

    def test_carnival_offsets_match_easter(self):
        for year in (2023, 2024, 2025, 2026, 2030):
            e = easter(year)
            h = holidays(year)
            self.assertIn(e - timedelta(days=48), h)
            self.assertIn(e - timedelta(days=47), h)
            self.assertIn(e - timedelta(days=2), h)
            self.assertIn(e + timedelta(days=60), h)

    def test_nov_20_only_from_2024(self):
        self.assertNotIn(date(2023, 11, 20), holidays(2023))
        self.assertNotIn(date(2020, 11, 20), holidays(2020))
        self.assertIn(date(2024, 11, 20), holidays(2024))
        self.assertIn(date(2025, 11, 20), holidays(2025))

    def test_counts(self):
        # 8 fixed + 4 movable (no overlaps in these years); +1 from 2024.
        self.assertEqual(len(holidays(2023)), 12)
        self.assertEqual(len(holidays(2024)), 13)

    def test_returns_frozenset(self):
        self.assertIsInstance(holidays(2025), frozenset)


class BusinessDayTests(unittest.TestCase):
    def test_is_business_day(self):
        self.assertTrue(is_business_day(date(2025, 1, 6)))    # Monday
        self.assertFalse(is_business_day(date(2025, 1, 4)))   # Saturday
        self.assertFalse(is_business_day(date(2025, 1, 5)))   # Sunday
        self.assertFalse(is_business_day(date(2025, 4, 21)))  # Tiradentes (Monday)
        self.assertFalse(is_business_day(date(2025, 4, 18)))  # Good Friday
        self.assertFalse(is_business_day(date(2024, 11, 20))) # Wednesday holiday from 2024
        self.assertTrue(is_business_day(date(2023, 11, 20)))  # Monday, not yet a holiday

    def test_business_days_half_open(self):
        mon = date(2025, 1, 6)
        self.assertEqual(business_days(mon, mon + timedelta(days=1)), 1)   # includes start
        self.assertEqual(business_days(mon, date(2025, 1, 13)), 5)         # excludes end (Mon)
        self.assertEqual(business_days(mon, date(2025, 1, 14)), 6)
        self.assertEqual(business_days(date(2025, 1, 3), date(2025, 1, 6)), 1)  # Fri -> Mon
        self.assertEqual(business_days(date(2025, 1, 4), date(2025, 1, 6)), 0)  # Sat -> Mon

    def test_business_days_end_not_after_start(self):
        d = date(2025, 3, 10)
        self.assertEqual(business_days(d, d), 0)
        self.assertEqual(business_days(d, d - timedelta(days=1)), 0)
        self.assertEqual(business_days(date(2025, 6, 1), date(2025, 1, 1)), 0)

    def test_business_days_skips_holidays(self):
        # Apr 14..24 2025: 14,15,16,17 + 22,23,24 (18 Good Friday, 21 Tiradentes are holidays).
        self.assertEqual(business_days(date(2025, 4, 14), date(2025, 4, 25)), 7)

    def test_business_days_matches_independent_counter(self):
        for a, b in [(date(2025, 6, 2), date(2027, 1, 1)), (date(2026, 6, 1), date(2027, 5, 15))]:
            with self.subTest(a=a, b=b):
                self.assertEqual(business_days(a, b), _du(a, b))

    def test_add_business_days_weekend(self):
        self.assertEqual(add_business_days(date(2025, 1, 3), 1), date(2025, 1, 6))   # Fri + 1 = Mon
        self.assertEqual(add_business_days(date(2025, 1, 3), 5), date(2025, 1, 10))
        self.assertEqual(add_business_days(date(2025, 1, 4), 1), date(2025, 1, 6))   # Sat + 1 = Mon

    def test_add_business_days_holidays(self):
        # Thu 2025-04-17 +1: Fri 18 holiday, weekend, Mon 21 holiday -> Tue 22.
        self.assertEqual(add_business_days(date(2025, 4, 17), 1), date(2025, 4, 22))
        # Thu 2025-04-17 +3 -> 22, 23, 24
        self.assertEqual(add_business_days(date(2025, 4, 17), 3), date(2025, 4, 24))

    def test_add_business_days_zero(self):
        self.assertEqual(add_business_days(date(2025, 1, 4), 0), date(2025, 1, 4))

    def test_add_then_count_roundtrip(self):
        start = date(2025, 4, 14)
        for n in range(0, 40):
            with self.subTest(n=n):
                end = add_business_days(start, n)
                # start is a business day, end is the n-th business day after it.
                self.assertEqual(business_days(start, end), n)


class TruncTests(unittest.TestCase):
    def test_trunc_basic(self):
        self.assertEqual(bonds.trunc(1.23456789, 4), 1.2345)
        self.assertEqual(bonds.trunc(1.99999999, 4), 1.9999)
        self.assertEqual(bonds.trunc(0.99999999, 6), 0.999999)
        self.assertEqual(bonds.trunc(123.4567899, 6), 123.456789)
        self.assertEqual(bonds.trunc(2.0, 4), 2.0)

    def test_trunc_toward_zero(self):
        self.assertEqual(bonds.trunc(-1.23459, 4), -1.2345)


class CouponDatesTests(unittest.TestCase):
    def test_semiannual_backwards_from_maturity(self):
        ds = bonds.coupon_dates(date(2031, 1, 1), date(2025, 6, 2))
        self.assertEqual(ds[0], date(2025, 7, 1))
        self.assertEqual(ds[-1], date(2031, 1, 1))
        self.assertEqual(len(ds), 12)
        self.assertEqual(ds, sorted(ds))
        for a, b in zip(ds, ds[1:]):
            self.assertEqual(a.day, 1)
            self.assertIn((b.year - a.year) * 12 + b.month - a.month, (6,))

    def test_strictly_after_settle(self):
        ds = bonds.coupon_dates(date(2027, 1, 1), date(2026, 7, 1))
        self.assertEqual(ds, [date(2027, 1, 1)])

    def test_mid_month_maturity(self):
        ds = bonds.coupon_dates(date(2027, 5, 15), date(2026, 6, 1))
        self.assertEqual(ds, [date(2026, 11, 15), date(2027, 5, 15)])

    def test_maturity_at_or_before_settle_is_empty(self):
        self.assertEqual(bonds.coupon_dates(date(2026, 1, 1), date(2026, 1, 1)), [])

    def test_day_31_maturity_does_not_crash(self):
        bonds.coupon_dates(date(2026, 8, 31), date(2026, 1, 1))


class PriceLTNTests(unittest.TestCase):
    settle = date(2025, 6, 2)
    maturity = date(2027, 1, 1)
    rate = 0.12

    def setUp(self):
        self.r = bonds.price("LTN", self.maturity, self.rate, settle=self.settle)
        self.du = _du(self.settle, self.maturity)
        self.raw = 1000.0 / (1 + self.rate) ** (self.du / 252)

    def test_pu_matches_formula_and_truncates_6(self):
        self.assertEqual(self.r["du"], self.du)
        self.assertIsNone(self.r["quote"])
        self.assertLessEqual(self.r["pu"], self.raw)
        self.assertAlmostEqual(self.r["pu"], self.raw, delta=1e-6 + 1e-9)
        self.assertEqual(self.r["pu"], _trunc_dec(self.raw, 6))
        self.assertEqual(round(self.r["pu"], 6), self.r["pu"])

    def test_metadata_and_flows(self):
        self.assertEqual(self.r["kind"], "LTN")
        self.assertEqual(self.r["maturity"], "2027-01-01")
        self.assertEqual(self.r["settle"], "2025-06-02")
        self.assertEqual(len(self.r["flows"]), 1)
        f = self.r["flows"][0]
        self.assertEqual(f["date"], "2027-01-01")
        self.assertEqual(f["du"], self.du)
        self.assertEqual(f["cf"], 1000.0)
        self.assertAlmostEqual(f["t"], self.du / 252)

    def test_duration_is_time_to_maturity(self):
        self.assertAlmostEqual(self.r["macaulay"], self.du / 252, places=12)
        self.assertAlmostEqual(self.r["modified"], self.du / 252 / (1 + self.rate), places=12)
        self.assertLess(self.r["modified"], self.r["macaulay"])

    def test_dv01(self):
        self.assertGreater(self.r["dv01"], 0)
        self.assertAlmostEqual(self.r["dv01"], self.r["modified"] * self.r["pu"] * 1e-4, places=12)
        # Compare to a central finite difference from the scenarios (+/-25bp): per 1bp.
        sc = {s["bp"]: s["value"] for s in self.r["scenarios"]}
        fd = (sc[-25] - sc[25]) / 50
        self.assertAlmostEqual(self.r["dv01"] / fd, 1.0, delta=0.01)

    def test_lowercase_kind_accepted(self):
        r = bonds.price("ltn", self.maturity, self.rate, settle=self.settle)
        self.assertEqual(r["kind"], "LTN")
        self.assertEqual(r["pu"], self.r["pu"])


class PriceNTNFTests(unittest.TestCase):
    settle = date(2026, 6, 1)
    maturity = date(2027, 1, 1)
    rate = 0.13

    def test_pu(self):
        r = bonds.price("NTN-F", self.maturity, self.rate, settle=self.settle)
        c = 48.80885
        du1 = _du(self.settle, date(2026, 7, 1))
        du2 = _du(self.settle, self.maturity)
        raw = c / (1 + self.rate) ** (du1 / 252) + (c + 1000) / (1 + self.rate) ** (du2 / 252)
        self.assertEqual([f["date"] for f in r["flows"]], ["2026-07-01", "2027-01-01"])
        self.assertEqual([f["du"] for f in r["flows"]], [du1, du2])
        self.assertAlmostEqual(r["flows"][0]["cf"], c)
        self.assertAlmostEqual(r["flows"][1]["cf"], c + 1000.0)
        self.assertIsNone(r["quote"])
        self.assertLessEqual(r["pu"], raw)
        self.assertAlmostEqual(r["pu"], raw, delta=1e-6 + 1e-9)
        self.assertEqual(r["pu"], _trunc_dec(raw, 6))
        self.assertEqual(r["du"], du2)

    def test_duration_between_coupon_and_maturity(self):
        r = bonds.price("NTN-F", self.maturity, self.rate, settle=self.settle)
        t1 = _du(self.settle, date(2026, 7, 1)) / 252
        t2 = _du(self.settle, self.maturity) / 252
        self.assertTrue(t1 < r["macaulay"] < t2)
        self.assertLess(r["modified"], r["macaulay"])
        self.assertGreater(r["dv01"], 0)

    def test_par_like_coupon_bond_price_near_1000_when_yield_is_coupon_rate(self):
        # Coupon is 10% a.a. (semiannual compounding); at 10% a.a. the price is ~1000 for a
        # coupon date right after settlement (accrued ignored by construction -> a bit above).
        r = bonds.price("NTN-F", date(2031, 1, 1), 0.10, settle=date(2025, 6, 2))
        self.assertTrue(950 < r["pu"] < 1100)


class PriceNTNBTests(unittest.TestCase):
    settle = date(2026, 6, 1)
    maturity = date(2027, 5, 15)
    rate = 0.07
    vna = 4500.123456

    def setUp(self):
        self.r = bonds.price("NTN-B", self.maturity, self.rate, settle=self.settle, vna=self.vna)
        c = 0.029563 * 100
        self.du1 = _du(self.settle, date(2026, 11, 15))
        self.du2 = _du(self.settle, self.maturity)
        self.raw = c / (1 + self.rate) ** (self.du1 / 252) + (c + 100) / (1 + self.rate) ** (self.du2 / 252)

    def test_quote_truncates_4(self):
        self.assertEqual([f["date"] for f in self.r["flows"]], ["2026-11-15", "2027-05-15"])
        self.assertEqual([f["du"] for f in self.r["flows"]], [self.du1, self.du2])
        self.assertAlmostEqual(self.r["flows"][0]["cf"], 2.9563)
        self.assertAlmostEqual(self.r["flows"][1]["cf"], 102.9563)
        self.assertLessEqual(self.r["quote"], self.raw)
        self.assertAlmostEqual(self.r["quote"], self.raw, delta=1e-4 + 1e-9)
        self.assertEqual(self.r["quote"], _trunc_dec(self.raw, 4))
        self.assertEqual(round(self.r["quote"], 4), self.r["quote"])

    def test_pu_from_vna_truncates_6(self):
        expected = float((Decimal(repr(self.vna)) * Decimal(repr(self.r["quote"])) / 100)
                         .quantize(Decimal("0.000001"), rounding=ROUND_DOWN))
        self.assertAlmostEqual(self.r["pu"], expected, delta=2e-6)
        self.assertEqual(round(self.r["pu"], 6), self.r["pu"])
        self.assertEqual(self.r["vna"], self.vna)

    def test_without_vna_pu_is_none(self):
        r = bonds.price("NTN-B", self.maturity, self.rate, settle=self.settle)
        self.assertIsNone(r["pu"])
        self.assertIsNotNone(r["quote"])
        self.assertGreater(r["dv01"], 0)  # falls back to the untruncated total (% of VNA)

    def test_duration(self):
        t1, t2 = self.du1 / 252, self.du2 / 252
        self.assertTrue(t1 < self.r["macaulay"] < t2)
        self.assertLess(self.r["modified"], self.r["macaulay"])
        self.assertGreater(self.r["dv01"], 0)


class PriceZeroCouponIndexedTests(unittest.TestCase):
    settle = date(2025, 6, 2)

    def test_ntnb_principal(self):
        mat = date(2026, 8, 15)
        r = bonds.price("NTN-B-P", mat, 0.07, settle=self.settle, vna=4000.0)
        du = _du(self.settle, mat)
        raw = 100.0 / 1.07 ** (du / 252)
        self.assertEqual(len(r["flows"]), 1)
        self.assertEqual(r["flows"][0]["cf"], 100.0)
        self.assertEqual(r["quote"], _trunc_dec(raw, 4))
        self.assertAlmostEqual(r["pu"], 4000.0 * r["quote"] / 100, delta=2e-6)
        self.assertAlmostEqual(r["macaulay"], du / 252, places=12)
        self.assertLess(r["modified"], r["macaulay"])
        self.assertGreater(r["dv01"], 0)

    def test_lft(self):
        mat = date(2026, 3, 1)
        r = bonds.price("LFT", mat, 0.0003, settle=self.settle, vna=15000.0)
        du = _du(self.settle, mat)
        raw = 100.0 / 1.0003 ** (du / 252)
        self.assertEqual(r["quote"], _trunc_dec(raw, 4))
        self.assertLess(r["quote"], 100.0)
        self.assertGreater(r["quote"], 99.0)
        self.assertAlmostEqual(r["pu"], 15000.0 * r["quote"] / 100, delta=2e-6)
        self.assertAlmostEqual(r["macaulay"], du / 252, places=12)
        self.assertGreater(r["dv01"], 0)


class YieldRoundTripTests(unittest.TestCase):
    CASES = [
        ("LTN", date(2027, 1, 1), 0.1275, date(2025, 6, 2)),
        ("NTN-F", date(2027, 1, 1), 0.1340, date(2026, 6, 1)),
        ("NTN-B", date(2027, 5, 15), 0.0710, date(2026, 6, 1)),
        ("NTN-B-P", date(2026, 8, 15), 0.0690, date(2025, 6, 2)),
        ("LFT", date(2026, 3, 1), 0.0004, date(2025, 6, 2)),
    ]

    def test_roundtrip_untruncated_value(self):
        for kind, mat, rate, settle in self.CASES:
            with self.subTest(kind=kind):
                r = bonds.price(kind, mat, rate, settle=settle)
                total = next(s["value"] for s in r["scenarios"] if s["bp"] == 0)
                solved = bonds.yield_from_price(kind, mat, total, settle=settle)
                self.assertAlmostEqual(solved, rate, delta=1e-9)

    def test_roundtrip_published_quote_or_pu(self):
        for kind, mat, rate, settle in self.CASES:
            with self.subTest(kind=kind):
                r = bonds.price(kind, mat, rate, settle=settle)
                target = r["pu"] if kind in ("LTN", "NTN-F") else r["quote"]
                solved = bonds.yield_from_price(kind, mat, target, settle=settle)
                self.assertAlmostEqual(solved, rate, delta=1e-6)

    def test_lower_price_means_higher_yield(self):
        a = bonds.yield_from_price("LTN", date(2027, 1, 1), 850.0, settle=date(2025, 6, 2))
        b = bonds.yield_from_price("LTN", date(2027, 1, 1), 800.0, settle=date(2025, 6, 2))
        self.assertGreater(b, a)

    def test_unknown_kind(self):
        with self.assertRaises(ValueError):
            bonds.yield_from_price("XYZ", date(2027, 1, 1), 900.0, settle=date(2025, 6, 2))


class ScenarioTests(unittest.TestCase):
    def test_monotonic_in_bp_all_kinds(self):
        for kind, mat, rate, settle in YieldRoundTripTests.CASES:
            with self.subTest(kind=kind):
                r = bonds.price(kind, mat, rate, settle=settle)
                sc = r["scenarios"]
                self.assertEqual([s["bp"] for s in sc], [-100, -50, -25, 0, 25, 50, 100])
                values = [s["value"] for s in sc]
                for lo, hi in zip(values, values[1:]):
                    self.assertGreater(lo, hi)  # higher bp -> strictly lower value
                # bp=0 is the untruncated price, never below the truncated published one.
                zero = values[3]
                published = r["pu"] if kind in ("LTN", "NTN-F") else r["quote"]
                self.assertGreaterEqual(zero, published)
                self.assertAlmostEqual(zero, published, delta=1e-4 + 1e-9)


class ErrorTests(unittest.TestCase):
    def test_unknown_kind_raises_value_error(self):
        with self.assertRaises(ValueError):
            bonds.price("XYZ", date(2027, 1, 1), 0.1, settle=date(2025, 6, 2))

    def test_kinds_constant(self):
        self.assertEqual(bonds.KINDS, ("LTN", "NTN-F", "NTN-B", "NTN-B-P", "LFT"))


if __name__ == "__main__":
    unittest.main()
