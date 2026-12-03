from _isolation import TMP as _TMP  # noqa: F401

import base64
import io
import os
import unittest
import zipfile
from email.message import EmailMessage

import _pdfmake
from personalbb_worker import config, rms, rmsoffice as o, store


# Saving a note freezes a data snapshot of its tickers (rms.FREEZE_ON_SAVE), which reads the live price path: off here,
# so these tests stay offline.
_freeze = None


def setUpModule():
    global _freeze
    _freeze, rms.FREEZE_ON_SAVE = rms.FREEZE_ON_SAVE, False


def tearDownModule():
    rms.FREEZE_ON_SAVE = _freeze

CT = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
      '<Default Extension="xml" ContentType="application/xml"/></Types>')
WNS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def zipped(files: dict) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CT)
        for k, v in files.items():
            z.writestr(k, v)
    return b.getvalue()


def wp(text, style=None, bold=False, num=None):
    ppr = (f'<w:pStyle w:val="{style}"/>' if style else "") + (
        f'<w:numPr><w:ilvl w:val="0"/><w:numId w:val="{num}"/></w:numPr>' if num else "")
    rpr = "<w:rPr><w:b/></w:rPr>" if bold else ""
    return f'<w:p><w:pPr>{ppr}</w:pPr><w:r>{rpr}<w:t>{text}</w:t></w:r></w:p>'


def make_docx() -> bytes:
    body = (wp("Memo NVDA", "Title") + wp("Tese", "Heading1") + wp("Texto com ") .replace("</w:p>", "")
            + '<w:r><w:rPr><w:b/></w:rPr><w:t>negrito</w:t></w:r></w:p>'
            + wp("item um", "ListParagraph", num=1) + wp("item dois", "ListParagraph", num=1)
            + wp("passo", "ListParagraph", num=2)
            + '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Ano</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>EPS</w:t></w:r></w:p></w:tc></w:tr>'
              '<w:tr><w:tc><w:p><w:r><w:t>2025</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>3,1</w:t></w:r></w:p></w:tc></w:tr></w:tbl>')
    numbering = (f'<w:numbering {WNS}><w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0"><w:numFmt w:val="bullet"/></w:lvl></w:abstractNum>'
                 '<w:abstractNum w:abstractNumId="1"><w:lvl w:ilvl="0"><w:numFmt w:val="decimal"/></w:lvl></w:abstractNum>'
                 '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num><w:num w:numId="2"><w:abstractNumId w:val="1"/></w:num></w:numbering>')
    core = ('<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/">'
            '<dc:title>Core title</dc:title><dc:creator>Ana</dc:creator><dcterms:created>2026-03-04T10:00:00Z</dcterms:created>'
            '</cp:coreProperties>')
    return zipped({"word/document.xml": f'<w:document {WNS}><w:body>{body}</w:body></w:document>',
                   "word/numbering.xml": numbering, "docProps/core.xml": core})


PNS = 'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
RNS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def slide(title, bullets):
    sp = lambda ph, paras: (f'<p:sp><p:nvSpPr><p:nvPr><p:ph type="{ph}"/></p:nvPr></p:nvSpPr><p:txBody>'
                            + "".join(f'<a:p><a:r><a:t>{t}</a:t></a:r></a:p>' for t in paras) + '</p:txBody></p:sp>')
    return f'<p:sld {PNS}><p:cSld><p:spTree>{sp("title", [title])}{sp("body", bullets)}</p:spTree></p:cSld></p:sld>'


def make_pptx() -> bytes:
    pres = (f'<p:presentation {PNS} xmlns:r="{RNS}"><p:sldIdLst><p:sldId id="256" r:id="rId2"/>'
            '<p:sldId id="257" r:id="rId1"/></p:sldIdLst></p:presentation>')
    rels = ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Id="rId1" Type="{RNS}/slide" Target="slides/slide1.xml"/>'
            f'<Relationship Id="rId2" Type="{RNS}/slide" Target="slides/slide2.xml"/></Relationships>')
    return zipped({"ppt/presentation.xml": pres, "ppt/_rels/presentation.xml.rels": rels,
                   "ppt/slides/slide1.xml": slide("Second in file", ["last"]),
                   "ppt/slides/slide2.xml": slide("Visao geral", ["ponto A", "ponto B"])})


