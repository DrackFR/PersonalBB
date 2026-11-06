"""Armadilhas dirigidas de olhar à frente (aprovação de metodologia, seção 14.10).

    python3 -I -m unittest tests_metodologia/test_armadilhas.py -v      (a partir de /home/claude/v3)

Casos reais da base (só leitura) e cópias pequenas com uma alteração cada (macro ou cadastro). Não calcula retorno.

1. Documento recebido no próprio t não aparece em t (DFP, ITR, parecer, TTM, n_dfp), aparece no pregão seguinte.
2. ITR reapresentado depois: até o DT_RECEB da versão guardada, vale o documento anterior; ITR do ano anterior
   reapresentado depois do ITR corrente: TTM pela coluna comparativa, marcado.
3. Desdobramento com data-ex em t+1: N, MC e eventos em t não o contêm; na data-ex sim.
4. Saída com DT_CANCEL depois do último negócio: até o lançamento, posição carregada pelo último preço, nenhuma saída
   nem cancelamento visível; no lançamento, saída pelo cenário da seção 3.6.
5. IPCA divulgado no dia 14 x no dia 16 (cópia do macro com as duas datas) e regra do dia 15 (segunda-feira no fim de
   semana) em todas as linhas da base.
6. Unit cuja composição muda: a composição nova só vale no dia seguinte ao FCA; o preço implícito da unit usa a
   composição de t.
"""
import datetime
import os
import shutil
import sqlite3
import sys
import unittest

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
from comum import TMP, copia_bases, ro  # noqa: E402
from pit import PIT  # noqa: E402

P = None


def setUpModule():
    global P
    P = PIT()


class T1DocumentoRecebidoEmT(unittest.TestCase):
    def test_documentos_recebidos_num_pregao(self):
        """Todos os DFP/ITR de empresas do universo recebidos num pregão de 2018-06..2026-10 (amostra de 400)."""
        import random
        rnd = random.Random(1410)
        con = ro("fundamentos.sqlite")
        rows = con.execute("SELECT id, cd_cvm, doc, dt_refer, dt_receb FROM documento WHERE tem_numeros=1 AND "
                           "dt_receb BETWEEN '2018-07-01' AND '2026-10-29'").fetchall()
        rows = [r for r in rows if r[4] in P.sidx]
        amostra = rnd.sample(rows, 400)
        n_ttm = n_j2 = 0
        for did, cd, doc, dref, receb in amostra:
            prox = P.proxima_sessao(receb)
            ids_t = {r["id"] for r in P.documentos(cd, receb)}
            ids_p = {r["id"] for r in P.documentos(cd, prox)}
            self.assertNotIn(did, ids_t, (cd, doc, dref, receb))
            self.assertIn(did, ids_p, (cd, doc, dref, receb))
            if doc == "DFP":
                self.assertEqual(P.n_dfp(cd, prox) - P.n_dfp(cd, receb),
                                 0 if any(r["doc"] == "DFP" and r["dt_refer"] == dref for r in P.documentos(cd, receb))
                                 else 1)
            tt = P.ttm(cd, receb)
            if tt is not None:
                self.assertFalse(tt["_dt_refer"] == dref and tt["_doc"] == doc and
                                 any(r["dt_disp"] >= receb for r in P._ttm_cd(cd)
                                     if r["dt_refer"] == dref and r["doc"] == doc and r["metodo"] in tt["_metodo"].values()
                                     and r["item"] in tt["_metodo"] and tt["_metodo"][r["item"]] == r["metodo"]),
                                 (cd, doc, dref))
                n_ttm += 1
            j = P.j2(cd, receb)
            if j is not None:
                self.assertFalse(j["dt_refer"] == dref and j["doc"] == doc and j["dt_receb"] >= receb)
                n_j2 += 1
        self.assertGreater(n_ttm, 300)
        self.assertGreater(n_j2, 300)

    def test_documento_em_t_numa_copia(self):
        """Cópia da base de fundamentos com um ITR falso de Grendene (19615), dt_refer 2023-06-29, recebido em
        t = 2023-06-30, com números absurdos e parecer adverso: invisível em t, visível no pregão seguinte."""
        d = os.path.join(TMP, "arm_doc")
        shutil.rmtree(d, ignore_errors=True)
        copia_bases(d, copiar=("fundamentos.sqlite",))
        c = sqlite3.connect(os.path.join(d, "fundamentos.sqlite"))
        t = "2023-06-30"
        did = c.execute("SELECT MAX(id) FROM documento").fetchone()[0] + 1
        c.execute("INSERT INTO documento (id, cd_cvm, doc, dt_refer, versao, dt_receb, basis, tipo_plano, tem_numeros, "
                  "meses_periodo) VALUES (?,19615,'ITR','2023-06-29',1,?,'con','comercial',1,6)", (did, t))
        c.execute("INSERT INTO item (doc_id, cd_cvm, doc, dt_refer, item, tipo_periodo, dt_fim, valor) VALUES "
                  "(?,19615,'ITR','2023-06-29','pl_contr','saldo','2023-06-29',-1e15)", (did,))
        c.execute("INSERT INTO ttm (cd_cvm, doc, dt_refer, item, valor, dt_disp, metodo, basis) VALUES "
                  "(19615,'ITR','2023-06-29','lucro_contr',-1e15,?,'itr_padrao','con')", (t,))
        c.execute("INSERT INTO parecer (cd_cvm, doc, dt_refer, versao, dt_receb, tem_relatorio, classes_ampliada, "
                  "classe_ampliada) VALUES (19615,'ITR','2023-06-29',1,?,1,'adversa','adversa')", (t,))
        c.commit()
        c.close()
        q = PIT(base=d)
        prox = q.proxima_sessao(t)
        self.assertNotEqual(q.balanco(19615, t)["_dt_refer"], "2023-06-29")
        self.assertNotEqual(q.ttm(19615, t)["_dt_refer"], "2023-06-29")
        self.assertFalse(q.j2(19615, t)["j2a"])
        self.assertEqual(q.balanco(19615, prox)["_dt_refer"], "2023-06-29")
        self.assertEqual(q.ttm(19615, prox)["lucro_contr"], -1e15)
        self.assertTrue(q.j2(19615, prox)["j2a"])
        shutil.rmtree(d, ignore_errors=True)


