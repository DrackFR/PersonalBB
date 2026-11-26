"""DS / DOCV worker side: EDGAR full-text parsing, document types, readable text (HTML, PDF), call transcripts, excerpts,
facts, the merged search, trends, topic counts, the text cache and its privacy, SALT "docs". No network: the fixtures are
captured answers (tests/fixtures/docsearch, 2026-11-25) and every download is mocked."""

from _isolation import TMP as _TMP  # noqa: F401

import hashlib
import json
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from personalbb_worker import ai_exposure, config, docsearch, doctext, docviewer, nse, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import edgar, edgar_fts

FX = Path(__file__).parent / "fixtures" / "docsearch"
EFTS = json.loads((FX / "efts_8k.json").read_text("utf-8"))
HTML = (FX / "call_dgii.html").read_bytes()
SEC_URL = "https://www.sec.gov/Archives/edgar/data/854775/000085477526000029/dgii_q4xfy26xearningsxcall.htm"
CVM_URL = "https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?numProtocolo=1572673"
Q_HTML = b"""<html><head><title>Form 10-Q</title><style>p{}</style></head><body><ix:header><p>hidden xbrl</p></ix:header>
<p style="font-weight:700">Item 2. Management's Discussion</p>
<p>Revenue from generative AI reached $1.5 billion, up 20%, and
we expect
more by December 31, 2099.</p><p>Net income was $2,300 million (NASDAQ: DGII).</p>
<table><tr><td>Revenue</td><td>$</td><td>1,500</td><td>20</td><td>%</td></tr><tr><td>Cost</td><td>$</td><td>(700</td><td>)</td></tr></table>
<table><tr><td>&#8226;</td><td>Generative AI adoption is growing in every segment of the business.</td></tr></table>
<script>alert(1)</script></body></html>"""


def tearDownModule():
    """The database is shared by the suite: nothing of these tests stays in it (viewer stamps are reading history to NSE)."""
    conn = nse._db()
    conn.execute("DELETE FROM kv WHERE k LIKE 'doc:%' OR k LIKE 'fts%' OR k LIKE 'docsearch:%'")
    conn.execute("DELETE FROM nse_doc")
    conn.execute("DELETE FROM nse_pdoc")
    conn.execute("DELETE FROM nse_state WHERE src <> '_index'")
    conn.commit()
    for folder in (docsearch._text_dir(), docviewer._folder()):
        for p in folder.glob("*"):
            p.unlink(missing_ok=True)
    nse._state["refreshed"] = 0.0


def call(name: str):
    _, blocks, note = doctext.blocks_of((FX / name).read_bytes(), "html")
    return blocks, doctext.transcript(blocks), note


class EdgarFts(unittest.TestCase):
    def test_parse(self):
        d = edgar_fts.parse(EFTS)
        self.assertEqual(d["total"], 10)
        self.assertFalse(d["capped"])
        x = d["items"][0]
        self.assertEqual((x["company"], x["tickers"], x["form"], x["file_type"], x["date"]),
                         ("DIGI INTERNATIONAL INC", ["DGII"], "8-K", "EX-99.3", "2026-11-12"))
        self.assertEqual(x["url"], SEC_URL)
        self.assertEqual(d["facets"]["forms"], [{"key": "8-K", "n": 10}])
        self.assertTrue(all(e["cik"] for e in d["facets"]["entities"]))

    def test_params(self):
        p = edgar_fts.params(q='"generative ai"', forms=["8-K", "6-K"], ciks=["320193"], sics=["7372"], loc="D5", since="2026-01-01", until="2026-02-01", offset=100, sort="date")
        self.assertEqual(p, {"q": '"generative ai"', "forms": "8-K,6-K", "ciks": "0000320193", "sics": "7372", "locationCode": "D5", "locationType": "located",
                             "dateRange": "custom", "startdt": "2026-01-01", "enddt": "2026-02-01", "from": 100, "sort": "desc"})

    def test_company_and_sics(self):
        self.assertEqual(edgar_fts.company("WPP plc  (WPP, WPPGF)  (CIK 0000806968)"), {"name": "WPP plc", "tickers": ["WPP", "WPPGF"], "cik": "0000806968"})
        self.assertEqual(edgar_fts.company("Tidal Trust II  (CIK 0001924868)")["tickers"], [])
        self.assertEqual(edgar_fts.parse_sics("<tr><td>800</td><td>Office</td><td>FORESTRY</td></tr><tr><td>7372</td><td>O</td><td>SERVICES-PREPACKAGED SOFTWARE</td></tr>"),
                         {"0800": "Forestry", "7372": "Services-Prepackaged Software"})


