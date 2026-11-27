"""DG-4 CNPJ: Receita Federal files — streaming / transcoding (stdlib), request validation, the "needs bigdata" answer,
and (with the bigdata pack) the whole filtered ingest of tiny latin-1 zips into cnpj.sqlite and the three views."""

import _isolation  # noqa: F401  (must precede personalbb_worker imports)

import functools
import io
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from personalbb_worker import cnpjdb, packs
from personalbb_worker.sources import cnpj_rf


def _csv(rows) -> bytes:
    return "".join(";".join(f'"{c}"' for c in r) + "\n" for r in rows).encode("latin-1")


def _zip(name: str, rows) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(name, _csv(rows))
    return buf.getvalue()


E = ["", "", "", "", "", "", "", "", "", ""]
SOCIOS = [
    ["33000167", "1", "UNIAO FEDERAL", "00394460000141", "16", "19531003", "", "", "", "", "0"],
    ["33000167", "2", "MARIA DA SILVA", "***123456**", "10", "20200101", "", "", "", "", "5"],
    ["02709449", "1", "PETROLEO BRASILEIRO S A PETROBRAS", "33000167000101", "22", "19980601", "", "", "", "", "0"],
    ["11111111", "1", "UNIAO FEDERAL", "00394460", "22", "20100101", "", "", "", "", "0"],
    ["22222222", "2", "JOAO NINGUEM", "***999999**", "49", "20010101", "", "", "", "", "4"],
    ["02709449", "2", "PESSOA DA SUBSIDIARIA", "***555555**", "10", "20150101", "", "", "", "", "4"],
]
EMPRESAS0 = [["33000167", "PETRÓLEO BRASILEIRO S A PETROBRAS", "2038", "16", "205431960490,52", "05", ""],
             ["99999999", "PADARIA SEM RELAÇÃO LTDA", "2062", "49", "1000,00", "01", ""]]
EMPRESAS1 = [["02709449", "PETROBRAS TRANSPORTE S A TRANSPETRO", "2054", "10", "5000000,00", "05", ""],
             ["11111111", "OUTRA ESTATAL S A", "2038", "10", "1,00", "05", ""]]


def _est(root, ordem, dv, mf, sit, uf, mun, cnae="0600001"):
    return [root, ordem, dv, mf, "FANTASIA", sit, "20050103", "00", "", "", "19531003", cnae, "1921700,4930202", "AVENIDA",
            "REPUBLICA DO CHILE", "65", "", "CENTRO", "20031912", uf, mun, "21", "32241510", "", "", "", "", "contato@exemplo.com.br",
            "", ""]


ESTAB = [_est("33000167", "0001", "01", "1", "02", "RJ", "6001"), _est("33000167", "0002", "82", "2", "02", "SP", "7107"),
         _est("33000167", "0003", "63", "2", "08", "SP", "7107"), _est("02709449", "0001", "59", "1", "02", "RJ", "6001"),
         _est("99999999", "0001", "00", "1", "02", "MG", "4123")]
SMALL = {"Cnaes": [["0600001", "Extração de petróleo e gás natural"], ["1921700", "Fabricação de produtos do refino de petróleo"]],
         "Qualificacoes": [["16", "Presidente"], ["22", "Sócio"], ["10", "Diretor"]],
         "Naturezas": [["2038", "Sociedade de Economia Mista"]], "Municipios": [["6001", "RIO DE JANEIRO"], ["7107", "SAO PAULO"]],
         "Motivos": [["00", "SEM MOTIVO"]], "Paises": [["105", "BRASIL"]]}
FILES = {"Socios0": SOCIOS, "Empresas0": EMPRESAS0, "Empresas1": EMPRESAS1, "Estabelecimentos0": ESTAB}


