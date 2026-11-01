"""B3 / NYSE open-closed state (status bar), offline."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date, datetime, timezone

from personalbb_worker import markethours as mh


def utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


class NyseHolidaysTest(unittest.TestCase):
    def test_2026(self):
        self.assertEqual(sorted(mh.nyse_holidays(2026)), [
            date(2026, 1, 1), date(2026, 1, 19), date(2026, 2, 16), date(2026, 4, 3), date(2026, 5, 25),
            date(2026, 6, 19), date(2026, 7, 3), date(2026, 9, 7), date(2026, 11, 26), date(2026, 12, 25)])

    def test_saturday_new_year_not_observed(self):
        self.assertNotIn(date(2021, 12, 31), mh.nyse_holidays(2022))  # Jan 1, 2022 was a Saturday


class StateTest(unittest.TestCase):
    def test_thursday_afternoon(self):
        now = utc(2026, 10, 29, 19, 0)  # 16:00 BRT, 15:00 New York (EDT)
        b3, ny = mh.state("B3", now), mh.state("NYSE", now)
        self.assertTrue(b3["open"])
        self.assertEqual(b3["closes_at"], "2026-10-29T20:00:00+00:00")  # 17:00 BRT
        self.assertTrue(ny["open"])
        self.assertEqual(ny["closes_at"], "2026-10-29T20:00:00+00:00")  # 16:00 EDT

    def test_after_close_and_weekend(self):
        b3 = mh.state("B3", utc(2026, 10, 29, 20, 30))
        self.assertEqual((b3["open"], b3["reason"], b3["opens_at"]), (False, "after", "2026-10-30T13:00:00+00:00"))
        ny = mh.state("NYSE", utc(2026, 10, 31, 15, 0))  # Saturday; Monday Nov 2 is after the DST change
        self.assertEqual((ny["open"], ny["reason"], ny["opens_at"]), (False, "weekend", "2026-11-02T14:30:00+00:00"))

    def test_before_open_and_holidays(self):
        b3 = mh.state("B3", utc(2026, 10, 29, 12, 0))  # 09:00 BRT
        self.assertEqual((b3["reason"], b3["opens_at"]), ("before", "2026-10-29T13:00:00+00:00"))
        self.assertEqual(mh.state("NYSE", utc(2026, 11, 26, 16, 0))["reason"], "holiday")  # Thanksgiving
        self.assertEqual(mh.state("B3", utc(2026, 11, 2, 15, 0))["reason"], "holiday")  # Finados
        b3 = mh.state("B3", utc(2026, 12, 23, 22, 0))  # next B3 sessions skip Dec 24 and Dec 25
        self.assertEqual(b3["opens_at"][:10], "2026-12-28")


if __name__ == "__main__":
    unittest.main()
