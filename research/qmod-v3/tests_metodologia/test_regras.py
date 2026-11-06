"""Regras de disponibilidade, trava e mecânica de eventos/saídas/execução (aprovação de metodologia, seção 14.10).

    cd /home/claude/v3/tests_metodologia && python3 -I -W ignore test_regras.py -v

Partes:
  A. bases: datas de disponibilidade gravadas (versão dos documentos, TTM, parecer, FCA/FRE, PIT do cadastro);
  B. acessores do PIT (vigência estrita, Tesouro, CDI, retrato do cadastro, janela da classe negociada);
  C. sinais da etapa 0 (V só com o passado, lista de estatais);
  D. trava da amostra reservada e linha de comando da etapa 0;
  E. motor da etapa 0 com dados SINTÉTICOS (eventos na data-ex, a receber/caixa, saídas, execução). Nenhum dado real
     entra no motor e nenhum retorno é calculado.
Testes marcados BUG documentam defeitos achados; falham de propósito até a correção.
"""
import datetime
import json
import os
import re
import sys
import unittest
from unittest import mock

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
from comum import V3, ro  # noqa: E402
import trava  # noqa: E402
from pit import PIT  # noqa: E402

P = None


def setUpModule():
    global P
    P = PIT()


# ====================================================================== A. bases
class A_Bases(unittest.TestCase):
    def test_documento_e_a_ultima_versao_com_numeros(self):
        con = ro("fundamentos.sqlite")
        r = con.execute("""SELECT COUNT(*),
            SUM(d.versao = (SELECT MAX(v.versao) FROM documento_versao v WHERE v.cd_cvm=d.cd_cvm AND v.doc=d.doc
                            AND v.dt_refer=d.dt_refer)),
            SUM(d.dt_receb >= (SELECT MAX(v.dt_receb) FROM documento_versao v WHERE v.cd_cvm=d.cd_cvm AND v.doc=d.doc
                               AND v.dt_refer=d.dt_refer AND v.versao=d.versao)),
            SUM(EXISTS (SELECT 1 FROM documento_versao v WHERE v.cd_cvm=d.cd_cvm AND v.doc=d.doc AND v.dt_refer=d.dt_refer
                        AND v.versao=d.versao AND v.numeros_no_arquivo=1) OR d.tem_numeros=0)
            FROM documento d""").fetchone()
        self.assertEqual(r[0], r[1])          # versão guardada = a última
        self.assertEqual(r[0], r[2])          # DT_RECEB >= o de qualquer entrega com esse número de versão
        self.assertEqual(r[0], r[3])          # os números são dessa versão (5 sem números: tem_numeros=0, ignorados)

    def test_itens_so_do_documento_guardado(self):
        con = ro("fundamentos.sqlite")
        n = con.execute("SELECT COUNT(*) FROM item i JOIN documento d ON d.id=i.doc_id WHERE i.cd_cvm<>d.cd_cvm OR "
                        "i.doc<>d.doc OR i.dt_refer<>d.dt_refer").fetchone()[0]
        self.assertEqual(n, 0)

    def test_ttm_disponivel_na_ultima_parte(self):
        con = ro("fundamentos.sqlite")
        docs = {(cd, doc, dr): (v, rc) for cd, doc, dr, v, rc in
                con.execute("SELECT cd_cvm, doc, dt_refer, versao, dt_receb FROM documento")}
        pat = re.compile(r"(\w+) (\d{4}-\d{2}-\d{2}) v(\d+) receb (\d{4}-\d{2}-\d{2})")
        n = 0
        for cd, dr, disp, partes in con.execute("SELECT cd_cvm, dt_refer, dt_disp, partes FROM ttm"):
            recs = []
            for x in json.loads(partes):
                m = pat.search(x)
                self.assertIsNotNone(m, x)
                k = docs[(cd, m.group(1), m.group(2))]
                self.assertEqual((k[0], k[1]), (int(m.group(3)), m.group(4)), (cd, dr, x))
                recs.append(m.group(4))
            self.assertEqual(max(recs), disp, (cd, dr))
            n += 1
        self.assertGreater(n, 700000)

    def test_parecer_e_acoes_nao_antes_da_sua_versao(self):
        con = ro("fundamentos.sqlite")
        for tab in ("parecer", "acoes"):
            bad = con.execute(f"""SELECT x.cd_cvm, x.doc, x.dt_refer FROM {tab} x WHERE NOT EXISTS (
                SELECT 1 FROM documento_versao v WHERE v.cd_cvm=x.cd_cvm AND v.doc=x.doc AND v.dt_refer=x.dt_refer
                AND v.versao=x.versao AND v.dt_receb<=x.dt_receb)""").fetchall()
            self.assertEqual(bad, [], tab)
            dif = con.execute(f"""SELECT COUNT(*) FROM {tab} x JOIN documento d ON d.cd_cvm=x.cd_cvm AND d.doc=x.doc
                AND d.dt_refer=x.dt_refer WHERE x.dt_receb<>d.dt_receb""").fetchone()[0]
            self.assertLessEqual(dif, 2, tab)   # 26824 (securitizadora) e 57886: fora do universo

    def test_fca_fre_disponibilidade(self):
        con = ro("cadastro.sqlite")
        for tab in ("fca_geral", "listagem"):
            self.assertEqual(con.execute(f"SELECT COUNT(*) FROM {tab} WHERE disponivel_em<>dt_receb").fetchone()[0], 0, tab)
        for tab in ("fre_capital_total", "fre_evento_acoes"):
            self.assertEqual(con.execute(f"SELECT COUNT(*) FROM {tab} WHERE primeira_obs=1 AND disponivel_em<>dt_receb")
                             .fetchone()[0], 0, tab)
            self.assertEqual(con.execute(f"SELECT COUNT(*) FROM {tab} WHERE disponivel_em>dt_receb").fetchone()[0], 0, tab)
        for tab in ("setor_pit", "sit_emissor_pit", "fca_geral_pit"):
            r = con.execute(f"""SELECT COUNT(*), SUM(id_doc_ini IS NULL), SUM(NOT EXISTS (SELECT 1 FROM fca_geral g
                WHERE g.id_doc=p.id_doc_ini AND g.disponivel_em=p.disp_ini)) FROM {tab} p""").fetchone()
            self.assertEqual(r[1:], (0, 0), tab)   # todo intervalo nasce de um FCA, nunca do retrato de 2026

    def test_ipe_disponivel_antes_da_entrega(self):
        """Observação (IPE não entra em nenhuma decisão da etapa 0): reapresentações herdam a data da 1ª entrega."""
        n = ro("cadastro.sqlite").execute("SELECT COUNT(*) FROM ipe WHERE disponivel_em < dt_entrega").fetchone()[0]
        self.assertLessEqual(n, 39)
        import subprocess
        uso = subprocess.run(["grep", "-n", "ipe", os.path.join(V3, "pipeline", "pit.py"),
                              os.path.join(V3, "etapa0", "sinais.py"), os.path.join(V3, "etapa0", "motor.py")],
                             capture_output=True, text=True).stdout
        self.assertNotIn("v_ipe", uso)
        self.assertNotIn("FROM ipe", uso)


