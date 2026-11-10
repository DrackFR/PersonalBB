"""SCORE (fscores.py): Piotroski / Altman / Beneish on a small synthetic statement set checked against numbers worked out
by hand, missing accounts (missing, never zero), financials (not applicable), Z vs Z'' choice, fiscal-year alignment,
restatements (latest filing per year), CVM account mapping (share issues from real DFP 2024 labels, D&A lines), the
B3 year window before the DFPs arrive, cache freshness, the US same-filing share test, US market value and the SCREEN
helper."""

from _isolation import TMP as _TMP  # noqa: F401

import copy
import json
import time
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import fscores as F

# Hand-worked company (R$; BR market). FY2022 only needs total assets (t−2 of FY2024).
#            revenue  gp   sga  ebit  ni   cfo  da  ta    ca   cl   tl   equity re   rec  ppe  ltd  eq_issue
#   FY2023    800    240  100   90   50   70  40  1100  400  250  600   500  150  100  360  200   0
#   FY2024   1000    320  120  130   80  110  45  1200  480  260  640   560  200  130  400  180   0
Y22 = {"ta": 1000.0, "ni": 30.0, "revenue": 700.0, "ltd": 210.0}
Y23 = {"revenue": 800.0, "gp": 240.0, "sga": 100.0, "ebit": 90.0, "ni": 50.0, "cfo": 70.0, "da": 40.0, "ta": 1100.0,
       "ca": 400.0, "cl": 250.0, "tl": 600.0, "equity": 500.0, "re": 150.0, "rec": 100.0, "ppe": 360.0, "ltd": 200.0,
       "eq_issue": 0.0}
Y24 = {"revenue": 1000.0, "gp": 320.0, "sga": 120.0, "ebit": 130.0, "ni": 80.0, "cfo": 110.0, "da": 45.0, "ta": 1200.0,
       "ca": 480.0, "cl": 260.0, "tl": 640.0, "equity": 560.0, "re": 200.0, "rec": 130.0, "ppe": 400.0, "ltd": 180.0,
       "eq_issue": 0.0}


def period(end: str, values: dict) -> dict:
    vals = {k: None for k in F.FIELDS}
    vals.update(values)
    if "ni" in values and "ni_parent" not in values:  # no minority interests unless a test says otherwise
        vals["ni_parent"] = values["ni"]
    return {"end": end, "label": F.fy_label(end), "fy": int(end[:4]), "values": vals, "src": {k: f"acct {k}" for k in values},
            "origin": {}, "filing": {"doc": "DFP"}, "restated": [], "layout": {"bank": False}}


def three(y22=Y22, y23=Y23, y24=Y24) -> list[dict]:
    return [period("2022-12-31", y22), period("2023-12-31", y23), period("2024-12-31", y24)]


NONFIN = F.classify_br("Máquinas, Equipamentos, Veículos e Peças", False)
BANK = F.classify_br("Bancos", False)


def latest(periods, sector=NONFIN, variant="ems", market="BR"):
    return F.score_years(periods, market, sector, variant, 1)[0]


def get_test(res, key):
    return next(t for t in res["piotroski"]["tests"] if t["key"] == key)


class PiotroskiHandTest(unittest.TestCase):
    def test_all_nine_pass(self):
        y = latest(three())
        p = y["piotroski"]
        self.assertEqual((p["score"], p["max"], p["status"]), (9, 9, "ok"))
        tv = {t["key"]: t["value"] for t in p["tests"]}
        self.assertAlmostEqual(tv["f1_roa"], 80 / 1100, places=9)               # ROA = NI_t / TA_{t-1} = 0.072727
        self.assertAlmostEqual(tv["f2_cfo"], 110 / 1100, places=9)              # 0.10
        self.assertAlmostEqual(tv["f3_droa"], 80 / 1100 - 50 / 1000, places=9)  # 0.072727 − 0.05 = 0.022727
        self.assertAlmostEqual(tv["f4_accrual"], (80 - 110) / 1100, places=9)  # accruals −0.027273 (CFO > NI)
        # leverage: 180 / avg(1200, 1100) = 0.156522 vs 200 / avg(1100, 1000) = 0.190476 → fell by 0.033954
        self.assertAlmostEqual(tv["f5_lever"], 180 / 1150 - 200 / 1050, places=9)
        self.assertAlmostEqual(tv["f6_liquid"], 480 / 260 - 400 / 250, places=9)  # 1.846154 − 1.6
        self.assertEqual(tv["f7_eqoffer"], 0.0)
        self.assertAlmostEqual(tv["f8_margin"], 0.32 - 0.30, places=9)
        self.assertAlmostEqual(tv["f9_turn"], 1000 / 1100 - 800 / 1000, places=9)  # 0.909091 − 0.8 (beginning-of-year TA)
        f3 = get_test(y, "f3_droa")
        self.assertEqual({(i["field"], i["role"]) for i in f3["inputs"]}, {("ni_parent", "t"), ("ta", "t-1"), ("ni_parent", "t-1"), ("ta", "t-2")})

    def test_failures_count_as_failures(self):
        y24 = dict(Y24, eq_issue=50.0, gp=250.0)  # issued shares; margin 0.25 < 0.30
        p = latest(three(y24=y24))["piotroski"]
        self.assertEqual((p["score"], p["max"]), (7, 9))
        self.assertFalse(get_test({"piotroski": p}, "f7_eqoffer")["pass"])
        self.assertFalse(get_test({"piotroski": p}, "f8_margin")["pass"])

    def test_missing_account_is_missing_not_zero(self):
        y24 = dict(Y24)
        del y24["cfo"]
        p = latest(three(y24=y24))["piotroski"]
        # F2 and F4 need CFO: 7 of 9 tests computable, all 7 pass → 7/7 with 2 missing (never 7/9)
        self.assertEqual((p["score"], p["max"], p["status"]), (7, 7, "partial"))
        self.assertEqual(sorted(p["missing_tests"]), ["f2_cfo", "f4_accrual"])
        f2 = get_test({"piotroski": p}, "f2_cfo")
        self.assertEqual(f2["status"], "missing")
        self.assertIsNone(f2["value"])
        self.assertIsNone(f2["pass"])
        self.assertEqual(f2["missing"], [{"field": "cfo", "period": "FY 2024", "role": "t"}])

    def test_no_prior_year_statement(self):
        p = latest([period("2024-12-31", Y24)])["piotroski"]
        # only F1, F2, F4 (current-year sign tests) and F7 can be computed without a prior year
        self.assertEqual(p["max"], 4)
        self.assertEqual(p["score"], 4)
        miss = get_test({"piotroski": p}, "f6_liquid")["missing"]
        self.assertTrue(all(m.get("no_statement") for m in miss))
        self.assertEqual({m["period"] for m in miss}, {"FY 2023"})

    def test_debt_free_both_years_passes_leverage(self):
        p = latest(three(y22=dict(Y22, ltd=0.0), y23=dict(Y23, ltd=0.0), y24=dict(Y24, ltd=0.0)))["piotroski"]
        f5 = get_test({"piotroski": p}, "f5_lever")
        self.assertTrue(f5["pass"])
        self.assertEqual(f5["value"], 0.0)

    def test_zero_denominator_is_undefined(self):
        p = latest(three(y23=dict(Y23, cl=0.0)))["piotroski"]
        f6 = get_test({"piotroski": p}, "f6_liquid")
        self.assertEqual(f6["status"], "undefined")
        self.assertIsNone(f6["pass"])
        self.assertEqual(p["max"], 8)


