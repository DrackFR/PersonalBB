"""Tests for DG-1 Brazilian regulator sector KPIs (SKPI):
  - Parsers on tiny crafted fixtures matching exact verified live formats (SUSEP, ANAC, ANS, ANATEL, ANP E&P, CONAB)
  - ziprange ZIP / ZIP64 Central Directory parser
  - Explicit ticker -> entity mapping table & aliases
  - Routes (/api/skpi, /api/skpi/<ticker>, /api/skpi/series/<id>) & globalseries SKPI: hook
  - ai_exposure & sources_inventory registration
"""

from _isolation import TMP as _TMP  # noqa: F401  (must stay the first import: pins temp state/data dirs)

import io
import unittest
import zipfile
from unittest import mock

from personalbb_worker import ai, ai_exposure, app, config, globalseries, sectorkpi, ziprange
from personalbb_worker.sources import anac, anatel, anp_prod, ans, conab, skpi, susep

# ------------------------------------------------------------------ tiny real-format fixtures

SUSEP_RAMOS_CSV = (
    "coramo;noramo\n"
    "0993      ;0993 - Vida\n"
    "0531      ;0531 - Automóvel - Casco\n"
).encode("latin-1")

SUSEP_SEGUROS_CSV = (
    "damesano;coenti;cogrupo;coramo;premio_direto;premio_de_seguros;premio_retido;premio_ganho;"
    "sinistro_direto;sinistro_retido;desp_com;premio_emitido2;premio_emitido_cap;despesa_resseguros;sinistro_ocorrido\n"
    "202501;06785;01233;0993;100000000,00;100000000,00;95000000,00;90000000,00;25000000,00;25000000,00;10000000,00;0;0;0;27000000,00\n"
    "202501;05886;00051;0531;200000000,00;200000000,00;190000000,00;180000000,00;90000000,00;90000000,00;20000000,00;0;0;0;99000000,00\n"
    "202501;31623;01225;0993;0;0;50000000,00;45000000,00;0;27000000,00;5000000,00;0;0;0;27000000,00\n"
    "202601;06785;01233;0993;115000000,00;115000000,00;110000000,00;100000000,00;28000000,00;28000000,00;11000000,00;0;0;0;30000000,00\n"
    "202601;05886;00051;0531;210000000,00;210000000,00;200000000,00;200000000,00;100000000,00;100000000,00;21000000,00;0;0;0;104000000,00\n"
).encode("latin-1")

ANAC_CSV = (
    "\ufeffAtualizado em: 2026-11-26\n"
    '"EMPRESA_SIGLA";"EMPRESA_NOME";"EMPRESA_NACIONALIDADE";"ANO";"MES";"NATUREZA";"GRUPO_DE_VOO";"PASSAGEIROS_PAGOS";"ASK";"RPK";"DECOLAGENS"\n'
    '"AZU";"AZUL";"BRASILEIRA";"2025";"1";"DOMÉSTICA";"REGULAR";"100000";"1000000000";"800000000";"1200"\n'
    '"GLO";"GOL";"BRASILEIRA";"2025";"1";"DOMÉSTICA";"REGULAR";"120000";"1200000000";"1000000000";"1100"\n'
    '"TAM";"LATAM";"BRASILEIRA";"2025";"1";"DOMÉSTICA";"REGULAR";"150000";"1500000000";"1200000000";"1400"\n'
    '"AZU";"AZUL";"BRASILEIRA";"2026";"1";"DOMÉSTICA";"REGULAR";"110000";"1050000000";"882000000";"1250"\n'
    '"GLO";"GOL";"BRASILEIRA";"2026";"1";"DOMÉSTICA";"REGULAR";"125000";"1250000000";"1025000000";"1150"\n'
    '"TAM";"LATAM";"BRASILEIRA";"2026";"1";"DOMÉSTICA";"REGULAR";"160000";"1600000000";"1312000000";"1450"\n'
)