# ====================================================================== B. acessores
class B_Acessores(unittest.TestCase):
    def test_vigencia_estrita_cadastro(self):
        """Mudanças de setor e de controle: o FCA recebido em d só vale a partir de d+1."""
        n = 0
        for cd, ints in P.setor_int.items():
            for a, b in zip(ints, ints[1:]):
                d = b["disp_ini"]
                if d < "2018-06-01":
                    continue
                self.assertEqual(P.setor(cd, d)["desde"], a["disp_ini"])
                nxt = (datetime.date.fromisoformat(d) + datetime.timedelta(days=1)).isoformat()
                self.assertEqual(P.setor(cd, nxt)["desde"], d)
                n += 1
        self.assertGreater(n, 20)
        for cd, ints in P.fca_int.items():
            for r in ints:
                if r["disp_ini"] >= "2018-06-01":
                    self.assertNotEqual((P.controle(cd, r["disp_ini"]) or {}).get("desde"), r["disp_ini"])

    def test_tesouro_sem_cotacao_em_t(self):
        x = P.taxas("2019-06-29")                      # sábado
        self.assertEqual(x["pre"]["data_cotacao"], "2019-06-28")
        self.assertTrue(x["pre"]["defasada"])
        y = P.taxas("2019-06-28")
        self.assertFalse(y["pre"]["defasada"])
        for dd in ("2019-06-28", "2021-12-30", "2024-05-15"):
            z = P.taxas(dd)
            self.assertLessEqual(z["pre"]["data_cotacao"], dd)
            self.assertLessEqual(z["real"]["data_cotacao"], dd)

    def test_cdi_dias_uteis_bancarios(self):
        """CDI de [d0, d1): inclui o feriado só da B3 (25/01/2019, aniversário de São Paulo), exclui d1."""
        ds = [d for d, _ in P.cdi_taxas("2019-01-24", "2019-01-28")]
        self.assertEqual(ds, ["2019-01-24", "2019-01-25"])
        self.assertNotIn("2019-01-25", P.sidx)

    def test_retrato_do_cadastro_so_em_fundacao_e_cancelamento(self):
        src = open(os.path.join(V3, "pipeline", "pit.py")).read()
        usos = [m.start() for m in re.finditer(r"self\.empresa\b", src)]
        self.assertEqual(len(usos), 3)                 # carga, fundacao (fallback), cancelamento (DT_CANCEL < t)
        for R in [d for d in P.fins_de_mes("2018-06-01", "2026-10-30") if d[5:7] == "06"]:
            U = P.universo(R)
            ret = [cd for cd, m in U.items() if isinstance(cd, int) and m.incluida
                   and (P.fundacao(cd, R) or {}).get("fonte") == "cadastro_retrato"]
            self.assertEqual(ret, [], R)               # o fallback do retrato nunca decide uma revisão

    def test_classe_negociada_janela_inclui_t(self):
        """A janela de 63 pregões da classe negociada (universo e v2.1) termina em t, inclusive."""
        w = P._janela("2021-06-30", 63)
        self.assertEqual(P.sess[w[1]], "2021-06-30")
        self.assertEqual(w[1] - w[0] + 1, 63)

    def test_BUG_proventos_pagos_mostra_evento_antes_da_data_ex(self):
        """BUG (pit.py, proventos_pagos): filtra só pela data de pagamento; um provento com pagamento <= t e data-ex > t
        (195 casos na base, ex.: PCAR3 JCP com data-ex 2018-10-23 e pagamento 2018-05-25) aparece em t. O acessor não é
        usado pelos sinais nem pelo motor."""
        t = "2018-06-29"
        vaz = [e for e in P.proventos_pagos("2018-01-01", t) if e["ex"] > t]
        self.assertEqual(vaz, [], [(e["ticker"], e["ex"], e["pay"]) for e in vaz[:5]])