class Stdlib(unittest.TestCase):
    def test_member_chunks_cut_at_row_ends_and_transcode(self):
        d = Path(tempfile.mkdtemp(prefix="dg4cnpj_"))
        try:
            zp = d / "Empresas0.zip"
            zp.write_bytes(_zip("K3241.EMPRECSV", EMPRESAS0 * 20))
            pieces = list(cnpj_rf.member_chunks(zp, slice_bytes=150))
            self.assertGreater(len(pieces), 3)
            text = b"".join(pieces).decode("utf-8")
            self.assertEqual(text.count("\n"), 40)
            self.assertIn("PETRÓLEO", text)
            for p in pieces:
                self.assertTrue(p.endswith(b'"\n'))
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_read_small_and_url(self):
        rows = cnpj_rf.read_small(_zip("F.K03200$Z.D41114.CNAECSV", SMALL["Cnaes"]))
        self.assertEqual(rows[0], ("0600001", "Extração de petróleo e gás natural"))
        self.assertTrue(cnpj_rf.url("2026-11", "Socios3").endswith("/public.php/webdav/2026-11/Socios3.zip"))
        with self.assertRaises(ValueError):
            cnpj_rf.url("2026-11", "../x")
        self.assertEqual(len(cnpj_rf.parts()), 30)
        self.assertEqual(cnpj_rf.months_back(__import__("datetime").date(2026, 1, 5), 2), ["2026-01", "2025-12"])

    def test_request_needs_confirm_and_valid_parts(self):
        with self.assertRaises(ValueError):
            cnpjdb.parse_request({})
        with self.assertRaises(ValueError):
            cnpjdb.parse_request({"confirm": True, "parts": ["Simples"]})
        r = cnpjdb.parse_request({"confirm": True, "parts": ["Socios1"], "roots": ["33.000.167"]})
        self.assertEqual((r["parts"], r["roots"]), (["Socios1"], ["33000167"]))

    def test_missing_pack_is_a_424(self):
        with mock.patch.object(packs, "available", return_value=False), \
                mock.patch.object(packs, "require", side_effect=packs.PackMissing("bigdata", {}, "x")):
            with self.assertRaises(packs.PackMissing) as cm:
                cnpjdb.start({"parts": None}, run_async=False)
        self.assertEqual(cm.exception.status, 424)
        with mock.patch.object(packs, "require", side_effect=ValueError("pacote desconhecido")):
            with self.assertRaises(packs.PackMissing):
                cnpjdb.require_pack()

    def test_views_before_any_load_say_not_loaded(self):
        with mock.patch.object(cnpjdb, "db_path", return_value=Path(tempfile.gettempdir()) / "no-such-cnpj.sqlite"):
            with self.assertRaises(LookupError) as cm:
                cnpjdb.company("33000167")
            self.assertEqual(cm.exception.status, 404)
            self.assertIsNone(cnpjdb.status()["loaded"])


@unittest.skipUnless(cnpjdb.pack_available(), "needs the bigdata pack (duckdb)")
class Ingest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = Path(tempfile.mkdtemp(prefix="dg4cnpj_src_"))
        for name, rows in FILES.items():
            (cls.src / f"{name}.zip").write_bytes(_zip(f"{name}.CSV", rows))

        def fake_download(month, name, dest, cancel=None, progress=None):
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(cls.src / f"{name}.zip", dest)
            return dest
        with mock.patch.object(cnpj_rf, "download", fake_download), \
                mock.patch.object(cnpj_rf, "small_file", lambda m, n: _zip(f"{n}.CSV", SMALL[n])), \
                mock.patch.object(cnpj_rf, "member_chunks", functools.partial(cnpj_rf.member_chunks, slice_bytes=300)):
            cls.info = cnpjdb.ingest({"month": "2026-11", "parts": list(FILES), "roots": ["33000167"], "listed": False})

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.src, ignore_errors=True)
        shutil.rmtree(cnpjdb.root_dir(), ignore_errors=True)

    def test_filter_keeps_only_the_group(self):
        c = self.info["counts"]
        self.assertEqual(c["empresa"], 3)  # Petrobras, Transpetro, the sibling; never the bakery
        self.assertEqual(c["estab"], 4)
        self.assertTrue(self.info["partial"])
        self.assertFalse(any(cnpjdb.root_dir().glob("zip/2026-11/*.zip")))  # zips deleted after loading
        self.assertFalse(any(cnpjdb.root_dir().glob("work-*")))

    def test_company_view(self):
        d = cnpjdb.company("33000167")
        self.assertEqual(d["razao"], "PETRÓLEO BRASILEIRO S A PETROBRAS")
        self.assertAlmostEqual(d["capital"], 205431960490.52)
        self.assertEqual(d["natureza"]["descr"], "Sociedade de Economia Mista")
        self.assertEqual(d["hq"]["cnpj"], "33000167000101")
        self.assertEqual(d["hq"]["cnae"]["descr"], "Extração de petróleo e gás natural")
        self.assertEqual(d["hq"]["municipio"], "RIO DE JANEIRO")
        self.assertEqual(d["establishments"]["total"], 3)
        self.assertEqual(d["establishments"]["by_status"], {"ATIVA": 2, "BAIXADA": 1})
        self.assertEqual(d["partners"]["natural_persons"], 1)
        self.assertNotIn("contato@exemplo.com.br", repr(d))

    def test_qsa_only_for_listed_roots(self):
        q = cnpjdb.qsa("33000167")
        names = {p["name"] for p in q["partners"]}
        self.assertEqual(names, {"UNIAO FEDERAL", "MARIA DA SILVA"})
        self.assertEqual(next(p for p in q["partners"] if p["type"] == "PJ")["qualification"], "Presidente")
        sub = cnpjdb.qsa("02709449")
        self.assertEqual([p["type"] for p in sub["partners"]], ["PJ"])  # the subsidiary's natural person was never kept
        self.assertIsNotNone(sub["note"])
        self.assertNotIn("JOAO NINGUEM", repr(cnpjdb.qsa("22222222")))

    def test_group_map(self):
        g = cnpjdb.group("33000167")
        self.assertEqual([p["root"] for p in g["parents"]], ["00394460"])
        self.assertEqual([c["root"] for c in g["children"]], ["02709449"])
        self.assertEqual([s["root"] for s in g["siblings"]], ["11111111"])
        self.assertTrue(g["parents"][0]["name"])
        self.assertNotIn("MARIA", repr(g))


if __name__ == "__main__":
    unittest.main()