class T2ItrReapresentado(unittest.TestCase):
    def test_itr_reapresentado_nao_vale_antes_da_versao_guardada(self):
        """Grendene (19615): ITR de 2020-03/06/09 entregues em 2020 e reapresentados em 2021-03-04 (versão guardada)."""
        con = ro("fundamentos.sqlite")
        rows = con.execute("SELECT dt_refer, dt_receb_v1, dt_receb, versao FROM documento WHERE cd_cvm=19615 AND doc='ITR' "
                           "AND dt_refer LIKE '2020-%'").fetchall()
        self.assertTrue(all(r[2] == "2021-03-04" and r[1] < "2020-11-01" for r in rows), rows)
        for t in ("2020-06-30", "2020-09-30", "2020-12-30", "2021-03-04"):
            refs = {(r["doc"], r["dt_refer"]) for r in P.documentos(19615, t)}
            self.assertFalse(any(dr.startswith("2020-0") for doc, dr in refs if doc == "ITR"), (t, refs))
            self.assertEqual(P.ttm(19615, t)["_dt_refer"], "2019-12-31", t)
            self.assertEqual(P.balanco(19615, t)["_dt_refer"], "2019-12-31", t)
        t = "2021-03-05"
        self.assertTrue({("ITR", "2020-09-30")} <= {(r["doc"], r["dt_refer"]) for r in P.documentos(19615, t)})

    def test_itr_do_ano_anterior_reapresentado_depois(self):
        """Copel (14311), ITR 2020-03-31 recebido em 2020-05-14; o ITR 2019-03-31 só foi guardado na versão de
        2020-12-17. Entre as duas datas, o TTM do 1º tri/2020 sai pela coluna comparativa (marcado)."""
        t = "2020-06-30"
        tt = P.ttm(14311, t)
        self.assertEqual(tt["_dt_refer"], "2020-03-31")
        self.assertIn("itr_comparativo", tt["_flags"])
        self.assertTrue(all(m == "itr_comparativo" for m in tt["_metodo"].values()), tt["_metodo"])
        padrao = {r["item"]: r for r in P._ttm_cd(14311) if r["dt_refer"] == "2020-03-31" and r["metodo"] == "itr_padrao"}
        self.assertTrue(all(r["dt_disp"] == "2020-12-17" for r in padrao.values()))
        tt2 = P.ttm(14311, "2020-12-18")
        self.assertNotIn("itr_comparativo", tt2["_metodo"].values() if tt2["_dt_refer"] == "2020-03-31" else ["x"])