# ====================================================================== C. sinais
class C_Sinais(unittest.TestCase):
    def test_v_so_usa_o_passado(self):
        from sinais import SinaisV21
        import random
        rnd = random.Random(5)
        datas = ["2020-%02d-28" % m for m in range(1, 13)] + ["2021-%02d-28" % m for m in range(1, 13)] + \
                ["2022-%02d-28" % m for m in range(1, 13)]
        rows = []
        for d in datas:
            for cd in range(30):
                rows.append(dict(date=d, cd=cd, fin=cd % 3 == 0, sector="S%d" % (cd % 4), ey=rnd.random(),
                                 ebit_ev=rnd.random(), fcfy=rnd.random() if cd % 5 else None, by=rnd.random(),
                                 dy=rnd.random()))
        corte = "2021-12-28"
        base = SinaisV21.v_scores([r for r in rows if r["date"] <= corte])
        fut = [dict(r, ey=r["ey"] * 100 - 50, by=-r["by"], sector="X") for r in rows if r["date"] > corte]
        com = SinaisV21.v_scores([r for r in rows if r["date"] <= corte] + fut)
        self.assertEqual({k: v for k, v in com.items() if k[0] <= corte}, base)

    def test_lista_estatal_v21(self):
        from sinais import STATE_V21, SinaisV21
        self.assertEqual(STATE_V21.get(2577), "2018-10-19")     # CESP pelo código da companhia de 2018
        self.assertNotIn(26620, STATE_V21)
        self.assertIn(11258, STATE_V21)                          # Telebrás
        so = SinaisV21(P, "manual")
        for cd, ate in STATE_V21.items():
            if ate:
                antes = (datetime.date.fromisoformat(ate) - datetime.timedelta(days=1)).isoformat()
                self.assertTrue(so.estatal(cd, antes), cd)
                self.assertFalse(so.estatal(cd, ate), cd)
        un = SinaisV21(P, "uniao")
        for cd in STATE_V21:
            c = P.controle(cd, "2020-06-30")
            if c and c["estatal"]:
                self.assertTrue(un.estatal(cd, "2020-06-30"))


