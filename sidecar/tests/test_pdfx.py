"""DG-7 pdfplumber extraction (pack "pdf"): number parsing and selection (stdlib, always run), and on synthetic PDFs
written by _pdfmake (no third-party fixture): rating-report fields, the debt maturity schedule, the generic table
extractor and the cached run through the viewer's document store. Pack tests skip without pdfplumber."""

import _isolation  # noqa: F401  (must precede personalbb_worker imports)

import hashlib
import json
import unittest
from unittest import mock

import _pdfmake as M
from personalbb_worker import ai_exposure, app, docviewer, iperatings, packs, pdfx, qlcore, store

HAVE = qlcore.have(qlcore.PDF)


def rating_pdf() -> bytes:
    p1 = M.table_page(60, 650, [220, 110, 110], [["Instrumento", "Rating", "Perspectiva"],
                                                 ["Rating Nacional de Longo Prazo", "AA+(bra)", "Estável"],
                                                 ["3ª emissão de debêntures", "AA+(bra)", "—"]],
                      title="Fitch Afirma Rating da Empresa Exemplo S.A. em 'AA+(bra)'",
                      extra=[(60, 740, "São Paulo, 12 de março de 2026"),
                             (60, 560, "A Fitch Ratings afirmou hoje o rating nacional de longo prazo da companhia.")])
    return M.pdf([p1, M.page([(60, 760, "Metodologia aplicada: Metodologia de Ratings Corporativos.")])])


def text_rating_pdf() -> bytes:
    return M.pdf([M.page([(60, 760, "S&P Global Ratings"), (60, 740, "Rio de Janeiro, 5 de agosto de 2025"),
                          (60, 700, "S&P Global Ratings eleva rating da Companhia Beta para 'brAA' na escala nacional; perspectiva positiva"),
                          (60, 680, "Rating de emissor em escala global: BB-, perspectiva estável")])])


def ddis_pdf(ruled: bool) -> bytes:
    rows = [["Ano", "Controladora", "Consolidado"], ["2027", "1.234", "2.345"], ["2028", "900", "1.100"],
            ["2029", "500,0", "700"], ["Após 2030", "3.000", "4.500"]]
    p = M.table_page(60, 600, [150, 120, 120], rows, ruled=ruled, title="15. Empréstimos e financiamentos",
                     extra=[(60, 640, "Cronograma de vencimentos do passivo não circulante (Em milhares de reais)")])
    return M.pdf([M.page([(60, 700, "Notas explicativas às demonstrações financeiras")]), p])