class T3DesdobramentoEmTmais1(unittest.TestCase):
    def test_desdobramentos_reais(self):
        """Desdobramentos/grupamentos comprovados do desenvolvimento, de empresas do universo: na véspera da data-ex
        N e eventos não contêm o evento; na data-ex, sim; o MC não salta pelo fator."""
        evs = [e for e in P.eventos("2018-07-01", "2026-10-30") if e["kind"] == "split" and e["status"] == "comprovado"
               and e.get("cd_cvm") and (e["factor"] >= 2 or e["factor"] <= 0.5)]
        n = 0
        for e in evs:
            cd, ex = e["cd_cvm"], e["ex"]
            if ex not in P.sidx:
                continue
            t = P.sess[P.sidx[ex] - 1]
            U = P.universo(t)
            if cd not in U or not U[cd].incluida:
                continue
            grupo = P.papel[e["isin"]]["grupo"]
            if grupo not in ("ON", "PN"):
                continue
            a, b = P.acoes_circulacao(cd, t), P.acoes_circulacao(cd, ex)
            if a is None or b is None or a["disp"] != b["disp"]:
                continue                                   # nova leitura entre t e ex: comparação não é limpa
            fa, fb = a["fator_" + grupo.lower()], b["fator_" + grupo.lower()]
            self.assertAlmostEqual(fb / fa, e["factor"], delta=1e-9 * e["factor"], msg=(cd, ex))
            self.assertNotIn(ex, [x["ex"] for x in P.eventos_conhecidos(t, cd) if x["kind"] == "split"])
            self.assertIn(ex, [x["ex"] for x in P.eventos_conhecidos(ex, cd) if x["kind"] == "split"])
            ma, mb = P.mc(cd, t), P.mc(cd, ex)
            pa, pb = P.preco(e["isin"], t)[0], P.preco(e["isin"], ex)[0]
            preco_concorda = pa and pb and abs(pb / pa * e["factor"] - 1) < 0.15   # sem outro evento no mesmo dia
            if preco_concorda and ma and mb and ma["mc"] and mb["mc"] and not ma["incerto"] and not mb["incerto"]:
                r = mb["mc"] / ma["mc"]
                self.assertTrue(0.6 < r < 1.6, (cd, ex, e["factor"], r))
            n += 1
        self.assertGreaterEqual(n, 10)

    def test_desdobramento_t_mais_1_numa_copia(self):
        """Cópia dos eventos com um desdobramento falso de 10:1 em PETR4 com data-ex no pregão seguinte a t."""
        t = "2022-08-31"
        d = os.path.join(TMP, "arm_split")
        shutil.rmtree(d, ignore_errors=True)
        copia_bases(d, copiar=("eventos.sqlite",))
        prox = P.proxima_sessao(t)
        c = sqlite3.connect(os.path.join(d, "eventos.sqlite"))
        c.execute("INSERT INTO evento (isin, ticker, cd_cvm, kind, ex, factor, status, usar_no_sim, chave) VALUES "
                  "('BRPETRACNPR6','PETR4',9512,'split',?,10.0,'comprovado',1,'arm_split')", (prox,))
        c.commit()
        c.close()
        q = PIT(base=d)
        self.assertEqual(q.acoes_circulacao(9512, t), P.acoes_circulacao(9512, t))
        self.assertEqual(q.mc(9512, t)["mc"], P.mc(9512, t)["mc"])
        self.assertAlmostEqual(q.acoes_circulacao(9512, prox)["pn"] / P.acoes_circulacao(9512, prox)["pn"], 10.0)
        self.assertEqual(q.universo(t)[9512], P.universo(t)[9512])
        shutil.rmtree(d, ignore_errors=True)