# ====================================================================== D. trava
class D_Trava(unittest.TestCase):
    def test_desempenho_na_amostra_reservada_levanta(self):
        for a, b in (("2012-07-01", "2012-07-31"), ("2018-05-31", "2018-06-29"), ("2010-01-04", "2026-10-30"),
                     ("2012-06-29", "2012-07-02"), ("2016-03-01", "2016-03-31")):
            with self.assertRaises(trava.AmostraReservada):
                P.cdi_fator(a, b)
            with self.assertRaises(trava.AmostraReservada):
                P.serie_ibov(a, b)
        P.cdi_fator("2018-06-01", "2018-06-05")             # desenvolvimento: não levanta (só o fator, sem uso)
        P.cdi_fator("2011-01-03", "2012-06-29")

    def test_hash_qualquer_nao_libera(self):
        """Correção do item 7 (rc6): a trava só aceita um hash de 64 hexadecimais registrado na seção 'Pré-registro 2'
        (antes aceitava qualquer texto não vazio)."""
        for h in ("x", "ab" * 32):
            with self.assertRaises(trava.AmostraReservada):
                trava.checa_janela(datetime.date(2013, 1, 1), datetime.date(2014, 1, 1), h)

    def test_motor_run_levanta_na_amostra_reservada(self):
        from motor import Motor, ParamsV21
        f = FonteSint(["2018-05-30", "2018-05-31", "2018-06-01"], {})
        m = Motor(f, SinaisSint(), ParamsV21(inicio="2018-05-30", fim="2018-06-01"))
        with self.assertRaises(trava.AmostraReservada):
            m.run()
        self.assertEqual(m.log, [])

    def test_rodar_sem_liberacao_recusa(self):
        import rodar
        chamado = []

        class Nada:
            def __init__(self, *a, **k):
                chamado.append(a)

        with mock.patch.object(rodar, "PIT", Nada), mock.patch.object(rodar, "SinaisV21", Nada), \
                mock.patch.object(rodar, "Motor", side_effect=AssertionError("simulou")), \
                mock.patch.object(sys, "argv", ["rodar.py", "simular"]):
            with self.assertRaises(SystemExit) as cm:
                rodar.main()
        self.assertIn("--liberado-rc6", str(cm.exception.code))


# ====================================================================== E. motor sintético
DIAS = ["2024-03-%02d" % d for d in (1, 4, 5, 6, 7, 8, 11, 12, 13, 14, 15, 18, 19, 20, 21, 22, 25, 26, 27, 28)] + \
       ["2024-04-%02d" % d for d in (1, 2, 3, 4, 5, 8, 9, 10, 11, 12, 15, 16, 17, 18, 19)]


