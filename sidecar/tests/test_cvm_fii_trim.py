"""CVM FII quarterly informe + monthly balance lines (sources/cvm_fii_trim.py): parsing, versions, plausibility."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import io
import unittest
import zipfile
from unittest import mock

from personalbb_worker import config
from personalbb_worker.net import SourceError
from personalbb_worker.sources import cvm_fii_trim as T

# Trimmed from the real inf_trimestral_fii_2025.zip (HGLG11, 2025Q3 / Q4; columns as published, subset).
RES_HEADER = ("CNPJ_Fundo_Classe;Data_Referencia;Versao;Receita_Aluguel_Investimento_Contabil;"
              "Despesa_Manutencao_Investimento_Contabil;Ajuste_Justo_Investimento_Contabil;Ajuste_Justo_TVM_Contabil;"
              "Receita_Venda_Investimento_Contabil;Custo_Investimento_Contabil;Resultado_Trimestral_Liquido_Contabil;"
              "Resultado_Trimestral_Liquido_Financeiro;Rendimentos_Declarados")
REAL = {
    "geral_2025": ["Tipo_Fundo_Classe;CNPJ_Fundo_Classe;Data_Referencia;Versao;Data_Entrega;Nome_Fundo_Classe;"
                   "Codigo_ISIN;Quantidade_Cotas_Emitidas;Segmento_Atuacao",
                   "Fundo;11.728.688/0001-47;2025-09-30;1;2025-11-12;PÁTRIA LOG FII;BRHGLGCTF004;42404536;Multicategoria",
                   "Fundo;11.728.688/0001-47;2025-12-31;3;2026-02-20;PÁTRIA LOG FII;BRHGLGCTF004;42404536;Multicategoria"],
    "resultado_contabil_financeiro_2025": [
        RES_HEADER,
        "11.728.688/0001-47;2025-09-30;1;114255486.27;;0;;0;0;103338371.85;111161747.67;111498997.4965",
        "11.728.688/0001-47;2025-12-31;2;1;1;1;1;1;1;1;1;1",  # superseded version
        "11.728.688/0001-47;2025-12-31;3;139274492.31;;161738532.65;;0;0;301014364.83;126645285.25;235934004.984"],
    "imovel_2025": ["CNPJ_Fundo_Classe;Data_Referencia;Versao;Classe;Nome_Imovel;Area;Percentual_Vacancia;"
                    "Percentual_Inadimplencia;Percentual_Receitas_FII",
                    "11.728.688/0001-47;2025-12-31;3;Imóveis para renda acabados;HGLG Monte Mor;24696.38;0;0;0.0129",
                    "11.728.688/0001-47;2025-12-31;3;Imóveis para renda acabados;Itupeva G300;69743.6;0.5;0;0",
                    "11.728.688/0001-47;2025-12-31;3;Imóveis para renda em construção;Obra;10000;;;"],
    # same CNPJ in the sale file: must not be read as a building list
    "alienacao_imovel_2025": ["CNPJ_Fundo_Classe;Data_Referencia;Versao;Classe;Nome_Imovel;Area;Percentual_Vacancia;"
                              "Percentual_Inadimplencia;Percentual_Receitas_FII",
                              "11.728.688/0001-47;2025-12-31;3;Imóveis para renda acabados;Vendido;999999;1;1;1"],
    "ativo_2025": ["CNPJ_Fundo_Classe;Data_Referencia;Versao;Tipo;Emissor;Nome_Ativo;Valor",
                   "11.728.688/0001-47;2025-12-31;3;CRI/CRA;OPEA SEC;;899329.86",
                   "11.728.688/0001-47;2025-12-31;3;FII;KNCR11;;1000000",
                   "11.728.688/0001-47;2025-12-31;3;Outras Cotas de FI;Itaú Soberano;;309396.23"],
}


def _zip(files: dict, prefix: str = "inf_trimestral_fii_") -> io.BytesIO:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, lines in files.items():
            z.writestr(f"{prefix}{name}.csv", ("\n".join(lines) + "\n").encode("latin-1"))
    buf.seek(0)
    return buf


class Helpers(unittest.TestCase):
    def test_quarter_of_odd_reference_days(self):
        self.assertEqual(T.quarter_of("2025-06-29"), "2025Q2")
        self.assertEqual(T.quarter_of("2025-09-01"), "2025Q3")
        self.assertEqual(T.quarter_of("2025-12-13"), "2025Q4")
        self.assertIsNone(T.quarter_of(""))
        self.assertEqual(T.prev_quarter("2026Q1"), "2025Q4")
        self.assertEqual(T.quarter_end("2025Q2"), "2025-06-30")

    def test_frac(self):
        self.assertEqual(T._frac(0.12), 0.12)
        self.assertAlmostEqual(T._frac(12.5), 0.125)
        self.assertIsNone(T._frac(160000.0))
        self.assertIsNone(T._frac(-0.1))
        self.assertIsNone(T._frac(None))

    def test_property_summary_weights(self):
        rent = "imoveis para renda acabados"
        s = T.property_summary([(rent, 100.0, 0.0, 0.0, 0.6), (rent, 300.0, 0.2, 0.1, 0.4),
                                ("imoveis para venda acabados", 50.0, None, None, None)])
        self.assertAlmostEqual(s["vacancy"], 300 * 0.2 / 400)
        self.assertAlmostEqual(s["delinquency"], 0.1 * 0.4 / 1.0)
        self.assertEqual((s["n_properties"], s["n_rent"], s["area"], s["top_share"]), (3, 2, 400.0, 0.6))
        self.assertIsNone(s["quality"])

    def test_occupancy_filed_as_vacancy_is_blanked(self):
        rent = "imoveis para renda acabados"
        s = T.property_summary([(rent, 100.0, 0.97, 0.01, 0.5), (rent, 100.0, 0.95, 0.02, 0.4), (rent, 50.0, 0.0, 0.0, 0.1)])
        self.assertIsNone(s["vacancy"])
        self.assertEqual(s["quality"], ["vacancy_suspect"])
        self.assertIsNotNone(s["delinquency"])

    def test_paid_share_filed_as_delinquency_is_blanked(self):
        rent = "imoveis para renda acabados"
        s = T.property_summary([(rent, 100.0, 0.05, 0.96, 0.5), (rent, 100.0, 0.02, 0.90, 0.5)])
        self.assertIsNone(s["delinquency"])
        self.assertEqual(s["quality"], ["delinquency_suspect"])
        self.assertAlmostEqual(s["vacancy"], 0.035)

    def test_no_buildings(self):
        s = T.property_summary([])
        self.assertEqual(s["n_properties"], 0)
        self.assertIsNone(s["vacancy"])
        self.assertIsNone(s["area"])


class Quarterly(unittest.TestCase):
    def test_real_format_sample(self):
        funds = T.parse_quarterly(_zip(REAL))
        f = funds["11728688000147"]
        self.assertEqual(f["isin"], "BRHGLGCTF004")
        self.assertEqual(sorted(f["q"]), ["2025Q3", "2025Q4"])
        q4 = f["q"]["2025Q4"]
        self.assertEqual(q4["net_income"], 301014364.83)            # Versao 3, not the superseded 2
        self.assertEqual(q4["fv_property"], 161738532.65)
        self.assertEqual(q4["dist_std"], 235934004.984)              # semester-to-date as filed
        self.assertNotIn("fv_securities", q4)                        # blank -> absent (None)
        self.assertEqual(q4["shares"], 42404536.0)
        self.assertEqual(q4["delivered"], "2026-02-20")
        self.assertEqual((q4["n_properties"], q4["n_rent"]), (3, 2))   # the sale file is not a building list
        self.assertAlmostEqual(q4["area"], 24696.38 + 69743.6)
        self.assertAlmostEqual(q4["vacancy"], 69743.6 * 0.5 / (24696.38 + 69743.6))
        self.assertEqual((q4["n_financial"], q4["cri_n"], q4["fii_n"]), (3, 1, 1))
        self.assertAlmostEqual(q4["cri_value"], 899329.86)

    def test_missing_result_file_is_an_error(self):
        with self.assertRaises(SourceError):
            T.parse_quarterly(_zip({"geral_2025": REAL["geral_2025"]}))

    def test_fixture_zip_parses(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            r = T.quarterly_year(2026)
        demo = r["funds"]["90000000000101"]
        self.assertEqual(demo["isin"][:6], "BRDEMO")
        self.assertTrue(demo["q"])
        q = next(iter(demo["q"].values()))
        self.assertIn("rent", q)
        self.assertNotEqual(q["net_income"], 1.0)  # Versao 0 rows are ignored

    def test_merge_two_years_and_errors(self):
        def year(y, force=False):
            if y == 2025:
                raise SourceError(T.SOURCE, "404")
            return {"funds": {"1": {"isin": "X", "name": "n", "segment": None, "q": {"2026Q1": {"net_income": 1.0}}}},
                    "ingested_at": "t", "stale": False, "file": f"f{y}", "source": T.SOURCE}
        from datetime import date
        with mock.patch.object(T, "quarterly_year", side_effect=year):
            r = T.quarterly(today=date(2026, 5, 1))
        self.assertEqual(list(r["funds"]["1"]["q"]), ["2026Q1"])
        self.assertEqual(len(r["errors"]), 1)
        with mock.patch.object(T, "quarterly_year", side_effect=SourceError(T.SOURCE, "down")):
            with self.assertRaises(SourceError):
                T.quarterly(today=date(2026, 5, 1))


class Monthly(unittest.TestCase):
    def test_newest_month_and_version(self):
        z = _zip({
            "complemento_2026": ["CNPJ_Fundo_Classe;Data_Referencia;Versao;Valor_Ativo;Patrimonio_Liquido;Cotas_Emitidas",
                                 "11.728.688/0001-47;2026-09-01;1;9000;7000;46",
                                 "11.728.688/0001-47;2026-10-01;1;9100;7100;46",
                                 "11.728.688/0001-47;2026-10-01;2;9255;7656;46.4"],
            "ativo_passivo_2026": ["CNPJ_Fundo_Classe;Data_Referencia;Versao;Disponibilidades;Fundos_Renda_Fixa;CRI;CRI_CRA;"
                                   "Obrigacoes_Aquisicao_Imoveis;Obrigacoes_Securitizacao_Recebiveis;Total_Passivo",
                                   "11.728.688/0001-47;2026-10-01;2;400;326;9;1;10;1157;1598"],
            "geral_2026": ["CNPJ_Fundo_Classe;Data_Referencia;Versao;Codigo_ISIN;Nome_Fundo_Classe;Data_Entrega",
                           "11.728.688/0001-47;2026-10-01;2;BRHGLGCTF004;PÁTRIA LOG;2026-11-13"]}, "inf_mensal_fii_")
        m = T.parse_monthly(z)["11728688000147"]
        self.assertEqual(m["ref"], "2026-10")
        self.assertEqual((m["assets"], m["equity"], m["shares"]), (9255.0, 7656.0, 46.4))
        self.assertEqual(m["cri"], 10.0)                        # CRI + CRI_CRA
        self.assertEqual((m["property_obligations"], m["securitization"]), (10.0, 1157.0))
        self.assertIsNone(m["lci"])                             # column absent / blank -> None
        self.assertTrue(m["balance_filed"])
        self.assertEqual(m["isin"], "BRHGLGCTF004")
        self.assertEqual(m["delivered"], "2026-11-13")

    def test_balance_of_an_older_month_is_not_mixed_in(self):
        z = _zip({
            "complemento_2026": ["CNPJ_Fundo_Classe;Data_Referencia;Versao;Valor_Ativo;Patrimonio_Liquido;Cotas_Emitidas",
                                 "00.000.000/0001-91;2026-10-01;1;100;90;10"],
            "ativo_passivo_2026": ["CNPJ_Fundo_Classe;Data_Referencia;Versao;Disponibilidades;Total_Passivo",
                                   "00.000.000/0001-91;2026-09-01;1;5;10"]}, "inf_mensal_fii_")
        m = T.parse_monthly(z)["00000000000191"]
        self.assertEqual(m["ref"], "2026-10")
        self.assertIsNone(m["cash"])
        self.assertFalse(m["balance_filed"])

    def test_fixture_monthly(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            r = T.monthly()
        self.assertEqual(len(r["funds"]), len(T._FX))
        demo = r["funds"]["90000000000101"]
        self.assertTrue(demo["balance_filed"])
        self.assertGreater(demo["securitization"], 0)


if __name__ == "__main__":
    unittest.main()
