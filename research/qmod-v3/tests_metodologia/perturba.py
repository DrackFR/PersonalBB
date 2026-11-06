"""Corrupção do futuro numa cópia das bases (aprovação de metodologia, seção 14.10).

Para uma data t (pregão) e uma lista de empresas-alvo, altera na cópia em `d` tudo o que só se soube depois de t e
insere armadilhas datadas exatamente em t (documentos recebidos em t, FCA/FRE disponíveis em t) ou no pregão seguinte
(eventos e saídas com data-ex/lançamento em t+1, provento com pagamento em t mas data-ex em t+1).

Regras de disponibilidade (seção 3.1 e 1.8): documento da CVM e FCA/FRE recebidos em t só valem a partir do pregão
seguinte, por isso também são corrompidos; preço, IPCA (disponivel_em <= t) e Tesouro de t são conhecidos em t e
ficam intactos. O IPCA de set/2026 (constante do protocolo, seções 3.2 e 13.1) não é alterado.
"""
import os
import sqlite3


def _con(d, db):
    c = sqlite3.connect(os.path.join(d, db))
    c.execute("PRAGMA journal_mode=OFF")
    c.execute("PRAGMA synchronous=OFF")
    return c


def corrompe(d, t, alvos, prox):
    """d: diretório da cópia; t: 'AAAA-MM-DD' (pregão); alvos: [cd_cvm]; prox: pregão seguinte a t."""
    n = {}

    def ex(c, nome, sql, args=()):
        cur = c.execute(sql, args)
        n[nome] = n.get(nome, 0) + max(cur.rowcount, 0)

    # ------------------------------------------------------------------ preços
    c = _con(d, "precos.sqlite")
    ex(c, "cotacao_apaga", "DELETE FROM cotacao WHERE data > ? AND abs(random()) % 4 = 0", (t,))
    ex(c, "cotacao_altera", "UPDATE cotacao SET fechamento = fechamento * (0.2 + abs(random()) % 500 / 100.0), "
       "voltot = voltot * (abs(random()) % 50) + 1e9, totneg = totneg + 7, quatot = quatot * 3, dismes = dismes + 1, "
       "especi = 'EB EJ' WHERE data > ?", (t,))
    ex(c, "liquidez_mensal", "UPDATE liquidez_mensal SET vol_medio_63 = 1e12, sessoes_neg_252 = 0 WHERE data_ref > ?", (t,))
    ex(c, "dismes_mudanca", "UPDATE dismes_mudanca SET razao_fech = 3.0 WHERE data > ?", (t,))
    # identidade ticker <-> ISIN como era conhecida em t
    ex(c, "ticker_isin_apaga", "DELETE FROM ticker_isin WHERE primeira_data > ?", (t,))
    ex(c, "ticker_isin_trunca", "UPDATE ticker_isin SET ultima_data = ? WHERE ultima_data > ?", (t, t))
    c.commit()
    c.close()

    # ------------------------------------------------------------------ fundamentos (recebidos em t ou depois)
    c = _con(d, "fundamentos.sqlite")
    fut = "(SELECT id FROM documento WHERE dt_receb >= ?)"
    ex(c, "item", "UPDATE item SET valor = -3.7 * valor + 1e9 WHERE doc_id IN " + fut, (t,))
    ex(c, "comparativo", "UPDATE comparativo SET valor = 5.1 * valor - 1e8 WHERE doc_id IN " + fut, (t,))
    ex(c, "item_outra_base", "UPDATE item_outra_base SET valor = -valor + 77 WHERE doc_id IN " + fut, (t,))
    ex(c, "ttm", "UPDATE ttm SET valor = -2.9 * valor + 1e7 WHERE dt_disp >= ?", (t,))
    ex(c, "acoes", "UPDATE acoes SET qt_on = qt_on * 13 + 1, qt_pn = COALESCE(qt_pn, 0) * 7 + 3, "
       "tes_on = COALESCE(tes_on, 0) * 2 + 5, qt_total = COALESCE(qt_total, 0) * 9 + 1 WHERE dt_receb >= ?", (t,))
    ex(c, "parecer", "UPDATE parecer SET classes_ampliada = 'abstencao,ressalva', classe_ampliada = 'abstencao', "
       "tem_relatorio = 1, trecho = 'futuro' WHERE dt_receb >= ?", (t,))
    ex(c, "documento", "UPDATE documento SET tipo_plano = CASE tipo_plano WHEN 'banco' THEN 'comercial' ELSE 'banco' END, "
       "basis = CASE basis WHEN 'con' THEN 'ind' ELSE 'con' END, tem_numeros = 1 WHERE dt_receb >= ?", (t,))
    mid = c.execute("SELECT MAX(id) FROM documento").fetchone()[0] + 1000
    for k, cd in enumerate(alvos):
        for j, (doc, meses) in enumerate((("DFP", 12), ("ITR", 3))):
            did = mid + 10 * k + j
            cur = c.execute("INSERT OR IGNORE INTO documento (id, cd_cvm, doc, dt_refer, versao, dt_receb, n_versoes, "
                            "basis, tipo_plano, tem_numeros, meses_periodo) VALUES (?,?,?,?,1,?,1,'con','comercial',1,?)",
                            (did, cd, doc, t, t, meses))
            if cur.rowcount == 0:
                continue
            n["doc_falso_em_t"] = n.get("doc_falso_em_t", 0) + 1
            for it, tp in (("receita", "acumulado"), ("lucro_contr", "acumulado"), ("ebit", "acumulado"),
                           ("fco", "acumulado"), ("capex", "acumulado"), ("capex_contrato", "acumulado"),
                           ("dividendos_pagos", "acumulado"), ("da", "acumulado"), ("desp_fin", "acumulado"),
                           ("pl_contr", "saldo"), ("ativo_total", "saldo"), ("caixa", "saldo"),
                           ("divida_cp", "saldo"), ("divida_lp", "saldo"), ("pl_total", "saldo")):
                c.execute("INSERT INTO item (doc_id, cd_cvm, doc, dt_refer, item, tipo_periodo, dt_ini, dt_fim, valor) "
                          "VALUES (?,?,?,?,?,?,?,?,?)", (did, cd, doc, t, it, tp, t, t, -9.9e14))
                c.execute("INSERT OR IGNORE INTO ttm (cd_cvm, doc, dt_refer, item, valor, dt_ini, dt_fim, dt_disp, metodo, "
                          "partes, basis) VALUES (?,?,?,?,?,?,?,?,?,?,'con')",
                          (cd, doc, t, it, -9.9e14, t, t, t, "dfp" if doc == "DFP" else "itr_padrao", "[]"))
            c.execute("INSERT OR IGNORE INTO acoes (cd_cvm, doc, dt_refer, versao, dt_receb, qt_on, qt_pn, qt_total, "
                      "tes_on, tes_pn, tes_total) VALUES (?,?,?,1,?,1e13,1e13,2e13,0,0,0)", (cd, doc, t, t))
            c.execute("INSERT OR IGNORE INTO parecer (cd_cvm, doc, dt_refer, versao, dt_receb, tem_relatorio, classe, "
                      "classe_ampliada, classes_ampliada, trecho) VALUES (?,?,?,1,?,1,'adversa','adversa','adversa','falso')",
                      (cd, doc, t, t))
    c.commit()
    c.close()

    # ------------------------------------------------------------------ cadastro (FCA/FRE disponíveis em t ou depois)
    c = _con(d, "cadastro.sqlite")
    for tab in ("fca_geral_pit", "setor_pit", "sit_emissor_pit"):
        ex(c, tab + "_fecha", "UPDATE %s SET disp_fim = NULL WHERE disp_ini < ? AND disp_fim >= ?" % tab, (t, t))
    ex(c, "setor_pit", "UPDATE setor_pit SET setor = 'Futuro', setor_base = 'Futuro' WHERE disp_ini >= ?", (t,))
    ex(c, "sit_emissor_pit", "UPDATE sit_emissor_pit SET sit_emissor_norm = 'FALENCIA', dt_sit_emissor = '2000-01-01' "
       "WHERE disp_ini >= ?", (t,))
    ex(c, "fca_geral_pit", "UPDATE fca_geral_pit SET controle_norm = CASE controle_norm WHEN 'ESTATAL' THEN 'PRIVADO' "
       "ELSE 'ESTATAL' END, setor = 'Futuro', setor_base = 'Futuro', sit_emissor_norm = 'FALENCIA' WHERE disp_ini >= ?", (t,))
    ex(c, "fca_geral", "UPDATE fca_geral SET dt_const = '1700-01-01', controle_norm = 'ESTATAL', setor_base = 'Futuro' "
       "WHERE disponivel_em >= ?", (t,))
    ex(c, "listagem", "UPDATE listagem SET unit_provavel = 1, unit_parse = 'ok', unit_on = 5, unit_pn = 11, "
       "mercado = 'BOLSA' WHERE disponivel_em >= ?", (t,))
    ex(c, "fre_capital_total", "UPDATE fre_capital_total SET qtd_on = qtd_on * 4 + 9, qtd_pn = COALESCE(qtd_pn, 0) * 4 + 9, "
       "dt_aprovacao = '2099-01-01' WHERE disponivel_em >= ? OR dt_receb >= ?", (t, t))
    ex(c, "fre_tesouraria", "UPDATE fre_tesouraria SET qtd_final = COALESCE(qtd_final, 0) * 3 + 1e6, "
       "dt_fim_exercicio = '2098-12-31' WHERE dt_receb >= ?", (t,))
    ex(c, "fre_evento_acoes", "UPDATE fre_evento_acoes SET razao_total = 10.0, data_aprovacao = ?, "
       "total_antes = COALESCE(total_antes, 1) * 7, total_depois = COALESCE(total_depois, 1) / 7 "
       "WHERE disponivel_em >= ?", (t, t))
    # retrato do cadastro de 2026 (cad_cia_aberta): só o cancelamento já ocorrido em t é conhecido em t
    ex(c, "empresa_retrato", "UPDATE empresa SET sit = 'CANCELADA', setor_ativ = 'Futuro', setor_base = 'Futuro', "
       "setor_holding = 1, sit_emissor = 'FALIDA', sit_emissor_norm = 'FALENCIA', dt_ini_sit_emissor = '2000-01-01', "
       "controle_acionario = 'ESTATAL', categ_reg = 'Categoria B', dt_const = '1700-01-01'")
    ex(c, "empresa_cancel_futuro", "UPDATE empresa SET dt_cancel = ?, motivo_cancel = 'FALENCIA', "
       "motivo_cancel_grupo = 'falencia' WHERE dt_cancel >= ?", (t, t))
    for k, cd in enumerate(alvos):
        ex(c, "empresa_cancel_falso", "UPDATE empresa SET dt_cancel = ?, motivo_cancel = 'FALENCIA' "
           "WHERE cd_cvm = ? AND dt_cancel IS NULL", (t, cd))
        idd = 900000000 + k
        ex(c, "pit_falso", "INSERT INTO fca_geral_pit (cd_cvm, disp_ini, disp_fim, setor, setor_base, setor_holding, "
           "sit_emissor_norm, dt_sit_emissor, controle_norm, id_doc_ini) VALUES (?,?,NULL,'Falso','Falso',0,'FALENCIA',"
           "'2000-01-01','ESTATAL',?)", (cd, t, idd))
        ex(c, "pit_falso", "INSERT INTO setor_pit (cd_cvm, disp_ini, disp_fim, setor, setor_base, setor_holding, id_doc_ini) "
           "VALUES (?,?,NULL,'Falso','Falso',0,?)", (cd, t, idd))
        ex(c, "pit_falso", "INSERT INTO sit_emissor_pit (cd_cvm, disp_ini, disp_fim, sit_emissor_norm, dt_sit_emissor, "
           "id_doc_ini) VALUES (?,?,NULL,'FALENCIA','2000-01-01',?)", (cd, t, idd))
        ex(c, "pit_falso", "INSERT INTO fca_geral (id_doc, cd_cvm, dt_refer, versao, dt_receb, dt_const, obsoleto_na_chegada, "
           "disponivel_em) VALUES (?,?,?,1,?,'1700-01-01',0,?)", (idd, cd, t, t, t))
        ex(c, "pit_falso", "INSERT INTO listagem (id_doc, cd_cvm, dt_refer, versao, dt_receb, unit_provavel, unit_on, unit_pn, "
           "unit_parse, mercado, ticker, obsoleto_na_chegada, disponivel_em) VALUES (?,?,'2099-12-31',1,?,1,7,7,'ok','BOLSA',"
           "'FALS11',0,?)", (idd, cd, t, t))
        ex(c, "pit_falso", "INSERT INTO fre_capital_total (id_doc, cd_cvm, dt_refer, versao, dt_receb, tipo_capital, "
           "dt_aprovacao, qtd_on, qtd_pn, qtd_total, chave, disponivel_em, primeira_obs, n_docs) VALUES "
           "(?,?,?,1,?,'Capital Integralizado','2099-01-01',1e13,1e13,2e13,?,?,1,1)", (idd, cd, t, t, "falso%d" % k, t))
        ex(c, "pit_falso", "INSERT INTO fre_tesouraria (id_doc, cd_cvm, dt_refer, versao, dt_receb, dt_fim_exercicio, "
           "classe_acao, classe_norm, descricao, qtd_final, chave, disponivel_em, primeira_obs) VALUES "
           "(?,?,?,1,?,'2099-12-31','ON','ON','falso',1e12,?,?,1)", (idd, cd, t, t, "falso%d" % k, t))
        ex(c, "pit_falso", "INSERT INTO fre_evento_acoes (id_doc, id_evento, cd_cvm, dt_refer, versao, dt_receb, "
           "data_aprovacao, tipo_norm, razao_total, chave_evento, disponivel_em, primeira_obs, n_docs) VALUES "
           "(?,1,?,?,1,?,?, 'SPLIT', 10.0, ?, ?, 1, 1)", (idd, cd, t, t, t, "falso%d" % k, t))
    c.commit()
    c.close()

    # ------------------------------------------------------------------ macro
    c = _con(d, "macro.sqlite")
    ex(c, "cdi", "UPDATE cdi SET taxa = taxa * 7 + 0.01 WHERE data >= ?", (t,))
    ex(c, "ipca", "UPDATE ipca SET indice = indice * 4.2 WHERE disponivel_em > ? AND mes <> '2026-09'", (t,))
    ex(c, "ibov", "UPDATE ibov SET nivel = nivel * 0.3 WHERE data > ?", (t,))
    ex(c, "idiv", "UPDATE idiv SET nivel = nivel * 0.3 WHERE data > ?", (t,))
    ex(c, "nefin", "UPDATE nefin SET rm_rf = 9, smb = 9, hml = 9 WHERE data > ?", (t,))
    ex(c, "tesouro_titulos", "UPDATE tesouro_titulos SET taxa_compra = taxa_compra + 0.37, "
       "vencimento = date(vencimento, '+400 days') WHERE data > ?", (t,))
    ex(c, "tesouro_10a", "UPDATE tesouro_10a SET y_pre = 0.9, y_real = 0.9 WHERE data > ?", (t,))
    c.commit()
    c.close()

    # ------------------------------------------------------------------ financeiro (rc6): documentos recebidos em t ou depois
    if os.path.exists(os.path.join(d, "financeiro.sqlite")):
        c = _con(d, "financeiro.sqlite")
        c.execute("ATTACH DATABASE ? AS u", (os.path.join(d, "fundamentos.sqlite"),))
        ex(c, "financeiro", "UPDATE documento SET rf = -7 * COALESCE(rf, 1) - 1e9, desp_fin = 3 * COALESCE(desp_fin, 1), "
           "fx = COALESCE(fx, 0) + 1e8, jp = COALESCE(jp, 0) * 0.001, n_jp = 1 - COALESCE(n_jp, 0), n_sub = 0, misto = 1 "
           "WHERE dt_receb >= ? OR EXISTS (SELECT 1 FROM u.documento x WHERE x.cd_cvm = documento.cd_cvm AND "
           "x.doc = documento.doc AND x.dt_refer = documento.dt_refer AND x.dt_receb >= ?)", (t, t))
        c.commit()
        c.close()

    # ------------------------------------------------------------------ eventos e saídas
    c = _con(d, "eventos.sqlite")
    ex(c, "evento", "UPDATE evento SET value_per_share = value_per_share * 9 + 1, factor = factor * 3, ratio = ratio * 5, "
       "pay = ?, status = CASE status WHEN 'comprovado' THEN 'estimado' ELSE 'comprovado' END, usar_no_sim = 1 "
       "WHERE ex > ?", (t, t))
    ex(c, "saida_papel", "UPDATE saida_papel SET sessao_saida = ?, valor_documentado = 0.0001, categoria = 'falencia', "
       "tratamento = 'dinheiro', status = 'documentado' WHERE sessao_saida > ?", (prox, t))
    ex(c, "saida", "UPDATE saida SET valor_documentado = 0.0001, sessao_cancel = ?, dt_cancel = ? WHERE sessao_cancel > ?",
       (prox, prox, t))
    ex(c, "papel_futuro", "DELETE FROM papel WHERE primeiro_negocio > ?", (t,))
    for k, cd in enumerate(alvos):
        for j, (isin, tk) in enumerate(c.execute("SELECT isin, ticker_ultimo FROM papel WHERE cd_cvm = ?", (cd,)).fetchall()):
            base = "falso_%s_%d_%d" % (t, k, j)
            for m, (kind, fct, val, rat, to) in enumerate((("split", 7.0, None, None, None), ("div", None, 50.0, None, None),
                                                          ("jcp", None, 20.0, None, None),
                                                          ("split_unknown", None, None, None, None),
                                                          ("merger_shares", None, None, 0.5, "PETR4"))):
                ex(c, "evento_falso", "INSERT INTO evento (isin, ticker, cd_cvm, kind, ex, pay, value_per_share, factor, "
                   "ratio, to_ticker, status, usar_no_sim, chave) VALUES (?,?,?,?,?,?,?,?,?,?,'comprovado',1,?)",
                   (isin, tk, cd, kind, prox, t, val, fct, rat, to, base + "_%d" % m))
            cur = c.execute("INSERT OR IGNORE INTO saida_papel (isin, cd_cvm, ticker, sessao_saida, categoria, tratamento, "
                            "valor_documentado, status, doc_ref) VALUES (?,?,?,?,'voluntario','dinheiro',0.0001,"
                            "'documentado','falso')", (isin, cd, tk, prox))
            n["saida_falsa"] = n.get("saida_falsa", 0) + max(cur.rowcount, 0)
    c.commit()
    c.close()
    return n
