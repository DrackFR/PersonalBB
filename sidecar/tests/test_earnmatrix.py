"""EM (earnmatrix): discrete quarters from filed 3-month and year-to-date figures, Q4 from the year, TTM, US fiscal
calendars. Synthetic facts only; nothing is downloaded."""

from _isolation import TMP as _TMP  # noqa: F401  (must precede package import)

import unittest  # noqa: E402

from personalbb_worker import earnmatrix as em  # noqa: E402


def _f(doc, stmt, dt_refer, ini, fim, code, value, label="", versao=1):
    return {"doc": doc, "statement": stmt, "dt_refer": dt_refer, "versao": versao, "dt_ini": ini, "dt_fim": fim,
            "cd_conta": code, "ds_conta": label, "value": value, "escala": "MIL", "available_at": f"{dt_refer}T10:00"}


def _br_year(y, sales_q, cfo_ytd, da_ytd, ebit_q):
    """One calendar year of ITR (Q1–Q3) + DFP facts: 3-month sales/EBIT, year-to-date cash flows and D&A."""
    ends = [f"{y}-03-31", f"{y}-06-30", f"{y}-09-30", f"{y}-12-31"]
    starts = [f"{y}-01-01", f"{y}-04-01", f"{y}-07-01", f"{y}-10-01"]
    out = []
    for k in range(3):
        out += [_f("ITR", "DRE", ends[k], starts[k], ends[k], "3.01", sales_q[k]),
                _f("ITR", "DRE", ends[k], starts[k], ends[k], "3.05", ebit_q[k]),
                _f("ITR", "DFC_MI", ends[k], f"{y}-01-01", ends[k], "6.01", cfo_ytd[k]),
                _f("ITR", "DFC_MI", ends[k], f"{y}-01-01", ends[k], "6.01.01.02", da_ytd[k], "Depreciação e amortização"),
                _f("ITR", "BPA", ends[k], None, ends[k], "1", 1000 + k)]
    out += [_f("DFP", "DRE", ends[3], f"{y}-01-01", ends[3], "3.01", sum(sales_q)),
            _f("DFP", "DRE", ends[3], f"{y}-01-01", ends[3], "3.05", sum(ebit_q)),
            _f("DFP", "DFC_MI", ends[3], f"{y}-01-01", ends[3], "6.01", cfo_ytd[3]),
            _f("DFP", "DFC_MI", ends[3], f"{y}-01-01", ends[3], "6.01.01.02", da_ytd[3], "Depreciação e amortização"),
            _f("DFP", "BPA", ends[3], None, ends[3], "1", 2000)]
    return out


class BrazilTest(unittest.TestCase):
    def setUp(self):
        facts = _br_year(2024, [10, 11, 12, 13], [5, 9, 15, 20], [-1, -2, -3, -4], [3, 3, 3, 3])
        facts += _br_year(2025, [12, 13, 14, 15], [6, 12, 17, 25], [-1, -2, -3, -4], [4, 4, 4, 4])
        self.src = em._BR(facts, "TEST3")

    def test_sales_quarters_and_q4_from_year(self):
        rows = em.build(self.src, "SALES", [2024, 2025])
        self.assertEqual([r["fy"] for r in rows], [2024, 2025])
        q = [c["value"] for c in rows[0]["quarters"]]
        self.assertEqual(q, [10000.0, 11000.0, 12000.0, 13000.0])  # MIL → units; Q4 = year − 9 months
        self.assertTrue(rows[0]["quarters"][3]["derived"])
        self.assertFalse(rows[0]["quarters"][1]["derived"])
        self.assertEqual(rows[1]["annual"]["value"], 54000.0)

    def test_cash_flow_quarters_from_year_to_date(self):
        rows = em.build(self.src, "CFO", [2025])
        self.assertEqual([c["value"] for c in rows[0]["quarters"]], [6000.0, 6000.0, 5000.0, 8000.0])
        self.assertTrue(all(c["derived"] for c in rows[0]["quarters"][1:]))

    def test_ebitda_is_ebit_plus_da(self):
        rows = em.build(self.src, "EBITDA", [2025])
        # Q1: EBIT 4 + |D&A 1|; Q2: (8 + 2) − (4 + 1) via year to date; annual 16 + 4
        self.assertEqual(rows[0]["quarters"][0]["value"], 5000.0)
        self.assertEqual(rows[0]["quarters"][1]["value"], 5000.0)
        self.assertEqual(rows[0]["annual"]["value"], 20000.0)

    def test_balance_and_ttm(self):
        rows = em.build(self.src, "ASSETS", [2025])
        self.assertEqual([c["value"] for c in rows[0]["quarters"]], [1000000.0, 1001000.0, 1002000.0, 2000000.0])
        sales = em.build(self.src, "SALES", [2024, 2025])
        t = em.ttm(sales, "flow")
        self.assertEqual(t["value"], 54000.0)
        self.assertEqual(t["prior"], 46000.0)
        self.assertEqual(t["end"], "2025-12-31")

    def test_latest_version_wins(self):
        facts = _br_year(2025, [12, 13, 14, 15], [6, 12, 17, 25], [-1, -2, -3, -4], [4, 4, 4, 4])
        facts.append(_f("ITR", "DRE", "2025-03-31", "2025-01-01", "2025-03-31", "3.01", 99, versao=2))
        rows = em.build(em._BR(facts, "TEST3"), "SALES", [2025])
        self.assertEqual(rows[0]["quarters"][0]["value"], 99000.0)