class AltmanHandTest(unittest.TestCase):
    def test_ems(self):
        a = latest(three())["altman"]
        # X1 = (480−260)/1200 = 0.183333 · X2 = 200/1200 = 0.166667 · X3 = 130/1200 = 0.108333 · X4 = 560/640 = 0.875
        # Z'' = 6.56·0.183333 + 3.26·0.166667 + 6.72·0.108333 + 1.05·0.875 = 1.202667 + 0.543333 + 0.728 + 0.91875
        #     = 3.39275; EMS = 3.25 + 3.39275 = 6.64275 → safe (> 5.85)
        self.assertAlmostEqual(a["z"], 6.64275, places=6)
        self.assertEqual(a["zone"], "safe")
        self.assertEqual([c["key"] for c in a["components"]], ["x1", "x2", "x3", "x4"])
        self.assertAlmostEqual(sum(c["contrib"] for c in a["components"]), 3.39275, places=6)

    def test_original_z_with_market_value(self):
        y24 = dict(Y24, mve=900.0)
        a = latest(three(y24=y24), variant="z")["altman"]
        # X4 = 900/640 = 1.40625 · X5 = 1000/1200 = 0.833333
        # Z = 1.2·0.183333 + 1.4·0.166667 + 3.3·0.108333 + 0.6·1.40625 + 0.999·0.833333
        #   = 0.22 + 0.233333 + 0.3575 + 0.84375 + 0.8325 = 2.487083 → grey (1.81–2.99)
        self.assertAlmostEqual(a["z"], 2.487083333, places=6)
        self.assertEqual(a["zone"], "grey")

    def test_missing_term_gives_no_total_but_shows_components(self):
        y24 = dict(Y24)
        del y24["re"]
        a = latest(three(y24=y24))["altman"]
        self.assertIsNone(a["z"])
        self.assertIsNone(a["zone"])
        self.assertEqual(a["status"], "missing")
        self.assertEqual(a["missing_components"], ["x2"])
        by = {c["key"]: c for c in a["components"]}
        self.assertIsNone(by["x2"]["value"])
        self.assertIsNone(by["x2"]["contrib"])
        self.assertAlmostEqual(by["x1"]["value"], 220 / 1200, places=9)  # the others still shown
        # original Z without a market value: X4 missing, no total
        a = latest(three(), variant="z")["altman"]
        self.assertIsNone(a["z"])
        self.assertEqual(a["missing_components"], ["x4"])

    def test_zones(self):
        self.assertEqual(F.zone(3.0, "z"), "safe")
        self.assertEqual(F.zone(2.99, "z"), "grey")
        self.assertEqual(F.zone(1.81, "z"), "grey")
        self.assertEqual(F.zone(1.80, "z"), "distress")
        self.assertEqual(F.zone(2.61, "zpp"), "safe")
        self.assertEqual(F.zone(4.34, "ems"), "distress")
        self.assertEqual(F.zone(1.0, "zp"), "distress")


class BeneishHandTest(unittest.TestCase):
    def test_eight_variables(self):
        b = latest(three())["beneish"]
        idx = {c["key"]: c["value"] for c in b["components"]}
        self.assertAlmostEqual(idx["dsri"], (130 / 1000) / (100 / 800), places=9)  # 0.13 / 0.125 = 1.04
        self.assertAlmostEqual(idx["gmi"], 0.30 / 0.32, places=9)                  # 0.9375
        self.assertAlmostEqual(idx["aqi"], (1 - 880 / 1200) / (1 - 760 / 1100), places=9)  # 0.266667/0.309091 = 0.862745
        self.assertAlmostEqual(idx["sgi"], 1.25, places=9)
        self.assertAlmostEqual(idx["depi"], (40 / 400) / (45 / 445), places=9)     # 0.1 / 0.101124 = 0.988889
        self.assertAlmostEqual(idx["sgai"], 0.12 / 0.125, places=9)                # 0.96
        self.assertAlmostEqual(idx["tata"], -30 / 1200, places=9)                  # −0.025
        self.assertAlmostEqual(idx["lvgi"], (440 / 1200) / (450 / 1100), places=9)  # 0.896296
        # M = −4.84 + 0.9568 + 0.495 + 0.348549 + 1.115 + 0.113722 − 0.16512 − 0.116975 − 0.293089 = −2.386113
        self.assertAlmostEqual(b["m"], -2.386113, places=5)
        self.assertFalse(b["flag"])
        self.assertEqual(b["status"], "ok")

    def test_missing_index_is_not_neutral(self):
        y23 = dict(Y23)
        del y23["rec"]
        b = latest(three(y23=y23))["beneish"]
        self.assertIsNone(b["m"])
        self.assertEqual(b["missing_components"], ["dsri"])
        dsri = b["components"][0]
        self.assertIsNone(dsri["value"])  # never the neutral 1.0
        self.assertEqual(dsri["missing"], [{"field": "rec", "period": "FY 2023", "role": "t-1"}])
        self.assertEqual(sum(1 for c in b["components"] if c["status"] == "ok"), 7)

    def test_flag(self):
        y24 = dict(Y24, rec=300.0, ni=200.0, cfo=-50.0)  # receivables and accruals blow up
        b = latest(three(y24=y24))["beneish"]
        self.assertGreater(b["m"], F.BENEISH_CUTOFF)
        self.assertTrue(b["flag"])


class SectorTest(unittest.TestCase):
    def test_bank_not_applicable(self):
        y = latest(three(), sector=BANK)
        self.assertEqual(y["altman"]["status"], "not_applicable")
        self.assertIsNone(y["altman"]["z"])
        self.assertEqual(y["beneish"]["status"], "not_applicable")
        p = y["piotroski"]
        self.assertEqual(p["status"], "not_applicable")
        self.assertIsNone(p["score"])
        st = {t["key"]: t["status"] for t in p["tests"]}
        self.assertEqual({k for k, s in st.items() if s == "ok"}, {"f1_roa", "f3_droa", "f7_eqoffer"})
        self.assertEqual(sum(1 for s in st.values() if s == "not_applicable"), 6)
        self.assertEqual(p["info_score"], 3)

    def test_classification(self):
        self.assertTrue(F.classify_br("Emp. Adm. Part. - Bancos", False)["financial"])
        self.assertTrue(F.classify_br("Seguradoras e Corretoras", False)["financial"])
        self.assertTrue(F.classify_br("Comércio (Atacado e Varejo)", True)["financial"])  # bank-like statements
        self.assertEqual(F.classify_br("Energia Elétrica", False)["kind"], "utility")
        self.assertEqual(F.classify_br("Construção Civil, Mat. Constr. e Decoração", False)["kind"], "real_estate")
        self.assertTrue(F.classify_br("Máquinas, Equipamentos, Veículos e Peças", False)["manufacturer"])
        self.assertTrue(F.classify_br("Emp. Adm. Part. - Máqs., Equip., Veíc. e Peças", False)["manufacturer"])
        self.assertEqual(F.classify_br(None, False)["kind"], "other")
        self.assertTrue(F.classify_us("6022", "State commercial banks")["financial"])
        self.assertTrue(F.classify_us(6798, "REIT")["kind"] == "real_estate")
        self.assertTrue(F.classify_us("3711", "Motor vehicles")["manufacturer"])
        self.assertEqual(F.classify_us("4911", "Electric services")["kind"], "utility")
        self.assertEqual(F.classify_us(None, None)["kind"], "other")

    def test_variant_choice(self):
        self.assertEqual(F.choose_variant("BR", NONFIN)["id"], "ems")  # B3 manufacturer → Z''-EMS
        self.assertEqual(F.choose_variant("BR", F.classify_br("Telecomunicações", False))["id"], "ems")
        self.assertEqual(F.choose_variant("US", F.classify_us("3711", "x"))["id"], "z")   # US manufacturer → Z
        self.assertEqual(F.choose_variant("US", F.classify_us("7372", "x"))["id"], "zpp")  # US software → Z''
        forced = F.choose_variant("BR", NONFIN, "z")
        self.assertEqual((forced["id"], forced["forced"], forced["auto"]), ("z", True, "ems"))
        with self.assertRaises(ValueError):
            F.choose_variant("BR", NONFIN, "zzz")