class Types(unittest.TestCase):
    def test_sec(self):
        t = lambda **k: docsearch.sec_type({"form": "8-K", "file_type": "EX-99.1", "items": [], **k})  # noqa: E731
        self.assertEqual(t(file="dgii_q4xfy26xearningsxcall.htm"), "call")
        self.assertEqual(t(form="6-K", desc="INVESTOR PRESENTATION", file="ex99.htm"), "presentation")
        self.assertEqual(t(items=["2.02", "9.01"], file="ex991.htm"), "press")
        self.assertEqual(t(file_type="8-K", items=["5.02"], file="d8k.htm"), "current")
        self.assertEqual(t(form="10-K", file_type="10-K"), "annual")
        self.assertEqual(t(form="10-K", file_type="EX-10.1"), "filing")
        self.assertEqual(t(form="10-Q/A", file_type="10-Q/A"), "quarterly")
        self.assertEqual(t(form="CORRESP", file_type="CORRESP"), "letter")

    def test_cvm(self):
        self.assertEqual(docsearch.split_cvm("VALE S.A. Dados Econômico-Financeiros Press-release VALE3"), ("VALE S.A.", "Dados Econômico-Financeiros", "Press-release"))
        c, cat, _ = docsearch.split_cvm("MUNDIAL S.A Valores Mobiliários negociados e detidos (art. 11 da Instr. CVM nº 358) Posição Consolidada")
        self.assertEqual((c, cat[:19]), ("MUNDIAL S.A", "Valores Mobiliários"))
        self.assertEqual(docsearch.split_cvm("SEM CATEGORIA SA"), ("SEM CATEGORIA SA", "", ""))
        self.assertEqual(docsearch.cvm_type("Dados Econômico-Financeiros", "Press-release", "3T26"), "press")
        self.assertEqual(docsearch.cvm_type("Comunicado ao Mercado", "Apresentações a analistas/agentes do mercado", ""), "presentation")
        self.assertEqual(docsearch.cvm_type("Comunicado ao Mercado", "", "Transcrição da teleconferência"), "call")
        self.assertEqual(docsearch.cvm_type("Fato Relevante", "", "Política de Divulgação"), "current")