ANS_CSV = (
    '\ufeffCD_OPERADORA;GR_MODALIDADE;COBERTURA;VIGENCIA_PLANO;GR_CONTRATACAO;TIPO_FINANCIAMENTO;MES;ID_CMPT;NR_BENEF\n'
    '"368253";"Medicina de Grupo";"Médico-hospitalar";"P";"Coletivo empresarial";"Pre-estabelecido";"202501";"202609";5000000\n'
    '"359017";"Medicina de Grupo";"Médico-hospitalar";"P";"Coletivo empresarial";"Pre-estabelecido";"202501";"202609";3500000\n'
    '"368253";"Medicina de Grupo";"Exclusivamente odontológico";"P";"Coletivo empresarial";"Pre-estabelecido";"202501";"202609";6000000\n'
    '"005711";"Seguradora";"Médico-hospitalar";"P";"Coletivo empresarial";"Pre-estabelecido";"202501";"202609";3500000\n'
    '"368253";"Medicina de Grupo";"Médico-hospitalar";"P";"Coletivo empresarial";"Pre-estabelecido";"202601";"202609";5200000\n'
    '"359017";"Medicina de Grupo";"Médico-hospitalar";"P";"Coletivo empresarial";"Pre-estabelecido";"202601";"202609";3600000\n'
    '"005711";"Seguradora";"Médico-hospitalar";"P";"Coletivo empresarial";"Pre-estabelecido";"202601";"202609";3700000\n'
).encode("utf-8")

ANATEL_MOBILE_CSV = (
    "\ufeffCNPJ;Município;UF;Modalidade de Cobrança;Tecnologia;Tecnologia Geração;Empresa;Grupo Econômico;2025-01;2026-01\n"
    "02558157000162;São Paulo;SP;Pós-pago;NR;5G;VIVO;TELEFONICA;60000000;65000000\n"
    "02558157000162;São Paulo;SP;Pré-pago;LTE;4G;VIVO;TELEFONICA;40000000;38000000\n"
    "02421421000111;São Paulo;SP;Pós-pago;NR;5G;TIM;TELECOM ITALIA;30000000;32000000\n"
    "02421421000111;São Paulo;SP;Pré-pago;LTE;4G;TIM;TELECOM ITALIA;30000000;29000000\n"
    "40432544000147;São Paulo;SP;Pós-pago;LTE;4G;CLARO;TELECOM AMERICAS;90000000;93000000\n"
).encode("utf-8")

ANATEL_BB_CSV = (
    "\ufeffCNPJ;Município;UF;Empresa;Grupo Econômico;Meio de Acesso;2025-01;2026-01\n"
    "02558157000162;São Paulo;SP;VIVO;TELEFONICA;Fibra;7500000;8200000\n"
    "02558157000162;São Paulo;SP;VIVO;TELEFONICA;Cabo Metálico;500000;300000\n"
    "40432544000147;São Paulo;SP;CLARO;TELECOM AMERICAS;Cabo Coaxial;10000000;10500000\n"
).encode("utf-8")

ANP_CONC_CSV = (
    'CODIGO_CAMPO,CAMPO,BACIA,AMBIENTE,ESTADO,RODADA,SITUACAO,RAZAO_SOCIAL/CONCESSIONARIO,CNPJ,PARTICIPACAO (%),OPERADOR\n'
    '1,TUPI,Santos,Mar,Rio de Janeiro,BID0,Produção,PETRÓLEO BRASILEIRO S.A. - PETROBRAS,33000167000101,"65,00",S\n'
    '2,FRADE,Campos,Mar,Rio de Janeiro,BID0,Produção,PRIO FORTE S.A.,08926302000105,"100,00",S\n'
    '3,MIRANGA,Recôncavo,Terra,Bahia,BID0,Produção,PETRORECÔNCAVO S.A.,03342704000130,"100,00",S\n'
    '4,ATLANTA,Santos,Mar,Rio de Janeiro,BID0,Produção,ENAUTA PETRÓLEO E GÁS LTDA.,09589793000109,"80,00",S\n'
).encode("utf-8")

ANP_PROD_CSV = (
    '[Ano],[Mês/Ano],[Estado],[Bacia],[Campo],[Poço],[Ambiente],[Instalação],'
    '[Produção de Óleo (m³)],[Produção de Condensado (m³)],[Produção de Gás Associado (Mm³)],[Produção de Gás Não Associado (Mm³)]\n'
    '2025,01/2025,Rio de Janeiro,Santos,TUPI,P1,MAR,FPSO1,"1000000,00","0,00","200000,000","0,000"\n'
    '2025,01/2025,Rio de Janeiro,Campos,FRADE,P2,MAR,FPSO2,"310000,00","0,00","10000,000","0,000"\n'
    '2026,01/2026,Rio de Janeiro,Santos,TUPI,P1,MAR,FPSO1,"1100000,00","0,00","220000,000","0,000"\n'
    '2026,01/2026,Rio de Janeiro,Campos,FRADE,P2,MAR,FPSO2,"341000,00","0,00","11000,000","0,000"\n'
).encode("utf-8")

