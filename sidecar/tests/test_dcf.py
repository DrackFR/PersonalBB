from _isolation import TMP as _TMP  # noqa: F401

# DCF math (Gordon, mid-year, exit multiple), sensitivity direction, reverse DCF, residual income / DDM, CVM unit
# scaling and field extraction, missing data and saved-case versioning — all offline (no network, toy data).

import json
import unittest
from datetime import date

from personalbb_worker import dcf


def toy_base(financial: bool = False, shares: float | None = 100.0, ebit: bool = True) -> dict:
    """Seven fiscal years growing 6% a year: EBIT 20%, D&A 5%, capex 7%, NWC 10% of revenue, 30% tax."""
    annual, rev = [], 1000.0
    for i, y in enumerate(range(2019, 2026)):
        if i:
            rev *= 1.06
        annual.append({"label": f"FY {y}", "kind": "FY", "doc": "DFP", "end": f"{y}-12-31", "versao": 1,
                       "available_at": f"{y + 1}-03-01", "escala": "MIL", "revenue": rev,
                       "ebit": 0.20 * rev if ebit else None, "da": 0.05 * rev, "capex": 0.07 * rev, "ebt": 0.18 * rev,
                       "tax_exp": 0.18 * rev * 0.30, "ni": 0.12 * rev, "ni_total": 0.12 * rev, "nwc": 0.10 * rev,
                       "net_debt": 300.0, "gross_debt": 400.0, "cash": 100.0, "minorities": 10.0, "nonop": 5.0,
                       "equity": 800.0 * 1.08 ** i, "dividends": 0.06 * rev})
    dcf.derive(annual, None)
    last = annual[-1]
    return {"ticker": "TOY3", "market": "BR", "name": "Toy", "sector": "Bancos" if financial else "Máquinas", "currency": "BRL",
            "financial": financial, "financial_reason": "setor CVM: Bancos" if financial else None,
            "annual": annual, "ltm": None, "shares": {"shares": shares, "source": "toy"} if shares else None,
            "filings": [], "units": dcf.msg("R$", "R$"), "sources": [], "notes": [], "errors": {},
            "balance": {"label": last["label"], "date": last["end"], **{k: last[k] for k in
                        ("net_debt", "minorities", "nonop", "equity", "gross_debt", "cash", "nwc")}},
            "asof": None, "built_at": "2026-01-01T00:00:00+00:00"}


AT_BASE = date(2025, 12, 31)  # valuation date = last fiscal year end -> whole years


