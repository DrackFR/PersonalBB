from _isolation import TMP as _TMP  # noqa: F401

# Financial corpus (C10), calendars: corpus/calendars.json. Holiday lists are typed from the legal/exchange rules in the
# corpus; DU counts are recomputed here by a separate weekday loop over those lists (never with calendar_br). The
# Brazilian lists and the B3 session dates are also held against the official lists fetched on 2026-11-10
# (corpus/fixtures: ANBIMA national holidays, B3 trading calendar); every year of those lists is in test_corpus_official.

import math
import unittest
from datetime import date, timedelta

from corpus import check, fixture, load
from personalbb_worker import calendar_br, futures, markethours, options, totalreturn
from personalbb_worker.sources import cboe

CASES = load("calendars")
BR = {int(y): {date.fromisoformat(d) for d in ds} for y, ds in CASES["CAL-BR-HOLIDAYS"]["expected"].items()}
ANBIMA = {int(y): {date.fromisoformat(d) for d in ds} for y, ds in fixture("anbima_feriados_nacionais")["years"].items()}
B3_NO_SESSION = {r["date"] for rows in fixture("b3_calendario")["years"].values() for r in rows if r["equities"] == "no_trading"}


def ref_du(a: date, b: date) -> int:
    """Reference DU: weekdays in [a, b) not in the corpus holiday lists."""
    n, d = 0, a
    while d < b:
        if d.weekday() < 5 and d not in BR[d.year]:
            n += 1
        d += timedelta(days=1)
    return n


class BrazilCalendarTest(unittest.TestCase):
    def test_easter_table(self):
        c = CASES["CAL-EASTER"]
        for y, want in zip(c["inputs"]["years"], c["expected"]["easter"], strict=True):
            want = date.fromisoformat(want)
            self.assertEqual(want.weekday(), 6, want)
            check(self, calendar_br.easter(y), want, c, msg=y)
            if y in ANBIMA:        # official: ANBIMA's Good Friday (the Friday holiday of March/April that is not 21 April) + 2
                good_friday = [d for d in ANBIMA[y] if d.weekday() == 4 and d.month in (3, 4) and (d.month, d.day) != (4, 21)]
                self.assertEqual([d + timedelta(days=2) for d in good_friday], [want], y)
        self.assertEqual(sum(1 for y in c["inputs"]["years"] if y in ANBIMA), 8)

    def test_national_holidays_by_law(self):
        c = CASES["CAL-BR-HOLIDAYS"]
        for y, want in BR.items():
            self.assertEqual(want, ANBIMA[y], y)       # the lists typed from the laws are ANBIMA's (fetched 2026-11-10)
            check(self, set(calendar_br.holidays(y)), want, c, msg=y)

    def test_du_counts_and_additions(self):
        c = CASES["CAL-BR-DU"]
        for (a, b), want in zip(c["inputs"]["intervals"], c["expected"]["du"], strict=True):
            a, b = date.fromisoformat(a), date.fromisoformat(b)
            self.assertEqual(ref_du(a, b) if b > a else 0, want, (a, b))     # the hand count agrees with the reference
            check(self, calendar_br.business_days(a, b), want, c, msg=(a, b))
            check(self, futures.du(a, b), want, c, msg=(a, b))
            if b > a:
                du, t = options.year_fraction(a, b)
                check(self, du, want, c, msg=(a, b))
                self.assertEqual(t, want / 252)
        for (d, n), want in zip(c["inputs"]["add"], c["expected"]["add"], strict=True):
            check(self, calendar_br.add_business_days(date.fromisoformat(d), n), date.fromisoformat(want), c, msg=(d, n))

    def test_every_day_2023_2026_matches_the_reference(self):
        c = CASES["CAL-BR-HOLIDAYS"]
        d = date(2023, 1, 1)
        while d.year <= 2026:
            check(self, calendar_br.is_business_day(d), d.weekday() < 5 and d not in BR[d.year], c, msg=d)
            d += timedelta(days=1)

    def test_b3_sessions(self):
        c = CASES["CAL-B3-SESSIONS"]
        for d, s, bd in zip(c["inputs"]["dates"], c["expected"]["session"], c["expected"]["business_day"], strict=True):
            self.assertEqual(s, d not in B3_NO_SESSION, d)                           # the expected values are B3's calendar
            d = date.fromisoformat(d)
            self.assertEqual(bd, d.weekday() < 5 and d not in ANBIMA[d.year], d)     # and ANBIMA's list
            check(self, futures.is_trading_day(d), s, c, msg=d)
            check(self, calendar_br.is_business_day(d), bd, c, msg=d)


class NyseCalendarTest(unittest.TestCase):
    def test_holidays_by_year(self):
        c = CASES["CAL-NYSE-HOLIDAYS"]
        for y in c["inputs"]["years"]:
            with self.subTest(year=y):
                want = {date.fromisoformat(d) for d in c["expected"][str(y)]}
                check(self, set(markethours.nyse_holidays(y)), want, c, msg=y)

    def test_juneteenth_only_from_2022(self):
        # History: C10-B1 (found and fixed on 2026-11-10) — nyse_holidays used to add Juneteenth for every year, so
        # 2021-06-18 and 2020-06-19, normal NYSE sessions, came out as holidays. These assertions keep it fixed.
        c = CASES["CAL-NYSE-HOLIDAYS"]
        check(self, date(2021, 6, 18) in markethours.nyse_holidays(2021), False, c, msg=2021)
        check(self, date(2020, 6, 19) in markethours.nyse_holidays(2020), False, c, msg=2020)
        check(self, date(2022, 6, 20) in markethours.nyse_holidays(2022), True, c, msg=2022)

    def test_vx_expiries_normal_and_holiday_branches(self):
        # History: before the C10-B1 fix the May 2021 / May 2020 contracts came out on Tuesdays 18 May 2021 / 19 May 2020.
        # The 2022-03, 2025-03, 2026-05 and 2027-05 contracts exercise the holiday branch (third Friday = Good Friday or
        # Juneteenth): 30 days before the Thursday, a Tuesday.
        c = CASES["CAL-VX-EXPIRY"]
        for (y, m), want in zip(c["inputs"]["contracts"], c["expected"]["expiry"], strict=True):
            check(self, cboe.vx_expiry(y, m), date.fromisoformat(want), c, msg=(y, m))


class CryptoCalendarTest(unittest.TestCase):
    def test_annualisation_uses_calendar_days_for_crypto(self):
        c = CASES["CAL-CRYPTO-ANNUALISATION"]
        i = c["inputs"]
        start = date.fromisoformat(i["start"])
        dates = [(start + timedelta(days=k)).isoformat() for k in range(i["days"])]      # weekends included
        closes = [100.0]
        for k in range(1, i["days"]):
            closes.append(closes[-1] * (i["up"] if k % 2 else i["down_close_ratio"]))
        rets = [b / a - 1 for a, b in zip(closes, closes[1:])]
        m = sum(rets) / len(rets)
        sd = math.sqrt(sum((r - m) ** 2 for r in rets) / (len(rets) - 1))
        for kind, per_year in (("crypto", 365), ("br", 252)):
            rec = {"ticker": "X", "kind": kind, "dates": dates, "closes": closes, "divs": {}, "splits": {}, "basis": "",
                   "sources": [], "notes": []}
            out = totalreturn.analyse(rec, "MAX", date.fromisoformat(dates[-1]))
            check(self, out["metrics"]["vol"], sd * math.sqrt(per_year), c, msg=kind)


if __name__ == "__main__":
    unittest.main()