class Text(unittest.TestCase):
    def test_html_blocks(self):
        title, b, note = doctext.blocks_of(Q_HTML, "html")
        self.assertEqual(title, "Form 10-Q")
        self.assertIsNone(note)
        texts = [x["text"] for x in b]
        self.assertNotIn("hidden xbrl", " ".join(texts))
        self.assertNotIn("alert", " ".join(texts))
        self.assertTrue(b[0]["h"])
        self.assertIn("we expect more by December 31, 2099.", texts[1])  # source line breaks are spaces
        table = next(x for x in b if "rows" in x)
        self.assertEqual(table["rows"], [["Revenue", "$1,500", "20%"], ["Cost", "$(700)"]])
        self.assertTrue(texts[-1].startswith("• Generative AI"))
        self.assertEqual([x["id"] for x in b], [f"b{i}" for i in range(len(b))])

    def test_pages(self):
        s = "<html><body>" + "".join(f"<p>Company X | Report</p><p>{w} of paragraph {i} that goes on for a good while longer and is still without an end</p><p>Page {i} of 3</p>" for i, w in ((1, "Start"), (2, "Middle"), (3, "End"))) + "</body></html>"
        _, b = doctext.html_blocks(s)
        self.assertEqual(sum("Company X" in x["text"] for x in b), 1)  # the running header is kept once
        self.assertFalse(any(x["text"].startswith("Page ") for x in b))
        self.assertEqual(b[-1]["text"].count("paragraph"), 3)  # the paragraph cut by the page breaks is one again

    def test_pdf(self):
        _, b, note = doctext.blocks_of((FX / "aviso_petr4.pdf").read_bytes(), "pdf")
        self.assertIsNone(note)
        text = " ".join(x["text"] for x in b)
        self.assertIn("pagamento de dividendos referente ao 2T26", text)  # words the runs split are whole
        self.assertEqual(b[0]["page"], 1)
        _, b, note = doctext.blocks_of(b"%PDF-1.4 nothing here", "pdf")
        self.assertEqual(b, [])
        self.assertIn("PDF without extractable text", note)

    def test_other_kinds(self):
        self.assertEqual([x["text"] for x in doctext.blocks_of(b"One\n\nTwo", "txt")[1]], ["One", "Two"])
        self.assertIn("ZIP", doctext.blocks_of(b"PK", "zip")[2])


class Transcripts(unittest.TestCase):
    def test_list_and_roles(self):
        blocks, tr, _ = call("call_dgii.html")
        self.assertEqual(tr["type"], "earnings")
        self.assertTrue(tr["qa"])
        sides = {s["name"]: (s["side"], s["role"]) for s in tr["speakers"]}
        self.assertEqual(sides["Ron Konezny"], ("mgmt", "Chief Executive Officer and President"))
        self.assertEqual(sides["Tommy Moll"][0], "analyst")
        self.assertEqual(sides["Operator"][0], "operator")
        b = doctext.merge_turns(blocks)
        first = next(x for x in b if x.get("speaker") == "Jamie Loch")
        self.assertEqual(first["section"], "prepared")
        self.assertTrue(first["text"].startswith("Thank you. Good day, everyone"))
        self.assertEqual(next(x for x in b if x.get("speaker") == "Tommy Moll")["section"], "question")
        self.assertFalse(any("Page " in x["text"][:6] for x in b))

    def test_q_and_a_marks(self):
        blocks, tr, _ = call("call_lcii.html")
        sides = {s["name"]: s["side"] for s in tr["speakers"]}
        self.assertEqual((sides["Craig Kennison"], sides["John A. Sirpilla"]), ("analyst", "mgmt"))
        b = doctext.merge_turns(blocks)
        self.assertFalse(any(x["text"] in ("Q", "A") for x in b))

    def test_moderator_without_a_list(self):
        blocks, tr, _ = call("call_rdy.html")
        sides = {s["name"]: s["side"] for s in tr["speakers"]}
        self.assertEqual(sides["Aishwarya Sitharam"], "operator")
        self.assertIn("analyst", sides.values())

    def test_a_report_is_not_a_call(self):
        blocks = [{"id": f"b{i}", "text": t} for i, t in enumerate(["Six Months Ended", "Fiscal Year", "We will hold a conference call.", "Six Months Ended", "100", "Fiscal Year", "200",
                                                                    "Six Months Ended", "300", "Fiscal Year", "400", "Six Months Ended", "500", "Fiscal Year", "600"])]
        self.assertIsNone(doctext.transcript(blocks))
        self.assertNotIn("speaker", blocks[1])