class MathTest(unittest.TestCase):
    def test_gordon_closed_form(self):
        self.assertAlmostEqual(dcf.gordon(103.0, 0.10, 0.03), 103 / 0.07)
        self.assertIsNone(dcf.gordon(100.0, 0.05, 0.05))
        # FCFF growing at g from year 1: explicit years + Gordon TV = FCFF_1 / (WACC - g), whatever N is.
        rows = [{"fcff": 100 * 1.03 ** i, "ebitda": 200.0} for i in range(5)]
        v = dcf.fcff_value(rows, 0.10, 0.03, None, dcf.whole_years(5), mid=False)
        self.assertAlmostEqual(v["ev"], 100 / 0.07, places=6)
        self.assertAlmostEqual(v["tv"], 100 * 1.03 ** 5 / 0.07, places=6)
        # Mid-year: every flow half a year earlier, the perpetuity too -> the same value times (1+WACC)^0.5.
        rows = [{"fcff": 100 * 1.03 ** i, "ebitda": 200.0} for i in range(5)]
        v = dcf.fcff_value(rows, 0.10, 0.03, None, dcf.whole_years(5), mid=True)
        self.assertAlmostEqual(v["ev"], 100 / 0.07 * 1.1 ** 0.5, places=6)

    def test_mid_year_factor_and_stub(self):
        rows = [{"fcff": 100.0}]
        self.assertAlmostEqual(dcf.discount(rows, 0.10, dcf.whole_years(1), mid=True), 100 / 1.1 ** 0.5)
        self.assertAlmostEqual(rows[0]["t"], 0.5)
        rows = [{"fcff": 100.0}, {"fcff": 100.0}]
        # A quarter of year 1 still ahead: 25% of its flow at t = 0.125, year 2 at t = 0.75.
        total = dcf.discount(rows, 0.10, dcf.whole_years(2, 0.25), mid=True)
        self.assertAlmostEqual(total, 25 / 1.1 ** 0.125 + 100 / 1.1 ** 0.75)
        rows = [{"fcff": 100.0}]
        self.assertAlmostEqual(dcf.discount(rows, 0.10, dcf.whole_years(1), mid=False), 100 / 1.1)
        # Dates: FY2025 base, valued on 28 Oct 2026 -> 64 of 365 days of 2026 left.
        timing, ends = dcf.date_timing(date(2025, 12, 31), 2, date(2026, 10, 28))
        self.assertEqual(ends, [date(2026, 12, 31), date(2027, 12, 31)])
        self.assertAlmostEqual(timing[0][0], 64 / 365)
        self.assertAlmostEqual(timing[1][1], 64 / 365 + 1)

    def test_exit_multiple_terminal(self):
        rows = [{"fcff": 10.0, "ebitda": 30.0}, {"fcff": 20.0, "ebitda": 40.0}, {"fcff": 30.0, "ebitda": 50.0}]
        v = dcf.fcff_value(rows, 0.10, 0.03, 8.0, dcf.whole_years(3), mid=False, method="exit")
        self.assertAlmostEqual(v["tv"], 400.0)
        self.assertAlmostEqual(v["ev"], 10 / 1.1 + 20 / 1.1 ** 2 + 30 / 1.1 ** 3 + 400 / 1.1 ** 3)
        rows = [{"fcff": 10.0, "ebitda": 30.0}, {"fcff": 20.0, "ebitda": 40.0}, {"fcff": 30.0, "ebitda": 50.0}]
        v = dcf.fcff_value(rows, 0.10, 0.03, 8.0, dcf.whole_years(3), mid=True, method="exit")
        # flows mid-year, the exit price stays at the end of year 3
        self.assertAlmostEqual(v["ev"], 10 / 1.1 ** 0.5 + 20 / 1.1 ** 1.5 + 30 / 1.1 ** 2.5 + 400 / 1.1 ** 3)
        # the exit-implied g reproduces the exit TV through Gordon (with the mid-year half period)
        g = v["exit_implied_g"]
        self.assertAlmostEqual(30 * 1.1 ** 0.5 * (1 + g) / (0.10 - g), 400.0, places=6)
        self.assertAlmostEqual(v["gordon_implied_exit"], 30 * 1.03 / 0.07 * 1.1 ** 0.5 / 50)

    def test_project_one_year_by_hand(self):
        drv = {"growth": [0.10], "margin": [0.20], "da": [0.05], "capex": [0.07], "nwc": [0.10], "tax": [0.34]}
        r = dcf.project(1000.0, 100.0, drv, 1)[0]
        self.assertAlmostEqual(r["revenue"], 1100.0)
        self.assertAlmostEqual(r["nopat"], 220 * 0.66)
        self.assertAlmostEqual(r["dnwc"], 10.0)
        self.assertAlmostEqual(r["fcff"], 145.2 + 55 - 77 - 10)
        self.assertAlmostEqual(r["ebitda"], 275.0)

    def test_resolve_path(self):
        d = [5.0] * 5
        self.assertEqual(dcf.resolve_path(None, 5, d), (d, False))
        self.assertEqual(dcf.resolve_path(8, 5, d)[0], [8.0] * 5)
        self.assertEqual(dcf.resolve_path("10:2", 5, d)[0], [10.0, 8.0, 6.0, 4.0, 2.0])
        self.assertEqual(dcf.resolve_path({"from": 10, "to": 2}, 5, d)[0], [10.0, 8.0, 6.0, 4.0, 2.0])
        self.assertEqual(dcf.resolve_path("8;7;6", 5, d)[0], [8.0, 7.0, 6.0, 5.0, 5.0])
        self.assertEqual(dcf.resolve_path([None, 9], 5, d)[0], [5.0, 9.0, 5.0, 5.0, 5.0])
        self.assertEqual(dcf.resolve_path({"from": 10, "to": 2, "years": [None, None, 1]}, 5, d)[0], [10.0, 8.0, 1.0, 4.0, 2.0])
        self.assertEqual(dcf.resolve_path("8,5", 3, None)[0], [8.5] * 3)  # pt-BR decimal comma
        self.assertEqual(dcf.resolve_path(None, 3, None), (None, False))
        with self.assertRaises(ValueError):
            dcf.resolve_path("abc", 3, d)

    def test_bisect_and_solve(self):
        self.assertAlmostEqual(dcf.bisect(lambda x: x * x - 2, 0, 2), 2 ** 0.5, places=7)
        self.assertIsNone(dcf.bisect(lambda x: x * x + 1, -1, 1))
        self.assertAlmostEqual(dcf.solve(lambda x: (x - 3) * (x + 10), 0, 10), 3.0, places=7)


