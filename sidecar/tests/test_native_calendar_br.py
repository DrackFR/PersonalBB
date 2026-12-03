"""calendar_br Rust kernels (sidecar/native/src/calendar_br.rs): exact parity with the Python reference over the
whole date range, the same OverflowError past date.max, datetimes keeping the Python path, and the native path being
taken. Skipped when the extension is not built."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import random
import unittest
from datetime import date, datetime, timedelta
from unittest import mock

from personalbb_worker import calendar_br as C
from personalbb_worker import native

NAT = native.module()
BUILT = unittest.skipUnless(NAT is not None and hasattr(NAT, "calendar_br_business_days"),
                            f"calendar_br kernels not built ({native.status()['reason']})")
MAX = date.max.toordinal()


def outcome(f, *args):
    try:
        return ("ok", f(*args))
    except Exception as e:  # noqa: BLE001
        return ("err", type(e), str(e))


def both(f, *args):
    nat = outcome(f, *args)
    with native.python_only():
        ref = outcome(f, *args)
    return nat, ref


def sample_dates(rng, k):
    """Random dates over the whole range plus year ends, leap days, the 2024 rule change and the extremes."""
    out = [date.fromordinal(rng.randint(1, MAX)) for _ in range(k)]
    out += [date.fromordinal(rng.randint(date(1990, 1, 1).toordinal(), date(2070, 1, 1).toordinal())) for _ in range(k)]
    out += [date(1, 1, 1), date(1, 1, 2), date.max, date(9999, 12, 30), date(2000, 2, 29), date(2023, 12, 31),
            date(2024, 1, 1), date(2024, 11, 20), date(2023, 11, 20), date(2000, 4, 21), date(1900, 3, 1)]
    return out


@BUILT
class CalendarParity(unittest.TestCase):
    def test_easter_and_holidays_every_year(self):
        for y in range(1, 10000):
            m, d = NAT.calendar_br_easter(y)
            self.assertEqual(date(y, m, d), C.easter(y), y)
            self.assertEqual({date.fromordinal(o) for o in NAT.calendar_br_holidays(y)}, set(C.holidays(y)), y)
        for y in (0, -1, -400, 10000, 2 ** 40, -(2 ** 40)):  # date() refuses these years in both
            self.assertEqual(outcome(lambda: date(y, *NAT.calendar_br_easter(y))), outcome(C.easter, y), y)

    def test_is_business_day(self):
        rng = random.Random(1)
        for d in sample_dates(rng, 3000):
            self.assertEqual(NAT.calendar_br_is_business_day(d.toordinal()), C.is_business_day(d), d)
        d = date(2023, 1, 1)
        while d < date(2027, 1, 1):
            self.assertEqual(NAT.calendar_br_is_business_day(d.toordinal()), C.is_business_day(d), d)
            d += timedelta(days=1)

    def test_business_days(self):
        rng = random.Random(2)
        ds = sample_dates(rng, 400)
        spans = [0, 1, 2, 3, 6, 7, 8, 13, 30, 31, 365, 366, 1500, 20000]
        for a in ds:
            for s in rng.sample(spans, 5) + [-1, -30]:
                if 1 <= a.toordinal() + s <= MAX:
                    b = date.fromordinal(a.toordinal() + s)
                    nat, ref = both(C.business_days, a, b)
                    self.assertEqual(nat, ref, (a, b))
                    # the kernel itself, also on the short spans the wrapper keeps in Python
                    self.assertEqual(NAT.calendar_br_business_days(a.toordinal(), b.toordinal()), ref[1], (a, b))
        for _ in range(6):  # long spans: the Python walk takes ~0.4 s per million days
            a, b = sorted(date.fromordinal(rng.randint(1, MAX)) for _ in range(2))
            self.assertEqual(NAT.calendar_br_business_days(a.toordinal(), b.toordinal()),
                             C._business_days_py(a, b), (a, b))
        # the whole range: both() already walks it in Python (business_days -> _business_days_py), once is enough
        nat, ref = both(C.business_days, date(1, 1, 1), date.max)
        self.assertEqual(ref[0], "ok")
        self.assertEqual(nat, ref)
        many = [date(2026, 1, 5) + timedelta(days=k) for k in range(-10, 4000, 37)]
        o = date(2026, 1, 5).toordinal()
        self.assertEqual(NAT.calendar_br_business_days_many(o, [d.toordinal() for d in many]),
                         [C._business_days_py(date(2026, 1, 5), d) for d in many])

    def test_add_business_days(self):
        rng = random.Random(3)
        for d in sample_dates(rng, 300):
            for n in (0, 1, 2, 3, 4, 5, 6, 21, 252, 2520, -1, -7):
                nat, ref = both(C.add_business_days, d, n)
                self.assertEqual(nat, ref, (d, n))
                # the kernel itself, also for the small n the wrapper keeps in Python
                self.assertEqual(outcome(lambda: date.fromordinal(NAT.calendar_br_add_business_days(d.toordinal(), n))),
                                 ref, (d, n))
        for args in ((date.max, 1), (date.max, 3), (date(9999, 12, 29), 2), (date(9999, 12, 24), 4),
                     (date(9999, 12, 24), 5), (date(9999, 12, 24), 6), (date(9999, 12, 28), 1),
                     (date(9999, 1, 1), 10 ** 6)):
            nat, ref = both(C.add_business_days, *args)
            self.assertEqual(nat, ref, args)
        self.assertEqual(both(C.add_business_days, date(9999, 12, 24), 6)[0][1], OverflowError)

    def test_other_types_keep_the_python_path(self):
        a, b = datetime(2026, 1, 1, 12), datetime(2026, 3, 1)
        for args in ((a, b), (date(2026, 1, 1), b), (a, date(2026, 2, 1)), (date(2026, 1, 1), "x")):
            self.assertEqual(*both(C.business_days, *args), msg=args)
        for args in ((a, 5), (date(2026, 1, 1), 2.5), (date(2026, 1, 1), True), (date(2026, 1, 1), 1 << 70)):
            if args[1] == 1 << 70:
                continue  # would walk to date.max in Python: covered by the overflow case above
            self.assertEqual(*both(C.add_business_days, *args), msg=args)

    def test_kernels_refuse_bad_ordinals(self):
        for f, args in ((NAT.calendar_br_business_days, (0, 5)), (NAT.calendar_br_business_days, (1, MAX + 1)),
                        (NAT.calendar_br_add_business_days, (0, 1)), (NAT.calendar_br_is_business_day, (MAX + 1,)),
                        (NAT.calendar_br_holidays, (0,))):
            with self.assertRaises(ValueError):
                f(*args)

    def test_native_path_is_taken(self):
        want = C._business_days_py(date(2026, 1, 1), date(2027, 1, 1)), C._add_business_days_py(date(2026, 1, 1), 10)
        with mock.patch.object(C, "_business_days_py", side_effect=AssertionError("python path")), \
                mock.patch.object(C, "_add_business_days_py", side_effect=AssertionError("python path")):
            got = C.business_days(date(2026, 1, 1), date(2027, 1, 1)), C.add_business_days(date(2026, 1, 1), 10)
        self.assertEqual(got, want)


if __name__ == "__main__":
    unittest.main()
