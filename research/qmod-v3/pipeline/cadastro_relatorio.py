# -*- coding: utf-8 -*-
"""Gera /home/claude/v3/base/relatorio_cadastro.md a partir de cadastro.sqlite (chamado por cadastro.py).

Le o banco do terminal (personalbb.sqlite) somente em modo leitura e SOMENTE as tabelas pit_company e
pit_listing (conferencia de cadastro). Nenhuma tabela de precos e aberta; nenhum retorno ou estatistica
de desempenho e calculado (periodo reservado jul/2012-mai/2018).
"""
from __future__ import annotations

import json
import sqlite3
from collections import Counter, defaultdict


def _q(con, sql, *a):
    return con.execute(sql, a).fetchall()


def _tab(cab, linhas, alinhar=None):
    out = ["| " + " | ".join(cab) + " |", "|" + "|".join("---" if (alinhar is None or alinhar[i] == "l") else "---:" for i in range(len(cab))) + "|"]
    for l in linhas:
        out.append("| " + " | ".join("" if x is None else str(x) for x in l) + " |")
    return out


def _pct(a, b):
    return "n/d" if not b else f"{100.0 * a / b:.1f}%"


def _quantis(xs, qs=(0.5, 0.9, 0.99, 1.0)):
    xs = sorted(xs)
    if not xs:
        return [None] * len(qs)
    return [xs[min(len(xs) - 1, int(q * (len(xs) - 1) + 0.5))] for q in qs]


