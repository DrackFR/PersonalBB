"""Stdlib unittest suite. Run: python -m unittest discover -s sidecar/tests (with PYTHONPATH=sidecar/src)."""

import os
import tempfile
import unittest
from datetime import date

_tmp = tempfile.mkdtemp(prefix="pbb-test-")
os.environ["PERSONALBB_MODE"] = "fixtures"
os.environ["PERSONALBB_STATE_DIR"] = os.path.join(_tmp, "state")
os.environ["PERSONALBB_DATA_DIR"] = os.path.join(_tmp, "data")
os.environ["PERSONALBB_PROFILE"] = "test"  # config.py refuses dirs inside the real %LOCALAPPDATA%\PersonalBB

from personalbb_worker import bonds, ledger, screen, store  # noqa: E402
from personalbb_worker.calendar_br import business_days, easter, is_business_day  # noqa: E402
from personalbb_worker.sources import cotahist  # noqa: E402


class CalendarTest(unittest.TestCase):
    def test_easter(self):
        self.assertEqual(easter(2026), date(2026, 4, 5))
        self.assertEqual(easter(2025), date(2025, 4, 20))

    def test_holidays(self):
        self.assertFalse(is_business_day(date(2026, 2, 16)))  # Carnaval
        self.assertFalse(is_business_day(date(2026, 6, 4)))   # Corpus Christi
        self.assertFalse(is_business_day(date(2026, 11, 20)))  # Consciência Negra
        self.assertTrue(is_business_day(date(2026, 10, 27)))

    def test_du_year(self):
        # 261 weekdays in 2026 minus 12 weekday holidays.
        self.assertEqual(business_days(date(2026, 1, 1), date(2027, 1, 1)), 249)


class BondTest(unittest.TestCase):
    def test_ltn_closed_form(self):
        settle, mat = date(2026, 1, 2), date(2027, 1, 1)
        du = business_days(settle, mat)
        r = bonds.price("LTN", mat, 0.10, settle)
        self.assertEqual(r["du"], du)
        self.assertAlmostEqual(r["pu"], bonds.trunc(1000 / 1.10 ** (du / 252), 6), places=6)

    def test_truncation(self):
        self.assertEqual(bonds.trunc(1.23456789, 4), 1.2345)
        self.assertEqual(bonds.trunc(999.9999999, 6), 999.999999)

    def test_ntnb_quote_and_yield_roundtrip(self):
        settle, mat = date(2026, 10, 28), date(2035, 5, 15)
        r = bonds.price("NTN-B", mat, 0.075, settle, vna=4500.0)
        self.assertLess(r["quote"], 100)  # 7.5% yield > 6% coupon -> discount
        self.assertAlmostEqual(r["pu"], bonds.trunc(4500.0 * r["quote"] / 100, 6), places=6)
        y = bonds.yield_from_price("NTN-B", mat, sum(f["pv"] for f in r["flows"]), settle)
        self.assertAlmostEqual(y, 0.075, places=8)

    def test_ntnf_coupons(self):
        r = bonds.price("NTN-F", date(2029, 1, 1), 0.13, date(2026, 10, 28))
        self.assertEqual([f["date"] for f in r["flows"]][:2], ["2027-01-01", "2027-07-01"])
        self.assertAlmostEqual(r["flows"][-1]["cf"], 1048.80885)


def _cotahist_line(ticker="TEST3", d="20261026", close=3456, fatcot=1):
    def num(v, n):
        return str(v).rjust(n, "0")
    line = ("01" + d + "02" + ticker.ljust(12) + "010" + "TESTE SA".ljust(12) + "ON NM".ljust(10) + " " * 3 + "R$  "
            + num(3400, 13) + num(3500, 13) + num(3300, 13) + num(3450, 13) + num(close, 13) + num(0, 13) + num(0, 13)
            + num(1200, 5) + num(10000, 18) + num(3456000, 18) + num(0, 13) + "0" + "99991231" + num(fatcot, 7)
            + num(0, 13) + "BRTESTACNOR0" + "000")
    assert len(line) == 245, len(line)
    return line.encode()