def make_xlsx() -> bytes:
    SN = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    wb = f'<workbook {SN} xmlns:r="{RNS}"><sheets><sheet name="Modelo" sheetId="1" r:id="rId1"/></sheets></workbook>'
    rels = ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Id="rId1" Type="{RNS}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
    sst = f'<sst {SN}><si><t>Receita</t></si><si><t>Ano</t></si></sst>'
    sheet = (f'<worksheet {SN}><sheetData><row r="1"><c r="A1" t="s"><v>1</v></c><c r="B1" t="s"><v>0</v></c></row>'
             '<row r="2"><c r="A2"><v>2025</v></c><c r="B2"><v>1500.5</v></c></row></sheetData></worksheet>')
    return zipped({"xl/workbook.xml": wb, "xl/_rels/workbook.xml.rels": rels, "xl/sharedStrings.xml": sst,
                   "xl/worksheets/sheet1.xml": sheet})


def make_eml() -> bytes:
    m = EmailMessage()
    m["Subject"] = "Resultado PETR4 4T25"
    m["From"] = "Joao Silva <joao@corretora.com>"
    m["To"] = "me@example.com"
    m["Date"] = "Tue, 02 Dec 2025 09:30:00 -0300"
    m.set_content("Segue a nota sobre PETR4.\n\n- ponto um\n- ponto dois")
    m.add_attachment(b"col1;col2\n1;2\n", maintype="text", subtype="csv", filename="dados.csv")
    return m.as_bytes()


def make_mht() -> bytes:
    html = "<html><head><title>Pagina OneNote</title></head><body><h1>Reuniao</h1><p>Falamos de <b>VALE3</b>.</p>"\
           "<ul><li>a</li><li>b</li></ul><table><tr><td>x</td><td>y</td></tr><tr><td>1</td><td>2</td></tr></table></body></html>"
    qp = html.replace("=", "=3D")
    return ("MIME-Version: 1.0\r\nContent-Type: multipart/related; boundary=\"b1\"\r\n\r\n--b1\r\n"
            "Content-Type: text/html; charset=\"utf-8\"\r\nContent-Transfer-Encoding: quoted-printable\r\n\r\n"
            + qp + "\r\n--b1--\r\n").encode()


