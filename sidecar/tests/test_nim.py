"""NIM: CVM offerings parsing, the BR / US views and the route in fixtures mode."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import io
import unittest
import zipfile
from datetime import date
from unittest import mock

from personalbb_worker import config, nim
from personalbb_worker.sources import cvm_ofertas

HEAD = ("Numero_Requerimento;Rito_Requerimento;Numero_Processo;Data_requerimento;Data_Registro;Data_Encerramento;Status_Requerimento;"
        "Valor_Mobiliario;Tipo_requerimento;Bookbuilding;CNPJ_Emissor;Nome_Emissor;CNPJ_Lider;Nome_Lider;Grupo_Coordenador;Tipo_Oferta;"
        "Emissao;Qtde_Total_Registrada;Valor_Total_Registrado;Oferta_inicial;Oferta_vasos_comunicantes;Publico_alvo;Reabertura_serie;"
        "Titulo_classificado_como_sustentavel;Titulo_padronizado;Destinacao_recursos;Data_deliberacao_aprovou_oferta;Mercado_negociacao;"
        "Tipo_lastro;Regime_fiduciario;Ativos_alvo;Descricao_garantias;Descricao_lastro;Identificacao_devedores_coobrigados;"
        "Possibilidade_revolvencia;FIDC_nao_padronizado;Titulo_incentivado;Regime_distribuicao")
LINE1 = ("29047;Automático;SRE/3993/2026;2026-12-10;2026-12-10;;Registro Concedido;Cotas de FIDC;OPD Aut Profissional;N;"
         "70.132.801/0001-96;BRAVE FIDC;62.232.889/0001-90;BANCO DAYCOVAL S.A.;COORDENADOR PLENO;PRIMARIA;1;100000;100000000.00;S;;"
         "Profissional;;N;;;04/12/2026;Bolsa;Pulverizado;;;;;;;N;N;Melhores Esforços")
LINE2 = ("29048;Automático;SRE/3994/2026;2026-12-01;2026-12-02;;Registro Concedido;Debêntures;OPD Aut;S;11.111.111/0001-11;"
         "ENERGIA SA;22.222.222/0001-22;BANCO ITAU BBA S.A.;LIDER;PRIMARIA;3;500000;500000000.00;S;;Profissional;;S;;;;;;;;;;;;N;S;Garantia Firme")
LINE3 = ("29049;Automático;SRE/1/2026;2026-06-01;2026-06-01;;Registro Concedido;Cotas de FII;OPD;N;3;FII Z;4;BANCO;L;PRIMARIA;1;1;1000.00;S;;"
         "Qualificado;;N;;;;;;;;;;;;N;N;x")


class Parse(unittest.TestCase):
    def test_parse_csv_and_zip(self):
        text = "\n".join([HEAD, LINE1, LINE2, LINE3])
        rows = cvm_ofertas.parse_csv(text)
        self.assertEqual(len(rows), 3)
        r = rows[1]
        self.assertEqual((r["security"], r["issuer"], r["registered"], r["amount"]), ("Debêntures", "ENERGIA SA", "2026-12-02", 500e6))
        self.assertTrue(r["incentivized"])
        self.assertTrue(r["sustainable"])
        self.assertTrue(r["bookbuilding"])
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr(cvm_ofertas.MEMBER, text.encode("latin-1"))
        self.assertEqual(len(cvm_ofertas.parse_zip(buf.getvalue())), 3)
        with self.assertRaises(Exception):
            cvm_ofertas.parse_csv("a;b\n1;2")

    def test_br_view(self):
        rows = cvm_ofertas.parse_csv("\n".join([HEAD, LINE1, LINE2, LINE3]))
        v = nim.br_view(rows, 30, "debt", today=date(2026, 12, 12))
        self.assertEqual([r["issuer"] for r in v["rows"]], ["BRAVE FIDC", "ENERGIA SA"])   # FII is not debt, LINE3 too old
        self.assertEqual(v["total_amount"], 600e6)
        self.assertEqual(v["by_security"][0]["security"], "Debêntures")
        self.assertEqual(len(v["by_week"]), 2)
        allv = nim.br_view(rows, 365, "all", q="fii", today=date(2026, 12, 12))
        self.assertEqual([r["issuer"] for r in allv["rows"]], ["FII Z"])
        self.assertEqual(nim.week_of("2026-12-10"), "2026-12-07")

    def test_us_issuers(self):
        items = [{"company": "A", "cik": "1", "form": "424B2", "date": "2026-12-01"},
                 {"company": "A", "cik": "1", "form": "FWP", "date": "2026-12-03"},
                 {"company": "B", "cik": "2", "form": "424B5", "date": "2026-12-02"}]
        out = nim.us_issuers(items)
        self.assertEqual(out[0]["company"], "A")
        self.assertEqual(out[0]["filings"], 2)
        self.assertEqual(out[0]["last"], "2026-12-03")


class Route(unittest.TestCase):
    def test_fixture_routes(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            br = nim.h_nim({})
            self.assertEqual(br["market"], "BR")
            self.assertTrue(br["rows"])
            self.assertTrue(br["fixture"])
            us = nim.h_nim({"market": "US"})
            self.assertEqual(us["issuers"][0]["company"], "BANK A")
            for bad in ({"market": "XX"}, {"days": "abc"}, {"scope": "x"}):
                with self.assertRaises(ValueError):
                    nim.h_nim(bad)

    def test_sov_degrades(self):
        from personalbb_worker import auctions
        with mock.patch.object(auctions, "us_view", side_effect=LookupError("down")), \
                mock.patch.object(auctions, "br_view", return_value={"last": [{"title": "LTN"}], "last_date": "2026-12-10",
                                                                     "source": "BCB", "url": None, "ingested_at": None, "stale": False}):
            s = nim.h_nim({"market": "SOV"})
            self.assertIn("us", s["errors"])
            self.assertEqual(s["br_last_date"], "2026-12-10")


if __name__ == "__main__":
    unittest.main()