class AlignmentTest(unittest.TestCase):
    def test_gap_year_leaves_yoy_missing(self):
        ps = [period("2021-12-31", Y22), period("2023-12-31", Y23), period("2024-12-31", Y24)]
        res = F.score_years(ps, "BR", NONFIN, "ems", 3)
        self.assertEqual([y["fy"] for y in res], [2024, 2023, 2021])
        y23 = res[1]
        self.assertIsNone(y23["prior_end"])  # 2021 is not the year before 2023
        self.assertIsNone(y23["beneish"]["m"])
        self.assertTrue(all(m.get("no_statement") for c in y23["beneish"]["components"] for m in c["missing"]
                            if m["role"] == "t-1"))
        # 2024: prior 2023 exists, but t−2 (2022) does not → ΔROA, ΔLEVER, ΔTURN missing
        p = res[0]["piotroski"]
        self.assertEqual(sorted(p["missing_tests"]), ["f3_droa", "f5_lever", "f9_turn"])

    def test_52_53_week_years_and_order(self):
        ps = [period("2024-02-03", Y24), period("2022-01-29", Y22), period("2023-01-28", Y23)]  # unordered, 52/53 weeks
        y = F.score_years(ps, "US", F.classify_us("5311", "Retail"), "zpp", 1)[0]
        self.assertEqual((y["end"], y["prior_end"]), ("2024-02-03", "2023-01-28"))
        self.assertEqual(get_test(y, "f3_droa")["status"], "ok")


# ----------------------------------------------------------------- CVM rows

def rows(stmt: str, ordem: str, end: str, accts: list[tuple], escala: str = "UNIDADE") -> list[dict]:
    start = f"{end[:4]}-01-01" if stmt in ("DRE", "DFC_MI") else None
    return [{"statement": stmt, "ordem": ordem, "dt_ini": start, "dt_fim": end, "cd_conta": c, "ds_conta": d, "value": v,
             "escala": escala} for c, d, v in accts]


def cvm_year(ordem: str, end: str, y: dict, escala: str = "UNIDADE", issue: float | None = None) -> list[dict]:
    k = 1000.0 if escala == "MIL" else 1.0
    s = lambda key: y[key] / k  # noqa: E731 — values stored in the filing's scale
    dre = [("3.01", "Receita de Venda de Bens e/ou Serviços", s("revenue")),
           ("3.02", "Custo dos Bens e/ou Serviços Vendidos", -(y["revenue"] - y["gp"]) / k),
           ("3.03", "Resultado Bruto", s("gp")),
           ("3.04", "Despesas/Receitas Operacionais", -y["sga"] / k),
           ("3.04.01", "Despesas com Vendas", -y["sga"] * 0.4 / k),
           ("3.04.02", "Despesas Gerais e Administrativas", -y["sga"] * 0.6 / k),
           ("3.05", "Resultado Antes do Resultado Financeiro e dos Tributos", s("ebit")),
           ("3.09", "Resultado Líquido das Operações Continuadas", s("ni")),
           ("3.11", "Lucro/Prejuízo Consolidado do Período", s("ni"))]
    bpa = [("1", "Ativo Total", s("ta")), ("1.01", "Ativo Circulante", s("ca")), ("1.01.03", "Contas a Receber", s("rec")),
           ("1.02", "Ativo Não Circulante", (y["ta"] - y["ca"]) / k), ("1.02.03", "Imobilizado", s("ppe"))]
    ncl = y["tl"] - y["cl"]
    bpp = [("2", "Passivo Total", s("ta")), ("2.01", "Passivo Circulante", s("cl")),
           ("2.02", "Passivo Não Circulante", ncl / k), ("2.02.01", "Empréstimos e Financiamentos", s("ltd")),
           ("2.03", "Patrimônio Líquido Consolidado", s("equity")), ("2.03.01", "Capital Social Realizado", (y["equity"] - y["re"]) / k),
           ("2.03.04", "Reservas de Lucros", (y["re"] - 10) / k), ("2.03.05", "Lucros/Prejuízos Acumulados", 10 / k),
           ("2.03.07", "Ajustes Acumulados de Conversão", 999 / k)]
    dfc = [("6.01", "Caixa Líquido Atividades Operacionais", s("cfo")),
           ("6.01.01", "Caixa Gerado nas Operações", (y["cfo"] + 5) / k),
           ("6.01.01.01", "Lucro líquido do exercício", s("ni")),
           ("6.01.01.02", "Depreciação e amortização", s("da")),
           ("6.01.01.03", "Juros e variações sobre empréstimos", 7 / k),
           ("6.03", "Caixa Líquido Atividades de Financiamento", -20 / k),
           ("6.03.01", "Captação de empréstimos", 30 / k),
           ("6.03.02", "Aumento de capital de acionistas não controladores", 4 / k)]
    if issue is not None:
        dfc.append(("6.03.03", "Aumento de Capital", issue / k))
    return (rows("DRE", ordem, end, dre, escala) + rows("BPA", ordem, end, bpa, escala) + rows("BPP", ordem, end, bpp, escala)
            + rows("DFC_MI", ordem, end, dfc, escala))


class CvmMappingTest(unittest.TestCase):
    def test_fields_from_rows(self):
        vals, src, layout = F.br_fields(F.stmt_map(cvm_year("ÚLTIMO", "2024-12-31", Y24, escala="MIL")))
        for k in ("revenue", "gp", "ebit", "ni", "cfo", "ta", "ca", "cl", "tl", "equity", "re", "rec", "ppe", "ltd", "da"):
            self.assertAlmostEqual(vals[k], Y24[k], places=6, msg=k)  # MIL × 1000 back to R$
        self.assertAlmostEqual(vals["sga"], 120.0, places=6)  # |vendas| + |G&A|
        self.assertEqual(vals["eq_issue"], 0.0)  # financing section present, only NCI capital → no issuance line
        self.assertIn("nenhuma linha", src["eq_issue"])
        self.assertFalse(layout["bank"])
        self.assertTrue(src["re"].startswith("2.03.04"))  # reserves + accumulated, not the conversion adjustment
        vals, src, _ = F.br_fields(F.stmt_map(cvm_year("ÚLTIMO", "2024-12-31", Y24, issue=75.0)))
        self.assertEqual(vals["eq_issue"], 75.0)

    def test_missing_account_stays_none(self):
        rs = [r for r in cvm_year("ÚLTIMO", "2024-12-31", Y24) if r["cd_conta"] != "1.01.03"]
        vals, _, _ = F.br_fields(F.stmt_map(rs))
        self.assertIsNone(vals["rec"])
        rs = [r for r in cvm_year("ÚLTIMO", "2024-12-31", Y24) if r["statement"] != "DFC_MI"]
        vals, _, _ = F.br_fields(F.stmt_map(rs))
        self.assertIsNone(vals["cfo"])
        self.assertIsNone(vals["eq_issue"])  # no financing section at all → unknown, not "no issuance"
        self.assertIsNone(vals["da"])

    def test_bank_layout(self):
        rs = rows("DRE", "ÚLTIMO", "2024-12-31", [("3.01", "Receitas da Intermediação Financeira", 500.0)]) + \
             rows("BPA", "ÚLTIMO", "2024-12-31", [("1", "Ativo Total", 9000.0), ("1.01", "Caixa e Equivalentes de Caixa", 100.0)])
        _, _, layout = F.br_fields(F.stmt_map(rs))
        self.assertTrue(layout["bank"])

    def test_restatement_uses_latest_filing(self):
        y23_restated = dict(Y23, revenue=820.0, gp=246.0)
        f23 = {"dt_refer": "2023-12-31", "versao": 2, "available_at": "2024-03-20",
               "rows": cvm_year("ÚLTIMO", "2023-12-31", Y23) + cvm_year("PENÚLTIMO", "2022-12-31", dict(Y23, **Y22))}
        pen = [r for r in cvm_year("PENÚLTIMO", "2023-12-31", y23_restated) if r["statement"] != "DFC_MI"]  # no comparative DFC
        f24 = {"dt_refer": "2024-12-31", "versao": 1, "available_at": "2025-03-18",
               "rows": cvm_year("ÚLTIMO", "2024-12-31", Y24) + pen}
        ps = F.br_periods([f23, f24])
        self.assertEqual([p["end"] for p in ps], ["2022-12-31", "2023-12-31", "2024-12-31"])
        p23 = ps[1]
        self.assertEqual(p23["values"]["revenue"], 820.0)  # restated figure from DFP 2024's comparative column
        self.assertTrue(p23["filing"]["comparative"])
        self.assertEqual(p23["filing"]["dt_refer"], "2024-12-31")
        self.assertIn("revenue", p23["restated"])
        self.assertEqual(p23["values"]["cfo"], 70.0)  # absent from the comparative: falls back to its own DFP
        self.assertEqual(p23["origin"]["cfo"], "DFP 2023 v2")
        self.assertEqual(p23["own_filing"], {"versao": 2, "available_at": "2024-03-20"})
        y = F.score_years(ps, "BR", NONFIN, "ems", 1)[0]
        # GMI uses the restated 2023 margin: 246/820 = 0.30 → same as before; SGI = 1000/820
        sgi = next(c for c in y["beneish"]["components"] if c["key"] == "sgi")
        self.assertAlmostEqual(sgi["value"], 1000 / 820, places=9)