def _usf(start, end, val, fy, fp, form="10-Q", filed=None):
    return {"start": start, "end": end, "val": val, "fy": fy, "fp": fp, "form": form, "filed": filed or end}


class USTest(unittest.TestCase):
    """A September fiscal year (Q1 ends in December), revenue in 3-month figures, operating cash flow year to date."""

    def setUp(self):
        rev = [_usf("2024-09-29", "2024-12-28", 124, 2025, "Q1", filed="2025-01-31"),
               _usf("2024-12-29", "2025-03-29", 95, 2025, "Q2", filed="2025-05-02"),
               _usf("2025-03-30", "2025-06-28", 94, 2025, "Q3", filed="2025-08-01"),
               _usf("2024-09-29", "2025-09-27", 416, 2025, "FY", "10-K", filed="2025-10-31"),
               _usf("2025-09-28", "2025-12-27", 143, 2026, "Q1", filed="2026-01-30")]
        cfo = [_usf("2024-09-29", "2024-12-28", 30, 2025, "Q1", filed="2025-01-31"),
               _usf("2024-09-29", "2025-03-29", 54, 2025, "Q2", filed="2025-05-02"),
               _usf("2024-09-29", "2025-06-28", 81, 2025, "Q3", filed="2025-08-01"),
               _usf("2024-09-29", "2025-09-27", 111, 2025, "FY", "10-K", filed="2025-10-31")]
        gaap = {"RevenueFromContractWithCustomerExcludingAssessedTax": {"units": {"USD": rev}},
                "NetCashProvidedByUsedInOperatingActivities": {"units": {"USD": cfo}}}
        self.src = em._US(gaap, [], lambda filed, splits: 1.0)

    def test_fiscal_calendar(self):
        cal = self.src.calendar()
        self.assertEqual(cal[2025]["s0"], "2024-09-29")
        self.assertEqual(cal[2025]["ends"], ["2024-12-28", "2025-03-29", "2025-06-28", "2025-09-27"])
        self.assertEqual(cal[2026]["ends"][0], "2025-12-27")

    def test_quarters(self):
        rows = em.build(self.src, "SALES", [2025, 2026])
        self.assertEqual([c["value"] for c in rows[0]["quarters"]], [124, 95, 94, 103])
        self.assertEqual(rows[0]["annual"]["value"], 416)
        self.assertEqual(rows[1]["quarters"][0]["value"], 143)
        self.assertIsNone(rows[1]["annual"]["value"])
        cfo = em.build(self.src, "CFO", [2025])
        self.assertEqual([c["value"] for c in cfo[0]["quarters"]], [30, 24, 27, 30])

    def test_ttm(self):
        rows = em.build(self.src, "SALES", [2025, 2026])
        self.assertEqual(em.ttm(rows, "flow")["value"], 95 + 94 + 103 + 143)


if __name__ == "__main__":
    unittest.main()