class Extract(unittest.TestCase):
    def test_docx(self):
        x = o.extract("memo.docx", make_docx())
        self.assertEqual(x["title"], "Memo NVDA")
        self.assertEqual(x["owner"], "Ana")
        self.assertEqual(x["doc_date"], "2026-03-04")
        self.assertIn("# Tese", x["body"])
        self.assertIn("**negrito**", x["body"])
        self.assertIn("- item um\n- item dois", x["body"])
        self.assertIn("1. passo", x["body"])
        self.assertIn("| Ano | EPS |", x["body"])
        self.assertIn("| 2025 | 3,1 |", x["body"])
        self.assertIn("negrito", x["text"])
        self.assertNotIn("**", x["text"])

    def test_pptx_order_and_titles(self):
        x = o.extract("deck.pptx", make_pptx())
        self.assertEqual(x["title"], "Visao geral")
        b = x["body"]
        self.assertLess(b.index("## Visao geral"), b.index("## Second in file"))
        self.assertIn("- ponto A\n- ponto B", b)

    def test_xlsx(self):
        x = o.extract("m.xlsx", make_xlsx())
        self.assertIn("## Modelo", x["body"])
        self.assertIn("| Ano | Receita |", x["body"])
        self.assertIn("| 2025 | 1500.5 |", x["body"])

    def test_eml(self):
        x = o.extract("a.eml", make_eml())
        self.assertEqual(x["title"], "Resultado PETR4 4T25")
        self.assertEqual(x["owner"], "Joao Silva")
        self.assertEqual(x["doc_date"], "2025-12-02")
        self.assertEqual(x["doc_type"], "email")
        self.assertIn("Segue a nota", x["body"])
        self.assertEqual([a["name"] for a in x["attachments"]], ["dados.csv"])
        self.assertEqual(x["attachments"][0]["data"], b"col1;col2\n1;2\n")

    def test_mht(self):
        x = o.extract("onenote.mht", make_mht())
        self.assertEqual(x["title"], "Pagina OneNote")
        self.assertIn("# Reuniao", x["body"])
        self.assertIn("**VALE3**", x["body"])
        self.assertIn("- a\n- b", x["body"])
        self.assertIn("| x | y |", x["body"])

    def test_html_md_txt_csv_pdf(self):
        self.assertIn("## H2", o.extract("a.html", b"<h2>H2</h2><p>t</p>")["body"])
        self.assertEqual(o.extract("n.md", b"# Minha nota\n\ntexto")["title"], "Minha nota")
        self.assertEqual(o.extract("relatorio_final.txt", b"so texto")["title"], "relatorio final")
        c = o.extract("t.csv", b"a;b\n1;2\n")
        self.assertIn("| a | b |", c["body"])
        pdf = _pdfmake.pdf([_pdfmake.page([(72, 770, "RESUMO EXECUTIVO", 14), (72, 740, "Texto do relatorio sobre a empresa.")])])
        p = o.extract("r.pdf", pdf)
        self.assertIn("RESUMO EXECUTIVO", p["text"])

    def test_errors(self):
        with self.assertRaises(ValueError) as c:
            o.extract("mail.msg", b"x")
        self.assertIn(".eml", str(c.exception))
        with self.assertRaises(ValueError):
            o.extract("a.exe", b"x")
        with self.assertRaises(ValueError):
            o.extract("a.docx", b"not a zip")
        with self.assertRaises(ValueError):
            o.extract("a.txt", b"")

    def test_doctype_rejected(self):
        evil = ('<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;&a;">]>'
                f'<w:document {WNS}><w:body><w:p><w:r><w:t>&b;</w:t></w:r></w:p></w:body></w:document>')
        with self.assertRaises(ValueError) as c:
            o.extract("e.docx", zipped({"word/document.xml": evil}))
        self.assertIn("DOCTYPE", str(c.exception))

    def test_zip_bomb_rejected(self):
        old = o.MAX_UNZIPPED
        try:
            o.MAX_UNZIPPED = 50_000
            with self.assertRaises(ValueError):
                o.extract("b.docx", zipped({"word/document.xml": "<a>" + "x" * 200_000 + "</a>"}))
        finally:
            o.MAX_UNZIPPED = old
        many = io.BytesIO()
        with zipfile.ZipFile(many, "w") as z:
            for i in range(o.MAX_ENTRIES + 1):
                z.writestr(f"f{i}", b"")
        with self.assertRaises(ValueError):
            o.extract("m.docx", many.getvalue())