def gerar(db_path: str, md_path: str, terminal_db: str):
    con = sqlite3.connect(db_path)
    L = []
    A = L.append
    meta = dict(_q(con, "SELECT chave, valor FROM meta"))
    snap = meta.get("cadastro_retrato_ate")

    A("# Relatório da base de cadastro point-in-time (CVM)")
    A("")
    A(f"Banco: `/home/claude/v3/base/cadastro.sqlite`. Código: `/home/claude/v3/pipeline/cadastro.py` (e `cadastro_relatorio.py`). "
      f"Retrato do cadastro: **{snap}**. Período reservado jul/2012–mai/2018: nada aqui calcula retorno ou desempenho; "
      "a conferência com o terminal lê só `pit_company` e `pit_listing`.")
    A("")

    # ---------------------------------------------------------------- 0. resumo
    n_fca = _q(con, "SELECT COUNT(*), SUM(tem_geral), SUM(tem_valor_mobiliario) FROM fca_documento")[0]
    n_fre = _q(con, "SELECT COUNT(*) FROM fre_documento")[0][0]
    n_ipe = _q(con, "SELECT COUNT(*) FROM ipe")[0][0]
    tk_ini = _q(con, "SELECT MIN(dt_receb) FROM listagem WHERE ticker IS NOT NULL")[0][0]
    A("## 1. O que há de importante (ler primeiro)")
    A("")
    A("1. **Regra de disponibilidade.** Todo valor vale a partir do `DT_RECEB` do documento que o contém (`ID_Documento` da linha); "
      "nos registros que se repetem em vários FRE vale o menor `DT_RECEB` entre os documentos observados (`disponivel_em`). "
      "Detalhes na seção 3.")
    A(f"2. **Só a última versão tem conteúdo.** Em todos os anos, as subtabelas de FCA e FRE trazem apenas a versão mais recente de cada (empresa, `DT_REFER`) "
      f"(FCA: {_q(con, 'SELECT COUNT(*) FROM fca_geral WHERE ultima_versao_ref=1')[0][0]} de {_q(con, 'SELECT COUNT(*) FROM fca_geral')[0][0]} documentos com conteúdo são a maior versão do índice). "
      "O conteúdo das versões anteriores não é recuperável e não é usado. Uma versão final recebida meses ou anos depois da primeira "
      "empurra a disponibilidade do conteúdo para a frente (seção 3).")
    lag_a = [x[0] for x in _q(con, "SELECT julianday(g.dt_receb)-julianday(d.primeira_receb_ref) FROM fca_geral g JOIN fca_documento d USING(id_doc)")]
    lag_b = [x[0] for x in _q(con, "SELECT julianday(c.dt_receb)-julianday(d.primeira_receb_ref) FROM controle_resumo c JOIN fre_documento d USING(id_doc)")]
    A(f"   Mediana da defasagem entre a 1ª versão e a versão com conteúdo: {int(_quantis(lag_a)[0])} dias no FCA e {int(_quantis(lag_b)[0])} dias no FRE.")
    A(f"3. **O campo de ticker (`Codigo_Negociacao`) está vazio em todos os FCA com referência 2010–2017.** O primeiro ticker disponível vem de documento recebido em {tk_ini}. "
      "Portanto a tabela `ticker_intervalo` só cobre tickers que aparecem em FCA de 2018 em diante; antes disso há tipo de título, classe, segmento e mercado "
      "por empresa (tabela `listagem`), mas não código de negociação (seção 4). O `pit_listing` do terminal tem a mesma limitação.")
    A("4. **FRE 2024–2026 não traz as tabelas de desdobramento e de dividendos** (mudança de layout do formulário; 2023 vem quase vazio). "
      "`fre_evento_acoes` e `fre_dividendos` terminam, na prática, nos FRE de referência 2022; os eventos posteriores só existem em IPE e preços (seção 2).")
    ch_s = _q(con, "SELECT COUNT(*) FROM (SELECT cd_cvm FROM setor_pit GROUP BY cd_cvm HAVING COUNT(*)>1)")[0][0]
    ch_s2 = _q(con, "SELECT COUNT(*) FROM (SELECT cd_cvm FROM setor_pit GROUP BY cd_cvm HAVING COUNT(DISTINCT setor_base)>1)")[0][0]
    ch_e = _q(con, "SELECT COUNT(*) FROM (SELECT cd_cvm FROM sit_emissor_pit GROUP BY cd_cvm HAVING COUNT(DISTINCT sit_emissor_norm)>1)")[0][0]
    dif = _q(con, "SELECT COUNT(*) FROM empresa e JOIN (SELECT cd_cvm, setor FROM setor_pit WHERE disp_fim IS NULL) s USING(cd_cvm) WHERE e.setor_ativ IS NOT s.setor")[0][0]
    A(f"5. **O cadastro é um retrato** (fim de out/2026). `SETOR_ATIV`, `SIT_EMISSOR`, `TP_MERC`, `CONTROLE_ACIONARIO` não são point-in-time: "
      f"{ch_s} empresas mudaram de setor no histórico do FCA ({ch_s2} também no setor-base, sem o prefixo de holding) e {ch_e} de situação do emissor, "
      f"e o setor do retrato difere do último setor do FCA em {dif} empresas. O histórico point-in-time está em `fca_geral_pit`, `setor_pit` e `sit_emissor_pit`.")
    A("")
    A("Tabelas do banco (linhas):")
    A("")
    descr = {
        "empresa": "cadastro normalizado (1 linha por CD_CVM)",
        "fca_documento": "índice de todos os documentos FCA (todas as versões)",
        "fca_geral": "conteúdo `geral` por documento (setor, situação, controle, mercados)",
        "fca_geral_pit": "intervalos [disp_ini, disp_fim) do estado conhecido",
        "setor_pit": "histórico point-in-time do setor",
        "sit_emissor_pit": "histórico point-in-time da situação do emissor",
        "listagem": "valores mobiliários por documento FCA (tipo, classe, ticker, mercado, segmento, datas, unit)",
        "ticker_intervalo": "ticker → cd_cvm com intervalos de validade e de conhecimento",
        "ticker_conflito": "mesmo ticker em empresas diferentes com intervalos sobrepostos",
        "fre_documento": "índice de documentos FRE",
        "fre_evento_acoes": "desdobramentos, grupamentos e bonificações (razões calculadas)",
        "fre_evento_acoes_classe": "quantidades antes/depois por classe de PN",
        "fre_dividendos_exercicio": "resumo de dividendos por exercício (lucro ajustado, payout, retido)",
        "fre_dividendos": "dividendos/JCP por exercício, espécie, classe, tipo e data de pagamento",
        "fre_capital": "ações por classe (capital_social_classe_acao) com tipo de capital e data",
        "fre_capital_total": "ações ON/PN/total por tipo de capital (capital_social)",
        "fre_tesouraria": "movimentação de ações em tesouraria por exercício e classe (3 últimos exercícios de cada FRE)",
        "fre_tesouraria_posicao": "posição de tesouraria por lote (FRE ref. 2010–2016; só a tabela `ultimo_exercicio`)",
        "controle": "controladores e participantes de acordo (com cadeia e nível)",
        "controle_resumo": "por documento FRE: nº de acionistas/controladores e soma dos percentuais diretos",
        "controle_pit": "vigência [disp_ini, disp_fim) de cada documento FRE de posição acionária (não obsoleto)",
        "ipe": "índice de documentos IPE (sem PDF)",
        "anomalia": "contagem e exemplos de anomalias por tabela",
        "verificacao": "invariantes anti look-ahead verificados no build",
        "doc_colunas": "regra de disponibilidade por coluna",
        "meta_entrada": "arquivos de entrada com tamanho e SHA-256",
    }
    linhas = []
    for nome in descr:
        linhas.append((f"`{nome}`", _q(con, f"SELECT COUNT(*) FROM {nome}")[0][0], descr[nome]))
    L.extend(_tab(["tabela", "linhas", "conteúdo"], linhas, ["l", "r", "l"]))
    A("")
    A("Views: `v_ipe` (monta o link), `v_evento_acoes_unico`, `v_dividendos_unico`, `v_capital_unico` (uma linha por registro, a de `primeira_obs=1`), `v_ticker_cd`, `v_tesouraria_fim_exercicio` (saldo final de tesouraria por empresa, fim de exercício e classe, uma linha por versão distinta).")
    A("")

    # ---------------------------------------------------------------- 2. cobertura
    A("## 2. Cobertura por ano e tabela")
    A("")
    A("**FCA, por ano de referência (`DT_REFER`).** `docs` = todas as versões no índice; `geral` = documentos com conteúdo (última versão); "
      "`c/ VM` = com linhas de valor mobiliário; `títulos` = valores mobiliários de capital (ON, PN, unit, certificado de depósito, BDR, bônus); `c/ ticker` = com ticker em formato válido.")
    A("")
    rows = []
    for y, docs, ger, vm, emp in _q(con, """SELECT substr(dt_refer,1,4), COUNT(*), SUM(tem_geral), SUM(tem_valor_mobiliario),
                                             COUNT(DISTINCT CASE WHEN tem_geral=1 THEN cd_cvm END) FROM fca_documento GROUP BY 1 ORDER BY 1"""):
        l = _q(con, """SELECT COUNT(*), SUM(equity_like), SUM(equity_like=1 AND ticker IS NOT NULL) FROM listagem WHERE substr(dt_refer,1,4)=?""", y)[0]
        rows.append((y, docs, ger, emp, vm, l[0], l[1], l[2]))
    L.extend(_tab(["ano", "docs", "geral", "empresas", "c/ VM", "linhas VM", "títulos", "c/ ticker"], rows, ["l"] + ["r"] * 7))
    A("")
    A("**FRE, por ano de referência.** Contagem de linhas nas tabelas (inclui repetições do mesmo registro em vários documentos; "
      "`únicos` = registros distintos por `chave`). `ctrl` = linhas de controlador/acordo; `docs c/ ctrl` = documentos com ao menos um controlador direto.")
    A("")
    rows = []
    for y, docs, emp in _q(con, "SELECT substr(dt_refer,1,4), COUNT(*), COUNT(DISTINCT cd_cvm) FROM fre_documento GROUP BY 1 ORDER BY 1"):
        def n(tab):
            return _q(con, f"SELECT COUNT(*) FROM {tab} WHERE substr(dt_refer,1,4)=?", y)[0][0]
        pos = _q(con, "SELECT COUNT(*), SUM(tem_controlador) FROM controle_resumo WHERE substr(dt_refer,1,4)=?", y)[0]
        rows.append((y, docs, emp, n("fre_evento_acoes"), n("fre_dividendos_exercicio"), n("fre_dividendos"), n("fre_capital"), n("fre_capital_total"),
                     n("controle"), f"{pos[1] or 0}/{pos[0]}"))
    L.extend(_tab(["ano", "docs", "empresas", "eventos", "divid. exerc.", "divid. detalhe", "capital classe", "capital total", "ctrl", "docs c/ ctrl"], rows, ["l"] + ["r"] * 9))
    A("")
    ev_u = _q(con, "SELECT COUNT(*) FROM v_evento_acoes_unico")[0][0]
    dv_u = _q(con, "SELECT COUNT(*) FROM v_dividendos_unico")[0][0]
    cp_u = _q(con, "SELECT COUNT(*) FROM v_capital_unico")[0][0]
    A(f"Registros únicos: {ev_u} eventos de ações (de {_q(con, 'SELECT COUNT(*) FROM fre_evento_acoes')[0][0]} linhas), {dv_u} linhas de dividendos "
      f"(de {_q(con, 'SELECT COUNT(*) FROM fre_dividendos')[0][0]}), {cp_u} linhas de capital por classe (de {_q(con, 'SELECT COUNT(*) FROM fre_capital')[0][0]}). "
      "As tabelas `distribuicao_dividendos*` e `capital_social_desdobramento*` não existem nos zips de 2024–2026 e quase não têm linhas em 2023.")
    A("")
    ev_t = _q(con, "SELECT tipo_norm, COUNT(*), SUM(razao_consistente=0), SUM(razao_total IS NULL) FROM v_evento_acoes_unico GROUP BY 1 ORDER BY 2 DESC")
    A("Eventos únicos por tipo: " + "; ".join(f"{t}: {n} ({inc} com razão incoerente com o tipo, {sr} sem razão calculável)" for t, n, inc, sr in ev_t) + ".")
    A("")
    A("**IPE, por ano de entrega.** `RE/RC` = reapresentação espontânea / por exigência; `sem protocolo` = `Protocolo_Entrega` vazio (todo o IPE até 2014 e parte do 2015; o número do protocolo vem do link).")
    A("")
    rows = []
    for y, n, emp, fr, re_, sp in _q(con, """SELECT substr(dt_entrega,1,4), COUNT(*), COUNT(DISTINCT cd_cvm), SUM(fato_relevante), SUM(reapresentacao),
                                             SUM(protocolo IS NULL) FROM ipe GROUP BY 1 ORDER BY 1"""):
        rows.append((y, n, emp, fr, re_, sp))
    L.extend(_tab(["ano", "linhas", "empresas", "fatos relevantes", "RE/RC", "sem protocolo"], rows, ["l"] + ["r"] * 5))
    A("")
    A(f"Duplicatas exatas removidas no IPE: {meta.get('ipe_duplicatas_exatas_removidas')}. "
      f"Linhas cuja entrega mais antiga no mesmo protocolo é anterior à própria linha (reapresentação com `disponivel_em` recuado): {meta.get('ipe_linhas_com_entrega_anterior_no_mesmo_protocolo')}.")
    A("")
    emp_tot = _q(con, "SELECT COUNT(*) FROM empresa")[0][0]
    A("**Cobertura do cadastro** (empresas do `cad_cia_aberta.csv` presentes em cada fonte): " +
      "; ".join(f"{nome}: {_q(con, sql)[0][0]} ({_pct(_q(con, sql)[0][0], emp_tot)})" for nome, sql in (
          ("FCA com conteúdo", "SELECT COUNT(DISTINCT cd_cvm) FROM fca_geral WHERE cd_cvm IN (SELECT cd_cvm FROM empresa)"),
          ("FRE", "SELECT COUNT(DISTINCT cd_cvm) FROM fre_documento WHERE cd_cvm IN (SELECT cd_cvm FROM empresa)"),
          ("IPE", "SELECT COUNT(DISTINCT cd_cvm) FROM ipe WHERE cd_cvm IN (SELECT cd_cvm FROM empresa)"),
          ("com ticker", "SELECT COUNT(DISTINCT cd_cvm) FROM ticker_intervalo"))) + f". Total no cadastro: {emp_tot}.")
    A("")

    # ---------------------------------------------------------------- 2.1 tesouraria
    A("### 2.1 Tesouraria (`fre_tesouraria`, `v_tesouraria_fim_exercicio`)")
    A("")
    A("Fonte: `valor_mobiliario_tesouraria_movimentacao` (só `Valor_Mobiliario` = Ações; presente nos FRE 2010–2023, ausente em 2024–2026). "
      "Cada FRE traz os três últimos exercícios sociais por classe, então o mesmo exercício aparece em até três FRE; vale a regra geral "
      "(`disponivel_em` = menor `DT_RECEB` entre os documentos com o registro idêntico). Quando versões discordam sobre o saldo de um exercício passado, "
      "cada uma fica como linha própria com a sua data; a view `v_tesouraria_fim_exercicio` devolve uma linha por versão distinta "
      "(`versao_n`, `n_versoes`, `qtd_final_diverge`) e `classe_norm` segue `fre_capital` (ON, PN, PNA, PNB…). "
      "`classe_norm` vazia: especie da ação em branco no arquivo.")
    A("")
    rows = []
    for y, docs, emp in _q(con, "SELECT substr(dt_refer,1,4), COUNT(*), COUNT(DISTINCT cd_cvm) FROM fre_documento GROUP BY 1 ORDER BY 1"):
        r = _q(con, """SELECT COUNT(*), COUNT(DISTINCT id_doc), COUNT(DISTINCT cd_cvm), COUNT(DISTINCT cd_cvm || CASE WHEN qtd_final > 0 THEN 'p' ELSE '0' END),
                              SUM(cadeia_ok = 0), MIN(dt_fim_exercicio), MAX(dt_fim_exercicio)
                       FROM fre_tesouraria WHERE substr(dt_refer,1,4)=?""", y)[0]
        pos_ = _q(con, "SELECT COUNT(DISTINCT cd_cvm) FROM fre_tesouraria WHERE substr(dt_refer,1,4)=? AND qtd_final > 0", y)[0][0]
        pl = _q(con, "SELECT COUNT(*) FROM fre_tesouraria_posicao WHERE substr(dt_refer,1,4)=?", y)[0][0]
        rows.append((y, docs, emp, r[0], r[1], r[2], pos_, r[4] or 0, f"{(r[5] or '')[:4]}–{(r[6] or '')[:4]}" if r[0] else "", pl))
    L.extend(_tab(["ano ref.", "docs FRE", "empresas FRE", "linhas", "docs c/ linhas", "empresas c/ linhas", "empresas c/ saldo > 0",
                   "cadeia ≠", "exercícios", "linhas posição"], rows, ["l"] + ["r"] * 8 + ["r"]))
    A("")
    A("Linhas ausentes não significam tesouraria zero: o arquivo só traz classes com movimento ou saldo informado, e o FRE de uma empresa sem linhas "
      "pode simplesmente não ter preenchido o item. Para N, tratar a ausência como “sem informação”, não como zero.")
    A("")
    tot = _q(con, """SELECT COUNT(*), SUM(primeira_obs), SUM(cadeia_ok = 1), SUM(cadeia_ok = 0), SUM(cadeia_ok IS NULL),
                            COUNT(DISTINCT cd_cvm), SUM(classe_norm = '') FROM fre_tesouraria""")[0]
    vv = _q(con, "SELECT COUNT(*), SUM(qtd_final_diverge), COUNT(DISTINCT cd_cvm) FROM v_tesouraria_fim_exercicio")[0]
    nd = _q(con, """SELECT COUNT(*) FROM (SELECT 1 FROM v_tesouraria_fim_exercicio GROUP BY cd_cvm, dt_fim_exercicio, classe_norm, descricao
                    HAVING MAX(qtd_final_diverge) = 1)""")[0][0]
    A(f"Linhas: {tot[0]} ({tot[1]} registros únicos por `chave`), {tot[5]} empresas. **Cadeia** `Final = Inicial + Adquirida − Alienada − Cancelada` "
      f"(tolerância 0,5 ação): confere em {tot[2]}, falha em {tot[3]} (sinalizadas em `cadeia_ok = 0` e com `cadeia_dif`), não verificável em {tot[4]}. "
      f"A view tem {vv[0]} linhas ({vv[2]} empresas).")
    A("")
    # exemplos de tesouraria material: soma das classes (menos "Units") do primeiro documento que informa o exercicio / capital integralizado
    # (linha de capital_social do mesmo documento, com a aprovacao mais recente ate o fim do exercicio)
    mat = _q(con, """WITH s AS (SELECT cd_cvm, id_doc, dt_fim_exercicio AS fim, MIN(dt_receb) AS rec, SUM(qtd_final) AS tes
                                  FROM fre_tesouraria WHERE descricao != 'Units' AND dt_fim_exercicio >= '2018-12-31' GROUP BY cd_cvm, id_doc, dt_fim_exercicio),
                          p AS (SELECT s.*, ROW_NUMBER() OVER (PARTITION BY cd_cvm, fim ORDER BY rec, id_doc) AS rn FROM s),
                          j AS (SELECT p.*, (SELECT c.qtd_total FROM fre_capital_total c WHERE c.id_doc = p.id_doc AND c.tipo_capital = 'Capital Integralizado'
                                              AND c.dt_aprovacao <= p.fim AND c.qtd_total > 0 ORDER BY c.dt_aprovacao DESC LIMIT 1) AS cap
                                FROM p WHERE rn = 1)
                     SELECT COUNT(*), SUM(cap IS NULL), SUM(tes / cap > 1), SUM(tes / cap > 0.02 AND tes / cap <= 1) FROM j""")[0]
    A(f"Versões que discordam sobre o saldo final de um exercício passado: {nd} chaves (empresa, exercício, classe), cada versão com a sua `disponivel_em`. Material (> 2% do capital integralizado, exercícios encerrados desde 2018, primeira versão disponível): "
      f"{mat[3] or 0} de {mat[0]} empresa-exercícios; {mat[1] or 0} sem capital integralizado comparável no mesmo FRE; {mat[2] or 0} com tesouraria acima do capital (inconsistência de quantidade ou de escala).")
    A("")
    exs = _q(con, """WITH s AS (SELECT cd_cvm, id_doc, dt_fim_exercicio AS fim, MIN(dt_receb) AS rec, SUM(qtd_final) AS tes
                                FROM fre_tesouraria WHERE descricao != 'Units' AND dt_fim_exercicio >= '2018-12-31' GROUP BY cd_cvm, id_doc, dt_fim_exercicio),
                        p AS (SELECT s.*, ROW_NUMBER() OVER (PARTITION BY cd_cvm, fim ORDER BY rec, id_doc) AS rn FROM s),
                        j AS (SELECT p.*, (SELECT c.qtd_total FROM fre_capital_total c WHERE c.id_doc = p.id_doc AND c.tipo_capital = 'Capital Integralizado'
                                            AND c.dt_aprovacao <= p.fim AND c.qtd_total > 0 ORDER BY c.dt_aprovacao DESC LIMIT 1) AS cap
                              FROM p WHERE rn = 1),
                        k AS (SELECT j.*, ROW_NUMBER() OVER (PARTITION BY cd_cvm ORDER BY tes / cap DESC) AS rk FROM j
                              WHERE cap IS NOT NULL AND tes / cap > 0.02 AND tes / cap <= 0.3)
                   SELECT e.denom_social, k.fim, k.tes, k.cap, 100.0 * k.tes / k.cap, k.rec FROM k JOIN empresa e USING(cd_cvm)
                   WHERE rk = 1 ORDER BY k.tes / k.cap DESC LIMIT 3""")
    A("Exemplos de tesouraria material (maior razão por empresa, até 30%):")
    A("")
    L.extend(_tab(["empresa", "exercício", "ações em tesouraria", "capital integralizado (ações)", "razão", "disponível em"],
                  [(n_, f_, f"{int(te):,}".replace(",", "."), f"{int(cp):,}".replace(",", "."), f"{rz:.1f}%".replace(".", ","), rc) for n_, f_, te, cp, rz, rc in exs],
                  ["l", "l", "r", "r", "r", "l"]))
    A("")
    pp = _q(con, """SELECT COUNT(DISTINCT id_doc), SUM(quantidade > 0) FROM fre_tesouraria_posicao""")[0]
    sem = _q(con, """SELECT COUNT(DISTINCT p.id_doc), COUNT(DISTINCT p.cd_cvm) FROM fre_tesouraria_posicao p
                     WHERE p.quantidade > 0 AND NOT EXISTS (SELECT 1 FROM fre_tesouraria f WHERE f.id_doc = p.id_doc)""")[0]
    cls = _q(con, """SELECT COUNT(*) FROM (SELECT DISTINCT p.id_doc, p.classe_norm FROM fre_tesouraria_posicao p
                     WHERE p.quantidade > 0 AND EXISTS (SELECT 1 FROM fre_tesouraria f WHERE f.id_doc = p.id_doc)
                     AND NOT EXISTS (SELECT 1 FROM fre_tesouraria f WHERE f.id_doc = p.id_doc AND f.classe_norm = p.classe_norm))""")[0][0]
    A(f"**`..._tesouraria_ultimo_exercicio`** (FRE ref. 2010–2016, {pp[0]} documentos, posição por lote com `Data_Aquisicao`, sem data de referência explícita) "
      f"foi incluída em `fre_tesouraria_posicao` porque acrescenta cobertura que a movimentação não tem: {sem[0]} documentos de {sem[1]} empresas com posição > 0 "
      f"e nenhuma linha de movimentação, e {cls} pares (documento, classe) com posição > 0 sem a classe na movimentação. Onde ambas existem, a soma dos lotes "
      "nem sempre bate com o saldo final do último exercício (a posição não tem data de referência), então não deve ser misturada com `fre_tesouraria` sem checagem.")
    A("")

    # ---------------------------------------------------------------- 3. versoes e datas
    A("## 3. Versões e datas: como aparecem e a regra de disponibilidade")
    A("")
    A("**Estrutura.** Os índices (`fca_cia_aberta_AAAA.csv`, `fre_cia_aberta_AAAA.csv`) trazem uma linha por documento entregue: `ID_DOC`, `DT_REFER`, `VERSAO`, `DT_RECEB`. "
      "No FCA, `DT_REFER` é sempre `AAAA-01-01` (referência nominal do ano); no FRE também, exceto uma minoria de datas pontuais (31/03, 30/06 etc.) e, desde a referência 2023, `AAAA-12-31`. "
      "Cada reenvio gera nova versão com novo `ID_DOC` e novo `DT_RECEB`. As subtabelas (`geral`, `valor_mobiliario`, tabelas do FRE) carregam o `ID_Documento` e só existem para a versão mais recente.")
    A("")
    r = _q(con, """SELECT COUNT(*), AVG(n_versoes_ref), MAX(n_versoes_ref), SUM(n_versoes_ref>1) FROM
                   (SELECT cd_cvm, dt_refer, MAX(n_versoes_ref) n_versoes_ref FROM fca_documento GROUP BY 1,2)""")[0]
    r2 = _q(con, """SELECT COUNT(*), AVG(n_versoes_ref), MAX(n_versoes_ref), SUM(n_versoes_ref>1) FROM
                   (SELECT cd_cvm, dt_refer, MAX(n_versoes_ref) n_versoes_ref FROM fre_documento GROUP BY 1,2)""")[0]
    A(f"- FCA: {r[0]} pares (empresa, referência); {_pct(r[3], r[0])} têm mais de uma versão (média {r[1]:.1f}, máximo {r[2]}).")
    A(f"- FRE: {r2[0]} pares; {_pct(r2[3], r2[0])} têm mais de uma versão (média {r2[1]:.1f}, máximo {r2[2]}).")
    A("")
    lag_fca = [x[0] for x in _q(con, """SELECT julianday(g.dt_receb)-julianday(d.primeira_receb_ref) FROM fca_geral g JOIN fca_documento d USING(id_doc)""")]
    lag_fre = [x[0] for x in _q(con, """SELECT julianday(c.dt_receb)-julianday(d.primeira_receb_ref) FROM controle_resumo c JOIN fre_documento d USING(id_doc)""")]
    q1, q2 = _quantis(lag_fca), _quantis(lag_fre)
    A("**Defasagem entre a primeira versão e a versão com conteúdo** (dias; o conteúdo só vale a partir da segunda data):")
    A("")
    L.extend(_tab(["documento", "n", "mediana", "p90", "p99", "máximo", "> 180 dias", "> 365 dias"], [
        ("FCA (`geral`)", len(lag_fca), *[int(x) for x in q1], _pct(sum(1 for x in lag_fca if x > 180), len(lag_fca)), _pct(sum(1 for x in lag_fca if x > 365), len(lag_fca))),
        ("FRE (posição acionária)", len(lag_fre), *[int(x) for x in q2], _pct(sum(1 for x in lag_fre if x > 180), len(lag_fre)), _pct(sum(1 for x in lag_fre if x > 365), len(lag_fre))),
    ], ["l"] + ["r"] * 7))
    A("")
    ex = _q(con, """SELECT d.cd_cvm, d.dt_refer, d.versao, d.primeira_receb_ref, d.dt_receb FROM fca_geral g JOIN fca_documento d USING(id_doc)
                    ORDER BY julianday(d.dt_receb)-julianday(d.primeira_receb_ref) DESC LIMIT 3""")
    A("Maiores defasagens no FCA (cd_cvm, referência, versão final, primeira recepção → recepção final): " +
      "; ".join(f"{a}, {b[:4]}, v{c}, {d} → {e}" for a, b, c, d, e in ex) + ".")
    A("")
    nobs = _q(con, "SELECT SUM(obsoleto_na_chegada), COUNT(*) FROM fca_documento WHERE tem_geral=1")[0]
    nobs2 = _q(con, "SELECT SUM(obsoleto_na_chegada), COUNT(*) FROM fre_documento")[0]
    A(f"**Documento obsoleto na chegada** (`obsoleto_na_chegada=1`): a empresa já tinha recebido, até o dia do recebimento, um documento com `DT_REFER` posterior. "
      f"Isso ocorre quando a versão final de uma referência antiga é reenviada depois da referência seguinte ({nobs[0]} de {nobs[1]} documentos FCA com conteúdo; {nobs2[0]} de {nobs2[1]} documentos FRE). "
      "Esses documentos ficam fora de `fca_geral_pit`, `setor_pit`, `sit_emissor_pit` e dos intervalos de ticker (descreveriam um estado anterior ao já conhecido).")
    A("")
    A("**Regra de disponibilidade adotada**")
    A("")
    A("- FCA/FRE: `disponivel_em` = `DT_RECEB` do documento (`ID_Documento`) em que a linha está. Nunca se atribui à linha o `DT_RECEB` de outra versão do mesmo (empresa, referência).")
    A("- FRE, registros repetidos (o mesmo desdobramento, pagamento, capital ou exercício reaparece em FRE de anos seguintes): `disponivel_em` = menor `DT_RECEB` entre os documentos observados que contêm o registro idêntico (`chave`); a linha de `primeira_obs=1` é a que o originou. Datas de conteúdo (`data_aprovacao`, `dt_pagamento`, `dt_composicao`) são datas do fato, não de disponibilidade.")
    A("- IPE: `disponivel_em` = menor `Data_Entrega` entre as linhas do mesmo protocolo. `Data_Referencia` é a data do ato (para assembleias, pode ser futura: "
      f"{_q(con, 'SELECT COUNT(*) FROM ipe WHERE dt_ref>dt_entrega')[0][0]} linhas têm referência posterior à entrega) e não serve de disponibilidade. Reapresentações (RE/RC) carregam a data da reentrega; a entrega original, quando fora das linhas, é desconhecida e a data da reentrega é o limite conservador.")
    A("- Cadastro (`empresa`): `DT_CANCEL`/`MOTIVO_CANCEL` conhecidos a partir de `DT_CANCEL` (`saida_disponivel_em`); o arquivo não traz data de publicação separada. Demais campos de situação são do retrato.")
    A("- Todas as datas têm granularidade de dia. O consumidor deve usar um valor apenas em datas **estritamente posteriores** a `disponivel_em` (D+1).")
    A("- Consequência prática: o que o FCA/FRE de uma referência diz só entra no modelo na data da versão final. Em compensação, o estado “corrente” em t é o do documento não obsoleto de maior `DT_REFER` recebido até t (é o que `fca_geral_pit` entrega).")
    A("")

    # ---------------------------------------------------------------- 4. tickers
    A("## 4. Tickers e empresas")
    A("")
    r = _q(con, """SELECT COUNT(*), COUNT(DISTINCT ticker), COUNT(DISTINCT cd_cvm) FROM ticker_intervalo""")[0]
    A(f"`ticker_intervalo`: {r[0]} intervalos, {r[1]} tickers, {r[2]} empresas, todos a partir de FCA com referência ≥ 2018. "
      "Só entram títulos de capital (ON, PN, unit, certificado de depósito, BDR, bônus) com ticker em formato `AAAA9`, `AAAA99` ou com sufixo de letra; "
      "tickers de debêntures e outros ficam só em `listagem`.")
    A("")
    fim = _q(con, "SELECT fim_fonte, COUNT(*), SUM(fim_incerto) FROM ticker_intervalo GROUP BY 1 ORDER BY 2 DESC")
    A("Como termina cada intervalo: " + "; ".join(f"{f}: {n}" + (f" ({u} só pelo último documento da empresa)" if u else "") for f, n, u in fim) +
      ". `ausencia` = o primeiro documento (não obsoleto, com tickers) que deixa de listá-lo; `cancelamento` = último documento lista o ticker e a empresa foi cancelada (`DT_CANCEL`).")
    A("")
    vf = _q(con, "SELECT valido_de_fonte, COUNT(*) FROM ticker_intervalo GROUP BY 1")
    nl = _q(con, "SELECT COUNT(*) FROM ticker_intervalo WHERE n_lacunas>0")[0][0]
    A("Início da validade (`valido_de`): " + "; ".join(f"{f}: {n}" for f, n in vf) +
      f". Datas de início 1977-07-20 (padrão do cadastro) e 1º de janeiro foram descartadas como placeholder e substituídas por `conhecido_desde`. "
      f"{nl} intervalos têm lacunas de 1–2 documentos preenchidas (ex.: o FCA 2020 e 2021 da Eletrobras omitem a linha da ON; ELET3 segue listada depois).")
    A("")
    A("**Duas datas por intervalo, para não confundir identidade com conhecimento:** `valido_de`/`fim_provavel` dizem o período que o mapeamento descreve (declarado pela companhia, ou limitado pelos documentos); "
      "`conhecido_desde`/`fim_conhecido_em` dizem quando o modelo passa a saber disso (DT_RECEB). Em t, usar o mapeamento só se `conhecido_desde < t` e tratar o ticker como ativo até `fim_conhecido_em`.")
    A("")
    nc = _q(con, "SELECT COUNT(*) FROM ticker_conflito")[0][0]
    A(f"**Conflitos ticker → empresa:** {nc} casos de um mesmo ticker (em formato válido) associado a duas empresas com intervalos sobrepostos"
      + (" (tabela `ticker_conflito`)." if nc else "."))
    if nc:
        for r in _q(con, "SELECT tipo, COUNT(*), SUM(sobreposicao_estrita) FROM ticker_conflito GROUP BY 1"):
            A(f"  - {r[0]}: {r[1]} ({r[2]} também na versão estrita)")
        for r in _q(con, "SELECT ticker, cd_cvm_a, cd_cvm_b, ini_a, fim_a, ini_b, fim_b FROM ticker_conflito LIMIT 8"):
            A(f"  - {r[0]}: {r[1]} [{r[3]}..{r[4]}] × {r[2]} [{r[5]}..{r[6]}]")
    cols = _q(con, """SELECT UPPER(REPLACE(ticker_raw,' ','')) t, GROUP_CONCAT(DISTINCT cd_cvm) c, COUNT(DISTINCT cd_cvm) n FROM listagem
                      WHERE ticker_raw IS NOT NULL GROUP BY t HAVING n>1 ORDER BY n DESC""")
    A("Colisões entre empresas só aparecem em valores que não são tickers (placeholders digitados no campo): " +
      ", ".join(f"`{t}` ({n} empresas)" for t, c, n in cols[:8]) + ". "
      f"{_q(con, 'SELECT COUNT(*) FROM listagem WHERE ticker_formato=?', 'invalido')[0][0]} linhas têm ticker em formato inválido e ficam com `ticker` nulo e `ticker_raw` preservado.")
    inv = Counter()
    for raw, cd, tt in _q(con, "SELECT ticker_raw, cd_cvm, tipo_titulo FROM listagem WHERE ticker_formato='invalido'"):
        r_ = (raw or "").strip()
        if r_.lstrip("0") == str(cd) or r_ == str(cd):
            inv["código CVM digitado no campo"] += 1
        elif r_.replace(".", "").replace(",", "").replace("-", "").replace(" ", "").isdigit():
            inv["número (outro)"] += 1
        else:
            inv["texto (placeholder ou erro)"] += 1
    A("Formato inválido por tipo de erro: " + "; ".join(f"{k}: {n}" for k, n in inv.most_common()) +
      ". Não é possível recuperar o ticker nesses casos a partir dos dados da CVM (ex.: a CSN aparece com `4030`, que é o seu CD_CVM).")
    A("")
    A("**Mudança de ticker na mesma empresa** (não é conflito): " +
      "; ".join(f"cd {c}: " + ", ".join(t) for c, t in _mudancas(con)) + ".")
    A("")
    A("**Reuso de ticker antes de 2018 não é observável nestes dados:** sem ticker nos FCA 2010–2017, um ticker de uma empresa cancelada em 2014 e reutilizado por outra em 2020 aparece só para a segunda, com `valido_de` no início declarado dela (ou em `conhecido_desde`). "
      "Para datas anteriores a `valido_de` o ticker fica sem empresa, o que evita o mapeamento errado, mas deixa a janela sem cobertura; ela precisa ser fechada com outra fonte (COTAHIST/ISIN), fora do escopo desta base.")
    A("")
    # empresas sem ticker
    sem = _q(con, """SELECT COUNT(*), SUM(sit='ATIVO'), SUM(sit='CANCELADA') FROM empresa
                     WHERE tp_merc LIKE '%BOLSA%' AND cd_cvm NOT IN (SELECT cd_cvm FROM ticker_intervalo)""")[0]
    tot_b = _q(con, "SELECT COUNT(*), SUM(sit='ATIVO'), SUM(sit='CANCELADA') FROM empresa WHERE tp_merc LIKE '%BOLSA%'")[0]
    A(f"**Empresas sem ticker.** Do cadastro, {tot_b[0]} têm `TP_MERC` com BOLSA ({tot_b[1]} ativas, {tot_b[2]} canceladas); {sem[0]} delas sem nenhum ticker em `ticker_intervalo` "
      f"({sem[1]} ativas, {sem[2]} canceladas). As canceladas antes de 2018 não têm FCA com ticker por construção. ")
    ativas = _q(con, """SELECT e.cd_cvm, e.denom_social, e.tp_merc FROM empresa e WHERE e.sit='ATIVO' AND e.tp_merc LIKE '%BOLSA%'
                        AND e.cd_cvm NOT IN (SELECT cd_cvm FROM ticker_intervalo) ORDER BY e.cd_cvm LIMIT 8""")
    if ativas:
        A("  Ativas em bolsa sem ticker (amostra): " + "; ".join(f"{c} {n[:40]}" for c, n, _ in ativas) + ".")
    com_acao_sem_tk = _q(con, """SELECT COUNT(DISTINCT cd_cvm) FROM listagem WHERE equity_like=1 AND tipo_titulo IN ('ON','PN','UNIT','CDVM') AND dt_refer>='2018-01-01'
                                 AND mercado='BOLSA' AND cd_cvm NOT IN (SELECT cd_cvm FROM ticker_intervalo)""")[0][0]
    A(f"  Empresas com ação/unit em BOLSA em FCA ≥ 2018 e nenhum ticker válido: {com_acao_sem_tk} (campo vazio ou fora do formato).")
    nsl = _q(con, """SELECT COUNT(DISTINCT cd_cvm) FROM listagem WHERE equity_like=1 AND mercado='BOLSA' AND dt_refer<'2018-01-01'""")[0][0]
    A(f"  Empresas com título de capital em BOLSA em FCA < 2018 (sem ticker por layout): {nsl}.")
    A("")
    A("**Units.** Composição lida do texto livre `Composicao_BDR_Unit` (`unit_on`, `unit_pn`; `unit_parse` = ok | parcial | nao_parseado | vazio). ")
    u = _q(con, """SELECT unit_parse, COUNT(*) FROM listagem WHERE unit_provavel=1 AND dt_refer>='2018-01-01' GROUP BY 1 ORDER BY 2 DESC""")
    A("Linhas de unit provável (tipo UNIT/CDVM ou ticker terminado em 11) em FCA ≥ 2018: " + "; ".join(f"{k}: {n}" for k, n in u) +
      ". Sem composição no arquivo não há como derivá-la aqui (ex.: certificados de depósito sem texto). Exemplos lidos: " +
      "; ".join(f"{t} = {a} ON + {b} PN" for t, a, b in _q(con, """SELECT ticker, unit_on, unit_pn FROM ticker_intervalo WHERE ticker IN ('TAEE11','KLBN11','SANB11','BPAC11','ENGI11','ALUP11') ORDER BY ticker""")) + ".")
    A("")

    # ---------------------------------------------------------------- 5. saidas
    A("## 5. Saídas: `MOTIVO_CANCEL` e `DT_CANCEL`")
    A("")
    can = _q(con, "SELECT COUNT(*), SUM(dt_cancel IS NOT NULL), SUM(motivo_cancel IS NOT NULL) FROM empresa WHERE sit='CANCELADA'")[0]
    A(f"{can[0]} empresas canceladas: `DT_CANCEL` preenchida em {_pct(can[1], can[0])}; `MOTIVO_CANCEL` em {_pct(can[2], can[0])}. "
      f"Entre as demais ({_q(con, 'SELECT COUNT(*) FROM empresa WHERE sit<>?', 'CANCELADA')[0][0]}), nenhuma tem `DT_CANCEL` nem motivo.")
    A("")
    rows = _q(con, """SELECT COALESCE(motivo_cancel,'(vazio)'), COALESCE(motivo_cancel_grupo,''), COUNT(*), SUM(dt_cancel IS NOT NULL),
                      MIN(substr(dt_cancel,1,4)), MAX(substr(dt_cancel,1,4)) FROM empresa WHERE sit='CANCELADA'
                      GROUP BY 1,2 ORDER BY 3 DESC""")
    L.extend(_tab(["motivo", "grupo", "n", "com DT_CANCEL", "1º ano", "último ano"], rows, ["l", "l", "r", "r", "r", "r"]))
    A("")
    A("Os grupos (`motivo_cancel_grupo`) são só uma arrumação: VOLUNTARIO, OPA_CVM361, INCORPORACAO, DE_OFICIO, EXTINCAO_LIQUIDACAO_TRANSFORMACAO, NORMA_CVM_ANTIGA (03/78, 229/95 e enquadramentos), MIGRACAO_RES60. "
      "Mapeá-los para os cenários de saída da seção 3.6 da especificação é decisão do modelo (ver perguntas em aberto).")
    A("")
    ano = _q(con, """SELECT substr(dt_cancel,1,4), COUNT(*) FROM empresa WHERE sit='CANCELADA' AND dt_cancel>='2010' GROUP BY 1 ORDER BY 1""")
    A("Cancelamentos por ano desde 2010: " + ", ".join(f"{a}: {n}" for a, n in ano) + ".")
    A("")
    se = _q(con, """SELECT COALESCE(sit_emissor_norm,'(vazio)'), COUNT(*), SUM(sit='ATIVO'), SUM(sit='CANCELADA'), SUM(sit LIKE 'SUSPENSO%') FROM empresa GROUP BY 1 ORDER BY 2 DESC""")
    A("`SIT_EMISSOR` no retrato (com início em `dt_ini_sit_emissor`):")
    A("")
    L.extend(_tab(["situação do emissor", "n", "ativas", "canceladas", "suspensas"], se, ["l", "r", "r", "r", "r"]))
    A("")

    # ---------------------------------------------------------------- 6. cross-check
    A("## 6. Conferência com o banco do terminal (`pit_company`, `pit_listing`)")
    A("")
    L.extend(_conferencia(con, terminal_db))

    # ---------------------------------------------------------------- 7. anomalias
    A("## 7. Anomalias (com exemplos)")
    A("")
    an = _q(con, "SELECT tabela, tipo, n, exemplos FROM anomalia ORDER BY n DESC")
    rows = []
    for tab, tipo, n, ex in an:
        e = json.loads(ex)
        s_ex = "; ".join(f"{k}: {d}" for k, d in e[:2])
        rows.append((tab, tipo, n, s_ex.replace("|", "/")))
    L.extend(_tab(["tabela", "tipo", "n", "exemplos (chave: detalhe)"], rows, ["l", "l", "r", "l"]))
    A("")
    A("Notas:")
    A("- `controle` com somas acima de 100%: mede só controladores diretos (nível 0); os percentuais das linhas com `id_relacionado` são relativos ao acionista-pai, não à companhia (cadeia de controle).")
    A("- `fre_evento_acoes`: `razao_consistente=0` marca tipo incompatível com a razão (companhias preencheram antes/depois com erro ou de forma cumulativa; ex.: Banco Inter repete as quantidades originais no evento de 2021). Use a razão só com essa marca e confira com preços.")
    A("- IPE `dt_referencia_posterior_a_entrega`: esperado em avisos de assembleia (a data de referência é a da assembleia).")
    A("")
    ch = _quebra_cadeia(con)
    A(f"- Cadeia de quantidades de eventos: em {ch[0]} de {ch[1]} pares de eventos consecutivos da mesma empresa, o “antes” do evento seguinte não bate com o “depois” do anterior (total de ações).")
    A("")

    # ---------------------------------------------------------------- 8. verificacoes
    A("## 8. Verificações automáticas (build)")
    A("")
    v = _q(con, "SELECT nome, ok, detalhe FROM verificacao")
    falhas = [x for x in v if not x[1]]
    A(f"{len(v) - len(falhas)} de {len(v)} invariantes passam (tabela `verificacao`): disponivel_em igual ao DT_RECEB do documento de origem (FCA, listagem, controle); "
      "disponivel_em ≤ dt_receb nos registros repetidos do FRE; intervalos PIT sem sobreposição e sem documento obsoleto como origem; "
      "nenhum ticker de referência anterior a 2018; `conhecido_desde` nunca anterior ao primeiro documento que lista o ticker; "
      "IPE com disponivel_em ≤ dt_entrega e sem protocolo duplicado; nenhum recebimento no futuro; um registro por CD_CVM.")
    if falhas:
        A("")
        L.extend(_tab(["verificação", "detalhe"], [(n, d) for n, ok, d in falhas], ["l", "l"]))
    A("")

    # ---------------------------------------------------------------- 9. aberto
    A("## 9. Perguntas em aberto")
    A("")
    A("1. **Tickers 2010–2017.** Sem fonte na CVM para o ticker antes de 2018 (campo vazio no FCA). O ticker→empresa dessa janela, que inclui a amostra reservada, precisa vir de COTAHIST (código de papel e ISIN) ou de outra fonte, usando `listagem` (tipo, classe, segmento, datas de início) para validar.")
    A("2. **Defasagem das versões finais.** A regra conservadora joga o conteúdo de FCA/FRE para a data da versão final (mediana e cauda na seção 3). Se o modelo aceitar, para campos estáveis (setor), usar a recepção da primeira versão como limite superior de disponibilidade, é preciso decidir isso fora desta base: a base só garante o limite conservador.")
    A("3. **Grupos de `MOTIVO_CANCEL`** para os cenários de saída (3.6): onde ficam NORMA_CVM_ANTIGA (03/78, 229/95) e DE_OFICIO com OPA (361/02)?")
    A("4. **Eventos de ações do FRE terminam na referência 2022.** Para 2023+ a fonte é IPE/COTAHIST; esta base não parseia o texto dos fatos relevantes.")
    A("5. **Dividendos do FRE** são montantes em R$ por exercício/classe, sem valor por ação e sem data-com/data-ex; servem de conferência, não de série de proventos.")
    A("")

    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    con.close()


