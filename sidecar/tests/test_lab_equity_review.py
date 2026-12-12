from _isolation import TMP as _TMP  # noqa: F401

"""Acceptance criteria of LAB 05, 09, 12, 14, 16, 20, 21 and 22 (propostas.csv), with hand-computed numbers."""
import hashlib
import json
import tempfile
import unittest
from copy import deepcopy
from datetime import date
from pathlib import Path
from unittest.mock import patch

from personalbb_worker import lab_equity as lab, lab_equity_imports as adapters
from personalbb_worker.calendar_br import business_days


def sample(tool):
    return deepcopy(lab.TOOLS[tool]["example"])


def run(tool, payload):
    result = lab.TOOLS[tool]["run"](payload)
    json.dumps(result, allow_nan=False)
    return result


class TestGuidance(unittest.TestCase):
    def test_thousands_never_pass_as_millions(self):
        p = sample("05")
        p["events"] = p["events"][:1]
        p["events"][0].update(unit="BRL milhões", quote="Projetamos receita entre 8 e 10 mil.")
        with self.assertRaisesRegex(ValueError, "unit"):
            run("05", p)
        p["events"][0]["quote"] = "Projetamos receita entre 8 e 10 milhões."
        self.assertEqual(run("05", p)["metas"][0]["máximo"], 10)

    def test_range_word_must_stand_alone(self):
        p = sample("05")
        p["events"][0]["quote"] = "Na idade 8 a 9% da base."  # 'de' inside 'idade' is not a range
        with self.assertRaisesRegex(ValueError, "low/high"):
            run("05", p)

    def test_realised_after_withdrawal_is_recorded_but_not_scored(self):
        p = sample("05")
        p["events"].insert(2, dict(id="meta1", date="2025-09-01", event="withdraw", speaker="CEO",
                                   source="Fato relevante", quote="Retiramos a projeção de margem."))
        r = run("05", p)
        last = r["metas"][0]
        self.assertEqual((last["evento"], last["realizado"]), ("actual", 6.8))
        self.assertIsNone(last["desvio_da_faixa"])
        self.assertEqual(last["avaliação"], "retirada, sem avaliação")
        self.assertEqual([a["evento"] for a in r["alertas"]], ["revise", "withdraw"])
        self.assertEqual((r["retiradas"], r["avaliadas"]), (1, 0))
        # Nothing but the realised figure may follow a withdrawal.
        p["events"].insert(3, dict(p["events"][1], date="2025-10-01"))
        with self.assertRaisesRegex(ValueError, "continuidade"):
            run("05", p)

    def test_query_on_the_day_before_the_revision_shows_the_old_range(self):
        p = sample("05")
        before = run("05", dict(p, as_of="2025-06-09"))["metas"][0]
        after = run("05", dict(p, as_of="2025-06-10"))["metas"][0]
        self.assertEqual((before["mínimo"], before["máximo"], before["trecho"]),
                         (8, 10, "Projetamos margem EBIT entre 8 e 10%."))
        self.assertEqual((after["mínimo"], after["máximo"], after["fonte"]), (7, 9, "Call, minuto 3"))
        # Realised 6.8 against the revised 7–9: 6.8 − 7 = −0.2 below the range.
        self.assertAlmostEqual(run("05", p)["metas"][0]["desvio_da_faixa"], -0.2)

    def test_blank_optional_fields_from_the_form(self):
        p = sample("05")
        p["events"][1]["event"] = "confirm"
        p["events"][1].update(low="", high="", quote="Mantemos a meta.")
        p["events"][2]["comparable"] = ""  # empty = not confirmed comparable
        last = run("05", p)["metas"][0]
        self.assertEqual((last["mínimo"], last["máximo"]), (8, 10))
        self.assertEqual(last["avaliação"], "revisar perímetro")