class T4SaidaDepoisDoUltimoNegocio(unittest.TestCase):
    def test_blue_tech(self):
        """Blue Tech (12319, BLUT3/BLUT4): último negócio em 2022-09-20, DT_CANCEL 2026-06-10 (de ofício)."""
        isins = ("BRBLUTACNOR8", "BRBLUTACNPR5")
        for t in ("2022-09-21", "2023-12-28", "2026-06-09"):
            self.assertIsNone(P.cancelamento(12319, t))
            self.assertIsNone(P.saida_empresa(12319, t))
            self.assertFalse(any(i in P.saidas(t) for i in isins))
            self.assertEqual(P.preco("BRBLUTACNPR5", t), (1.52, "2022-09-20"))   # carregada pelo último preço
        t = "2026-06-10"
        s = P.saidas(t)
        self.assertTrue(all(i in s and s[i]["data"] == t for i in isins), {i: s.get(i) for i in isins})
        self.assertTrue(all(s[i]["valor_documentado"] is None for i in isins))
        self.assertIn(s[isins[1]]["categoria"], ("falencia", "oficio", "liquidacao"))
        self.assertIsNone(P.cancelamento(12319, t))                            # DT_CANCEL < t, estrito
        self.assertIsNotNone(P.cancelamento(12319, "2026-06-11"))

    def test_saidas_nunca_antes_do_cancelamento_sem_documento(self):
        """Toda saída sem termos documentados (cenário da seção 3.6) é lançada no 1º pregão >= DT_CANCEL."""
        cad = dict(ro("cadastro.sqlite").execute("SELECT cd_cvm, dt_cancel FROM empresa").fetchall())
        n = 0
        for k, v in P.saidas().items():
            if v["valor_documentado"] is None:
                dc = cad.get(v["cd_cvm"])
                self.assertIsNotNone(dc, v)
                self.assertEqual(v["data"], P.sessao_em_ou_depois(dc), v)
                n += 1
        self.assertGreater(n, 100)


class T5Ipca(unittest.TestCase):
    def test_regra_do_dia_15_em_todas_as_linhas(self):
        rows = ro("macro.sqlite").execute("SELECT mes, disponivel_em FROM ipca").fetchall()
        for mes, disp in rows:
            a, m = int(mes[:4]), int(mes[5:7])
            a, m = (a + 1, 1) if m == 12 else (a, m + 1)
            d = datetime.date(a, m, 15)
            while d.weekday() >= 5:
                d += datetime.timedelta(days=1)
            self.assertEqual(disp, d.isoformat(), mes)

    def test_sabado_15(self):
        """15/09/2018 foi sábado: o IPCA de ago/2018 vale a partir de segunda, 17/09."""
        self.assertEqual(P.ipca("2018-09-14")["mes"], "2018-07")
        self.assertEqual(P.ipca("2018-09-16")["mes"], "2018-07")
        self.assertEqual(P.ipca("2018-09-17")["mes"], "2018-08")

    def test_divulgado_dia_14_x_dia_16(self):
        """Cópia do macro: IPCA de abr/2021 com disponivel_em 2021-05-14 e de mai/2021 com 2021-06-16."""
        d = os.path.join(TMP, "arm_ipca")
        shutil.rmtree(d, ignore_errors=True)
        copia_bases(d, copiar=("macro.sqlite",))
        c = sqlite3.connect(os.path.join(d, "macro.sqlite"))
        c.execute("UPDATE ipca SET disponivel_em='2021-05-14' WHERE mes='2021-04'")
        c.execute("UPDATE ipca SET disponivel_em='2021-06-16' WHERE mes='2021-05'")
        c.commit()
        c.close()
        q = PIT(base=d, carregar_precos=False)
        self.assertEqual(q.ipca("2021-05-13")["mes"], "2021-03")
        self.assertEqual(q.ipca("2021-05-14")["mes"], "2021-04")
        self.assertEqual(q.ipca("2021-06-15")["mes"], "2021-04")
        self.assertEqual(q.ipca("2021-06-16")["mes"], "2021-05")
        self.assertEqual(q.limiar_liquidez("2021-06-15"), P.limiar_liquidez("2021-05-31"))
        self.assertNotEqual(q.limiar_liquidez("2021-06-15"), P.limiar_liquidez("2021-06-15"))
        shutil.rmtree(d, ignore_errors=True)


