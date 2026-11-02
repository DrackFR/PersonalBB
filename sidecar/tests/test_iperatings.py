"""RATG / TRNS: which IPE filings are rating reports or call transcripts, the agency named in a subject, reading several
IPE years with partial failures, the listing (fixtures, cached AI readings attached) and the AI reading route: fixed
question per mode, fields parsed from the labelled lines, cache per link + document hash, refresh (offline)."""

import _isolation  # noqa: F401

import json
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import iperatings as I  # first: it loads ai before aidocs (they import each other)
from personalbb_worker import aidocs, docviewer, fixtures, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import cvm_events

LINK = "https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?Tela=ext&numProtocolo=900001&descTipo=IPE"
SHA = "a" * 64


def row(**kw) -> dict:
    base = {"delivered": "2026-05-12", "reference": "2026-05-12", "category": "", "type": "", "kind": "", "subject": "",
            "version": "1", "link": "", "protocol": "1"}
    return {**base, **kw}


class SelectionTest(unittest.TestCase):
    def test_rating_reports(self):
        self.assertEqual(I.classify(row(category=I.RATING_CATEGORY, type=I.RATING_TYPE), "rating"), "type")
        self.assertEqual(I.classify(row(type="RELATORIO DE AGENCIA DE RATING"), "rating"), "type")   # accents/case
        self.assertEqual(I.classify(row(category=I.RATING_TYPE), "rating"), "type")
        self.assertEqual(I.classify(row(category="Fato Relevante", subject="Elevação do Rating Corporativo"), "rating"), "subject")
        self.assertEqual(I.classify(row(category="Comunicado ao Mercado", subject="Moody's Local afirma nota"), "rating"), "subject")
        self.assertEqual(I.classify(row(subject="Classificação de risco das debêntures"), "rating"), "subject")
        self.assertIsNone(I.classify(row(category="Comunicado ao Mercado", subject="Resultado do 2T26"), "rating"))
        self.assertIsNone(I.classify(row(subject="Operação estratégica"), "rating"))       # "rating" only as a word

    def test_transcripts(self):
        analysts = {"category": "Comunicado ao Mercado", "type": I.ANALYST_TYPE}
        self.assertEqual(I.classify(row(**analysts, subject="Transcrição da teleconferência 2T26"), "transcript"), "explicit")
        self.assertEqual(I.classify(row(type="Outros", subject="TRANSCRICAO call 2T26"), "transcript"), "explicit")
        self.assertEqual(I.classify(row(kind="Transcrições"), "transcript"), "explicit")
        self.assertEqual(I.classify(row(subject="Earnings call transcript 3Q26"), "transcript"), "explicit")
        self.assertEqual(I.classify(row(**analysts, subject="Teleconferência de Resultados 3T26"), "transcript"), "call")
        self.assertEqual(I.classify(row(**analysts, subject="4Q25 Earnings Call"), "transcript"), "call")
        # A call named outside an analyst-presentation filing, or an announcement of one, is not its record.
        self.assertIsNone(I.classify(row(category="Fato Relevante", subject="Teleconferência 3T26"), "transcript"))
        self.assertIsNone(I.classify(row(**analysts, subject="Convite para a teleconferência do 3T26"), "transcript"))
        self.assertIsNone(I.classify(row(**analysts, subject="A Companhia realizará webcast em 10/11"), "transcript"))
        self.assertIsNone(I.classify(row(**analysts, subject="Apresentação de resultados 2T26"), "transcript"))

    def test_agency_from_text(self):
        self.assertEqual(I.agency_of("Fitch afirma rating 'AA(bra)'"), "Fitch Ratings")
        self.assertEqual(I.agency_of("S&P Global Ratings eleva para brAAA"), "S&P Global Ratings")
        self.assertEqual(I.agency_of("Relatório Standard & Poor's"), "S&P Global Ratings")
        self.assertEqual(I.agency_of("MOODY'S LOCAL BRASIL"), "Moody's")
        self.assertEqual(I.agency_of("Austin Rating atribui"), "Austin Rating")
        self.assertIsNone(I.agency_of("Relatório de classificação de risco"))
        self.assertIsNone(I.agency_of(None))

    def test_select_sorts_and_tags(self):
        rows = [row(type=I.RATING_TYPE, delivered="2025-01-02", subject="Fitch"),
                row(category="Fato Relevante", delivered="2026-03-01", subject="Rating elevado pela S&P"),
                row(category="Assembleia", delivered="2026-04-01", subject="AGO")]
        out = I.select(rows, "rating")
        self.assertEqual([r["delivered"] for r in out], ["2026-03-01", "2025-01-02"])
        self.assertEqual([(r["match"], r["agency"]) for r in out], [("subject", "S&P Global Ratings"), ("type", "Fitch Ratings")])
        self.assertIsNone(I.select([row(subject="Transcrição Fitch")], "transcript")[0]["agency"])