class ScreenHelperTest(unittest.TestCase):
    def test_same_numbers_as_score(self):
        cur = cvm_year("ÚLTIMO", "2024-12-31", Y24, escala="MIL")
        prev = cvm_year("PENÚLTIMO", "2023-12-31", Y23, escala="MIL")
        prev2 = cvm_year("PENÚLTIMO", "2022-12-31", dict(Y23, **Y22), escala="MIL")
        m = F.screen_metrics(cur, prev, prev2, "Máquinas, Equipamentos, Veículos e Peças")
        self.assertEqual((m["piotroski"], m["piotroski_max"]), (9, 9))
        self.assertAlmostEqual(m["altman_z"], 6.64275, places=5)
        self.assertAlmostEqual(m["beneish_m"], -2.386113, places=5)
        self.assertEqual(m["beneish_flag"], 0.0)
        m = F.screen_metrics(cur, prev, None, None)  # no t−2: ΔROA, ΔLEVER, ΔTURN missing → 6/6
        self.assertEqual((m["piotroski"], m["piotroski_max"], m["fscore_status"]), (6, 6, "partial"))
        self.assertEqual(F.screen_metrics(cur, prev, None, "Bancos")["fscore_status"], "not_applicable")
        self.assertIsNone(F.screen_metrics([], None)["piotroski"])

    def test_dfp_rows_from_zip(self):
        import os
        import tempfile
        import zipfile
        head = "CNPJ_CIA;DT_REFER;VERSAO;DENOM_CIA;CD_CVM;GRUPO_DFP;MOEDA;ESCALA_MOEDA;ORDEM_EXERC;DT_INI_EXERC;DT_FIM_EXERC;CD_CONTA;DS_CONTA;VL_CONTA;ST_CONTA_FIXA"
        line = lambda v, ordem, end, code, label, val: f"x;2024-12-31;{v};ACME;001234;g;REAL;MIL;{ordem};;{end};{code};{label};{val};S"  # noqa: E731
        bpa = [head, line(1, "ÚLTIMO", "2024-12-31", "1", "Ativo Total", "999"),           # version 1: superseded
               line(2, "ÚLTIMO", "2024-12-31", "1", "Ativo Total", "1.2"),
               line(2, "PENÚLTIMO", "2023-12-31", "1", "Ativo Total", "1.1")]
        path = os.path.join(_TMP, "dfp_cia_aberta_2024.zip")
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("dfp_cia_aberta_BPA_con_2024.csv", "\n".join(bpa).encode("latin-1"))
        got = F.dfp_rows(path, 2024)
        self.assertEqual(list(got), ["1234"])
        cur = got["1234"]["ÚLTIMO"]
        self.assertEqual([(r["cd_conta"], r["value"], r["escala"]) for r in cur], [("1", 1.2, "MIL")])
        self.assertEqual(got["1234"]["PENÚLTIMO"][0]["dt_fim"], "2023-12-31")
        vals, _, _ = F.br_fields(F.stmt_map(cur))
        self.assertAlmostEqual(vals["ta"], 1200.0)


class UsTest(unittest.TestCase):
    def fact(self, val, end, filed, accn, start=None, form="10-K", fy=None, fp="FY"):
        return {"val": val, "end": end, "start": start, "filed": filed, "accn": accn, "form": form, "fy": fy, "fp": fp}

    def test_us_periods_and_same_filing_shares(self):
        from personalbb_worker.sources import edgar
        f = self.fact
        flow = lambda v23, v24: {"units": {"USD": [  # noqa: E731
            f(v23, "2023-12-31", "2024-02-10", "A23", "2023-01-01", fy=2023), f(v24, "2024-12-31", "2025-02-10", "A24", "2024-01-01", fy=2024),
            f(v23, "2023-12-31", "2025-02-10", "A24", "2023-01-01", fy=2024)]}}
        inst = lambda v23, v24: {"units": {"USD": [  # noqa: E731
            f(v23, "2023-12-31", "2024-02-10", "A23", fy=2023), f(v24, "2024-12-31", "2025-02-10", "A24", fy=2024)]}}
        gaap = {
            "Revenues": flow(800, 1000), "CostOfRevenue": flow(560, 680), "OperatingIncomeLoss": flow(90, 130),
            "NetIncomeLoss": flow(50, 80), "NetCashProvidedByUsedInOperatingActivities": flow(70, 110),
            "Assets": inst(1100, 1200), "AssetsCurrent": inst(400, 480), "LiabilitiesCurrent": inst(250, 260),
            "LiabilitiesAndStockholdersEquity": inst(1100, 1200),
            "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest": inst(500, 560),
            # 2-for-1 split in 2024: the FY2023 10-K says 49 (pre-split); the FY2024 10-K restates 2023 to 98
            "WeightedAverageNumberOfSharesOutstandingBasic": {"units": {"shares": [
                f(49, "2023-12-31", "2024-02-10", "A23", "2023-01-01", fy=2023),
                f(98, "2023-12-31", "2025-02-10", "A24", "2023-01-01", fy=2024),
                f(100, "2024-12-31", "2025-02-10", "A24", "2024-01-01", fy=2024)]}},
        }
        ps = F.us_periods(gaap, edgar.fiscal_index(gaap))
        self.assertEqual([p["label"] for p in ps], ["FY 2023", "FY 2024"])
        p24 = ps[1]
        self.assertEqual(p24["values"]["gp"], 320)  # Revenues − CostOfRevenue (no GrossProfit tag)
        self.assertEqual(p24["values"]["tl"], 640)  # L&E − equity incl. NCI
        self.assertIsNone(p24["values"]["ltd"])  # no debt tag reported → missing, not 0
        self.assertIsNone(p24["values"]["re"])
        self.assertEqual((p24["values"]["shares"], p24["values"]["shares_prior"]), (100.0, 98.0))  # same filing A24
        y = F.score_years(ps, "US", F.classify_us("7372", "x"), "zpp", 1)[0]
        f7 = get_test(y, "f7_eqoffer")
        self.assertFalse(f7["pass"])  # 100 > 98 (with the 49 pre-split figure it would wrongly read as +104%)
        self.assertAlmostEqual(f7["value"], 2 / 98, places=9)
        self.assertEqual(get_test(y, "f5_lever")["status"], "missing")
        self.assertEqual(y["altman"]["missing_components"], ["x2"])


