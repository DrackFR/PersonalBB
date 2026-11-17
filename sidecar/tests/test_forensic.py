"""THEMIS (forensic.py): every metric on hand-made statements, every flag rule on both sides of its threshold, missing
data, the CVM / XBRL extra lines and restatements, the route payload with the sources stubbed and the AI route with
ai.call stubbed (disabled without key, cache hit, refs limited to known ids)."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import json
import unittest
from unittest import mock

from personalbb_worker import forensic as F
from personalbb_worker import fscores

E22, E23, E24 = "2022-12-31", "2023-12-31", "2024-12-31"
Y23 = dict(revenue=800.0, cogs=560.0, gp=240.0, ebit=90.0, ni=50.0, cfo=70.0, da=30.0, capex=40.0, ta=1100.0, rec=100.0,
           inv=80.0, pay=60.0, equity=500.0, debt=300.0, cash=100.0, gwi=200.0, int_exp=20.0, pretax=70.0, tax=15.0,
           shares=98.0, shares_prior=97.0, eq_issue=0.0)
Y24 = dict(revenue=1000.0, cogs=680.0, gp=320.0, ebit=130.0, ni=80.0, cfo=110.0, da=35.0, capex=45.0, ta=1200.0, rec=120.0,
           inv=90.0, pay=70.0, equity=560.0, debt=320.0, cash=120.0, gwi=210.0, int_exp=22.0, pretax=105.0, tax=22.0,
           shares=100.0, shares_prior=98.0, eq_issue=0.0)

passthrough = mock.patch.object(F.kvcache, "cached", side_effect=lambda key, ttl, fetch: (fetch(), "2026-11-17T12:00:00+00:00", False))


def per(end: str, vals: dict) -> dict:
    v = {k: None for k in F.FIELDS}
    v.update(vals)
    return {"end": end, "label": f"FY {end[:4]}", "fy": int(end[:4]), "values": v,
            "src": {k: f"acct:{k}" for k, x in v.items() if x is not None}, "origin": {}}


def two(**over24) -> list[dict]:
    return [per(E23, Y23), per(E24, {**Y24, **over24})]


def cell(rows, mid, end=E24):
    return next(r for r in rows if r["id"] == mid)["cells"][end]


def run_flags(periods, market="US", financial=False, scores=None, restated=()):
    cols, rows = F.compute(periods, market, financial)
    return F.flags(cols, rows, market, financial, scores, list(restated))


def ids(fl, end=E24):
    return {(f["rule_id"], f["level"]) for f in fl if f["end"] == end}


class Metrics(unittest.TestCase):
    def test_every_formula(self):
        cols, rows = F.compute(two(), "US")
        self.assertEqual([c["end"] for c in cols], [E24, E23])
        v = lambda m: cell(rows, m)["v"]  # noqa: E731
        self.assertAlmostEqual(v("sloan"), (80 - 110) / 1150)
        self.assertAlmostEqual(v("bs_accr"), ((560 + 320 - 120) - (500 + 300 - 100)) / 1150)
        self.assertAlmostEqual(v("cfo_ni"), 110 / 80)
        self.assertAlmostEqual(v("fcf"), 65)
        self.assertAlmostEqual(v("fcf_ni"), 65 / 80)
        self.assertAlmostEqual(v("dso"), 120 / 1000 * 365)
        self.assertAlmostEqual(v("dio"), 90 / 680 * 365)
        self.assertAlmostEqual(v("dpo"), 70 / 680 * 365)
        self.assertAlmostEqual(v("ccc"), (120 / 1000 + 90 / 680 - 70 / 680) * 365)
        self.assertAlmostEqual(v("rev_g"), 0.25)
        self.assertAlmostEqual(v("rec_g"), 0.20)
        self.assertAlmostEqual(v("dsri"), (120 / 1000) / (100 / 800))
        self.assertAlmostEqual(v("cogs_g"), 680 / 560 - 1)
        self.assertAlmostEqual(v("inv_g"), 90 / 80 - 1)
        self.assertAlmostEqual(v("inv_idx"), (90 / 680) / (80 / 560))
        self.assertAlmostEqual(v("capex_da"), 45 / 35)
        self.assertAlmostEqual(v("gwi_ta"), 210 / 1200)
        self.assertAlmostEqual(v("etr"), 22 / 105)
        self.assertAlmostEqual(v("shares_chg"), 2 / 98)
        self.assertAlmostEqual(v("debt_eq"), 320 / 560)
        self.assertAlmostEqual(v("nd_ebitda"), (320 - 120) / (130 + 35))
        self.assertAlmostEqual(v("int_cover"), 130 / 22)
        ins = {(i["field"], i["role"]): i for i in cell(rows, "sloan")["in"]}
        self.assertEqual(ins[("ta", "t-1")]["value"], 1100.0)          # every input traceable
        self.assertEqual(ins[("ni", "t")]["account"], "acct:ni")

    def test_brazil_share_issuance_over_start_equity(self):
        _, rows = F.compute(two(eq_issue=25.0), "BR")
        self.assertAlmostEqual(cell(rows, "shares_chg")["v"], 25 / 500)

    def test_oldest_year_has_no_prior(self):
        _, rows = F.compute(two(), "US")
        c = cell(rows, "sloan", E23)
        self.assertEqual(c["status"], "missing")
        self.assertIsNone(c["v"])
        self.assertTrue(any(m.get("no_statement") for m in c["missing"]))

    def test_missing_input_is_missing_not_zero(self):
        _, rows = F.compute(two(inv=None), "US")
        for m in ("dio", "ccc", "inv_g", "inv_idx"):
            self.assertEqual(cell(rows, m)["status"], "missing", m)
            self.assertIsNone(cell(rows, m)["v"])
        self.assertEqual(cell(rows, "dso")["status"], "ok")

    def test_non_positive_denominators_are_undefined(self):
        _, rows = F.compute(two(ni=-10.0, pretax=-5.0, cogs=0.0), "US")
        for m in ("cfo_ni", "fcf_ni", "etr", "dio", "dpo"):
            self.assertEqual(cell(rows, m)["status"], "undefined", m)
            self.assertIn("undefined", cell(rows, m))
        _, rows = F.compute(two(ebit=-40.0), "US")
        self.assertEqual(cell(rows, "nd_ebitda")["status"], "undefined")

    def test_financials_only_keep_applicable_metrics(self):
        _, rows = F.compute(two(), "US", financial=True)
        self.assertEqual(cell(rows, "sloan")["status"], "not_applicable")
        self.assertEqual(cell(rows, "int_cover")["status"], "not_applicable")
        self.assertEqual(cell(rows, "etr")["status"], "ok")
        self.assertEqual(cell(rows, "gwi_ta")["status"], "ok")
        fl = run_flags(two(ni=250.0), financial=True)
        self.assertNotIn("accruals_high", {f["rule_id"] for f in fl})


class Flags(unittest.TestCase):
    def test_baseline_has_no_flags(self):
        self.assertEqual(ids(run_flags(two())), set())

    def test_accruals(self):
        self.assertNotIn(("accruals_high", "watch"), ids(run_flags(two(ni=150.0))))    # 40/1150 = 3.5%
        self.assertIn(("accruals_high", "watch"), ids(run_flags(two(ni=200.0))))       # 7.8%
        self.assertIn(("accruals_high", "alert"), ids(run_flags(two(ni=250.0))))       # 12.2%

    def test_noa_growth(self):
        self.assertIn(("noa_growth", "watch"), ids(run_flags(two(debt=520.0))))        # 260/1150
        self.assertNotIn("noa_growth", {r for r, _ in ids(run_flags(two(debt=400.0)))})  # 140/1150

    def test_cfo_vs_ni(self):
        self.assertIn(("cfo_negative", "alert"), ids(run_flags(two(cfo=-10.0))))
        self.assertIn(("cfo_below_ni", "watch"), ids(run_flags(two(cfo=60.0))))       # 0.75
        self.assertNotIn("cfo_below_ni", {r for r, _ in ids(run_flags(two(cfo=70.0)))})  # 0.875
        self.assertEqual(ids(run_flags(two(ni=-20.0, cfo=-30.0))) & {("cfo_negative", "alert")}, set())  # loss: not this rule

    def test_cfo_vs_ni_three_years(self):
        y22 = per(E22, {**Y23, "ni": 100.0, "cfo": 70.0, "ta": 1000.0})
        bad = [y22, per(E23, {**Y23, "ni": 100.0, "cfo": 70.0}), per(E24, {**Y24, "ni": 100.0, "cfo": 70.0})]
        self.assertIn(("cfo_below_ni_3y", "alert"), ids(run_flags(bad)))
        ok = [y22, per(E23, {**Y23, "ni": 100.0, "cfo": 90.0}), per(E24, {**Y24, "ni": 100.0, "cfo": 90.0})]
        self.assertNotIn("cfo_below_ni_3y", {r for r, _ in ids(run_flags(ok))})
        gap = [per("2021-12-31", y22["values"]), bad[1], bad[2]]                           # 2022 missing: not consecutive
        self.assertNotIn("cfo_below_ni_3y", {r for r, _ in ids(run_flags(gap))})

    def test_receivables_vs_revenue(self):
        self.assertIn(("receivables", "watch"), ids(run_flags(two(rec=162.5))))        # index 1.30
        self.assertIn(("receivables", "alert"), ids(run_flags(two(rec=187.5))))        # 1.50
        self.assertNotIn("receivables", {r for r, _ in ids(run_flags(two(rec=145.0)))})  # 1.16

    def test_inventory_vs_cogs(self):
        base = 80 / 560 * 680
        self.assertIn(("inventory", "watch"), ids(run_flags(two(inv=base * 1.3))))
        self.assertIn(("inventory", "alert"), ids(run_flags(two(inv=base * 1.6))))
        self.assertNotIn("inventory", {r for r, _ in ids(run_flags(two(inv=base * 1.1)))})

    def test_cash_cycle_lengthening(self):
        self.assertIn(("ccc_up", "watch"), ids(run_flags(two(rec=250.0))))            # DSO 91 days: +43
        self.assertNotIn("ccc_up", {r for r, _ in ids(run_flags(two(rec=150.0)))})     # +13

    def test_capex_below_depreciation_two_years(self):
        ps = [per(E23, {**Y23, "capex": 15.0}), per(E24, {**Y24, "capex": 20.0})]
        self.assertIn(("capex_low", "watch"), ids(run_flags(ps)))
        ps = [per(E23, Y23), per(E24, {**Y24, "capex": 20.0})]                          # one year only
        self.assertNotIn("capex_low", {r for r, _ in ids(run_flags(ps))})

    def test_goodwill(self):
        got = ids(run_flags(two(gwi=600.0)))
        self.assertIn(("goodwill_heavy", "watch"), got)
        self.assertIn(("goodwill_jump", "info"), got)
        self.assertEqual({r for r, _ in ids(run_flags(two(gwi=300.0)))} & {"goodwill_heavy", "goodwill_jump"}, set())

    def test_tax_rate(self):
        self.assertIn(("etr_low", "watch"), ids(run_flags(two(tax=5.0))))              # 4.8% < 10.5%
        self.assertIn(("etr_low", "watch"), ids(run_flags(two(tax=15.0), market="BR")))  # 14% < 17%
        self.assertNotIn("etr_low", {r for r, _ in ids(run_flags(two(tax=15.0)))})       # US: 14% ≥ 10.5%
        self.assertIn(("etr_odd", "info"), ids(run_flags(two(tax=-5.0))))
        self.assertIn(("etr_odd", "info"), ids(run_flags(two(tax=70.0))))

    def test_dilution(self):
        self.assertIn(("dilution", "watch"), ids(run_flags(two(shares=108.0, shares_prior=100.0))))
        self.assertIn(("dilution", "alert"), ids(run_flags(two(shares=115.0, shares_prior=100.0))))
        self.assertNotIn("dilution", {r for r, _ in ids(run_flags(two(shares=102.0, shares_prior=100.0)))})

    def test_interest_cover_and_leverage(self):
        self.assertIn(("cover_low", "watch"), ids(run_flags(two(int_exp=60.0))))      # 2.17
        self.assertIn(("cover_low", "alert"), ids(run_flags(two(int_exp=100.0))))     # 1.3
        self.assertIn(("leverage_high", "watch"), ids(run_flags(two(debt=820.0))))    # 700/165
        self.assertIn(("leverage_high", "watch"), ids(run_flags(two(ebit=-40.0))))    # EBITDA ≤ 0 with net debt
        self.assertNotIn("leverage_high", {r for r, _ in ids(run_flags(two(debt=600.0)))})  # 480/165 = 2.9

    def test_restatements(self):
        rs = lambda f, p: [{"end": E24, "field": f, "pct": p}]  # noqa: E731
        self.assertIn(("restated", "watch"), ids(run_flags(two(), restated=rs("revenue", 0.02))))
        self.assertIn(("restated", "alert"), ids(run_flags(two(), restated=rs("ni", 0.06))))
        self.assertIn(("restated", "watch"), ids(run_flags(two(), restated=rs("revenue", 0.06))))  # not NI/CFO
        self.assertNotIn("restated", {r for r, _ in ids(run_flags(two(), restated=rs("ni", 0.005)))})

    def test_score_models(self):
        s = {"end": E24, "beneish_m": -1.5, "altman_zone": "distress", "altman_z": 0.9, "piotroski": 1, "piotroski_max": 9}
        got = ids(run_flags(two(), scores=s))
        self.assertTrue({("beneish", "alert"), ("altman", "alert"), ("piotroski", "alert")} <= got)
        s = {"end": E24, "beneish_m": -2.5, "altman_zone": "grey", "altman_z": 2.0, "piotroski": 3, "piotroski_max": 9}
        got = ids(run_flags(two(), scores=s))
        self.assertTrue({("altman", "watch"), ("piotroski", "watch")} <= got)
        self.assertNotIn("beneish", {r for r, _ in got})
        s = {"end": E24, "beneish_m": None, "altman_zone": "safe", "piotroski": 2, "piotroski_max": 6}  # < 7 tests
        self.assertEqual({r for r, _ in ids(run_flags(two(), scores=s))} & {"beneish", "altman", "piotroski"}, set())
        s = {"end": E23, "beneish_m": -1.0}                                              # an older year: not the latest
        self.assertNotIn("beneish", {r for r, _ in ids(run_flags(two(), scores=s))})

    def test_missing_data_is_reported(self):
        fl = run_flags(two(inv=None))
        miss = next(f for f in fl if f["rule_id"] == "missing")
        self.assertEqual(miss["level"], "info")
        self.assertTrue(any("estoques" in d.split("|")[0] and "inventories" in d.split("|")[1] for d in miss["detail"]))

    def test_order_alerts_first_newest_year_first(self):
        fl = run_flags(two(cfo=-10.0, tax=5.0))
        lv = [f["level"] for f in fl if f["end"] == E24]
        self.assertEqual(lv, sorted(lv, key=lambda x: F.LEVELS[x]))
        self.assertTrue(all(f["id"].endswith(E24) for f in fl if f["end"] == E24))


# ------------------------------------------------------------------ CVM / XBRL mapping

def rows(statement, ordem, end, items):
    return [{"statement": statement, "ordem": ordem, "dt_fim": end, "cd_conta": c, "ds_conta": label, "value": v, "escala": "UNIDADE"}
            for c, label, v in items]


def cvm_col(ordem, end, revenue=1000.0, with_dfc=True):
    out = rows("DRE", ordem, end, [
        ("3.01", "Receita de Venda de Bens e/ou Serviços", revenue), ("3.02", "Custo dos Bens e/ou Serviços Vendidos", -680.0),
        ("3.03", "Resultado Bruto", revenue - 680.0), ("3.05", "Resultado Antes do Resultado Financeiro e dos Tributos", 130.0),
        ("3.06", "Resultado Financeiro", -15.0), ("3.06.01", "Receitas Financeiras", 7.0), ("3.06.02", "Despesas Financeiras", -22.0),
        ("3.07", "Resultado Antes dos Tributos sobre o Lucro", 115.0),
        ("3.08", "Imposto de Renda e Contribuição Social sobre o Lucro", -30.0),
        ("3.09", "Resultado Líquido das Operações Continuadas", 85.0)])
    out += rows("BPA", ordem, end, [
        ("1", "Ativo Total", 1200.0), ("1.01", "Ativo Circulante", 500.0), ("1.01.01", "Caixa e Equivalentes de Caixa", 100.0),
        ("1.01.02", "Aplicações Financeiras", 20.0), ("1.01.03", "Contas a Receber", 120.0), ("1.01.04", "Estoques", 90.0),
        ("1.02.03", "Imobilizado", 300.0), ("1.02.04", "Intangível", 210.0)])
    out += rows("BPP", ordem, end, [
        ("2.01", "Passivo Circulante", 260.0), ("2.01.02", "Fornecedores", 70.0), ("2.01.04", "Empréstimos e Financiamentos", 50.0),
        ("2.02", "Passivo Não Circulante", 380.0), ("2.02.01", "Empréstimos e Financiamentos", 270.0),
        ("2.03", "Patrimônio Líquido Consolidado", 560.0)])
    if with_dfc:
        out += rows("DFC_MI", ordem, end, [
            ("6.01", "Caixa Líquido Atividades Operacionais", 110.0), ("6.02", "Caixa Líquido Atividades de Investimento", -60.0),
            ("6.02.01", "Aquisição de imobilizado", -40.0), ("6.02.02", "Adições ao intangível", -5.0),
            ("6.02.03", "Aquisição de participação em controladas", -15.0), ("6.02.04", "Venda de imobilizado", 3.0)])
    return out


class CvmMapping(unittest.TestCase):
    def test_extra_lines(self):
        vals, src = F.br_extra(fscores.stmt_map(cvm_col("ÚLTIMO", E24)))
        want = dict(cogs=680.0, inv=90.0, pay=70.0, cash=120.0, debt=320.0, gwi=210.0, capex=45.0, int_exp=22.0, pretax=115.0, tax=30.0)
        for k, x in want.items():
            self.assertAlmostEqual(vals[k], x, msg=k)
        self.assertIn("6.02.01", src["capex"])
        self.assertNotIn("6.02.03", src["capex"])                        # acquisition of subsidiaries is not capex

    def test_missing_lines_stay_none(self):
        rs = [r for r in cvm_col("ÚLTIMO", E24) if r["cd_conta"] not in ("1.01.04", "2.01.04")]
        vals, _ = F.br_extra(fscores.stmt_map(rs))
        self.assertIsNone(vals["inv"])
        self.assertIsNone(vals["debt"])                                  # one half missing: no total
        vals, src = F.br_extra(fscores.stmt_map([r for r in cvm_col("ÚLTIMO", E24) if not r["cd_conta"].startswith("6.02.")]))
        self.assertIsNone(vals["capex"])
        self.assertIn("6.02", src["capex"])                              # the reason is kept

    def test_restated_comparative_and_fallback(self):
        f23 = {"dt_refer": E23, "versao": 1, "available_at": "2024-03-20", "rows": cvm_col("ÚLTIMO", E23, revenue=800.0)}
        f24 = {"dt_refer": E24, "versao": 1, "available_at": "2025-03-18",
               "rows": cvm_col("ÚLTIMO", E24) + cvm_col("PENÚLTIMO", E23, revenue=820.0, with_dfc=False)}
        ps, rs = F.br_periods([f23, f24])
        p23 = next(p for p in ps if p["end"] == E23)
        self.assertEqual(p23["values"]["revenue"], 820.0)                 # the restated figure is in use
        self.assertEqual(p23["values"]["capex"], 45.0)                    # absent from the comparative: own DFP
        self.assertEqual(p23["origin"]["capex"], "DFP 2023 v1")
        rev = [r for r in rs if r["field"] == "revenue"]
        self.assertEqual(len(rev), 1)
        self.assertEqual((rev[0]["original"], rev[0]["restated"]), (800.0, 820.0))
        self.assertAlmostEqual(rev[0]["pct"], 0.025)
        self.assertIn("comparativo", rev[0]["restated_doc"])
        self.assertFalse(any(r["field"] == "cogs" for r in rs))          # unchanged lines are not listed


class UsMapping(unittest.TestCase):
    def test_extra_concepts_and_restatement(self):
        from personalbb_worker.sources import edgar

        def f(val, end, filed, accn, start=None, fy=None):
            return {"val": val, "end": end, "start": start, "filed": filed, "accn": accn, "form": "10-K", "fy": fy, "fp": "FY"}

        def flow(v23, v24, v23_restated=None):
            return {"units": {"USD": [f(v23, E23, "2024-02-10", "A23", "2023-01-01", 2023), f(v24, E24, "2025-02-10", "A24", "2024-01-01", 2024),
                                      f(v23 if v23_restated is None else v23_restated, E23, "2025-02-10", "A24", "2023-01-01", 2024)]}}

        def inst(v23, v24):
            return {"units": {"USD": [f(v23, E23, "2024-02-10", "A23", fy=2023), f(v24, E24, "2025-02-10", "A24", fy=2024)]}}

        gaap = {"Revenues": flow(800, 1000, 820), "CostOfRevenue": flow(560, 680), "OperatingIncomeLoss": flow(90, 130),
                "NetIncomeLoss": flow(50, 80), "NetCashProvidedByUsedInOperatingActivities": flow(70, 110),
                "PaymentsToAcquirePropertyPlantAndEquipment": flow(40, 45), "InterestExpense": flow(20, 22),
                "IncomeTaxExpenseBenefit": flow(15, 22), "Assets": inst(1100, 1200), "InventoryNet": inst(80, 90),
                "AccountsPayableCurrent": inst(60, 70), "CashAndCashEquivalentsAtCarryingValue": inst(90, 100),
                "ShortTermInvestments": inst(10, 20), "LongTermDebt": inst(300, 320), "Goodwill": inst(150, 160),
                "StockholdersEquity": inst(500, 560)}
        idx = edgar.fiscal_index(gaap)
        ps = fscores.us_periods(gaap, idx)
        F.us_extra(gaap, idx, ps)
        p24 = ps[-1]["values"]
        self.assertEqual((p24["cogs"], p24["inv"], p24["pay"], p24["capex"], p24["int_exp"], p24["tax"]), (680, 90, 70, 45, 22, 22))
        self.assertEqual(p24["cash"], 120)                                # cash + short-term investments
        self.assertEqual(p24["debt"], 320)
        self.assertEqual(p24["gwi"], 160)                                 # goodwill only (no intangibles tag)
        self.assertIsNone(p24["pretax"])                                  # not tagged → missing
        rs = F.us_restated(gaap, ps)
        self.assertEqual([(r["field"], r["original"], r["restated"]) for r in rs], [("revenue", 800.0, 820.0)])
        self.assertTrue(rs[0]["original_doc"].startswith("10-K 2024-02-10"))


# ------------------------------------------------------------------ routes

SC = {"ticker": "ACME", "name": "Acme", "market": "US", "id": "CIK 1", "currency": "USD",
      "sector": {"financial": False, "caveats": [], "label": "SIC 3571"}, "years": [],
      "variant": {"id": "zpp", "name": "Z'' (1995)"}, "errors": {}, "source": fscores.SRC_US, "as_of": "2025-02-10"}


class Route(unittest.TestCase):
    def test_payload_with_sources_stubbed(self):
        with passthrough, mock.patch.object(F.fscores, "cached_build", return_value=SC) as sc, \
                mock.patch.object(F, "_us_load", return_value=(two(cfo=-10.0), [{"end": E24, "label": "FY 2024", "fy": 2024,
                                                                                     "field": "ni", "original": 70.0, "restated": 80.0,
                                                                                     "diff": 10.0, "pct": 10 / 70,
                                                                                     "original_doc": "10-K", "restated_doc": "10-K"}])):
            d = F.h_forensic({}, "acme")
        sc.assert_called_once_with("acme", "auto", F.MAX_YEARS, False)
        self.assertEqual([c["end"] for c in d["years"]], [E24, E23])
        self.assertEqual({r["id"] for r in d["metrics"]}, {m[0] for m in F.METRICS})
        self.assertIn("cfo_negative", {f["rule_id"] for f in d["flags"]})
        self.assertIn(("restated", "alert"), {(f["rule_id"], f["level"]) for f in d["flags"]})
        self.assertEqual(d["counts_latest"]["alert"], 2)
        self.assertEqual(d["series"]["labels"], ["FY 2023", "FY 2024"])
        self.assertEqual(d["series"]["cfo"], [70.0, -10.0])
        self.assertTrue(d["applicable"])
        self.assertEqual(len(d["vintage"]), 12)
        self.assertIn("sloan", d["value_labels"])
        self.assertIn("restated_ni", d["value_labels"])
        json.dumps(d)                                                     # serialisable

    def test_refresh_is_a_side_effect(self):
        self.assertTrue(F.side_effect_query({"refresh": "1"}))
        self.assertFalse(F.side_effect_query({}))
        with passthrough, mock.patch.object(F.fscores, "cached_build", return_value=SC) as sc, \
                mock.patch.object(F, "_us_load", return_value=(two(), [])):
            F.h_forensic({"refresh": "1"}, "ACME")
        self.assertTrue(sc.call_args[0][3])


class ForensicAI(unittest.TestCase):
    def setUp(self):
        _isolation.ai_consent()
        self.d = F.assemble(SC, two(cfo=-10.0), [])

    def test_without_key_is_disabled(self):
        with mock.patch.object(F, "cached_build", return_value=self.d), \
                mock.patch.object(F.ai, "_key", side_effect=ValueError("sem chave de teste")):
            self.assertEqual(F.h_forensic_ai({"ticker": "NOKEY"}), {"disabled": "sem chave de teste"})

    def test_bad_ticker(self):
        with self.assertRaises(ValueError):
            F.h_forensic_ai({"ticker": "../x"})

    def test_reading_is_cached_and_refs_checked(self):
        flag = next(f["id"] for f in self.d["flags"] if f["rule_id"] == "cfo_negative")
        reply = {"summary": "s", "concerns": [{"title": "Cash", "why": "w", "refs": [flag, "sloan", "made_up"]}],
                 "questions": ["q1"], "notes_to_check": ["n1"]}
        msg = {"content": [{"type": "text", "text": json.dumps(reply)}], "_cost": 0.01, "stop_reason": "end_turn"}
        with mock.patch.object(F, "cached_build", return_value=self.d), mock.patch.object(F.ai, "_key", return_value="k"), \
                mock.patch.object(F.ai, "call", return_value=msg) as call, \
                mock.patch.object(F, "specialist_model", return_value="claude-sonnet-5-5"):
            first = F.h_forensic_ai({"ticker": "ACME", "lang": "en"})
            second = F.h_forensic_ai({"ticker": "ACME", "lang": "en"})
            other = F.h_forensic_ai({"ticker": "ACME", "lang": "pt"})
        self.assertFalse(first["cached"])
        self.assertTrue(second["cached"])
        self.assertFalse(other["cached"])                                 # per language
        self.assertEqual(call.call_count, 2)
        self.assertEqual(first["concerns"][0]["refs"], [flag, "sloan"])   # unknown ids dropped
        body = call.call_args[0][1]
        self.assertEqual(body["model"], "claude-sonnet-5-5")
        self.assertEqual(body["output_config"]["format"]["type"], "json_schema")
        sent = json.loads(body["messages"][0]["content"].split("\n", 1)[1].rsplit("\n", 1)[0])
        self.assertIn(flag, {f["id"] for f in sent["flags"]})

    def test_new_vintage_is_a_new_reading(self):
        reply = {"summary": "s", "concerns": [], "questions": [], "notes_to_check": []}
        msg = {"content": [{"type": "text", "text": json.dumps(reply)}], "_cost": 0.01, "stop_reason": "end_turn"}
        d2 = F.assemble(SC, two(cfo=-20.0), [])
        self.assertNotEqual(self.d["vintage"], d2["vintage"])
        with mock.patch.object(F.ai, "_key", return_value="k"), mock.patch.object(F.ai, "call", return_value=msg) as call, \
                mock.patch.object(F, "specialist_model", return_value="claude-sonnet-5-5"):
            with mock.patch.object(F, "cached_build", return_value={**self.d, "ticker": "VINT"}):
                F.h_forensic_ai({"ticker": "VINT"})
            with mock.patch.object(F, "cached_build", return_value={**d2, "ticker": "VINT"}):
                F.h_forensic_ai({"ticker": "VINT"})
        self.assertEqual(call.call_count, 2)

    def test_specialist_model_is_priced(self):
        self.assertIn(F.specialist_model(), F.ai.PRICES)


if __name__ == "__main__":
    unittest.main()
