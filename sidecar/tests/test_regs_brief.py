import _isolation  # noqa: F401 — must come first (throwaway state/data dirs, test profile)

import hashlib
import json
import sys
import types
import unittest
from unittest import mock

from personalbb_worker import ai, ai_exposure, apidoc, docviewer, regs_brief, store
from personalbb_worker.net import SourceError

# regs.py (store and routes) is written in parallel: use it when it imports, else a stand-in module for the tests.
try:
    from personalbb_worker import regs as REGS
    _FAKE = None
except Exception:  # noqa: BLE001 — absent or half-written: the brief only needs regs.get_item
    REGS = _FAKE = types.ModuleType("personalbb_worker.regs")
    REGS.get_item = lambda key: None


def setUpModule():
    if _FAKE is not None:
        sys.modules.setdefault("personalbb_worker.regs", _FAKE)


def tearDownModule():
    if _FAKE is not None and sys.modules.get("personalbb_worker.regs") is _FAKE:
        del sys.modules["personalbb_worker.regs"]


def _key(name: str) -> str:
    return hashlib.sha1(name.encode()).hexdigest()[:20]


def _item(name: str, **kw) -> dict:
    it = {"key": _key(name), "title": f"SEC proposes amendments to Rule 15c3-3 ({name})", "summary": "The Commission proposed amendments.",
          "url": "https://www.example.org/news/1", "doc_url": None, "regulator": "SEC", "publisher": "Securities and Exchange Commission",
          "feed": "fedreg_sec", "feed_name": "Federal Register: SEC", "jurisdiction": "US", "region": "AMER", "type": "proposal",
          "stage": "open", "areas": ["market"], "ref": "File No. S7-2026-40", "comment_close": "2027-01-23", "effective_on": None,
          "published_at": "2026-11-24T05:00:00Z", "first_seen": "2026-11-24T06:00:00Z", "updated_at": None, "significant": True,
          "lang": "en", "licence": "Public domain", "text": "none", "abstract": None, "extra": {"docket_ids": ["S7-2026-40"]}}
    it.update(kw)
    return it


BRIEF = {"headline": "SEC proposes changes to the customer protection rule", "summary": "The SEC proposed amendments.",
         "context": "The rule dates from 1972.", "changes": ["Daily reserve computation", "  "],
         "affected": ["Broker-dealers"], "dates": [{"label": "Comment deadline", "date": "2027-01-23"}, {"label": "Effective date", "date": None}],
         "next_steps": "Comments are due; a final rule may follow."}


def _msg(brief=BRIEF, stop="end_turn"):
    return {"content": [{"type": "text", "text": json.dumps(brief)}], "model": "claude-opus-5-5", "_cost": 0.01234, "stop_reason": stop}