class Excerpts(unittest.TestCase):
    def test_phrase_and_marks(self):
        _, b, _ = doctext.blocks_of(Q_HTML, "html")
        e = doctext.excerpts(b, '"generative ai"', 5)
        self.assertEqual((e["total"], e["hits"]), (2, 2))
        self.assertIn("\x02generative AI\x03", e["items"][0]["text"])
        self.assertEqual(doctext.excerpts(b, '"not here at all"', 5)["items"], [])
        self.assertEqual(doctext.excerpts(b, "", 5)["total"], 0)

    def test_accents_and_window(self):
        long = "x " * 400 + "projeção de receita" + " y" * 400
        m, n = doctext.mark(long, doctext.term_regex("projecao"), 120)
        self.assertEqual(n, 1)
        self.assertIn("\x02projeção\x03", m)
        self.assertLess(len(m), 160)
        self.assertEqual(len(doctext.fold("ação № ﬁ")), len("ação № ﬁ"))

    def test_query_terms(self):
        self.assertEqual(doctext.query_terms('"Generative AI" margem -risco OR x'), (["generative ai"], ["margem", "x"]))

    def test_sections(self):
        blocks, _, _ = call("call_dgii.html")
        b = doctext.merge_turns(blocks)
        q = doctext.excerpts(b, "question", 50, "question")
        self.assertTrue(all(i["section"] == "question" for i in q["items"]))


class Facts(unittest.TestCase):
    def test_facts(self):
        _, b, _ = doctext.blocks_of(Q_HTML, "html")
        f = doctext.facts(b, "2026-11-25")
        self.assertEqual(f["money"][0]["value"], "$2,300 million")  # the largest first
        self.assertEqual(f["future_dates"][0]["date"], "2099-12-31")
        self.assertEqual(f["us_tickers"], ["DGII"])
        self.assertIn("20%", [p["value"] for p in f["percents"]])
        self.assertEqual(doctext.amount("R$ 1.234,5 milhões"), 1234.5e6)
        self.assertEqual(doctext.amount("US$ 2 billion"), 2e9)
        self.assertEqual(doctext.dates_in("em 5 de março de 2026 e 01/02/2027"), ["2026-03-05", "2027-02-01"])

    def test_topics(self):
        ids = [x["id"] for x in doctext.topics_of("A receita com IA generativa e as margens; receitas maiores")]
        self.assertEqual(ids[0], "revenue")
        self.assertTrue({"genai", "margins"} <= set(ids))


class Query(unittest.TestCase):
    def test_validation(self):
        for bad in ({"since": "ontem"}, {"doctype": "x"}, {"topic": "x"}, {"q": "a" * 301}):
            with self.assertRaises(ValueError):
                docsearch.parse_query(bad)
        x = docsearch.parse_query({"q": " “generative   ai” ", "forms": "10-K,8-K", "on": "sec,zzz", "page": "2", "loc": "d5"})
        self.assertEqual((x.q, x.forms, x.on, x.page, x.loc), ('"generative ai"', ("10-K", "8-K"), ("sec",), 2, "D5"))

    def test_securities(self):
        with mock.patch.object(edgar, "lookup", lambda t: {"cik": 1045810, "name": "NVIDIA CORP"} if t == "NVDA" else None):
            s = docsearch.resolve_secs("NVDA US Equity, petr4, AAPLX.US, 12??")
        self.assertEqual(s["ciks"], ["0001045810"])
        self.assertEqual(s["br"], ["PETR4"])
        self.assertEqual(s["unresolved"], ["AAPLX.US", "12??"])