class TestRevisions(unittest.TestCase):
    def events(self):
        return [dict(date="2025-05-02", house="A", analyst="1", event="estimate", value=115, source="A1"),
                dict(date="2025-05-02", house="B", analyst="2", event="estimate", value=85, source="B1"),
                dict(date="2025-09-01", house="A", analyst="1", event="withdraw", source="A sai"),
                dict(date="2025-09-01", house="A", analyst="3", event="estimate", value=100, source="A novo"),
                dict(date="2026-03-02", event="actual", value=109, source="DFP")]

    def test_analyst_swap_is_composition_not_revision(self):
        p = dict(sample("09"), events=self.events())
        r = run("09", p)
        # Only B is in both cuts and B did not move: paired revision 0.
        # Consensus 100 → (100 + 85)/2 = 92.5, so the −7.5 is all composition.
        self.assertEqual((r["pareados"], r["revisão_pareada"]), (1, 0))
        self.assertAlmostEqual(r["mudança_total"], -7.5)
        self.assertAlmostEqual(r["efeito_composição"], -7.5)
        self.assertAlmostEqual(r["viés_do_grupo"], 92.5-109)
        groups = {(x["casa"], x["analista"]): x["grupo"] for x in r["analistas"]}
        self.assertEqual(groups, {("A", "1"): "saída", ("A", "3"): "entrada", ("B", "2"): "pareado"})
        self.assertEqual([e["data"] for e in r["episódios"]], ["2025-05-02"]*2+["2025-09-01"]*2)

    def test_restatement_is_validated_and_ignored(self):
        p = dict(sample("09"), events=self.events()+[dict(date="2026-03-06", event="actual", source="Reapresentação")])
        with self.assertRaisesRegex(ValueError, "value"):
            run("09", p)
        p["events"][-1]["value"] = 90
        r = run("09", p)
        self.assertEqual(r["primeiro_resultado"], {"data": "2026-03-02", "realizado": 109, "fonte": "DFP"})
        self.assertEqual(r["republicações_ignoradas"], 1)


class TestPeers(unittest.TestCase):
    def test_hand_computed_bridge_and_losses(self):
        r = run("12", sample("12"))
        # Start E/P: DEMO3 1.8/20 = .09, B .10, C .05 → DEMO3 beats C, ties itself: (1 + .5)/3 = 50.
        # Price: DEMO3 1.8/25 = .072 still between → 50. EPS: DEMO3 3/25 = .12 beats both → 2.5/3.
        # Universe: C leaves, D enters with a loss (excluded) → {DEMO3, B}: 1.5/2 = 75.
        # Reclassification: B moves to Comércio → DEMO3 alone → 50.
        steps = [x["percentil_lucro_preço"] for x in r["ponte"]]
        for got, want in zip(steps, [50, 50, 250/3, 75, 50]):
            self.assertAlmostEqual(got, want)
        self.assertEqual((r["percentil_inicial"], r["percentil_final"], r["variação_pp"]), (50, 50, 0))
        self.assertAlmostEqual(r["resíduo_pp"], 0)
        self.assertEqual([x["n"] for x in r["ponte"]], [3, 3, 3, 3, 2])
        self.assertEqual((r["n_final"], r["prejuízos_excluídos_final"]), (2, 1))
        self.assertEqual(r["ponte"][3]["excluídos"], 1)