class FonteSint:
    """Fonte sintética: precos = {isin: {dia: (preço, codbdi)}}; empresa = isin[:4]."""

    def __init__(self, dias, precos, eventos=(), saidas=(), cdi=0.0, cdi_dias=None):
        self.d, self.px, self.ev, self.sa, self.r = dias, precos, list(eventos), list(saidas), cdi
        self.cdi_dias = cdi_dias or dias

    def sessoes(self, a, b):
        return [x for x in self.d if a <= x <= b]

    def fins_de_mes(self, a, b):
        return sorted({max(x for x in self.d if x[:7] == m) for m in {x[:7] for x in self.d}} & set(self.sessoes(a, b)))

    def preco(self, isin, d):
        ds = [x for x in self.px.get(isin, {}) if x <= d]
        return (self.px[isin][max(ds)][0], max(ds)) if ds else (None, None)

    def negocio(self, isin, d, compra=False):
        x = self.px.get(isin, {}).get(d)
        return None if x is None or (compra and x[1] != "02") else x[0]

    def cdi_taxas(self, a, b):
        return [(x, self.r) for x in self.cdi_dias if a <= x < b]

    def eventos(self):
        return self.ev

    def saidas(self):
        return self.sa

    def empresa(self, isin):
        return isin[:4]


class SinaisSint:
    def review(self, ano):
        return {}

    def V(self, d, cd):
        return None

    def setor(self, cd, d):
        return "S"


def motor(fonte, **kw):
    from motor import Motor, ParamsV21
    prm = ParamsV21(inicio=fonte.d[0], fim=fonte.d[-1], aporte=0.0, **kw)
    return Motor(fonte, SinaisSint(), prm)


def dia_a_dia(m, ate, ao_fim=None):
    """Percorre os pregões como Motor.run, sem a trava e sem fim de mês (sem aportes nem sinais)."""
    ant = None
    for idx, d in enumerate(m.dias):
        if d > ate:
            break
        for isin in set(m.pos) | {o.isin for o in m.ordens}:
            p = m.f.negocio(isin, d)
            if p:
                m.ult[isin] = p
            elif isin not in m.ult:
                m.ult[isin] = m.f.preco(isin, d)[0]
        m._eventos(idx, d)
        m._pagamentos(d)
        if ant is not None:
            for _, r in m.f.cdi_taxas(ant, d):
                m.K *= 1.0 + r
        m._executa(idx, d)
        m._saidas(d)
        if ao_fim:
            ao_fim(idx, d)
        ant = d
    return m


def serie(isin, preco, dias=DIAS, cod="02"):
    return {isin: {d: (preco, cod) for d in dias}}