class Search(unittest.TestCase):
    def setUp(self):
        conn = nse._db()
        conn.execute("DELETE FROM nse_doc")
        conn.execute("DELETE FROM kv WHERE k LIKE 'fts%' OR k LIKE 'doc:%'")
        nse._upsert(conn, [nse._filing_doc("CVM:1:1", "cvm", "2026-09-29", "Pagamento de dividendos", "PETROBRAS", "Aviso aos Acionistas", "Outros", ["PETR4"], CVM_URL),
                           {"key": "news:1", "source": "news", "date": "2026-11-20T10:00:00", "title": "Petrobras paga dividendos", "body": "A receita subiu", "tags": "X PETR4",
                            "link": "https://www.infomoney.com.br/a", "tickers": " PETR4 "}])
        conn.commit()
        self.patches = [mock.patch.object(docsearch, "_ensure_cvm_index", lambda: None), mock.patch.object(edgar_fts, "_headers", lambda: {}),
                        mock.patch.object(edgar_fts, "get_bytes", lambda *a, **k: json.dumps(EFTS).encode()), mock.patch.object(edgar_fts, "sic_names", lambda: {"3576": "Computer Equipment"}),
                        mock.patch.object(nse, "refresh", lambda *a, **k: {})]
        for p in self.patches:
            p.start()
        nse._state["refreshed"] = 1e12

    def tearDown(self):
        for p in self.patches:
            p.stop()
        nse._state["refreshed"] = 0.0

    def run_search(self, **q):
        return docsearch.search({"on": "sec,cvm,news", **q})

    def test_merged(self):
        r = self.run_search(q="dividendos")
        prov = [i["provider"] for i in r["items"]]
        self.assertEqual(prov[:4], ["sec", "sec", "cvm", "news"])  # turn by turn
        self.assertEqual({s["id"]: s["total"] for s in r["status"]}, {"sec": 10, "cvm": 1, "news": 1})
        cvm = next(i for i in r["items"] if i["provider"] == "cvm")
        self.assertEqual((cvm["company"], cvm["form"], cvm["type"], cvm["date"]), ("PETROBRAS", "Aviso aos Acionistas", "current", "2026-09-29"))
        self.assertEqual(next(i for i in r["items"] if i["provider"] == "news")["source"], "infomoney.com.br")
        f = r["facets"]
        self.assertEqual(f["forms"], [{"key": "8-K", "n": 10}])
        self.assertEqual({p["key"] for p in f["providers"]}, {"SEC EDGAR", "CVM", "infomoney.com.br"})
        self.assertIn({"key": "Aviso aos Acionistas", "n": 1}, f["cats"])

    def test_by_date_and_source(self):
        r = self.run_search(q="dividendos", sort="date")
        days = [i["date"] for i in r["items"]]
        self.assertEqual(days, sorted(days, reverse=True))
        r = self.run_search(q="dividendos", source="CVM")
        self.assertEqual([i["provider"] for i in r["items"]], ["cvm"])

    def test_securities_route_providers(self):
        r = self.run_search(q="dividendos", sec="PETR4")
        st = {s["id"]: s for s in r["status"]}
        self.assertIn("skipped", st["sec"])
        self.assertEqual(st["cvm"]["total"], 1)

    def test_an_error_is_shown_and_the_rest_stands(self):
        with mock.patch.object(edgar_fts, "get_bytes", side_effect=SourceError("SEC EDGAR", "HTTP 503", 503)):
            r = self.run_search(q="dividendos", since="2026-01-01")
        st = {s["id"]: s for s in r["status"]}
        self.assertIn("503", st["sec"]["error"])
        self.assertEqual(st["cvm"]["total"], 1)

    def test_without_the_sec_contact(self):
        with mock.patch.object(edgar_fts, "_headers", side_effect=SourceError("SEC EDGAR", "defina seu contato em SOURCES (SEC_USER_AGENT)")):
            r = self.run_search(q="dividendos")
        self.assertIn("SEC_USER_AGENT", {s["id"]: s for s in r["status"]}["sec"]["error"])

    def test_call_clauses_keep_exhibits_once(self):
        r = docsearch.search({"q": "dividend", "doctype": "call", "on": "sec"})
        self.assertEqual([i["type"] for i in r["items"]], ["call"])  # 1 exhibit; the 8-K covers are dropped, repeats merged
        self.assertEqual(r["items"][0]["check"], "transcript")

    def test_personal_only_when_asked(self):
        conn = nse._db()
        conn.execute("DELETE FROM nse_pdoc")
        nse._upsert(conn, [{"key": "doc:x", "source": "doc", "date": "2026-11-01", "title": "Aberto", "body": "dividendos extraordinários", "link": SEC_URL}], "nse_pdoc")
        conn.commit()
        self.assertFalse(docsearch.search({"q": "dividendos", "on": "doc"})["items"])
        r = docsearch.search({"q": "dividendos", "on": "doc", "personal": "1"})
        self.assertTrue(r["items"][0]["personal"])
        conn.execute("DELETE FROM nse_pdoc")
        conn.commit()

    def test_trends_are_counts(self):
        t = docsearch.trends({"q": "dividendos", "on": "sec,cvm,news"})
        self.assertEqual(len(t["months"]), 24)
        self.assertTrue(all(m["sec"] == 10 for m in t["months"]))
        self.assertEqual(sum(m["cvm"] or 0 for m in t["months"]) + sum(m["news"] or 0 for m in t["months"]), 2 if date.today() < date(2028, 8, 1) else 0)
        self.assertTrue(t["complete"])

    def test_landing_trend_counts_the_local_index(self):
        # DS with no search: no EDGAR call, and the local index (CVM + news) counted per month instead of all blank
        t = docsearch.trends({"on": "sec,cvm,news"})
        self.assertEqual(t["errors"], {})
        self.assertFalse(t["has_sec"])
        self.assertTrue(all(m["sec"] is None for m in t["months"]))
        local = sum(m["cvm"] or 0 for m in t["months"]) + sum(m["news"] or 0 for m in t["months"])
        withq = docsearch.trends({"q": "dividendos", "on": "cvm,news"})
        self.assertGreaterEqual(local, sum(m["cvm"] or 0 for m in withq["months"]) + sum(m["news"] or 0 for m in withq["months"]))

    def test_topic_counts(self):
        t = docsearch.topic_counts({"q": "dividendos", "on": "sec"})
        self.assertEqual({x["key"] for x in t["topics"]}, set(doctext.TOPICS))
        self.assertEqual(docsearch.topic_counts({"q": ""})["topics"], [])

    def test_salt_hits(self):
        rule = {"id": 7, "words": "generative ai", "ticker": None, "last_checked_at": None, "last_seen": None}
        first = docsearch.salt_hits([rule])[7]
        self.assertEqual(first["items"], [])  # baseline
        self.assertEqual(len(first["seen"]), 3)
        later = docsearch.salt_hits([{**rule, "last_seen": json.dumps({"ids": first["seen"][1:]})}])[7]
        self.assertEqual([i["id"] for i in later["items"]], [first["seen"][0]])
        recent = {**rule, "last_checked_at": docsearch.now_iso()}
        self.assertEqual(docsearch.salt_hits([recent]), {})


