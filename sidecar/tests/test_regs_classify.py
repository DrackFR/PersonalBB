import _isolation  # noqa: F401  (first: pins temp state/data dirs before personalbb_worker is imported)

import json
import math
import re
import unittest
from datetime import date, datetime, timedelta, timezone

from personalbb_worker import regs_classify as C
from personalbb_worker.sources import regulatory_feeds as R

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
TODAY = NOW.date()

# Regulator codes named by docs/regs.md §2 (the feed registry's source column).
SPEC_CODES = ("SEC CFTC FED OCC FDIC FINRA FR UST OFAC FINCEN CGAZ OSFI DOF CVM BCB CMN SUSEP PREVIC RFB CAM SEN B3 EC "
              "FISMA EURLEX ESMA EBA EIOPA SSM SRB EP FCA PRA HMT CMA FINMA MAS HKMA SFC ASIC APRA JFSA RBI RBNZ BIS "
              "BCBS FSB IOSCO IFRS IMF").split()


class VocabularyTest(unittest.TestCase):
    def test_label_tables(self):
        self.assertEqual(tuple(C.TYPE_LABELS), R.TYPES)
        self.assertEqual(list(C.AREA_LABELS), ["capital", "market", "disclosure", "funds", "derivatives", "crypto",
                                               "payments", "aml", "conduct", "esg", "tech", "accounting", "insurance",
                                               "banking", "tax", "monetary", "competition"])
        self.assertEqual(list(C.STAGE_LABELS), ["open", "closed", "proposed", "adopted", "in_force"])
        for table in (C.TYPE_LABELS, C.AREA_LABELS, C.STAGE_LABELS):
            for k, v in table.items():
                self.assertIsInstance(v, tuple, k)
                self.assertEqual(len(v), 2, k)
                self.assertTrue(all(isinstance(x, str) and x.strip() for x in v), k)

    def test_vocab_reads_regulatory_feeds(self):
        v = C.vocab()
        self.assertEqual(set(v), {"regions", "jurisdictions", "types", "areas", "stages"})
        self.assertEqual(list(v["regions"]), list(R.REGIONS))
        self.assertEqual(v["regions"]["BR"], list(R.REGION_LABELS["BR"]))
        self.assertEqual(set(v["jurisdictions"]), set(R.JURISDICTIONS))
        self.assertEqual(v["jurisdictions"]["US"], {"label": ["Estados Unidos", "United States"], "region": "AMER"})
        self.assertEqual(v["types"]["final"], list(C.TYPE_LABELS["final"]))
        self.assertEqual(set(v["areas"]), set(C.AREA_LABELS))
        self.assertEqual(set(v["stages"]), set(C.STAGE_LABELS))
        json.dumps(v, ensure_ascii=False)            # JSON-ready
        v["types"]["final"][0] = "x"                 # a copy: the module tables are untouched
        self.assertEqual(C.TYPE_LABELS["final"][0], "Norma final")

    def test_lexicon_integrity(self):
        for typ, w, rx in C.TYPE_RULES:
            self.assertIn(typ, C.TYPE_LABELS)
            self.assertIn(w, (C.W, C.N, C.S, C.X))
            re.compile(rx)
        self.assertEqual(set(C.AREA_TERMS), set(C.AREA_LABELS))
        for area, rules in C.AREA_TERMS.items():
            self.assertTrue(rules, area)
            for w, rx in rules:
                self.assertIn(w, (C.W, C.N, C.S, C.X), area)
                re.compile(rx)
        self.assertEqual(set(C.TERMS), {"strong", "normal", "weak"})
        self.assertEqual(set(C.TERMS), set(C.TERM_WEIGHTS))
        self.assertTrue(set(C.REGULATOR_AREAS.values()) <= set(C.AREA_LABELS))
        self.assertTrue(set(C.REGULATOR_TIERS.values()) <= {1, 2})
        self.assertEqual(sorted(c for c, t in C.REGULATOR_TIERS.items() if t == 1),
                         sorted("SEC CFTC FED ESMA EC FCA PRA CVM BCB CMN BCBS FSB".split()))
        for code in SPEC_CODES:
            self.assertIn(code, C.REGULATOR_TIERS, code)
        for code, (acr, name) in C.REGULATORS.items():
            self.assertTrue(acr or name, code)
            self.assertEqual(code, code.upper())
        self.assertEqual(set(C.TYPE_WEIGHTS), set(C.TYPE_LABELS))
        self.assertEqual(set(C.TYPE_PRIORITY), set(C.TYPE_LABELS))

    def test_mirror_regulators_have_tiers(self):
        for fid, m in R.MIRRORS.items():
            self.assertIn(m["regulator"], C.REGULATOR_TIERS, fid)