class TestOperatingBridge(unittest.TestCase):
    def test_reconciliation_flags_and_residual(self):
        p = sample("14")
        r = run("14", p)
        end = r["conciliação"][1]
        # 11×10×1.05 + 5×9 = 160.5 against 161; EBIT 115.5×.21 + 45×.11 = 29.205 against 29.25.
        self.assertAlmostEqual(end["resíduo_receita"], .5)
        self.assertAlmostEqual(end["resíduo_ebit"], .045)
        self.assertTrue(r["segmentos_reconciliam"])  # .5 ≤ .5% × 161 = .805
        self.assertEqual(r["conciliação"][0]["resíduo_receita"], 0)
        self.assertAlmostEqual(r["valor_final"]-r["valor_inicial"], sum(x["efeito"] for x in r["ponte"]))
        self.assertAlmostEqual(r["resíduo_da_ponte"], 0)
        p["reconciliation_tolerance"] = .001  # .161 < .5
        r = run("14", p)
        self.assertFalse(r["segmentos_reconciliam"])
        self.assertEqual(r["conciliação"][1]["estado"], "não reconcilia, confira perímetro")

    def test_one_year_value_by_hand(self):
        p = sample("14")
        p["years"] = 1
        r = run("14", p)
        # Revenue 140 × 1.04 = 145.6, margin 24/140, tax 30%, D&A 4%, capex 5%, NWC 10% (year 0 at 10% of 140).
        rev = 145.6
        fcff = rev*24/140*.7 + rev*.04 - rev*.05 - (rev*.10-14)
        ev = fcff/1.12 + fcff*1.03/(.12-.03)/1.12
        self.assertAlmostEqual(r["valor_inicial"], (ev-30)/10)

    def test_many_solutions_for_one_price(self):
        r = run("14", sample("14"))
        viable = [x for x in r["soluções"] if x["margem_0_a_100"]]
        self.assertEqual(r["soluções_compatíveis"], len(viable))
        self.assertGreater(len(viable), 1)
        margins = [x["margem_implícita"] for x in viable]
        self.assertEqual(margins, sorted(margins, reverse=True))  # more growth needs less margin
        for x in viable:
            self.assertAlmostEqual(x["preço_recalculado"], 18)


class TestCovenants(unittest.TestCase):
    def test_reproduces_published_test(self):
        r = run("16", sample("16"))
        # (300 − 25) / (95 + 5 leasing) = 2.75, the ratio published in the ITR.
        published = r["testes"][0]
        self.assertEqual((published["razão"], published["publicado"], published["diferença_publicada"]), (2.75, 2.75, 0))
        self.assertTrue(r["reproduz_publicado"])
        self.assertEqual(r["estado"], "dentro")
        # Stress: 20% of the 100 due in 365 days is paid with cash (net debt unchanged at 275);
        # EBITDA 95 × .85 + 5 = 85.75 → 3.2070 against 3.1.
        stress = r["testes"][1]
        self.assertAlmostEqual(stress["razão"], 275/85.75)
        self.assertAlmostEqual(stress["folga"], 3.1-275/85.75)
        self.assertEqual(r["estado_estresse"], "fora")

    def test_interest_cover_stress_by_hand(self):
        p = sample("16")
        p["clauses"][1].update(formula="interest_cover", limit=2)
        r = run("16", p)
        # Published: 100 / 34. Stress: 85.75 / (34 + 180 × 75bp + 100 × 80% × 60bp) = 85.75 / 35.83.
        self.assertAlmostEqual(r["testes"][0]["razão"], 100/34)
        self.assertAlmostEqual(r["testes"][1]["razão"], 85.75/35.83)
        self.assertEqual(r["testes"][1]["sentido"], "mínimo")

    def test_amendment_never_rewrites_an_earlier_test(self):
        p = sample("16")
        p["tested"] = "2025-12-31"
        p["financials"].append(dict(date="2026-02-20", tested="2025-12-31", ebitda=90, cash=20, debt=290, interest=30,
                                    floating=170, published_ratio=2.87, published_id="DEMO-D1", source="DFP"))
        p["adjustments"].append(dict(date="2026-02-20", tested="2025-12-31", code="leasing", field="ebitda",
                                     value=4, source="Nota 8 DFP"))
        r = run("16", p)
        # Amendment of 2026-02-10 (limit 3.1) is later than the test: rule of 2024 (limit 3) applies.
        self.assertEqual(r["testes"][0]["limite"], 3)
        self.assertEqual([x["motivo"] for x in r["posteriores_ao_teste"]], ["vigência posterior ao teste"])
        # (290 − 20) / (90 + 4) = 2.8723 ≈ 2.87 published (two decimals).
        self.assertAlmostEqual(r["testes"][0]["razão"], 270/94)
        self.assertTrue(r["reproduz_publicado"])

    def test_retroactive_amendment_published_after_test_is_ignored(self):
        p = sample("16")
        p["clauses"][1].update(date="2026-04-20", formula="debt_ebitda", limit=2)
        r = run("16", p)
        self.assertEqual((r["testes"][0]["fórmula"], r["testes"][0]["razão"]), ("net_debt_ebitda", 2.75))
        self.assertEqual(r["posteriores_ao_teste"][0]["motivo"], "publicado depois do teste")

    def test_missing_adjustment_is_indeterminate_and_blank_means_none(self):
        p = sample("16")
        p["adjustments"] = []
        r = run("16", p)
        self.assertEqual((r["estado"], r["testes"][0]["razão"]), ("indeterminado", None))
        self.assertIsNone(r["reproduz_publicado"])
        p["clauses"][1]["required"] = ""
        r = run("16", p)
        self.assertAlmostEqual(r["testes"][0]["razão"], 275/95)
        self.assertFalse(r["reproduz_publicado"])

    def test_published_ratio_belongs_to_the_report(self):
        p = sample("16")
        p["clauses"][0]["published_ratio"] = 2.75
        with self.assertRaisesRegex(ValueError, "financials"):
            run("16", p)
        p = sample("16")
        p["clauses"][1]["id"] = "DEMO-D2"
        p["financials"][0]["published_id"] = ""
        with self.assertRaisesRegex(ValueError, "published_id"):
            run("16", p)


