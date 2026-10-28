"""Tests for personalbb_worker.ledger and personalbb_worker.store (stdlib unittest only).

Isolation: config.py creates directories and store.py binds its sqlite path at
import time, so the env vars are pointed at a throwaway temp dir BEFORE the
package is imported. The real %LOCALAPPDATA%\\PersonalBB is never touched.
"""

from _isolation import TMP as _TMP  # noqa: F401  (must precede package import)

import unittest  # noqa: E402
from datetime import date, timedelta  # noqa: E402

from personalbb_worker import ledger, store  # noqa: E402



def _clear():
    conn = store.db()
    for table in ("ledger_txn", "price_bar", "kv"):
        conn.execute(f"DELETE FROM {table}")
    conn.commit()


def _price(ticker, day, close, source="test"):
    conn = store.db()
    conn.execute(
        "INSERT INTO price_bar(ticker, date, close, source, ingested_at) VALUES (?,?,?,?,?)",
        (ticker, day, close, source, "2024-01-01T00:00:00Z"))
    conn.commit()


def _pos(result, ticker, account="PRINCIPAL"):
    for p in result["positions"]:
        if p["ticker"] == ticker and p["account"] == account:
            return p
    raise AssertionError(f"no position for {account}/{ticker}")


class IsolationTest(unittest.TestCase):
    def test_db_lives_in_temp_dir(self):
        self.assertTrue(str(store._DB_PATH).startswith(_TMP))


class StoreTest(unittest.TestCase):
    def setUp(self):
        _clear()

    def test_kv_missing_returns_none(self):
        self.assertIsNone(store.kv_get("nope"))

    def test_kv_round_trip_and_overwrite(self):
        store.kv_set("a", "1")
        self.assertEqual(store.kv_get("a"), "1")
        store.kv_set("a", "2")
        self.assertEqual(store.kv_get("a"), "2")
        self.assertEqual(len(store.rows("SELECT * FROM kv WHERE k='a'")), 1)

    def test_rows_returns_dicts(self):
        store.kv_set("x", "1")
        store.kv_set("y", "2")
        out = store.rows("SELECT k, v FROM kv ORDER BY k")
        self.assertEqual(out, [{"k": "x", "v": "1"}, {"k": "y", "v": "2"}])
        self.assertIsInstance(out[0], dict)

    def test_rows_empty_and_params(self):
        self.assertEqual(store.rows("SELECT * FROM kv"), [])
        store.kv_set("x", "1")
        self.assertEqual(store.rows("SELECT v FROM kv WHERE k=?", ("x",)), [{"v": "1"}])

    def test_one(self):
        store.kv_set("x", "1")
        self.assertEqual(store.one("SELECT v FROM kv WHERE k=?", ("x",)), {"v": "1"})
        self.assertIsNone(store.one("SELECT v FROM kv WHERE k=?", ("zzz",)))

    def test_db_is_cached_per_thread(self):
        self.assertIs(store.db(), store.db())