class FoldQueryTest(unittest.TestCase):
    def test_fold(self):
        self.assertEqual(C.fold("Resolução CVM nº 230 — Instrução"), "resolucao cvm no 230 - instrucao")
        self.assertEqual(C.fold("  Ação" + chr(0xA0) + " 1ª  “Sessão”\n‘x’ "), 'acao 1a "sessao" \'x\'')
        self.assertEqual(C.fold("BC - Resolução CMN N° 5.353"), "bc - resolucao cmn no 5.353")
        self.assertEqual(C.fold("CP26/12 – PS26/3 − T+1"), "cp26/12 - ps26/3 - t+1")
        self.assertEqual(C.fold("İSTANBUL Straße Vujčić"), "istanbul strasse vujcic")
        self.assertEqual(C.fold("CVM" + chr(0x200B) + chr(0x202F) + "SEC" + chr(0xFEFF)), "cvm sec")
        self.assertEqual(C.fold("N" + chr(0xB0) + " 5" + chr(0x2013) + "6 " + chr(0x201C) + "x" + chr(0x201D)), 'no 5-6 "x"')
        self.assertEqual(C.fold(None), "")
        self.assertEqual(C.fold(""), "")
        self.assertEqual(C.fold(230), "230")

    def test_parse_query(self):
        q = C.parse_query('Basileia  "consulta pública" -cripto CVM, +SEC "  " -"open finance" t+1 -')
        self.assertEqual(q, {"all": ["basileia", "cvm", "sec", "t+1"], "phrases": ["consulta publica"],
                             "none": ["cripto", "open finance"]})
        self.assertEqual(C.parse_query(None), {"all": [], "phrases": [], "none": []})
        self.assertEqual(C.parse_query(""), {"all": [], "phrases": [], "none": []})
        self.assertEqual(C.parse_query("“Final Rule” S7-2026-40 cp26/12")["phrases"], ["final rule"])
        self.assertEqual(C.parse_query("“Final Rule” S7-2026-40 cp26/12")["all"], ["s7-2026-40", "cp26/12"])
        self.assertEqual(C.parse_query('a a "b c" "b c" -d -d')["all"], ["a"])
        self.assertEqual(C.parse_query('unclosed "quote here')["all"], ["unclosed", "quote", "here"])
        many = C.parse_query(" ".join(f"w{i}" for i in range(40)))
        self.assertEqual(len(many["all"]), C.QUERY_MAX_TERMS)

    def test_matches(self):
        text = C.fold("SEC Adopts Final Rule on Consolidated Audit Trail — Comissão de Valores")
        self.assertTrue(C.matches(text, C.parse_query('sec "final rule" comissao')))
        self.assertTrue(C.matches(text, C.parse_query("audit -crypto")))
        self.assertFalse(C.matches(text, C.parse_query("audit -trail")))
        self.assertFalse(C.matches(text, C.parse_query('"rule final"')))
        self.assertFalse(C.matches(text, C.parse_query("sec esma")))
        self.assertTrue(C.matches(text, C.parse_query("")))
        self.assertTrue(C.matches(text, None))
        self.assertTrue(C.matches(text, C.parse_query("Comissão")))   # the query is folded like the text

    def test_sql_where_and_like(self):
        self.assertEqual(C.like_pattern("100%_a\\b"), "%100\\%\\_a\\\\b%")
        sql, params = C.sql_where(C.parse_query('basel "final rule" -crypto'))
        self.assertEqual(sql, "folded LIKE ? ESCAPE '\\' AND folded LIKE ? ESCAPE '\\' AND folded NOT LIKE ? ESCAPE '\\'")
        self.assertEqual(params, ["%basel%", "%final rule%", "%crypto%"])
        self.assertEqual(C.sql_where(C.parse_query("")), ("1", []))
        self.assertEqual(C.sql_where(None), ("1", []))
        import sqlite3
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE t (folded TEXT)")
        rows = ["sec final rule on basel 50% floor", "esma crypto final rule on basel", "basel_iii final rule"]
        db.executemany("INSERT INTO t VALUES (?)", [(r,) for r in rows])
        for q in ['basel "final rule" -crypto', "50%", "basel_iii", '-"final rule"', "sec -50%"]:
            parsed = C.parse_query(q)
            sql, params = C.sql_where(parsed)
            got = sorted(r for (r,) in db.execute(f"SELECT folded FROM t WHERE {sql}", params))
            self.assertEqual(got, sorted(r for r in rows if C.matches(r, parsed)), q)