class SummaryTest(unittest.TestCase):
    def test_summary_shape(self):
        res = F.score_years(three(), "BR", NONFIN, "ems", 1)
        d = {"ticker": "TEST3", "years": res, "sector": NONFIN, "variant": {"id": "ems", "name": "Z''-EMS (1995)"},
             "source": F.SRC_BR, "as_of": "2025-03-01"}
        s = F._summary_of(d)
        self.assertEqual((s["piotroski"], s["piotroski_max"], s["altman_variant"], s["altman_zone"], s["status"]),
                         (9, 9, "ems", "safe", "ok"))
        self.assertAlmostEqual(s["beneish_m"], -2.386113, places=5)
        self.assertEqual(s["fiscal_year"], 2024)
        bank = copy.deepcopy(d)
        bank.update(years=F.score_years(three(), "BR", BANK, "ems", 1), sector=BANK)
        s = F._summary_of(bank)
        self.assertEqual((s["status"], s["piotroski"], s["altman_z"], s["beneish_m"]), ("not_applicable", None, None, None))

    def test_parse(self):
        self.assertEqual(F._parse({}), ("auto", 10, False))
        self.assertEqual(F._parse({"variant": "Z", "years": "5", "refresh": "1"}), ("z", 5, True))
        for bad in ({"variant": "x"}, {"years": "0"}, {"years": "11"}, {"years": "a"}):
            with self.assertRaises(ValueError):
                F._parse(bad)


# ----------------------------------------------------------------- review fixes

def dfc_map(lines: list[tuple]) -> dict:
    """A 6.03 financing section {code: (value, label)}: total = sum of the lines."""
    st = {"6.03": (sum(v for _, _, v in lines), "Caixa Líquido Atividades de Financiamento")}
    st.update({c: (v, label) for c, label, v in lines})
    return st


class EquityIssueTest(unittest.TestCase):
    """Labels taken from DFP 2024 (positive 6.03 lines). The old rule dropped every line holding 'custo', 'gasto' or
    'controlad' and then wrote 0.0 — a real share issue read as 'no issuance'."""

    def test_real_issue_labels_are_issues(self):
        for label in ("Aumento de capital, líquido dos custos de transação", "Emissão de ações, líquida dos custos de emissão",
                      "Recursos de oferta pública de ações (IPO), líquido de gastos",
                      "Aumento de capital pelos acionistas controladores", "Aumento de capital pelo acionista controlador",
                      "Aporte de capital, líquido dos gastos com emissão de ações", "Aumento de capital (líquido de custo de captação)",
                      "Exercício de opções de compra de ações", "Valor recebido pelo exercício de opções de ações",
                      "Exercício de plano de opção - Stock Option", "Alienação de ações em tesouraria - plano de opções",
                      "Venda de ações em tesouraria pelo exercício de opção de compra", "Adiantamento para futuro aumento de capital - AFAC",
                      "AFAC", "Capital Integralizado no Período", "Aumento de reserva de capital", "Ingresso de novos acionistas controladores"):
            v, where = F._equity_issue(dfc_map([("6.03.01", "Captação de empréstimos", 500.0), ("6.03.02", label, 120.0)]))
            self.assertEqual(v, 120.0, label)
            self.assertIn("6.03.02", where)

    def test_not_issues(self):
        for label in ("Aumento de capital de acionistas não controladores", "Aumento de capital em controladas pelos não controladores",
                      "Recebimento na oferta de ações de controlada", "Recompra de ações", "Compra de ações em tesouraria",
                      "Aquisição de ações em tesouraria", "Custos de emissão de ações", "(-) Gastos com emissão de ações",
                      "Contribuição de capital por minoritários", "Captação de debêntures", "Aportes de sócios participantes em SCPs"):
            v, where = F._equity_issue(dfc_map([("6.03.01", "Captação de empréstimos", 500.0), ("6.03.02", label, 120.0)]))
            self.assertEqual(v, 0.0, label)  # every positive line known not to be equity: a reported "no issuance"
            self.assertIn("classificadas", where)

    def test_outflows_and_net_issue(self):
        # issue 300, its cost −12 (an outflow, never an issue), a buyback −50: issued = 300
        v, _ = F._equity_issue(dfc_map([("6.03.01", "Aumento de capital", 300.0), ("6.03.02", "Gastos com emissão de ações", -12.0),
                                        ("6.03.03", "Recompra de ações", -50.0)]))
        self.assertEqual(v, 300.0)

    def test_unknown_is_missing_not_zero(self):
        v, where = F._equity_issue(dfc_map([("6.03.01", "Captação de empréstimos", 500.0), ("6.03.02", "Outros recebimentos", 7.0)]))
        self.assertIsNone(v)  # an unclassifiable inflow could hide an issue
        self.assertIn("Outros recebimentos", where)
        v, where = F._equity_issue({"6.03": (-80.0, "Caixa Líquido Atividades de Financiamento")})  # total, no lines
        self.assertIsNone(v)
        self.assertIn("sem linhas", where)
        self.assertEqual(F._equity_issue({"6.03": (0.0, "Caixa Líquido Atividades de Financiamento")})[0], 0.0)
        self.assertEqual(F._equity_issue({}), (None, None))  # no financing section at all

    def test_missing_reason_reaches_the_test(self):
        rs = cvm_year("ÚLTIMO", "2024-12-31", Y24) + rows("DFC_MI", "ÚLTIMO", "2024-12-31", [("6.03.09", "Outros recebimentos", 3.0)])
        f24 = {"dt_refer": "2024-12-31", "versao": 1, "available_at": "2025-03-18", "rows": rs}
        p24 = F.br_periods([f24])[-1]
        self.assertIsNone(p24["values"]["eq_issue"])
        self.assertIn("Outros recebimentos", p24["src"]["eq_issue"])
        ps = three()
        ps[2] = dict(ps[2], values=dict(ps[2]["values"], eq_issue=None), src=dict(ps[2]["src"], eq_issue=p24["src"]["eq_issue"]))
        f7 = get_test(latest(ps), "f7_eqoffer")
        self.assertEqual((f7["status"], f7["pass"], f7["value"]), ("missing", None, None))
        self.assertIn("Outros recebimentos", f7["note"][0])
        self.assertEqual(latest(ps)["piotroski"]["max"], 8)  # 8 computable tests, never 9 with F7 as a pass

    def test_cvm_rows_net_of_cost_issue(self):
        rs = [r for r in cvm_year("ÚLTIMO", "2024-12-31", Y24) if r["cd_conta"] != "6.03.02"] + \
            rows("DFC_MI", "ÚLTIMO", "2024-12-31", [("6.03.05", "Aumento de capital, líquido dos custos de transação", 42.0)])
        vals, src, _ = F.br_fields(F.stmt_map(rs))
        self.assertEqual(vals["eq_issue"], 42.0)
        self.assertFalse(get_test(latest(three(y24=dict(Y24, eq_issue=vals["eq_issue"]))), "f7_eqoffer")["pass"])


