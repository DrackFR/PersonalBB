"""Relatório da base de fundamentos CVM (chamado por cvm.py). Só estatísticas de cobertura e qualidade dos
fundamentos: nenhum retorno de mercado ou estatística de desempenho é calculado (amostra reservada jul/2012-mai/2018)."""
import collections
import datetime as dt
import json
import sqlite3

TOL_REL = 0.005
TOL_ABS = 1000.0  # R$ 1 mil


def _difere(a, b):
    if a is None or b is None:
        return None
    return abs(a - b) > max(TOL_REL * max(abs(a), abs(b)), TOL_ABS)


def _pct(n, d):
    return "—" if not d else "%.1f%%" % (100.0 * n / d)


def _tab(head, rows):
    out = ["| " + " | ".join(head) + " |", "|" + "|".join("---" for _ in head) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(x) for x in r) + " |")
    return "\n".join(out)


def _quant(xs, q):
    if not xs:
        return None
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))]


def gera(db, terminal, saida):
    con = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
    q = lambda s, a=(): con.execute(s, a).fetchall()
    L = []
    A = L.append
    gerado = q("SELECT v FROM meta WHERE k='gerado_em'")[0][0]
    A("# Base de fundamentos CVM (DFP/ITR 2010-2026)\n")
    A("Gerado em %s por `pipeline/cvm.py` (`python3 -I pipeline/cvm.py`). Base: `base/fundamentos.sqlite`. "
      "Só fundamentos: nenhum retorno ou estatística de desempenho é calculado aqui (amostra reservada jul/2012–mai/2018).\n" % gerado)

    # ---------------------------------------------------------------------------------- tabelas
    A("## 1. Tabelas\n")
    rows = []
    for t, desc in [("documento", "um por (cd_cvm, doc, dt_refer): versão guardada, DT_RECEB, exercício, base, plano"),
                    ("documento_versao", "todas as versões listadas no índice (com DT_RECEB); `numeros_no_arquivo`=1 só na guardada"),
                    ("item", "formato longo: documento × item × tipo_periodo (saldo/trimestre/acumulado/outro) × início × fim, em R$"),
                    ("comparativo", "colunas PENÚLTIMO (comparativos, já reapresentados); diagnóstico e TTM alternativo"),
                    ("item_outra_base", "fluxos do DFP consolidado também na base individual (mesma versão e DT_RECEB), "
                                        "só de empresas com algum ITR individual; parte FY do TTM na base do ITR"),
                    ("ttm", "12 meses; dt_disp = max DT_RECEB das partes; metodo dfp / itr_padrao / itr_comparativo; "
                            "basis = base única das partes"),
                    ("acoes", "composição do capital (ON, PN, total, tesouraria) por documento"),
                    ("parecer", "classificação do relatório do auditor por busca de texto")]:
        rows.append(("`%s`" % t, "{:,}".format(q("SELECT count(*) FROM %s" % t)[0][0]).replace(",", "."), desc))
    A(_tab(["tabela", "linhas", "conteúdo"], rows) + "\n")
    A("Regra de disponibilidade: um número vale a partir de `documento.dt_receb` (o DT_RECEB da versão cujos números "
      "estão guardados). Para o TTM, a partir de `ttm.dt_disp`. Na tabela `item`, use `tipo_periodo='acumulado'` para "
      "o acumulado do exercício (DFP: 12 meses), `'trimestre'` para os 3 meses do ITR (no 1º trimestre as duas "
      "coincidem e há as duas linhas) e `'saldo'` para o balanço.\n")

    # ---------------------------------------------------------------------------------- versões
    A("## 2. Versões e datas\n")
    A("**Achado:** o índice de cada zip (`*_cia_aberta_AAAA.csv`) lista **todas** as versões entregues de cada "
      "documento, cada uma com seu DT_RECEB e ID_DOC. Os arquivos de demonstrações (BPA/BPP/DRE/DFC/DVA), "
      "`composicao_capital` e `parecer` trazem **só a última versão** (conferido em todos os 33 zips: nenhuma chave "
      "com mais de uma versão nas demonstrações, e a versão presente é sempre a maior do índice). Os números das "
      "versões antigas não existem nesses arquivos (nem em `pit_fund`, que guarda as mesmas versões; ver seção 8). "
      "Consequência: cada documento entra com os números da última versão e o DT_RECEB dessa versão; nunca o da "
      "primeira. Quando houve reapresentação, o documento fica indisponível entre a 1ª entrega e a última "
      "(o modelo usa o documento anterior nesse intervalo), o que é conservador e sem olhar para o futuro.\n")
    rows = []
    for doc in ("DFP", "ITR"):
        for era, a, b in (("2010–2012", "2010", "2012-12-31"), ("2013–2018", "2013", "2018-12-31"),
                          ("2019–2026", "2019", "2026-12-31")):
            r = q("SELECT count(*), sum(n_versoes>1), sum(tem_numeros) FROM documento WHERE doc=? AND dt_refer>=? AND dt_refer<=?",
                  (doc, a, b))[0]
            lags = [x[0] for x in q("SELECT julianday(dt_receb)-julianday(dt_receb_v1) FROM documento WHERE doc=? AND "
                                    "n_versoes>1 AND dt_refer>=? AND dt_refer<=?", (doc, a, b))]
            atraso30 = sum(1 for x in lags if x > 30)
            rows.append((doc, era, r[0], "%d (%s)" % (r[1], _pct(r[1], r[0])),
                         "%s" % (int(_quant(lags, 0.5)) if lags else "—"), "%s" % (int(_quant(lags, 0.9)) if lags else "—"),
                         "%d (%s)" % (atraso30, _pct(atraso30, r[0]))))
    A(_tab(["doc", "dt_refer", "documentos", "com >1 versão", "dias 1ª→última (mediana)", "p90",
            "disponibilidade adiada >30 dias"], rows) + "\n")
    anom = q("SELECT count(*) FROM documento WHERE obs LIKE '%DT_RECEB da última versão%'")[0][0]
    rep = q("SELECT count(*) FROM documento WHERE obs LIKE '%versão repetida%'")[0][0]
    antes = q("SELECT count(*) FROM documento WHERE dt_receb < dt_refer")[0][0]
    ex = q("SELECT cd_cvm, doc, dt_refer, versao, dt_receb, dt_receb_v1 FROM documento WHERE obs LIKE '%DT_RECEB da última%' LIMIT 3")
    A("- DT_RECEB da última versão anterior ao de uma versão mais antiga: %d documentos (usado o maior DT_RECEB, "
      "conservador)%s. Versão repetida no índice: %d. DT_RECEB anterior ao DT_REFER: %d.\n" % (
          anom, (": " + "; ".join("%s %s %s v%s" % e[:4] for e in ex)) if ex else "", rep, antes))

    # ---------------------------------------------------------------------------------- cobertura por ano
    A("## 3. Cobertura por ano\n")
    rows = []
    for ano in range(2010, 2027):
        a, b = "%d-01-01" % ano, "%d-12-31" % ano
        r = {}
        for doc in ("DFP", "ITR"):
            r[doc] = q("SELECT count(*), sum(tem_numeros), count(DISTINCT CASE WHEN tem_numeros=1 THEN cd_cvm END), "
                       "sum(basis='con'), sum(basis='ind'), sum(tipo_plano='banco'), sum(tipo_plano='seguradora') "
                       "FROM documento WHERE doc=? AND dt_refer BETWEEN ? AND ?", (doc, a, b))[0]
        emp = q("SELECT count(DISTINCT cd_cvm) FROM documento WHERE tem_numeros=1 AND dt_refer BETWEEN ? AND ?", (a, b))[0][0]
        d, i = r["DFP"], r["ITR"]
        rows.append((ano, emp, "%s/%s" % (d[1] or 0, d[0]), "%s/%s" % (d[3] or 0, d[4] or 0),
                     "%s/%s" % (i[1] or 0, i[0]) if ano > 2010 else "sem ITR",
                     "%s/%s" % (i[3] or 0, i[4] or 0) if ano > 2010 else "—",
                     "%s/%s" % ((d[5] or 0) + (i[5] or 0), (d[6] or 0) + (i[6] or 0))))
    A(_tab(["ano (dt_refer)", "empresas com números", "DFP com números/índice", "DFP con/ind",
            "ITR com números/índice", "ITR con/ind", "docs banco/seguradora"], rows) + "\n")
    A("Documentos do índice sem números são, em geral, entregas sem demonstrações estruturadas (companhias em "
      "fase pré-operacional, canceladas ou sem formulário preenchido). Não há ITR de 2010 nos insumos: os TTM "
      "dos três primeiros trimestres de 2011 só existem pelo método `itr_comparativo` (seção 6).\n")

    # ---------------------------------------------------------------------------------- cobertura dos itens
    A("## 4. Cobertura dos itens\n")
    A("Percentual dos documentos com números que têm o item (acumulado para fluxos, saldo para balanço). "
      "Não financeiras = plano comercial; financeiras = planos de banco e seguradora.\n")
    itens_nf = ["receita", "lucro_bruto", "ebit", "desp_fin", "lucro_liq", "lucro_contr", "ativo_total", "caixa", "aplic_fin",
                "caixa_restrito", "divida_cp", "divida_lp", "pl_total", "pl_nc", "pl_contr", "intangivel", "da", "fco",
                "capex", "capex_contrato", "dividendos_pagos"]
    itens_fin = ["ativo_total", "pl_total", "pl_contr", "lucro_liq", "lucro_contr", "intangivel", "pdd", "dividendos_pagos"]
    grupos = [("DFP", "2010", "2012"), ("DFP", "2013", "2026"), ("ITR", "2011", "2012"), ("ITR", "2013", "2026")]
    cov = {}
    for (doc, a, b) in grupos:
        for fin in (0, 1):
            cond = "tipo_plano IN ('banco','seguradora')" if fin else "tipo_plano='comercial'"
            if fin:
                cond2 = cond.replace("IN ('banco','seguradora')", "='banco'")
            n = q("SELECT count(*) FROM documento WHERE tem_numeros=1 AND doc=? AND substr(dt_refer,1,4) BETWEEN ? AND ? AND "
                  + cond, (doc, a, b))[0][0]
            nb = q("SELECT count(*) FROM documento WHERE tem_numeros=1 AND doc=? AND substr(dt_refer,1,4) BETWEEN ? AND ? AND "
                   "tipo_plano='banco'", (doc, a, b))[0][0]
            for it, c in q("SELECT i.item, count(DISTINCT i.doc_id) FROM item i JOIN documento d ON d.id=i.doc_id WHERE "
                           "d.tem_numeros=1 AND d.doc=? AND substr(d.dt_refer,1,4) BETWEEN ? AND ? AND " + cond.replace("tipo_plano", "d.tipo_plano")
                           + " AND i.tipo_periodo IN ('acumulado','saldo') GROUP BY i.item", (doc, a, b)):
                cov[(doc, a, fin, it)] = (c, nb if it == "pdd" else n)
    rows = []
    for it in itens_nf:
        rows.append(["`%s`" % it] + [_pct(*cov.get((g[0], g[1], 0, it), (0, 0))) for g in grupos])
    A("**Não financeiras**\n")
    A(_tab(["item", "DFP 2010–12", "DFP 2013–26", "ITR 2011–12", "ITR 2013–26"], rows) + "\n")
    rows = []
    for it in itens_fin:
        rows.append(["`%s`" % it + (" (só bancos)" if it == "pdd" else "")] + [_pct(*cov.get((g[0], g[1], 1, it), (0, 0))) for g in grupos])
    A("**Bancos e seguradoras**\n")
    A(_tab(["item", "DFP 2010–12", "DFP 2013–26", "ITR 2011–12", "ITR 2013–26"], rows) + "\n")
    fonte_da = q("SELECT CASE WHEN ds_conta LIKE 'DVA%' THEN 'DVA' ELSE 'DFC' END, count(*) FROM item WHERE item='da' "
                 "AND tipo_periodo='acumulado' GROUP BY 1")
    contr = q("SELECT ds_conta LIKE 'sem divisão%', ds_conta LIKE 'individual%', count(*) FROM item WHERE item='lucro_contr' "
              "AND tipo_periodo='acumulado' GROUP BY 1,2")
    restr = q("SELECT count(*), sum(valor>0) FROM item WHERE item='caixa_restrito'")[0]
    contrato = q("SELECT count(*), sum(valor<0) FROM item WHERE item='capex_contrato' AND tipo_periodo='acumulado'")[0]
    pddf = q("SELECT ds_conta LIKE 'DFC%', count(*) FROM item WHERE item='pdd' AND tipo_periodo='acumulado' GROUP BY 1")
    A("- D&A por fonte (acumulado): %s. A DVA (7.04.01, valor absoluto) só é usada quando o DFC indireto não tem linha "
      "de depreciação/amortização (inclui todo DFC pelo método direto).\n" % ", ".join("%s %d" % x for x in fonte_da))
    A("- Lucro dos controladores: %s.\n" % ", ".join(
        "%s %d" % ("sem divisão no consolidado (= lucro)" if a else ("individual (= lucro)" if b else "linha 'atribuído a sócios da controladora'"), c)
        for a, b, c in contr))
    A("- Caixa restrito identificado (>0) em %d de %d saldos com caixa; capex em ativo de contrato/concessão (<0) em %d de %d "
      "acumulados.\n" % (restr[1] or 0, restr[0], contrato[1] or 0, contrato[0]))
    A("- PDD dos bancos: %s.\n" % ", ".join("%s %d" % ("DFC (ajuste, sinal invertido)" if a else "DRE", c) for a, c in pddf))
    mx = dict(q("SELECT doc, count(*) FROM documento WHERE obs LIKE '%capex inclui linha mista%' GROUP BY doc"))
    mx_l = q("SELECT count(*) FROM item i JOIN documento d ON d.id=i.doc_id WHERE i.item='capex' AND i.tipo_periodo='acumulado' "
             "AND d.obs LIKE '%capex inclui linha mista%'")[0][0]
    ind = dict(q("SELECT d.doc, count(*) FROM item i JOIN documento d ON d.id=i.doc_id WHERE i.item='capex_contrato' AND "
                 "i.tipo_periodo='acumulado' AND i.ds_conta LIKE '%indeniz%' GROUP BY d.doc"))
    ind_m = dict(q("SELECT doc, count(*) FROM documento WHERE obs LIKE '%capex_contrato inclui linha de ativo indeniz%' GROUP BY doc"))
    A("- Capex com linha mista (imobilizado/intangível + ativo de contrato, ativo financeiro ou infraestrutura em "
      "construção), mantida no capex e anotada em `obs`: DFP %d, ITR %d documentos (%d acumulados de capex). "
      "Ativo indenizável em `capex_contrato`: DFP %d, ITR %d documentos, dos quais DFP %d e ITR %d com a linha que também cita "
      "imobilizado/intangível (anotados em `obs`).\n" % (mx.get("DFP", 0), mx.get("ITR", 0), mx_l, ind.get("DFP", 0),
                                                         ind.get("ITR", 0), ind_m.get("DFP", 0), ind_m.get("ITR", 0)))

    # ---------------------------------------------------------------------------------- mapeamento
    A("## 5. Decisões de mapeamento\n")
    A("""O plano de contas da CVM (ENET, desde 2010) tem contas fixas até o 3º nível, mas a posição de algumas linhas
muda com o tipo de plano. Por isso cada item é localizado pela **descrição** (sem acento, minúsculas) dentro da
estrutura esperada, e o código e a descrição de origem ficam em `item.cd_conta`/`ds_conta` (soma de várias linhas:
códigos unidos por `+`). Escala: `ESCALA_MOEDA` MIL ×1000, UNIDADE ×1 (todas as linhas são em REAL). Só
`ORDEM_EXERC='ÚLTIMO'` entra em `item`; o PENÚLTIMO vai para `comparativo`.

**Base:** consolidado quando o BPA consolidado tem ativo total ≠ 0; senão individual (`documento.basis`). Uma só base
por documento, para não misturar perímetros; o TTM não combina partes de bases diferentes.

**Tipo de plano** (`documento.tipo_plano`), pela descrição da conta 3.01: "intermediação financeira" → banco
(inclui arrendamento mercantil e financeiras); "seguradora/resseguradora/previdência/capitalização/prêmios/receitas
das operações" → seguradora; o resto → comercial (inclui holdings de bancos/seguradoras como Itaúsa e BB
Seguridade quando usam o plano comercial). Sem DRE, usa o BPP (2.01 "passivos financeiros" → banco).
`documento.setor_cvm` traz o setor do cadastro atual da CVM (`cad_cia_aberta.csv`, retrato de hoje, não
point-in-time) para conferência.

| item | regra (comercial) | bancos / seguradoras |
|---|---|---|
| `receita` | 3.01 | seguradora: 3.01 (receitas das operações); bancos: não extraída |
| `lucro_bruto` | 3.03 "resultado bruto" | seguradora: 3.03 |
| `ebit` | linha de 2º nível "resultado antes do resultado financeiro e dos tributos" (3.05; 3.07 nas seguradoras) | bancos: não existe |
| `desp_fin` | filho "despesas financeiras" da linha "resultado financeiro" (3.06.02; 3.08.02 nas seguradoras) | — |
| `lucro_liq` | última linha de 2º nível "lucro/prejuízo (líquido) (consolidado) do período/exercício", excluindo "antes", "continuadas", "participações": 3.11 (comercial), 3.09 ou 3.11 (bancos, conforme o leiaute), 3.13 (seguradoras) | idem |
| `lucro_contr` | filho "atribuído a sócios da (empresa) controladora" do lucro; no individual, e no consolidado sem divisão, = lucro (anotado em `ds_conta`) | idem |
| `ativo_total` | 1 | 1 |
| `caixa`, `aplic_fin` | 1.01.01 e 1.01.02 sob "ativo circulante" | bancos: não extraídos |
| `caixa_restrito` | soma das linhas mais altas, dentro de 1.01.01 e 1.01.02 (inclusive), cuja descrição tem "restrit" ou "vinculad"; 0 quando não há (anotado) | — |
| `divida_cp`, `divida_lp` | 2.01.04 e 2.02.01 com descrição de empréstimos/financiamentos/debêntures sob passivo circulante/não circulante | bancos: não extraídas |
| `pl_total` | linha de 2º nível "patrimônio líquido…" (2.03; bancos 2.07 ou 2.08) | idem |
| `pl_nc` | filho "não controladores" do PL; 0 quando não há (anotado) | idem |
| `pl_contr` | filho "atribuído ao controlador" se existir (leiaute novo dos bancos, 2.07.01); senão PL − não controladores | idem |
| `intangivel` | linha mais rasa de 2º/3º nível do ativo começando por "intangível" (1.02.04; bancos 1.07/1.08) | idem |
| `da` | soma das linhas mais altas de 6.01.01.* com depreciação/amortização/exaustão, excluindo as amortizações financeiras e as de deságio/prêmio: custo de captação, juros, empréstimos, financiamentos, debêntures, AVP, variação monetária, **custos de transação**, **despesa(s) antecipada(s)** (singular e plural), **deságio** (inclusive linhas "ágio e deságio") e **prêmio** (de emissão/de risco); linha só de "amortização de ágio", sem deságio, continua na D&A; sem linha (ou DFC direto) → DVA 7.04.01 | idem |
| `fco` | 6.01 (indireto, ou direto se não houver indireto) | idem |
| `capex` | soma das linhas mais altas de 6.02.* com imobilizado/intangível/ativo fixo/permanente/bens do ativo e valor ≤ 0, excluindo venda/alienação/baixa/recebimento/resgate/indenização e as linhas de ativo indenizável (vão para `capex_contrato`); **linha mista** que cita imobilizado/intangível e também ativo de contrato, ativo financeiro ou infraestrutura em construção **fica no capex** (contém intangível; mais capex é a escolha conservadora) e é anotada em `documento.obs`; sem linha → ausente (inconclusivo); DFC sem a linha-subtotal 6.02 → ausente e anotado em `obs` | idem |
| `capex_contrato` | à parte: saídas em 6.02.* para ativo de contrato / ativo financeiro de concessão / infraestrutura (CPC 47, ICPC 01) sem imobilizado/intangível na descrição, e **toda saída para ativo (financeiro) indenizável da concessão**, mesmo quando a linha também cita imobilizado/intangível (anotada em `obs`); excluídas baixa/venda/recebimento; **não** somado ao capex | — |
| `dividendos_pagos` | soma das saídas em 6.03.* com dividendos/juros sobre capital próprio/JCP, excluindo recebidos e não controladores; 0 quando há DFC sem linha; DFC sem a linha-subtotal 6.03 → ausente e anotado em `obs` | idem |
| `dividendos_pagos_nc` | idem, só as linhas de não controladores | idem |
| `pdd` | — | bancos: soma das linhas mais altas (3º nível ou abaixo) da DRE cuja descrição tem um termo de perda/provisão (provisão, "prov.", perda, impairment, inadimplência, redução ao valor recuperável) seguido de um objeto de crédito (crédito, "cred.", empréstimos, liquidação duvidosa, devedores, arrendamento mercantil, ativos financeiros), além das formas já aceitas (PDD, PCLD, perda esperada, risco de crédito); excluídas: recuperação de créditos baixados, linhas só de reversão ou recuperação (começam por "reversão"/"rev."/"recuperação"; "provisão/reversão" e "reversão/provisão" são líquidas e ficam), ganhos/perdas de mercado, perdas de demais/outros ativos ou instrumentos (não crédito), tributos, juros, sinistros, créditos vinculados (FCVS); sem linha só de crédito, aceita a linha que junta perdas de crédito e sinistros; sinal da DRE (despesa < 0); sem linha na DRE → mesma regra no ajuste do DFC 6.01.01.*, com sinal invertido; sem linha em nenhum → ausente, com o motivo em `obs` |

**Eras.** 2010–2012 e 2013+ usam o mesmo plano ENET para as não financeiras (o 2010 já é IFRS/CPC); as diferenças
relevantes são nos bancos: em 2010–2021 o leiaute IFRS (1.03 empréstimos e recebíveis, PL em 2.08, lucro em 3.09) e,
a partir de 2022, convive com o leiaute novo (PL em 2.07, 2.07.01/2.07.02, lucro em 3.11 depois das participações).
Alguns bancos em 2010–2012 entregam o individual em leiaute BR GAAP sem abertura da PDD; para esses `pdd` fica
ausente (a especificação usa então 1% do ativo). Seguradoras com plano próprio são poucas (ex.: BB Seguridade,
IRB): EBIT em 3.07 e despesa financeira em 3.08.02, achados pela descrição.

**Períodos.** No ITR, o período acumulado começa no início do exercício (menor DT_INI_EXERC do ÚLTIMO) e o
trimestre é o período de 80–100 dias; no 1º trimestre os dois coincidem. O DFC do ITR só tem o acumulado.
Exercícios que não terminam em dezembro (usinas de açúcar em março, Camil em fevereiro, BrasilAgro e Pettenati em
junho) são tratados pelas datas: `documento.dt_ini_exerc`/`dt_fim_exerc`, sem supor o ano civil.
""")

    # ---------------------------------------------------------------------------------- TTM
    A("## 6. TTM\n")
    A("X_TTM(q) = X_acum(q) + X_FY(exercício anterior) − X_acum(mesmo trimestre do ano anterior); no 4º trimestre, o "
      "DFP. O exercício anterior é o DFP de 350–380 dias que termina na véspera do início do acumulado; o acumulado do "
      "ano anterior é o ITR cujo período é o atual menos um ano (±3 dias). Existe só com todas as partes e na mesma "
      "base; `dt_disp` = max DT_RECEB das partes; `partes` lista documento, versão e DT_RECEB de cada uma.\n\n"
      "`metodo='itr_padrao'` é a regra da especificação. `metodo='itr_comparativo'` é uma alternativa guardada à "
      "parte: o acumulado do ano anterior vem da coluna PENÚLTIMO do próprio ITR (número já reapresentado, "
      "disponível no DT_RECEB do ITR). Ela cobre 2011 (não há ITR 2010) e casos sem o ITR anterior. O backtest "
      "pré-registrado deve usar `itr_padrao` e `dfp`; o uso de `itr_comparativo` é uma decisão a registrar.\n\n"
      "**Base do TTM.** Cada TTM tem uma só base (`ttm.basis`): a do ITR. Bancos entregam o ITR quase sempre "
      "individual e o DFP consolidado, e a base de um documento é o consolidado quando ele existe; por isso o DFP "
      "consolidado também é lido na base individual (`item_outra_base`: mesmos itens de fluxo e mesmas regras, mesma "
      "versão e mesmo DT_RECEB do documento; só para empresas com algum ITR individual) e a parte FY do TTM do ITR "
      "individual vem dela (em `partes`, a parte FY traz \"base ind\"). O acumulado do ano anterior continua sendo o "
      "ITR do ano anterior na mesma base; a regra do DT_RECEB de cada parte não muda (`dt_disp` = max DT_RECEB "
      "das partes). O TTM `dfp` (4º trimestre) fica na base do DFP; quem combina trimestres em série deve conferir "
      "`ttm.basis`.\n")
    rows = []
    base_itens = ["receita", "ebit", "lucro_liq", "lucro_contr", "fco", "da", "capex", "dividendos_pagos", "desp_fin", "pdd"]
    for era, a, b in (("2011–2012", "2011", "2012"), ("2013–2018", "2013", "2018"), ("2019–2026", "2019", "2026")):
        row = [era]
        for it in base_itens:
            n = q("SELECT count(*) FROM item i JOIN documento d ON d.id=i.doc_id WHERE i.item=? AND i.tipo_periodo='acumulado' "
                  "AND d.doc='ITR' AND substr(d.dt_refer,1,4) BETWEEN ? AND ?", (it, a, b))[0][0]
            p = q("SELECT count(*) FROM ttm WHERE item=? AND doc='ITR' AND metodo='itr_padrao' AND substr(dt_refer,1,4) BETWEEN ? AND ?",
                  (it, a, b))[0][0]
            c = q("SELECT count(*) FROM (SELECT DISTINCT cd_cvm, dt_refer FROM ttm WHERE item=? AND doc='ITR' AND "
                  "substr(dt_refer,1,4) BETWEEN ? AND ?)", (it, a, b))[0][0]
            row.append("%s / %s" % (_pct(p, n), _pct(c, n)))
        rows.append(row)
    A("Cobertura nos ITR que têm o item acumulado: `itr_padrao` / (`itr_padrao` ou `itr_comparativo`).\n")
    A(_tab(["dt_refer"] + ["`%s`" % i for i in base_itens], rows) + "\n")
    rows = []
    for tp in ("banco", "comercial", "seguradora"):
        r = [tp]
        for filtro in ("AND d.dt_refer LIKE '%-09-30'", ""):
            n, p, c = q("SELECT count(*), sum(EXISTS (SELECT 1 FROM ttm t WHERE t.cd_cvm=d.cd_cvm AND t.doc='ITR' AND "
                        "t.dt_refer=d.dt_refer AND t.item='lucro_contr' AND t.metodo='itr_padrao')), sum(EXISTS (SELECT 1 "
                        "FROM ttm t WHERE t.cd_cvm=d.cd_cvm AND t.doc='ITR' AND t.dt_refer=d.dt_refer AND t.item='lucro_contr' "
                        "AND t.metodo='itr_comparativo')) FROM documento d WHERE d.doc='ITR' AND d.dt_refer>='2012' AND "
                        "d.tem_numeros=1 AND d.tipo_plano=? " + filtro, (tp,))[0]
            r += ["%d/%d (%s)" % (p or 0, n, _pct(p or 0, n)), "%d/%d (%s)" % (c or 0, n, _pct(c or 0, n))]
        alt = q("SELECT count(*) FROM ttm t JOIN documento d ON d.cd_cvm=t.cd_cvm AND d.doc='ITR' AND d.dt_refer=t.dt_refer "
                "WHERE t.metodo='itr_padrao' AND t.item='lucro_contr' AND t.partes LIKE '%base ind%' AND d.tipo_plano=? "
                "AND d.dt_refer>='2012'", (tp,))[0][0]
        rows.append(r + [alt])
    A("Cobertura do TTM de `lucro_contr` nos ITR com números a partir de 2012, por tipo de plano (antes da leitura do DFP na "
      "base do ITR, bancos no 3º trimestre: `itr_padrao` 360/549 = 65.6%, `itr_comparativo` 375/549 = 68.3%; comerciais "
      "7904/8665 = 91.2% e 8242/8665 = 95.1%):\n")
    A(_tab(["plano", "3º tri: `itr_padrao`", "3º tri: `itr_comparativo`", "todos: `itr_padrao`", "todos: `itr_comparativo`",
            "`itr_padrao` com FY na outra base"], rows) + "\n")
    n_dfp = q("SELECT count(*) FROM ttm WHERE doc='DFP' AND item='lucro_liq'")[0][0]
    n_dfp_all = q("SELECT count(*) FROM item i JOIN documento d ON d.id=i.doc_id WHERE d.doc='DFP' AND i.item='lucro_liq' AND i.tipo_periodo='acumulado'")[0][0]
    A("- DFP com 12 meses (TTM = exercício): %d de %d DFP com lucro (o resto tem exercício de duração diferente, "
      "por constituição ou mudança de exercício).\n" % (n_dfp, n_dfp_all))
    # motivos de ausência (lucro_liq)
    motivo = collections.Counter()
    docs = {r[0]: r for r in q("SELECT id, cd_cvm, dt_refer, basis, dt_ini_exerc FROM documento WHERE tem_numeros=1")}
    fy = set((r[0], r[1]) for r in q("SELECT d.cd_cvm, i.dt_fim FROM item i JOIN documento d ON d.id=i.doc_id WHERE d.doc='DFP' "
                                      "AND i.item='lucro_liq' AND i.tipo_periodo='acumulado' AND julianday(i.dt_fim)-julianday(i.dt_ini) BETWEEN 349 AND 379"))
    tem = set((r[0], r[1]) for r in q("SELECT cd_cvm, dt_refer FROM ttm WHERE doc='ITR' AND item='lucro_liq' AND metodo='itr_padrao'"))
    for cd, dref, ini in q("SELECT d.cd_cvm, d.dt_refer, i.dt_ini FROM item i JOIN documento d ON d.id=i.doc_id WHERE d.doc='ITR' AND "
                           "i.item='lucro_liq' AND i.tipo_periodo='acumulado' AND d.dt_refer>='2013'"):
        if (cd, dref) in tem:
            continue
        prev = (dt.date.fromisoformat(ini) - dt.timedelta(days=1)).isoformat()
        motivo["sem DFP de 12 meses do exercício anterior" if (cd, prev) not in fy else "sem ITR do ano anterior / base diferente"] += 1
    A("- ITR 2013+ com lucro e sem TTM padrão: %s.\n" % ", ".join("%s: %d" % kv for kv in motivo.most_common()))
    dif = q("SELECT a.valor, b.valor FROM ttm a JOIN ttm b ON a.cd_cvm=b.cd_cvm AND a.dt_refer=b.dt_refer AND a.item=b.item "
            "AND a.doc=b.doc WHERE a.metodo='itr_padrao' AND b.metodo='itr_comparativo' AND a.item IN ('lucro_liq','receita','fco')")
    nd = sum(1 for a, b in dif if _difere(a, b))
    A("- Onde os dois métodos existem (lucro, receita, FCO): diferem em %d de %d (%s) — é a reapresentação do "
      "acumulado do ano anterior.\n" % (nd, len(dif), _pct(nd, len(dif))))

    # ---------------------------------------------------------------------------------- reapresentações
    A("## 7. Reapresentações\n")
    A("Sem os números das versões antigas, a reapresentação é medida pelos comparativos: o valor original de um "
      "período (ÚLTIMO do seu documento) contra o mesmo período no documento do ano seguinte (PENÚLTIMO). "
      "Diferença = mais de 0,5% e mais de R$ 1 mil.\n")
    itens_r = ["receita", "lucro_liq", "lucro_contr", "pl_total", "ativo_total", "fco"]
    rows = []
    exemplos = []
    for doc in ("DFP", "ITR"):
        orig = {}
        for cd, dref, it, tp, ini, fim, v in q(
                "SELECT d.cd_cvm, d.dt_refer, i.item, i.tipo_periodo, i.dt_ini, i.dt_fim, i.valor FROM item i JOIN documento d ON "
                "d.id=i.doc_id WHERE d.doc=? AND i.tipo_periodo IN ('acumulado','saldo') AND i.item IN (%s)" % ",".join("?" * len(itens_r)),
                (doc,) + tuple(itens_r)):
            orig[(cd, it, ini, fim)] = (v, dref)
        stats = collections.defaultdict(lambda: [0, 0, 0, [], 0])
        for cd, dref, it, ini, fim, v in q(
                "SELECT c.cd_cvm, c.dt_refer, c.item, c.dt_ini, c.dt_fim, c.valor FROM comparativo c WHERE c.doc=? AND c.item IN (%s)"
                % ",".join("?" * len(itens_r)), (doc,) + tuple(itens_r)):
            o = orig.get((cd, it, ini, fim))
            if o is None:
                continue
            if doc == "ITR" and ini is None:
                continue  # no ITR o comparativo de balanço é o fim do exercício anterior (DFP), não um ITR
            era = "2010–2012" if o[1] < "2013" else ("2013–2018" if o[1] < "2019" else "2019–2026")
            s = stats[(it, era)]
            if v == 0 and o[0] != 0:
                s[4] += 1  # comparativo zerado = não apresentado (ex.: bancos em 2025, Res. CMN 4.966)
                continue
            s[0] += 1
            if _difere(o[0], v):
                s[1] += 1
                rel = abs(v - o[0]) / max(abs(o[0]), 1.0)
                s[3].append(rel)
                if it in ("lucro_liq", "pl_total") and ((o[0] > 0) != (v > 0)):
                    s[2] += 1
                if it == "lucro_liq" and rel > 0.2 and len(exemplos) < 6 and doc == "DFP":
                    exemplos.append((cd, o[1], it, o[0], v, dref))
        for it in itens_r:
            for era in ("2010–2012", "2013–2018", "2019–2026"):
                s = stats.get((it, era))
                if not s or not s[0]:
                    continue
                rows.append((doc, "`%s`" % it, era, s[0], "%d (%s)" % (s[1], _pct(s[1], s[0])),
                             ("%.1f%%" % (100 * _quant(s[3], 0.5))) if s[3] else "—", s[2] if it in ("lucro_liq", "pl_total") else "—",
                             s[4]))
    A(_tab(["doc", "item", "período original", "pares", "reapresentados", "mediana |Δ| relativo (dos reapresentados)",
            "trocas de sinal", "comparativo zerado (excluído)"], rows) + "\n")
    A("Comparativo zerado com original ≠ 0 é tratado como \"não apresentado\" (concentra-se nos bancos no DFP/ITR de "
      "2025, sem comparativos pela Res. CMN 4.966) e fica fora da contagem; pelo mesmo motivo o TTM `itr_comparativo` "
      "não é calculado para ITR cujos comparativos de fluxo estão todos zerados.\n")
    if exemplos:
        A("Exemplos (lucro do DFP reapresentado em mais de 20% no DFP seguinte):\n")
        for cd, dref, it, a, b, d2 in exemplos:
            A("- cd_cvm %s, %s: original R$ %.0f mi → comparativo R$ %.0f mi (DFP %s)" % (cd, dref, a / 1e6, b / 1e6, d2))
        A("")
    nv = q("SELECT doc, count(*), sum(n_versoes>1) FROM documento WHERE tem_numeros=1 GROUP BY doc")
    A("Reentregas (mais de uma versão no índice) entre documentos com números: %s. Como as versões antigas não têm "
      "números nos arquivos, não é possível medir quanto cada reentrega mudou os números; a medida acima (comparativos) "
      "é um limite inferior do efeito das reapresentações.\n" % ", ".join("%s %d de %d (%s)" % (d, c, n, _pct(c, n)) for d, n, c in nv))

    # ---------------------------------------------------------------------------------- ações e parecer
    A("## 8. Ações, parecer e conferência com o terminal\n")
    A("**Ações (`composicao_capital`).** Só existe nos zips de 2020 em diante (DFP e ITR). **Faltam 2010–2019** (DFP "
      "2010–2019 e ITR 2011–2019); o `pit_shares` do terminal (que usa o FRE) ou o FRE poderão preencher depois.\n")
    rows = q("SELECT doc, substr(dt_refer,1,4), count(*), sum(escala_suspeita), sum(qt_total IS NULL OR qt_total=0), "
             "sum(coalesce(obs,'') LIKE '%ON+PN%'), sum(coalesce(obs,'') LIKE '%suspeito%') FROM acoes GROUP BY 1,2")
    A(_tab(["doc", "ano", "linhas", "escala suspeita (>300× da mediana da empresa)", "total nulo/zero",
            "total preenchido com ON+PN", "tesouraria ≥ total"], rows) + "\n")
    ex = q("SELECT cd_cvm, doc, dt_refer, qt_total FROM acoes WHERE escala_suspeita=1 LIMIT 4")
    if ex:
        A("Exemplos de escala suspeita (provável informação em milhares): " + "; ".join("cd_cvm %s %s %s: %.0f" % e for e in ex) + ".\n")
    sem = q("SELECT count(*) FROM documento d WHERE d.tem_numeros=1 AND d.dt_refer>='2020' AND NOT EXISTS (SELECT 1 FROM acoes a "
            "WHERE a.cd_cvm=d.cd_cvm AND a.doc=d.doc AND a.dt_refer=d.dt_refer)")[0][0]
    A("Documentos com números de 2020+ sem linha de ações: %d.\n" % sem)

    A("**Parecer.** Busca nos textos do \"Relatório do Auditor Independente\" (DFP) e \"Relatório da Revisão Especial\" "
      "(ITR), sem acento e em minúsculas, com prioridade pelo efeito: adversa > abstenção > continuidade (J2a, "
      "eliminatórios) > ressalva (J2b, trava). Um relatório com ressalva e incerteza sobre continuidade é J2a; "
      "`classes_ampliada` guarda todas as classes achadas na leitura ampliada. Uma ocorrência de \"incerteza "
      "relevante/significativa\" precedida de negação (\"não existe\", \"não identificamos (a existência de)\", "
      "\"inexistência de\", \"ausência de\", \"nenhuma\") é ignorada. O alcance da incerteza sobre continuidade tem três "
      "resultados: da companhia ou do grupo (`continuidade`, J2a); só de controlada, investida ou coligada, explícita "
      "ou pelo sujeito da passagem (`continuidade_terceiro`, alerta na ficha); e alcance ambíguo, quando a conclusão nomeia "
      "uma entidade que não é a companhia sem que a passagem diga quem é (`continuidade_ambigua`, trava de compras até "
      "revisão). O nome da companhia (`DENOM_CIA`) serve para reconhecer a própria. Os trechos de alerta ficam em "
      "`alertas`, e `trecho` é a passagem que justifica a classe ampliada. Depois da leitura cega de 55 relatórios "
      "(`aprovacao_j2.md`), a lista de frases-padrão removidas passou a incluir a variante \"se existe uma incerteza "
      "significativa\", palavras partidas (\"se ex iste\"), \"concluímos sobre a adequação do uso\", \"opinião separada\", "
      "\"não fomos contratados\", \"nenhuma forma de asseguração\" e referências a relatórios \"anteriormente emitidos\". "
      "Três leituras:\n\n"
      "- `classe_literal`: os padrões pré-registrados em qualquer ponto do texto. **Inutilizável como está:** desde a "
      "NBC TA 570/700 (relatórios de 2016 em diante) todo relatório traz a frase-padrão \"…se existe incerteza relevante "
      "em relação a eventos ou condições que possam levantar dúvida significativa em relação à capacidade de "
      "continuidade operacional…\", e as revisões de ITR e os parágrafos de valores correspondentes trazem \"não "
      "expressamos opinião ou qualquer forma de asseguração\".\n"
      "- `classe` (recomendada): os mesmos padrões, no texto sem as frases que contêm \"se existe incerteza "
      "relevante\", \"se concluirmos que existe incerteza relevante\", \"qualquer forma de asseguração\", \"forma de "
      "conclusão\", \"eficácia dos controles internos\", \"opinião de auditoria\" ou referências a relatórios anteriores "
      "(\"emitiram\", \"emitimos\", \"outros auditores\", \"foram auditadas/revisadas/examinadas\"); continuidade exige os dois "
      "termos a até 400 caracteres. É um desvio de redação da regra pré-registrada, a confirmar.\n"
      "- `classe_ampliada`: `classe` mais variantes (\"conclusão adversa\", \"abstenção de conclusão\", \"não expressamos "
      "(uma) conclusão\", \"incerteza significativa\"+continuidade, termo usado antes de 2016).\n\n"
      "Guardam-se os padrões achados (`padroes`, com prefixo `literal` para a leitura literal) e um trecho de ~300 caracteres.\n")
    rows = q("SELECT doc, CASE WHEN dt_refer<'2013' THEN '2010–2012' WHEN dt_refer<'2019' THEN '2013–2018' ELSE '2019–2026' END e, "
             "count(*), sum(classe='limpo'), sum(classe='ressalva'), sum(classe='adversa'), sum(classe='abstencao'), "
             "sum(classe='continuidade'), sum(classe='sem_relatorio'), sum(classe_ampliada<>classe), "
             "sum(classe_literal='continuidade'), sum(classe_literal<>'limpo' AND classe_literal<>'sem_relatorio') FROM parecer GROUP BY 1,2")
    A(_tab(["doc", "dt_refer", "docs", "limpo", "ressalva", "adversa", "abstenção", "continuidade", "sem relatório",
            "ampliada ≠ classe", "literal: continuidade", "literal: qualquer modificação"], rows) + "\n")
    conf = q("SELECT tp_relat_cvm, classe, count(*) FROM parecer WHERE tp_relat_cvm IS NOT NULL AND tp_relat_cvm NOT LIKE '%,%' GROUP BY 1,2")
    tab = collections.defaultdict(dict)
    for tp, cl, c in conf:
        tab[tp][cl] = c
    cls = ["limpo", "ressalva", "adversa", "abstencao", "continuidade"]
    A("Concordância de `classe` com o campo estruturado da CVM (`TP_RELAT_AUD`/`TP_RELAT_ESP`, quando preenchido com um só valor):\n")
    A(_tab(["campo CVM \\ classe por texto"] + cls, [[tp] + [tab[tp].get(c, 0) for c in cls] for tp in sorted(tab)]) + "\n")
    conf = q("SELECT tp_relat_cvm, classe_ampliada, count(*) FROM parecer WHERE tp_relat_cvm IS NOT NULL AND tp_relat_cvm NOT LIKE '%,%' GROUP BY 1,2")
    tab = collections.defaultdict(dict)
    for tp, cl, c in conf:
        tab[tp][cl] = c
    A("O mesmo para `classe_ampliada`:\n")
    A(_tab(["campo CVM \\ classe ampliada"] + cls, [[tp] + [tab[tp].get(c, 0) for c in cls] for tp in sorted(tab)]) + "\n")
    efe = q("SELECT doc, CASE WHEN dt_refer<'2016' THEN 'até 2015' ELSE '2016+' END, "
            "sum(classe_ampliada IN ('adversa','abstencao','continuidade')), sum(classe_ampliada='continuidade_ambigua'), "
            "sum(classe_ampliada='ressalva'), sum(coalesce(classes_ampliada,'') LIKE '%continuidade_terceiro%'), "
            "sum(classe_ampliada='limpo'), count(*) FROM parecer WHERE tem_relatorio=1 GROUP BY 1,2")
    A("Efeito pela leitura ampliada (alerta de terceiro conta à parte, pode coexistir com outra classe):\n")
    A(_tab(["doc", "dt_refer", "J2a", "trava (ambíguo)", "J2b", "alerta de terceiro", "limpo", "relatórios"], efe) + "\n")
    multi = q("SELECT classes_ampliada, count(*) FROM parecer WHERE classes_ampliada LIKE '%,%' GROUP BY 1 ORDER BY 2 DESC")
    if multi:
        A("Relatórios com mais de uma classe na leitura ampliada (a classe é a primeira; J2a prevalece sobre J2b): " +
          "; ".join("%s: %d" % m for m in multi) + ".\n")
    exs = q("SELECT cd_cvm, doc, dt_refer, substr(trecho,1,220) FROM parecer WHERE classe='continuidade' AND dt_refer>='2019' ORDER BY cd_cvm LIMIT 2")
    exs += q("SELECT cd_cvm, doc, dt_refer, substr(trecho,1,220) FROM parecer WHERE classe='ressalva' AND dt_refer>='2019' ORDER BY cd_cvm LIMIT 2")
    for e in exs:
        A("- %s %s %s: \"…%s…\"" % e)
    A("")
    A("O campo estruturado não é usado na classificação (a regra pré-registrada é a busca de texto), mas serve para "
      "estimar falsos positivos/negativos antes da leitura manual da amostra.\n")

    # conferência com o terminal
    A("**Conferência com o terminal (`pit_fund`, `pit_shares`, 2013+).**\n")
    try:
        t = sqlite3.connect("file:%s?mode=ro" % terminal, uri=True)
        pf = t.execute("SELECT cd_cvm, doc, dt_refer, versao, dt_receb, basis, equity, equity_parent, ni, ni_parent FROM pit_fund").fetchall()
        ps = t.execute("SELECT cd_cvm, doc, dt_refer, versao, dt_receb, qt_total, tes_total, qt_on, qt_pn FROM pit_shares WHERE doc IN ('DFP','ITR')").fetchall()
        t.close()
    except sqlite3.Error as e:
        pf, ps = [], []
        A("Terminal indisponível: %s\n" % e)
    if pf:
        mine = {}
        for r in q("SELECT id, cd_cvm, doc, dt_refer, versao, dt_receb, basis FROM documento WHERE tem_numeros=1"):
            mine[(r[1], r[2], r[3])] = r
        vals = collections.defaultdict(dict)
        for did, it, tp, v in q("SELECT doc_id, item, tipo_periodo, valor FROM item WHERE item IN ('pl_total','pl_contr','lucro_liq','lucro_contr') "
                                "AND tipo_periodo IN ('saldo','acumulado')"):
            vals[did][it] = v
        cnt = collections.Counter()
        ex = collections.defaultdict(list)
        for cd, doc, dref, v, rc, basis, eq, eqp, ni, nip in pf:
            k = (int(cd), doc, dref)
            cnt["pit_fund"] += 1
            m = mine.get(k)
            if not m:
                cnt["ausente_aqui"] += 1
                if len(ex["ausente"]) < 3:
                    ex["ausente"].append(k)
                continue
            cnt["casados"] += 1
            cnt["mesma_versao"] += (m[4] == v)
            cnt["mesmo_dt_receb"] += (m[5] == rc)
            cnt["mesma_base"] += (m[6] == basis)
            for nome, ours, theirs in (("PL", "pl_total", eq), ("PL controladores", "pl_contr", eqp), ("lucro", "lucro_liq", ni),
                                       ("lucro controladores", "lucro_contr", nip)):
                a = vals[m[0]].get(ours)
                if theirs is None or a is None:
                    cnt[nome + "_nulo"] += 1
                    continue
                cnt[nome + "_n"] += 1
                if not _difere(a, theirs):
                    cnt[nome + "_ok"] += 1
                else:
                    if m[6] == basis:
                        cnt[nome + "_dif_mesma_base"] += 1
                    if len(ex[nome]) < 3:
                        ex[nome].append((k[0], k[1], k[2], a, theirs, m[6], basis))
        A("- `pit_fund`: %d linhas; casadas por (cd_cvm, doc, dt_refer): %d; ausentes aqui: %d. Mesma versão: %s; "
          "mesmo DT_RECEB: %s; mesma base: %s.\n" % (
              cnt["pit_fund"], cnt["casados"], cnt["ausente_aqui"], _pct(cnt["mesma_versao"], cnt["casados"]),
              _pct(cnt["mesmo_dt_receb"], cnt["casados"]), _pct(cnt["mesma_base"], cnt["casados"])))
        rows = []
        for nome in ("PL", "PL controladores", "lucro", "lucro controladores"):
            rows.append((nome, cnt[nome + "_n"], _pct(cnt[nome + "_ok"], cnt[nome + "_n"]), cnt[nome + "_dif_mesma_base"],
                         cnt[nome + "_nulo"]))
        A(_tab(["campo", "comparados", "iguais (0,5%)", "diferentes com a mesma base", "nulos em um lado"], rows) + "\n")
        for nome in ("PL", "PL controladores", "lucro", "lucro controladores"):
            if ex[nome]:
                A("- Exemplos de diferença em %s: " % nome + "; ".join(
                    "cd_cvm %s %s %s: aqui %.0f (%s) vs terminal %.0f (%s)" % (e[0], e[1], e[2], e[3], e[5], e[4], e[6]) for e in ex[nome]) + ".")
        A("")
    if ps:
        mine = {(r[0], r[1], r[2], r[3]): r for r in q("SELECT cd_cvm, doc, dt_refer, versao, dt_receb, qt_total, tes_total FROM acoes")}
        mine2 = {(r[0], r[1], r[2]): r for r in mine.values()}
        cnt = collections.Counter()
        ex = []
        for cd, doc, dref, v, rc, qt, tes, on, pn in ps:
            cnt["n"] += 1
            m = mine.get((int(cd), doc, dref, v)) or mine2.get((int(cd), doc, dref))
            if not m:
                cnt["ausente"] += 1
                continue
            cnt["casados"] += 1
            cnt["dt_receb_igual"] += (m[4] == rc)
            if qt is not None and m[5] is not None:
                cnt["qt_n"] += 1
                cnt["qt_ok"] += (abs(qt - m[5]) <= 0.5)
                if abs(qt - m[5]) > 0.5 and len(ex) < 3:
                    ex.append((cd, doc, dref, m[5], qt))
            if tes is not None and m[6] is not None:
                cnt["tes_n"] += 1
                cnt["tes_ok"] += (abs(tes - m[6]) <= 0.5)
        A("- `pit_shares` (só linhas DFP/ITR, 2020+): %d; casadas %d; quantidade total igual em %s de %d; tesouraria "
          "igual em %s de %d; DT_RECEB igual em %s.%s\n" % (
              cnt["n"], cnt["casados"], _pct(cnt["qt_ok"], cnt["qt_n"]), cnt["qt_n"], _pct(cnt["tes_ok"], cnt["tes_n"]),
              cnt["tes_n"], _pct(cnt["dt_receb_igual"], cnt["casados"]),
              (" Exemplos: " + "; ".join("cd_cvm %s %s %s aqui %.0f vs %.0f" % e for e in ex)) if ex else ""))

    # ---------------------------------------------------------------------------------- anomalias
    A("## 9. Anomalias (com exemplos)\n")

    def anomalia(titulo, sql, fmt, lim=4):
        n = q("SELECT count(*) FROM (%s)" % sql)[0][0]
        exs = q(sql + " LIMIT %d" % lim)
        A("- %s: **%d**%s" % (titulo, n, (". Ex.: " + "; ".join(fmt(e) for e in exs)) if exs else ""))

    f3 = lambda e: "%s %s %s" % tuple(e[:3])
    anomalia("Documentos com números sem `lucro_liq`",
             "SELECT d.cd_cvm, d.doc, d.dt_refer FROM documento d WHERE d.tem_numeros=1 AND NOT EXISTS (SELECT 1 FROM item i "
             "WHERE i.doc_id=d.id AND i.item='lucro_liq')", f3)
    anomalia("Documentos com números sem `pl_total`",
             "SELECT d.cd_cvm, d.doc, d.dt_refer FROM documento d WHERE d.tem_numeros=1 AND NOT EXISTS (SELECT 1 FROM item i "
             "WHERE i.doc_id=d.id AND i.item='pl_total')", f3)
    anomalia("PL total negativo (passivo a descoberto; não é erro, mas afeta ROE/ROIC)",
             "SELECT cd_cvm, doc, dt_refer FROM item WHERE item='pl_total' AND valor<0", f3)
    anomalia("D&A negativa (sinal invertido pela companhia)",
             "SELECT cd_cvm, doc, dt_refer, valor FROM item WHERE item='da' AND tipo_periodo='acumulado' AND valor<0", f3)
    anomalia("Caixa restrito maior que caixa + aplicações",
             "SELECT r.cd_cvm, r.doc, r.dt_refer FROM item r JOIN item c ON c.doc_id=r.doc_id AND c.item='caixa' "
             "LEFT JOIN item a ON a.doc_id=r.doc_id AND a.item='aplic_fin' WHERE r.item='caixa_restrito' AND "
             "r.valor > c.valor + coalesce(a.valor,0) + 1", f3)
    anomalia("Documento com escalas mistas (MIL e UNIDADE)", "SELECT cd_cvm, doc, dt_refer FROM documento WHERE escala LIKE '%,%'", f3)
    anomalia("DFP com exercício diferente de 12 meses",
             "SELECT cd_cvm, doc, dt_refer, meses_periodo FROM documento WHERE doc='DFP' AND tem_numeros=1 AND "
             "(meses_periodo<11.5 OR meses_periodo>12.5)", lambda e: "%s %s %s (%.1f meses)" % tuple(e[:4]))
    anomalia("DT_RECEB mais de 365 dias depois do DT_REFER",
             "SELECT cd_cvm, doc, dt_refer, dt_receb FROM documento WHERE julianday(dt_receb)-julianday(dt_refer)>365",
             lambda e: "%s %s %s receb %s" % tuple(e[:4]))
    anomalia("Ativo total ≤ 0 no balanço guardado",
             "SELECT cd_cvm, doc, dt_refer FROM item WHERE item='ativo_total' AND valor<=0", f3)
    anomalia("Lucro dos controladores com sinal oposto ao lucro total (consolidado)",
             "SELECT a.cd_cvm, a.doc, a.dt_refer FROM item a JOIN item b ON a.doc_id=b.doc_id AND b.item='lucro_contr' AND "
             "b.tipo_periodo=a.tipo_periodo AND b.dt_ini=a.dt_ini WHERE a.item='lucro_liq' AND a.tipo_periodo='acumulado' AND "
             "a.valor*b.valor<0 AND abs(a.valor)>1e6", f3)
    anomalia("Empresa que alterna entre consolidado e individual",
             "SELECT cd_cvm, count(DISTINCT basis), min(dt_refer) FROM documento WHERE tem_numeros=1 AND doc='DFP' GROUP BY cd_cvm "
             "HAVING count(DISTINCT basis)>1", lambda e: "cd_cvm %s" % e[0])
    anomalia("Setor do cadastro 'Bancos' com plano comercial",
             "SELECT cd_cvm, doc, dt_refer FROM documento WHERE tem_numeros=1 AND setor_cvm='Bancos' AND tipo_plano='comercial'", f3)
    anomalia("Plano de banco com setor do cadastro diferente de bancos/arrendamento/intermediação",
             "SELECT DISTINCT cd_cvm, setor_cvm, '' FROM documento WHERE tipo_plano='banco' AND coalesce(setor_cvm,'') NOT LIKE '%Banc%' "
             "AND coalesce(setor_cvm,'') NOT LIKE '%Arrend%' AND coalesce(setor_cvm,'') NOT LIKE '%Intermed%'",
             lambda e: "%s (%s)" % (e[0], e[1]))
    anomalia("DFC do arquivo sem a linha-subtotal 6.02 (as linhas filhas existem; `capex` e `capex_contrato` ficam ausentes)",
             "SELECT cd_cvm, doc, dt_refer FROM documento WHERE obs LIKE '%subtotal 6.02%'", f3)
    anomalia("DFC do arquivo sem a linha-subtotal 6.03 (as linhas filhas existem; `dividendos_pagos` fica ausente)",
             "SELECT cd_cvm, doc, dt_refer FROM documento WHERE obs LIKE '%subtotal 6.03%'", f3)
    anomalia("DFC ausente no arquivo na base guardada (`fco`, `capex`, `dividendos_pagos` ausentes)",
             "SELECT cd_cvm, doc, dt_refer FROM documento WHERE obs LIKE '%DFC ausente no arquivo%'", f3)
    anomalia("Capex com linha mista imobilizado/intangível + ativo de contrato/financeiro (fica no capex; anotada)",
             "SELECT cd_cvm, doc, dt_refer FROM documento WHERE obs LIKE '%capex inclui linha mista%'", f3)
    anomalia("Linha de ativo indenizável que também cita imobilizado/intangível (vai para `capex_contrato`; anotada)",
             "SELECT cd_cvm, doc, dt_refer FROM documento WHERE obs LIKE '%capex_contrato inclui linha de ativo indeniz%'", f3)
    for doc in ("DFP", "ITR"):
        anomalia("Banco sem `pdd` (%s): o arquivo não tem linha de perda/provisão de crédito na DRE nem no DFC" % doc,
                 "SELECT cd_cvm, doc, dt_refer FROM documento WHERE doc='%s' AND obs LIKE '%%pdd ausente: nenhuma linha%%'" % doc, f3)
        anomalia("Banco sem `pdd` (%s): só há linha fora da regra (reversão, recuperação, ganho, sinistro, juros)" % doc,
                 "SELECT cd_cvm, doc, dt_refer FROM documento WHERE doc='%s' AND obs LIKE '%%pdd ausente: linha%%'" % doc, f3)
    anomalia("Banco com `pdd` = 0 no acumulado (linha existe, valor zero)",
             "SELECT d.cd_cvm, d.doc, d.dt_refer FROM item i JOIN documento d ON d.id=i.doc_id WHERE i.item='pdd' AND "
             "i.tipo_periodo='acumulado' AND i.valor=0", f3)
    tot_dup = 0
    tot_conf = 0
    exs = []
    for k, v in q("SELECT k, v FROM diagnostico WHERE k LIKE 'stats_%'"):
        s = json.loads(v)
        tot_dup += s.get("dup_linhas", 0)
        tot_conf += s.get("dup_conflito", 0)
        exs += s.get("dup_exemplos", [])[:1]
    A("- Linhas duplicadas nas demonstrações (mesma conta, período e documento): %d, das quais %d com valores "
      "diferentes (fica a primeira). Ex.: %s" % (tot_dup, tot_conf, "; ".join(str(e) for e in exs[:3])))
    A("")

    # ---------------------------------------------------------------------------------- abertas
    A("## 10. Questões em aberto\n")
    A("""1. **Versões antigas.** Os números das versões anteriores não estão nos arquivos da CVM; para ter a "leitura
   mais antiga" seria preciso baixar cada versão pelo `LINK_DOC`/ID_DOC (documento ENET). Hoje o documento só existe a
   partir do DT_RECEB da última versão.
2. **Data de corte.** `dt_receb` é uma data, sem hora. O backtest deve decidir se um documento recebido no próprio
   dia do sinal entra (≤ t) ou só no dia seguinte (< t); o mais seguro é < t.
3. **`itr_comparativo`.** Usar ou não o TTM com o comparativo do próprio ITR (aumenta a cobertura em 2011 e quando
   falta o ITR anterior).
4. **Capex de concessões.** Distribuidoras de energia, saneamento e rodovias investem via ativo de contrato/ativo
   financeiro (CPC 47/ICPC 01); pela especificação isso não é capex. Está em `capex_contrato`, à parte, inclusive o
   ativo indenizável. Duas escolhas a confirmar: a linha mista imobilizado/intangível + ativo de contrato fica no
   capex (conservador), enquanto a linha que junta imobilizado/intangível e ativo indenizável vai para
   `capex_contrato`; ambas anotadas em `obs` e contadas na seção 9.
5. **Ações 2010–2019.** `composicao_capital` só existe de 2020 em diante; precisa do FRE (ou do `pit_shares`).
   Algumas companhias informam a quantidade em milhares (`escala_suspeita`).
6. **Bancos sem PDD aberta**: depois da ampliação da regra, o `pdd` ausente que resta vem de arquivos sem nenhuma
   linha de perda/provisão de crédito na DRE ou no DFC (contagem e exemplos na seção 9, motivo em `obs`); a
   especificação usa então 1% do ativo. Linhas só de reversão/recuperação não entram, e `pdd` = 0 (linha existe com
   valor zero) é contado à parte.
7. **Dívida e arrendamentos.** `divida_cp`/`divida_lp` são 2.01.04/2.02.01 como na especificação; passivos de
   arrendamento (IFRS 16) fora dessas contas não entram.
""")
    con.close()
    with open(saida, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    print("relatório gravado em %s" % saida)