class Stdlib(unittest.TestCase):
    def test_br_number(self):
        for s, want in (("1.234.567", 1234567), ("(1.234,5)", -1234.5), ("1,234.5", 1234.5), ("-", None), ("—", None),
                        ("500,0", 500.0), ("900", 900), ("12,5", 12.5), ("R$ 2.000", 2000), ("abc", None),
                        ("1.234", 1234), ("3.5", 3.5)):
            self.assertEqual(pdfx.br_number(s), want, s)

    def test_year_labels(self):
        self.assertEqual(pdfx._year_of("2027"), ("2027", False))
        self.assertEqual(pdfx._year_of("Após 2030"), ("2030", True))
        self.assertEqual(pdfx._year_of("2031 em diante"), ("2031", True))
        self.assertEqual(pdfx._year_of("A partir de 2032"), ("2032", True))
        self.assertEqual(pdfx._year_of("Circulante"), (None, False))

    def test_rows_schedule_total_column(self):
        rows = [["Vencimento", "Debêntures", "Empréstimos", "Total"], ["2027", "10", "5", "15"], ["2028", "1.000", "-", "1.000"],
                ["Total", "1.010", "5", "1.015"]]
        got = pdfx._rows_schedule(rows)
        self.assertEqual([(r["year"], r["value"]) for r in got], [(2027, 15.0), (2028, 1000.0)])

    def test_ddis_filing_selection(self):
        rows = [{"category": "Dados Econômico-Financeiros", "type": "Demonstrações Financeiras Anuais Completas",
                 "subject": "", "delivered": "2026-03-01"},
                {"category": "Dados Econômico-Financeiros", "type": "Relatório de Agência de Rating", "subject": "", "delivered": "2026-02-01"},
                {"category": "Dados Econômico-Financeiros", "type": "Press-release", "subject": "Release de resultados 3T26", "delivered": "2026-11-01"},
                {"category": "Fato Relevante", "type": "", "subject": "Demonstrações financeiras", "delivered": "2026-01-01"}]
        got = pdfx.ddis_filings(rows)
        self.assertEqual([r["delivered"] for r in got], ["2026-11-01", "2026-03-01"])

    def test_routes_and_exposure(self):
        pats = {p for p, *_ in app.ROUTES_GET}
        for p in (r"^/api/doc/tables$", r"^/api/ddis/doc$", r"^/api/ddis/([A-Za-z0-9.\-]+)$"):
            self.assertIn(p, pats)
        self.assertIn(r"^/api/ipe/parse$", {p for p, *_ in app.ROUTES_POST})
        self.assertEqual(ai_exposure.kv_class("pdfx:rating:v1:ab"), ai_exposure.PERSONAL)
        out = ai_exposure.REDACT[r"^/api/ratg/([A-Za-z0-9.\-]+)$"]({"items": [{"ai": {"x": 1}, "pdf": {"y": 2}}]})
        self.assertEqual(out["items"][0], {"ai": None, "pdf": None})
        out = ai_exposure.REDACT[r"^/api/ddis/([A-Za-z0-9.\-]+)$"]({"items": [{"ddis": {"rows": []}, "link": "u"}]})
        self.assertEqual(out["items"][0], {"ddis": None, "link": "u"})

    def test_pack_missing_is_424(self):
        with mock.patch.object(qlcore, "have", return_value=False), mock.patch.object(qlcore, "_known", return_value=False):
            with self.assertRaises(packs.PackMissing) as cm:
                pdfx.rating_report(b"%PDF-1.4")
            self.assertEqual((cm.exception.status, cm.exception.payload["pack"]), (424, "pdf"))