class DepreciationLinesTest(unittest.TestCase):
    def da(self, *lines):
        dfc = {"6.01": (100.0, "Caixa Líquido Atividades Operacionais"), "6.01.01": (100.0, "Caixa Gerado nas Operações")}
        dfc.update({f"6.01.01.{i:02d}": (v, label) for i, (label, v) in enumerate(lines, 1)})
        return F.br_fields({"DFC_MI": dfc})[0]["da"]

    def test_only_depreciation_lines(self):
        self.assertEqual(self.da(("Depreciação e amortização", 40.0), ("Amortização de mais-valia de estoques", 9.0),
                                 ("Baixa/amortização de ativos de contrato", 7.0), ("Amortização de ativos de contratos com clientes", 3.0),
                                 ("Passivos financeiros ao custo amortizado", 5.0), ("Amortização de despesas antecipadas", 2.0),
                                 ("Amortização do custo de captação", 1.0), ("Créditos de PIS e COFINS sobre depreciação", -1.0),
                                 ("Amortização de ágio", 4.0), ("Baixa de ativo imobilizado", 6.0)), 40.0)
        # depreciation of fixed-asset step-ups, intangibles and right-of-use assets is depreciation/amortisation
        self.assertEqual(self.da(("Depreciação", 30.0), ("Amortização de intangível", 5.0), ("Depreciação de direito de uso", 4.0),
                                 ("Amortização de mais valia de ativos", 2.0)), 41.0)
        self.assertEqual(self.da(("Depreciações/amortizações/baixa de imobilizado", 12.0)), 12.0)  # a D&A line itself


class YearWindowTest(unittest.TestCase):
    """CVM double: DFP y holds FY y (ÚLTIMO) and FY y−1 (comparative) once the company filed it."""

    def run_window(self, today, filed_through, years=1, fail=()):
        loaded: set[int] = set()

        def load(y):
            if y in fail:
                raise OSError(f"zip {y} indisponível")
            loaded.add(y)

        def read():
            fys = sorted({fy for y in loaded if y <= filed_through for fy in (y, y - 1)})
            return [period(f"{fy}-12-31", dict(Y24, ta=1000.0 + fy)) for fy in fys]
        ps, errors = F._br_window(load, read, years, today)
        return ps, errors, loaded

    def test_before_the_dfps_arrive(self):
        # Feb 2026: last = 2025 but nobody filed DFP 2025 yet; newest FY2024 still needs FY2022 (its t−2)
        ps, errors, loaded = self.run_window(date(2026, 2, 10), filed_through=2024)
        self.assertEqual([p["fy"] for p in ps], [2022, 2023, 2024])
        self.assertIn(2023, loaded)
        y = F.score_years(ps, "BR", NONFIN, "ems", 1)[0]
        self.assertEqual(y["fy"], 2024)
        self.assertEqual(y["piotroski"]["missing_tests"], [])  # ΔROA, ΔLEVER, ΔTURN computable
        self.assertEqual(errors, {})

    def test_after_the_dfps_arrive(self):
        ps, _, loaded = self.run_window(date(2026, 6, 1), filed_through=2025, years=3)
        self.assertEqual([p["fy"] for p in ps], [2021, 2022, 2023, 2024, 2025])
        self.assertNotIn(2021, loaded)  # DFP 2022 already carries FY2021

    def test_unpublished_zip_error(self):
        # January: DFP 2025 zip not published yet — expected, not an error; in June it is an error
        _, errors, _ = self.run_window(date(2026, 1, 15), filed_through=2024, fail=(2025,))
        self.assertEqual(errors, {})
        _, errors, _ = self.run_window(date(2026, 6, 15), filed_through=2024, fail=(2025,))
        self.assertIn("DFP 2025", errors)

    def test_all_loads_failed_raises_source_error(self):
        from personalbb_worker import app
        from personalbb_worker.net import SourceError
        with mock.patch.object(app, "resolve", return_value={"cd_cvm": "1234", "source": "cvm"}), \
                mock.patch.object(app, "_need_cvm", return_value=None), \
                mock.patch.object(F, "_br_window", return_value=([], {"DFP 2025": "timeout"})):
            with self.assertRaises(SourceError):
                F._br_data("TEST3", 1)


class CacheTest(unittest.TestCase):
    def put(self, ticker, years, age, errors=None):
        from personalbb_worker import store
        rec = {"epoch": time.time() - age, "ingested_at": "x", "data": {"ticker": ticker, "years": [], "errors": errors or {},
                                                                          "variant": {"id": "ems"}}}
        store.kv_set(F._key(ticker, "auto", years), json.dumps(rec))

    def test_summary_reuses_only_a_fresh_10y_entry(self):
        calls = []

        def fake(t, v="auto", y=F.MAX_YEARS, refresh=False):
            calls.append(y)
            return {"ticker": t, "years": [], "variant": {"id": "ems"}}
        with mock.patch.object(F, "cached_build", side_effect=fake):
            self.put("AAAA3", F.MAX_YEARS, F.TTL + 60)  # expired 10-year entry: never rebuilt from summary()
            F.summary("AAAA3")
            self.put("BBBB3", F.MAX_YEARS, 60)          # fresh: reused
            F.summary("BBBB3")
            F.summary("CCCC3")                          # nothing cached: the 1-year build
            self.put("DDDD3", F.MAX_YEARS, F.ERR_TTL + 60, errors={"DFP 2025": "x"})  # built during an outage: short TTL
            F.summary("DDDD3")
        self.assertEqual(calls, [1, F.MAX_YEARS, 1, 1])

    def test_error_payloads_expire_sooner(self):
        self.assertEqual(F._ttl_of({"data": {"errors": {}}}), F.TTL)
        self.assertEqual(F._ttl_of({"data": {"errors": {"profile": "503"}}}), F.ERR_TTL)
        self.assertEqual(F._ttl_of(None), F.TTL)

    def test_side_effect_query(self):
        self.assertTrue(F.side_effect_query({"refresh": "1"}, "WEGE3"))
        self.assertTrue(F.side_effect_query({"variant": "Z"}, "WEGE3"))       # B3 original Z: pitshares + price history
        self.assertFalse(F.side_effect_query({"variant": "z"}, "AAPL.US"))    # US Z: companyfacts + prices, no paid call
        self.assertFalse(F.side_effect_query({}, "WEGE3"))
        self.assertFalse(F.side_effect_query({"variant": "ems", "refresh": "0"}, "WEGE3"))


class FinancialCoverageTest(unittest.TestCase):
    def test_exchange_is_financial(self):
        self.assertTrue(F.classify_br("Bolsas de Valores/Mercadorias e Futuros", False)["financial"])
        self.assertTrue(F.classify_br("Emp. Adm. Part.-Bolsas de Valores/Mercadorias e Futuros", False)["financial"])

    def test_us_bank_layout_without_sic(self):
        from personalbb_worker.sources import edgar

        def f(v, end, start=None):
            return {"val": v, "end": end, "start": start, "filed": "2025-02-20", "accn": "A", "form": "10-K", "fy": 2024, "fp": "FY"}
        gaap = {"NetIncomeLoss": {"units": {"USD": [f(90, "2024-12-31", "2024-01-01")]}},
                "Assets": {"units": {"USD": [f(9000, "2024-12-31")]}},
                "Deposits": {"units": {"USD": [f(7000, "2024-12-31")]}}}
        ps = F.us_periods(gaap, edgar.fiscal_index(gaap))
        self.assertTrue(ps[-1]["layout"]["bank"])
        sec = F.classify_us(None, None, ps[-1]["layout"]["bank"])
        self.assertTrue(sec["financial"])
        self.assertEqual(latest(three(), sector=sec, variant="zpp", market="US")["altman"]["status"], "not_applicable")
        gaap["AssetsCurrent"] = {"units": {"USD": [f(3000, "2024-12-31")]}}  # classified balance sheet: not a bank layout
        self.assertFalse(F.us_periods(gaap, edgar.fiscal_index(gaap))[-1]["layout"]["bank"])