class FcffModelTest(unittest.TestCase):
    def setUp(self):
        self.base = toy_base()

    def run_eval(self, **a):
        A = dcf.parse_assumptions({"a": json.dumps({"wacc": 12, "g": 4, **a})})
        return dcf.evaluate(self.base, A, None, {"price": 10.0, "source": "toy"}, today=AT_BASE)

    def test_defaults_are_historical_medians(self):
        d = self.run_eval()
        self.assertEqual(d["model"], "fcff")
        self.assertAlmostEqual(d["medians"]["growth"], 6.0)
        self.assertAlmostEqual(d["medians"]["margin"], 20.0)
        self.assertAlmostEqual(d["medians"]["tax"], 30.0)
        self.assertAlmostEqual(d["drivers"]["growth"]["values"][0], 6.0)  # fades from the median …
        self.assertAlmostEqual(d["drivers"]["growth"]["values"][-1], 4.0)  # … to g
        for x in d["drivers"]["capex"]["values"]:
            self.assertAlmostEqual(x, 7.0)
        self.assertEqual(len(d["projection"]), 5)
        self.assertEqual(d["projection"][0]["label"], "2026E")
        v = d["valuation"]
        self.assertAlmostEqual(v["equity"], v["ev"] - 300 - 10 + 5)
        self.assertAlmostEqual(v["per_share"], v["equity"] / 100)
        self.assertAlmostEqual(v["upside"], (v["per_share"] / 10 - 1) * 100)
        self.assertAlmostEqual(v["tv_pct"], v["pv_tv"] / v["ev"] * 100)
        # the base valuation is the same projection discounted by hand (whole years, mid-year, Gordon)
        rows = d["projection"]
        pv = sum(r["fcff"] / 1.12 ** (i + 0.5) for i, r in enumerate(rows))
        tv = rows[-1]["fcff"] * 1.04 / (0.12 - 0.04) / 1.12 ** 4.5
        self.assertAlmostEqual(v["ev"], pv + tv, places=6)
        self.assertEqual(d["history"][-1]["growth"], self.base["annual"][-1]["growth"] * 100)

    def test_sensitivity_moves_the_right_way(self):
        d = self.run_eval(exit=8)
        wg = d["sensitivity"]["wacc_g"]
        for j in range(len(wg["cols"])):
            col = [row[j] for row in wg["values"]]
            self.assertTrue(all(a > b for a, b in zip(col, col[1:])), "higher WACC must lower the value")
        for row in wg["values"]:
            self.assertTrue(all(a < b for a, b in zip(row, row[1:])), "higher g must raise the value")
        wx = d["sensitivity"]["wacc_exit"]
        for row in wx["values"]:
            self.assertTrue(all(a < b for a, b in zip(row, row[1:])), "higher exit multiple must raise the value")
        self.assertAlmostEqual(wg["values"][2][2], d["valuation"]["per_share"])  # centre = base case (Gordon)

    def test_reverse_dcf_recovers_growth_and_margin(self):
        truth = self.run_eval(drivers={"growth": 6.0})
        price = truth["valuation"]["per_share"]
        A = dcf.parse_assumptions({"a": json.dumps({"wacc": 12, "g": 4, "growth": 9.0, "price": price})})
        d = dcf.evaluate(self.base, A, None, {"price": 10.0}, today=AT_BASE)
        self.assertAlmostEqual(d["reverse"]["growth"]["value"], 6.0, places=5)
        truth = self.run_eval(drivers={"margin": 17.5})
        A = dcf.parse_assumptions({"a": json.dumps({"wacc": 12, "g": 4, "price": truth["valuation"]["per_share"]})})
        d = dcf.evaluate(self.base, A, None, None, today=AT_BASE)
        self.assertAlmostEqual(d["reverse"]["margin"]["value"], 17.5, places=5)

    def test_scenarios_are_shifts(self):
        d = self.run_eval()
        s = d["scenarios"]
        self.assertLess(s["bear"]["per_share"], s["base"]["per_share"])
        self.assertLess(s["base"]["per_share"], s["bull"]["per_share"])
        bull = self.run_eval(scenario="bull", shifts={"bull": {"growth": 1, "margin": None}})
        self.assertEqual(bull["shifts"]["bull"], {"growth": 1.0})
        self.assertAlmostEqual(bull["drivers_used"]["growth"][0], d["drivers"]["growth"]["values"][0] + 1)
        self.assertAlmostEqual(bull["drivers_used"]["margin"][0], 20.0)

    def test_ltm_is_the_default_base(self):
        b = toy_base()
        ltm = {**b["annual"][-1], "label": "LTM 3T26", "kind": "LTM", "doc": "ITR", "end": "2026-09-30",
               "revenue": b["annual"][-1]["revenue"] * 1.05}
        b["ltm"] = ltm
        dcf.derive(b["annual"], ltm)
        A = dcf.parse_assumptions({"wacc": "12", "g": "4"})
        d = dcf.evaluate(b, A, None, {"price": 10.0}, today=date(2026, 10, 28))
        self.assertEqual(d["settings"]["base"], "ltm")
        self.assertEqual(d["projection"][0]["label"], "09/27E")
        self.assertAlmostEqual(d["projection"][0]["frac"], 337 / 365)
        self.assertAlmostEqual(d["projection"][0]["revenue"], ltm["revenue"] * (1 + d["drivers"]["growth"]["values"][0] / 100))
        d = dcf.evaluate(b, dcf.parse_assumptions({"wacc": "12", "g": "4", "base": "fy"}), None, {"price": 10.0},
                         today=date(2026, 10, 28))
        self.assertEqual(d["projection"][0]["label"], "2026E")  # fiscal-year base: 2026 is a 64-day stub
        self.assertAlmostEqual(d["projection"][0]["frac"], 64 / 365)

    def test_exit_method_and_flags(self):
        d = self.run_eval(tv="exit", exit=7, mid=False)
        v = d["valuation"]
        rows = d["projection"]
        pv = sum(r["fcff"] / 1.12 ** (i + 1) for i, r in enumerate(rows))
        self.assertAlmostEqual(v["ev"], pv + rows[-1]["ebitda"] * 7 / 1.12 ** 5, places=6)
        self.assertEqual(d["settings"]["tv"], "exit")

    def test_terminal_value_warning(self):
        d = self.run_eval(wacc=6.0, g=5.0)
        self.assertGreater(d["valuation"]["tv_pct"], 75)
        self.assertTrue(any("75%" in w[0] for w in d["warnings"]))

    def test_missing_data_paths(self):
        self.base = toy_base(ebit=False)  # no EBIT in any filing -> no margin default
        d = self.run_eval()
        self.assertIn("margin", d["missing"])
        self.assertIsNone(d["valuation"])
        d = self.run_eval(margin=15)  # the user fills it in
        self.assertIsNotNone(d["valuation"]["per_share"])
        self.base = toy_base(shares=None)
        d = self.run_eval()
        self.assertIn("shares", d["missing"])
        self.assertIsNone(d["valuation"]["per_share"])
        self.assertIsNotNone(d["valuation"]["ev"])
        self.assertEqual(d["reverse"], {})
        b = toy_base()
        for p in b["annual"]:
            p["revenue"] = None
        with self.assertRaises(LookupError):
            dcf.evaluate(b, dcf.parse_assumptions({}), None, None, today=AT_BASE)
        with self.assertRaises(ValueError):
            dcf.evaluate(toy_base(), dcf.parse_assumptions({"years": "12"}), None, None, today=AT_BASE)
        with self.assertRaises(ValueError):
            dcf.parse_assumptions({"tv": "magic"})