class LedgerAddTest(unittest.TestCase):
    def setUp(self):
        _clear()

    def _row(self, txn_id):
        return store.one("SELECT * FROM ledger_txn WHERE id=?", (txn_id,))

    def test_buy_amount_negative(self):
        r = ledger.add({"kind": "buy", "ticker": "petr4", "qty": 10, "price": 30, "trade_date": "2024-01-02"})
        row = self._row(r["id"])
        self.assertEqual(row["kind"], "BUY")
        self.assertEqual(row["ticker"], "PETR4")
        self.assertEqual(row["amount"], -300.0)
        self.assertEqual(row["account"], "PRINCIPAL")
        self.assertEqual(row["currency"], "BRL")
        self.assertIsNone(row["reverses_id"])

    def test_buy_ignores_supplied_amount(self):
        r = ledger.add({"kind": "BUY", "ticker": "VALE3", "qty": 2, "price": 50, "amount": 999})
        self.assertEqual(self._row(r["id"])["amount"], -100.0)

    def test_sell_amount_positive(self):
        r = ledger.add({"kind": "SELL", "ticker": "VALE3", "qty": 4, "price": 25})
        self.assertEqual(self._row(r["id"])["amount"], 100.0)

    def test_positive_kinds(self):
        for kind in ("DIVIDEND", "JCP", "DEPOSIT"):
            for given in (50, -50):
                r = ledger.add({"kind": kind, "amount": given, "ticker": "ITUB4" if kind != "DEPOSIT" else None})
                self.assertEqual(self._row(r["id"])["amount"], 50.0, f"{kind} given {given}")

    def test_negative_kinds(self):
        for kind in ("FEE", "WITHDRAW"):
            for given in (20, -20):
                r = ledger.add({"kind": kind, "amount": given})
                self.assertEqual(self._row(r["id"])["amount"], -20.0, f"{kind} given {given}")

    def test_split_amount_zero_and_ratio_in_price(self):
        r = ledger.add({"kind": "SPLIT", "ticker": "abev3", "price": 2, "amount": 123})
        row = self._row(r["id"])
        self.assertEqual(row["amount"], 0.0)
        self.assertEqual(row["price"], 2.0)
        self.assertEqual(row["qty"], 0.0)

    def test_currency_and_account_normalisation(self):
        r = ledger.add({"kind": "DEPOSIT", "amount": 10, "currency": "usd", "account": "ALT"})
        row = self._row(r["id"])
        self.assertEqual(row["currency"], "USD")
        self.assertEqual(row["account"], "ALT")

    def test_default_trade_date_is_today(self):
        r = ledger.add({"kind": "DEPOSIT", "amount": 10})
        self.assertEqual(self._row(r["id"])["trade_date"], date.today().isoformat())

    def test_bad_kind(self):
        with self.assertRaises(ValueError):
            ledger.add({"kind": "NOPE", "amount": 1})

    def test_reversal_via_add_rejected(self):
        with self.assertRaises(ValueError):
            ledger.add({"kind": "REVERSAL", "amount": 1})

    def test_buy_sell_validation(self):
        with self.assertRaises(ValueError):
            ledger.add({"kind": "BUY", "qty": 1, "price": 1})  # no ticker
        with self.assertRaises(ValueError):
            ledger.add({"kind": "BUY", "ticker": "PETR4", "price": 1})  # no qty
        with self.assertRaises(ValueError):
            ledger.add({"kind": "SELL", "ticker": "PETR4", "qty": 0, "price": 1})
        with self.assertRaises(ValueError):
            ledger.add({"kind": "SELL", "ticker": "PETR4", "qty": -1, "price": 1})
        self.assertEqual(store.rows("SELECT * FROM ledger_txn"), [])

    def test_split_validation(self):
        with self.assertRaises(ValueError):
            ledger.add({"kind": "SPLIT", "price": 2})  # no ticker
        with self.assertRaises(ValueError):
            ledger.add({"kind": "SPLIT", "ticker": "PETR4"})  # no ratio
        with self.assertRaises(ValueError):
            ledger.add({"kind": "SPLIT", "ticker": "PETR4", "price": -2})
        self.assertEqual(store.rows("SELECT * FROM ledger_txn"), [])