# (regulator, feed default type, title, expected type) — titles from the live surveys of 2026-12-03.
TYPE_CASES = [
    ("CVM", None, "Resolução CVM 252, de 27 de Novembro de 2026", "final"),
    ("CVM", None, "Ofício Circular CVM/SEP 08/26, de 25 de Novembro de 2026", "guidance"),
    ("CVM", None, "Deliberação CVM 908, de 27 de Outubro de 2026", "decision"),
    ("CVM", None, "Consulta Pública SNC 05/26", "consultation"),
    ("CVM", None, "Edital de Audiência Pública SDM nº 03/26", "consultation"),
    ("CVM", None, "EXTRATOS DE ATA DA REUNIÃO DO COLEGIADO Nº 32 DE 27.10.2026", "decision"),
    ("CVM", None, "Sessão de Julgamento em 3/12", "enforcement"),
    ("CVM", None, "CVM divulga Agenda Regulatória com prioridades normativas para 2027", "report"),
    ("CVM", "enforcement", "19957.012778/2022-12", "enforcement"),
    ("BCB", None, "BC - Instrução Normativa BCB N° 791 de 01/12/2026", "final"),
    ("BCB", None, "BC - Resolução CMN N° 5.353 de 26/11/2026", "final"),
    ("BCB", None, "Resolução Conjunta N° 22", "final"),
    ("BCB", None, "BC - Comunicado N° 46.426 de 02/12/2026", "notice"),
    ("BCB", None, "132/2026 — minuta de resolução BCB sobre Comprometimento Financeiro Individual (até 24/02/2027)",
     "consultation"),
    ("BCB", "consultation", "131/2026 — minuta de resolução conjunta CMN/BCB sobre distribuição de produtos de captação",
     "consultation"),
    ("BCB", None, "BC - COPAS - 49ª Sessão - 09.11.2026 - Ata", "enforcement"),
    ("BCB", None, "Copom mantém a taxa Selic em 15,00% a.a.", "decision"),
    ("SUSEP", None, "RESOLUCAO CNSP n.º 498 (regime administrativo sancionador)", "final"),
    ("SUSEP", None, "EDITAL DE CONSULTA PÚBLICA SUSEP n.º 18", "consultation"),
    ("SUSEP", None, "RESOLUÇÃO SUSEP n.º 98 [Em vigor 02/01/27]", "final"),
    ("SUSEP", None, "Susep apresenta orientações ao mercado sobre impactos da Reforma Tributária", "guidance"),
    ("PREVIC", None, "Portaria Previc n.º 964, de 26 de novembro de 2026", "notice"),
    ("RFB", None, "IN RFB 2351 — altera a IN 2.228/2024 (CSLL)", "final"),
    ("RFB", None, "ADI RFB 6/2026 — retroatividade benigna (Lei 14.689/2023)", "guidance"),
    ("RFB", None, "Solução de Consulta Cosit nº 120, de 2026", "guidance"),
    ("B3", None, "079-2026-VPC-Ofício Circular — Programa de Qualificação Operacional – Abertura da audiência restrita",
     "consultation"),
    ("CAM", None, "PL 4821/2026 — Dispõe sobre a organização e o funcionamento do mercado de derivativos", "legislation"),
    ("CAM", None, "Câmara aprova projeto que cria a Política Nacional de Bioeconomia", "legislation"),
    ("SEN", None, "Medida Provisória altera regras do crédito consignado", "legislation"),
    ("SEN", None, "MSF 61/2026 — Submete à apreciação do Senado (art. 52, V e VII)", "legislation"),
    ("EC", None, "Commission decides to refer Spain to the Court of Justice of the European Union for failing to "
                 "transpose the Directive", "enforcement"),
    ("EC", None, "Speech by Commissioner Albuquerque at the Kangaroo Group event", "speech"),
    ("EC", None, "Statement by President von der Leyen at the European Tech Creators Summit", "speech"),
    ("EC", None, "Questions and answers on the banking package", "guidance"),
    ("FISMA", None, "Commission adopts amended criteria to simplify the EU taxonomy", "final"),
    ("FISMA", None, "Commission welcomes political agreement to simplify transparency rules", "legislation"),
    ("FISMA", None, "Targeted consultation on the review of MiCA Regulation", "consultation"),
    ("EURLEX", None, "CELEX:52026PC0965: Proposal for a REGULATION OF THE EUROPEAN PARLIAMENT AND OF THE COUNCIL on a "
                     "framework", "proposal"),
    ("EURLEX", None, "OJ:L_202602648: Regulation (EU) 2026/2648 of the European Parliament and of the Council of 25 "
                     "November 2026", "final"),
    ("ESMA", None, "ESMA proposes simpler EU Taxonomy reporting", "proposal"),
    ("ESMA", None, "Call for evidence on the CCP collateral tokenisation", "consultation"),
    ("ESMA", None, "Consultation on the update to the Guidelines on disclosure requirements under the Prospectus "
                   "Regulation", "consultation"),
    ("ESMA", None, "Guidelines on stress test scenarios under the MMF Regulation", "guidance"),
    ("ESMA", None, "Q&A on the Markets in Crypto-Assets Regulation", "guidance"),
    ("EBA", None, "Latest EBA MREL dashboard shows stable requirements", "report"),
    ("EBA", None, "Consultation on draft RTS on operational risk management framework (EBA/CP/2026/18)",
     "consultation"),
    ("EIOPA", None, "Report on the prudential treatment of adaptation measures under Solvency II", "report"),
    ("EIOPA", None, "Consultation on the draft Supervisory Statement on IBIP Sales Processes", "consultation"),
    ("SSM", None, "ECB keeps capital requirements broadly stable for 2027", "decision"),
    ("SSM", None, "Claudia Buch: Hearing of the Committee on Economic and Monetary Affairs", "speech"),
    ("ECB", None, "Philip R. Lane: The euro yield curve: 2026 versus 2019", "speech"),
    ("EP", None, "Text adopted - The 35th anniversary of the fall of Vukovar - P10_TA(2026)0410", "legislation"),
    ("CONSILIUM", None, "Roadworthiness package: Council and Parliament agree on updated EU rules", "legislation"),
    ("FCA", None, "PS26/27: Simplifying the pensions and investment advice rules", "final"),
    ("FCA", None, "CP26/41: Regulatory fees and levies: policy proposals for 2027/28", "consultation"),
    ("FCA", None, "DP26/4: Reforming the UK benchmarks regime", "consultation"),
    ("FCA", None, "Final Notice: John Smith", "enforcement"),
    ("FCA", None, "Dear CEO letter: supervisory priorities for wealth managers", "guidance"),
    ("FCA", None, "Simpler rules set to give firms freedom to help people make decisions about their financial lives",
     "press"),
    ("PRA", None, "PS22/26 – Solvency UK Own Funds: Updates and fixes to rules and expectations", "final"),
    ("PRA", None, "CP17/26 and GC26/9 – Cyber risk and resilience management", "consultation"),
    ("PRA", None, "SS2/26 – High loan to income lending", "guidance"),
    ("BOE", None, "Statistical Notice 2026/10 - Confidentiality Permission Review 2027", "notice"),
    ("BOE", None, "Monetary Policy Summary and minutes of the Monetary Policy Committee meeting", "notice"),
    ("HMT", None, "IFRS 18 Exposure Draft", "consultation"),
    ("CMA", None, "The Brink's Company / NCR Atleos Corporation merger inquiry", "decision"),
    ("OFSI", None, "UK issues largest penalty for financial sanctions breaches", "enforcement"),
    ("FINMA", None, "FINMA launches consultation on the partially revised Circular 2019/2", "consultation"),
    ("FINMA", None, "FINMA Risk Monitor 2026: growing interlinkages between financial and non-financial risks", "report"),
    ("SEC", None, "Restructuring the Governance and Funding Model of the Consolidated Audit Trail (Proposed Rule, "
                  "S7-2026-40)", "proposal"),
    ("SEC", None, "SEC Proposes Amendments to Regulation NMS", "proposal"),
    ("SEC", None, "SEC Adopts Final Rule to Shorten the Settlement Cycle", "final"),
    ("SEC", None, "SEC Publishes Guidance Regarding Proxy Voting Responsibilities for Investment Advisers", "guidance"),
    ("SEC", None, "SEC Charges Morgan Stanley Entities with Security-Based Swap Reporting Violations", "enforcement"),
    ("SEC", None, "Morgan Stanley settles SEC charges over swap reporting", "enforcement"),
    ("SEC", "speech", "Statement on Proposal to Restructure the Consolidated Audit Trail", "speech"),
    ("SEC", None, "Remarks at the 2026 FIA Asia Derivatives Conference", "speech"),
    ("SEC", None, "Testimony Before the House Financial Services Committee", "speech"),
    ("SEC", "enforcement", "Shravan Parsi and American Ventures, LLC", "enforcement"),
    ("CFTC", None, "CFTC Publishes Final Rule Concerning Data Reporting Requirements for Certain Event Contracts", "final"),
    ("CFTC", None, "CFTC Staff Issues Advisory Concerning the Use of Crypto Assets", "guidance"),
    ("CFTC", None, "CFTC Staff Letter 26-31", "guidance"),
    ("CFTC", None, "CFTC Announces 24/7 Trading Roundtable Participants", "notice"),
    ("FED", None, "SR 26-10 — Joint Statement of Supervisory Policy for Bank Secrecy Act Reporting", "guidance"),
    ("FED", None, "Federal Reserve Board finalizes rule that will allow U.S. banks to use intermediaries", "final"),
    ("FED", None, "Federal Reserve Board issues enforcement action with former employee", "enforcement"),
    ("FED", None, "Federal Reserve Board announces approval of application by The Bank of Nova Scotia", "decision"),
    ("FED", None, "Federal Reserve issues FOMC statement", "decision"),
    ("FR", None, "Self-Regulatory Organizations; NYSE Texas, Inc.; Notice of Filing and Immediate Effectiveness of "
                 "Proposed Rule Change", "notice"),
    ("FR", None, "Self-Regulatory Organizations; Cboe Futures Exchange, LLC; Notice of a Filing of a Proposed Rule "
                 "Change", "notice"),
    ("FR", None, "Self-Regulatory Organizations; CME Securities Clearing Inc.; Order Approving of Proposed Rule Change",
     "decision"),
    ("FR", None, "Meetings; Sunshine Act", "notice"),
    ("OCC", None, "OCC Clarifies Bank Authority to Invest in Venture Capital Funds", "guidance"),
    ("OCC", None, "Comptroller's Handbook: Consumer Leasing Act", "guidance"),
    ("FDIC", None, "Financial Institution Letter: Request for Information Regarding Information Technology Exams",
     "consultation"),
    ("FINRA", None, "Regulatory Notice 26-25", "guidance"),
    ("FINRA", None, "Information Notice 11/25/26", "notice"),
    ("FINRA", None, "FINRA Orders Spartan Capital Securities to Pay $3.18 Million for Fraud", "enforcement"),
    ("OFAC", None, "OFAC SDN List Update: Iran-related Designation", "enforcement"),
    ("FINCEN", None, "Proposal of Special Measure Regarding United Bank Limited UAE", "proposal"),
    ("FINCEN", None, "Temporary, Limited Exceptive Relief for Certain Bank Secrecy Act Submissions", "guidance"),
    ("CGAZ", None, "Canada Gazette - Part II, December 2, 2026, volume 160, number 24", "final"),
    ("BOC", None, "Interest Rate Announcement", "decision"),
    ("DOF", None, "Disposiciones de carácter general aplicables a las redes de medios de disposición", "final"),
    ("CMF", None, "CMF pone en consulta pública norma que establece los requisitos", "consultation"),
    ("CNV", None, "Entran en vigencia los FAL: un nuevo hito para el mercado de capitales", "final"),
    ("BCBS", None, "Various technical amendments (Consultative, 30 Nov 2026)", "consultation"),
    ("BCBS", None, "Interest rate risk in the banking book – additional Pillar 2 guidance (09 Nov 2026)", "guidance"),
    ("BIS", None, "Appointments to BIS global payments standard-setting body and Consultative Council for the Americas",
     "notice"),
    ("FSB", None, "OTC Derivatives Market Reforms: Implementation progress in 2026", "report"),
    ("IOSCO", None, "IOSCO publishes 2026 Monitoring Report on the Tokenization of Financial Assets", "report"),
    ("IMF", None, "IMF Executive Board Concludes the 2026 Article IV Consultation with Sri Lanka", "report"),
    ("IFRS", None, "Amendment: IASB extends consolidation exception for eligible SMEs", "final"),
    ("IFRS", None, "Exposure Draft and comment letters: Nature-related Disclosures (due 19 February 2027)",
     "consultation"),
    ("MAS", None, "Consultation Paper on Quantum-Safe Migration Guidance and Timelines for the Financial Sector",
     "consultation"),
    ("MAS", None, "Notice FAA-N16 Recommendations on Investment Products", "final"),
    ("MAS", None, "MAS Revokes the Capital Markets Services Licence of Carlton Partners Asset Management", "enforcement"),
    ("HKMA", None, "Banking Legislation (Miscellaneous Amendments) Ordinance 2026", "legislation"),
    ("HKMA", None, "HKMA, SFC, IA and MPFA Urge Public to Guard Against Scams and Frauds Following Data Breaches",
     "notice"),
    ("SFC", None, "SFC concludes consultation on further restricting use of misleading names", "final"),
    ("SFC", None, "New speech by Elisa Ng: Speech at AFA Executive Seminar", "speech"),
    ("ASIC", None, "26-303MR ASIC sues Hannover Life over life insurance product", "enforcement"),
    ("ASIC", None, "26-302MR Shaw and Partners fined $2 million for repeatedly leaking client deals", "enforcement"),
    ("ASIC", None, "CP 392 Digital asset law reform implementation: Proposed standards and guidance", "consultation"),
    ("APRA", None, "Monthly Authorised Deposit-taking Institution Statistics", "report"),
    ("RBI", None, "Reserve Bank of India (Call, Notice and Term Money Markets) Directions, 2026", "final"),
    ("RBI", None, "RBI invites public comments on the Draft Reserve Bank of India (Wilful Defaulters) Directions",
     "consultation"),
    ("RBI", None, "Money Market Operations as on December 02, 2026", "notice"),
    ("BNM", None, "Discussion Paper on Regulatory Approach to Malaysian Ringgit-denominated Stablecoins", "consultation"),
    ("BNM", None, "Policy Document on Capital Adequacy Framework (Internal Ratings-Based Approach)", "final"),
    ("NFRA", None, "NFRA Solicits Public Opnions on the Implementation Rules (Draft for Comments)", "consultation"),
    ("PBOC", None, "Remarks by Governor Pan Gongsheng at the PBOC-IMF High-Level Symposium", "speech"),
    ("FSS", None, "Capital Ratios of Domestic Banks, September 2026", "report"),
    ("SEC", None, "TJGC Group Limited", "press"),
]