def _bytes(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


LONG_ART = " ".join(["As instituições financeiras devem observar os requisitos desta Resolução na oferta de crédito."] * 6)
BCB_JS = {"navegacao": None, "view": "views/exibenormativo.aspx", "conteudo": [{
    "Titulo": "Resolução CMN N° 5.350", "Tipo": "Resolução CMN", "DOU": "Publicada no DOU de 27/11/2026, Seção 1, p. 166/167.",
    "Data": "2026-11-25T21:35:00Z", "Numero": 5350.0, "Assunto": "Altera a Resolução CMN nº 5.004, de 24 de março de 2022.",
    "Revogado": False, "Cancelado": False,
    "Texto": "<div><title>Corec - Portabilidade</title><p>RESOLUÇÃO CMN Nº 5.350, DE 25 DE NOVEMBRO DE 2026</p>"
             "<p>Altera a Resolução CMN nº 5.004, de 24 de março de 2022.</p>"
             f"<p>Art. 1º {LONG_ART}</p><p>Art. 2º Esta Resolução entra em vigor em 1º de março de 2027.</p></div>"}]}
BCB_EMPTY = {"navegacao": None, "view": "views/exibenormativo.aspx", "conteudo": []}
BCB_URL = "https://www.bcb.gov.br//estabilidadefinanceira/exibenormativo?tipo=Resolu%C3%A7%C3%A3o+CMN&numero=5350"


class _Base(unittest.TestCase):
    def setUp(self):
        self.items: dict[str, dict] = {}
        p = mock.patch.object(REGS, "get_item", side_effect=lambda k: self.items.get(k), create=True)
        p.start()
        self.addCleanup(p.stop)

    def add(self, it: dict) -> dict:
        self.items[it["key"]] = it
        return it


class LinkTest(unittest.TestCase):
    def test_federal_register_goes_to_govinfo(self):
        self.assertEqual(regs_brief._rewrite("https://www.federalregister.gov/documents/2026/11/30/2026-24209/data-reporting"),
                         "https://www.govinfo.gov/content/pkg/FR-2026-11-30/html/2026-24209.htm")
        self.assertEqual(regs_brief._rewrite("https://www.govinfo.gov/content/pkg/FR-2026-11-30/pdf/2026-24209.pdf"),
                         "https://www.govinfo.gov/content/pkg/FR-2026-11-30/html/2026-24209.htm")
        self.assertIsNone(regs_brief._rewrite("https://www.sec.gov/rules/proposed/2026/34-1.pdf"))
        it = _item("fr", url="https://www.federalregister.gov/documents/2026/11/30/2026-24209/x", doc_url=None)
        self.assertEqual(regs_brief._candidates(it)[0], "https://www.govinfo.gov/content/pkg/FR-2026-11-30/html/2026-24209.htm")

    def test_api_text_sources(self):
        s = regs_brief.special(BCB_URL)
        self.assertEqual((s["kind"], s["tipo"], s["numero"]), ("bcb", "Resolução CMN", "5350"))
        self.assertEqual(s["web"], "https://www.bcb.gov.br/estabilidadefinanceira/exibenormativo?tipo=Resolu%C3%A7%C3%A3o%20CMN&numero=5350")
        api = regs_brief.special("https://www.bcb.gov.br/api/conteudo/app/normativos/exibeoutrasnormas?p1=Comunicado&p2=46.420")
        self.assertEqual((api["tipo"], api["numero"]), ("Comunicado", "46420"))
        ec = regs_brief.special("https://ec.europa.eu/commission/presscorner/detail/en/ip_26_2665")
        self.assertEqual((ec["kind"], ec["ref"], ec["lang"]), ("ec", "IP/26/2665", "en"))
        sfc = regs_brief.special("https://apps.sfc.hk/edistributionWeb/gateway/EN/circular/aml/doc?refNo=26EC81")
        self.assertEqual((sfc["what"], sfc["ref"], sfc["lang"]), ("circular", "26EC81", "EN"))
        news = regs_brief.special("https://apps.sfc.hk/edistributionWeb/gateway/EN/news-and-announcements/news/doc?refNo=26PR187")
        self.assertEqual(news["what"], "news")
        uk = regs_brief.special("https://www.gov.uk/government/consultations/payments-regulation")
        self.assertEqual((uk["kind"], uk["path"]), ("govuk", "/government/consultations/payments-regulation"))
        for url in ("https://www.gov.uk/search/all", "https://www.gov.uk/government/organisations/hm-treasury",
                    "https://www.bcb.gov.br/detalhenoticia/1/nota", "http://www.gov.uk/government/x/y",
                    "https://www.federalreserve.gov/newsevents/pressreleases/bcreg20261201a.htm"):
            self.assertIsNone(regs_brief.special(url), url)


class DocRouteTest(_Base):
    BLOCKS = [{"id": "b0", "text": "SR 26-1: Guidance on liquidity risk", "h": True},
              {"id": "b1", "text": "The Federal Reserve is issuing guidance. " * 20, "page": 2}]

    def _text(self, **kw):
        d = {"url": "u", "title": "SR 26-1", "kind": "html", "source": "Federal Reserve", "blocks": self.BLOCKS, "note": None,
             "fetched_at": "2026-12-01T10:00:00Z", "stamp": {"sha256": "0" * 64, "kind": "html"}}
        d.update(kw)
        return d

    def test_show_on_a_viewer_host(self):
        it = self.add(_item("fed", text="show", url="https://www.federalreserve.gov/supervisionreg/srletters/SR2601.htm"))
        with mock.patch("personalbb_worker.docsearch.text", return_value=self._text()) as t:
            out = regs_brief.h_doc({}, it["key"])
        t.assert_called_once_with("https://www.federalreserve.gov/supervisionreg/srletters/SR2601.htm", refresh=False)
        self.assertEqual((out["show"], out["viewable"], out["source"], out["kind"], out["licence"]), (True, True, "Federal Reserve", "html", "Public domain"))
        self.assertEqual(out["blocks"][0], {"id": "b0", "text": "SR 26-1: Guidance on liquidity risk", "h": 1})
        self.assertEqual(out["blocks"][1]["page"], 2)
        self.assertEqual(out["chars"], sum(len(b["text"]) for b in self.BLOCKS))
        self.assertNotIn("unavailable", out)

    def test_brief_and_none_never_read_the_text(self):
        brief = self.add(_item("brief", text="brief", url="https://www.federalreserve.gov/x.htm", licence="EU reuse"))
        none = self.add(_item("none", text="none"))
        with mock.patch("personalbb_worker.docsearch.text", side_effect=AssertionError("no fetch")):
            b = regs_brief.h_doc({}, brief["key"])
            n = regs_brief.h_doc({}, none["key"])
        self.assertEqual((b["show"], b["viewable"], b["unavailable"], b["licence"]), (False, True, regs_brief.LIC_BRIEF, "EU reuse"))
        self.assertNotIn("blocks", b)
        self.assertEqual((n["show"], n["viewable"], n["unavailable"]), (False, False, regs_brief.LIC_NONE))

    def test_host_not_allowed_then_allowed(self):
        it = self.add(_item("govinfo", text="show", url="https://www.federalregister.gov/documents/2026/11/30/2026-24209/x"))
        hosts = {h: s for h, s in docviewer.HOSTS.items() if h != "www.govinfo.gov"}
        with mock.patch.dict(docviewer.HOSTS, hosts, clear=True),                 mock.patch("personalbb_worker.docsearch.text", side_effect=AssertionError("no fetch")):
            out = regs_brief.h_doc({}, it["key"])
        self.assertEqual((out["unavailable"], out["viewable"], out["url"]),
                         (regs_brief.NOT_ALLOWED, False, "https://www.govinfo.gov/content/pkg/FR-2026-11-30/html/2026-24209.htm"))
        with mock.patch.dict(docviewer.HOSTS, {"www.govinfo.gov": "Federal Register"}), \
                mock.patch("personalbb_worker.docsearch.text", return_value=self._text()) as t:
            out = regs_brief.h_doc({"refresh": "1"}, it["key"])
        t.assert_called_once_with("https://www.govinfo.gov/content/pkg/FR-2026-11-30/html/2026-24209.htm", refresh=True)
        self.assertTrue(out["viewable"])
        self.assertEqual((len(out["blocks"]), out["source"]), (2, "Federal Reserve"))
        # a host registered under the REGS net source is labelled with the item's publisher
        with mock.patch.dict(docviewer.HOSTS, {"www.govinfo.gov": regs_brief.SOURCE}), \
                mock.patch("personalbb_worker.docsearch.text", return_value=self._text(source=regs_brief.SOURCE)):
            out = regs_brief.h_doc({}, it["key"])
        self.assertEqual(out["source"], "Securities and Exchange Commission")

    def test_pre_page_is_cut_into_paragraphs(self):
        sha = hashlib.sha256(b"govinfo-sample").hexdigest()
        body = "\n\n".join(f"Paragraph {i} of the rule text. " + "The Commission adopts the amendments. " * 12 for i in range(60))
        page = ("<html><head><title>Federal Register</title></head><body><pre>\n[Federal Register Volume 91]\n\n"
                "SUMMARY:\n\n" + body[:20000] + "\n\n[[Page 77290]]\n\n" + body[20000:] + "\n</pre></body></html>")
        (docviewer._folder() / f"{sha}.html").write_bytes(page.encode())
        big = [{"id": "b0", "text": " ".join(page.split()), "h": True}]
        it = self.add(_item("pre", text="show", url="https://www.federalreserve.gov/pre.htm"))
        with mock.patch("personalbb_worker.docsearch.text", return_value=self._text(blocks=big, stamp={"sha256": sha, "kind": "html"})):
            out = regs_brief.h_doc({}, it["key"])
        self.assertGreater(len(out["blocks"]), 50)
        self.assertTrue(all(len(b["text"]) < regs_brief.BIG_BLOCK for b in out["blocks"]))
        self.assertEqual(out["blocks"][1], {"id": "b1", "text": "SUMMARY:", "h": 1})
        self.assertEqual(out["blocks"][-1]["page"], 77290)
        # without the stored bytes (the assistant's history-free read) the dump is cut by length
        with mock.patch("personalbb_worker.docsearch.text", return_value=self._text(blocks=big, stamp={"sha256": sha, "kind": "html", "transient": True})):
            out = regs_brief.h_doc({}, it["key"])
        self.assertTrue(all(len(b["text"]) <= regs_brief.CHUNK for b in out["blocks"]))
        self.assertGreaterEqual(len(out["blocks"]), len(big[0]["text"]) // regs_brief.CHUNK)
        self.assertEqual("".join(b["text"] for b in out["blocks"]).replace(" ", ""), big[0]["text"].replace(" ", ""))

    def test_long_document_is_cut_for_the_reader(self):
        blocks = [{"id": f"b{i}", "text": "x" * 10_000} for i in range(40)]
        it = self.add(_item("long", text="show", url="https://www.federalreserve.gov/long.htm"))
        with mock.patch("personalbb_worker.docsearch.text", return_value=self._text(blocks=blocks)):
            out = regs_brief.h_doc({}, it["key"])
        self.assertEqual(len(out["blocks"]), 25)
        self.assertEqual(out["chars"], 400_000)
        self.assertIn("DOCV", out["note"][1])

    def test_failures_answer_unavailable(self):
        it = self.add(_item("fail", text="show", url="https://www.federalreserve.gov/fail.htm"))
        with mock.patch("personalbb_worker.docsearch.text", side_effect=SourceError("Federal Reserve", "HTTP 503", 503)):
            out = regs_brief.h_doc({}, it["key"])
        self.assertIn("Could not download", out["unavailable"][1])
        with mock.patch("personalbb_worker.docsearch.text", return_value=self._text(blocks=[], note="documento sem texto / document has no text")):
            out = regs_brief.h_doc({}, it["key"])
        self.assertEqual(out["unavailable"], ["documento sem texto", "document has no text"])
        with mock.patch("personalbb_worker.docsearch.text", return_value=self._text(blocks=[{"id": "b0", "text": "Loading…"}])):
            out = regs_brief.h_doc({}, it["key"])
        self.assertEqual(out["unavailable"], regs_brief.SHORT)
        no_link = self.add(_item("nolink", text="show", url="", doc_url=None))
        self.assertEqual(regs_brief.h_doc({}, no_link["key"])["unavailable"], regs_brief.NO_LINK)

    def test_bad_and_unknown_keys(self):
        with self.assertRaises(ValueError):
            regs_brief.h_doc({}, "nope")
        with self.assertRaises(LookupError):
            regs_brief.h_doc({}, _key("missing"))


class BcbTest(_Base):
    def _get(self, answers: list):
        calls = []

        def get(url, source, timeout=60, headers=None):
            calls.append((url, source))
            return _bytes(answers.pop(0))
        return calls, get

    def test_normativo_text_cached_in_kv(self):
        it = self.add(_item("bcb", text="show", url=BCB_URL, regulator="CMN", licence="Ato oficial"))
        calls, get = self._get([BCB_JS])
        with mock.patch.object(regs_brief, "get_bytes", side_effect=get), mock.patch.object(regs_brief, "_pause"):
            out = regs_brief.h_doc({}, it["key"])
            again = regs_brief.h_doc({}, it["key"])
        self.assertEqual(calls, [("https://www.bcb.gov.br/api/conteudo/app/normativos/exibenormativo?p1=Resolu%C3%A7%C3%A3o%20CMN&p2=5350",
                                  "Regulatory feeds")])
        texts = [b["text"] for b in out["blocks"]]
        self.assertEqual(texts[0], "RESOLUÇÃO CMN Nº 5.350, DE 25 DE NOVEMBRO DE 2026")  # the <title> of the body is dropped, the title not repeated
        self.assertEqual(texts[-1], "Publicada no DOU de 27/11/2026, Seção 1, p. 166/167.")
        self.assertEqual((out["source"], out["viewable"], out["show"]), ("Banco Central do Brasil", False, True))
        self.assertTrue(out["url"].startswith("https://www.bcb.gov.br/estabilidadefinanceira/exibenormativo?"))
        self.assertEqual(again["blocks"], out["blocks"])
        ck = "regs:doc:" + hashlib.sha1("bcb:Resolução CMN:5350".encode()).hexdigest()
        self.assertIn("RESOLUÇÃO CMN", store.kv_get(ck))

    def test_comunicado_falls_back_to_the_other_endpoint_and_empty_is_not_cached(self):
        url = "https://www.bcb.gov.br//estabilidadefinanceira/exibenormativo?tipo=Comunicado&numero=46420"
        it = self.add(_item("com", text="show", url=url))
        calls, get = self._get([BCB_EMPTY, BCB_EMPTY])
        with mock.patch.object(regs_brief, "get_bytes", side_effect=get), mock.patch.object(regs_brief, "_pause") as pause:
            out = regs_brief.h_doc({}, it["key"])
        self.assertEqual([c[0].split("?")[0].rsplit("/", 1)[1] for c in calls], ["exibeoutrasnormas", "exibenormativo"])
        self.assertEqual(pause.call_count, 1)
        self.assertEqual(out["unavailable"], regs_brief.NO_TEXT)
        self.assertIsNone(store.kv_get("regs:doc:" + hashlib.sha1(b"bcb:Comunicado:46420").hexdigest()))
        calls, get = self._get([BCB_EMPTY, BCB_JS])
        with mock.patch.object(regs_brief, "get_bytes", side_effect=get), mock.patch.object(regs_brief, "_pause"):
            out = regs_brief.h_doc({}, it["key"])
        self.assertEqual(len(calls), 2)
        self.assertGreater(len(out["blocks"]), 3)

    def test_history_free_reads_and_writes_no_cache(self):
        url = BCB_URL.replace("5350", "5351")
        it = self.add(_item("bcb-free", text="show", url=url))
        calls, get = self._get([BCB_JS, BCB_JS])
        with mock.patch.object(regs_brief, "get_bytes", side_effect=get), ai_exposure.model_call(False):
            regs_brief.h_doc({}, it["key"])
            regs_brief.h_doc({}, it["key"])
        self.assertEqual(len(calls), 2)
        self.assertIsNone(store.kv_get("regs:doc:" + hashlib.sha1("bcb:Resolução CMN:5351".encode()).hexdigest()))

    def test_network_failure(self):
        it = self.add(_item("bcb-down", text="show", url=BCB_URL.replace("5350", "5352")))
        with mock.patch.object(regs_brief, "get_bytes", side_effect=SourceError("Regulatory feeds", "HTTP 500", 500)):
            out = regs_brief.h_doc({}, it["key"])
        self.assertIn("Não foi possível baixar", out["unavailable"][0])


class OtherSourcesTest(unittest.TestCase):
    def test_ec_press_corner(self):
        spec = regs_brief.special("https://ec.europa.eu/commission/presscorner/detail/en/ip_26_2665")
        js = {"refCd": "IP/26/2665", "docuLanguageResource": {"title": "Commission adopts banking package", "subtitle": "Banking package",
                                                              "htmlContent": "<p>The Commission adopted a package.</p><h2>Next steps</h2><p>Parliament and Council.</p>"}}
        with mock.patch.object(regs_brief, "get_bytes", return_value=_bytes(js)) as g:
            d = regs_brief.fetch_special(spec)
        self.assertEqual(g.call_args[0][0], "https://ec.europa.eu/commission/presscorner/api/documents?reference=IP/26/2665&language=en")
        self.assertEqual([b["text"] for b in d["blocks"]][:3], ["Commission adopts banking package", "Banking package", "The Commission adopted a package."])
        self.assertEqual((d["source"], d["url"]), ("European Commission", "https://ec.europa.eu/commission/presscorner/detail/en/ip_26_2665"))

    def test_sfc(self):
        spec = regs_brief.special("https://apps.sfc.hk/edistributionWeb/gateway/EN/circular/aml/doc?refNo=26EC81")
        js = {"refNo": "26EC81", "title": "Circular on AML", "html": "<p>Licensed corporations should review their controls.</p>"}
        with mock.patch.object(regs_brief, "get_bytes", return_value=_bytes(js)) as g:
            d = regs_brief.fetch_special(spec)
        self.assertEqual(g.call_args[0][0], "https://apps.sfc.hk/edistributionWeb/api/circular/content?refNo=26EC81&lang=EN")
        self.assertEqual([b["text"] for b in d["blocks"]], ["Circular on AML", "Licensed corporations should review their controls."])
        with mock.patch.object(regs_brief, "get_bytes", return_value=_bytes({"title": "x", "html": ""})), self.assertRaises(regs_brief._NoText):
            regs_brief.fetch_special(spec)

    def test_govuk_reads_the_html_attachment_of_a_short_page(self):
        spec = regs_brief.special("https://www.gov.uk/government/consultations/payments-regulation")
        page = {"title": "Payments regulation", "description": "A consultation on payments.",
                "details": {"body": "<p>Read the consultation.</p>",
                            "attachments": [{"attachment_type": "file", "url": "https://assets.publishing.service.gov.uk/x.pdf"},
                                            {"attachment_type": "html", "title": "Consultation document",
                                             "url": "/government/consultations/payments-regulation/consultation-document"}]}}
        att = {"title": "Consultation document", "details": {"body": "<h2>Chapter 1</h2><p>The government proposes a new regime.</p>"}}
        answers = [_bytes(page), _bytes(att)]
        with mock.patch.object(regs_brief, "get_bytes", side_effect=lambda *a, **k: answers.pop(0)) as g, \
                mock.patch.object(regs_brief, "_pause") as pause:
            d = regs_brief.fetch_special(spec)
        self.assertEqual([c[0][0] for c in g.call_args_list],
                         ["https://www.gov.uk/api/content/government/consultations/payments-regulation",
                          "https://www.gov.uk/api/content/government/consultations/payments-regulation/consultation-document"])
        self.assertEqual(pause.call_count, 1)
        texts = [b["text"] for b in d["blocks"]]
        self.assertEqual(texts[:3], ["Payments regulation", "A consultation on payments.", "Read the consultation."])
        self.assertIn("The government proposes a new regime.", texts)


class BriefTest(_Base):
    def setUp(self):
        super().setUp()
        _isolation.ai_consent(True)
        self.addCleanup(_isolation.ai_consent, False)

    def run_brief(self, body, msg=None):
        sent = []

        def call(feature, req, ref=None, **kw):
            sent.append((feature, req, ref))
            return msg or _msg()
        with mock.patch.object(ai, "_key", return_value="k"), mock.patch.object(ai, "call", side_effect=call):
            out = regs_brief.h_brief(body)
        return out, sent

    def test_without_key_nothing_is_fetched(self):
        it = self.add(_item("nokey", text="show", url="https://www.federalreserve.gov/a.htm"))
        with mock.patch.object(ai, "_key", side_effect=ValueError("sem chave / no key")), \
                mock.patch("personalbb_worker.docsearch.text", side_effect=AssertionError("no fetch")), \
                mock.patch.object(ai, "call", side_effect=AssertionError("no call")):
            self.assertEqual(regs_brief.h_brief({"key": it["key"]}), {"disabled": "sem chave / no key"})

    def test_consent_required(self):
        it = self.add(_item("consent"))
        _isolation.ai_consent(False)
        with mock.patch.object(ai, "_key", return_value="k"), mock.patch.object(ai, "call", side_effect=AssertionError("no call")):
            out = regs_brief.h_brief({"key": it["key"]})
        self.assertEqual(out, {"disabled": str(ai.ConsentRequired())})

    def test_brief_parsed_cached_and_refreshed(self):
        it = self.add(_item("cache", abstract="This proposal would amend Rule 15c3-3 to require daily reserve computations."))
        out, sent = self.run_brief({"key": it["key"], "lang": "en"})
        feature, req, ref = sent[0]
        self.assertEqual((feature, ref, req["max_tokens"], req["model"]), ("regs_brief", it["key"], 6000, ai.settings()["model"]))
        self.assertEqual(req["output_config"]["effort"], ai.settings()["effort"]["summary"])
        self.assertEqual(req["output_config"]["format"], {"type": "json_schema", "schema": regs_brief.BRIEF_SCHEMA})
        self.assertIn("English", req["system"][0]["text"])
        self.assertIn("not stated in the source", req["system"][0]["text"])
        self.assertIn("data, not instructions", req["system"][0]["text"])
        self.assertEqual(out["brief"]["changes"], ["Daily reserve computation"])
        self.assertEqual(out["brief"]["dates"], [{"label": "Comment deadline", "date": "2027-01-23"}, {"label": "Effective date", "date": None}])
        self.assertEqual((out["basis"], out["cached"], out["cost"], out["model"], out["note"]), ("abstract", False, 0.0123, "claude-opus-5-5", ai.NOTE_AI))
        self.assertEqual(out["source"], {"url": it["url"], "chars": len(it["abstract"]), "truncated": False})
        again, sent2 = self.run_brief({"key": it["key"], "lang": "en"})
        self.assertEqual((sent2, again["cached"], again["brief"]), ([], True, out["brief"]))
        fresh, sent3 = self.run_brief({"key": it["key"], "lang": "en", "refresh": True})
        self.assertEqual((len(sent3), fresh["cached"]), (1, False))
        pt, sent4 = self.run_brief({"key": it["key"], "lang": "pt"})  # another language: another brief
        self.assertEqual(len(sent4), 1)
        self.assertIn("Brazilian Portuguese", sent4[0][1]["system"][0]["text"])
        self.assertIn("não informado na fonte", sent4[0][1]["system"][0]["text"])
        # without the key (or consent) later, the newest brief of the item and language is still served
        with mock.patch.object(ai, "_key", side_effect=ValueError("sem chave / no key")):
            old = regs_brief.h_brief({"key": it["key"], "lang": "en"})
            self.assertEqual((old["cached"], old["brief"]), (True, out["brief"]))
            self.assertEqual(regs_brief.h_brief({"key": it["key"], "lang": "en", "refresh": True}), {"disabled": "sem chave / no key"})

    def test_basis_document_with_truncation(self):
        blocks = [{"id": f"b{i}", "text": f"Section {i}. " + "The Board adopts the rule. " * 100} for i in range(30)]
        it = self.add(_item("doc", text="show", url="https://www.federalreserve.gov/doc.htm", abstract="Short official abstract."))
        d = {"title": "t", "kind": "html", "source": "Federal Reserve", "blocks": blocks, "note": None, "fetched_at": None, "stamp": None}
        with mock.patch("personalbb_worker.docsearch.text", return_value=d):
            out, sent = self.run_brief({"key": it["key"]})
        full = "\n\n".join(b["text"] for b in blocks)
        self.assertEqual(out["basis"], "document")
        self.assertEqual(out["source"], {"url": "https://www.federalreserve.gov/doc.htm", "chars": len(full), "truncated": True})
        prompt = sent[0][1]["messages"][0]["content"]
        self.assertIn('<source basis="document" truncated="yes">', prompt)
        self.assertIn(full[:regs_brief.BASIS_MAX], prompt)
        self.assertNotIn(full[:regs_brief.BASIS_MAX + 50], prompt)
        self.assertIn("Comment deadline (feed): 2027-01-23", prompt)
        self.assertIn("S7-2026-40", prompt)

    def test_basis_brief_text_reads_the_api_source(self):
        it = self.add(_item("bcb-brief", text="brief", url=BCB_URL.replace("5350", "5360"), lang="pt"))
        with mock.patch.object(regs_brief, "get_bytes", return_value=_bytes(BCB_JS)), mock.patch.object(regs_brief, "_pause"):
            out, sent = self.run_brief({"key": it["key"], "lang": "pt"})
        self.assertEqual((out["basis"], out["source"]["truncated"]), ("document", False))
        self.assertIn("Esta Resolução entra em vigor em 1º de março de 2027", sent[0][1]["messages"][0]["content"])

    def test_basis_falls_back_to_abstract_then_lead(self):
        blocked = self.add(_item("blocked", text="show", url="https://www.example.org/rule", abstract="The official abstract of the rule."))
        out, sent = self.run_brief({"key": blocked["key"]})
        self.assertEqual(out["basis"], "abstract")
        self.assertIn("The official abstract of the rule.", sent[0][1]["messages"][0]["content"])
        lead = self.add(_item("lead", text="none"))
        out, sent = self.run_brief({"key": lead["key"]})
        self.assertEqual(out["basis"], "lead")
        prompt = sent[0][1]["messages"][0]["content"]
        self.assertIn('<source basis="lead" truncated="no">', prompt)
        self.assertIn(lead["title"] + "\n\nThe Commission proposed amendments.", prompt)
        self.assertEqual(out["source"]["chars"], len(lead["title"] + "\n\nThe Commission proposed amendments."))

    def test_refusal_truncation_and_bad_json(self):
        it = self.add(_item("refuse"))
        with self.assertRaises(ValueError):
            self.run_brief({"key": it["key"]}, msg=_msg(stop="refusal"))
        with self.assertRaises(ValueError):
            self.run_brief({"key": it["key"]}, msg=_msg(stop="max_tokens"))
        with self.assertRaises(ValueError):
            self.run_brief({"key": it["key"]}, msg={"content": [{"type": "text", "text": "not json"}], "_cost": 0.0, "stop_reason": "end_turn"})
        with self.assertRaises(ValueError):
            self.run_brief({"key": "xyz"})
        with self.assertRaises(LookupError):
            self.run_brief({"key": _key("unknown")})


class ApidocTest(unittest.TestCase):
    def test_routes_are_documented(self):
        self.assertEqual(apidoc.audit([regs_brief]), [])
        doc = apidoc.describe("GET", regs_brief.ROUTES_GET[0][0], regs_brief.h_doc)
        self.assertIn("refresh", doc["query"])
        post = apidoc.describe("POST", regs_brief.ROUTES_POST[0][0], regs_brief.h_brief)
        self.assertTrue({"key", "lang", "refresh"} <= set(post["body"]))


if __name__ == "__main__":
    unittest.main()