class LedgerReverseTest(unittest.TestCase):
    def setUp(self):
        _clear()

    def test_reverse_creates_offsetting_entry(self):
        a = ledger.add({"kind": "BUY", "ticker": "PETR4", "qty": 10, "price": 30, "trade_date": "2024-01-02"})
        r = ledger.reverse(a["id"], note="oops")
        row = store.one("SELECT * FROM ledger_txn WHERE id=?", (r["id"],))
        self.assertEqual(row["kind"], "REVERSAL")
        self.assertEqual(row["reverses_id"], a["id"])
        self.assertEqual(row["amount"], 300.0)
        self.assertEqual(row["ticker"], "PETR4")
        self.assertEqual(row["note"], "oops")

    def test_reverse_default_note(self):
        a = ledger.add({"kind": "DEPOSIT", "amount": 10})
        r = ledger.reverse(a["id"])
        row = store.one("SELECT note FROM ledger_txn WHERE id=?", (r["id"],))
        self.assertEqual(row["note"], f"estorno #{a['id']}")

    def test_double_reverse_raises(self):
        a = ledger.add({"kind": "DEPOSIT", "amount": 10})
        ledger.reverse(a["id"])
        with self.assertRaises(ValueError):
            ledger.reverse(a["id"])

    def test_unknown_id_raises(self):
        with self.assertRaises(ValueError):
            ledger.reverse(99999)

    def test_reversal_of_reversal_raises(self):
        a = ledger.add({"kind": "DEPOSIT", "amount": 10})
        r = ledger.reverse(a["id"])
        with self.assertRaises(ValueError):
            ledger.reverse(r["id"])

    def test_positions_ignore_reversed_entries(self):
        keep = ledger.add({"kind": "BUY", "ticker": "PETR4", "qty": 10, "price": 10, "trade_date": "2024-01-02"})
        bad = ledger.add({"kind": "BUY", "ticker": "PETR4", "qty": 100, "price": 99, "trade_date": "2024-01-03"})
        ledger.reverse(bad["id"])
        res = ledger.positions()
        p = _pos(res, "PETR4")
        self.assertEqual(p["qty"], 10.0)
        self.assertAlmostEqual(p["avg"], 10.0)
        cash = {(c["account"], c["currency"]): c["balance"] for c in res["cash"]}
        self.assertAlmostEqual(cash[("PRINCIPAL", "BRL")], -100.0)
        self.assertEqual([e["id"] for e in ledger._active()], [keep["id"]])

    def test_entries_include_reversals(self):
        a = ledger.add({"kind": "DEPOSIT", "amount": 10})
        ledger.reverse(a["id"])
        self.assertEqual([e["kind"] for e in ledger.entries()], ["DEPOSIT", "REVERSAL"])