class Import(unittest.TestCase):
    def setUp(self):
        rms.db()

    def test_import_dedupe_attachments(self):
        eml = make_eml()
        r = o.import_files([{"name": "a.eml", "data": eml}, {"name": "memo.docx", "data": make_docx()}],
                           {"tickers": ["nvda"], "tags": ["import"], "owner": "eu"})
        self.assertTrue(r["ok"], r)
        self.assertEqual(len(r["created"]), 2)
        em = next(d for d in r["created"] if d["source"] == "import:eml")
        self.assertEqual(em["doc_type"], "email")
        self.assertEqual(em["owner"], "Joao Silva")
        self.assertIn("NVDA", em["tickers"])
        self.assertIn("PETR4", em["tickers"])
        full = rms.get_doc(em["id"])
        self.assertEqual(sorted(a["name"] for a in full["attachments"]), ["a.eml", "dados.csv"])
        self.assertEqual(full["source_name"], "a.eml")
        word = next(d for d in r["created"] if d["source"] == "import:docx")
        self.assertEqual(word["owner"], "eu")
        again = o.import_files([{"name": "copy.eml", "data": eml}])
        self.assertEqual(again["created"], [])
        self.assertEqual(again["duplicates"], [{"name": "copy.eml", "doc_id": em["id"]}])
        bad = o.import_files([{"name": "x.msg", "data": b"1"}, {"name": "n.txt", "data": b"ok nota"}])
        self.assertEqual(len(bad["failed"]), 1)
        self.assertEqual(len(bad["created"]), 1)
        self.assertFalse(bad["ok"])

    def test_route_base64(self):
        r = o.h_office({"op": "import", "files": [{"name": "r.md", "base64": base64.b64encode(b"# Rota\n\nconteudo unico rota").decode()}]})
        self.assertEqual(r["created"][0]["title"], "Rota")
        with self.assertRaises(ValueError):
            o.h_office({"op": "nope"})

    def test_raw_upload_import_and_attach(self):
        r = o.upload(b"# Upload cru\n\ncorpo unico do upload", "pasta%2Fnota%20up.md", {"tickers": ["petr4, vale3"], "tags": "cru"})
        self.assertTrue(r["ok"], r)
        doc = r["created"][0]
        self.assertEqual(doc["title"], "Upload cru")
        self.assertEqual(rms.get_doc(doc["id"])["source_name"], "nota up.md")   # URL-decoded, folder part dropped
        self.assertEqual(doc["tickers"][:2], ["PETR4", "VALE3"])
        self.assertIn("cru", doc["tags"])
        self.assertEqual(o.upload(b"# Upload cru\n\ncorpo unico do upload", "outra.md")["duplicates"],
                         [{"name": "outra.md", "doc_id": doc["id"]}])
        att = o.upload(b"a,b\n1,2\n", "tab%C3%A9la.csv", {"doc_id": [str(doc["id"])], "mime": ["text/csv"]})
        self.assertEqual((att["attachment"]["name"], att["attachment"]["mime"]), ("tabéla.csv", "text/csv"))
        self.assertEqual(sorted(a["name"] for a in att["doc"]["attachments"]), ["nota up.md", "tabéla.csv"])
        self.assertTrue(o.upload(b"a,b\n1,2\n", "de novo.csv", {"doc_id": str(doc["id"])})["attachment"]["dedup"])
        for data, name, q in ((b"", "x.md", None), (b"x", "x.md", {"doc_id": "abc"})):
            with self.assertRaises(ValueError):
                o.upload(data, name, q)
        with self.assertRaises(LookupError):
            o.upload(b"x", "x.txt", {"doc_id": "999999"})

    def test_inbox_scan(self):
        d = o.inbox_dir()
        self.assertEqual(o.h_inbox({})["pending"], [])
        d.mkdir(parents=True, exist_ok=True)
        (d / "nota.md").write_bytes(b"# Nota do inbox\n\ncorpo inbox")
        (d / "quebrado.pdf").write_bytes(b"not a pdf")
        (d / "~$lock.docx").write_bytes(b"x")
        st = o.h_inbox({})
        self.assertEqual(sorted(p["name"] for p in st["pending"]), ["nota.md", "quebrado.pdf"])
        self.assertEqual(str(d), st["path"])
        r = o.inbox_scan(settle=0)
        self.assertEqual([c["title"] for c in r["created"]], ["Nota do inbox"])
        self.assertEqual([f["name"] for f in r["failed"]], ["quebrado.pdf"])
        self.assertTrue((d / "imported" / "nota.md").exists())
        self.assertTrue((d / "failed" / "quebrado.pdf").exists())
        self.assertFalse((d / "nota.md").exists())
        st = o.h_inbox({})
        self.assertEqual(st["pending"], [])
        self.assertEqual(st["imported_count"], 1)
        self.assertEqual(st["failed"][0]["name"], "quebrado.pdf")
        self.assertIn("PersonalBB", str(d) + "PersonalBB")
        self.assertTrue(str(d).startswith(os.environ["PERSONALBB_STATE_DIR"]))