class TypeTest(unittest.TestCase):
    def test_titles_of_real_regulator_items(self):
        wrong = []
        for reg, default, title, want in TYPE_CASES:
            got = C.classify({"regulator": reg, "jurisdiction": "XX", "type": default}, {"title": title})["type"]
            if got != want:
                wrong.append((title, want, got))
        self.assertEqual(wrong, [])
        self.assertGreaterEqual(len(TYPE_CASES), 100)

    def test_lead_words_when_the_title_is_silent(self):
        meta = {"regulator": "SEC", "type": None}
        row = {"title": "Visium Asset Management, LP",
               "summary": "The Securities and Exchange Commission today charged the adviser with fraud."}
        self.assertEqual(C.classify(meta, row)["type"], "enforcement")
        row = {"title": "Pillar 2 at a glance", "summary": "The consultation paper closes on 12 March."}
        self.assertEqual(C.classify(meta, row)["type"], "consultation")
        # No lead: the abstract's start stands in for it.
        row = {"title": "Customer Due Diligence Requirements", "abstract": "This final rule amends the CDD requirements."}
        self.assertEqual(C.classify(meta, row)["type"], "final")
        # A weak word alone in the lead is not enough.
        row = {"title": "Market update", "summary": "A short review of recent activity."}
        self.assertEqual(C.classify(meta, row)["type"], "press")

    def test_parser_type_and_feed_default(self):
        meta = {"regulator": "FR", "type": "final"}
        # A per-row type that differs from the feed default is the parser's word: it wins over any title words.
        self.assertEqual(C.classify(meta, {"title": "Speech by the Chair", "type": "proposal"})["type"], "proposal")
        # Equal to the default (extend() copies the feed type): a decisive title still overrides it…
        self.assertEqual(C.classify(meta, {"title": "Notice of Proposed Rulemaking: capital", "type": "final"})["type"],
                         "proposal")
        # …an ordinary word does not.
        self.assertEqual(C.classify(meta, {"title": "Amendments to the report form", "type": "final"})["type"], "final")
        self.assertEqual(C.classify(meta, {"title": "Annual update"})["type"], "final")
        # Unknown types are ignored; no default and no words -> press.
        self.assertEqual(C.classify({"type": "bogus"}, {"title": "Hello world", "type": "nope"})["type"], "press")
        self.assertEqual(C.classify({}, {})["type"], "press")
        self.assertEqual(C.classify(None, None), {"type": "press", "areas": []})