class PositionsTest(unittest.TestCase):
    def setUp(self):
        _clear()

    def test_empty_ledger(self):
        res = ledger.positions()
        self.assertEqual(res["positions"], [])
        self.assertEqual(res["cash"], [])
        self.assertEqual(res["market_value"], 0.0)
        self.assertEqual(res["income"], 0.0)
        self.assertIsNone(res["mwr"])

    def test_weighted_average_cost(self):
        ledger.add({"kind": "BUY", "ticker": "PETR4", "qty": 10, "price": 10, "trade_date": "2024-01-02"})
        ledger.add({"kind": "BUY", "ticker": "PETR4", "qty": 30, "price": 20, "trade_date": "2024-01-03"})
        p = _pos(ledger.positions(), "PETR4")
        self.assertEqual(p["qty"], 40.0)
        self.assertAlmostEqual(p["avg"], 17.5)
        self.assertAlmostEqual(p["cost"], 700.0)
        self.assertEqual(p["realized"], 0.0)

    def test_realized_pnl_on_sell_keeps_avg(self):
        ledger.add({"kind": "BUY", "ticker": "PETR4", "qty": 10, "price": 10, "trade_date": "2024-01-02"})
        ledger.add({"kind": "BUY", "ticker": "PETR4", "qty": 30, "price": 20, "trade_date": "2024-01-03"})
        ledger.add({"kind": "SELL", "ticker": "PETR4", "qty": 15, "price": 25, "trade_date": "2024-01-04"})
        p = _pos(ledger.positions(), "PETR4")
        self.assertEqual(p["qty"], 25.0)
        self.assertAlmostEqual(p["avg"], 17.5)
        self.assertAlmostEqual(p["realized"], 15 * (25 - 17.5))
        self.assertAlmostEqual(p["cost"], 25 * 17.5)

    def test_realized_loss_is_negative(self):
        ledger.add({"kind": "BUY", "ticker": "X1", "qty": 10, "price": 10, "trade_date": "2024-01-02"})
        ledger.add({"kind": "SELL", "ticker": "X1", "qty": 10, "price": 8, "trade_date": "2024-01-03"})
        p = _pos(ledger.positions(), "X1")
        self.assertAlmostEqual(p["realized"], -20.0)
        self.assertEqual(p["qty"], 0.0)

    def test_rebuy_after_full_sell_resets_avg(self):
        ledger.add({"kind": "BUY", "ticker": "X1", "qty": 10, "price": 10, "trade_date": "2024-01-02"})
        ledger.add({"kind": "SELL", "ticker": "X1", "qty": 10, "price": 12, "trade_date": "2024-01-03"})
        ledger.add({"kind": "BUY", "ticker": "X1", "qty": 5, "price": 40, "trade_date": "2024-01-04"})
        p = _pos(ledger.positions(), "X1")
        self.assertEqual(p["qty"], 5.0)
        self.assertAlmostEqual(p["avg"], 40.0)

    def test_split_adjusts_qty_and_avg(self):
        ledger.add({"kind": "BUY", "ticker": "ABEV3", "qty": 10, "price": 20, "trade_date": "2024-01-02"})
        ledger.add({"kind": "SPLIT", "ticker": "ABEV3", "price": 2, "trade_date": "2024-02-01"})
        p = _pos(ledger.positions(), "ABEV3")
        self.assertEqual(p["qty"], 20.0)
        self.assertAlmostEqual(p["avg"], 10.0)
        self.assertAlmostEqual(p["cost"], 200.0)

    def test_split_adds_no_cash(self):
        ledger.add({"kind": "BUY", "ticker": "ABEV3", "qty": 10, "price": 20, "trade_date": "2024-01-02"})
        ledger.add({"kind": "SPLIT", "ticker": "ABEV3", "price": 2, "trade_date": "2024-02-01"})
        cash = ledger.positions()["cash"]
        self.assertAlmostEqual(cash[0]["balance"], -200.0)

    def test_income_from_dividends_and_jcp(self):
        ledger.add({"kind": "BUY", "ticker": "ITUB4", "qty": 10, "price": 10, "trade_date": "2024-01-02"})
        ledger.add({"kind": "DIVIDEND", "ticker": "ITUB4", "amount": 5, "trade_date": "2024-02-01"})
        ledger.add({"kind": "JCP", "ticker": "ITUB4", "amount": 3, "trade_date": "2024-03-01"})
        ledger.add({"kind": "DEPOSIT", "amount": 1000, "trade_date": "2024-01-01"})
        res = ledger.positions()
        self.assertAlmostEqual(res["income"], 8.0)
        self.assertAlmostEqual(_pos(res, "ITUB4")["income"], 8.0)

    def test_cash_per_account_and_currency(self):
        ledger.add({"kind": "DEPOSIT", "amount": 1000, "trade_date": "2024-01-01"})
        ledger.add({"kind": "WITHDRAW", "amount": 100, "trade_date": "2024-01-02"})
        ledger.add({"kind": "FEE", "amount": 5, "trade_date": "2024-01-03"})
        ledger.add({"kind": "DEPOSIT", "amount": 50, "currency": "USD", "trade_date": "2024-01-01"})
        ledger.add({"kind": "DEPOSIT", "amount": 70, "account": "ALT", "trade_date": "2024-01-01"})
        ledger.add({"kind": "BUY", "ticker": "PETR4", "qty": 10, "price": 10, "account": "ALT", "trade_date": "2024-01-02"})
        cash = {(c["account"], c["currency"]): c["balance"] for c in ledger.positions()["cash"]}
        self.assertAlmostEqual(cash[("PRINCIPAL", "BRL")], 895.0)
        self.assertAlmostEqual(cash[("PRINCIPAL", "USD")], 50.0)
        self.assertAlmostEqual(cash[("ALT", "BRL")], -30.0)
        self.assertEqual(len(cash), 3)

    def test_positions_separate_per_account(self):
        ledger.add({"kind": "BUY", "ticker": "PETR4", "qty": 10, "price": 10, "trade_date": "2024-01-02"})
        ledger.add({"kind": "BUY", "ticker": "PETR4", "qty": 5, "price": 20, "account": "ALT", "trade_date": "2024-01-02"})
        res = ledger.positions()
        self.assertEqual(_pos(res, "PETR4")["qty"], 10.0)
        self.assertEqual(_pos(res, "PETR4", "ALT")["qty"], 5.0)

    def test_market_value_and_unrealized(self):
        ledger.add({"kind": "BUY", "ticker": "PETR4", "qty": 10, "price": 10, "trade_date": "2023-01-02"})
        _price("PETR4", "2024-01-01", 11.0)
        _price("PETR4", "2024-06-01", 15.0, source="a")
        _price("PETR4", "2024-03-01", 99.0, source="b")  # older than 2024-06-01
        res = ledger.positions()
        p = _pos(res, "PETR4")
        self.assertEqual(p["last"], 15.0)
        self.assertEqual(p["last_date"], "2024-06-01")
        self.assertEqual(p["price_source"], "a")
        self.assertAlmostEqual(p["mv"], 150.0)
        self.assertAlmostEqual(p["unrealized"], 50.0)
        self.assertAlmostEqual(res["market_value"], 150.0)
        # buy -100 in 2023 then +150 today -> positive MWR
        self.assertIsNotNone(res["mwr"])
        self.assertGreater(res["mwr"], 0)

    def test_unpriced_position_has_no_mv(self):
        ledger.add({"kind": "BUY", "ticker": "PETR4", "qty": 10, "price": 10, "trade_date": "2023-01-02"})
        res = ledger.positions()
        p = _pos(res, "PETR4")
        self.assertNotIn("mv", p)
        self.assertEqual(res["market_value"], 0.0)
        self.assertIsNone(res["mwr"])  # only an outflow

    def test_closed_position_ignores_price_for_mv(self):
        ledger.add({"kind": "BUY", "ticker": "PETR4", "qty": 10, "price": 10, "trade_date": "2023-01-02"})
        ledger.add({"kind": "SELL", "ticker": "PETR4", "qty": 10, "price": 12, "trade_date": "2023-06-02"})
        _price("PETR4", "2024-01-01", 50.0)
        res = ledger.positions()
        self.assertEqual(res["market_value"], 0.0)
        self.assertNotIn("mv", _pos(res, "PETR4"))

    def test_mwr_without_priced_positions(self):
        ledger.add({"kind": "BUY", "ticker": "PETR4", "qty": 10, "price": 100, "trade_date": "2023-01-01"})
        ledger.add({"kind": "SELL", "ticker": "PETR4", "qty": 10, "price": 110, "trade_date": "2024-01-01"})
        res = ledger.positions()
        self.assertEqual(res["market_value"], 0.0)
        self.assertAlmostEqual(res["mwr"], 0.10, places=4)

    def test_mwr_excludes_deposits_and_withdrawals(self):
        ledger.add({"kind": "DEPOSIT", "amount": 5000, "trade_date": "2022-01-01"})
        ledger.add({"kind": "BUY", "ticker": "PETR4", "qty": 10, "price": 100, "trade_date": "2023-01-01"})
        ledger.add({"kind": "SELL", "ticker": "PETR4", "qty": 10, "price": 110, "trade_date": "2024-01-01"})
        ledger.add({"kind": "WITHDRAW", "amount": 900, "trade_date": "2024-01-02"})
        self.assertAlmostEqual(ledger.positions()["mwr"], 0.10, places=4)