class FinancialModelTest(unittest.TestCase):
    def test_rim_and_ddm_agree_in_steady_state(self):
        # BV 100, ROE 20%, payout 50%, Ke 15%, g = ROE x (1 - payout) = 10%: both = 100 + 5/0.05 = 0.5x20/0.05 = 200.
        r = dcf.rim(100.0, [0.20] * 5, [0.50] * 5, 0.15, 0.10)
        self.assertAlmostEqual(r["value"], 200.0, places=6)
        self.assertAlmostEqual(r["sustainable_g"], 0.10)
        self.assertAlmostEqual(dcf.ddm_gordon(100.0, 0.20, 0.50, 0.15, 0.10)["value"], 200.0)

    def test_rim_by_hand(self):
        r = dcf.rim(100.0, [0.18], [0.40], 0.12, 0.04)
        ri1 = 18 - 12
        bv1 = 100 + 18 - 7.2
        tv = (0.18 - 0.12) * bv1 / (0.12 - 0.04)
        self.assertAlmostEqual(r["value"], 100 + ri1 / 1.12 + tv / 1.12)
        self.assertAlmostEqual(r["rows"][0]["bv_end"], bv1)

    def test_toy_bank_picks_residual_income(self):
        base = toy_base(financial=True)
        A = dcf.parse_assumptions({"a": json.dumps({"ke": 14, "g": 5})})
        d = dcf.evaluate(base, A, None, {"price": 12.0}, today=AT_BASE)
        self.assertEqual(d["model"], "rim")
        self.assertIn("Bancos", d["model_reason"][0])
        v = d["valuation"]
        bv0 = base["balance"]["equity"]
        self.assertAlmostEqual(v["bv0"], bv0)
        self.assertAlmostEqual(v["per_share"], v["value"] / 100)
        self.assertIsNotNone(v["ddm_per_share"])
        self.assertIn("ke_g", d["sensitivity"])
        ke_g = d["sensitivity"]["ke_g"]["values"]
        for j in range(5):
            col = [row[j] for row in ke_g if row[j] is not None]
            self.assertTrue(all(a > b for a, b in zip(col, col[1:])))
        # reverse: the price a flat 16% ROE produces implies a flat 16% ROE
        truth = dcf.evaluate(base, dcf.parse_assumptions({"a": json.dumps({"ke": 14, "g": 5, "roe": 16})}), None,
                             {"price": 1.0}, today=AT_BASE)["valuation"]["per_share"]
        d = dcf.evaluate(base, dcf.parse_assumptions({"a": json.dumps({"ke": 14, "g": 5, "price": truth})}), None, None,
                         today=AT_BASE)
        self.assertAlmostEqual(d["reverse"]["roe"]["value"], 16.0, places=5)
        # forcing FCFF on a bank says so
        d = dcf.evaluate(base, dcf.parse_assumptions({"model": "fcff", "wacc": "12", "g": "4"}), None, {"price": 12.0}, today=AT_BASE)
        self.assertEqual(d["model"], "fcff")
        self.assertIn("forçado", d["warnings"][0][0])