# title -> areas that must be present / absent
AREA_CASES = [
    ("Basel III endgame: Fed proposes changes to capital requirements", {"capital"}, {"monetary"}),
    ("SEC adopts T+1 settlement cycle and amends Regulation NMS tick sizes", {"market"}, set()),
    ("Executive Compensation Disclosure Reform", {"disclosure"}, set()),
    ("Liquidity management tools for UCITS and AIFs", {"funds"}, set()),
    ("Margin requirements for uncleared swaps", {"derivatives"}, set()),
    ("Targeted consultation on the review of MiCA Regulation", {"crypto"}, set()),
    ("Stablecoin issuers and tokenisation of deposits", {"crypto"}, set()),
    ("Resolução BCB sobre prestadoras de serviços de ativos virtuais", {"crypto"}, set()),
    ("Drex: Banco Central divulga nova fase do piloto", {"crypto"}, set()),
    ("Pix: novas regras de segurança para instituições de pagamento", {"payments"}, set()),
    ("Customer Due Diligence Requirements for Covered Financial Institutions", {"aml"}, set()),
    ("Prevenção à lavagem de dinheiro e ao financiamento do terrorismo", {"aml"}, set()),
    ("Consumer Duty: findings on fair value", {"conduct"}, set()),
    ("Climate-related disclosures and transition plans", {"esg", "disclosure"}, set()),
    ("Taxonomia sustentável brasileira", {"esg"}, set()),
    ("Operational resilience: critical third parties and cloud outsourcing", {"tech"}, set()),
    ("Targeted consultation on artificial intelligence in the financial sector", {"tech"}, set()),
    ("Hedge accounting requirements in IFRS 9", {"accounting"}, set()),
    ("Solvency II review: own funds", {"insurance", "capital"}, {"funds"}),
    ("Resolução CNSP sobre seguros de vida", {"insurance"}, set()),
    ("Deposit insurance reform for community banks", {"banking"}, {"insurance"}),
    ("Reforma tributária: regulamento do IBS e da CBS", {"tax"}, set()),
    ("Copom mantém a taxa Selic", {"monetary"}, set()),
    ("Interest rate risk in the banking book", {"capital"}, {"monetary"}),
    ("Merger control: CMA opens phase 2 merger inquiry", {"competition"}, set()),
    ("Cade aprova ato de concentração com restrições", {"competition"}, set()),
    ("Bank of Canada Governor to step down", set(), {"banking"}),
    ("Bancos centrais de países de língua portuguesa criam rede", set(), {"banking"}),
    ("Consolidated Audit Trail funding model", {"market"}, {"accounting"}),
    ("Consumer prices fell by 0.3% in November", {"monetary"}, {"conduct"}),
]