class IpeYearsTest(unittest.TestCase):
    def test_years_read_with_partial_failure(self):
        def yearly(url, name, ttl, absent):
            if "2025" in name:
                raise SourceError("CVM", "HTTP 503")
            return "path", {"fetched_at": f"{name[15:19]}-10-30T00:00:00+00:00", "stale": "2024" in name}

        def ipe(cds, year):
            return {"9512": [row(delivered=f"{year}-02-01", protocol=str(year))]}

        with mock.patch.object(cvm_events, "_yearly", side_effect=yearly), mock.patch.object(cvm_events, "ipe", side_effect=ipe):
            rows, meta, errors = I.ipe_rows("9512", 3, date(2026, 6, 1))
        self.assertEqual([r["protocol"] for r in rows], ["2026", "2024"])
        self.assertEqual(errors, {"2025": "CVM: HTTP 503"})
        self.assertEqual(meta, {"source": "CVM IPE", "fetched_at": "2026-10-30T00:00:00+00:00", "stale": True})

    def test_no_year_readable(self):
        with mock.patch.object(cvm_events, "_yearly", side_effect=SourceError("CVM", "network error")):
            with self.assertRaisesRegex(SourceError, "network error"):
                I.ipe_rows("9512", 2)


class ListingTest(unittest.TestCase):
    def test_fixture_company(self):
        with mock.patch.object(I, "security", return_value=dict(fixtures.SECURITY)):
            rat = I.h_ratg({"years": "9"}, "DEMO3")
            trn = I.h_trns({}, "DEMO3")
        self.assertEqual(rat["counts"], {"type": 2, "subject": 1})
        self.assertEqual(rat["years"][1] - rat["years"][0], I.YEARS_MAX - 1)     # years capped
        self.assertEqual(rat["items"][0]["agency"], "Fitch Ratings")
        self.assertTrue(rat["meta"]["source"].startswith("FIXTURE"))
        self.assertEqual(rat["label"]["pt"], "extraído por IA — conferir")
        self.assertEqual([i["protocol"] for i in trn["items"]], ["FIX-4", "FIX-7"])
        self.assertEqual(trn["counts"], {"explicit": 1, "call": 1})

    def test_cached_reading_attached_and_no_cvm_code(self):
        rec = {"sha": SHA, "model": "m", "generated_at": "2026-10-30T00:00:00+00:00", "fields": {"grade": "AA(bra)"},
               "markdown": "long text"}
        store.kv_set(I._ai_key("rating", LINK), json.dumps(rec))
        rows = [row(type=I.RATING_TYPE, link=LINK), row(type=I.RATING_TYPE, link="", protocol="2")]
        sec = {"ticker": "ABCD3", "cd_cvm": "9512", "source": "CVM FCA"}
        with mock.patch.object(I, "security", return_value=sec), \
                mock.patch.object(I, "ipe_rows", return_value=(rows, {"source": "CVM IPE"}, {})) as ir:
            d = I.h_ratg({"years": "2"}, "ABCD3")
        ir.assert_called_once_with("9512", 2)
        by_link = {i["link"]: i for i in d["items"]}
        self.assertEqual(by_link[LINK]["ai"], {"generated_at": rec["generated_at"], "model": "m", "sha": SHA,
                                               "fields": {"grade": "AA(bra)"}})
        self.assertIsNone(by_link[""]["ai"])
        with mock.patch.object(I, "security", return_value={"ticker": "AAPL.US", "cd_cvm": None, "source": "x"}):
            with self.assertRaisesRegex(LookupError, "sem código CVM"):
                I.h_trns({}, "AAPL.US")