class CotahistTest(unittest.TestCase):
    def test_parse(self):
        lines = [b"00COTAHIST.2026".ljust(245), _cotahist_line(), _cotahist_line("LOTE3", fatcot=1000)]
        qs = list(cotahist.parse_lines(lines))
        self.assertEqual(len(qs), 2)
        self.assertEqual(qs[0]["ticker"], "TEST3")
        self.assertEqual(qs[0]["date"], "2026-10-26")
        self.assertAlmostEqual(qs[0]["close"], 34.56)
        self.assertAlmostEqual(qs[1]["close"], 0.03456)
        self.assertEqual(qs[0]["isin"], "BRTESTACNOR0")

    def test_import(self):
        res = cotahist.import_bytes(b"\n".join([_cotahist_line()]), "t.txt")
        self.assertEqual(res["rows"], 1)
        self.assertEqual(store.one("SELECT close FROM price_bar WHERE ticker='TEST3'")["close"], 34.56)


class ScreenTest(unittest.TestCase):
    def setUp(self):
        conn = store.db()
        conn.execute("DELETE FROM screen_metric")
        conn.executemany("INSERT INTO screen_metric VALUES (?,?,?,?,?,?,?)", [
            (2025, "1", "A", '{"roe": 0.2, "margem_liq": 0.1, "dl_pl": 0.5}', None, "t", "t"),
            (2025, "2", "B", '{"roe": 0.05, "margem_liq": 0.2, "dl_pl": null}', None, "t", "t"),
            (2025, "3", "C", '{"roe": null, "margem_liq": 0.3, "dl_pl": 1.0}', None, "t", "t"),
        ])
        conn.commit()

    def test_basic(self):
        r = screen.run("roe > 15% and margem_liq >= 0.1", 2025)
        self.assertEqual([x["name"] for x in r["results"]], ["A"])
        self.assertEqual(r["coverage"][0]["available"], 2)
        self.assertEqual(r["coverage"][0]["total"], 3)
        self.assertEqual(r["excluded_missing"], 1)

    def test_policy_fail_and_or(self):
        r = screen.run("roe > 0.1 or margem_liq > 0.25", 2025, policy="fail")
        self.assertEqual(sorted(x["name"] for x in r["results"]), ["A", "C"])  # C: roe missing counts as false, margem_liq branch still passes

    def test_errors(self):
        with self.assertRaises(ValueError):
            screen.run("foo > 1", 2025)
        with self.assertRaises(ValueError):
            screen.run("roe >", 2025)

    def test_sort(self):
        r = screen.run("margem_liq > 0", 2025, sort="-margem_liq")
        self.assertEqual([x["name"] for x in r["results"]], ["C", "B", "A"])


class LedgerTest(unittest.TestCase):
    def test_average_cost_and_reversal(self):
        store.db().execute("DELETE FROM ledger_txn")
        ledger.add({"kind": "BUY", "ticker": "AAAA3", "qty": 100, "price": 10, "trade_date": "2026-01-05"})
        ledger.add({"kind": "BUY", "ticker": "AAAA3", "qty": 100, "price": 20, "trade_date": "2026-02-05"})
        wrong = ledger.add({"kind": "SELL", "ticker": "AAAA3", "qty": 150, "price": 30, "trade_date": "2026-03-05"})
        ledger.reverse(wrong["id"])
        ledger.add({"kind": "SELL", "ticker": "AAAA3", "qty": 50, "price": 30, "trade_date": "2026-03-05"})
        p = ledger.positions()["positions"][0]
        self.assertAlmostEqual(p["avg"], 15.0)
        self.assertAlmostEqual(p["qty"], 150)
        self.assertAlmostEqual(p["realized"], 750.0)
        self.assertEqual(len(ledger.entries()), 5)  # append-only

    def test_xirr(self):
        r = ledger.xirr([(date(2025, 1, 1), -100.0), (date(2026, 1, 1), 110.0)])
        self.assertAlmostEqual(r, 0.10, places=4)


if __name__ == "__main__":
    unittest.main()