class TestMergers(unittest.TestCase):
    def test_mixed_consideration_components(self):
        r = run("20", sample("20"))
        # R$ 4 + 0.5 × 20 − 0.20 adjustment + 0.50 dividend = 14.30 per target share.
        self.assertEqual((r["dinheiro"], r["parcela_em_ações"], r["ajuste"], r["dividendo"]), (4, 10, -.2, .5))
        self.assertAlmostEqual(r["contraprestação_a_mercado"], 14.3)
        self.assertAlmostEqual(r["spread_bruto"], 14.3/14-1)
        close = r["cenários"][0]
        self.assertAlmostEqual(close["valor"], 4+.5*21-.2+.5)
        days = (date(2026, 7, 1)-date(2026, 3, 30)).days
        self.assertAlmostEqual(close["retorno_anualizado"], (14.8/14)**(365/days)-1)

    def test_amendment_keeps_terms_it_leaves_blank(self):
        p = sample("20")
        p["events"].append(dict(date="2026-03-28", event="amend", cash=5, ratio="", adjustment="", dividend="",
                                expected_date="", source="RI §3", quote="Parcela em dinheiro sobe para R$ 5."))
        r = run("20", p)
        self.assertAlmostEqual(r["contraprestação_a_mercado"], 5+.5*20-.2+.5)
        self.assertEqual(r["conclusão_prevista"], "2026-07-01")
        self.assertEqual(r["termos_vigentes_desde"], "2026-03-28")

    def test_scenarios_are_versioned(self):
        p = sample("20")
        p["scenarios"].insert(0, dict(date="2026-03-20", case="close", resolution="2026-06-15", buyer_price=20,
                                      note="Primeira versão"))
        r = run("20", p)
        self.assertEqual([(v["versão"], v["situação"]) for v in r["versões_de_cenário"] if v["hipótese"] == "close"],
                         [("2026-03-20", "substituída"), ("2026-03-31", "vigente")])
        p["events"].append(dict(date="2026-03-25", event="amend", cash=4.5, source="RI", quote="Novo valor."))
        r = run("20", p)
        self.assertEqual(r["versões_de_cenário"][0]["situação"], "termos anteriores")

    def test_expired_scenario_does_not_break_the_run(self):
        p = sample("20")
        p["as_of"] = "2026-06-15"
        r = run("20", p)
        states = {x["hipótese"]: x["estado"] for x in r["cenários"]}
        self.assertEqual(states, {"close": "vigente", "delay": "vigente", "break": "data vencida, atualize a hipótese"})


