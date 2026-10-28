"""TWR, flows, splits and statistics of the ledger performance engine (offline)."""

import unittest
from datetime import date

from personalbb_worker.performance import annualise, book, business_days, chain, monthly, period_start, stats


def _e(i, d, kind, ticker=None, qty=0, price=0, amount=0, currency="BRL"):
    if kind == "BUY":
        amount = -qty * price
    elif kind == "SELL":
        amount = qty * price
    return {"id": i, "trade_date": d, "kind": kind, "ticker": ticker, "qty": qty, "price": price, "amount": amount, "currency": currency}


class ChainTest(unittest.TestCase):
    def test_flows_do_not_count_as_return(self):
        # +10% on the first 1000, then 1000 more deposited and flat: TWR must stay +10%… then +4.76%
        idx = chain([1000, 1100, 2200], [1000, 0, 1000])
        self.assertAlmostEqual(idx[1], 1.10)
        self.assertAlmostEqual(idx[2], 1.10 * 2200 / 2100)

    def test_first_day_is_trade_to_close(self):
        self.assertAlmostEqual(chain([1050], [1000])[0], 1.05)


class BookTest(unittest.TestCase):
    days = business_days(date(2026, 10, 5), date(2026, 10, 9))  # Mon..Fri

    def test_trades_only(self):
        closes = {"2026-10-05": 10.0, "2026-10-06": 11.0, "2026-10-07": 12.0, "2026-10-08": 12.0, "2026-10-09": 12.0}
        es = [_e(1, "2026-10-05", "BUY", "AAAA3", 10, 10), _e(2, "2026-10-07", "SELL", "AAAA3", 10, 12)]
        b = book(es, self.days, lambda t, d: closes[d.isoformat()])
        self.assertEqual(b["mode"], "carteira")
        self.assertEqual(b["flows"], [100, 0, 0, 0, 0])
        self.assertEqual(b["values"], [100, 110, 120, 120, 120])   # after the sale the proceeds stay as cash
        self.assertAlmostEqual(chain(b["values"], b["flows"])[-1] - 1, 0.20)

    def test_account_mode_with_deposit_and_dividend(self):
        closes = {d.isoformat(): 10.0 for d in self.days}
        es = [_e(1, "2026-10-05", "DEPOSIT", amount=1000), _e(2, "2026-10-05", "BUY", "AAAA3", 50, 10),
              _e(3, "2026-10-08", "DIVIDEND", "AAAA3", amount=25)]
        b = book(es, self.days, lambda t, d: closes[d.isoformat()])
        self.assertEqual(b["mode"], "conta")
        self.assertEqual(b["values"][0], 1000)                    # 500 cash + 50 × 10
        self.assertEqual(b["values"][-1], 1025)
        self.assertAlmostEqual(chain(b["values"], b["flows"])[-1] - 1, 0.025)

    def test_split_and_weekend_entry(self):
        # Sources quote history in today's shares (after the 1:2 split every close reads 10).
        closes = {d.isoformat(): 10.0 for d in self.days}
        es = [_e(1, "2026-10-04", "BUY", "AAAA3", 10, 20),       # Sunday: counts on Monday; 10 old shares at 20
              _e(2, "2026-10-07", "SPLIT", "AAAA3", price=2)]    # 1:2 split → the purchase is 20 current shares at 10
        b = book(es, self.days, lambda t, d: closes[d.isoformat()])
        self.assertEqual(b["flows"][0], 200)
        self.assertEqual(b["values"], [200, 200, 200, 200, 200])   # no jump before or after the split

    def test_dividend_counted_once(self):
        # Plain closes (not dividend-adjusted): the price drops by the dividend on the ex date and the cash comes in.
        closes = {"2026-10-05": 10.0, "2026-10-06": 10.0, "2026-10-07": 9.0, "2026-10-08": 9.0, "2026-10-09": 9.0}
        es = [_e(1, "2026-10-05", "BUY", "AAAA3", 100, 10), _e(2, "2026-10-07", "DIVIDEND", "AAAA3", amount=100)]
        b = book(es, self.days, lambda t, d: closes[d.isoformat()])
        self.assertEqual(b["values"], [1000, 1000, 1000, 1000, 1000])
        self.assertAlmostEqual(chain(b["values"], b["flows"])[-1], 1.0)

    def test_foreign_currency_excluded(self):
        es = [_e(1, "2026-10-05", "BUY", "AAPL.US", 1, 300, currency="USD")]
        b = book(es, self.days, lambda t, d: 300.0)
        self.assertEqual(b["excluded"], ["AAPL.US"])
        self.assertEqual(b["values"], [0, 0, 0, 0, 0])

    def test_missing_price_uses_trade_price(self):
        es = [_e(1, "2026-10-05", "BUY", "ZZZZ3", 5, 8)]
        b = book(es, self.days, lambda t, d: None)
        self.assertEqual(b["values"], [40] * 5)


class StatsTest(unittest.TestCase):
    def test_drawdown_and_total(self):
        s = stats([1.0, 1.2, 0.9, 1.1])
        self.assertAlmostEqual(s["total"], 0.1)
        self.assertAlmostEqual(s["max_drawdown"], 0.9 / 1.2 - 1)

    def test_annualise_needs_a_year(self):
        self.assertIsNone(annualise(0.05, 200))
        self.assertAlmostEqual(annualise(0.21, 730), 0.1, places=6)

    def test_monthly_and_periods(self):
        ds = [date(2026, 1, 30), date(2026, 2, 27), date(2026, 3, 31)]
        m = monthly(ds, {"port": [1.0, 1.1, 1.21]})
        self.assertAlmostEqual(m[1]["port"], 0.1)
        self.assertAlmostEqual(m[2]["port"], 0.1)
        self.assertEqual(period_start("YTD", date(2025, 5, 1), date(2026, 10, 28)), date(2026, 1, 1))
        self.assertEqual(period_start("ALL", date(2025, 5, 1), date(2026, 10, 28)), date(2025, 5, 1))


if __name__ == "__main__":
    unittest.main()
