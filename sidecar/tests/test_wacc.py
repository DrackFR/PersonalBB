"""WACC math, defaults precedence and the cost-of-debt helpers (offline: defaults are passed in)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest

from personalbb_worker import wacc

# Default inputs as wacc.defaults() returns them (PETR4, 2026-10-28 live run, rounded).
BASE = {
    "ticker": "PETR4", "market": "BR", "name": "PETROBRAS", "sector": "Petróleo e Gás", "currency": "BRL", "financial": False,
    "inputs": {
        "rf": {"value": 14.81, "source": "B3 DI1 pré, 10.0 anos", "date": "2026-10-27", "note": None},
        "rf_real": {"value": 7.92, "source": "NTN-B 2037", "date": "2026-10-27", "note": None},
        "infl": {"value": 6.39, "source": "inflação implícita", "date": "2026-10-27", "note": None},
        "beta": {"value": 0.66, "source": "BETA vs Ibovespa", "date": "2026-10-28", "note": None, "beta_adj": 0.77},
        "e": {"value": 724.2e9, "source": "valor de mercado (brapi)", "date": "2026-10-28", "note": None},
    },
    "balance": {"date": "2026-06-30", "gross_debt": 366.5e9, "cash": 53.8e9, "net_debt": 312.7e9, "source": "CVM"},
    "kd_calc": {"period": "FY 2025", "interest": -24064000.0, "account": "3.06.02.01 Despesas financeiras",
                "debt_end": 384025000.0, "debt_start": 373467000.0, "kd": 6.3536, "unit": "MIL"},
    "errors": {}, "computed_at": "2026-10-28T16:00:00+00:00",
}


class MathTest(unittest.TestCase):
    def test_compute(self):
        r = wacc.compute(rf=10.0, beta=1.2, erp=5.0, crp=1.0, kd=12.0, tax=34.0, equity=600.0, debt=400.0, infl=4.0)
        self.assertAlmostEqual(r["ke"], 17.0)
        self.assertAlmostEqual(r["kd_after_tax"], 7.92)
        self.assertAlmostEqual(r["we"], 0.6)
        self.assertAlmostEqual(r["wacc"], 0.6 * 17 + 0.4 * 7.92)
        self.assertAlmostEqual(r["wacc_real"], ((1 + r["wacc"] / 100) / 1.04 - 1) * 100)
        self.assertAlmostEqual(r["d_e"], 400 / 600)

    def test_net_cash_and_missing(self):
        r = wacc.compute(10, 1, 5, 0, None, 34, 100.0, -50.0, None)
        self.assertEqual(r["wd"], 0.0)
        self.assertAlmostEqual(r["wacc"], 15.0)        # D = 0: no Kd needed
        self.assertIsNone(r["wacc_real"])               # no inflation, no real figure (never zero)
        r = wacc.compute(10, 1, 5, 0, 12, 34, None, 50.0, 4)
        self.assertIsNone(r["wacc"])
        self.assertAlmostEqual(r["ke"], 15.0)
        r = wacc.compute(10, 1, 5, 0, None, 34, 100.0, 50.0, 4)
        self.assertIsNone(r["wacc"])                    # debt but no Kd

    def test_implied_kd(self):
        self.assertAlmostEqual(wacc.implied_kd(-24064.0, 384025.0, 373467.0), 24064 / 378746 * 100)
        self.assertAlmostEqual(wacc.implied_kd(10.0, 100.0, None), 10.0)
        self.assertIsNone(wacc.implied_kd(None, 100.0, 90.0))
        self.assertIsNone(wacc.implied_kd(5.0, 0.0, None))

    def test_br_interest_prefers_split_sub_account(self):
        col = "FY 2025||2025-12-31"
        dre = {"rows": [{"code": "3.06.02", "label": "Despesas Financeiras", "values": {col: -3315000.0}},
                        {"code": "3.06.02.01", "label": "Despesas financeiras", "values": {col: -24064000.0}},
                        {"code": "3.06.02.02", "label": "Variações monetárias e cambiais, líquidas", "values": {col: 20749000.0}}]}
        self.assertEqual(wacc.br_interest(dre, col)[0], -24064000.0)
        dre = {"rows": [{"code": "3.06.02", "label": "Despesas Financeiras", "values": {col: -6218344.0}}]}
        self.assertEqual(wacc.br_interest(dre, col), (-6218344.0, "3.06.02 Despesas Financeiras"))


class AssembleTest(unittest.TestCase):
    def test_defaults(self):
        d = wacc.wacc("PETR4", {}, BASE)
        i = d["inputs"]
        self.assertEqual(i["erp"]["value"], wacc.DEFAULT_ERP)
        self.assertEqual(i["crp"]["value"], 0.0)
        self.assertEqual(i["tax"]["value"], 34.0)
        self.assertAlmostEqual(i["kd"]["value"], 6.3536)
        self.assertAlmostEqual(i["d"]["value"], 312.7e9)          # net debt by default
        self.assertFalse(any(v["edited"] for v in i.values()))
        r = d["result"]
        we = 724.2e9 / (724.2e9 + 312.7e9)
        self.assertAlmostEqual(r["wacc"], we * (14.81 + 0.66 * 5) + (1 - we) * 6.3536 * 0.66)
        self.assertEqual(d["missing"], [])

    def test_overrides_and_gross_debt(self):
        d = wacc.wacc("PETR4", {"beta": "1,1", "erp": "6", "kd": "9", "debt": "gross"}, BASE)
        i = d["inputs"]
        self.assertEqual(i["beta"]["value"], 1.1)
        self.assertTrue(i["beta"]["edited"])
        self.assertAlmostEqual(i["beta"]["default"], 0.66)
        self.assertAlmostEqual(i["d"]["value"], 366.5e9)
        self.assertAlmostEqual(d["result"]["ke"], 14.81 + 1.1 * 6)
        with self.assertRaises(ValueError):
            wacc.wacc("PETR4", {"beta": "abc"}, BASE)
        with self.assertRaises(ValueError):
            wacc.wacc("PETR4", {"debt": "book"}, BASE)

    def test_implausible_kd_falls_back_to_spread(self):
        base = {**BASE, "kd_calc": {**BASE["kd_calc"], "kd": 183.0}}
        k = wacc.wacc("ABEV3", {}, base)["inputs"]["kd"]
        self.assertAlmostEqual(k["value"], 14.81 + wacc.DEFAULT_SPREAD)
        self.assertIn("fora da faixa", k["note"])

    def test_financial_equity_only(self):
        d = wacc.wacc("ITUB4", {}, {**BASE, "financial": True, "kd_calc": {}, "balance": {}})
        self.assertEqual(d["inputs"]["d"]["value"], 0.0)
        self.assertAlmostEqual(d["result"]["wacc"], d["result"]["ke"])

    def test_missing_equity(self):
        base = {**BASE, "inputs": {k: v for k, v in BASE["inputs"].items() if k != "e"}}
        d = wacc.wacc("PETR4", {}, base)
        self.assertIn("e", d["missing"])
        self.assertIsNone(d["result"]["wacc"])
        self.assertIsNotNone(d["result"]["ke"])
        d = wacc.wacc("PETR4", {"e": "700000000000"}, base)
        self.assertIsNotNone(d["result"]["wacc"])


class UsDebtTest(unittest.TestCase):
    def test_stale_concepts_are_skipped(self):
        def pts(*xs):
            return {"units": {"USD": [{"form": "10-K", "end": e, "start": s, "val": v, "filed": e} for e, s, v in xs]}}
        gaap = {
            "Assets": pts(("2025-09-27", None, 1), ("2024-09-28", None, 1)),
            "LongTermDebtNoncurrent": pts(("2025-09-27", None, 78.0), ("2024-09-28", None, 85.0)),
            "LongTermDebtCurrent": pts(("2025-09-27", None, 12.0)),
            "CommercialPaper": pts(("2025-09-27", None, 8.0)),
            "CashAndCashEquivalentsAtCarryingValue": pts(("2025-09-27", None, 36.0)),
            "MarketableSecuritiesCurrent": pts(("2025-09-27", None, 19.0)),
            "InterestExpense": pts(("2023-09-30", "2022-09-25", 3.9)),          # stopped being reported: skipped
        }
        d = wacc.us_debt(gaap)
        self.assertEqual(d["gross_debt"], 98.0)
        self.assertEqual(d["net_debt"], 43.0)
        self.assertIsNone(d["interest"])
        self.assertIsNone(d["kd"])
        gaap["InterestExpenseNonoperating"] = pts(("2025-09-27", "2024-09-29", 4.5))
        d = wacc.us_debt(gaap)
        self.assertEqual(d["interest"], 4.5)
        self.assertAlmostEqual(d["kd"], 4.5 / ((90 + 97) / 2) * 100)


if __name__ == "__main__":
    unittest.main()