class TestOfferings(unittest.TestCase):
    def test_funnel_and_curve_denominators(self):
        p = sample("21")
        p["events"] += [
            dict(id="C", ticker="C", date="2026-03-01", event="file", type="IPO", low=20, high=24, managers="B",
                 source="Aviso C"),
            dict(id="C", date="2026-03-20", event="price", price=25, extra_shares=0, lockup_days=90, source="Anúncio C"),
            dict(id="C", date="2026-03-23", event="debut", close=24, adjusted_close=24, benchmark=200, source="Bolsa C"),
            dict(id="OLD", ticker="OLD", date="2025-11-01", event="file", type="IPO", low=5, high=6, managers="B",
                 source="Aviso 2025")]
        p["prices"].append(dict(id="C", session=1, date="2026-03-24", adjusted_close=24.48, benchmark=202, source="Série"))
        r = run("21", p)
        # 2026 cohort: A (debut), B (withdrawn), C (debut); OLD filed in 2025 stays out.
        self.assertEqual((r["ofertas"], r["retiradas"], r["estreias"], r["em_andamento"]), (3, 1, 2, 0))
        self.assertAlmostEqual(r["taxa_de_retirada"], 1/3)
        # Session 1: A 13.25/12.5 − 1 − (102/100 − 1) = .04; C 24.48/24 − 1 − (202/200 − 1) = .01.
        first, second = r["curva"]
        self.assertEqual((first["observações"], first["estreias"]), (2, 2))
        self.assertAlmostEqual(first["excesso_médio"], (.04+.01)/2)
        self.assertEqual((second["observações"], second["estreias"]), (1, 2))
        deals = {d["id"]: d for d in r["negócios"]}
        self.assertAlmostEqual(deals["A"]["retorno_estreia"], 13/12-1)  # unadjusted close over offer price
        self.assertEqual(deals["C"]["preço_vs_faixa"], "acima")
        self.assertEqual(deals["B"]["fonte_retirada"], "Comunicado B")
        self.assertEqual(len({tuple(d) for d in r["negócios"]}), 1)  # same columns for every deal

    def test_unknown_price_id_is_an_error(self):
        p = sample("21")
        p["prices"].append(dict(p["prices"][-1], id="ZZ", date="2026-02-09", session=3))
        with self.assertRaisesRegex(ValueError, "ZZ"):
            run("21", p)


class TestCreditReturn(unittest.TestCase):
    def test_amortising_debenture_flow_is_rebuilt(self):
        p = sample("22")
        r = run("22", p)
        bond = r["títulos"][0]
        self.assertTrue(bond["fluxo_conferido"])
        self.assertEqual(bond["conferência_fluxo"], "conferido")
        self.assertAlmostEqual(bond["saldo_não_amortizado"], 0)
        # Coupon 2 = remaining 75 × (1.12^(DU/252) − 1) between the two payment dates.
        du = business_days(date(2026, 7, 6), date(2027, 1, 5))
        self.assertAlmostEqual(r["fluxos"][1]["juros_reconstruído"], 75*(1.12**(du/252)-1))
        p["cashflows"][1]["coupon"] += .01
        self.assertEqual(run("22", p)["títulos"][0]["conferência_fluxo"], "divergente")
        p = sample("22")
        p["cashflows"][1]["principal"] = 65  # 10 never amortised
        self.assertAlmostEqual(run("22", p)["títulos"][0]["saldo_não_amortizado"], 10)
        p["instruments"][0]["indexer"] = "CDI"
        self.assertEqual(run("22", p)["títulos"][0]["conferência_fluxo"], "indisponível fora do pré")

    def test_attribution_adds_up_with_published_residual(self):
        r = run("22", sample("22"))
        for bond in r["títulos"]:
            parts = sum(bond[k] for k in ("carregamento", "rolagem", "curva", "spread", "crédito", "resíduo"))
            self.assertAlmostEqual(parts, bond["retorno"], places=12)
            self.assertAlmostEqual(bond["resíduo"], 0, places=12)

    def test_flat_curve_return_is_pure_carry(self):
        p = sample("22")
        p["curve"] = [dict(du=0, start_rate=.1, end_rate=.1), dict(du=300, start_rate=.1, end_rate=.1)]
        p["instruments"] = [dict(p["instruments"][0], id="Z", spread_start_bp=0, spread_end_bp=0, face="",
                                 coupon_rate="", accrual_start="")]
        p["reference"] = "Z"
        p["cashflows"] = [dict(id="Z", date="2027-01-05", coupon=0, principal=100, loss=0)]
        bond = run("22", p)["títulos"][0]
        # Zero coupon at a flat 10%: (1.1)^(DU elapsed/252) − 1, all of it carry.
        elapsed = business_days(date(2026, 1, 5), date(2026, 7, 6))
        self.assertAlmostEqual(bond["retorno"], 1.1**(elapsed/252)-1)
        self.assertAlmostEqual(bond["carregamento"], bond["retorno"])
        self.assertEqual(bond["conferência_fluxo"], "não pedida")

    def test_rate_near_minus_100_percent_is_a_value_error(self):
        p = sample("22")
        p["instruments"][0].update(spread_start_bp=-4999)
        p["curve"] = [dict(du=0, start_rate=-.5, end_rate=-.5), dict(du=30000, start_rate=-.5, end_rate=-.5)]
        p["cashflows"][1]["date"] = "2120-01-05"
        with self.assertRaisesRegex(ValueError, "faixa numérica"):
            run("22", p)


