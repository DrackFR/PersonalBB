"""MNA deal scanner: SEC form / 8-K item classification, parties from the EDGAR entity list, deal value parsing (fee
table, press release, per share), Portuguese keyword rules with accents, deal de-duplication and status (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import mna, store
from personalbb_worker.net import SourceError

TODAY = date.today()
D = lambda n: (TODAY - timedelta(days=n)).isoformat()  # noqa: E731

T_NAME = "SOUNDTHINKING, INC.  (SSTI)  (CIK 0001351636)"
A_NAME = "Transom Capital Fund IV, L.P.  (CIK 0001934933)"


def hit(adsh, form, names, filed, fname="main.htm", file_type=None, items=(), root=None):
    ciks = [n.split("CIK ")[1].rstrip(")") for n in names]
    return {"_id": f"{adsh}:{fname}", "_source": {
        "adsh": adsh, "form": form, "root_forms": [root or mna.root_form(form)], "display_names": names, "ciks": ciks,
        "file_date": filed, "file_type": file_type or form, "items": list(items)}}


def filing(adsh, form, names, filed, tag="forms", items=(), docs=None):
    f = mna.filings_from_hits([hit(adsh, form, names, filed, items=items)], tag)[adsh]
    if docs is not None:
        f["docs"] = docs
    return f


def ipe(proto, cd, company, cat, subject, filed, tipo="", especie=""):
    c = mna.classify_br(cat, tipo, especie, subject)
    assert c, subject
    return {"key": f"CVM:{proto}:1", "market": "BR", "filed": filed, "cd": cd, "company": company, "category": cat,
            "tipo": tipo, "especie": especie, "subject": subject, "version": "1",
            "link": f"https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?numProtocolo={proto}", "class": c}


class SecParsingTest(unittest.TestCase):
    def test_display_name(self):
        self.assertEqual(mna.parse_display_name(T_NAME), {"name": "SOUNDTHINKING, INC.", "tickers": ["SSTI"], "cik": 1351636})
        self.assertEqual(mna.parse_display_name("SHF Holdings, Inc.  (SHFS, SHFSW)  (CIK 0001854963)")["tickers"], ["SHFS", "SHFSW"])
        self.assertEqual(mna.parse_display_name(A_NAME), {"name": "Transom Capital Fund IV, L.P.", "tickers": [], "cik": 1934933})

    def test_hits_grouped_by_accession(self):
        hits = [hit("0001-26-1", "8-K", [T_NAME], D(2), "ex99.htm", "EX-99.1", items=["1.01", "9.01"]),
                hit("0001-26-1", "8-K", [T_NAME], D(2), "d8k.htm", "8-K", items=["1.01", "9.01"]),
                hit("0001-26-2", "SC TO-T/A", [T_NAME, A_NAME], D(1), root="SC TO-T")]
        fs = mna.filings_from_hits(hits, "merger")
        self.assertEqual(set(fs), {"0001-26-1", "0001-26-2"})
        self.assertEqual(fs["0001-26-1"]["docs"], {"ex99.htm": "EX-99.1", "d8k.htm": "8-K"})
        self.assertEqual(fs["0001-26-2"]["root"], "SC TO-T")
        self.assertEqual(mna.main_doc(fs["0001-26-1"]), "d8k.htm")
        self.assertEqual(mna.candidate_docs(fs["0001-26-1"]), ["ex99.htm", "d8k.htm"])
        self.assertTrue(mna.filing_link(fs["0001-26-2"]).startswith("https://www.sec.gov/Archives/edgar/data/1351636/0001262/"))

    def test_schedule_parties_subject_first(self):
        c = mna.classify_sec(filing("a1", "SC TO-T", [T_NAME, A_NAME], D(1)))
        self.assertEqual((c["type"], c["confidence"], c["status"]), ("tender_offer", "high", "pending"))
        self.assertEqual(c["target"]["cik"], 1351636)
        self.assertEqual([a["cik"] for a in c["acquirers"]], [1934933])
        c = mna.classify_sec(filing("a2", "DEFM14A", [T_NAME], D(1)))
        self.assertEqual((c["type"], c["target"]["cik"], c["acquirers"]), ("merger_proxy", 1351636, []))
        c = mna.classify_sec(filing("a3", "S-4", [A_NAME], D(1)))
        self.assertEqual((c["type"], c["target"], c["acquirers"][0]["cik"]), ("registration", None, 1934933))
        c = mna.classify_sec(filing("a4", "425", [T_NAME], D(1)))
        self.assertEqual((c["confidence"], c["party"]["cik"]), ("medium", 1351636))
        c = mna.classify_sec(filing("a5", "25-NSE", [T_NAME, "New York Stock Exchange  (CIK 0000876661)"], D(1)))
        self.assertEqual((c["status"], c["create"], c["acquirers"]), ("completed", False, []))

    def test_forms_that_need_wording(self):
        self.assertIsNone(mna.classify_sec(filing("b1", "SCHEDULE 13D", [T_NAME, A_NAME], D(1), tag="forms")))
        self.assertEqual(mna.classify_sec(filing("b2", "SCHEDULE 13D/A", [T_NAME, A_NAME], D(1), tag="activist"))["type"], "activist_13d")
        self.assertIsNone(mna.classify_sec(filing("b3", "SC TO-I", [T_NAME], D(1), tag="fees")))  # a buyback / fund repurchase
        self.assertEqual(mna.classify_sec(filing("b4", "SC TO-I", [T_NAME], D(1), tag="itender"))["type"], "issuer_tender")
        self.assertIsNone(mna.classify_sec(filing("b5", "10-Q", [T_NAME], D(1))))

    def test_8k_items(self):
        k = lambda items, tag="merger": mna.classify_8k(items, {tag})  # noqa: E731
        self.assertEqual(k(["1.01", "7.01", "9.01"])[:3], ("merger_agreement", "medium", "announced"))
        self.assertEqual(k(["1.01", "9.01"], "purchase")[0], "acquisition_agreement")
        self.assertEqual(k(["1.01", "2.03", "9.01"])[1], "low")                       # a credit agreement, probably
        self.assertEqual(k(["2.01", "3.01", "5.01", "9.01"])[:3], ("completion", "medium", "completed"))
        self.assertEqual(k(["1.02", "3.01"])[2], "completed")                         # credit line ended at closing
        self.assertEqual(k(["1.02", "8.01"])[:3], ("termination", "low", "terminated"))
        self.assertEqual(k(["5.07"])[:4], ("shareholder_vote", "medium", "pending", False))
        self.assertEqual(k(["8.01"])[3], False)                                       # attaches only
        self.assertIsNone(mna.classify_8k(["1.01"], {"forms"}))                         # no deal wording


class ValueParsingTest(unittest.TestCase):
    def test_fee_table(self):
        txt = ("Calculation of Filing Fee Tables Table 1: Transaction Valuation Proposed Maximum Aggregate Value of Transaction "
               "Fee Rate Amount of Filing Fee Fees to be Paid 1 $ 379,466,842.59 0.000087 $ 33,013.62 Fees Previously Paid "
               "Total Transaction Valuation: $ 379,466,842.59 Total Fees Due for Filing: $ 33,013.62")
        v = mna.parse_value_us(txt)
        self.assertEqual((v["kind"], v["amount"], v["currency"]), ("fee", 379466842.59, "USD"))

    def test_press_release_total_beats_per_share(self):
        txt = ("Penske Automotive Group Shareholders to Receive $212.00 Per Share in Cash. Under the terms of the merger "
               "agreement, holders will receive $212.00 per share in cash, valuing the Company at an enterprise value of "
               "approximately $16.1 billion.")
        v = mna.parse_value_us(txt)
        self.assertEqual((v["kind"], v["amount"]), ("total", 16_100_000_000))
        v = mna.parse_value_us("The aggregate amount paid by the Company with respect to the equity interests in SFE Group "
                               "pursuant to the Merger Agreement is approximately $452 million in cash")
        self.assertEqual(v["amount"], 452_000_000)
        self.assertEqual(mna.parse_value_us("for a purchase price of $850M in cash")["amount"], 850_000_000)

    def test_fees_and_financing_are_not_the_deal_value(self):
        txt = ("The Amendment increases the Company Termination Fee to approximately $149.1 million. The Amendment increases "
               "the merger consideration to $25.00 per share in cash.")
        v = mna.parse_value_us(txt)
        self.assertEqual((v["kind"], v["amount"]), ("per_share", 25.0))
        self.assertIsNone(mna.parse_value_us("Class A Common Stock, par value $0.20 per share; each whole warrant exercisable "
                                             "for one share at an exercise price of $11.50 per share"))
        self.assertIsNone(mna.parse_value_us("a private placement for an aggregate purchase price of approximately $30 million"))
        self.assertIsNone(mna.parse_value_us("Net income amounted to $1.8 million, equal to $0.04 per share"))
        self.assertIsNone(mna.parse_value_us(""))

    def test_brazilian_amounts(self):
        p = mna.parse_value_br
        self.assertEqual(p("Aquisição da Teki por R$ 1,2 bilhão")["amount"], 1_200_000_000)
        self.assertEqual(p("Venda de ativos por R$ 350 milhões")["amount"], 350_000_000)
        self.assertEqual(p("Venda de ativos por R$ 350 MILHÕES")["amount"], 350_000_000)
        self.assertEqual(p("Compra por R$ 12.345.678,90")["amount"], 12_345_678.90)
        self.assertEqual(p("valor de R$ 2 bi")["amount"], 2_000_000_000)
        v = p("aquisição por US$ 500 mi")
        self.assertEqual((v["amount"], v["currency"]), (500_000_000, "USD"))
        self.assertIsNone(p("Proventos de R$ 0,50 por ação"))
        self.assertIsNone(p("Aquisição da Teki"))


class BrazilKeywordsTest(unittest.TestCase):
    def c(self, subject, cat="Fato Relevante", tipo="", especie=""):
        return mna.classify_br(cat, tipo, especie, subject)

    def test_types_with_and_without_accents(self):
        cases = {
            "CONSUMAÇÃO DA INCORPORAÇÃO DE AÇÕES": ("incorporacao_acoes", "high", "completed"),
            "Incorporacão I-Systems": ("incorporacao", "high", "announced"),            # half-accented, as filed
            "Incorporacao da Alfa S.A.": ("incorporacao", "high", "announced"),
            "Fusão Yduqs e Afya - Atualização do Cronograma": ("fusao", "high", "pending"),
            "Cisão parcial da Eneva III": ("cisao", "high", "announced"),
            "Celebração de contrato de alienação de controle": ("alienacao_controle", "high", "announced"),
            "Oferta Pública de Aquisição de ações": ("opa", "high", "announced"),
            "Edital de OPA para cancelamento de registro": ("opa", "high", "pending"),
            "Assinatura de Memorando de Entendimentos com a PEMEX": ("mou", "medium", "announced"),
            "Constituição de joint venture com a Shell": ("joint_venture", "medium", "announced"),
            "Aquisição da Teki": ("aquisicao", "medium", "announced"),
            "Venda da Participação Remanescente na UHE Dardanelos": ("alienacao", "medium", "announced"),
            "Celebração do Protocolo e Justificação da Combinação de Negócios com a Afya": ("combinacao", "high", "pending"),
        }
        for subject, want in cases.items():
            c = self.c(subject)
            self.assertEqual((c["type"], c["confidence"], c["status"]), want, subject)

    def test_category_weights(self):
        self.assertEqual(self.c("Aquisição Grespan", "Comunicado ao Mercado", "Outros Comunicados Não Considerados Fatos Relevantes")["confidence"], "low")
        self.assertEqual(self.c("Fusão com a Beta", "Comunicado ao Mercado")["confidence"], "medium")
        p = self.c("", "Assembleia", "AGE", "Protocolo e Justificação de Incorporação, Fusão ou Cisão")
        self.assertEqual((p["type"], p["confidence"], p["create"]), ("incorporacao", "high", True))
        a = self.c("Aprovar a incorporação da Gama", "Reunião da Administração", "Conselho de Administração", "Ata")
        self.assertFalse(a["create"])

    def test_false_positives_left_out(self):
        self.assertIsNone(self.c("Declaração de Aquisição de Participação Acionária Relevante", "Comunicado ao Mercado",
                                 "Aquisição/Alienação de Participação Acionária (art. 12 da Instr. CVM nº 358)"))
        self.assertIsNone(self.c("Aprovação do novo Programa de Recompra de Ações"))
        self.assertIsNone(self.c("Aquisição de ações de emissão da própria Companhia"))
        self.assertIsNone(self.c("Aprovação da aquisição de 400 (quatrocentos) vagões"))
        self.assertIsNone(self.c("Petrobras adquire participação em bloco exploratório na Namíbia", "Comunicado ao Mercado"))
        self.assertIsNone(self.c("Desempenho 3T26", "Comunicado ao Mercado"))
        self.assertIsNone(self.c("Aquisição da Teki", "Dados Econômico-Financeiros", "Press-release"))

    def test_status_rules(self):
        self.assertEqual(self.c("A conclusão da operação está sujeita à aprovação do CADE - aquisição da Delta")["status"], "pending")
        self.assertEqual(self.c("Petrobras conclui aquisição da Delta")["status"], "completed")
        self.assertEqual(self.c("Encerramento das negociações para a fusão com a Ômega")["status"], "terminated")
        self.assertEqual(self.c("Rescisão do contrato de compra e venda de ações da Delta")["status"], "terminated")
        # a meeting agenda proposes the closing acts: never a completion on its own
        a = self.c("Autorizar a administração a praticar os atos para a efetivação da incorporação da Gama",
                   "Assembleia", "AGE", "Edital de Convocação")
        self.assertEqual(a["status"], "pending")

    def test_internal_reorganisation(self):
        c = self.c("Aprovação da proposta de incorporação da subsidiária integral ENGIE Brasil Energia Comercializadora Ltda")
        self.assertEqual((c["type"], c["confidence"], c["internal"]), ("incorporacao", "medium", True))

    def test_counterpart(self):
        cp = mna.counterpart
        self.assertEqual(cp("Conclusão aquisição da Teki"), "Teki")
        self.assertEqual(cp("Incorporação I-Systems - versão inglês"), "I-Systems")
        self.assertEqual(cp("Venda da Participação Remanescente na UHE Dardanelos"), "UHE Dardanelos")
        self.assertEqual(cp("Aprovação da proposta de incorporação da subsidiária integral ENGIE Brasil Energia Comercializadora Ltda"),
                         "ENGIE Brasil Energia Comercializadora Ltda")
        self.assertEqual(cp("Claro comunica a conclusão da operação de Compra de aproximadamente 72,83% do capital social total "
                            "e votante da Desktop"), "Desktop")
        self.assertIsNone(cp("CONSUMAÇÃO DA INCORPORAÇÃO DE AÇÕES"))
        self.assertIsNone(cp("Comunicado ao Mercado - Venda de Lojas"))

    def test_names(self):
        self.assertTrue(mna.same_company("Desktop", "DESKTOP S.A."))
        self.assertFalse(mna.same_company("Teki", "TIM S.A."))
        self.assertTrue(mna.cp_overlap("Yduqs e Afya", "Afya", "YDUQS PARTICIPACOES S.A."))
        self.assertFalse(mna.cp_overlap("Yduqs e Afya", "Grespan", "YDUQS PARTICIPACOES S.A."))
        self.assertEqual(mna.fold("Incorporação  de Ações"), "incorporacao de acoes")


class DealsTest(unittest.TestCase):
    TGT = "Target Co  (TGT)  (CIK 0000000111)"
    ACQ = "Buyer Corp  (BUY)  (CIK 0000000222)"

    def test_us_filings_become_one_deal(self):
        fs = [
            filing("x1", "8-K", [self.TGT], D(20), tag="merger", items=["1.01", "9.01"], docs={"t8k.htm": "8-K", "tex99.htm": "EX-99.1"}),
            filing("x2", "425", [self.TGT, self.ACQ], D(19), docs={"c425.htm": "425"}),
            filing("x3", "S-4", [self.ACQ], D(12)),
            filing("x4", "DEFM14A", [self.TGT], D(8), docs={"proxy.htm": "DEFM14A", "fee.htm": "EX-FILING FEES"}),
            filing("x5", "8-K", [self.TGT], D(1), tag="merger", items=["2.01", "3.01", "5.01", "9.01"]),
            filing("x6", "25-NSE", [self.TGT, "Nasdaq Stock Market LLC  (CIK 0001120193)"], D(1)),
            filing("x7", "25-NSE", ["Other Inc  (OTH)  (CIK 0000000999)", "Nasdaq Stock Market LLC  (CIK 0001120193)"], D(1)),
        ]
        url = lambda f, n: mna.folder_url(f) + n  # noqa: E731
        docs = {url(fs[0], "tex99.htm"): {"value": {"amount": 1.5e9, "currency": "USD", "kind": "total", "text": "..."}, "role": "target"},
                url(fs[3], "fee.htm"): {"value": {"amount": 1.49e9, "currency": "USD", "kind": "fee", "text": "..."}, "role": None}}
        ds = mna.build_deals(fs, docs)
        self.assertEqual(len(ds), 1)                                     # the unknown company's delisting is not a deal
        d = ds[0]
        self.assertEqual((d["target"]["cik"], d["acquirer"]["cik"], d["party"]), (111, 222, None))
        self.assertEqual(d["status"], "completed")
        self.assertEqual(d["type"], "merger_agreement")
        self.assertEqual(d["confidence"], "high")
        self.assertEqual(len(d["filings"]), 6)
        self.assertEqual((d["value"]["amount"], d["value"]["kind"]), (1.5e9, "total"))
        self.assertEqual(d["first"], D(20))
        self.assertEqual(d["tickers"], ["BUY", "TGT"])

    def test_value_pending_until_documents_are_read(self):
        fs = [filing("y1", "8-K", [self.TGT], D(3), tag="merger", items=["1.01"], docs={"t8k.htm": "8-K"})]
        d = mna.build_deals(fs, {})[0]
        self.assertEqual((d["value"], d["value_status"], d["party"]["cik"]), (None, "pending", 111))
        d = mna.build_deals(fs, {mna.folder_url(fs[0]) + "t8k.htm": {"value": None, "role": None}})[0]
        self.assertEqual(d["value_status"], "unparsed")

    def test_8k_filer_turns_out_to_be_the_bidder(self):
        fs = [filing("z1", "8-K", [self.ACQ], D(10), tag="merger", items=["1.01"]),
              filing("z2", "425", [self.TGT, self.ACQ], D(9))]
        ds = mna.build_deals(fs, {})
        self.assertEqual(len(ds), 1)
        self.assertEqual((ds[0]["target"]["cik"], ds[0]["acquirer"]["cik"], ds[0]["party"]), (111, 222, None))

    def test_divestiture_is_not_folded_into_the_takeover(self):
        fs = [filing("s1", "8-K", [self.TGT], D(30), tag="purchase", items=["2.01", "9.01"], docs={"s8k.htm": "8-K"}),
              filing("s2", "SC TO-T", [self.TGT, self.ACQ], D(5))]
        docs = {mna.folder_url(fs[0]) + "s8k.htm": {"value": None, "role": "seller"}}
        ds = mna.build_deals(fs, docs)
        self.assertEqual(len(ds), 2)
        tender = next(d for d in ds if d["type"] == "tender_offer")
        self.assertEqual(tender["status"], "pending")
        self.assertTrue(next(d for d in ds if d is not tender)["seller"])

    def test_two_targets_two_deals(self):
        other = "Other Target  (OTT)  (CIK 0000000333)"
        fs = [filing("t1", "SC TO-T", [self.TGT, self.ACQ], D(5)), filing("t2", "SC TO-T", [other, self.ACQ], D(4))]
        self.assertEqual(sorted(d["target"]["cik"] for d in mna.build_deals(fs, {})), [111, 333])

    def test_brazil_grouping(self):
        with mock.patch.object(mna, "_ticker_map", return_value={"24929": "TIMS3", "21016": "YDUQ3"}):
            fs = [
                ipe("p1", "24929", "TIM S.A.", "Fato Relevante", "Incorporação I-Systems", D(9)),
                ipe("p2", "24929", "TIM S.A.", "Assembleia", "", D(9), "AGE", "Protocolo e Justificação de Incorporação, Fusão ou Cisão"),
                ipe("p3", "24929", "TIM S.A.", "Reunião da Administração", "Analisar a proposta de incorporação da I-Systems pela Companhia",
                    D(9), "Conselho de Administração", "Ata"),
                ipe("p4", "21016", "YDUQS PARTICIPACOES S.A.", "Fato Relevante",
                    "Celebração do Protocolo e Justificação da Combinação de Negócios com a Afya", D(6)),
                ipe("p5", "21016", "YDUQS PARTICIPACOES S.A.", "Comunicado ao Mercado", "Fusão Yduqs e Afya - Atualização do Cronograma", D(3)),
                ipe("p6", "25445", "MPM CORPÓREOS S.A.", "Comunicado ao Mercado", "Comunicado ao Mercado - Venda de Lojas da rede", D(4)),
                ipe("p7", "27669", "CORPÓREOS - SERVIÇOS TERAPÊUTICOS S.A.", "Comunicado ao Mercado",
                    "Comunicado ao Mercado - Venda de Lojas da rede", D(4)),
                ipe("p8", "1111", "ALFA S.A.", "Fato Relevante", "Aquisição da Beta", D(2)),
                ipe("p9", "2222", "BETA S.A.", "Fato Relevante", "Alienação de controle para a Alfa", D(2)),
            ]
            ds = mna.build_deals(fs, {})
        self.assertEqual(len(ds), 4)
        tim = next(d for d in ds if d["acquirer"] and d["acquirer"].get("cd") == "24929")
        self.assertEqual((tim["target"]["name"], tim["acquirer"]["ticker"], len(tim["filings"]), tim["status"]),
                         ("I-Systems", "TIMS3", 3, "pending"))
        yd = next(d for d in ds if d["acquirer"] and d["acquirer"].get("cd") == "21016")
        self.assertEqual(len(yd["filings"]), 2)                          # "Afya" and "Yduqs e Afya": one deal
        twin = next(d for d in ds if d["type"] == "alienacao")
        self.assertEqual(len(twin["filings"]), 2)                        # controller and subsidiary, same notice
        alfa = next(d for d in ds if any(f["key"].startswith("CVM:p8") for f in d["filings"]))
        self.assertEqual(len(alfa["filings"]), 2)                        # both sides of Alfa / Beta
        self.assertEqual(alfa["target"].get("cd"), "2222")


class StoreAndRouteTest(unittest.TestCase):
    def setUp(self):
        conn = mna._db()
        conn.execute("DELETE FROM mna_filing")
        conn.execute("DELETE FROM mna_doc")
        conn.execute("DELETE FROM kv WHERE k LIKE 'mna:%'")
        conn.execute("INSERT OR REPLACE INTO security(id, ticker, name, cd_cvm, source, ingested_at) VALUES "
                     "('BR:PETR4','PETR4','PETROBRAS','9512','t','t')")
        conn.commit()
        mna._doc_fails.clear()

    def test_plan_ranges_incremental(self):
        today = TODAY.isoformat()
        self.assertEqual(mna.plan_ranges(D(30), today, None, 1000.0), [(D(30), today)])
        cov = {"from": D(30), "to": today, "at": 1000.0}
        self.assertEqual(mna.plan_ranges(D(30), today, cov, 1000.0 + 60), [])                       # fresh: nothing
        self.assertEqual(mna.plan_ranges(D(30), today, cov, 1000.0 + mna.US_TTL), [(D(mna.OVERLAP_DAYS), today)])
        self.assertEqual(mna.plan_ranges(D(90), today, cov, 1000.0 + 60), [(D(90), D(31))])          # window widened
        self.assertEqual(mna.plan_ranges(D(30), today, cov, 1000.0 + 60, force=True), [(D(mna.OVERLAP_DAYS), today)])

    def test_scan_stores_and_merges(self):
        page = {"hits": {"total": {"value": 2}, "hits": [
            hit("0009-26-1", "8-K", [DealsTest.TGT], D(2), "ex99.htm", "EX-99.1", items=["1.01"]),
            hit("0009-26-1", "8-K", [DealsTest.TGT], D(2), "t8k.htm", "8-K", items=["1.01"])]}}
        empty = {"hits": {"total": {"value": 0}, "hits": []}}
        calls = []

        def fake(url, source, timeout=30, headers=None):
            calls.append(url)
            return page if "forms=8-K" in url and "merger" in url else empty

        with mock.patch.object(mna, "get_json", side_effect=fake), mock.patch.object(mna.edgar, "_headers", return_value={}), \
                mock.patch.object(mna, "GAP", 0):
            out = mna.scan_us(D(5), TODAY.isoformat())
            self.assertEqual(out["filings"], 1)
            self.assertEqual(len(calls), len(mna.QUERIES))
            self.assertIn("efts.sec.gov/LATEST/search-index?q=", calls[0])
            self.assertIn("dateRange=custom", calls[0])
            mna.scan_us(D(5), TODAY.isoformat())                         # same filing again: one row, docs kept
        rows = store.rows("SELECT data FROM mna_filing")
        self.assertEqual(len(rows), 1)
        self.assertEqual(json.loads(rows[0]["data"])["docs"], {"ex99.htm": "EX-99.1", "t8k.htm": "8-K"})
        pend = mna.pending_docs(mna._load_filings())
        self.assertEqual([u.rsplit("/", 1)[1] for u, _ in pend], ["ex99.htm", "t8k.htm"])

    def test_efts_500_is_retried_and_one_failed_query_keeps_the_rest(self):
        page = {"hits": {"total": {"value": 1}, "hits": [
            hit("0009-26-2", "8-K", [DealsTest.TGT], D(2), "t8k.htm", "8-K", items=["1.01"])]}}
        empty = {"hits": {"total": {"value": 0}, "hits": []}}
        flaky = {"n": 0}

        def fake(url, source, timeout=30, headers=None):
            if "forms=425" in url:
                raise SourceError("SEC EDGAR", "HTTP 500", status=500)       # never recovers
            if "merger" in url and flaky["n"] < 1:
                flaky["n"] += 1
                raise SourceError("SEC EDGAR", "HTTP 500", status=500)       # recovers on the retry
            return page if "forms=8-K" in url and "merger" in url else empty

        with mock.patch.object(mna, "get_json", side_effect=fake), mock.patch.object(mna.edgar, "_headers", return_value={}), \
                mock.patch.object(mna, "GAP", 0), mock.patch.object(mna, "EFTS_BACKOFF", 0), \
                mock.patch.object(mna, "get_bytes", return_value=b"<html></html>"):
            with self.assertRaises(SourceError) as cm:
                mna.scan_us(D(5), TODAY.isoformat())
            self.assertIn("1 de", str(cm.exception))
            self.assertEqual(cm.exception.status, 500)
            self.assertEqual(len(mna._load_filings()), 1)                      # the merger filing was stored anyway
            mna._run([(D(5), TODAY.isoformat())], D(5), TODAY.isoformat())
            self.assertIsNone(mna.coverage())                                  # partial scan: retried, not covered
            self.assertIn("HTTP 500", mna._job["error"])
        mna._job.update(error=None, error_at=0.0)

    def test_doc_5xx_cools_down_then_gives_up(self):
        mna.save_filings({f["key"]: f for f in [filing("d1", "SC TO-T", [DealsTest.TGT, DealsTest.ACQ], D(3),
                                                       docs={"ex99.htm": "EX-99.1"})]})
        pend = mna.pending_docs(mna._load_filings())
        self.assertEqual(len(pend), 1)
        url = pend[0][0]
        boom = SourceError("SEC EDGAR", "HTTP 500", status=500)
        with mock.patch.object(mna, "get_bytes", side_effect=boom) as g,                 mock.patch.object(mna.edgar, "_headers", return_value={}), mock.patch.object(mna, "GAP", 0):
            self.assertEqual(mna.analyze_pending(mna._load_filings()), 0)       # skipped, no exception
            self.assertEqual(mna.pending_docs(mna._load_filings()), [])          # cooling down: no new background job
            self.assertEqual(mna.analyze_pending(mna._load_filings()), 0)
            self.assertEqual(g.call_count, 1)                                    # not asked again during the cooldown
            for _ in range(mna.DOC_GIVE_UP - 1):
                mna._doc_fails[url] = (mna._doc_fails[url][0], 0.0)              # cooldown over
                self.assertEqual(mna.pending_docs(mna._load_filings()), pend)
                mna.analyze_pending(mna._load_filings())
        self.assertEqual(g.call_count, mna.DOC_GIVE_UP)
        self.assertEqual(mna.pending_docs(mna._load_filings()), [])              # stored as unreadable: done
        self.assertEqual(mna._doc_rows(["d1"])[url]["error"], "HTTP 500")
        self.assertNotIn(url, mna._doc_fails)

    def test_4xx_stops_the_scan_at_once(self):
        calls = []

        def fake(url, source, timeout=30, headers=None):
            calls.append(url)
            raise SourceError("SEC EDGAR", "HTTP 403", status=403)
        with mock.patch.object(mna, "get_json", side_effect=fake), mock.patch.object(mna.edgar, "_headers", return_value={}),                 mock.patch.object(mna, "GAP", 0), mock.patch.object(mna, "EFTS_BACKOFF", 0):
            with self.assertRaises(SourceError) as cm:
                mna.scan_us(D(5), TODAY.isoformat())
        self.assertEqual(cm.exception.status, 403)
        self.assertEqual(len(calls), 1)                                          # no other query, no retry

    def test_route_filters(self):
        mna.save_filings({f["key"]: f for f in [
            filing("r1", "SC TO-T", [DealsTest.TGT, DealsTest.ACQ], D(3)),
            filing("r2", "SC 13E3", ["Old Co  (OLD)  (CIK 0000000444)"], D(200)),
        ]})
        br = [ipe("q1", "9512", "PETROLEO BRASILEIRO S.A. PETROBRAS", "Fato Relevante", "Petrobras assina Memorando de Entendimentos com a PEMEX", D(4)),
              ipe("q2", "4170", "VALE S.A.", "Fato Relevante", "Aquisição da Beta", D(4))]
        meta = {"fetched_at": "t", "stale": False, "latest_delivery": D(4)}
        with mock.patch.object(mna, "kick", return_value=False), mock.patch.object(mna, "br_filings", return_value=(br, meta)), \
                mock.patch.object(mna, "_ensure_br_tickers"):
            out = mna.h_list({})
            self.assertEqual(out["counts"], {"deals": 3, "us": 1, "br": 2, "filings": 3})
            self.assertEqual(out["window"]["days"], 30)
            self.assertEqual(mna.h_list({"market": "US"})["counts"]["deals"], 1)
            self.assertEqual(mna.h_list({"market": "US", "days": "365"})["counts"]["deals"], 2)
            self.assertEqual(mna.h_list({"confidence": "high"})["counts"]["deals"], 1)      # MoU / aquisição: medium
            self.assertEqual(mna.h_list({"confidence": "medium"})["counts"]["deals"], 3)
            co = mna.h_list({"q": "PETR4"})
            self.assertEqual((co["query"]["cd"], co["window"]["days"], co["counts"]["deals"]), ("9512", 365, 1))
            self.assertEqual(co["deals"][0]["type"], "mou")
            self.assertEqual(mna.h_list({"q": "target co"})["counts"]["deals"], 1)            # name filter
            self.assertIn("error", mna.h_list({"q": "ZZZZ3"}))
            with mock.patch.object(mna.edgar, "lookup", return_value=None):
                self.assertIn("SEC", mna.h_list({"q": "QQQQ US"})["error"])

    def test_fixtures_mode_is_offline(self):
        with mock.patch.object(mna.config, "MODE", "fixtures"):
            out = mna.deals()
        self.assertEqual(out["deals"], [])
        self.assertIn("fixtures", out["note"])


if __name__ == "__main__":
    unittest.main()