CONAB_TXT = (
    "ano_agricola;dsc_safra_previsao;uf;produto;id_produto;area_plantada_mil_ha;producao_mil_t;produtividade_mil_ha_mil_t\n"
    "2024/25             ;UNICA          ;MT;SOJA                                    ;4580;12000;45000;3750\n"
    "2024/25             ;UNICA          ;PR;SOJA                                    ;4580;6000;21000;3500\n"
    "2025/26             ;UNICA          ;MT;SOJA                                    ;4580;12500;48000;3840\n"
    "2025/26             ;UNICA          ;PR;SOJA                                    ;4580;6200;22000;3548\n"
    "2025/26             ;1ª SAFRA       ;MT;MILHO                                   ;4581;500;3000;6000\n"
    "2025/26             ;2ª SAFRA       ;MT;MILHO                                   ;4581;7000;42000;6000\n"
    "2025/26             ;UNICA          ;MT;ALGODAO EM PLUMA                        ;4586;1400;2520;1800\n"
).encode("utf-8")


class ParsersTest(unittest.TestCase):
    def test_susep_parser_premiums_loss_ratio_and_reinsurer(self):
        ramos = susep.parse_ramos(SUSEP_RAMOS_CSV)
        self.assertEqual(ramos["0993"], "Vida")
        out = susep.parse_seguros(SUSEP_SEGUROS_CSV, ramos=ramos, min_ym="202501")
        self.assertEqual(out["as_of"], "2026-01-01")
        bb = out["groups"]["BBSE3"]["points"]
        self.assertEqual(len(bb), 2)
        self.assertEqual(bb[0]["premiums_m"], 100.0)
        self.assertEqual(bb[0]["loss_ratio"], 30.0)  # 27 / 90 * 100
        self.assertAlmostEqual(bb[0]["market_share"], 33.33, places=2)  # 100 / 300
        self.assertEqual(bb[1]["premiums_m"], 115.0)
        self.assertEqual(out["groups"]["BBSE3"]["top_lines"][0]["name"], "Vida")
        # IRB Re uses premio_retido when premio_direto is 0 and market_share stays None
        irb = out["groups"]["IRBR3"]["points"]
        self.assertEqual(irb[0]["premiums_m"], 50.0)
        self.assertEqual(irb[0]["loss_ratio"], 60.0)
        self.assertIsNone(irb[0]["market_share"])
        # Reinsurance table (Ses_Cessoes_Recebidas.csv) overrides zero direct lines for IRB
        ces_csv = b"coenti;damesano;tipo_cessao;gracodigo;cessao;recuperacao;comissao;corretagem\n31623;202601;Resseguro;03;400000000;240000000;0;0\n"
        ces = susep.parse_cessoes(ces_csv, min_ym="202501")
        out2 = susep.parse_seguros(SUSEP_SEGUROS_CSV, ramos=ramos, min_ym="202501", cessoes=ces)
        irb2 = out2["groups"]["IRBR3"]["points"][-1]
        self.assertEqual(irb2["ym"], "202601")
        self.assertEqual(irb2["premiums_m"], 400.0)
        self.assertEqual(irb2["claims_m"], 240.0)
        self.assertEqual(irb2["loss_ratio"], 60.0)

    def test_anac_parser_rpk_ask_load_factor_and_share(self):
        out = anac.parse_csv(ANAC_CSV, min_year=2025)
        self.assertEqual(out["as_of"], "2026-01-01")
        self.assertEqual(out["updated"], "2026-11-26")
        azu = out["groups"]["AZUL4"]["points"]
        self.assertEqual(len(azu), 2)
        self.assertEqual(azu[0]["rpk_m"], 800.0)
        self.assertEqual(azu[0]["ask_m"], 1000.0)
        self.assertEqual(azu[0]["load_factor"], 80.0)
        self.assertEqual(azu[0]["passengers_k"], 100.0)
        self.assertEqual(azu[0]["departures"], 1200)
        self.assertAlmostEqual(azu[0]["dom_rpk_share"], 26.67, places=2)  # 800 / 3000
        self.assertEqual(azu[1]["load_factor"], 84.0)  # 882 / 1050

    def test_ans_parser_aggregates_group_entities(self):
        out = ans.parse_csv(ANS_CSV, min_ym="202501")
        self.assertEqual(out["as_of"], "2026-01-01")
        self.assertEqual(out["snapshot_cmpt"], "202609")
        hapv = out["groups"]["HAPV3"]["points"]
        # 5,000,000 + 3,500,000 = 8,500k medical; 6,000k dental
        self.assertEqual(hapv[0]["medical_k"], 8500.0)
        self.assertEqual(hapv[0]["dental_k"], 6000.0)
        self.assertAlmostEqual(hapv[0]["medical_share"], 70.83, places=2)  # 8500 / 12000
        self.assertEqual(hapv[1]["medical_k"], 8800.0)

    def test_anatel_parser_mobile_and_broadband_colunas(self):
        mob = anatel.parse_colunas_csv(ANATEL_MOBILE_CSV, "mobile")
        bb = anatel.parse_colunas_csv(ANATEL_BB_CSV, "broadband")
        out = anatel.merge_datasets([mob], [bb])
        self.assertEqual(out["as_of"], "2026-01-01")
        viv = out["groups"]["VIVT3"]["points"]
        self.assertEqual(viv[0]["mobile_k"], 100000.0)
        self.assertEqual(viv[0]["postpaid_share"], 60.0)
        self.assertEqual(viv[0]["g5_share"], 60.0)
        self.assertEqual(viv[0]["mobile_share"], 40.0)  # 100 / 250
        self.assertEqual(viv[0]["broadband_k"], 8000.0)
        self.assertEqual(viv[0]["fiber_share"], 93.75)  # 7.5 / 8.0
        # TIM has no broadband rows in this fixture -> broadband_k must be None, never 0
        tim = out["groups"]["TIMS3"]["points"]
        self.assertEqual(tim[0]["mobile_k"], 60000.0)
        self.assertIsNone(tim[0]["broadband_k"])

    def test_anp_prod_working_interest_and_daily_conversion(self):
        conc = anp_prod.parse_concessionarios(ANP_CONC_CSV)
        self.assertAlmostEqual(conc["TUPI"]["PETR4"], 0.65)
        self.assertAlmostEqual(conc["FRADE"]["PRIO3"], 1.0)
        part = anp_prod.parse_production_csv(ANP_PROD_CSV)
        out = anp_prod.aggregate(conc, [part])
        self.assertEqual(out["as_of"], "2026-01-01")
        prio = out["groups"]["PRIO3"]["points"]
        # FRADE 2025-01 (31 days): 310,000 m³ oil * 6.28981 / 31 / 1000 = 62.90 kbbl/d
        self.assertAlmostEqual(prio[0]["oil_kbd"], 62.90, places=2)
        # PETR4 TUPI 65% WI: 1,000,000 * 0.65 * 6.28981 / 31 / 1000 = 131.88 kbbl/d
        petr = out["groups"]["PETR4"]["points"]
        self.assertAlmostEqual(petr[0]["oil_kbd"], 131.88, places=2)
        # No MIRANGA production in fixture -> RECV3 has 0 points (not synthetic zeros)
        self.assertEqual(out["groups"]["RECV3"]["points"], [])

    def test_conab_parser_safras_and_weighted_yield(self):
        out = conab.parse_txt(CONAB_TXT, min_year=2020)
        self.assertEqual(out["latest_safra"], "2025/26")
        soja = out["crops"]["SOJA"]["points"]
        self.assertEqual(len(soja), 2)
        self.assertEqual(soja[0]["safra"], "2024/25")
        self.assertEqual(soja[0]["production_mt"], 66.0)
        self.assertEqual(soja[0]["area_mha"], 18.0)
        self.assertAlmostEqual(soja[0]["yield_kgha"], 3666.7, places=1)
        # Corn sums 1st + 2nd safra
        milho = out["crops"]["MILHO"]["points"]
        self.assertEqual(milho[0]["production_mt"], 45.0)

    def test_ziprange_central_directory_roundtrip(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("Ses_ramos.csv", SUSEP_RAMOS_CSV)
            zf.writestr("Ses_seguros.csv", SUSEP_SEGUROS_CSV)
        raw = buf.getvalue()
        entries = ziprange.parse_zip_cd(raw, 0, len(raw), lambda a, b: raw[a:b + 1])
        self.assertIn("Ses_ramos.csv", entries)
        self.assertIn("Ses_seguros.csv", entries)
        method, comp, uncomp, off = entries["Ses_ramos.csv"]
        self.assertEqual(method, 8)
        self.assertEqual(uncomp, len(SUSEP_RAMOS_CSV))


class RoutesMappingAndGuardsTest(unittest.TestCase):
    def test_entity_map_is_explicit_and_complete(self):
        tickers = {m["ticker"] for m in sectorkpi.ENTITY_MAP}
        for want in ("BBSE3", "PSSA3", "CXSE3", "IRBR3", "AZUL4", "GOLL4", "LATAM",
                     "HAPV3", "VIVT3", "TIMS3", "CLARO", "PETR4", "PRIO3", "RECV3", "BRAV3",
                     "SLCE3", "VALE3", "CMIN3"):
            self.assertIn(want, tickers, want)
        # Every mapping entry must list explicit entity codes/CNPJs
        for m in sectorkpi.ENTITY_MAP:
            self.assertTrue(m["entities"], m["ticker"])
            self.assertTrue(m["id_kind"], m["ticker"])

    def test_routes_in_fixtures_mode(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            cat = sectorkpi.h_catalogue({})
            self.assertGreaterEqual(len(cat["sources"]), 7)
            self.assertGreaterEqual(len(cat["series"]), 50)

            ov = sectorkpi.h_catalogue({"sector": "airlines"})
            self.assertEqual(ov["overview"]["status"], "live")
            self.assertEqual({r["ticker"] for r in ov["overview"]["rows"]}, {"AZUL4", "GOLL4", "LATAM"})

            azul = sectorkpi.h_ticker({}, "AZUL4")
            self.assertEqual(azul["status"], "ok")
            self.assertTrue(azul["cards"])
            self.assertIsNotNone(azul["cards"][0]["yoy"])
            self.assertTrue(azul["peers"]["rows"])

            # Alias resolution (PETR3 -> PETR4)
            petr = sectorkpi.h_ticker({}, "PETR3")
            self.assertEqual(petr["ticker"], "PETR4")
            self.assertEqual(petr["status"], "ok")

            # Multi-regulator ticker (PSSA3 has both SUSEP + ANS)
            pssa = sectorkpi.h_ticker({}, "PSSA3")
            self.assertEqual(pssa["status"], "ok")
            self.assertTrue(any(c["id"].startswith("SUSEP.") for c in pssa["cards"]))
            self.assertTrue(any(c["id"].startswith("ANS.") for c in pssa["cards"]))

            # Unavailable source (ANM CFEM -> VALE3) returns clean structured payload, never 500
            vale = sectorkpi.h_ticker({}, "VALE3")
            self.assertEqual(vale["status"], "unavailable")
            self.assertIn("TLS", vale["reason"])

            # Single series route + globalseries SKPI: hook
            s1 = sectorkpi.h_series({}, "ANAC.AZUL4.RPK")
            self.assertEqual(s1["id"], "ANAC.AZUL4.RPK")
            self.assertTrue(s1["obs"])
            self.assertTrue(globalseries.has("SKPI"))
            gs = globalseries.series("SKPI", "ANAC.AZUL4.RPK", 3)
            self.assertEqual(gs["id"], "SKPI:ANAC.AZUL4.RPK")
            self.assertTrue(gs["obs"])
            hits = skpi.search("AZUL4 RPK", 5)
            self.assertTrue(any(h["id"] == "SKPI:ANAC.AZUL4.RPK" for h in hits))

    def test_route_dispatch_order_and_ai_exposure(self):
        # /api/skpi/series/... must dispatch to h_series, NOT h_ticker
        hit = app._match("GET", app.ROUTES_GET, "/api/skpi/series/ANAC.AZUL4.RPK", with_pattern=True)
        self.assertIsNotNone(hit)
        self.assertEqual(hit[0], sectorkpi.h_series)
        hit_t = app._match("GET", app.ROUTES_GET, "/api/skpi/AZUL4", with_pattern=True)
        self.assertIsNotNone(hit_t)
        self.assertEqual(hit_t[0], sectorkpi.h_ticker)
        # All 3 routes are public in ai_exposure
        for path in ("/api/skpi", "/api/skpi/AZUL4", "/api/skpi/series/ANAC.AZUL4.RPK"):
            self.assertIsNone(ai.route_allowed(path, {}, False), path)
        self.assertEqual(ai_exposure.kv_class("skpi:anac:v1"), ai_exposure.PUBLIC)


if __name__ == "__main__":
    unittest.main()
