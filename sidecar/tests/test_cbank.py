"""CENB: FOMC calendar links, BCB text blocks, Copom upcoming/recent assembly, statement reader (no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date
from unittest import mock

from personalbb_worker import cbank, store

FOMC_PAGE = """
<h4><a id="1">2027 FOMC Meetings</a></h4></div>
<div class="row fomc-meeting"><div class="fomc-meeting__month col-xs-5"><strong>January</strong></div>
<div class="fomc-meeting__date col-xs-4">26-27</div><div class="col-xs-12"></div></div>
<div class="row fomc-meeting"><div class="fomc-meeting__month col-xs-5"><strong>Apr/May</strong></div>
<div class="fomc-meeting__date col-xs-4">30-1*</div></div>
<h4><a id="2">2026 FOMC Meetings</a></h4></div>
<div class="row fomc-meeting"><div class="fomc-meeting__month col-xs-5"><strong>September</strong></div>
<div class="fomc-meeting__date col-xs-4 col-lg-1">15-16*</div>
<div class="col-xs-12"><strong>Statement:</strong><br><a href="/monetarypolicy/files/monetary20260916a1.pdf">PDF</a> |
<a href="/newsevents/pressreleases/monetary20260916a.htm">HTML</a><br>
<a href="/newsevents/pressreleases/monetary20260916a1.htm">Implementation Note</a></div>
<div class="col-xs-12"><a href="/monetarypolicy/fomcpresconf20260916.htm">Press Conference</a><br><strong>Projection Materials</strong><br>
<a href="/monetarypolicy/files/fomcprojtabl20260916.pdf">PDF</a> | <a href="/monetarypolicy/fomcprojtabl20260916.htm">HTML</a></div>
<div class="col-xs-12 fomc-meeting__minutes"><strong>Minutes:</strong><br><a href="/monetarypolicy/files/fomcminutes20260916.pdf">PDF</a> |
<a href="/monetarypolicy/fomcminutes20260916.htm">HTML</a><br>(Released October 07, 2026)</div></div>
<div class="row fomc-meeting"><div class="fomc-meeting__month col-xs-5"><strong>October</strong></div>
<div class="fomc-meeting__date col-xs-4">8 (unscheduled)</div></div>
"""


class FomcTest(unittest.TestCase):
    def test_parse_links_and_dates(self):
        rows = cbank.parse_fomc(FOMC_PAGE)
        self.assertEqual([r["end"] for r in rows], ["2026-09-16", "2027-01-27", "2027-05-01"])
        sep = rows[0]
        self.assertTrue(sep["sep"])
        self.assertEqual(sep["statement"], "https://www.federalreserve.gov/newsevents/pressreleases/monetary20260916a.htm")
        self.assertEqual(sep["statement_pdf"], "https://www.federalreserve.gov/monetarypolicy/files/monetary20260916a1.pdf")
        self.assertEqual(sep["implementation"], "https://www.federalreserve.gov/newsevents/pressreleases/monetary20260916a1.htm")
        self.assertTrue(sep["press"].endswith("fomcpresconf20260916.htm"))
        self.assertTrue(sep["projections"].endswith("fomcprojtabl20260916.htm"))
        self.assertTrue(sep["minutes"].endswith("fomcminutes20260916.htm"))
        self.assertEqual(sep["minutes_released"], "2026-10-07")
        self.assertNotIn("statement", rows[1])          # upcoming: no documents yet
        self.assertEqual(rows[2]["start"], "2027-04-30")  # Apr/May 30-1


class CopomTest(unittest.TestCase):
    STATEMENTS = [{"meeting": 280, "date": "2026-08-05", "title": "280ª reunião - Copom reduz a taxa Selic para 14,00% a.a.", "selic": 14.0},
                  {"meeting": 281, "date": "2026-09-16", "title": "281ª reunião - Copom reduz a taxa Selic para 13,75% a.a.", "selic": 13.75}]
    CAL = [{"year": 2026, "meetings": [["2026-08-04", "2026-08-05"], ["2026-09-15", "2026-09-16"], ["2026-11-03", "2026-11-04"],
                                       ["2026-12-08", "2026-12-09"]]}]

    def test_text_blocks(self):
        b = cbank.text_blocks('<div><h3 class="secao">A) Conjuntura<sup>1</sup></h3><p class="paragrafo">1. O ambiente &eacute; '
                              'incerto <b>hoje</b> .</p><p>​</p><script>x</script></div>')
        self.assertEqual(b[0], {"text": "A) Conjuntura", "h": True})
        self.assertEqual(b[1], {"text": "1. O ambiente é incerto hoje.", "h": False})
        self.assertEqual(len(b), 2)  # zero-width-only paragraph and script content dropped

    def test_upcoming_numbering_and_focus(self):
        out = cbank.copom_upcoming(self.CAL, self.STATEMENTS, [{"meeting": "R4/2026", "median": 13.25}], date(2026, 10, 28))
        self.assertEqual([(r["meeting"], r["decision"]) for r in out], [(282, "2026-11-04"), (283, "2026-12-09")])
        self.assertEqual(out[0]["minutes_due"], "2026-11-10")
        self.assertEqual(out[1]["focus"], 13.25)
        self.assertIsNone(cbank.copom_upcoming(self.CAL, [], [], date(2026, 10, 28))[0]["meeting"])

    def test_recent(self):
        out = cbank.copom_recent(self.STATEMENTS, [{"meeting": "281", "published": "2026-09-22"}])
        self.assertEqual(out[0]["meeting"], 281)
        self.assertEqual(out[0]["chg_bp"], -25)
        self.assertEqual(out[0]["minutes_published"], "2026-09-22")
        self.assertIsNone(out[1]["chg_bp"])
        self.assertFalse(out[1]["has_minutes"])

    def test_doc_reader(self):
        conn = store.db()
        conn.execute("DELETE FROM kv WHERE k LIKE 'cenb:%'")
        conn.commit()
        payload = {"conteudo": [{"nroReuniao": "281", "dataReferencia": "2026-09-16", "dataPublicacao": "2026-09-22",
                                 "titulo": "281ª Reunião - 15-16 setembro, 2026", "urlPdfAta": "https://www.bcb.gov.br/content/copom/atascopom/x.pdf",
                                 "textoAta": "<div><h3>A) Atualização</h3><p>1. Texto.</p></div>"}]}
        with mock.patch.object(cbank, "get_json", return_value=payload) as g:
            d = cbank.h_copom_doc({}, "ata", "281")
            cbank.h_copom_doc({}, "ata", "281")
        self.assertEqual(g.call_count, 1)
        self.assertEqual(d["pdf"], "https://www.bcb.gov.br/content/copom/atascopom/x.pdf")
        self.assertEqual([x["text"] for x in d["blocks"]], ["A) Atualização", "1. Texto."])
        with mock.patch.object(cbank, "get_json", return_value={"conteudo": []}):
            with self.assertRaises(LookupError):
                cbank.h_copom_doc({}, "comunicado", "9999")


if __name__ == "__main__":
    unittest.main()