class MarketValueTest(unittest.TestCase):
    BARS = [{"date": "2024-12-26", "close": 10.0, "source": "x"}, {"date": "2024-12-27", "close": 11.0, "source": "x"},
            {"date": "2024-12-30", "close": None, "source": "x"}]

    def test_close_on(self):
        self.assertEqual(F._close_on(self.BARS, "2024-12-29")["date"], "2024-12-27")  # Sunday → Friday's close
        self.assertEqual(F._close_on(self.BARS, "2024-12-31")["date"], "2024-12-27")  # a bar without close is skipped
        self.assertIsNone(F._close_on(self.BARS, "2025-01-10"))                     # 14 days stale: no price, not an old one
        self.assertIsNone(F._close_on(self.BARS, "2024-12-01"))                     # before the first bar
        self.assertIsNone(F._close_on([], "2024-12-31"))

    def test_cotahist_bar_uses_the_traded_price(self):
        # C08: COTAHIST bars come restated to current shares (close) with the traded price in close_raw; market_cap
        # pairs an as-traded price with the share count of that date, so close_raw must win (2-for-1 later: 20 → 10)
        restated = {"date": "2024-12-27", "close": 10.0, "close_raw": 20.0, "source": "cotahist"}
        self.assertEqual(F._pit_close(restated, "cotahist"), (20.0, True))
        self.assertEqual(F._pit_close({"date": "2024-12-27", "close": 20.0, "source": "cotahist"}, "cotahist"), (20.0, True))
        self.assertEqual(F._pit_close(dict(restated, close_raw=None), "cotahist"), (10.0, True))
        self.assertEqual(F._pit_close({"date": "2024-12-27", "close": 10.0, "source": "brapi"}, "cotahist"), (10.0, False))

    def test_us_mve_cover_count_split_adjusted(self):
        from personalbb_worker import markets
        from personalbb_worker.sources import tiingo
        dei = {"EntityCommonStockSharesOutstanding": {"units": {"shares": [
            {"val": 200.0, "end": "2025-02-10", "form": "10-K", "filed": "2025-02-20"}]}}}
        route = markets.Route("US", "TEST", "TEST.US")
        data = {"periods": [period("2024-12-28", Y24)], "errors": {}}
        with mock.patch.object(markets, "prices", return_value={"bars": self.BARS}), \
                mock.patch.object(tiingo, "extras", return_value={"2025-01-15": {"split_factor": 2.0}}):
            F._us_mve(data, {}, dei, route)
        p = data["periods"][0]
        # 200 cover shares on 2025-02-10 after a 2-for-1 split on 2025-01-15 → 100 at the year end × 11.0 (2024-12-27)
        self.assertEqual(p["values"]["mve"], 1100.0)
        self.assertEqual((p["mve_info"]["price_date"], p["mve_info"]["shares"]), ("2024-12-27", 100.0))
        data = {"periods": [period("2024-12-28", Y24)], "errors": {}}
        with mock.patch.object(markets, "prices", return_value={"bars": []}), mock.patch.object(tiingo, "extras", return_value={}):
            F._us_mve(data, {}, dei, route)
        self.assertIsNone(data["periods"][0]["values"]["mve"])  # no price: missing, never 0


class DfpRowsIndexTest(unittest.TestCase):
    def test_latest_version_and_needed_accounts_only(self):
        import os
        import zipfile
        head = ("CNPJ_CIA;DT_REFER;VERSAO;DENOM_CIA;CD_CVM;GRUPO_DFP;MOEDA;ESCALA_MOEDA;ORDEM_EXERC;DT_INI_EXERC;DT_FIM_EXERC;"
                "CD_CONTA;DS_CONTA;VL_CONTA;ST_CONTA_FIXA")

        def line(v, code, label, val):
            return f"x;2024-12-31;{v};ACME;001234;g;REAL;MIL;ÚLTIMO;;2024-12-31;{code};{label};{val};S"
        index = ["CNPJ_CIA;DT_REFER;VERSAO;DENOM_CIA;CD_CVM;CATEG_DOC;ID_DOC;DT_RECEB;LINK_DOC",
                 "x;2024-12-31;1;ACME;001234;DFP;1;2025-03-01;l", "x;2024-12-31;3;ACME;001234;DFP;2;2025-04-01;l"]
        bpa = [head, line(1, "1", "Ativo Total", "9"), line(3, "1", "Ativo Total", "1.2"),
               line(3, "1.01.01", "Caixa e Equivalentes", "0.1")]  # not read by br_fields: dropped
        path = os.path.join(_TMP, "dfp_idx_2024.zip")
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("dfp_cia_aberta_2024.csv", "\n".join(index).encode("latin-1"))
            z.writestr("dfp_cia_aberta_BPA_con_2024.csv", "\n".join(bpa).encode("latin-1"))
        got = F.dfp_rows(path, 2024)
        self.assertEqual([(r["cd_conta"], r["value"]) for r in got["1234"]["ÚLTIMO"]], [("1", 1.2)])
        self.assertTrue(F._needed("DFC_MI", "6.03.07") and F._needed("DFC_MI", "6.01.01.02") and F._needed("BPP", "2.03.04"))
        self.assertFalse(F._needed("DFC_MI", "6.02.01") or F._needed("DRE", "3.06.01") or F._needed("BPP", "2.01.04.01"))



