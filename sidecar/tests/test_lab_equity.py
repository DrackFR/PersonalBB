from _isolation import TMP as _TMP  # noqa: F401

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
    return lab.TOOLS[tool]["run"](payload)


class TestResearch(unittest.TestCase):
    def test_examples_are_pure_and_serializable(self):
        self.assertEqual(set(lab.TOOLS), {"05", "09", "12", "14", "16", "20", "21", "22"})
        for code in lab.TOOLS:
            with self.subTest(tool=code):
                p = sample(code)
                r = run(code, p)
                self.assertEqual(r, run(code, p))
                self.assertEqual(p, sample(code))
                self.assertEqual(r, json.loads(json.dumps(r, allow_nan=False)))
                with self.assertRaises(ValueError):
                    run(code, {})

    def test_guidance_before_and_after_revision(self):
        p = sample("05")
        first = run("05", dict(p, as_of="2025-02-10"))
        self.assertEqual(len(first["histórico"]), 1)
        self.assertEqual(first["metas"][0]["mínimo"], 8)
        self.assertEqual(first["metas"][0]["máximo"], 10)
        self.assertEqual(first["alertas"], [])
        now = run("05", p)
        self.assertAlmostEqual(now["metas"][0]["desvio_da_faixa"], -.2)
        self.assertEqual(now["metas"][0]["mínimo"], 7)
        self.assertEqual(len(now["alertas"]), 2)
        self.assertTrue(all(r["fonte"] and r["trecho"] for r in now["histórico"]))

    def test_withdrawal_is_not_inaccuracy(self):
        p = sample("05")
        p["events"][1] = dict(p["events"][1], event="confirm", low=8, high=10)
        p["events"][-1]["event"] = "withdraw"
        now = run("05", p)
        record = now["metas"][0]
        self.assertIsNone(record["desvio_da_faixa"])
        self.assertIsNone(record["realizado"])
        self.assertEqual(record["avaliação"], "retirada")
        self.assertEqual(len(now["alertas"]), 1)
        p["events"][-1]["event"] = "actual"
        p["events"][-1]["comparable"] = False
        self.assertIsNone(run("05", p)["metas"][0]["desvio_da_faixa"])

    def test_ambiguity_and_stale_scope(self):
        p = sample("05")
        p["events"][1]["unit"] = "BRL"
        with self.assertRaises(ValueError):
            run("05", p)
        p = sample("05")
        for phrase in ("estimamos 80%", "entre 2% e 5% e entre 4% e 8%", "de 8 a 9 bilhões"):
            with self.subTest(phrase=phrase), self.assertRaises(ValueError):
                p["events"][0]["quote"] = phrase
                run("05", p)

    def test_paired_composition_exit_and_initial_result(self):
        p = sample("09")
        del p["events"][3]
        p["events"].append(dict(date="2026-03-04", event="actual", value=2, source="republicado"))
        r = run("09", p)
        self.assertEqual(r["revisão_pareada"], 0)
        self.assertEqual(r["mudança_total"], 15)
        self.assertEqual(r["efeito_composição"], 15)
        self.assertEqual(r["viés_do_grupo"], 6)
        self.assertEqual(r["pareados"], 1)
        self.assertEqual(r["primeiro_resultado"]["realizado"], 109)

    def test_no_match_not_zero(self):
        p = sample("09")
        p["events"][3].update(analyst="novo")
        p["events"].append(dict(p["events"][2], house="A", analyst="1"))
        self.assertIsNone(run("09", p)["revisão_pareada"])

    def test_same_day_disclosure_and_mixed_scope(self):
        p = sample("09")
        p["events"][3]["date"] = p["events"][4]["date"]
        self.assertEqual(run("09", p)["revisão_pareada"], 0)
        p["events"][2]["segment"] = "outro"
        with self.assertRaises(ValueError):
            run("09", p)

    def test_universe_only(self):
        p = sample("12")
        old = p["observations"][:3]
        new = [dict(r, date=p["as_of"]) for r in old]
        new[2]["member"] = False
        new.append(dict(new[1], ticker="D", eps=5))
        p["observations"] = old+new
        result = run("12", p)["ponte"]
        self.assertEqual([r["contribuição_pp"] for r in result[1:] if r["efeito"] != "universo"], [0, 0, 0])
        self.assertNotEqual(result[3]["contribuição_pp"], 0)
        self.assertAlmostEqual(result[-1]["percentil_lucro_preço"]-result[0]["percentil_lucro_preço"],
                               result[3]["contribuição_pp"])

    def test_losses_and_missing_snapshot(self):
        p = sample("12")
        r = run("12", p)
        self.assertEqual(r["ponte"][-1]["excluídos"], 1)
        p["observations"][3]["eps"] = 0
        self.assertIsNone(run("12", p)["ponte"][-1]["percentil_lucro_preço"])
        del p["observations"][3]
        with self.assertRaisesRegex(ValueError, "fotografia"):
            run("12", p)

    def test_operating_bridge_solutions_and_reconciliation(self):
        p = sample("14")
        r = run("14", p)
        self.assertAlmostEqual(r["resíduo_da_ponte"], 0)
        for rec in r["conciliação"]:
            self.assertAlmostEqual(rec["receita_segmentos"]+rec["resíduo_receita"], rec["receita_publicada"])
            self.assertAlmostEqual(rec["ebit_segmentos"]+rec["resíduo_ebit"], rec["ebit_publicado"])
        self.assertNotEqual(r["conciliação"][-1]["resíduo_receita"], 0)
        self.assertEqual(len({q["margem_implícita"] for q in r["soluções"]}), 3)
        for answer in r["soluções"]:
            self.assertAlmostEqual(answer["preço_recalculado"], p["market_price"])
        self.assertEqual(len(r["projeções"]), p["years"])
        p["models"][1]["wacc"] = .03
        with self.assertRaises(ValueError):
            run("14", p)

    def test_consensus_not_from_future(self):
        p = sample("14")
        p["consensus_date"] = "2030-03-01"
        with self.assertRaises(ValueError):
            run("14", p)

    def test_covenant_historical_and_missing(self):
        p = sample("16")
        result = run("16", p)
        self.assertEqual(result["testes"][0]["razão"], 2.75)
        self.assertEqual(result["testes"][0]["diferença_publicada"], 0)
        self.assertEqual(result["testes"][1]["estado"], "fora")
        p["clauses"][1]["date"] = "2026-04-10"
        self.assertEqual(run("16", p)["testes"][0]["limite"], 3)
        p["adjustments"][0]["date"] = "2026-05-20"
        rec = run("16", p)["testes"][0]
        self.assertEqual(rec["estado"], "indeterminado")
        self.assertIsNone(rec["razão"])

    def test_review_and_cash_shortfall(self):
        p = sample("16")
        p["clauses"][1].update(formula="interest_cover", confirmed=False)
        self.assertIsNone(run("16", p)["testes"][0]["razão"])
        p["clauses"][1]["confirmed"] = True
        p["refinance"] = 0
        result = run("16", p)
        self.assertAlmostEqual(result["testes"][0]["razão"], 100/34)
        self.assertEqual(result["lacuna_caixa"], 75)
        self.assertEqual(result["testes"][1]["estado"], "indeterminado")

    def test_deal_revision_and_scenarios(self):
        p = sample("20")
        before = run("20", p)
        self.assertAlmostEqual(before["contraprestação_a_mercado"], 14.3)
        self.assertEqual([r["hipótese"] for r in before["cenários"]], ["close", "delay", "break"])
        self.assertEqual(before["cenários"][2]["valor"], 10)
        p["events"].append(dict(p["events"][0], date="2026-04-01", event="amend", cash=6))
        self.assertEqual(run("20", p), before)
        p["as_of"] = "2026-04-02"
        after = run("20", p)
        self.assertAlmostEqual(after["contraprestação_a_mercado"], 16.3)
        self.assertTrue(all("estado" in x for x in after["cenários"]))
        p["events"].append(dict(p["events"][0], date="2026-04-02", event="break"))
        self.assertEqual(run("20", p)["cenários"], [])

    def test_offering_denominators(self):
        p = sample("21")
        r = run("21", p)
        self.assertEqual((r["ofertas"], r["retiradas"], r["estreias"]), (2, 1, 1))
        self.assertEqual(r["curva"][0]["observações"], 1)
        self.assertAlmostEqual(r["curva"][0]["excesso_médio"], .04)
        self.assertEqual(len(r["retornos"]), 2)
        p["as_of"] = "2026-02-03"
        self.assertEqual(run("21", p)["curva"], [])
        p["as_of"] = "2026-03-31"
        p["prices"].append(dict(p["prices"][-1], id="B"))
        with self.assertRaises(ValueError):
            run("21", p)

    def test_debenture_duration_and_amortization(self):
        p = sample("22")
        for node in p["curve"]:
            node["start_rate"] = node["end_rate"] = .10
        p["instruments"][0].update(spread_start_bp=0, spread_end_bp=0)
        p["cashflows"][1]["loss"] = 10
        t0, t1, t2 = map(date.fromisoformat, [p["start"], p["as_of"], p["cashflows"][1]["date"]])
        first = p["cashflows"][0]["coupon"]+25  # paid on the horizon date: cash, not reinvested
        last = p["cashflows"][1]["coupon"]+75   # 10 of it lost in a credit event
        pv = first/1.1**(business_days(t0, t1)/252) + last/1.1**(business_days(t0, t2)/252)
        terminal = (last-10)/1.1**(business_days(t1, t2)/252)
        r = run("22", p)["títulos"][0]
        self.assertAlmostEqual(r["PU_inicial"], pv)
        self.assertAlmostEqual(r["PU_final"], terminal)
        self.assertAlmostEqual(r["caixa"], first)
        self.assertAlmostEqual(r["retorno"], (terminal+first)/pv-1)
        self.assertLess(r["crédito"], 0)
        for key in ("rolagem", "curva", "spread", "resíduo"):
            self.assertAlmostEqual(r[key], 0)

    def test_rate_age_and_noncomparable(self):
        p = sample("22")
        p["instruments"][1].update(indexer="CDI", quote_date="2026-01-02")
        r = run("22", p)["títulos"][1]
        self.assertLess(r["spread"], 0)
        self.assertLess(r["curva"], 0)
        self.assertAlmostEqual(r["resíduo"], 0)
        self.assertEqual(r["idade_dias"], 3)
        self.assertIsNone(r["excesso"])
        p["curve"][1]["du"] = 2
        with self.assertRaisesRegex(ValueError, "Curva"):
            run("22", p)

    def test_csv_numbers_and_bad_types(self):
        p = sample("20")
        p["events"][0]["ratio"] = "0.5"
        self.assertAlmostEqual(run("20", p)["contraprestação_a_mercado"], 14.3)
        for invalid in (float("nan"), "inf", False, {}, 10**400):
            p["events"][0]["ratio"] = invalid
            with self.assertRaises(ValueError):
                run("20", p)