class T6UnitComposicao(unittest.TestCase):
    def test_banco_inter_e_klabin(self):
        """Banco Inter (24406): FCA de 2019-10-01 muda a unit de (0 ON, 1 PN) para (1, 2).
        Klabin (12653): FCA de 2018-07-31 passa de composição ilegível a (1 ON, 4 PN)."""
        a, b = P.unit_composicao(24406, "2019-10-01"), P.unit_composicao(24406, "2019-10-02")
        self.assertEqual((a["on"], a["pn"]), (0, 1))
        self.assertEqual((b["on"], b["pn"]), (1, 2))
        k0, k1 = P.unit_composicao(12653, "2018-07-31"), P.unit_composicao(12653, "2018-08-01")
        self.assertNotEqual(k0["estado"], "ok")
        self.assertEqual((k1["estado"], k1["on"], k1["pn"]), ("ok", 1, 4))
        self.assertEqual(P.unit_propria("BRKLBNCDAM18", "2018-07-31")[2], "composicao_desconhecida")
        self.assertEqual(P.unit_propria("BRKLBNCDAM18", "2018-08-01")[2], "ok")
        self.assertIsNone(P._preco_unit(12653, "2018-07-31"))
        pu = P._preco_unit(12653, "2018-08-01")
        self.assertAlmostEqual(pu["preco_por_acao"], pu["preco_unit"] / 5)

    def test_mudanca_em_t_numa_copia(self):
        """Cópia do cadastro: FCA falso de Klabin disponível em t = 2022-03-15 com a unit (1 ON, 2 PN)."""
        t = "2022-03-15"
        d = os.path.join(TMP, "arm_unit")
        shutil.rmtree(d, ignore_errors=True)
        copia_bases(d, copiar=("cadastro.sqlite",))
        c = sqlite3.connect(os.path.join(d, "cadastro.sqlite"))
        r = c.execute("SELECT * FROM listagem WHERE cd_cvm=12653 AND unit_parse='ok' ORDER BY disponivel_em DESC "
                      "LIMIT 1").fetchone()
        cols = [x[1] for x in c.execute("PRAGMA table_info(listagem)")]
        row = dict(zip(cols, r))
        row.update(id_doc=987654321, dt_refer="2022-03-14", dt_receb=t, disponivel_em=t, unit_on=1, unit_pn=2)
        c.execute("INSERT INTO listagem (%s) VALUES (%s)" % (",".join(cols), ",".join("?" * len(cols))),
                  [row[k] for k in cols])
        c.commit()
        c.close()
        q = PIT(base=d)
        self.assertEqual((q.unit_composicao(12653, t)["on"], q.unit_composicao(12653, t)["pn"]), (1, 4))
        prox = q.proxima_sessao(t)
        self.assertEqual((q.unit_composicao(12653, prox)["on"], q.unit_composicao(12653, prox)["pn"]), (1, 2))
        self.assertEqual(q._preco_unit(12653, t), P._preco_unit(12653, t))
        self.assertEqual(q.mc(12653, t), P.mc(12653, t))
        self.assertEqual(q.universo(t)[12653], P.universo(t)[12653])
        shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
