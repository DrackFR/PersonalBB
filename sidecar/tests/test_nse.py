"""NSE search: incremental FTS5 index over news and cached CVM IPE files, plus the personal partition (viewer
documents: reading history); not the cached SEC submissions, whose CIKs are ALRT's US watch list
(test_ai_exposure_watchlist); LIKE fallback (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import hashlib
import io
import json
import os
import unittest
import zipfile
from unittest import mock

from personalbb_worker import config, newsfeed, nse, store

HEADER = ("CNPJ_Companhia;Nome_Companhia;Codigo_CVM;Data_Referencia;Categoria;Tipo;Especie;Assunto;Data_Entrega;"
          "Tipo_Apresentacao;Protocolo_Entrega;Versao;Link_Download")


def ipe_zip(rows) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("ipe_cia_aberta_2026.csv", "\n".join([HEADER, *rows]).encode("latin-1"))
    return buf.getvalue()


def ipe_row(proto, subject, cat="Fato Relevante", delivered="2026-10-20", cd="99001"):
    return (f"00.000.000/0001-00;ZEBRATECH S.A.;{cd};{delivered};{cat};;;{subject};{delivered};AP;{proto};1;"
            f"https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?numProtocolo={proto}")


def plain(s: str) -> str:
    return s.replace(nse.H0, "").replace(nse.H1, "")


class NseTest(unittest.TestCase):
    def setUp(self):
        conn = nse._db()
        newsfeed._db()
        conn.execute("DELETE FROM news_item WHERE key LIKE 'nsetest:%'")
        conn.execute("DELETE FROM kv WHERE k LIKE 'doc:https://www.sec.gov/Archives/edgar/data/999001/%'")
        conn.execute("INSERT OR REPLACE INTO security(id, ticker, name, cd_cvm, source, ingested_at) VALUES "
                     "('BR:ZEBR3','ZEBR3','Zebratech','99001','t','t'), ('BR:ZEBR4','ZEBR4','Zebratech','99001','t','t')")
        conn.commit()
        self.cvm_dir = config.DATA_DIR / "raw" / "cvm"
        self.sec_dir = config.DATA_DIR / "raw" / "sec_edgar"
        self.cvm_dir.mkdir(parents=True, exist_ok=True)
        self.sec_dir.mkdir(parents=True, exist_ok=True)
        (self.cvm_dir / "ipe_cia_aberta_2026.zip").write_bytes(ipe_zip([
            ipe_row("NSE-1", "Aquisição da Quaggacorp"), ipe_row("NSE-2", "Calendário de eventos", cat="Calendário de Eventos Corporativos"),
            ipe_row("NSE-3", "Emissão de debêntures e aquisição de ativos")]))
        (self.sec_dir / "submissions_999001.json").write_text(json.dumps({
            "cik": "999001", "name": "OKAPI INC", "tickers": ["OKPI"],
            "filings": {"recent": {"form": ["8-K", "10-Q"], "filingDate": ["2026-10-01", "2026-08-01"],
                                   "accessionNumber": ["0000999001-26-000001", "0000999001-26-000002"],
                                   "primaryDocument": ["okpi8k.htm", "okpi10q.htm"], "items": ["2.02,9.01", ""],
                                   "primaryDocDescription": ["8-K", "Quarterly report"], "reportDate": ["", "2026-06-30"]}}}), "utf-8")
        later = "2099-01-01T00:00:00+00:00"
        conn.execute("INSERT INTO news_item(key, source, category, title, url, summary, published_at, collected_at, topics, tickers) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?)", ("nsetest:1", "infomoney", "Mercados", "Zebratech dispara após balanço",
                                                      "https://news.example/1", "Ações da varejista sobem com lucro recorde",
                                                      later, later, '["empresas"]', '["ZEBR3"]'))
        html = b"<html><head><title>Okapi 8-K</title><script>var hidden = 'xyzzyscript';</script></head><body><p>Okapi reports " \
               b"record <b>narwhal</b> revenue.</p><ix:header>xyzzyhidden</ix:header></body></html>"
        sha = hashlib.sha256(html).hexdigest()
        (config.DATA_DIR / "docs").mkdir(parents=True, exist_ok=True)
        (config.DATA_DIR / "docs" / f"{sha}.html").write_bytes(html)
        url = "https://www.sec.gov/Archives/edgar/data/999001/000099900126000001/okpi8k.htm"  # the 8-K, opened in the viewer
        store.kv_set(f"doc:{url}", json.dumps({"url": url, "source": "SEC EDGAR", "sha256": sha, "kind": "html", "size": len(html),
                                               "fetched_at": "2026-10-02T10:00:00+00:00"}))
        conn.commit()
        nse.refresh(force=True)

    def tearDown(self):
        for p in (self.cvm_dir / "ipe_cia_aberta_2026.zip", self.sec_dir / "submissions_999001.json"):
            p.unlink(missing_ok=True)
        conn = store.db()
        conn.execute("DELETE FROM news_item WHERE key LIKE 'nsetest:%'")  # far-future collected_at: never leave it behind
        conn.execute("DELETE FROM kv WHERE k LIKE 'doc:https://www.sec.gov/Archives/edgar/data/999001/%'")
        conn.execute("DELETE FROM security WHERE ticker IN ('ZEBR3', 'ZEBR4')")
        conn.commit()
        nse.refresh(force=True)

    def test_cvm_filings_tagged_with_every_ticker(self):
        r = nse.search("quaggacorp", auto_refresh=False)
        self.assertEqual(r["total"], 1)
        it = r["items"][0]
        self.assertEqual(it["source"], "cvm")
        self.assertEqual(sorted(it["tickers"]), ["ZEBR3", "ZEBR4"])
        self.assertIn(nse.H0, it["title"])
        self.assertEqual(plain(it["title"]), "Aquisição da Quaggacorp")
        self.assertTrue(it["link"].startswith("https://www.rad.cvm.gov.br/"))
        # accent-insensitive prefix match, phrase, exclusion, filters
        self.assertEqual(nse.search("aquisicao", ["cvm"], auto_refresh=False)["total"], 2)
        self.assertEqual(nse.search("aquisicao -debentures", ["cvm"], auto_refresh=False)["total"], 1)
        self.assertEqual(nse.search('"emissão de debêntures"', auto_refresh=False)["total"], 1)
        self.assertEqual(nse.search("aquisicao", ["cvm"], ticker="ZEBR4", auto_refresh=False)["total"], 2)
        self.assertEqual(nse.search("aquisicao", ["cvm"], ticker="PETR4", auto_refresh=False)["total"], 0)
        self.assertEqual(nse.search("aquisicao", ["news"], auto_refresh=False)["total"], 0)
        self.assertEqual(nse.search("aquisicao", since="2026-10-21", auto_refresh=False)["total"], 0)

    def test_sec_news_and_documents(self):
        # the cached submissions file is not read (ALRT polled one per watched US ticker); the viewed document is in
        # the personal partition (reading history), returned only when asked for, under "personal"
        self.assertEqual(nse.search("results operations okapi", ["sec"], auto_refresh=False, personal=True)["total"], 0)
        self.assertEqual(nse.search("quarterly report", auto_refresh=False, personal=True)["personal"]["total"], 0)
        self.assertEqual(nse.search("okapi", auto_refresh=False)["total"], 0)
        self.assertEqual(nse.search("okapi", auto_refresh=False, personal=True)["personal"]["total"], 1)
        news = nse.search("lucro recorde", auto_refresh=False)
        self.assertEqual([i["source"] for i in news["items"]], ["news"])
        self.assertIn(nse.H0, news["items"][0]["snippet"])
        doc = nse.search("narwhal", auto_refresh=False, personal=True)["personal"]  # body text of the viewed HTML filing
        self.assertEqual(doc["total"], 1)
        self.assertEqual(doc["items"][0]["source"], "doc")
        self.assertEqual(plain(doc["items"][0]["title"]), "Okapi 8-K")  # no indexed filing row: the document's <title>
        self.assertEqual(doc["items"][0]["date"], "2026-10-02")         # and the date it was opened
        self.assertEqual(nse.search("xyzzyscript", auto_refresh=False)["total"], 0)  # scripts and the XBRL header are not text
        self.assertEqual(nse.search("xyzzyhidden", auto_refresh=False)["total"], 0)

    def test_incremental_updates_mirror_the_sources(self):
        n0 = store.one("SELECT COUNT(*) AS n FROM nse_doc")["n"]
        self.assertEqual(nse.refresh(force=True)["cvm"], 0)              # unchanged files are not re-read
        (self.cvm_dir / "ipe_cia_aberta_2026.zip").write_bytes(ipe_zip([
            ipe_row("NSE-1", "Aquisição da Quaggacorp concluída"), ipe_row("NSE-2", "Calendário de eventos", cat="Calendário de Eventos Corporativos"),
            ipe_row("NSE-3", "Emissão de debêntures e aquisição de ativos"), ipe_row("NSE-4", "Okavango joint venture")]))
        os.utime(self.cvm_dir / "ipe_cia_aberta_2026.zip", ns=(1, 2_000_000_000_000_000_000))
        out = nse.refresh(force=True)
        self.assertEqual(out["cvm"], 2)                                   # one changed row, one new row
        self.assertEqual(store.one("SELECT COUNT(*) AS n FROM nse_doc")["n"], n0 + 1)
        self.assertEqual(nse.search("concluida", auto_refresh=False)["total"], 1)
        self.assertEqual(nse.search("okavango", auto_refresh=False)["total"], 1)
        store.db().execute("DELETE FROM news_item WHERE key='nsetest:1'")  # the feed dropped it: so does the index
        store.db().commit()
        nse.refresh(force=True)
        self.assertEqual(nse.search("lucro recorde", auto_refresh=False)["total"], 0)

    def test_user_text_is_never_fts_syntax(self):
        for q in ['quagga"corp', "NEAR(a b)", "title:quaggacorp", "a OR", "quaggacorp*", "^quaggacorp", "-x quaggacorp", "x AND (y"]:
            self.assertIn("items", nse.search(q, auto_refresh=False), q)  # quoted terms: no FTS5 syntax error
        self.assertEqual(nse.search("title:quaggacorp", auto_refresh=False)["total"], 0)  # a phrase, not a column filter
        self.assertEqual(nse.search("quaggacorp*", auto_refresh=False)["total"], 1)
        with self.assertRaises(ValueError):
            nse.search("-only -negative", auto_refresh=False)
        for q in ("   ", "(", '""'):
            with self.assertRaises(ValueError):
                nse.search(q, auto_refresh=False)

    def test_like_fallback(self):
        with mock.patch.object(nse, "fts_available", return_value=False):
            r = nse.search("Quaggacorp", auto_refresh=False)
        self.assertEqual(r["engine"], "like")
        self.assertEqual(r["total"], 1)
        self.assertEqual(r["items"][0]["title"], f"Aquisição da {nse.H0}Quaggacorp{nse.H1}")


if __name__ == "__main__":
    unittest.main()