class CvmFieldsTest(unittest.TestCase):
    ROWS = [  # one DFP column, values as filed (R$ mil)
        ("DRE", "3.01", "Receita de Venda de Bens e/ou Serviços", 1000.0),
        ("DRE", "3.05", "Resultado Antes do Resultado Financeiro e dos Tributos", 200.0),
        ("DRE", "3.07", "Resultado Antes dos Tributos sobre o Lucro", 180.0),
        ("DRE", "3.08", "Imposto de Renda e Contribuição Social sobre o Lucro", -54.0),
        ("DRE", "3.11", "Lucro/Prejuízo Consolidado do Período", 126.0),
        ("DRE", "3.11.01", "Atribuído a Sócios da Empresa Controladora", 120.0),
        ("DRE", "3.11.02", "Atribuído a Sócios Não Controladores", 6.0),
        ("DRE", "3.99.01.01", "ON", 1.44),
        ("DFC_MI", "6.01.01.02", "Depreciação e amortização", 50.0),
        ("DFC_MI", "6.01.01.02.01", "Depreciação", 40.0),  # sub-account of a matched parent: not counted twice
        ("DFC_MI", "6.01.01.03", "Amortização de direito de uso", 5.0),
        ("DFC_MI", "6.01.01.04", "Juros e amortização de custos de captação", 9.0),
        ("DFC_MI", "6.02.01", "Aquisição de ativo imobilizado", -70.0),
        ("DFC_MI", "6.02.02", "Adições ao intangível", -5.0),
        ("DFC_MI", "6.02.03", "Recebimento pela venda de imobilizado", 8.0),
        ("DFC_MI", "6.03.01", "Dividendos e juros sobre capital próprio pagos", -60.0),
        ("DFC_MI", "6.03.02", "Dividendos pagos a não controladores", -3.0),
        ("DFC_MI", "6.03.03", "Aquisição de ações em tesouraria", -12.0),
        ("DFC_MI", "6.03.04", "Liquidação de ações em tesouraria", 2.0),
        ("BPA", "1.01", "Ativo Circulante", 400.0),
        ("BPA", "1.01.01", "Caixa e Equivalentes de Caixa", 100.0),
        ("BPA", "1.01.02", "Aplicações Financeiras", 50.0),
        ("BPA", "1.02.01.03", "Aplicações Financeiras Avaliadas ao Custo Amortizado", 20.0),
        ("BPP", "2.01", "Passivo Circulante", 300.0),
        ("BPP", "2.01.04", "Empréstimos e Financiamentos", 80.0),
        ("BPP", "2.01.05.02.04", "Passivo de arrendamento", 10.0),
        ("BPP", "2.02.01", "Empréstimos e Financiamentos", 200.0),
        ("BPP", "2.02.02.02.03", "Arrendamentos a pagar", 30.0),
        ("BPP", "2.03", "Patrimônio Líquido Consolidado", 900.0),
        ("BPP", "2.03.09", "Participação dos Acionistas Não Controladores", 40.0),
    ]

    def facts(self, escala: str, k: float, ordem: str = "ÚLTIMO"):
        return [{"statement": st, "ordem": ordem, "dt_ini": "2025-01-01" if st in ("DRE", "DFC_MI") else None, "dt_fim": "2025-12-31",
                 "cd_conta": c, "ds_conta": lab, "value": v * k, "escala": escala, "available_at": "2026-02-20"}
                for st, c, lab, v in self.ROWS]

    def test_unit_scaling(self):
        thousands = dcf.br_fields(dcf.fact_set(self.facts("MIL", 1.0), "ÚLTIMO"))
        units = dcf.br_fields(dcf.fact_set(self.facts("UNIDADE", 1000.0), "ÚLTIMO"))
        for k in ("revenue", "ebit", "da", "capex", "nwc", "net_debt", "equity"):
            self.assertAlmostEqual(thousands[k], units[k], msg=k)
        self.assertAlmostEqual(thousands["revenue"], 1_000_000.0)  # R$ mil -> R$
        s = dcf.fact_set(self.facts("MIL", 1.0), "ÚLTIMO")
        self.assertNotIn("3.99.01.01", s["DRE"])  # EPS is R$/share, never scaled
        # banks report the capital composition in thousands: Itaú 9.776 mi "shares" vs ~10 bi implied by the quote
        self.assertEqual(dcf.share_scale(9_748_073.0, 350e9, 35.9)[0], 1000.0)
        self.assertEqual(dcf.share_scale(4_195_537_378.0, 190e9, 45.3)[0], 1.0)
        self.assertEqual(dcf.share_scale(1000.0, None, 10.0)[0], 1.0)

    def test_fields(self):
        f = dcf.br_fields(dcf.fact_set(self.facts("MIL", 1.0), "ÚLTIMO"))
        self.assertEqual(f["da"], 55_000.0)          # parent 50 (its sub-account skipped) + right-of-use 5; interest excluded
        self.assertEqual(f["capex"], 75_000.0)       # PP&E + intangibles; the sale proceeds are not capex
        self.assertEqual(f["dividends"], 60_000.0)   # minorities' dividends excluded
        self.assertEqual(f["buybacks"], 12_000.0)    # treasury purchases; the sale of treasury shares is not netted
        self.assertEqual(f["tax_exp"], 54_000.0)
        self.assertEqual(f["ni"], 120_000.0)
        self.assertEqual(f["leases"], 40_000.0)
        self.assertEqual(f["gross_debt"], 320_000.0)  # 80 + 200 + leases 40
        self.assertEqual(f["loans"], 280_000.0)       # WACC's D as of a date: loans/debentures only, no leases
        self.assertIsNone(f["fin_exp"])               # no 3.06.02 in this filing: no implied Kd (never a zero)
        self.assertEqual(f["net_debt"], 170_000.0)    # − cash 100 − short-term investments 50
        self.assertEqual(f["nonop"], 20_000.0)
        self.assertEqual(f["minorities"], 40_000.0)
        self.assertEqual(f["equity"], 860_000.0)
        self.assertEqual(f["nwc"], (400 - 100 - 50 - (300 - 80 - 10)) * 1000.0)
        self.assertFalse(f["bank_layout"])

    def test_ltm_and_longest_period(self):
        rows = self.facts("MIL", 1.0)
        # a 3-month column of the same account must lose to the year-to-date one
        rows.append({"statement": "DRE", "ordem": "ÚLTIMO", "dt_ini": "2025-10-01", "dt_fim": "2025-12-31", "cd_conta": "3.01",
                     "ds_conta": "Receita", "value": 260.0, "escala": "MIL", "available_at": None})
        self.assertEqual(dcf.fact_set(rows, "ÚLTIMO")["DRE"]["3.01"][0], 1_000_000.0)
        cur, fy, prior = {"revenue": 800.0, "nwc": 5.0}, {"revenue": 1000.0, "nwc": 1.0}, {"revenue": 700.0}
        ltm = dcf.ltm_combine(cur, fy, prior)
        self.assertEqual(ltm["revenue"], 1100.0)
        self.assertEqual(ltm["nwc"], 5.0)
        self.assertIsNone(ltm["ebit"])