class Months(unittest.TestCase):
    def test_fomc_minutes_url(self):
        f = docsearch.fomc_minutes_url
        self.assertEqual(f("Minutes of the Federal Open Market Committee, September 15-16, 2026"), "https://www.federalreserve.gov/monetarypolicy/fomcminutes20260916.htm")
        self.assertEqual(f("Minutes of the Federal Open Market Committee, January 31-February 1, 2023"), "https://www.federalreserve.gov/monetarypolicy/fomcminutes20230201.htm")
        self.assertIsNone(f("Federal Reserve issues FOMC statement"))

    def test_months_back(self):
        m = docsearch.months_back(3, date(2026, 1, 15))
        self.assertEqual(m, [("2025-11", "2025-11-01", "2025-11-30"), ("2025-12", "2025-12-01", "2025-12-31"), ("2026-01", "2026-01-01", "2026-01-15")])


class Load(unittest.TestCase):
    def setUp(self):
        for p in docsearch._text_dir().glob("*"):
            p.unlink()
        conn = store.db()
        conn.execute("DELETE FROM kv WHERE k LIKE 'doc:%'")
        conn.commit()

    def test_excerpts_do_not_open_the_document(self):
        with mock.patch.object(docviewer, "get_bytes", return_value=HTML) as g, mock.patch("personalbb_worker.sources.edgar._headers", lambda: {}):
            e = docsearch.h_excerpts({"url": SEC_URL, "q": "pipeline", "n": "2"})
            docsearch.h_excerpts({"url": SEC_URL, "q": "pipeline", "n": "2"})
        self.assertEqual(g.call_count, 1)  # cached text
        self.assertTrue(e["items"])
        self.assertEqual(e["transcript"]["type"], "earnings")
        self.assertIsNone(store.kv_get(f"doc:{SEC_URL}"))  # no reading history
        self.assertTrue(any(config.DATA_DIR.joinpath("doctext").iterdir()))

    def test_text_is_the_stamped_document(self):
        with mock.patch.object(docviewer, "get_bytes", return_value=HTML), mock.patch("personalbb_worker.sources.edgar._headers", lambda: {}):
            d = docviewer.h_text({"url": SEC_URL})
        self.assertEqual(d["stamp"]["sha256"], hashlib.sha256(HTML).hexdigest())
        self.assertEqual(d["sha256"], d["stamp"]["sha256"])
        self.assertTrue(d["blocks"] and d["transcript"]["qa"])
        self.assertIsNotNone(store.kv_get(f"doc:{SEC_URL}"))

    def test_history_free(self):
        with mock.patch.object(docviewer, "get_bytes", return_value=HTML), mock.patch("personalbb_worker.sources.edgar._headers", lambda: {}), ai_exposure.model_call(False):
            docsearch.load(SEC_URL)
            with self.assertRaises(LookupError):
                docsearch.load("report:0123456789abcdef")
        self.assertFalse(list(config.DATA_DIR.joinpath("doctext").iterdir()))
        self.assertIsNone(store.kv_get(f"doc:{SEC_URL}"))

    def test_only_allowlisted_hosts(self):
        with self.assertRaises(ValueError):
            docsearch.load("https://example.com/a.htm")
        for host in ("www.ecb.europa.eu", "www.bankofengland.co.uk", "www.boj.or.jp"):
            self.assertTrue(docviewer.source_of(f"https://{host}/x.html"))

    def test_translate_estimate_costs_nothing(self):
        from personalbb_worker import ai
        with mock.patch.object(docviewer, "get_bytes", return_value=Q_HTML), mock.patch("personalbb_worker.sources.edgar._headers", lambda: {}), mock.patch.object(ai, "call") as c:
            r = docsearch.translate({"url": SEC_URL, "ids": ["b1", "b2", "nope"], "lang": "en", "estimate": True})
        self.assertEqual(r["pending"], 2)
        self.assertGreater(r["est_usd"], 0)
        c.assert_not_called()

    def test_translate_caches(self):
        from personalbb_worker import ai
        ans = {"content": [{"type": "text", "text": json.dumps({"items": [{"n": 1, "tr": "Receita…"}]})}], "_cost": 0.001, "stop_reason": "end_turn"}
        with mock.patch.object(docviewer, "get_bytes", return_value=Q_HTML), mock.patch("personalbb_worker.sources.edgar._headers", lambda: {}), \
                mock.patch.object(ai, "call", return_value=ans) as c, mock.patch.object(ai, "_key", lambda: "k"), mock.patch.object(ai, "require_consent", lambda: None):
            r = docsearch.translate({"url": SEC_URL, "ids": ["b1"], "lang": "pt"})
            again = docsearch.translate({"url": SEC_URL, "ids": ["b1"], "lang": "pt"})
        self.assertEqual((r["items"], r["pending"]), ({"b1": "Receita…"}, 0))
        self.assertEqual(again["items"], r["items"])
        self.assertEqual(c.call_count, 1)


if __name__ == "__main__":
    unittest.main()