def _mudancas(con):
    r = _q(con, """SELECT cd_cvm, GROUP_CONCAT(ticker || ' (' || substr(conhecido_desde,1,4) || ')', ' → ') FROM
                   (SELECT * FROM ticker_intervalo WHERE tipos LIKE 'ON%' AND tipos NOT LIKE '%PN%' ORDER BY conhecido_desde)
                   GROUP BY cd_cvm HAVING COUNT(DISTINCT ticker)>1 ORDER BY cd_cvm LIMIT 6""")
    return [(c, [t]) for c, t in r]


def _quebra_cadeia(con):
    ev = defaultdict(list)
    for cd, da, ta, td in _q(con, "SELECT cd_cvm, data_aprovacao, total_antes, total_depois FROM v_evento_acoes_unico WHERE data_aprovacao IS NOT NULL ORDER BY cd_cvm, data_aprovacao"):
        ev[cd].append((da, ta, td))
    n = quebra = 0
    for cd, lst in ev.items():
        for i in range(1, len(lst)):
            a, b = lst[i - 1], lst[i]
            if a[2] and b[1]:
                n += 1
                if abs(a[2] - b[1]) > 0.5:
                    quebra += 1
    return quebra, n


def _conferencia(con, terminal_db):
    L = []
    A = L.append
    try:
        t = sqlite3.connect(f"file:{terminal_db}?mode=ro", uri=True)
    except sqlite3.Error as e:
        A(f"Banco do terminal indisponível ({e}).")
        return L
    pc = {int(r[0]): r for r in t.execute("SELECT cd_cvm, cnpj, name, trade_name, dt_reg, dt_cancel, reason, sit, tp_merc, categ, sector FROM pit_company")}
    pl = [(int(r[0]), r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8]) for r in t.execute(
        "SELECT cd_cvm, year, kind, pn_class, ticker, start, end, unit_on, unit_pn FROM pit_listing")]
    t.close()
    emp = {r[0]: r for r in _q(con, """SELECT cd_cvm, cnpj, denom_social, denom_comerc, dt_reg, dt_cancel, motivo_cancel, sit, tp_merc, categ_reg, setor_ativ FROM empresa""")}
    ambos = set(pc) & set(emp)
    A("**`pit_company` × `empresa`** (por CD_CVM)")
    A("")
    A(f"- Empresas: terminal {len(pc)}, base {len(emp)}, em ambos {len(ambos)}; só no terminal {len(set(pc) - set(emp))}; só na base {len(set(emp) - set(pc))}.")
    A("")

    def nz(x):
        return None if x in (None, "") else x

    def norm_tp(x):
        import unicodedata
        x = "".join(c for c in unicodedata.normalize("NFKD", x or "") if not unicodedata.combining(c)).upper().strip()
        return x.replace(" ", "_")

    def eq_tp(p, m):
        # o terminal guarda um valor só (ou vazio); a base guarda todos os mercados do CD_CVM, separados por |
        a_ = {norm_tp(x) for x in (p or "").split(",") if norm_tp(x)}
        b_ = {x for x in (m or "").split("|") if x}
        return a_ == b_
    campos = [("cnpj", 1, 1, None), ("nome (denom. social)", 2, 2, None), ("nome comercial", 3, 3, None), ("dt_reg", 4, 4, None),
              ("dt_cancel", 5, 5, None), ("motivo do cancelamento", 6, 6, None), ("situação", 7, 7, None), ("tp_merc", 8, 8, eq_tp),
              ("categoria", 9, 9, None), ("setor", 10, 10, None)]
    rows = []
    div_ex = {}
    for nome, ip, im, fn in campos:
        ok = 0
        for cd in ambos:
            a, b = pc[cd][ip], emp[cd][im]
            if (fn(a, b) if fn else nz(a) == nz(b)):
                ok += 1
            elif nome not in div_ex:
                div_ex[nome] = f"cd {cd}: terminal {str(a)[:40]!r} × base {str(b)[:40]!r}"
        rows.append((nome, f"{ok}/{len(ambos)}", _pct(ok, len(ambos)), div_ex.get(nome, "")))
    L.extend(_tab(["campo", "iguais", "taxa", "primeira divergência"], rows, ["l", "r", "r", "l"]))
    A("")

    # listagem
    def kind(tt, unit_prov):
        if tt in ("UNIT", "CDVM"):
            return "UNIT"
        if tt.startswith("ON"):
            return "ON"
        if tt.startswith("PN"):
            return "PN"
        return None
    mine = defaultdict(list)
    for r in _q(con, """SELECT cd_cvm, CAST(substr(dt_refer,1,4) AS INT), tipo_titulo, ticker, dt_ini_listagem, dt_ini_negociacao, unit_on, unit_pn, mercado, unit_provavel, equity_like
                        FROM listagem WHERE equity_like=1"""):
        k = kind(r[2], r[9])
        if k:
            mine[(r[0], r[1])].append((k,) + r)
    A("**`pit_listing` × `listagem`** (por empresa, ano de referência e tipo ON/PN/UNIT; anos 2013–2026 do terminal)")
    A("")
    cov = 0
    tk_ok = tk_n = 0
    st_ok = st_n = 0
    un_ok = un_n = 0
    ex_tk = ex_un = None
    por_ano = defaultdict(lambda: [0, 0])
    pit_keys = set()
    for cd, y, kd, pcl, tk, st, en, uon, upn in pl:
        pit_keys.add((cd, y, kd))
        rs = [r for r in mine.get((cd, y), []) if r[0] == kd]
        por_ano[y][1] += 1
        if rs:
            cov += 1
            por_ano[y][0] += 1
            if tk:
                tk_n += 1
                if tk.upper() in {r[4] for r in rs if r[4]}:
                    tk_ok += 1
                elif ex_tk is None:
                    ex_tk = f"cd {cd} {y} {kd}: terminal {tk} × base {sorted({r[4] for r in rs if r[4]})}"
            if st:
                st_n += 1
                if st in {r[5] for r in rs} | {r[6] for r in rs}:
                    st_ok += 1
            if uon is not None or upn is not None:
                un_n += 1
                if any((r[7], r[8]) == (None if uon is None else int(uon), None if upn is None else int(upn)) for r in rs):
                    un_ok += 1
                elif ex_un is None:
                    ex_un = f"cd {cd} {y}: terminal {uon}/{upn} × base {[(r[7], r[8]) for r in rs]}"
    A(f"- Linhas do terminal: {len(pl)}; encontradas na base (mesma empresa, ano e tipo): {cov} ({_pct(cov, len(pl))}).")
    A(f"- Ticker (apenas linhas do terminal com ticker, 2018+): igual a algum ticker da base: {tk_ok}/{tk_n} ({_pct(tk_ok, tk_n)})." + (f" Divergência: {ex_tk}." if ex_tk else ""))
    A(f"- Data de início do terminal igual a `Data_Inicio_Listagem` ou `Data_Inicio_Negociacao` da base: {st_ok}/{st_n} ({_pct(st_ok, st_n)}).")
    A(f"- Composição de unit (`unit_on`, `unit_pn`) igual: {un_ok}/{un_n} ({_pct(un_ok, un_n)})." + (f" Divergência: {ex_un}." if ex_un else ""))
    rev_ok = rev_n = 0
    rev_ex = []
    for (cd, y), rs in mine.items():
        if y < 2013:
            continue
        for r in rs:
            if r[9] != "BOLSA":
                continue
            rev_n += 1
            if (cd, y, r[0]) in pit_keys:
                rev_ok += 1
            elif len(rev_ex) < 3:
                rev_ex.append(f"cd {cd} {y} {r[0]} {r[4]}")
    A(f"- Sentido inverso (títulos de capital em BOLSA na base, 2013+, presentes no terminal por empresa-ano-tipo): {rev_ok}/{rev_n} ({_pct(rev_ok, rev_n)})."
      + (" Faltantes no terminal (amostra): " + "; ".join(rev_ex) + "." if rev_ex else ""))
    A("- Cobertura por ano do terminal na base: " + ", ".join(f"{y}: {a}/{b}" for y, (a, b) in sorted(por_ano.items())) + ".")
    A("")
    A("O `pit_listing` do terminal não tem ticker para 2013–2017: a lacuna é a mesma da base (ticker vazio no FCA). O terminal e a base concordam porque ambos leem o mesmo campo.")
    A("")
    return L