class AreaTest(unittest.TestCase):
    def test_area_lexicon(self):
        wrong = []
        for title, need, never in AREA_CASES:
            got = set(C.classify({"type": None}, {"title": title})["areas"])
            if not need <= got or got & never:
                wrong.append((title, sorted(need), sorted(got)))
        self.assertEqual(wrong, [])

    def test_ranking_cap_and_weights(self):
        row = {"title": "Crypto custody: stablecoins, capital requirements, AML/CFT, tax reporting and climate risk "
                        "for insurers and payment institutions"}
        areas = C.classify({}, row)["areas"]
        self.assertLessEqual(len(areas), C.AREA_MAX)
        self.assertEqual(areas[0], "crypto")
        # A title hit outranks a lead hit; a lone weak lead word is dropped next to a strong title.
        areas = C.classify({}, {"title": "Stablecoin reserves", "summary": "Bank capital requirements apply."})["areas"]
        self.assertEqual(areas[0], "crypto")
        self.assertIn("capital", areas)
        areas = C.classify({}, {"title": "Stablecoin reserves", "summary": "Banks were consulted."})["areas"]
        self.assertEqual(areas, ["crypto"])

    def test_regulator_prior_and_topics(self):
        self.assertEqual(C.classify({"regulator": "SUSEP"}, {"title": "Conselho Diretor realiza reunião"})["areas"],
                         ["insurance"])
        # The prior stays next to strong words of another area (FINCEN items are AML even when the title is not).
        areas = C.classify({"regulator": "FINCEN"}, {"title": "Stablecoin issuers: tokenisation and crypto custody"})
        self.assertEqual(areas["areas"][0], "crypto")
        self.assertIn("aml", areas["areas"])
        # A parser's regulator override is used for the prior.
        self.assertIn("derivatives", C.classify({"regulator": "FR"}, {"title": "Hello", "regulator": "CFTC"})["areas"])
        self.assertEqual(C.classify({}, {"title": "Hello"})["areas"], [])
        row = {"title": "Release 26-1", "extra": {"topics": ["Digital assets", "Market integrity"]}}
        self.assertEqual(C.classify({}, row)["areas"], ["market", "crypto"])
        row = {"title": "Release 26-1", "extra": json.dumps({"topics": "Consumer credit"})}
        self.assertEqual(C.classify({}, row)["areas"], ["conduct"])
        self.assertEqual(C.classify({}, {"title": "Release", "extra": "{not json"})["areas"], [])


class StageTest(unittest.TestCase):
    def test_stages(self):
        cases = [
            ({"type": "consultation", "comment_close": "2026-12-20"}, "open"),
            ({"type": "consultation", "comment_close": "2026-12-03"}, "open"),        # closes today: still open
            ({"type": "notice", "comment_close": "2027-01-15"}, "open"),             # any type with an open window
            ({"type": "consultation", "comment_close": "2026-11-30"}, "closed"),
            ({"type": "proposal", "comment_close": "2026-12-02"}, "closed"),
            ({"type": "proposal"}, "proposed"),
            ({"type": "consultation", "comment_close": None, "effective_on": None}, "proposed"),
            ({"type": "legislation"}, "proposed"),
            ({"type": "legislation", "comment_close": "2026-10-01"}, "closed"),
            ({"type": "legislation", "effective_on": "2027-01-01"}, "adopted"),
            ({"type": "legislation", "effective_on": "2026-01-01"}, "in_force"),
            ({"type": "final", "effective_on": "2027-03-01"}, "adopted"),
            ({"type": "final", "effective_on": "2026-12-03"}, "in_force"),
            ({"type": "final", "effective_on": None}, "in_force"),
            ({"type": "final", "effective_on": "not a date"}, "in_force"),
            ({"type": "guidance", "effective_on": "2027-03-01"}, None),
            ({"type": "enforcement"}, None),
            ({"type": "press"}, None),
            ({}, None),
        ]
        for item, want in cases:
            self.assertEqual(C.stage(item, TODAY), want, item)
        # today as datetime or ISO string
        self.assertEqual(C.stage({"type": "consultation", "comment_close": "2026-12-03"}, NOW), "open")
        self.assertEqual(C.stage({"type": "consultation", "comment_close": "2026-12-03"}, "2026-12-04"), "closed")
        self.assertEqual(C.stage({"type": "final", "effective_on": date(2027, 1, 1)}, TODAY), "adopted")


class ImportanceTest(unittest.TestCase):
    def test_formula(self):
        item = {"regulator": "SEC", "type": "final", "significant": True, "comment_close": "2026-12-10",
                "published_at": "2026-12-03T06:00:00Z"}
        score, why = C.importance(item, NOW)
        want = 2.0 + 3.0 + 1.5 + 1.0 + 4 * math.exp(-6 / 48)
        self.assertAlmostEqual(score, want, places=3)
        # Largest contribution first: recency 3.53, type 3, tier 2, significant 1.5, deadline 1.
        self.assertEqual(why[0], ("Publicado há 6 h", "Published 6 h ago"))
        self.assertEqual(why[1], ("Tipo: norma final", "Type: final rule"))
        self.assertEqual(why[-1], ("Prazo para comentários termina em 7 dias (10/12)",
                                   "Comment period closes in 7 days (Dec 10)"))
        self.assertIn(("Regulador de primeira linha (SEC)", "Top-tier regulator (SEC)"), why)
        self.assertIn(("Marcado como significativo pela fonte", "Flagged as significant by the source"), why)
        self.assertIn(("Prazo para comentários termina em 7 dias (10/12)", "Comment period closes in 7 days (Dec 10)"), why)
        self.assertIn(("Publicado há 6 h", "Published 6 h ago"), why)
        self.assertTrue(all(isinstance(p, tuple) and len(p) == 2 and p[0] and p[1] for p in why))

    def test_components(self):
        base = {"regulator": "XYZ", "type": "notice"}
        self.assertAlmostEqual(C.importance(base, NOW)[0], 0.5 + 0.4)
        self.assertAlmostEqual(C.importance({**base, "regulator": "EBA"}, NOW)[0], 1.0 + 0.4)
        self.assertAlmostEqual(C.importance({**base, "type": "consultation"}, NOW)[0], 0.5 + 2.5)
        self.assertAlmostEqual(C.importance({**base, "type": "weird"}, NOW)[0], 0.5 + 0.5)   # unknown type = press
        # Deadline window: today .. today + 14 days only.
        for close, pts in (("2026-12-03", 1.0), ("2026-12-17", 1.0), ("2026-12-18", 0.0), ("2026-12-02", 0.0)):
            self.assertAlmostEqual(C.importance({**base, "comment_close": close}, NOW)[0], 0.9 + pts, msg=close)
        why = C.importance({**base, "comment_close": "2026-12-03"}, NOW)[1]
        self.assertIn(("Prazo para comentários termina hoje (03/12)", "Comment period closes today (Dec 3)"), why)
        why = C.importance({**base, "comment_close": "2026-12-04"}, NOW)[1]
        self.assertIn(("Prazo para comentários termina amanhã (04/12)", "Comment period closes tomorrow (Dec 4)"), why)
        # Recency: first_seen when there is no published_at; a future date counts as now; old items add ~0.
        s = C.importance({**base, "first_seen": "2026-12-01T12:00:00Z"}, NOW)
        self.assertAlmostEqual(s[0], 0.9 + 4 * math.exp(-1), places=3)
        self.assertIn(("Publicado há 2 dias", "Published 2 days ago"), s[1])
        self.assertAlmostEqual(C.importance({**base, "published_at": "2026-12-05T00:00:00Z"}, NOW)[0], 4.9, places=3)
        self.assertAlmostEqual(C.importance({**base, "published_at": "2025-01-01T00:00:00Z"}, NOW)[0], 0.9, places=3)
        self.assertEqual(C.importance({**base, "published_at": "2026-12-03T11:30:00+00:00"}, NOW)[1][0],
                         ("Publicado há menos de 1 h", "Published less than 1 h ago"))
        # Naive now = UTC; the unknown-tier regulator gives no reason line.
        score, why = C.importance(base, datetime(2026, 12, 3, 12, 0))
        self.assertAlmostEqual(score, 0.9)
        self.assertEqual(why, [("Tipo: aviso", "Type: notice")])

    def test_order(self):
        recent = {"regulator": "CVM", "type": "final", "published_at": "2026-12-03T10:00:00Z"}
        older = {**recent, "published_at": "2026-11-26T10:00:00Z"}
        speech = {**recent, "type": "speech"}
        minor = {**recent, "regulator": "XYZ"}
        ranked = sorted([older, speech, minor, recent], key=lambda i: -C.importance(i, NOW)[0])
        self.assertEqual(ranked[0], recent)
        self.assertEqual(ranked[-1], older)