class AiReadingTest(unittest.TestCase):
    ANSWER = ("**Agência:** Fitch Ratings Brasil Ltda. [p. 1]\n**Nota:** AA+(bra) [p. 1]\nPerspectiva: Estável [p. 2]\n"
              "Data: 12/05/2026 [p. 1]\nEscopo: não informado\n\n- Nota da 3ª emissão: AA(bra) [p. 3]")

    def setUp(self):
        store.kv_set(I._ai_key("rating", LINK), "")
        self.stamp = {"sha256": SHA, "kind": "pdf"}
        p = mock.patch.object(docviewer, "fetch", side_effect=lambda url, refresh=False: self.stamp)
        p.start()
        self.addCleanup(p.stop)

    def ask(self, md=ANSWER):
        return mock.patch.object(aidocs, "ask_doc", return_value={"markdown": md, "citations": [], "model": "claude-x",
                                                                  "cost": 0.01, "note": "IA"})

    def test_parse_rating(self):
        f = I.parse_rating(self.ANSWER)
        self.assertEqual(f, {"agency": "Fitch Ratings Brasil Ltda", "grade": "AA+(bra)", "outlook": "Estável",
                             "date": "12/05/2026", "scope": None, "agency_name": "Fitch Ratings", "date_iso": "2026-05-12"})
        self.assertEqual(I.parse_rating("nada aqui")["agency_name"], None)

    def test_reading_is_cached_per_document(self):
        with self.ask() as a:
            first = I.h_ai({"link": LINK, "mode": "rating", "title": "Fitch"})
            again = I.h_ai({"link": LINK, "mode": "rating"})
        a.assert_called_once()
        sent = a.call_args[0][0]
        self.assertEqual((sent["sha"], sent["kind"], sent["title"]), (SHA, "pdf", "Fitch"))
        self.assertEqual(sent["question"], I.QUESTIONS["rating"])
        self.assertFalse(first["cached"])
        self.assertTrue(again["cached"])
        self.assertEqual(first["fields"]["grade"], "AA+(bra)")
        self.assertEqual(first["label"], I.LABEL)
        self.assertEqual(I.cached("rating", LINK)["sha"], SHA)
        with self.ask() as a:
            I.h_ai({"link": LINK, "mode": "rating", "refresh": True})       # refresh: read again
            self.stamp = {"sha256": "b" * 64, "kind": "pdf"}
            changed = I.h_ai({"link": LINK, "mode": "rating"})              # the source changed the bytes
        self.assertEqual(a.call_count, 2)
        self.assertEqual(changed["sha"], "b" * 64)

    def test_transcript_mode_and_guards(self):
        with self.ask("**Em uma frase:** resultado forte.") as a:
            d = I.h_ai({"link": LINK, "mode": "transcript"})
        self.assertIsNone(d["fields"])
        self.assertEqual(a.call_args[0][0]["question"], I.QUESTIONS["transcript"])
        with self.assertRaises(ValueError):
            I.h_ai({"link": LINK, "mode": "summary"})
        with self.assertRaises(ValueError):
            I.h_ai({"link": "https://example.com/x.pdf", "mode": "rating"})


if __name__ == "__main__":
    unittest.main()