class EqOfferMaterialityTest(unittest.TestCase):
    """F7 (Piotroski: "EQ_OFFER equal to one if the firm did not issue common equity") asks whether the company raised
    outside equity. WEG (WEGE3) failed 2023–2025 on 'Liquidação de ações em tesouraria' (R$3–8M of treasury shares
    settled under its share plans, 0.02–0.05% of R$15–23bn of start-of-year equity): issuance up to EQ_ISSUE_MATERIALITY (0.5%) of
    start-of-year book equity is immaterial and passes; above it, of any kind, fails."""

    def f7(self, y24=None, y23=Y23, market="BR"):
        return get_test(latest(three(y23=y23, y24=y24 or Y24), market=market), "f7_eqoffer")

    def test_threshold_on_start_of_year_equity(self):
        self.assertEqual(F.EQ_ISSUE_MATERIALITY, 0.005)
        f7 = self.f7(dict(Y24, eq_issue=2.0))          # 2 / PL_2023 500 = 0.40% → immaterial
        self.assertEqual((f7["status"], f7["pass"], f7["value"]), ("ok", True, 2.0))
        self.assertIn("0,40% do PL de FY 2023", f7["note"][0])
        self.assertIn("immaterial", f7["note"][1])
        self.assertIn(("equity", "t-1", 500.0), {(i["field"], i["role"], i["value"]) for i in f7["inputs"]})
        self.assertTrue(self.f7(dict(Y24, eq_issue=2.5))["pass"])     # exactly 0.5%: still immaterial
        f7 = self.f7(dict(Y24, eq_issue=2.6))                           # 0.52% → issued
        self.assertFalse(f7["pass"])
        self.assertIn("above 0.50%", f7["note"][1])
        self.assertFalse(self.f7(dict(Y24, eq_issue=50.0))["pass"])    # a real capital increase (10%)
        f7 = self.f7(dict(Y24, eq_issue=0.0))
        self.assertTrue(f7["pass"])
        self.assertNotIn("note", f7)

    def test_base_fallback_and_strict_without_equity(self):
        y23 = {k: v for k, v in Y23.items() if k != "equity"}
        f7 = self.f7(dict(Y24, eq_issue=2.6), y23=y23)                # no PL_{t−1}: PL_t 560 → 0.46% → immaterial
        self.assertTrue(f7["pass"])
        self.assertIn("FY 2024", f7["note"][0])
        y24 = {k: v for k, v in Y24.items() if k != "equity"}
        f7 = self.f7(dict(y24, eq_issue=0.1), y23=y23)                 # no equity at all: the paper's strict rule
        self.assertEqual((f7["status"], f7["pass"]), ("ok", False))
        self.assertIn("any issuance fails", f7["note"][1])
        self.assertFalse(self.f7(dict(Y24, eq_issue=0.1), y23=dict(Y23, equity=-40.0))["pass"])  # negative equity

    def test_weg_treasury_settlement_end_to_end(self):
        # WEG DFP 2025 (R$ thousands): 6.03.06 'Liquidação de ações em tesouraria' 4,261; equity ≈ 27–30 bn
        y24, y25 = dict(Y23, equity=27_000_000_000.0), dict(Y24, equity=30_000_000_000.0)
        dfc_line = ("6.03.06", "Liquidação de ações em tesouraria", 4_261.0)
        cur = cvm_year("ÚLTIMO", "2025-12-31", y25, escala="MIL") + rows("DFC_MI", "ÚLTIMO", "2025-12-31", [dfc_line], "MIL")
        prev = cvm_year("PENÚLTIMO", "2024-12-31", y24, escala="MIL")
        prev2 = cvm_year("PENÚLTIMO", "2023-12-31", dict(Y23, **Y22), escala="MIL")
        vals, src, _ = F.br_fields(F.stmt_map(cur))
        self.assertEqual(vals["eq_issue"], 4_261_000.0)                 # still reported as the amount issued …
        self.assertIn("Liquidação de ações em tesouraria", src["eq_issue"])
        f25 = {"dt_refer": "2025-12-31", "versao": 1, "available_at": "2026-02-20", "rows": cur + prev}
        f24 = {"dt_refer": "2024-12-31", "versao": 1, "available_at": "2025-02-20", "rows": prev2}
        y = F.score_years(F.br_periods([f24, f25]), "BR", NONFIN, "ems", 1)[0]
        f7 = get_test(y, "f7_eqoffer")
        self.assertEqual((f7["pass"], f7["value"]), (True, 4_261_000.0))  # … but 0.016% of equity: no capital raise
        self.assertIn("R$ 4,3 mi = 0,02% do PL de FY 2024", f7["note"][0])
        # SCREEN (build_screen_metrics) reads the same rows and must give the same score
        m = F.screen_metrics(cur, prev, prev2, "Máquinas, Equipamentos, Veículos e Peças")
        self.assertEqual((m["piotroski"], m["piotroski_max"]), (y["piotroski"]["score"], y["piotroski"]["max"]))
        big = [r if r["cd_conta"] != "6.03.06" else dict(r, value=400_000_000.0) for r in cur]  # 1.5% of equity
        self.assertFalse(get_test(F.score_years(F.br_periods([f24, dict(f25, rows=big + prev)]), "BR", NONFIN, "ems", 1)[0],
                                  "f7_eqoffer")["pass"])
        self.assertEqual(F.screen_metrics(big, prev, prev2, None)["piotroski"], m["piotroski"] - 1)

    def test_us_share_plan_dilution(self):
        def us(s0, s1):
            y23, y24 = dict(Y23), dict(Y24, shares=s0, shares_prior=s1)
            for y in (y23, y24):
                y.pop("eq_issue")
            return get_test(latest(three(y23=y23, y24=y24), sector=F.classify_us("3571", "x"), variant="zpp", market="US"),
                            "f7_eqoffer")
        f7 = us(1004.0, 1000.0)                                         # +0.4%: employee-plan dilution
        self.assertEqual((f7["pass"], round(f7["value"], 6)), (True, 0.004))
        self.assertIn("+0.40%", f7["note"][1])
        self.assertTrue(us(1005.0, 1000.0)["pass"])                      # +0.5%: still immaterial
        self.assertFalse(us(1006.0, 1000.0)["pass"])                     # +0.6%: issued
        f7 = us(980.0, 1000.0)                                          # buybacks
        self.assertTrue(f7["pass"])
        self.assertNotIn("note", f7)

    def test_rule_is_stated_in_the_payload_method(self):
        self.assertIn("0,5% do PL do início do ano", F.METHOD["piotroski"][0])
        self.assertIn("0.5% of start-of-year book equity", F.METHOD["piotroski"][1])
        self.assertIn("attributable to the parent, as in the paper", F.METHOD["piotroski"][1])
        self.assertIn("atribuível aos controladores", F.METHOD["piotroski"][0])
        self.assertIn("1 + 0,50%", self.f7(dict(Y24, shares=1.0, shares_prior=1.0), market="US")["formula"])


class ParentIncomeTest(unittest.TestCase):
    """Piotroski NI = continuing income attributable to the parent (user decision 2026-11-10, as in the paper)."""

    @staticmethod
    def dre(extra, ni=100.0, total=None):
        base = [("3.01", "Receita de Venda de Bens e/ou Serviços", 1000.0),
                ("3.09", "Resultado Líquido das Operações Continuadas", ni),
                ("3.11", "Lucro/Prejuízo Consolidado do Período", ni if total is None else total)]
        return F.stmt_map(rows("DRE", "ÚLTIMO", "2024-12-31", base + extra))

    def parent(self, st):
        dre = st["DRE"]
        ni, s, _ = F._labelled(dre, 2, "liquido", "operacoes continuadas")
        return F._br_ni_parent(dre, ni, s)

    def test_parent_share_without_discontinued(self):
        st = self.dre([("3.11.01", "Atribuído a Sócios da Empresa Controladora", 94.0),
                       ("3.11.02", "Atribuído a Sócios Não Controladores", 6.0)])
        v, src = self.parent(st)
        self.assertEqual(v, 94.0)
        self.assertTrue(src.startswith("3.11.01"))

    def test_discontinued_allocated_pro_rata(self):
        # continuing 100, discontinued −20 → total 80; parent 60 (75%) → parent continuing = 60 − (−20 × 0.75) = 75
        st = self.dre([("3.10", "Resultado Líquido de Operações Descontinuadas", -20.0),
                       ("3.11.01", "Atribuído a Sócios da Empresa Controladora", 60.0),
                       ("3.11.02", "Atribuído a Sócios Não Controladores", 20.0)], total=80.0)
        v, src = self.parent(st)
        self.assertAlmostEqual(v, 75.0, places=9)
        self.assertIn("pro rata", src)

    def test_discontinued_not_allocable_is_missing(self):
        st = self.dre([("3.10", "Resultado Líquido de Operações Descontinuadas", -100.0),
                       ("3.11.01", "Atribuído a Sócios da Empresa Controladora", 5.0),
                       ("3.11.02", "Atribuído a Sócios Não Controladores", -5.0)], total=0.0)
        v, src = self.parent(st)
        self.assertIsNone(v)
        self.assertIn("não alocável", src)

    def test_no_split_and_no_nci_uses_continuing_income(self):
        v, src = self.parent(self.dre([]))
        self.assertEqual(v, 100.0)
        self.assertIn("sem parcela de não controladores", src)

    def test_nci_without_parent_line_is_missing_not_consolidated(self):
        v, src = self.parent(self.dre([("3.11.02", "Atribuído a Sócios Não Controladores", 6.0)]))
        self.assertIsNone(v)
        vals, srcs, _ = F.br_fields(self.dre([("3.11.02", "Atribuído a Sócios Não Controladores", 6.0)]))
        self.assertIsNone(vals["ni_parent"])
        self.assertEqual(vals["ni"], 100.0)  # Beneish keeps the consolidated continuing income
        self.assertIn("controladores", srcs["ni_parent"])

    def test_large_nci_decides_f4(self):
        # consolidated NI 120 > CFO 110 would fail F4; the parent's 80 passes it (paper: income after minority interest)
        y24 = dict(Y24, ni=120.0, ni_parent=80.0)
        p = latest(three(y24=y24))["piotroski"]
        self.assertTrue(get_test({"piotroski": p}, "f4_accrual")["pass"])
        self.assertAlmostEqual(get_test({"piotroski": p}, "f1_roa")["value"], 80 / 1100, places=9)

    def test_screen_stream_keeps_the_split(self):
        self.assertTrue(F._needed("DRE", "3.11.01"))
        self.assertTrue(F._needed("DRE", "3.11.02"))
        self.assertTrue(F._needed("DRE", "3.10"))
        self.assertFalse(F._needed("DRE", "3.04.05"))


if __name__ == "__main__":
    unittest.main()
