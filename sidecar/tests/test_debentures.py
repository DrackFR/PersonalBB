"""DEB: SND characteristics export, ANBIMA daily file and B3 trade aggregation parsing; search (no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from unittest import mock

from personalbb_worker import debentures as deb

HEAD = ("Codigo do Ativo\tEmpresa        \tSerie\tEmissao\tIPO\tSituacao\tISIN\tRegistro CVM da Emissao\t"
        "Data de Registro CVM da Emissao\tRegistro CVM do Programa\tData de Registro CVM do Programa\tData de Emissao\t"
        " Data de Vencimento\tMotivo de Saida \tData de Saida / Novo Vencimento\t Data do Inicio da Rentabilidade\t"
        "Data do Inicio da Distribuicao\tData da Proxima Repactuacao\tAto Societario (1)\tData do Ato (1)\t"
        "Ato Societario (2)\tData do Ato (2)\tForma\tGarantia/Especie\tClasse\tQuantidade Emitida\tArtigo 14\tArtigo 24\t"
        "Quantidade em Mercado\tQuantidade em Tesouraria\tQuantidade Resgatada\tQuantidade  Cancelada\t"
        "Quantidade Convertida no SND\tQuantidade Convertida fora do SND\tQuantidade Permutada no SND\t"
        "Quantidade Permutada fora do SND\tUnidade Monetaria\tValor Nominal na Emissao\tUnidade Monetaria\t"
        "Valor Nominal Atual\tData Ult. VNA\tindice\tTipo\tCriterio de Calculo\tDia de Referencia para indice de Precos\t"
        "Criterio para indice\tCorrige a cada\tPercentual Multiplicador/Rentabilidade\tLimite da TJLP\t"
        "Tipo de Tratamento do Limite da TJLP\tJuros Criterio Antigo do SND\tPremios Criterio Antigo do SND\t"
        "Amortizacao - Taxa\tAmortizacao - Cada\tAmortizacao - Unidade\tAmortizacao - Carencia\tAmortizacao - Criterio\t"
        "Tipo de Amortizacao\tJuros Criterio Novo - Taxa\tJuros Criterio Novo - Prazo\tJuros Criterio Novo - Cada\t"
        "Juros Criterio Novo - Unidade\tJuros Criterio Novo - Carencia\tJuros Criterio Novo - Criterio\t"
        "Juros Criterio Novo - Tipo\tPremio Criterio Novo - Taxa\tPremio Criterio Novo - Prazo\tPremio Criterio Novo - Cada\t"
        "Premio Criterio Novo - Unidade\tPremio Criterio Novo - Carencia\tPremio Criterio Novo - Criterio\t"
        "Premio Criterio Novo - Tipo\tParticipacao - Taxa\tParticipacao - Cada\tParticipacao - Unidade\t"
        "Participacao - Carencia\tParticipacao - Descricao\tBanco Mandatario\tAgente Fiduciario\tInstituicao Depositaria\t"
        "Coordenador Lider\tCNPJ\tDeb. Incent. (Lei 12.431)\tEscritura Padronizada\tResgate Antecipado")
N = len(HEAD.split("\t"))


def row(**kv):
    cols = [h.strip() for h in HEAD.split("\t")]
    vals = [""] * N
    for k, v in kv.items():
        vals[cols.index(k)] = v
    return "\t".join(vals)


SND_TEXT = "\n".join([
    "PARA CONSULTAR CARACTERISTICAS E DOCUMENTOS DE DEBENTURES, ACESSE DATA.ANBIMA.COM.BR.", "",
    "Empresas com Registro no SND (*)- Gerado em 28/10/2026 13:34:32", "", HEAD,
    row(**{"Codigo do Ativo": "PETR17    ", "Empresa": "PETROLEO BRASILEIRO S/A - PETROBRAS", "Serie": "001",
           "Emissao": "007", "Situacao": "Registrado", "ISIN": "BRPETRDBS0B4", "Data de Emissao": "15/08/2019",
           "Data de Vencimento": "15/09/2099", "Quantidade Emitida": "1529339", "Quantidade em Mercado": "000001522030",
           "Valor Nominal na Emissao": "1000", "Valor Nominal Atual": "1477,13207", "indice": "IPCA",
           "Percentual Multiplicador/Rentabilidade": "-", "Juros Criterio Novo - Taxa": "3,6",
           "Juros Criterio Novo - Prazo": "252", "Juros Criterio Novo - Cada": "0006", "Juros Criterio Novo - Unidade": "MES",
           "CNPJ": "33000167000101", "Deb. Incent. (Lei 12.431)": "S", "Garantia/Especie": "Quirografária"}),
    row(**{"Codigo do Ativo": "PETR36    ", "Empresa": "PETROLEO BRASILEIRO S/A - PETROBRAS", "Situacao": "Registrado",
           "Data de Emissao": "15/01/2019", "Data de Vencimento": "15/01/2026", "Quantidade Emitida": "1007514",
           "Quantidade em Mercado": "000000000000", "Valor Nominal na Emissao": "1000", "Valor Nominal Atual": "500",
           "indice": "DI", "Percentual Multiplicador/Rentabilidade": "106.25", "CNPJ": "33000167000101"}),
    # a reused code: the old, excluded issue must not shadow the active one
    row(**{"Codigo do Ativo": "ZZDT11    ", "Empresa": "Z.A. DIGITAL", "Situacao": "Excluído", "Data de Emissao": "25/08/2020",
           "Data de Vencimento": "25/08/2025", "Quantidade Emitida": "150000", "Quantidade em Mercado": "000000000000",
           "indice": "DI", "Percentual Multiplicador/Rentabilidade": "100", "Juros Criterio Novo - Taxa": "4,4",
           "CNPJ": "35993098000100"}),
    row(**{"Codigo do Ativo": "ZZDT11    ", "Empresa": "Z.A. DIGITAL", "Situacao": "Registrado", "Data de Emissao": "28/03/2023",
           "Data de Vencimento": "28/03/2099", "Quantidade Emitida": "130000", "Quantidade em Mercado": "000000130000",
           "Valor Nominal na Emissao": "1000", "Valor Nominal Atual": "414,147342", "indice": "DI",
           "Percentual Multiplicador/Rentabilidade": "100", "Juros Criterio Novo - Taxa": "2,95", "CNPJ": "35993098000100"}),
])

ANBIMA_TEXT = "\n".join([
    "ANBIMA - Associação Brasileira das Entidades dos Mercados Financeiro e de Capitais", "",
    "Código@Nome@Repac./  Venc.@Índice/ Correção@Taxa de Compra@Taxa de Venda@Taxa Indicativa@Desvio Padrão@"
    "Intervalo Indicativo Minimo@Intervalo Indicativo Máximo@PU@% PU Par / % VNE@Duration@% Reune@Referência NTN-B",
    "PETR17@PETRÓLEO BRASILEIRO S/A - PETROBRAS@15/09/2029@IPCA + 3,6%@7,4175@7,0014@7,2213@0,356@6,8653@7,5773@"
    "1346,515383@91,0327@688,12@@15/05/2029",
    "CVRDA6@VALE S/A@01/01/2100@IGP-M@--@--@--@--@--@--@N/D@N/D@N/D@@",
    "AEGPA4@AEGEA SANEAMENTO E PARTICIPAÇÕES S/A (*)@25/10/2028@DI + 3,47%@4,1716@2,6888@3,2684@0,6183@2,6501@3,8868@"
    "1085,22665@100,1659@214,26@35@",
])


class ParseTest(unittest.TestCase):
    def test_numbers_and_labels(self):
        self.assertEqual(deb.br_num("1447,42505"), 1447.42505)
        self.assertEqual(deb.br_num("106.25"), 106.25)
        self.assertEqual(deb.br_num("000001522030"), 1522030)
        self.assertIsNone(deb.br_num("--"))
        self.assertEqual(deb.br_date("15/09/2029"), "2029-09-15")
        self.assertEqual(deb.indexer_label("DI", 106.25, None), "106,25% DI")
        self.assertEqual(deb.indexer_label("DI", 100, 1.6), "DI + 1,6%")
        self.assertEqual(deb.indexer_label("IPCA", None, 6.3874), "IPCA + 6,3874%")
        self.assertEqual(deb.indexer_label("PRÉ", None, 12.5), "12,5% a.a. (pré)")

    def test_parse_snd(self):
        rows = {r["code"]: r for r in deb.parse_snd(SND_TEXT)}
        self.assertEqual(set(rows), {"PETR17", "PETR36", "ZZDT11"})
        p = rows["PETR17"]
        self.assertEqual(p["indexer"], "IPCA + 3,6%")
        self.assertEqual(p["qty_market"], 1522030)
        self.assertAlmostEqual(p["outstanding"], 1522030 * 1477.13207)
        self.assertEqual(p["issue_size"], 1529339 * 1000)
        self.assertEqual(p["coupon_every"], "6 mes")
        self.assertTrue(p["incentivized"])
        self.assertTrue(p["active"])
        self.assertFalse(rows["PETR36"]["active"])         # matured, nothing outstanding
        self.assertEqual(rows["PETR36"]["indexer"], "106,25% DI")
        self.assertEqual(rows["ZZDT11"]["issue_date"], "2023-03-28")  # the active reuse wins
        self.assertEqual(rows["ZZDT11"]["indexer"], "DI + 2,95%")

    def test_parse_anbima(self):
        rows = {r["code"]: r for r in deb.parse_anbima(ANBIMA_TEXT, "2026-10-27")}
        self.assertEqual(set(rows), {"PETR17", "CVRDA6", "AEGPA4"})
        p = rows["PETR17"]
        self.assertEqual((p["bid"], p["ask"], p["rate"], p["pu"], p["pct_par"]), (7.4175, 7.0014, 7.2213, 1346.515383, 91.0327))
        self.assertEqual(p["ntnb_ref"], "2029-05-15")
        self.assertIsNone(rows["CVRDA6"]["rate"])
        self.assertEqual(rows["AEGPA4"]["name"], "AEGEA SANEAMENTO E PARTICIPAÇÕES S/A")
        self.assertEqual(rows["AEGPA4"]["pct_reune"], 35)

    def test_trades_by_day(self):
        r = lambda d, sd, q, mn, av, mx, cl, n, vol, cls: {  # noqa: E731 — B3 ConsolidatedRecords shape
            "RptDt": d, "TradeDate": d, "TckrSymb": "PETR17", "InstrumentCode": "DEB", "ISIN": "BRPETRDBS0B4",
            "Issuer": "PETROBRAS", "SettlementDt": sd, "Quantity": q, "Minimum": mn, "Average": av, "Maximum": mx,
            "Closing": cl, "ReferencePrice": 1349.67, "NumberOfTrades": n, "Volume": vol, "BusinessClass": cls, "Osc": "-0.35"}
        rows = [r("2026-10-01T00:00:00", "2026-10-02T00:00:00", 773, 1316.3, 1341.97, 1349.63, 1344.35, 6, 1037306.45, "INTRAGRUPO"),
                r("2026-10-01T00:00:00", "2026-10-02T00:00:00", 234, 1343.65, 1344.35, 1344.70, 1344.35, 4, 314577.43, "EXTRAGRUPO"),
                {**r("2026-10-01T00:00:00", "x", 1, 1, 1, 1, 1, 1, 1, "x"), "TckrSymb": "PETR27"}]
        out = deb.trades_by_day(rows, "PETR17")
        self.assertEqual(len(out), 1)
        x = out[0]
        self.assertEqual(x["qty"], 1007)
        self.assertEqual(x["trades"], 10)
        self.assertEqual((x["min"], x["max"]), (1316.3, 1349.63))
        self.assertAlmostEqual(x["avg"], (1037306.45 + 314577.43) / 1007)


class SearchTest(unittest.TestCase):
    def test_search_by_ticker_cnpj_and_name(self):
        rows = deb.parse_snd(SND_TEXT)
        anb = {r["code"]: r for r in deb.parse_anbima(ANBIMA_TEXT, "2026-10-27")}
        with mock.patch.object(deb.config, "BRAPI_TOKEN", None), \
             mock.patch.object(deb, "snd", return_value=(rows, {"fetched_at": "x"})), \
             mock.patch.object(deb, "anbima_latest", return_value=(anb, "2026-10-27", [])), \
             mock.patch.object(deb, "cnpj_for", return_value=("33000167000101", "PETROBRAS")):
            d = deb.search("PETR4")
            self.assertEqual(d["match"], "cnpj")
            self.assertEqual([r["code"] for r in d["rows"]], ["PETR17"])   # matured PETR36 hidden by default
            self.assertEqual(d["rows"][0]["anbima_rate"], 7.2213)
            self.assertEqual(len(deb.search("PETR4", active_only=False)["rows"]), 2)
            self.assertEqual(deb.search("petrobras")["match"], "name")
            self.assertEqual(deb.search("PETR36")["match"], "code")      # an exact code always shows
            self.assertEqual(deb.search("", index="DI")["count"], 1)
            d = deb.search("brpetrdbs0b4")                                 # an ISIN finds its series
            self.assertEqual((d["match"], [r["code"] for r in d["rows"]]), ("isin", ["PETR17"]))
            self.assertEqual(deb.search("BRXXXXDBS0B4")["count"], 0)


if __name__ == "__main__":
    unittest.main()