# (title, summary, accept?, regulators) — press headlines, EN and PT
PRESS_CASES = [
    ("SEC charges former CEO with accounting fraud", None, True, ["SEC"]),
    ("Fed holds rates steady, signals two cuts in 2027", None, True, ["FED"]),
    ("Copom mantém Selic em 15% pela quarta reunião seguida", None, True, ["BCB"]),
    ("CVM multa ex-diretores da Americanas em R$ 10 milhões", None, True, ["CVM"]),
    ("Banco Central publica novas regras para o Pix", None, True, ["BCB"]),
    ("BC eleva Selic para 15,25% e sinaliza novas altas", None, True, ["BCB"]),
    ("CVM abre consulta pública sobre regras para influenciadores digitais", None, True, ["CVM"]),
    ("Susep abre consulta pública sobre regras de seguro rural", None, True, ["SUSEP"]),
    ("Receita Federal publica instrução normativa sobre IR de fundos exclusivos", None, True, ["RFB"]),
    ("Câmara aprova PL que cria marco legal das criptomoedas", None, True, ["CAM"]),
    ("Lula sanciona lei que regulamenta apostas esportivas", None, True, []),
    ("Haddad diz que governo vai enviar projeto de lei sobre big techs", None, True, []),
    ("Governo publica decreto que regulamenta a reforma tributária", None, True, []),
    ("Cade aprova venda de ativos da Petrobras com restrições", None, True, ["CADE"]),
    ("Aneel aprova reajuste tarifário da Enel SP", None, True, ["ANEEL"]),
    ("BCE mantém juros e sinaliza cautela", None, True, ["ECB"]),
    ("EU agrees to delay AI Act rules for high-risk systems", None, True, []),
    ("UK watchdog fines Barclays £40m over financial crime controls", None, True, []),
    ("Trump signs executive order on crypto market structure", None, True, []),
    ("Bank of England keeps rates on hold at 4%", None, True, ["BOE"]),
    ("ECB's Lagarde says inflation fight is not over", None, True, ["ECB"]),
    ("Nvidia faces antitrust probe in China", None, True, []),
    ("US Treasury sanctions Iranian oil smuggling network", None, True, ["UST"]),
    ("FCA bans former trader from working in financial services", None, True, ["FCA"]),
    ("FINRA fines Robinhood $30 million over supervisory failures", None, True, ["FINRA"]),
    ("Senate confirms Atkins as SEC chair", None, True, ["SEC"]),
    ("Coinbase wins dismissal of SEC lawsuit", None, True, ["SEC"]),
    ("Judge blocks CFPB rule capping overdraft fees", None, True, ["CFPB"]),
    ("Basel Committee agrees to delay crypto capital rules", None, True, ["BCBS"]),
    ("Japan's FSA to tighten rules on crypto insider trading", None, True, ["JFSA"]),
    ("China's PBOC cuts reserve requirement ratio to support growth", None, True, ["PBOC"]),
    ("MAS proposes new rules for stablecoin issuers", None, True, ["MAS"]),
    ("EU adopts 20th sanctions package against Russia", None, True, []),
    ("Ofwat fines Thames Water £120m for breaching rules", None, True, ["OFWAT"]),
    ("ESMA warns on risks of crypto staking products", None, True, ["ESMA"]),
    ("Brazil's Senate approves bill to regulate artificial intelligence", None, True, []),
    ("Brazil's central bank tightens rules for fintechs after cyberattack", None, True, ["BCB"]),
    ("Banks brace for tougher capital rules",
     "The Federal Reserve and the FDIC unveiled the Basel III endgame proposal on Tuesday.", True, ["FED", "FDIC"]),
    ("Fed's Powell testifies before Senate Banking Committee", None, True, ["FED"]),
    ("Apple unveils new iPhone with faster chip", None, False, []),
    ("Goldman Sachs profit beats estimates as trading surges", None, False, []),
    ("Bitcoin rises above $120,000 as ETF inflows grow", None, False, []),
    ("Stocks fall as Fed signals fewer rate cuts", None, False, []),
    ("Ibovespa sobe com expectativa de corte de juros pelo Copom", None, False, []),
    ("Oil prices rise on Middle East tensions", None, False, []),
    ("Tesla shares jump after SEC filing shows Musk bought $1bn of stock", None, False, []),
    ("Startup files for IPO", "The company disclosed the plan in a filing with the SEC on Monday.", False, []),
    ("Netflix stock soars after earnings beat; company raises guidance", None, False, []),
    ("Paramount rejects Skydance's revised takeover proposal", None, False, []),
    ("Inflation cools to 2.7% in November, CPI shows", None, False, []),
    ("Flamengo vence o Palmeiras e assume liderança do Brasileirão", None, False, []),
    ("SEC football: Georgia beats Alabama to win championship", None, False, []),
    ("Lakers beat Celtics in overtime thriller", None, False, []),
    ("Ex-jogador de futebol é preso por lavagem de dinheiro", None, False, []),
    ("Taylor Swift announces new album and world tour", None, False, []),
    ("Celebrity chef fined for tax evasion", None, False, []),
    ("Police arrest suspect in Manhattan shooting", None, False, []),
    ("Judge sentences man to 10 years for armed robbery", None, False, []),
    ("Man charged with murder of bank employee in Texas", None, False, []),
    ("Rio police kill 60 in favela raid", None, False, []),
    ("PF prende suspeitos de fraude bilionária no INSS", None, False, []),
    ("Polícia Federal deflagra operação contra lavagem de dinheiro com criptomoedas", None, False, []),
    ("Investigação da PF mira esquema de corrupção na prefeitura", None, False, []),
    ("Supreme Court hears arguments in birthright citizenship case", None, False, []),
    ("Judge rules Ripple's XRP sales did not violate securities laws", None, False, []),
    ("STF julga constitucionalidade da lei das estatais", None, False, []),
    ("Musk's X sues advertisers over boycott", None, False, []),
    ("Russia's FSB detains journalist accused of espionage", None, False, []),
    ("MAS O MERCADO AINDA DUVIDA DA RECUPERAÇÃO", None, False, []),
    ("Anbima divulga ranking de gestores de fundos", None, False, []),
    ("Mas a proposta ainda não convenceu investidores", None, False, []),
]


