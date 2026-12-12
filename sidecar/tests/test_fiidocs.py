"""fiidocs.py + sources/fnet.py: FII documents from Fundos.NET for the AI reader (offline; the model is patched)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import base64
import inspect
import json
import unittest
from unittest import mock

from personalbb_worker import ai, config, dockpi, docsearch, fiidocs as F, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import brapi_fii, fnet

CNPJ = "11728688000147"
SYM = "HGLG11"


def fnet_row(i, category, kind, reference, delivered, status="AC"):
    return {"id": i, "categoriaDocumento": category, "tipoDocumento": kind, "especieDocumento": "", "dataReferencia": reference,
            "dataEntrega": delivered, "status": status, "descricaoFundo": "PÁTRIA LOG FII", "nomePregao": "FII HGLG PAX"}


LISTING = {"draw": 0, "recordsTotal": 5, "data": [
    fnet_row(101, "Relatórios", "Relatório Gerencial", "31/10/2026", "23/11/2026 21:31"),
    fnet_row(105, "Relatórios", "Relatório Gerencial", "30/11/2026", "10/12/2026 21:27"),
    fnet_row(104, "Fato Relevante", "", "10/12/2026", "10/12/2026 19:18"),
    fnet_row(103, "Informes Periódicos", "Informe Mensal Estruturado ", "10/2026", "13/11/2026 19:55"),
    fnet_row(102, "Fato Relevante", "", "19/11/2026", "19/11/2026 19:48", status="IC")]}

TEXT = ("Relatório gerencial de novembro de 2026. A vacância física do Fundo encerrou o mês em 4,2%, ante 5,1% em outubro. "
        "A distribuição foi de R$ 1,10 por cota, e o guidance de rendimentos para o primeiro semestre de 2027 está entre "
        "R$ 1,05 e R$ 1,15 por cota. " + "Os galpões seguem com demanda firme no eixo São Paulo. " * 8)


def clean():
    conn = store.db()
    conn.execute("DELETE FROM kv WHERE k LIKE 'fiidocs:%' OR k=?", (f"dockpi:idx:{SYM}",))
    for i in (101, 104, 105):
        conn.execute("DELETE FROM kv WHERE k=?", (dockpi.doc_key(fnet.document_url(i)),))
    conn.commit()


class Base(unittest.TestCase):
    def setUp(self):
        tickers = store.kv_get("dockpi:tickers")

        def restore():
            conn = store.db()
            conn.execute("DELETE FROM kv WHERE k='dockpi:tickers'")
            conn.commit()
            if tickers is not None:
                store.kv_set("dockpi:tickers", tickers)

        clean()
        self.addCleanup(clean)
        self.addCleanup(restore)
        self.get_json = mock.patch.object(fnet, "get_json", return_value=LISTING).start()
        self.brapi = mock.patch.object(brapi_fii, "fii_list",
                                       return_value={"fiis": [{"symbol": SYM, "name": "PÁTRIA LOG", "cnpj": "11.728.688/0001-47"}]}).start()
        mock.patch.object(config, "MODE", "live").start()
        self.addCleanup(mock.patch.stopall)


class Fnet(unittest.TestCase):
    def test_listing_parser(self):
        rows = fnet.parse_listing(LISTING)
        self.assertEqual([r["id"] for r in rows], [105, 104, 101, 103])   # newest first; the cancelled one is out
        self.assertEqual((rows[0]["reference"], rows[0]["delivered"]), ("2026-11-30", "2026-12-10 21:27"))
        self.assertEqual(rows[3]["reference"], "2026-10")
        self.assertEqual(rows[0]["url"], "https://fnet.bmfbovespa.com.br/fnet/publico/downloadDocumento?id=105")
        with self.assertRaises(SourceError):
            fnet.parse_listing({"error": "x"})

    def test_listing_url_and_cnpj(self):
        self.assertIn("cnpjFundo=" + CNPJ, fnet.list_url(CNPJ))
        with self.assertRaises(ValueError):
            fnet.listing("123")

    def test_unwrap_base64_answers_only(self):
        pdf = b"%PDF-1.7 test"
        self.assertEqual(fnet.unwrap(b'"' + base64.b64encode(pdf) + b'"'), pdf)
        self.assertEqual(fnet.unwrap(pdf), pdf)
        self.assertEqual(fnet.unwrap(b'"not base64 !!"'), b'"not base64 !!"')


class Provider(Base):
    def test_documents_have_dockpi_shape_and_kinds(self):
        items = F.fii_documents("hglg11")
        self.assertEqual([(d["kind"], d["date"]) for d in items],
                         [("release", "2026-12-10"), ("event", "2026-12-10"), ("release", "2026-11-23")])
        self.assertEqual(set(items[0]), {"url", "date", "reference", "title", "kind", "source"})
        self.assertEqual(items[0]["title"], "Relatório Gerencial · 2026-11-30")
        self.assertEqual(dockpi.latest(items)["url"], fnet.document_url(105))
        got = F.dockpi_documents(SYM)
        self.assertEqual(got["security"]["kind"], "FII")
        self.assertEqual(got["items"], items)
        self.assertEqual(self.get_json.call_count, 1)                     # the listing is cached

    def test_who_is_a_fii(self):
        self.assertTrue(F.matches(SYM))
        self.assertIn("Vacância física", F.hint(SYM))
        self.assertFalse(F.matches("TAEE11"))                             # a unit: not in the FII list
        self.assertEqual(F.hint("TAEE11"), "")
        calls = self.brapi.call_count
        self.assertFalse(F.matches("TAEE11"))                             # the negative answer is cached
        self.assertFalse(F.matches("PETR4"))                              # not the shape: nothing is asked
        self.assertEqual(self.brapi.call_count, calls)
        with self.assertRaises(LookupError):
            F.filings("TAEE11")

    def test_cvm_registry_when_brapi_cannot_answer(self):
        from personalbb_worker import cvmfunds
        self.brapi.side_effect = SourceError("brapi", "no token")
        with mock.patch.object(cvmfunds, "fii_detail", return_value={"cnpj": "11.728.688/0001-47", "name": "PÁTRIA LOG"}):
            self.assertEqual(F.identity(SYM), {"cnpj": CNPJ, "name": "PÁTRIA LOG"})
        with mock.patch.object(cvmfunds, "fii_detail", side_effect=LookupError("no FII")):
            self.assertIsNone(F.identity("BOVA11"))
        with mock.patch.object(cvmfunds, "fii_detail", side_effect=SourceError("CVM", "offline")):
            self.assertFalse(F.matches("XPML11"))
        self.assertIsNone(store.kv_get("fiidocs:id:XPML11"))              # a failure is not remembered

    def test_get_never_calls_the_model(self):
        with mock.patch.object(ai, "call", side_effect=AssertionError("the model must not be called on GET")):
            v = F.h_view({}, SYM)
        self.assertEqual(v["readings"], 0)
        self.assertEqual(len(v["documents"]), 3)
        self.assertEqual([f["category"] for f in v["filings"]], ["Informes Periódicos"])
        self.assertIn(v["ai"]["state"], ("disabled", "missing"))
        self.assertEqual(v["security"]["cnpj"], CNPJ)
        with self.assertRaises(ValueError):
            F.view("PETR4")

    def _read(self):
        """dockpi.read on the FII, through the hook dockpi gets (simulated while it is not wired)."""
        answer = {"period": "2026-11", "guidance": [{"metric": "Rendimento por cota", "period": "2027-H1", "low": 1.05, "high": 1.15,
                  "unit": "R$/cota", "status": "new",
                  "quote": "o guidance de rendimentos para o primeiro semestre de 2027 está entre R$ 1,05 e R$ 1,15 por cota"}],
                  "kpis": [{"key": "other", "label": "Vacância física", "value": 4.2, "unit": "%", "period": "2026-11",
                            "basis": "stock", "scope": None,
                            "quote": "A vacância física do Fundo encerrou o mês em 4,2%, ante 5,1% em outubro"}],
                  "events": [], "covenants": [], "litigation": [], "takeaways": []}
        msg = {"content": [{"type": "text", "text": json.dumps(answer)}], "stop_reason": "end_turn", "_cost": 0.002}
        blocks = {"sha256": "cd" * 32, "chars": len(TEXT), "blocks": [{"id": "b0", "text": TEXT}]}
        wired = "fiidocs" in inspect.getsource(dockpi.documents)
        docs = dockpi.documents if wired else (lambda t: F.dockpi_documents(t))
        with mock.patch.object(dockpi, "documents", docs), mock.patch.object(docsearch, "load", return_value=blocks), \
                mock.patch.object(ai, "_key", return_value="k"), mock.patch.object(ai, "require_consent"), \
                mock.patch.object(ai, "cheapest_model", return_value="claude-haiku-5-5"), \
                mock.patch.object(ai, "call", return_value=msg) as call:
            rec = F.h_read({}, SYM)
        return rec, call

    def test_reading_the_latest_report(self):
        rec, call = self._read()
        self.assertEqual(rec["url"], fnet.document_url(105))              # the newest management report
        self.assertEqual(rec["facts"]["kpis"][0]["value"], 4.2)
        self.assertEqual(rec["facts"]["guidance"][0]["high"], 1.15)
        self.assertEqual(call.call_args.args[0], "kpi_extract")
        with mock.patch.object(ai, "call", side_effect=AssertionError("no model call on GET")):
            v = F.view(SYM)
        self.assertEqual(v["readings"], 1)
        self.assertTrue(v["documents"][0]["read"])
        self.assertEqual(v["guidance"][0]["low"], 1.05)

    @unittest.skipUnless("fiidocs" in inspect.getsource(dockpi._run), "dockpi hook not wired yet (docs/fiidocs.md)")
    def test_the_wired_prompt_carries_the_fii_hint(self):
        _, call = self._read()
        self.assertIn("relatório gerencial", call.call_args.args[1]["system"][0]["text"])


class Fixtures(unittest.TestCase):
    def setUp(self):
        mock.patch.object(config, "MODE", "fixtures").start()
        self.addCleanup(mock.patch.stopall)

    def test_fixture_view_and_read(self):
        with mock.patch.object(ai, "call", side_effect=AssertionError("no model call")):
            v = F.view("DEMO11")
            self.assertEqual(F.h_read({}, "DEMO11"), {"disabled": "modo fixtures / fixtures mode"})
        self.assertEqual([d["kind"] for d in v["documents"]], ["release", "event"])
        self.assertTrue(v["fixture"])
        with self.assertRaises(LookupError):
            F.view("ZZZZ11")


if __name__ == "__main__":
    unittest.main()