class E_MotorSintetico(unittest.TestCase):
    def test_desdobramento_so_na_data_ex(self):
        ex = "2024-03-12"
        px = {"AAAA3": {d: ((10.0 if d < ex else 5.0), "02") for d in DIAS}}
        f = FonteSint(DIAS, px, eventos=[{"kind": "split", "isin": "AAAA3", "ex": ex, "factor": 2.0, "status": "comprovado"}])
        m = motor(f)
        m.pos["AAAA3"] = 100.0
        dia_a_dia(m, "2024-03-11")
        self.assertEqual(m.pos["AAAA3"], 100.0)
        m2 = motor(f)
        m2.pos["AAAA3"] = 100.0
        dia_a_dia(m2, ex)
        self.assertEqual(m2.pos["AAAA3"], 200.0)

    def test_dividendo_a_receber_na_ex_caixa_no_pagamento(self):
        ex, pay = "2024-03-12", "2024-03-20"
        f = FonteSint(DIAS, serie("BBBB3", 10.0),
                      eventos=[{"kind": "div", "isin": "BBBB3", "ex": ex, "pay": pay, "amount": 1.0, "status": "comprovado"}])
        m = motor(f)
        m.pos["BBBB3"] = 100.0
        dia_a_dia(m, "2024-03-11")
        self.assertEqual((m.drec, m.K), ([], 0.0))
        m = motor(f)
        m.pos["BBBB3"] = 100.0
        dia_a_dia(m, "2024-03-19")
        self.assertEqual(sum(x[2] for x in m.drec), 100.0)
        self.assertEqual(m.K, 0.0)
        m = motor(f)
        m.pos["BBBB3"] = 100.0
        dia_a_dia(m, pay)
        self.assertEqual((m.drec, m.K), ([], 100.0))

    def test_quem_compra_na_data_ex_nao_recebe(self):
        from motor import Ordem
        ex = "2024-03-12"
        f = FonteSint(DIAS, serie("CCCC3", 10.0),
                      eventos=[{"kind": "jcp", "isin": "CCCC3", "ex": ex, "pay": "2024-03-28", "amount": 1.0,
                                "status": "comprovado"}])
        m = motor(f, execucao="secao31")
        m.K = 1000.0
        i = m.dias.index("2024-03-11")
        m.ordens.append(Ordem("CCCC", "CCCC3", "compra", valor=1000.0, criada=i))   # 3.1: executa na data-ex
        dia_a_dia(m, ex)
        self.assertGreater(m.pos["CCCC3"], 0)
        self.assertEqual(m.drec, [])

    def test_pagamento_antes_da_ex_vira_caixa_na_ex(self):
        ex = "2024-03-12"
        f = FonteSint(DIAS, serie("DDDD3", 10.0),
                      eventos=[{"kind": "div", "isin": "DDDD3", "ex": ex, "pay": "2024-03-05", "amount": 1.0,
                                "status": "comprovado"}])
        m = motor(f)
        m.pos["DDDD3"] = 10.0
        dia_a_dia(m, "2024-03-11")
        self.assertEqual(m.K, 0.0)
        m = motor(f)
        m.pos["DDDD3"] = 10.0
        dia_a_dia(m, ex)
        self.assertEqual(m.K, 10.0)

    def test_estimado_nos_cenarios(self):
        ex = "2024-03-12"
        evs = [{"kind": "div", "isin": "EEEE3", "ex": ex, "pay": ex, "amount": 1.0, "status": "estimado"}]
        for cen, esp in (("base", 100.0), ("50", 50.0), ("zero", 0.0)):
            m = motor(FonteSint(DIAS, serie("EEEE3", 10.0), eventos=evs), cenario_estimados=cen)
            m.pos["EEEE3"] = 100.0
            dia_a_dia(m, ex)
            self.assertEqual(m.K, esp, cen)

    def test_saida_carregada_ate_a_data_e_lancada_nela(self):
        """Último negócio em 2024-03-08; cancelamento (sem documento, falência) em 2024-04-02."""
        neg = [d for d in DIAS if d <= "2024-03-08"]
        f = FonteSint(DIAS, serie("FFFF3", 4.0, neg),
                      saidas=[{"isin": "FFFF3", "data": "2024-04-02", "categoria": "falencia", "valor_documentado": None}])
        m = motor(f)
        m.pos["FFFF3"] = 100.0
        dia_a_dia(m, "2024-04-01")
        self.assertEqual(m.pos["FFFF3"], 100.0)
        self.assertEqual(m.ult["FFFF3"], 4.0)
        self.assertNotIn("FFFF3", m.saiu)
        self.assertNotIn("FFFF", m.dead)
        m = motor(f)
        m.pos["FFFF3"] = 100.0
        dia_a_dia(m, "2024-04-02")
        self.assertEqual((m.pos["FFFF3"], m.K), (0.0, 0.0))
        for cen, esp in (("otim", 100.0), ("pess", 0.0)):
            m = motor(f, cenario_saida=cen)
            m.pos["FFFF3"] = 100.0
            dia_a_dia(m, "2024-04-02")
            self.assertAlmostEqual(m.K, esp, msg=cen)

    def test_saida_documentada_e_venda_pendente_no_mesmo_dia(self):
        from motor import Ordem
        f = FonteSint(DIAS, serie("GGGG3", 10.0),
                      saidas=[{"isin": "GGGG3", "data": "2024-03-20", "categoria": "voluntario", "valor_documentado": 12.0}])
        m = motor(f)
        m.pos["GGGG3"] = 100.0
        m.ordens.append(Ordem("GGGG", "GGGG3", "venda", qtd=40.0, criada=m.dias.index("2024-03-19")))
        dia_a_dia(m, "2024-03-20")
        self.assertAlmostEqual(m.K, 40 * 10.0 * 0.999 + 60 * 12.0)

    def test_execucao_v21_no_fechamento_de_t(self):
        from motor import Ordem
        t = "2024-03-28"
        px = {"HHHH3": {d: (10.0 + DIAS.index(d), "02") for d in DIAS}}
        m = motor(FonteSint(DIAS, px), execucao="fechamento_t")
        m.K = 1000.0
        i = m.dias.index(t)
        m.ordens.append(Ordem("HHHH", "HHHH3", "compra", valor=1000.0, criada=i))
        m._executa(i, t)
        self.assertEqual(m.fills[0][0], t)
        self.assertAlmostEqual(m.pos["HHHH3"], 1000.0 * 0.999 / px["HHHH3"][t][0])   # frações, 0,1%

    def test_execucao_secao31_primeiro_pregao_com_negocio_no_lote_padrao(self):
        from motor import Ordem
        t = "2024-03-28"
        dep = DIAS[DIAS.index(t) + 1:]
        px = {"IIII3": {t: (10.0, "02")}}
        px["IIII3"].update({dep[0]: (11.0, "08"), dep[1]: (12.0, "02")})
        m = motor(FonteSint(DIAS, px), execucao="secao31")
        m.K = 1000.0
        i = m.dias.index(t)
        m.ordens.append(Ordem("IIII", "IIII3", "compra", valor=1000.0, criada=i))
        for k, d in enumerate([t] + dep[:3]):
            m._executa(i + k, d)
        self.assertEqual([x[0] for x in m.fills], [dep[1]])
        self.assertEqual(m.fills[0][5], 12.0)

    def test_compra_cancelada_depois_de_10_pregoes(self):
        from motor import Ordem
        t = "2024-03-28"
        m = motor(FonteSint(DIAS, {"JJJJ3": {t: (10.0, "02")}}), execucao="secao31")
        m.K = 1000.0
        i = m.dias.index(t)
        m.ordens.append(Ordem("JJJJ", "JJJJ3", "compra", valor=1000.0, criada=i))
        for k in range(1, 11):
            m._executa(i + k, m.dias[i + k])
        self.assertEqual(m.ordens, [])
        self.assertEqual(m.K, 1000.0)
        self.assertEqual(m.flags["canceladas"][-1][3], "sem_negocio")

    def test_evento_sem_razao_bloqueia_compras(self):
        from motor import Ordem
        ex = "2024-03-12"
        f = FonteSint(DIAS, serie("KKKK3", 10.0), eventos=[{"kind": "split_unknown", "isin": "KKKK3", "ex": ex,
                                                              "status": "nao_reconciliado"}])
        m = motor(f)
        m.K = 500.0
        m.ordens.append(Ordem("KKKK", "KKKK3", "compra", valor=500.0, criada=m.dias.index("2024-03-11")))
        dia_a_dia(m, "2024-03-11")
        self.assertNotIn("KKKK", m.no_buy)
        m = motor(f)
        m.K = 500.0
        m.ordens.append(Ordem("KKKK", "KKKK3", "compra", valor=500.0, criada=m.dias.index("2024-03-12")))
        dia_a_dia(m, ex)
        self.assertIn("KKKK", m.no_buy)
        self.assertEqual(m.ordens, [])

    def test_BUG_provento_pago_no_dia_rende_cdi_do_dia_anterior(self):
        """BUG (etapa0/motor.py, Motor.run linhas 153–157): _pagamentos(d) credita K antes de render o CDI de [ant, d);
        o provento pago em d rende o CDI do pregão anterior, quando ainda era D_rec (seção 9.1: D_rec não rende)."""
        ex, pay = "2024-03-12", "2024-03-20"
        f = FonteSint(DIAS, serie("LLLL3", 10.0), cdi=0.01,
                      eventos=[{"kind": "div", "isin": "LLLL3", "ex": ex, "pay": pay, "amount": 1.0, "status": "comprovado"}])
        m = motor(f)
        m.pos["LLLL3"] = 100.0
        dia_a_dia(m, pay)
        self.assertAlmostEqual(m.K, 100.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
