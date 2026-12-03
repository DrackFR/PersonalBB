"""Document viewer: regulator hosts only, stored by hash, HTML sandboxed, change detection (no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import hashlib
import unittest
from unittest import mock

from personalbb_worker import docviewer

CVM = "https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?numProtocolo=1"
SEC = "https://www.sec.gov/Archives/edgar/data/1/000000000026000001/x-20260726.htm"


class DocViewerTest(unittest.TestCase):
    def test_only_regulator_hosts(self):
        self.assertEqual(docviewer.source_of(CVM), "CVM")
        self.assertEqual(docviewer.source_of(SEC), "SEC EDGAR")
        self.assertEqual(docviewer.source_of("https://www.bcb.gov.br/content/copom/atascopom/Copom281-not20260917281.pdf"), "Banco Central do Brasil")
        self.assertEqual(docviewer.source_of("https://www.federalreserve.gov/monetarypolicy/files/monetary20260917a1.pdf"), "Federal Reserve")
        # REGS regulators: CVM's legislation site keeps the CVM source, the others are under the REGS connector
        self.assertEqual(docviewer.source_of("https://conteudo.cvm.gov.br/legislacao/resolucoes/resol175.html"), "CVM")
        self.assertEqual(docviewer.source_of("https://www.govinfo.gov/content/pkg/FR-2026-12-02/html/2026-24209.htm"), "Regulatory feeds")
        # ASIC items link to asic.gov.au pages; their PDFs are on download.asic.gov.au
        for ok in ("https://asic.gov.au/about-asic/news-centre/find-a-media-release/2026-releases/26-307mr-x/",
                   "https://www.asic.gov.au/regulatory-resources/x/", "https://download.asic.gov.au/media/abc/cp-392.pdf"):
            self.assertEqual(docviewer.source_of(ok), "Regulatory feeds", ok)
        for bad in ("https://govinfo.gov.evil.com/x", "https://www.fca.org.uk.evil.com/x", "http://www.esma.europa.eu/x"):
            with self.assertRaises(ValueError):
                docviewer.source_of(bad)
        for bad in ("https://example.com/a.pdf", "http://www.sec.gov/x", "https://sec.gov.evil.com/x", "file:///c:/x", "https://bcb.gov.br.evil.com/x"):
            with self.assertRaises(ValueError):
                docviewer.source_of(bad)

    def test_sniff(self):
        self.assertEqual(docviewer.sniff(b"%PDF-1.6 ..."), "pdf")
        self.assertEqual(docviewer.sniff(b"PK\x03\x04"), "zip")
        self.assertEqual(docviewer.sniff(b"\n<!DOCTYPE html><html>"), "html")
        self.assertEqual(docviewer.sniff(b"\xff\xfe\x00\x81\x82"), "bin")

    def test_stored_by_hash_and_change_flagged(self):
        with mock.patch.object(docviewer, "get_bytes", return_value=b"%PDF-1.4 first"):
            a = docviewer.fetch(CVM, refresh=True)
            again = docviewer.fetch(CVM)
        self.assertEqual(a["sha256"], hashlib.sha256(b"%PDF-1.4 first").hexdigest())
        self.assertEqual(again["sha256"], a["sha256"])
        self.assertFalse(a["changed"])
        raw = docviewer.h_raw({}, a["sha256"], "pdf")
        self.assertEqual(raw.body, b"%PDF-1.4 first")
        self.assertEqual(raw.content_type, "application/pdf")
        with mock.patch.object(docviewer, "get_bytes", return_value=b"%PDF-1.4 second"):
            b = docviewer.fetch(CVM, refresh=True)
        self.assertTrue(b["changed"])
        self.assertEqual(b["first_sha256"], a["sha256"])

    def test_html_is_sandboxed_with_base(self):
        with mock.patch.object(docviewer, "get_bytes", return_value=b"<html><head></head><body><script>x()</script></body></html>"), \
                mock.patch("personalbb_worker.sources.edgar._headers", return_value={}):
            s = docviewer.fetch(SEC, refresh=True)
        raw = docviewer.h_raw({"base": SEC}, s["sha256"], "html")
        self.assertIn("sandbox", raw.headers["Content-Security-Policy"])
        self.assertIn("default-src 'none'", raw.headers["Content-Security-Policy"])
        self.assertIn(f'<base href="{SEC}">'.encode(), raw.body)
        other = docviewer.h_raw({"base": "https://evil.example/"}, s["sha256"], "html")
        self.assertNotIn(b"evil.example", other.body)


if __name__ == "__main__":
    unittest.main()