class Export(unittest.TestCase):
    BODY = ("# Tese\n\nTexto com **negrito**, *italico* e [link](https://x.com/a).\n\n## Riscos\n\n- um\n- dois\n  - sub\n\n"
            "1. primeiro\n2. segundo\n\n| Ano | EPS |\n| --- | --- |\n| 2025 | 3,1 |\n| 2026 | 4,0 |\n\n```\ncodigo\n```")

    def make(self):
        return rms.create_doc({"title": "Nota: Ações & Tese", "body": self.BODY, "tickers": ["NVDA", "PETR4"],
                               "owner": "Eu", "doc_date": "2026-05-06", "doc_type": "thesis"})

    def test_docx_roundtrip(self):
        d = self.make()
        raw = o.export_doc(d["id"], "docx")
        self.assertIn("attachment", raw.headers["Content-Disposition"])
        self.assertTrue(raw.headers["Content-Disposition"].isascii())
        z = zipfile.ZipFile(io.BytesIO(raw.body))
        for part in ("[Content_Types].xml", "_rels/.rels", "word/document.xml", "word/styles.xml", "docProps/core.xml"):
            self.assertIn(part, z.namelist())
        self.assertIn("Heading1", z.read("word/styles.xml").decode())
        x = o.extract("out.docx", raw.body)
        self.assertEqual(x["title"], "Nota: Ações & Tese")
        self.assertEqual(x["owner"], "Eu")
        self.assertIn("# Tese", x["body"])
        self.assertIn("## Riscos", x["body"])
        self.assertIn("**negrito**", x["body"])
        self.assertIn("*italico*", x["body"])
        self.assertIn("https://x.com/a", x["body"])
        self.assertIn("- um\n- dois", x["body"])
        self.assertIn("1. primeiro\n1. segundo", x["body"])
        self.assertIn("| 2025 | 3,1 |", x["body"])
        self.assertIn("| Ano | EPS |", x["body"])
        self.assertIn("Tickers: NVDA, PETR4", x["body"])

    def test_other_formats_and_errors(self):
        d = self.make()
        md = o.export_doc(d["id"], "md")
        self.assertTrue(md.body.decode().startswith("# Nota: Ações & Tese"))
        self.assertIn("filename=\"Nota_Acoes_Tese.md\"", md.headers["Content-Disposition"])
        h = o.export_doc(d["id"], "html").body.decode()
        self.assertIn("<h2>Riscos</h2>", h)
        self.assertIn("<th>Ano</th>", h)
        self.assertIn("<strong>negrito</strong>", h)
        t = o.export_doc(d["id"], "txt").body.decode()
        self.assertIn("negrito", t)
        self.assertNotIn("**", t)
        with self.assertRaises(ValueError):
            o.export_doc(d["id"], "pdf")
        with self.assertRaises(LookupError):
            o.export_doc(999999, "docx")
        self.assertIsInstance(o.h_export({"format": "md"}, str(d["id"])), o.Raw)


class Excel(unittest.TestCase):
    def test_xl(self):
        rms.field_set("NVDA", {rms.F_TARGET: 1234.5, rms.F_STAGE: "ACTIVE", rms.F_PEERS: ["AMD", "INTC"]})
        g = lambda t, f: o.h_xl({"ticker": t, "field": f}).body.decode()  # noqa: E731
        self.assertEqual(g("nvda", rms.F_TARGET), "1234.5")
        self.assertEqual(g("NVDA", rms.F_STAGE.lower()), "ACTIVE")
        self.assertEqual(g("NVDA", rms.F_PEERS), "AMD, INTC")
        self.assertEqual(g("NVDA", rms.F_BEAR), "")
        self.assertEqual(g("ZZZZ", rms.F_REC), "")
        self.assertEqual(g("", ""), "")
        self.assertTrue(o.h_xl({"ticker": "NVDA", "field": rms.F_STAGE}).content_type.startswith("text/plain"))


if __name__ == "__main__":
    unittest.main()
