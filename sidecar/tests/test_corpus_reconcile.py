from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date
from unittest import mock

from corpus import check, check_all, load
from personalbb_worker import ledger, performance, portfx, stats_api, totalreturn
from personalbb_worker.contracts import meta_port
from personalbb_worker.sources import bcb

CASES = load("portfolio_reconcile")


class ReconciliationTest(unittest.TestCase):
    def test_multi_account(self):
        c = CASES["REC-MULTI-ACCOUNT"]
        inputs = c["inputs"]
        days = [date.fromisoformat(d) for d in inputs["days"]]
        cache = {"USD": (sorted(inputs["fx"]), inputs["fx"])}
        prices = {t: performance.carry_forward(rows) for t, rows in inputs["closes"].items()}
        book = performance.book(inputs["entries"], days, lambda t, d: prices[t](d) if t in prices else None,
                                fx_on=lambda cur, d: portfx.fx_on(cache, cur, d))
        # Independent arithmetic: cash, current-share quantities and FX on each day.
        expected = [800 + 20 * 10 + (50 + 5 * 10) * 5,
                    790 + 20 * 11 + 2 * 5 + (45 + 5 * 11) * 5,
                    790 + 20 * 12 + 10 + (69 + 3 * 12) * 5.2,
                    690 + 20 * 12 + 10 + (69 + 3 * 12) * 5.2]
        check_all(self, book["values"], expected, c)
        check_all(self, book["values"], c["expected"]["values"], c)
        check_all(self, book["flows"], c["expected"]["flows"], c)
        check_all(self, performance.chain(book["values"], book["flows"]), c["expected"]["index"], c)
        check(self, book["fx_carried_days"], c["expected"]["carried"], c)
        self.assertEqual(portfx.fx_on(cache, "USD", date(2024, 3, 3)), (5.0, "2024-03-01", 2))
        self.assertIsNone(portfx.fx_on(cache, "USD", date(2024, 2, 29)))
        self.assertEqual(book["cash_by_currency"], {"BRL": 690, "USD": 69})

    def test_missing_fx_excludes_currency(self):
        c = CASES["REC-MISSING-FX"]
        day = date(2024, 3, 1)
        rows = [{"trade_date": day.isoformat(), "kind": "DEPOSIT", "ticker": None, "amount": 100, "currency": "BRL"},
                {"trade_date": day.isoformat(), "kind": "DEPOSIT", "ticker": None, "amount": 20, "currency": "USD"},
                {"trade_date": day.isoformat(), "kind": "BUY", "ticker": "US", "qty": 1, "price": 10, "amount": -10, "currency": "USD"}]
        book = performance.book(rows, [day], lambda t, d: 10, fx_on=lambda c, d: None)
        check(self, book["values"][0], c["expected"]["brl_value"], c)
        check(self, len(book["excluded"]), c["expected"]["excluded_count"], c)
        self.assertIn("USD", book["fx_errors"])
        self.assertEqual(book["currencies"], ["BRL"])
        self.assertIsNone(portfx.fx_on({}, "USD", day))

    def test_handler_and_stats_preserve_currency_disclosure(self):
        c = CASES["REC-MULTI-ACCOUNT"]
        inputs = c["inputs"]
        cache = {"USD": (sorted(inputs["fx"]), inputs["fx"])}

        class Today(date):
            @classmethod
            def today(cls):
                return cls(2024, 3, 6)

        def prices(ticker):
            closes = inputs["closes"][ticker]
            return {"dates": sorted(closes), "closes": [closes[d] for d in sorted(closes)]}

        with mock.patch.object(performance, "date", Today), \
             mock.patch.object(ledger, "_active", return_value=inputs["entries"]), \
             mock.patch.object(ledger, "positions", return_value={"mwr": None, "mwr_reason": "test"}), \
             mock.patch.object(portfx, "fx_series_loader", return_value=cache), \
             mock.patch.object(totalreturn, "record", side_effect=prices), \
             mock.patch.object(bcb, "series", return_value={"obs": []}), \
             mock.patch.object(stats_api, "closes", return_value=({d: 100 for d in inputs["days"]}, "test")), \
             mock.patch.object(stats_api, "label", return_value="Ibovespa"):
            result = performance.h_perf({})
            stats = performance.h_perf_stats({"sims": "100", "horizon": "5"})
            legacy = performance.h_perf({"currency_mode": "brl_only"})
            with self.assertRaisesRegex(ValueError, "invalid currency mode"):
                performance.h_perf({"currency_mode": "invalid"})
        check(self, result["value"], c["expected"]["values"][-1], c)
        self.assertEqual(result["currencies"], ["BRL", "USD"])
        self.assertEqual(result["cash_by_currency"], {"BRL": 690, "USD": 69})
        self.assertEqual(stats["reconciliation_notes"], result["reconciliation_notes"])
        self.assertEqual(legacy["currencies"], ["BRL"])
        self.assertEqual(legacy["cash_by_currency"], {"BRL": 690})
        metadata = meta_port.perf("/api/perf", result, r"^/api/perf$", Today.today())["metadata"]
        self.assertEqual(metadata["portfolio"]["currencies"], ["BRL", "USD"])

    def test_stale_fx_beyond_max_carry_days_is_excluded(self):
        old_fixing = "2024-02-01"
        cache = {"USD": ([old_fixing], {old_fixing: 5.0})}
        day = date(2024, 3, 1)  # 29 days old > MAX_FX_CARRY_DAYS
        self.assertIsNone(portfx.fx_on(cache, "USD", day))
        ok_day = date(2024, 2, 11)  # exactly 10 days old <= MAX_FX_CARRY_DAYS
        self.assertEqual(portfx.fx_on(cache, "USD", ok_day), (5.0, old_fixing, 10))
        rows = [{"trade_date": "2024-02-15", "kind": "DEPOSIT", "ticker": None, "amount": 100, "currency": "BRL"},
                {"trade_date": "2024-02-15", "kind": "DEPOSIT", "ticker": None, "amount": 50, "currency": "USD"}]
        b = performance.book(rows, [date(2024, 2, 15)], lambda t, d: None,
                             fx_on=lambda c, d: portfx.fx_on(cache, c, d))
        self.assertEqual(b["currencies"], ["BRL"])
        self.assertIn("USD", b["fx_errors"])