class CasesTest(unittest.TestCase):
    def test_versions_never_overwrite(self):
        a = {"wacc": 12, "drivers": {"growth": {"from": 8, "to": 4}}}
        r1 = dcf.save_case("TOY3", {"name": "Base", "assumptions": a})
        r2 = dcf.save_case("TOY3", {"name": "Base", "assumptions": {**a, "wacc": 13}, "base_version": 1})
        self.assertEqual((r1["version"], r2["version"]), (1, 2))
        with self.assertRaises(ValueError):  # saving on top of version 1 again would hide version 2
            dcf.save_case("TOY3", {"name": "Base", "assumptions": a, "base_version": 1})
        dcf.save_case("TOY3", {"name": "Bull", "assumptions": a})
        lst = dcf.list_cases("toy3")
        self.assertEqual({c["name"]: c["versions"] for c in lst["cases"]}, {"Base": 2, "Bull": 1})
        one = dcf.list_cases("TOY3", {"id": str(r1["id"])})["case"]
        self.assertEqual(one["assumptions"]["wacc"], 12)
        self.assertEqual([v["version"] for v in dcf.list_cases("TOY3", {"name": "Base"})["versions"]], [2, 1])
        with self.assertRaises(ValueError):
            dcf.save_case("TOY3", {"name": "", "assumptions": a})
        with self.assertRaises(ValueError):
            dcf.save_case("TOY3", {"name": "x", "assumptions": {"tv": "nope"}})


if __name__ == "__main__":
    unittest.main()