class TestResearchImports(unittest.TestCase):
    def test_document_candidates_cache_only(self):
        url = "https://www.sec.gov/Archives/example.txt"
        blob = "Projetamos margem entre 7 e 9%. O covenant de juros será mantido.".encode()
        sha = hashlib.sha256(blob).hexdigest()
        stamp = json.dumps(dict(url=url, sha256=sha, kind="txt", fetched_at="2026-01-09T12:00:00Z"))
        with tempfile.TemporaryDirectory(dir=_TMP) as tmp, patch.object(adapters.config, "DATA_DIR", Path(tmp)), \
                patch.object(adapters.store, "kv_get", return_value=stamp), patch.object(adapters.docviewer, "_download") as fetch:
            folder = Path(tmp)/"docs"
            folder.mkdir()
            (folder/f"{sha}.txt").write_bytes(blob)
            for code in ("05", "16"):
                result = lab.import_data(code, dict(url=url, as_of="2026-02-10"))
                self.assertEqual(result["document_hash"], sha)
                self.assertIn("covenant", result["candidates"][0]["quote"])
                self.assertEqual(result["candidates"][0]["source"], url)
            with self.assertRaisesRegex(ValueError, "após"):
                lab.import_data("05", dict(url=url, as_of="2026-01-01"))
            (folder/f"{sha}.txt").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "hash"):
                lab.import_data("05", dict(url=url, as_of="2026-01-15"))
            fetch.assert_not_called()

    def test_est_import_filters_backfills_and_cvm_restatements(self):
        params = dict(start="2025-06-15", as_of="2026-03-31", ticker="DEMO3", period="2025", metric="receita")
        est = dict(source="A", id=1, currency="BRL", value=2000, as_of="2025-05-01", created_at="2025-06-01",
                   supersedes_id=None, deleted=0)
        trail = [est, dict(est, id=2, supersedes_id=1, created_at="2026-03-15", value=1900)]
        fact = dict(doc="DFP", dt_refer="2025-12-31", versao=1, ordem="ÚLTIMO", dt_ini="2025-01-01", dt_fim="2025-12-31",
                    cd_conta="3.01", value=2.1, escala="MIL", available_at="2026-03-01")
        with patch.object(adapters.store, "one", return_value={"cd_cvm": "1234"}), \
                patch.object(adapters.store, "rows", return_value=trail), \
                patch.object(adapters.estimates, "_db_facts", return_value=[fact, dict(fact, versao=2, value=1.5)]):
            imported = lab.import_data("09", params)
            self.assertEqual(imported["events"][0]["date"], "2025-06-01")
            result = run("09", imported)
            self.assertEqual(result["primeiro_resultado"]["realizado"], 2100)
            self.assertEqual(result["viés_do_grupo"], -100)
