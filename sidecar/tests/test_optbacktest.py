"""OBT: calendars and the model-priced roll engine on synthetic prices (no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import unittest
from datetime import date, timedelta

from personalbb_worker import options
from personalbb_worker import optbacktest as ob
from personalbb_worker.calendar_br import is_business_day


def b3_days(start: date, n: int) -> list[str]:
    out, d = [], start
    while len(out) < n:
        if is_business_day(d):
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


class CalendarTest(unittest.TestCase):
    def test_us_third_friday_and_weekdays(self):
        self.assertEqual(ob.us_third_friday(2026, 10), date(2026, 10, 16))
        self.assertEqual(ob.us_third_friday(2026, 11), date(2026, 11, 20))
        self.assertEqual(ob.weekdays_between(date(2026, 10, 16), date(2026, 11, 20)), 25)
        self.assertEqual(ob.weekdays_between(date(2026, 10, 17), date(2026, 10, 19)), 0)

    def test_next_expiry_b3_holiday_and_min_du(self):
        exp, ses = ob.make_calendar("BR")
        # Nov 2026: third Friday is the 20th (national holiday) -> Thursday 19th; from the 16th it is < 5 DU away
        self.assertEqual(exp(2026, 11), date(2026, 11, 19))
        self.assertEqual(ob.next_expiry(date(2026, 10, 16), exp, ses), date(2026, 11, 19))
        self.assertEqual(ob.next_expiry(date(2026, 11, 16), exp, ses), date(2026, 12, 18))

    def test_realised_and_step_lookup(self):
        closes = [100 * math.exp(0.01 * (i % 2)) for i in range(30)]
        self.assertIsNone(ob.realised_at(closes, 5, 21))
        self.assertGreater(ob.realised_at(closes, 25, 21), 0)
        f = ob.step_lookup([("2026-01-02", 0.2), ("2026-01-10", 0.3)], max_gap_days=7)
        self.assertIsNone(f("2026-01-01"))
        self.assertEqual(f("2026-01-05"), 0.2)
        self.assertIsNone(f("2026-01-20"))
        self.assertEqual(f("2026-01-12"), 0.3)


class EngineTest(unittest.TestCase):
    def setUp(self):
        self.dates = b3_days(date(2025, 1, 2), 260)

    def test_flat_market_covered_call_earns_premium_and_rate(self):
        closes = [50.0] * len(self.dates)
        sim = ob.simulate(self.dates, closes, "covered_call", otm=0.05, sigma_at=lambda i: 0.30,
                          rate_at=lambda iso: 0.10, market="BR", cost_bps=0.0)
        done = [r for r in sim["rolls"] if not r.get("open")]
        self.assertGreaterEqual(len(done), 11)
        self.assertTrue(all(not r["itm"] for r in done))           # flat price never reaches a 5% OTM strike
        self.assertTrue(all(r["premium"] > 0 for r in done))
        self.assertTrue(all(abs(r["qty"]) > 0 for r in done))
        first = done[0]
        T = first["du"] / 252
        prem = options.bs_price(50.0, 52.5, T, options.cont_rate(0.10), 0.30, "call")
        self.assertAlmostEqual(first["premium"], prem * 1.0, places=9)  # 1 share per unit at the start
        self.assertGreater(sim["nav"][-1], 100.0)
        self.assertEqual(sim["bench"][-1], 100.0)

    def test_straddle_loses_in_flat_market_and_short_put_is_cash_secured(self):
        closes = [50.0] * len(self.dates)
        st = ob.simulate(self.dates, closes, "straddle", otm=0.0, sigma_at=lambda i: 0.25,
                         rate_at=lambda iso: 0.0, cost_bps=0.0)
        self.assertLess(st["nav"][-1], 80.0)
        sp = ob.simulate(self.dates, closes, "short_put", otm=0.05, sigma_at=lambda i: 0.25,
                         rate_at=lambda iso: 0.0, cost_bps=0.0)
        r0 = sp["rolls"][0]
        self.assertAlmostEqual(-r0["qty"] * r0["strikes"][0], r0["nav_start"])  # puts covered by cash
        self.assertGreater(sp["nav"][-1], 100.0)

    def test_crash_hits_covered_call_without_leverage(self):
        closes = [50.0] * 60 + [25.0] * (len(self.dates) - 60)
        sim = ob.simulate(self.dates, closes, "covered_call", otm=0.05, sigma_at=lambda i: 0.30,
                          rate_at=lambda iso: 0.0, cost_bps=0.0)
        self.assertGreater(min(sim["nav"]), 0)
        self.assertLess(sim["nav"][-1], 70)  # owns the stock: the crash comes through, cushioned by premiums
        self.assertGreater(sim["nav"][-1], 50)

    def test_protective_put_floors_the_loss(self):
        closes = [50.0] * 30 + [20.0] * (len(self.dates) - 30)
        sim = ob.simulate(self.dates, closes, "protective_put", otm=0.05, sigma_at=lambda i: 0.30,
                          rate_at=lambda iso: 0.0, cost_bps=0.0)
        self.assertGreater(sim["nav"][-1], 75)  # ~5% floor less the monthly put premiums, vs -60% for the stock
        self.assertEqual(sim["bench"][-1], 40.0)

    def test_costs_reduce_nav(self):
        closes = [50.0 + (i % 5) for i in range(len(self.dates))]
        a = ob.simulate(self.dates, closes, "covered_call", otm=0.05, sigma_at=lambda i: 0.3, rate_at=lambda iso: 0.1, cost_bps=0)
        b = ob.simulate(self.dates, closes, "covered_call", otm=0.05, sigma_at=lambda i: 0.3, rate_at=lambda iso: 0.1, cost_bps=25)
        self.assertLess(b["nav"][-1], a["nav"][-1])

    def test_stats(self):
        s = ob.stats([100, 110, 99, 121], ["2025-01-01", "2025-06-01", "2025-12-01", "2026-01-01"], [100, 101, 102, 103])
        self.assertAlmostEqual(s["total"], 0.21)
        self.assertAlmostEqual(s["max_drawdown"], 99 / 110 - 1)
        self.assertIn("sharpe", s)

    def test_bad_strategy(self):
        with self.assertRaises(ValueError):
            ob.simulate(self.dates, [1.0] * len(self.dates), "iron_condor", otm=0, sigma_at=lambda i: 0.2,
                        rate_at=lambda iso: 0.0)


if __name__ == "__main__":
    unittest.main()