class PressMatchTest(unittest.TestCase):
    def test_headline_table(self):
        self.assertGreaterEqual(len(PRESS_CASES), 40)
        wrong = []
        for title, summary, accept, regs in PRESS_CASES:
            got = C.press_match(title, summary)
            if bool(got) != accept or (got and got["regulators"] != regs):
                wrong.append((title, accept, regs, got))
        self.assertEqual(wrong, [])

    def test_shape(self):
        got = C.press_match("SEC proposes new rules for crypto custody", "The SEC voted 3-2 on Wednesday.")
        self.assertEqual(set(got), {"score", "regulators", "areas"})
        self.assertEqual(got["regulators"], ["SEC"])
        self.assertIn("crypto", got["areas"])
        self.assertIsInstance(got["score"], float)
        self.assertGreaterEqual(got["score"], C.PRESS_THRESHOLD)
        self.assertIsNone(C.press_match("", None))
        self.assertIsNone(C.press_match(None, None))

    def test_title_weighs_more_than_lead(self):
        in_title = C.press_match("SEC proposes crypto custody rules", "Investors reacted calmly.")
        in_lead = C.press_match("Crypto custody shake-up", "The SEC proposed new rules on Wednesday for advisers.")
        self.assertIsNotNone(in_title)
        self.assertIsNotNone(in_lead)
        self.assertGreater(in_title["score"], in_lead["score"])
        self.assertEqual(in_lead["regulators"], ["SEC"])
        # Thin lead-only evidence (one regulator, one ordinary word) stays below the threshold.
        self.assertIsNone(C.press_match("Crypto custody shake-up", "The SEC proposes changes for advisers."))

    def test_vetoes_beat_regulators(self):
        self.assertIsNone(C.press_match("SEC championship: regulators of the gridiron fined", None))
        self.assertIsNone(C.press_match("CVM? Jogador do Flamengo é multado por gols", None))
        # A sport or crime lead stops a story whose title names no regulator…
        self.assertIsNone(C.press_match("New rules approved", "The football league approved new rules for clubs."))
        # …but not one whose title names a regulator.
        self.assertIsNotNone(C.press_match("CVM aprova novas regras para SAFs",
                                           "Clubes de futebol constituídos como SAF poderão emitir debêntures."))

    def test_court_story_needs_a_regulator(self):
        self.assertIsNone(C.press_match("Court upholds fine in lawsuit over tariffs", None))
        self.assertIsNotNone(C.press_match("Court upholds SEC fine over insider trading", None))
        self.assertIsNotNone(C.press_match("Supreme Court strikes down agency regulation of crypto", None))

    def test_all_caps_and_portuguese_bc(self):
        self.assertEqual(C.press_match("SEC PROPÕE NOVAS REGRAS PARA FUNDOS", None)["regulators"], ["SEC"])
        self.assertEqual(C.press_match("FED SINALIZA CORTE DE JUROS", None), None)       # FED ambiguous in caps
        self.assertEqual(C.press_match("BC define novas regras para o crédito consignado", None)["regulators"], ["BCB"])
        self.assertIsNone(C.press_match("BC Partners agrees to buy software maker", None))

    def test_regulators_in(self):
        self.assertEqual(C.regulators_in("Comissão de Valores Mobiliários e Banco Central do Brasil"), ["CVM", "BCB"])
        self.assertEqual(C.regulators_in("Banco Central Europeu e o Fed"), ["FED", "ECB"])
        self.assertEqual(C.regulators_in("FedEx and the Fed-up investors"), [])
        self.assertEqual(C.regulators_in("ESMA, EBA and EIOPA (the ESAs)"), ["ESMA", "EBA", "EIOPA"])
        self.assertEqual(C.regulators_in("According to a regulatory filing with the SEC"), [])
        self.assertEqual(C.regulators_in(None), [])

    def test_speed(self):
        import time
        titles = [t for t, *_ in PRESS_CASES] * 15
        t0 = time.perf_counter()
        for t in titles:
            C.press_match(t, "A lead of moderate length about markets, rules and the economy, as usual in feeds.")
        self.assertLess(time.perf_counter() - t0, 20.0)   # generous: ~1000 stories


if __name__ == "__main__":
    unittest.main()
