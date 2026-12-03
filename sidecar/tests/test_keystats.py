"""FIN "KEY" (Destaques): key stats built from the as-filed statements."""

import _isolation  # noqa: F401  (must stay the first import: pins state/data dirs and PROFILE=test)

import unittest

from personalbb_worker import ratios


def stmt(cols, rows):
    return {"columns": cols, "rows": [{"code": c, "label": l, "depth": c.count(".") + 1, "values": dict(zip(cols, vs))}
                                      for c, l, vs in rows]}


FLOW = ["FY 2025||2025-12-31", "FY 2024||2024-12-31", "FY 2023||2023-12-31"]


def br():
    return {
        "DRE": stmt(FLOW, [("3.01", "Receita", [120.0, 100.0, 80.0]), ("3.03", "Resultado Bruto", [48.0, 40.0, 30.0]),
                           ("3.05", "EBIT", [30.0, 20.0, 10.0]), ("3.11", "Lucro", [15.0, 10.0, 5.0]),
                           ("3.99.01.01", "ON", [1.5, 1.0, 0.5])]),
        "BPA": stmt(FLOW, [("1.01.01", "Caixa", [10.0, 8.0, 6.0]), ("1.01.02", "Aplicações", [5.0, 2.0, 1.0])]),
        "BPP": stmt(FLOW, [("2.01.04", "Empréstimos CP", [20.0, 20.0, 20.0]), ("2.02.01", "Empréstimos LP", [30.0, 30.0, 30.0])]),
        "DFC_MI": stmt(FLOW, [("6.01", "Caixa Líquido Atividades Operacionais", [40.0, 30.0, 20.0]),
                              ("6.01.01.02", "Depreciação e amortização", [6.0, 5.0, 4.0]),
                              ("6.02", "Caixa Líquido Atividades de Investimento", [-30.0, -20.0, -10.0]),
                              ("6.02.01", "Aquisição de imobilizado", [-12.0, -10.0, -8.0]),
                              ("6.02.02", "Adições ao intangível", [-3.0, -2.0, -1.0]),
                              ("6.02.03", "Venda de imobilizado", [1.0, 1.0, 1.0])]),
    }


class KeyStats(unittest.TestCase):
    def test_brazil(self):
        res = ratios.key_stats(br(), quarterly=False, us=False, market_cap=200_000.0, scale=1000.0, n=2)
        self.assertEqual(res["columns"], FLOW[:2])  # the extra older year only feeds growth
        rows = {r["code"]: r for r in res["rows"]}
        cur, prev = FLOW[0], FLOW[1]
        self.assertEqual(rows["k01"]["values"], {cur: 200.0})  # market cap in the statement's unit, newest only
        self.assertEqual(rows["k04"]["values"][cur], 200.0 - 15.0 + 50.0)  # EV = mcap - cash + debt
        self.assertAlmostEqual(rows["k06"]["values"][cur], 0.2)
        self.assertAlmostEqual(rows["k06"]["values"][prev], 0.25)  # from the extra year
        self.assertEqual(rows["k09"]["values"][cur], 36.0)  # EBITDA = EBIT + D&A
        self.assertNotIn("k11", rows)  # EBIT only when EBITDA cannot be built
        self.assertEqual(rows["k18"]["values"][cur], -15.0)  # capex: purchases only, not the sale
        self.assertEqual(rows["k19"]["values"][cur], 25.0)
        self.assertEqual(rows["k15"]["decimals"], 2)
        self.assertTrue(rows["k08"]["sub"])
        seps = [r for r in res["rows"] if r.get("sep")]
        self.assertEqual(len(seps), 2)
        self.assertFalse(res["rows"][0].get("sep"))

    def test_us_labels_and_no_da(self):
        cols = ["FY 2025|2024-10-01|2025-09-27", "FY 2024|2023-10-01|2024-09-28"]
        inst = ["FY 2025||2025-09-27", "FY 2024||2024-09-28"]
        s = {
            "DRE": {"columns": cols, "rows": [{"code": "1", "label": "Revenue", "depth": 1, "values": dict(zip(cols, [110.0, 100.0]))},
                                              {"code": "5", "label": "Operating income", "depth": 1, "values": dict(zip(cols, [33.0, 30.0]))}]},
            "BPA": {"columns": inst, "rows": []}, "BPP": {"columns": inst, "rows": []},
            "DFC_MI": {"columns": cols, "rows": [{"code": "1", "label": "Operating cash flow", "depth": 1, "values": dict(zip(cols, [40.0, 35.0]))},
                                                 {"code": "2", "label": "Capex", "depth": 1, "values": dict(zip(cols, [10.0, 9.0]))}]},
        }
        rows = {r["code"]: r for r in ratios.key_stats(s, quarterly=False, us=True, market_cap=None, scale=1e6, n=2)["rows"]}
        self.assertIn("k11", rows)  # no D&A in the US set: EBIT
        self.assertNotIn("k09", rows)
        self.assertNotIn("k01", rows)  # no market cap: no row
        self.assertAlmostEqual(rows["k06"]["values"][cols[0]], 0.1)  # 52/53-week years still pair up
        self.assertEqual(rows["k18"]["values"][cols[0]], -10.0)
        self.assertEqual(rows["k19"]["values"][cols[0]], 30.0)

    def test_ebit_kept_when_ebitda_is_partial(self):
        # CVM quarterly cash flows are year-to-date: 2T/3T have no D&A, so EBITDA cannot replace EBIT on the page.
        s = br()
        s["DFC_MI"] = stmt(FLOW[:1], [("6.01", "Caixa Líquido Atividades Operacionais", [40.0]),
                                       ("6.01.01.02", "Depreciação de direito de uso (arrendamento)", [6.0])])
        rows = {r["code"]: r for r in ratios.key_stats(s, quarterly=False, us=False, market_cap=None, scale=1000.0, n=2)["rows"]}
        self.assertIn("k11", rows)  # EBIT for every column
        self.assertEqual(rows["k09"]["values"][FLOW[0]], 36.0)  # leasing depreciation counts as D&A
        self.assertIsNone(rows["k09"]["values"][FLOW[1]])

    def test_ev_needs_cash(self):
        s = br()
        s["BPA"] = stmt(FLOW, [])
        rows = {r["code"]: r for r in ratios.key_stats(s, quarterly=False, us=False, market_cap=200_000.0, scale=1000.0, n=2)["rows"]}
        self.assertNotIn("k04", rows)  # no cash line: no EV rather than one that counts cash as zero
        self.assertEqual(rows["k01"]["values"], {FLOW[0]: 200.0})


if __name__ == "__main__":
    unittest.main()