class XirrTest(unittest.TestCase):
    def test_known_ten_percent(self):
        d0 = date(2023, 1, 1)
        r = ledger.xirr([(d0, -1000.0), (d0 + timedelta(days=365), 1100.0)])
        self.assertIsNotNone(r)
        self.assertAlmostEqual(r, 0.10, places=5)

    def test_known_negative_return(self):
        d0 = date(2023, 1, 1)
        r = ledger.xirr([(d0, -1000.0), (d0 + timedelta(days=365), 900.0)])
        self.assertAlmostEqual(r, -0.10, places=5)

    def test_multi_flow_npv_is_zero(self):
        d0 = date(2023, 1, 1)
        flows = [(d0, -1000.0), (d0 + timedelta(days=180), -500.0), (d0 + timedelta(days=400), 1800.0)]
        r = ledger.xirr(flows)
        self.assertIsNotNone(r)
        npv = sum(v / (1 + r) ** ((d - d0).days / 365.0) for d, v in flows)
        self.assertAlmostEqual(npv, 0.0, places=4)

    def test_none_for_empty(self):
        self.assertIsNone(ledger.xirr([]))

    def test_none_for_one_sided_flows(self):
        d0 = date(2023, 1, 1)
        self.assertIsNone(ledger.xirr([(d0, -100.0), (d0 + timedelta(days=10), -50.0)]))
        self.assertIsNone(ledger.xirr([(d0, 100.0), (d0 + timedelta(days=10), 50.0)]))
        self.assertIsNone(ledger.xirr([(d0, -100.0)]))
        self.assertIsNone(ledger.xirr([(d0, 0.0), (d0 + timedelta(days=10), 0.0)]))


if __name__ == "__main__":
    unittest.main()
