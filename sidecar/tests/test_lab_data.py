from _isolation import TMP as _TMP

import base64
from copy import deepcopy
import json
import unittest

from personalbb_worker import lab_data as lab


def sample(tool):
    return deepcopy(lab.TOOLS[tool]["example"])


def run(tool, data):
    return lab.TOOLS[tool]["run"](data)


SIADE = ("Mes_Ano;Ferrovia;Mercadoria_ANTT;Estacao_Origem;UF_Origem;Estacao_Destino;UF_Destino;TU;TKU\n"
         "01/2026;F1;Soja;A;MT;B;SP;1.000;750.000\n")
ANP = "Mês/Ano;Campo;Óleo;Condensado;Gás Associado\n1/2026;A;30.000,00;1.000,00;0\n"


class Examples(unittest.TestCase):
    def test_pure_json(self):
        for tool in lab.TOOLS:
            with self.subTest(tool=tool):
                data = sample(tool)
                result = run(tool, data)
                self.assertEqual(sample(tool), data)
                self.assertEqual(run(tool, data), result)
                json.dumps(result, allow_nan=False)
                with self.assertRaises(ValueError):
                    run(tool, {})


class Forecasts(unittest.TestCase):
    def test_frozen_until_release(self):
        p = sample("04")
        actual = run("04", p)
        p["observations"][0].update(actual=None, released="")
        before = run("04", p)
        self.assertEqual(before["comparison"], [])
        self.assertEqual(actual["forecasts"][0]["sha256"], before["forecasts"][0]["sha256"])
        self.assertEqual(actual["forecasts"][0]["forecast"], 106)
        by_source = {r["source"]: r for r in actual["comparison"]}
        self.assertEqual(by_source["índice setorial"]["reduction"], 4)
        self.assertEqual(by_source["tráfego"]["without_mae"], 3)
        self.assertEqual(actual["comparison"][0]["cost"], 5)

    def test_late_and_paired(self):
        p = sample("04")
        p["signals"][0]["received"] = "2026-06-01T00:00Z"
        p["observations"].append(dict(p["observations"][0], id="B", period="T2", actual=120, consensus=None))
        out = run("04", p)
        self.assertEqual(out["sources"][0]["status"], "explicativa")
        self.assertEqual(out["forecasts"][0]["forecast"], 102)
        all_sources = out["comparison"][0]
        self.assertEqual(all_sources["mae"], 12.5)
        self.assertEqual(all_sources["consensus_mae"], 4)
        self.assertEqual(all_sources["consensus_model_mae"], 5)
        self.assertEqual(all_sources["consensus_n"], 1)
        self.assertEqual(out["comparison"][1]["coverage"], 0.5)
        self.assertIsNone(out["comparison"][2]["reduction"])
        p["observations"][0]["baseline_at"] = "2026-04-16T00:00Z"
        with self.assertRaises(ValueError):
            run("04", p)

    def test_next_session(self):
        p = sample("17")
        out = run("17", p)
        r = out["reactions"][0]
        self.assertTrue(r["next_session"])
        self.assertAlmostEqual(r["surprise_bp"], 15)
        self.assertAlmostEqual(r["reaction"], 10)
        self.assertTrue(r["first_trade"].startswith("2026-01-15T12:01"))
        self.assertTrue(out["changes"])
        p["news"][0]["at"] = "2026-01-15T07:55-03:00"
        self.assertEqual(run("17", p)["clean_windows"], [])
        p["news"] = []
        p["quotes"].pop()
        self.assertEqual(run("17", p)["clean_windows"], [])
        p["meetings"][0]["published"] = "2026-01-15T18:00"
        with self.assertRaises(ValueError):
            run("17", p)