@unittest.skipUnless(HAVE, "pack 'pdf' (pdfplumber) not installed")
class Parse(unittest.TestCase):
    def test_rating_table(self):
        r = pdfx.rating_report(rating_pdf())
        self.assertTrue(r["ok"])
        self.assertEqual(r["agency"], "Fitch Ratings")
        self.assertEqual(r["date"], "2026-03-12")
        self.assertEqual(r["action"], "afirmação")
        first = r["ratings"][0]
        self.assertEqual((first["rating"], first["scale"], first["outlook"], first["page"], first["from"]),
                         ("AA+(bra)", "nacional", "estável", 1, "table"))
        self.assertEqual(first["instrument"], "Rating Nacional de Longo Prazo")
        self.assertIn("debêntures", r["ratings"][1]["instrument"])

    def test_rating_text_lines(self):
        r = pdfx.rating_report(text_rating_pdf())
        self.assertEqual(r["agency"], "S&P Global Ratings")
        self.assertEqual(r["date"], "2025-08-05")
        by = {x["rating"]: x for x in r["ratings"]}
        self.assertEqual((by["brAA"]["scale"], by["brAA"]["outlook"], by["brAA"]["action"]), ("nacional", "positiva", "elevação"))
        self.assertEqual((by["BB-"]["scale"], by["BB-"]["outlook"]), ("global", "estável"))

    def test_web_printed_fitch_report(self):
        """Shapes seen in real IPE filings: a browser print header, a dateline, the article 'A' before the agency."""
        data = M.pdf([M.page([(30, 800, "3/12/26, 11:50 AM Fitch Assigns 'AAA(bra)' to Exemplo's 21st Debentures"),
                              (60, 760, "Fitch Atribui Rating 'AAA(bra)' à Proposta de 21ª Emissão de Debêntures da Exemplo"),
                              (60, 740, "Fitch Ratings - Rio de Janeiro - 12 Mar 2026: A Fitch Ratings atribuiu hoje o rating"),
                              (60, 720, "Nacional de Longo Prazo 'AAA(bra)' à proposta de 21ª emissão. Perspectiva Estável."),
                              (60, 700, "A Fitch classifica a Exemplo com os IDRs (Issuer Default Ratings) 'BB+' em moeda local."),
                              (60, 680, "Data de referência das demonstrações: 30 de setembro de 2025.")])])
        r = pdfx.rating_report(data)
        self.assertEqual(r["date"], "2026-03-12")
        grades = [x["rating"] for x in r["ratings"]]
        self.assertNotIn("A", grades)
        self.assertIn("AAA(bra)", grades)
        bb = next(x for x in r["ratings"] if x["rating"] == "BB+")
        self.assertEqual(bb["scale"], "global")
        self.assertFalse(any(x["instrument"].startswith("3/12/26") for x in r["ratings"]))

    def test_no_rating_found(self):
        r = pdfx.rating_report(M.pdf([M.page([(60, 760, "Ata da assembleia geral ordinária")])]))
        self.assertFalse(r["ok"])
        self.assertEqual(r["ratings"], [])

    def test_debt_schedule_unruled_and_ruled(self):
        for ruled, src in ((False, "table:text"), (True, "table:lines")):
            r = pdfx.debt_maturities(ddis_pdf(ruled))
            self.assertTrue(r["ok"], r)
            self.assertEqual((r["page"], r["from"], r["unit"], r["scale"]), (2, src, "R$ mil", 1e3))
            self.assertEqual([(x["year"], x["value"], x["open_end"]) for x in r["rows"]],
                             [(2027, 2345.0, False), (2028, 1100.0, False), (2029, 700.0, False), (2030, 4500.0, True)])
            self.assertEqual(r["rows"][0]["value_brl"], 2_345_000)
            self.assertEqual(r["total"], 8645.0)

    def test_debt_schedule_years_across_the_header(self):
        """The common DFP/ITR layout (seen in real filings): years as column headers, 'After 2029', subtotal and total,
        one section per note (borrowings, debentures), each checked against its subtotal and added up by year."""
        def note(title, rows):
            return M.page([(60, 780, title), (60, 760, "(In thousands of Brazilian reais)"),
                           (60, 740, "Current installments by index Current After Total"), (60, 725, "Non-current"),
                           (60, 710, "2027 2028 2029 After 2029 Subtotal")] + [(60, 690 - 15 * i, r) for i, r in enumerate(rows)]
                          + [(60, 560, "The agreements contain covenants triggering accelerated maturity.")])
        data = M.pdf([
            note("15. Loans and financing", ["IPCA 5,458 1,816 3,632 3,631 30,404 39,483 44,941",
                                             "(-) Unamortized cost (526) (226) (421) (378) (1,511) (2,536) (3,062)",
                                             "4,932 1,590 3,211 3,253 28,893 36,947 41,879"]),
            note("16. Debentures - maturity schedule", ["CDI 87,786 216,667 351,455 1,000,000 3,177,022 4,745,144 4,832,930",
                                                        "180,182 285,402 451,558 1,864,833 8,133,246 10,735,039 10,915,221"]),
            note("17. Borrowings (wrong columns)", ["1 2 3 4 5 999 1000"])])  # does not add up: ignored
        r = pdfx.debt_maturities(data)
        self.assertTrue(r["ok"], r)
        self.assertEqual((r["from"], r["pages"], r["unit"]), ("text:columns", [1, 2], "R$ mil"))
        got = [(x["year"], x["open_end"], x.get("current", False), x["value"]) for x in r["rows"]]
        self.assertEqual(got, [(2026, False, True, 185114.0), (2027, False, False, 286992.0), (2028, False, False, 454769.0),
                               (2029, False, False, 1868086.0), (2030, True, False, 8162139.0)])
        self.assertTrue(all(s["checked"] for s in r["sections"]))

    def test_debt_schedule_absent(self):
        r = pdfx.debt_maturities(M.pdf([M.page([(60, 760, "Relatório da administração")])]))
        self.assertFalse(r["ok"])

    def test_generic_tables(self):
        with pdfx._open(ddis_pdf(True)) as pdf:
            ts = pdfx.tables_of(pdf)
        self.assertEqual(len(ts), 1)
        self.assertEqual((ts[0]["page"], ts[0]["n_rows"], ts[0]["n_cols"]), (2, 5, 3))
        self.assertEqual(ts[0]["rows"][1], ["2027", "1.234", "2.345"])
        with pdfx._open(M.pdf([M.page([(60, 760, "Só texto corrido, sem tabela nenhuma neste documento.")])])) as pdf:
            self.assertEqual(pdfx.tables_of(pdf), [])

    def test_cached_run_through_viewer_store(self):
        data = rating_pdf()
        sha = hashlib.sha256(data).hexdigest()
        url = "https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?Tela=ext&numProtocolo=FIX-1"
        with mock.patch.object(docviewer, "_download", return_value=data) as dl:
            a = pdfx.run("rating", url)
            b = pdfx.run("rating", url)
        dl.assert_called_once()  # the viewer keeps the bytes; the parse is cached by SHA-256
        self.assertEqual((a["cached"], b["cached"], a["sha256"]), (False, True, sha))
        self.assertEqual(pdfx.summary("rating", url)["ratings"][0]["rating"], "AA+(bra)")
        self.assertIsNotNone(store.kv_get(f"pdfx:rating:v{pdfx.VERSION}:{sha}"))
        out = pdfx.h_ipe_parse({"link": url, "protocol": "FIX-1"})
        self.assertEqual((out["protocol"], out["fallback"]), ("FIX-1", None))
        t = pdfx.h_tables({"url": url})
        self.assertGreaterEqual(len(t["tables"]), 1)
        self.assertEqual(pdfx.h_tables({"url": url, "page": "2"})["tables"], [])

    def test_history_free_keeps_nothing(self):
        data = ddis_pdf(True)
        url = "https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?Tela=ext&numProtocolo=FIX-2"
        with mock.patch.object(docviewer, "_download", return_value=data), \
                mock.patch.object(ai_exposure, "history_free", return_value=True):
            r = pdfx.run("ddis", url)
        self.assertTrue(r["ok"])
        self.assertIsNone(store.kv_get(f"doc:{url}"))
        self.assertIsNone(store.kv_get(f"pdfx:ddis:v{pdfx.VERSION}:{r['sha256']}"))

    def test_not_a_pdf_and_host_guard(self):
        with self.assertRaises(ValueError):
            pdfx.run("tables", "https://example.com/x.pdf")
        url = "https://www.rad.cvm.gov.br/ENET/x?numProtocolo=FIX-3"
        with mock.patch.object(docviewer, "_download", return_value=b"<html><body>oi</body></html>"):
            with self.assertRaises(ValueError):
                pdfx.run("tables", url)

    def test_ratg_listing_carries_parse(self):
        data = rating_pdf()
        link = "https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?Tela=ext&numProtocolo=FIX-R"
        rows = [{**r, "link": link} if iperatings.classify(r, "rating") else r for r in iperatings.fixture_rows()]
        with mock.patch.object(docviewer, "_download", return_value=data):
            pdfx.run("rating", link)
        with mock.patch.object(iperatings, "security", return_value={"ticker": "DEMO3", "source": iperatings.fixtures.SOURCE}),                 mock.patch.object(iperatings, "fixture_rows", return_value=rows):
            out = iperatings.listing("DEMO3", {}, "rating")
        hit = next(i for i in out["items"] if i["link"] == link)
        self.assertEqual(hit["pdf"]["agency"], "Fitch Ratings")
        self.assertEqual(json.loads(json.dumps(hit["pdf"]))["ratings"][0]["page"], 1)


if __name__ == "__main__":
    unittest.main()