class TestImportAdapters(unittest.TestCase):
    URL = "https://www.sec.gov/Archives/example.txt"

    def test_bad_cache_stamp_and_host(self):
        with patch.object(adapters.store, "kv_get", return_value="[1, 2]"):
            with self.assertRaisesRegex(ValueError, "cache"):
                lab.import_data("16", dict(url=self.URL, as_of="2026-02-10"))
        with patch.object(adapters.store, "kv_get") as kv:
            with self.assertRaises(ValueError):
                lab.import_data("05", dict(url="https://example.com/x.txt", as_of="2026-02-10"))
            kv.assert_not_called()
        for bad in ([], "x"):
            with self.assertRaises(ValueError):
                lab.import_data("05", bad)
        with self.assertRaises(ValueError):
            lab.import_data("12", {})

    def test_candidates_need_confirmation(self):
        blob = "Projetamos margem entre 7 e 9%.".encode()
        sha = hashlib.sha256(blob).hexdigest()
        stamp = json.dumps(dict(url=self.URL, sha256=sha, kind="txt", fetched_at="2026-01-09T12:00:00Z"))
        with tempfile.TemporaryDirectory(dir=_TMP) as tmp, patch.object(adapters.config, "DATA_DIR", Path(tmp)), \
                patch.object(adapters.store, "kv_get", return_value=stamp):
            (Path(tmp)/"docs").mkdir()
            (Path(tmp)/"docs"/f"{sha}.txt").write_bytes(blob)
            hit = lab.import_data("05", dict(url=self.URL, as_of="2026-02-10"))["candidates"][0]
        self.assertIs(hit["confirmed"], False)
        self.assertEqual((hit["date"], hit["speaker"]), ("2026-01-09", ""))  # capture date, no invented speaker

    def test_est_without_cvm_tables_imports_no_actual(self):
        params = dict(start="2025-06-15", as_of="2026-03-31", ticker="DEMO3", period="2025", metric="receita")
        trail = [dict(source="A", id=1, currency="BRL", value=2000, as_of="2025-05-01", created_at="2025-06-01",
                      supersedes_id=None, deleted=0)]

        def one(sql, args=()):
            return {"x": 1} if "sqlite_master" in sql and args == ("estimate",) else None
        with patch.object(adapters.store, "one", side_effect=one), patch.object(adapters.store, "rows", return_value=trail), \
                patch.object(adapters.estimates, "_db_facts") as facts:
            imported = lab.import_data("09", params)
            facts.assert_not_called()
        self.assertEqual([e["event"] for e in imported["events"]], ["estimate"])
        self.assertIn("resultado não importado", imported["source_note"])
        self.assertEqual(run("09", imported)["primeiro_resultado"], None)

    def test_est_without_table_is_a_value_error(self):
        params = dict(start="2025-06-15", as_of="2026-03-31", ticker="DEMO3", period="2025", metric="receita")
        with patch.object(adapters.store, "one", return_value=None), patch.object(adapters.store, "rows") as rows:
            with self.assertRaisesRegex(ValueError, "EST"):
                lab.import_data("09", params)
            rows.assert_not_called()


if __name__ == "__main__":
    unittest.main()