class Physical(unittest.TestCase):
    def test_siade(self):
        p = sample("07")
        p["antt_csv"] = SIADE
        result = run("07", p)
        network = result["networks"][0]
        self.assertEqual(network["average_km"], 750)
        self.assertEqual(network["tu"], 1000)
        self.assertEqual(result["comparison"][0]["gap_tku"], 10000)
        self.assertEqual(result["comparison"][0]["status"], "explicativa")
        p["ownership"][0]["known"] = "2026-06-01"
        self.assertIsNone(run("07", p)["networks"][0]["company"])
        p["antt_csv"] += SIADE.splitlines()[1]
        with self.assertRaises(ValueError):
            run("07", p)

    def test_asset_union(self):
        p = sample("15")
        company = run("15", p)["companies"][0]
        self.assertAlmostEqual(company["low"], .07168)
        self.assertAlmostEqual(company["high"], .23168)
        self.assertEqual(company["represented"], .4)
        p["links"][0]["confirmed"] = False
        out = run("15", p)
        self.assertEqual(len(out["unconfirmed"]), 1)
        self.assertEqual(out["companies"][0]["low"], 0)
        p["links"].append(p["links"][1])
        with self.assertRaises(ValueError):
            run("15", p)

    def test_anp_and_transfer(self):
        p = sample("23")
        jan, jul = run("23", p)["monthly"]
        self.assertAlmostEqual(jan["attributable"], 6289.81)
        self.assertAlmostEqual(jul["attributable"], 3144.905)
        self.assertEqual(jan["comparable"], jul["comparable"])
        self.assertEqual(jul["operated"], 0)
        p["anp_csv"] = ANP
        self.assertEqual(run("23", p)["monthly"], [jan])
        p["stakes"].pop(0)
        row = run("23", p)["monthly"][0]
        self.assertIsNone(row["attributable"])
        self.assertIsNone(row["operated"])
        self.assertEqual(row["comparable"], jan["comparable"])

    def test_midmonth_and_overlap(self):
        p = sample("23")
        p["stakes"][0]["until"] = "2026-07-10"
        with self.assertRaises(ValueError):
            run("23", p)
        p["stakes"][1]["from"] = "2026-07-10"
        self.assertIsNone(run("23", p)["monthly"][1]["attributable"])


class Portfolio(unittest.TestCase):
    def test_same_flows(self):
        p = sample("13")
        r = run("13", p)
        self.assertAlmostEqual(r["books"][0]["value"], 1144.4)
        self.assertAlmostEqual(r["books"][-1]["value"], 1074)
        self.assertAlmostEqual(sum(e["total"] for e in r["attribution"]), r["difference"])
        self.assertAlmostEqual(r["residual"], 0)
        self.assertEqual(r["books"][0]["dividends"], 24)
        p["policy"][0]["known"] = "2026-01-06"
        with self.assertRaises(ValueError):
            run("13", p)

    def test_proxies(self):
        p = sample("13")
        p["prices"][0]["ticker"] = "ETF"
        with self.assertRaises(ValueError):
            run("13", p)
        p["proxies"][0]["until"] = "2026-01-06"
        self.assertEqual(run("13", p)["proxies_used"][0]["proxy"], "ETF")

    def test_no_double_counting(self):
        p = sample("19")
        r = run("19", p)
        a = r["pressure"][0]
        self.assertAlmostEqual(a["cash_first"], 15)
        self.assertAlmostEqual(a["proportional"], 31.5)
        self.assertAlmostEqual(a["low_days"], .15)
        self.assertAlmostEqual(a["high_days"], .315)
        p["holdings"][1].update(asset="FIC", is_fund=True, value=10)
        with self.assertRaises(ValueError):
            run("19", p)


class Statements(unittest.TestCase):
    def test_repeat_and_conflict(self):
        p = sample("28")
        p["statement"].append(dict(p["statement"][0]))
        out = run("28", p)
        self.assertEqual(out["duplicate_rows"], 1)
        self.assertEqual(out["balances"][0]["gap"], -5)
        self.assertEqual(out["balances"][1]["cost_gap"], 5)
        self.assertEqual(out["ledger_writes"], 0)
        p["statement"][-1]["amount"] = 600
        conflict = run("28", p)  # same id, other amount: listed for review, never merged or raised
        self.assertTrue(conflict["review"])
        self.assertIn("id repetido com dados diferentes no extrato", [d["status"] for d in conflict["differences"]])

    def test_snapshots(self):
        p = sample("28")
        p["statement"][0]["kind"] = "CASH"
        p["statement"][1]["kind"] = "POSITION"
        p["ledger"] = deepcopy(p["statement"])
        p["ledger"][1]["qty"] = 8
        out = run("28", p)
        self.assertEqual(out["balances"][0]["statement"], 500)
        self.assertEqual(out["balances"][1]["gap"], 2)

    def test_text_and_pdf(self):
        p = sample("28")
        p["statement_text"] = "nota explicativa\n1;05/01/2026;A;BRL;APORTE;-;0;0;500,00"
        p["ledger"].pop()
        self.assertTrue(run("28", p)["unparsed"])
        p["statement_text"] = ""
        pdf = (b"%PDF-1.4\n1 0 obj\n<</Type /Page /Contents 2 0 R>>\nendobj\n2 0 obj\n<<>>\nstream\n"
               b"BT 1 0 0 1 10 700 Tm (1 2026-01-05 A BRL DEPOSIT - 0 0 500) Tj ET\nendstream\nendobj\n%%EOF")
        p["pdf_base64"] = base64.b64encode(pdf).decode()
        result = run("28", p)
        self.assertFalse(result["review"])
        self.assertEqual(result["events"], 1)
        self.assertNotIn(p["pdf_base64"], json.dumps(result))
        p["pdf_base64"] = "!"
        with self.assertRaises(ValueError):
            run("28", p)
