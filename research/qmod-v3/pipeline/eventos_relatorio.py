"""Relatório (português) da camada de eventos, gerado só a partir de base/eventos.sqlite.

Amostra reservada (jul/2012–mai/2018): só contagens e taxas de concordância; nenhuma data de evento nem erro médio."""
import collections
import sqlite3

JAN = ("2012-07-01", "2018-05-31")


def jan(d):
    return d is not None and JAN[0] <= d <= JAN[1]


def md(d):
    """Data para o relatório: datas dentro da amostra reservada não aparecem."""
    return "(janela)" if jan(d) else (d or "")


def pct(a, b, n=1):
    return ("%." + str(n) + "f%%") % (100.0 * a / b) if b else "n/d"


def num(x):
    return "{:,}".format(x).replace(",", ".")


def relatorio(db, out):
    c = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
    q = lambda s, *a: c.execute(s, a).fetchall()
    D = dict(q("SELECT chave, valor FROM diagnostico"))
    L = []
    w = L.append
    w("# Camada de eventos societários (QMOD v3): relatório\n")
    w("Gerado por `python3 -I pipeline/eventos.py` (idempotente) em %s. Base: `base/eventos.sqlite`. Seções 3.1–3.6 e 14.4 da "
      "especificação. Amostra reservada (jul/2012–mai/2018): razões de preço calculadas só nas datas candidatas (mudanças de "
      "DISMES e datas documentadas), para reconciliação; aqui só aparecem contagens e taxas, sem datas; `evento.razao_preco` "
      "fica NULL nessas linhas. Nenhum retorno foi calculado.\n" % q("SELECT valor FROM meta WHERE chave='gerado_em'")[0][0])

    # ---------------------------------------------------------------- tabelas
    w("## 1. Tabelas e uso no simulador\n")
    w("| tabela | linhas | conteúdo |\n|---|---:|---|")
    for t, d in (("papel", "ISIN de ação ON/PN/PNx/UNT -> empresa, classe, tickers, datas, vínculo e confiança"),
                 ("evento", "um evento por ISIN: kind, ex, pay, value_per_share (base da data-ex), factor, ratio, to_isin, status, c1..c5, fontes, nota"),
                 ("saida", "uma linha por empresa que parou de negociar ou teve o registro cancelado"),
                 ("cobertura", "meses-posição do universo líquido aproximado por situação de eventos (jun/2018–out/2026)"),
                 ("validacao_agregado", "erro da estimativa agregada contra a brapi, por ano"),
                 ("teste_brapi", "confirmação da base do valor por ação da brapi"),
                 ("diagnostico", "contadores")):
        w("| `%s` | %s | %s |" % (t, num(q("SELECT COUNT(*) FROM " + t)[0][0]), d))
    w("")
    w("Mapeamento para `qmodv3/sim.py`: usar linhas com `usar_no_sim=1`; `amount` = `value_per_share` (div/jcp; JCP bruto, o "
      "simulador desconta 15%), `factor` (split, ações novas por antiga), `ratio`+`to_ticker` (inkind, convert, merger_shares), "
      "`status`. `split_unknown` bloqueia compras. O simulador indexa por ticker: `ticker` é o do ISIN na data-ex e trocas de "
      "código no mesmo ISIN entram como `convert` com relação 1. `saida` -> `Market.delist[ticker] = (sessao_cancel, categoria, "
      "valor_documentado)`. Linhas com `usar_no_sim=0` são documentação (sem data, sem valor ou sem relação). "
      "`pipeline/eventos_sim.py` (`carrega_para_sim`) já devolve `events` e `delist` nesse formato (datas como `date`); "
      "carregado num `Sim` de teste, todos os eventos de jun/2018–out/2026 caem em pregões.\n")
    w("| kind | status | usar=1 | usar=0 |\n|---|---|---:|---:|")
    for k, s, u1, u0 in q("SELECT kind, status, SUM(usar_no_sim), SUM(1-usar_no_sim) FROM evento GROUP BY 1,2 ORDER BY 1,2"):
        w("| %s | %s | %s | %s |" % (k, s, num(u1), num(u0)))
    w("")

    # ---------------------------------------------------------------- brapi
    w("## 2. Semântica do cache brapi e conversão para a base da data-ex\n")
    w("- `dividends[].ex_date` e `share_events[].date` são o `lastDatePrior` da brapi: a **última data-com**. A data-ex é o pregão "
      "seguinte, onde aparece a mudança de DISMES (confirmado: %s dos proventos casam com a mudança no pregão seguinte ou no "
      "primeiro com negócio depois dele)." % pct(*q("SELECT SUM(c3_data), COUNT(*) FROM evento WHERE fontes LIKE 'brapi:%' AND kind IN ('div','jcp')")[0]))
    w("- `rate` = `rate_declared` / `share_factor`, reexpresso pelo terminal (fatores de DESDOBRAMENTO/GRUPAMENTO/BONIFICACAO com "
      "data-com >= a do provento). Só DESDOBRAMENTO, GRUPAMENTO e BONIFICACAO são eventos de quantidade; INCORPORACAO, RESG TOTAL RV, "
      "REST CAP ACOES e CIS RED CAP não (fatores que não são contagem de ações).")
    w("- **Achado:** `rate_declared` não está na base da data-ex. A própria brapi já entrega o valor reexpresso pelo fator de ajuste "
      "dela (A), e o terminal divide de novo: `rate` ~ declarado / A². Regra adotada: **valor na data-ex = `rate_declared` x A**, "
      "com A = fechamento cru do COTAHIST / fechamento ajustado da brapi no mesmo pregão (data-com). Sem A (sem negócio ou sem "
      "barra): `rate_declared` x `share_factor` (%s proventos). A difere de `share_factor` em mais de 5%% em %s proventos "
      "(listas de eventos da brapi incompletas ou com pares grupamento+desdobramento; o A vem dos preços e é o que vale)."
      % (D.get("caixa_sem_A_usa_share_factor"), D.get("caixa_A_difere_share_factor")))
    w("- Exemplo (fora da janela): ITUB4, dividendo mensal com data-com 30/11/2018: `rate` 0,011685, `rate_declared` 0,013239, "
      "`share_factor` 1,133; A = 1,133 -> 0,0150 por ação, o valor mensal declarado (`rate` x 1,133² dá o mesmo).\n")
    w("Confirmação empírica, só fora da janela (log da razão hipótese/referência; `frac` = dentro de ±10%/±25%):\n")
    w("| teste | grupo | hipótese | n | mediana log | mediana abs | ±10% | ±25% |\n|---|---|---|---:|---:|---:|---:|---:|")
    for t, g, h, n, m, ma, f10, f25 in q("SELECT * FROM teste_brapi ORDER BY teste, grupo, hipotese"):
        w("| %s | %s | %s | %d | %+.3f | %.3f | %s | %s |" % (t, g, h, n, m, ma, pct(f10, 1, 0), pct(f25, 1, 0)))
    w("\n`caixa`: soma anual (por ano de pagamento) contra DFC dividendos pagos / ações em circulação; `A~1` é o controle (sem "
      "evento posterior) e dá o piso de ruído da comparação. `salto`: queda do COTAHIST na data-ex (fechamento anterior − abertura) "
      "antes de desdobramentos posteriores (A ≥ 1,3), selecionando proventos ≥ 2% do preço pela própria hipótese. Nos dois, "
      "`rate_declared x A` é a única sem viés grande; `rate_declared` sozinho fica ~20% abaixo e `rate` ~35–45% abaixo.\n")

    # ---------------------------------------------------------------- papel
    w("## 3. `papel` (cadastro de papéis)\n")
    tot_v = q("SELECT SUM(volume) FROM papel")[0][0]
    w("%s ISINs de ação/unit (excluídos: %s). Vínculo ISIN -> CD_CVM:\n" % (
        num(q("SELECT COUNT(*) FROM papel")[0][0]),
        ", ".join("%s %s" % (k.replace("papel_excluido_", "").replace("_-", ""), v) for k, v in D.items() if k.startswith("papel_excluido"))))
    w("| fonte | confiança | ISINs | % do volume 2008–2026 | % do volume jun/2018+ |\n|---|---|---:|---:|---:|")
    tot_d = q("SELECT SUM(volume_desenv) FROM papel")[0][0]
    for f, cf, n, v, vd in q("SELECT fonte_vinculo, confianca, COUNT(*), SUM(volume), SUM(volume_desenv) FROM papel GROUP BY 1,2 ORDER BY 4 DESC"):
        w("| %s | %s | %d | %s | %s |" % (f or "sem vínculo", cf or "-", n, pct(v, tot_v, 2), pct(vd, tot_d, 3)))
    w("\nRegras: `fca_ticker` = ticker do ISIN em `ticker_intervalo` (FCA 2018+) com intervalo sobreposto aos negócios; "
      "`emissor_isin` = código do emissor (posições 3–6) ligado a uma única empresa pelos ISINs anteriores (alta se o nome "
      "confere); `nome` = `nomres` x denominação social/comercial/anterior (FCA), mais evidência das datas de início/fim de "
      "negociação da `listagem` FCA 2010–2017 e do cancelamento; `sucessao_isin` = ISIN substituído por outro da mesma empresa "
      "e classe em até 5 pregões. Concordância entre o código do emissor e o FCA nos ISINs 2018+: %s.\n" % D.get("papel_concordancia_emissor_fca", "ver nota"))
    w("ISINs sem vínculo, por volume (todos os anos):\n")
    w("| ISIN | tickers | negócios | nomres | volume R$ mi | nota |\n|---|---|---|---|---:|---|")
    for isin, tk, a, b, nm, v, nota in q("SELECT isin, tickers, primeiro_negocio, ultimo_negocio, nomres, volume, nota FROM papel "
                                         "WHERE cd_cvm IS NULL ORDER BY volume DESC LIMIT 15"):
        per = "%s..%s" % (md(a) if jan(a) else a[:7], md(b) if jan(b) else b[:7])
        w("| %s | %s | %s | %s | %s | %s |" % (isin, tk, per, nm, num(int(v / 1e6)), (nota or "")[:60]))
    nu, vu = q("SELECT COUNT(*), SUM(volume) FROM papel WHERE cd_cvm IS NULL")[0]
    nb, vb = q("SELECT COUNT(*), SUM(volume) FROM papel WHERE confianca='baixa'")[0]
    w("\nTotal sem vínculo: %d ISINs, %s do volume. Vínculo de baixa confiança: %d ISINs, %s do volume.\n" % (
        nu, pct(vu or 0, tot_v, 2), nb, pct(vb or 0, tot_v, 2)))

    # ---------------------------------------------------------------- quantidade
    w("## 4. Eventos de quantidade\n")
    w("Candidatos: mudanças de DISMES com marcador novo de quantidade no ESPECI (B = bonificação/desdobramento, G = grupamento; "
      "`EX` = ex-direitos diversos, aceito como compatível), ou salto de preço sem marcador de quantidade (sem marcador: razão "
      "< 0,67 ou > 1,5; marcador de provento: < 0,7 ou > 1,43; marcador C/cisão: < 0,8 ou > 1,25), mais as datas documentadas "
      "(brapi: data-com + 1 pregão; FRE: até 400 dias depois da aprovação). O ESPECI carrega o estado anterior (ITUB4 fica `EB` "
      "por dias e vira `EDB` no provento seguinte); %s marcadores B/G herdados foram ignorados.\n" % D.get("qtd_marcador_qtd_herdado"))
    w("| origem | resultado | n |\n|---|---|---:|")
    for k, lab in (("brapi_comprovado", "brapi: 5 concordâncias"), ("brapi_corrigido_fre", "brapi contrariada pelo preço, vale a razão composta do FRE"),
                   ("brapi_estimado_sem_marcador", "brapi: razão e data ok, marcador não é de quantidade (estimado)"),
                   ("brapi_dois_documentos", "brapi + FRE com a mesma razão, preço fora de ±15%: comprovado com c5=0 (rc5)"),
                   ("brapi_conflito_razao", "brapi: razão de preço fora de ±15%, sem segundo documento (não reconciliado)"),
                   ("brapi_sem_registro", "brapi: sem mudança de DISMES (não reconciliado)"),
                   ("brapi_antes_do_isin", "brapi: anterior ao ISIN (histórico do ticker antigo), ignorado"),
                   ("fre_comprovado", "FRE: razão + DISMES com marcador + preço em até 180 dias da aprovação (rc5)"),
                   ("fre_estimado_acima_180", "FRE: registro concordante só depois de 180 dias (estimado, rc5)"),
                   ("fre_estimado_sem_marcador", "FRE: sem marcador (estimado)"),
                   ("fre_ja_brapi", "FRE: já coberto pela brapi"),
                   ("fre_sem_registro_usado", "FRE sem registro na B3, papel negociava: não reconciliado na aprovação"),
                   ("fre_sem_registro_substituido", "  dos quais substituídos pelo salto sem documento seguinte (uma linha)"),
                   ("fre_sem_registro_nao_usado", "FRE sem registro, razão incoerente ou papel sem negócio: só listado"),
                   ("fre_antes_dos_dados", "FRE aprovado antes de dez/2007, ignorado"),
                   ("cand_sem_doc_qtd", "salto/marcador sem documento: marcador B/G"),
                   ("cand_sem_doc_sem_marcador", "salto sem documento: sem marcador"),
                   ("cand_sem_doc_caixa", "salto sem documento: marcador de provento"),
                   ("cand_sem_doc_cisao", "salto sem documento: marcador C (cisão)"),
                   ("cand_sem_doc_subscricao", "salto com marcador S: tratado como direito de subscrição"),
                   ("salto_explicado_por_provento", "salto explicado por provento documentado da mesma data"),
                   ("salto_explicado_por_especie_documentada", "salto explicado por espécie/incorporação documentada")):
        w("| %s | %s |" % (lab, D.get("qtd_" + k, "0")))
    n_fora = q("SELECT COUNT(*) FROM evento WHERE kind='split_unknown' AND usar_no_sim=1 AND janela_reservada=0")[0][0]
    n_jan = q("SELECT COUNT(*) FROM evento WHERE kind='split_unknown' AND usar_no_sim=1 AND janela_reservada=1")[0][0]
    w("\nConcordância dos documentados (brapi+FRE casados): %s comprovados de %s com registro na B3. Dentro da janela: %s eventos "
      "documentados casados, %s comprovados; %s `split_unknown` (só contagem).\n" % (
          q("SELECT COUNT(*) FROM evento WHERE kind='split' AND status='comprovado'")[0][0],
          q("SELECT COUNT(*) FROM evento WHERE kind IN ('split','split_unknown') AND c4_documento=1 AND c3_data=1")[0][0],
          q("SELECT COUNT(*) FROM evento WHERE kind IN ('split','split_unknown') AND c4_documento=1 AND c3_data=1 AND janela_reservada=1")[0][0],
          q("SELECT COUNT(*) FROM evento WHERE kind='split' AND status='comprovado' AND janela_reservada=1")[0][0], n_jan))
    w("**Não reconciliados (`split_unknown`, usar=1) fora da janela: %d** (razão = fechamento ex / fechamento anterior; "
      "`flag` = marcador ESPECI; fonte `fre` = documento sem registro concordante, data = aprovação):\n" % n_fora)
    w("| ticker | data | flag | razão | fonte | nota |\n|---|---|---|---:|---|---|")
    for tk, ex, fl, r, fo, nota in q("SELECT ticker, ex, flag_especi, razao_preco, fontes, nota FROM evento WHERE kind='split_unknown' "
                                     "AND usar_no_sim=1 AND janela_reservada=0 ORDER BY ex, ticker"):
        nota = (nota or "").split("; IPE")[0]
        nota = nota.replace("salto %.3f, " % r, "") if r else nota
        w("| %s | %s | %s | %s | %s | %s |" % (tk, ex, fl or "", "%.3f" % r if r else "", fo.split(";")[0].split(" ")[0],
                                                nota[:70]))
    w("")

    w("**ISIN com dois emissores (JSLG3, `BRJSLGACNOR2`).** O mesmo ISIN guarda a JSL antiga (holding do grupo, nome "
      "JULIO SIMOES/JSL) de 22/04/2010 a 17/09/2020, sucedida 1:1 por SIMH3 (Simpar, CVM 25003, ISIN novo desde "
      "18/09/2020), e a JSL nova (logística, que negociou como JSLG11, ISIN `BRJSLGA02OR1`, de 10/09 a 10/11/2020) a partir "
      "de 11/11/2020. O registro CVM 22020 é o mesmo nos dois períodos. O salto de 0,329 em 11/11/2020 é a fronteira, não "
      "um grupamento: o candidato fica com usar=0, `papel_segmento` separa as datas (o 1º segmento usa o ticker `JSLG3_ANT` "
      "no simulador; `eventos_sim.ticker_sim()` dá o mapa) e um `convert` JSLG3_ANT -> SIMH3 1:1 em 18/09/2020 leva a "
      "posição antiga para a Simpar (preço antigo / SIMH3 = 1,034).\n")
    w("**GOLL4 -> GOLL54 (12/06/2025):** troca de código/ISIN na saída do Chapter 11, relação documentada 1; a queda de "
      "preço (razão 3,95) é diluição econômica (~99,8%), não grupamento: `convert` 1:1 comprovado, c5=0 e alerta na nota.\n")
    w("**Eventos da brapi que contradizem o FRE ou a razão de preço** (fora da janela; regras mantidas: dois documentos "
      "-> comprovado com c5=0; documento único contrariado pelo preço -> não reconciliado; brapi incompleta -> razão "
      "composta do FRE). `r x f` = razão de preço x fator (1 = concordância):\n")
    w("| ticker | data | fator brapi | r x f | resultado | nota |\n|---|---|---:|---:|---|---|")
    nj2 = 0
    for tk, ex, f, rp, st, c5, jn, nota in q("SELECT ticker, ex, factor, razao_preco, status, c5_preco, janela_reservada, nota "
                                            "FROM evento WHERE fontes LIKE 'brapi:%' AND kind IN ('split','split_unknown') "
                                            "AND rotulo IS NULL AND (status!='comprovado' OR c5_preco=0 OR nota LIKE '%FRE%') ORDER BY ex"):
        if jn:
            nj2 += 1
            continue
        w("| %s | %s | %s | %s | %s | %s |" % (tk, ex or "", "%g" % f if f else "", "%.2f" % (rp * f) if rp and f else "",
                                                st, (nota or "")[:90]))
    w("\n(%d casos dentro da janela, só contagem.) Atenção: em AZEV4 2011, RANI3 2012 e PNVL3 2020 a discrepância de preço "
      "passa de 20%%; a regra de dois documentos os aceita, mas vale conferir se houve outro evento no mesmo dia.\n" % nj2)

    # ---------------------------------------------------------------- caixa
    w("## 5. Proventos em dinheiro\n")
    bt = q("SELECT COUNT(*), SUM(status='comprovado'), SUM(c2_especi), SUM(c3_data), SUM(data_deslocada), SUM(c4_documento) "
           "FROM evento WHERE fontes LIKE 'brapi:%' AND kind IN ('div','jcp') AND janela_reservada=0")[0]
    bj = q("SELECT COUNT(*), SUM(status='comprovado') FROM evento WHERE fontes LIKE 'brapi:%' AND kind IN ('div','jcp') AND janela_reservada=1")[0]
    w("Proventos brapi no período 2008–out/2026 (após deduplicar %s; ignorados %s fora do período, %s anteriores ao ISIN): "
      "fora da janela %s, comprovados **%s** (marcador ESPECI compatível %s, mudança de DISMES %s, dos quais %s no primeiro "
      "pregão com negócio depois da data-ex, marcados; valor plausível %s). Dentro da janela: %s, comprovados %s.\n" % (
          D.get("caixa_duplicado"), D.get("caixa_fora_do_periodo"), D.get("caixa_antes_do_isin"), num(bt[0]), pct(bt[1], bt[0]),
          pct(bt[2], bt[0]), pct(bt[3], bt[0]), bt[4], pct(bt[5], bt[0]), num(bj[0]), pct(bj[1], bj[0])))
    w("Comprovado = ISIN + marcador ED/EJ/EDJ/ER/EX na mudança de DISMES + DISMES na data-ex documentada (ou no primeiro pregão "
      "com negócio) + valor brapi, e nenhum evento de quantidade não documentado na mesma data. Desencontros fora da janela:\n")
    mot = collections.Counter()
    ex_m = collections.defaultdict(list)
    for tk, ex, c2, c3, c4, nota, fl in q("SELECT ticker, ex, c2_especi, c3_data, c4_documento, nota, flag_especi FROM evento "
                                          "WHERE fontes LIKE 'brapi:%' AND kind IN ('div','jcp') AND status='estimado' AND janela_reservada=0"):
        k = "sem mudança de DISMES" if not c3 else "evento de quantidade não documentado na data" if "quantidade" in (nota or "") \
            else "valor implausível" if not c4 else "marcador sem provento ('%s')" % (fl or "")
        k2 = k if not k.startswith("marcador") else "marcador ESPECI sem provento (ATZ, EC, ES, vazio)"
        mot[k2] += 1
        ex_m[k2].append("%s %s%s" % (tk, ex, (" " + fl) if k2.startswith("marcador") and fl else ""))
    w("| motivo | n | casos |\n|---|---:|---|")
    for k, n in mot.most_common():
        w("| %s | %d | %s |" % (k, n, ", ".join(ex_m[k][:25]) + (" ..." if n > 25 else "")))
    w("\nLista completa: `SELECT ticker, ex, flag_especi, nota FROM evento WHERE fontes LIKE 'brapi:%' AND kind IN ('div','jcp') "
      "AND status='estimado' AND janela_reservada=0`.")
    w("\nMarcadores de provento do COTAHIST sem item da brapi: %s em papéis cobertos pela brapi (órfãos; sem valor, usar=0), "
      "%s em papéis sem brapi com valor pela estimativa agregada (estimado, usar=1), %s sem total documentado (usar=0). "
      "Direitos de subscrição (marcador S): %s linhas `rights`, sem relação documentada (usar=0).\n" % (
          D.get("marcador_orfao_brapi"), D.get("marcador_agregado"), D.get("marcador_sem_total"),
          q("SELECT COUNT(*) FROM evento WHERE kind='rights'")[0][0]))

    # ---------------------------------------------------------------- agregado
    w("## 6. Estimativa agregada (papéis sem valor por ação documentado)\n")
    w("Método (`hibrido`): total documentado do ano / ações em circulação do FRE (posição aprovada mais recente, menos a fração "
      "em tesouraria do ITR/DFP 2020+), lançado nos marcadores de provento do COTAHIST. (a) FRE por classe (ON/PN, exercícios "
      "até 2021, o FRE não traz a tabela depois): cada linha (exercício, classe, data de pagamento) vai para o último marcador da "
      "classe nos 180 dias antes do pagamento. (b) Sem FRE: DFC dividendos/JCP pagos no ano Y, mesmo valor por ação para ON e PN "
      "(unit = ON+PN da composição), repartido **em partes iguais** entre os marcadores do ISIN no ano civil Y. Partes iguais "
      "porque a soma anual não depende da regra e as alternativas testadas pioram: deslocar a janela pela defasagem mediana "
      "ex→pagamento (%s dias) piorou o total (`dfc_lag`); ratear pelo salto de preço usa o retorno do dia, que a regra da "
      "janela não permite. Pagamento (rc6): data do FRE ou, no DFC, último pregão do período do DFC; a antiga (ex + %s dias) "
      "fica em `pay_presumido` (seção 11).\n" % (D.get("caixa_lag_mediano_dias"), D.get("caixa_lag_mediano_dias")))
    w("Validação no subconjunto brapi (por ISIN e ano da data-ex, anos sem evento de quantidade; erro = estimado/brapi − 1). "
      "Anos da janela e parciais: só n e taxas.\n")
    w("| ano | n | mediana erro abs | ±10% | ±25% | viés mediano |\n|---|---:|---:|---:|---:|---:|")
    for ano, n, m, f10, f25, b in q("SELECT ano, n, mediana_erro_abs, frac_10, frac_25, mediana_erro FROM validacao_agregado "
                                    "WHERE metodo='hibrido' ORDER BY ano"):
        if ano != "total" and "2012" <= ano <= "2018":
            w("| %s (janela/parcial) | %d | – | %s | %s | – |" % (ano, n, pct(f10, 1, 0), pct(f25, 1, 0)))
        else:
            w("| %s | %d | %s | %s | %s | %s |" % (ano, n, pct(m or 0, 1, 1), pct(f10 or 0, 1, 0), pct(f25 or 0, 1, 0),
                                                 ("%+.1f%%" % (100 * b)) if b is not None else ""))
    w("\nComparação dos métodos (total de todos os anos):\n")
    w("| método | n | ±10% | ±25% |\n|---|---:|---:|---:|")
    for m, n, f10, f25 in q("SELECT metodo, n, frac_10, frac_25 FROM validacao_agregado WHERE ano='total' ORDER BY metodo"):
        w("| %s | %d | %s | %s |" % (m, n, pct(f10, 1, 0), pct(f25, 1, 0)))
    w("\nPor evento (fora da janela, %s datas): mediana do erro absoluto %s; %s dentro de ±25%% e %s de ±50%%. 2009 não tem DFP "
      "(base começa em 2010) e 2025 tem DFC incompleto/defasado; FRE puro cai a zero depois de 2022.\n" % (
          D.get("agregado_evento_n"), pct(float(D.get("agregado_evento_mediana_erro_abs") or 0), 1, 0),
          pct(float(D.get("agregado_evento_frac_25") or 0), 1, 0), pct(float(D.get("agregado_evento_frac_50") or 0), 1, 0)))
    w("**Decisão:** o método acerta o nível sem viés (viés mediano ~−1%), mas só cerca de metade dos ISIN-anos ficam em ±10% e ~60% em "
      "±25%, e por evento o erro é grande. Serve como **`estimado`** (data registrada pela B3, valor inferido de total "
      "documentado), não como comprovado; não serve para nada que dependa do valor de um provento isolado. Regras propostas "
      "para o cenário pessimista: (i) sem crédito dos estimados (o que `sim.py` já faz com `event_scenario='pess'`); "
      "(ii) cenário intermediário relatado à parte com 50% do valor; (iii) marcadores sem total documentado e órfãos da brapi "
      "contam como afetados na métrica 14.4 mesmo sem crédito; (iv) JCP estimado tratado como bruto (DFC costuma registrar "
      "líquido, o que já puxa para baixo).\n")

    # ---------------------------------------------------------------- saída
    w("## 7. Saídas da bolsa (`saida`, `saida_papel`)\n")
    w("`saida`: uma linha por empresa que parou de negociar (último negócio em qualquer CODBDI até 10 pregões antes de "
      "30/10/2026) ou com registro cancelado desde 2008. `saida_papel`: **uma linha por classe** ativa na saída (último "
      "negócio até 60 pregões antes do da empresa), com o seu próprio último preço e termos; é dela que "
      "`eventos_sim.carrega_para_sim` monta `delist`. Categorias da seção 3.6 (chaves de `EXIT`): SIT_EMISSOR "
      "FALENCIA/LIQUIDACAO primeiro; VOLUNTARIO e OPA (361/02) -> voluntario; INCORPORACAO -> incorporacao; MIGRACAO_RES60 -> "
      "migracao; DE_OFICIO -> oficio; extinção/liquidação pelo motivo; o resto -> outros.\n")
    w("Termos documentados (`documentos_saidas.csv`, rc5): OPA/incorporação em dinheiro -> valor creditado na liquidação "
      "(sem data: leilão + 2 pregões, marcado; OPA sem trava de preço); incorporação em ações -> `merger_shares` (relação, "
      "adquirente) no pregão seguinte ao último negócio, mais provento em dinheiro na data do caixa (mista); troca por BDR -> "
      "`merger_shares` no BDR, vendido a partir do pregão seguinte (seção 3.5); com opções, a padrão citada, senão a só em "
      "ações; falência -> regra da seção 3.6. **Trava de qualidade** das incorporações: (relação x fechamento do adquirente + "
      "dinheiro) / fechamento do alvo no último pregão; fora de ±15% ou confiança baixa -> termos aplicados no caso-base, "
      "saída `estimado` (cenários da seção 3.6 como sensibilidade).\n")
    w("| situação da classe | classes | empresas |\n|---|---:|---:|")
    for st, n, ne in q("SELECT status, COUNT(*), COUNT(DISTINCT cd_cvm) FROM saida_papel GROUP BY 1 ORDER BY 2 DESC"):
        w("| %s | %d | %d |" % (st, n, ne))
    w("\n`documentado` = termos aplicados e aprovados na trava; `estimado` = termos aplicados, mas trava/confiança/opção "
      "falham; `cenario` = sem termos (seção 3.6: último preço −20% / último preço, ou zero na falência); `suspenso` = "
      "parou sem cancelamento (carregado pelo último preço).\n")
    w("Classes com termos aplicados (fora da janela):\n")
    w("| ticker | último negócio | tratamento | valor / relação | adquirente | trava | situação | nota |\n"
      "|---|---|---|---|---|---:|---|---|")
    for tk, ul, tr, v, rel, to, cash, g, st, nota in q(
            "SELECT ticker, ultimo_negocio, tratamento, valor_documentado, relacao, to_isin, dinheiro, razao_gate, status, nota "
            "FROM saida_papel WHERE doc_ref IS NOT NULL ORDER BY ultimo_negocio"):
        if jan(ul):
            continue
        vv = ("R$ %.4g" % v) if v is not None else ("%.6g%s" % (rel, (" + R$ %.4g" % cash) if cash else "") if rel else "")
        w("| %s | %s | %s | %s | %s | %s | %s | %s |" % (tk, ul, tr, vv, to or "", "%.3f" % g if g else "", st,
                                                        (nota or "")[:80]))
    w("\n**Sem termos documentados (cenários da seção 3.6, listados):** Blue Tech (BLUT3/BLUT4, falência sem valor de "
      "saída); Atacadão (CRFB3: relação final das classes de eleição B e C e opção padrão não encontradas); Banco Pan (BPAN4: "
      "relação final não lida); Magnesita (MAGG3: duas alternativas, a em dinheiro 1,67x abaixo do fechamento, a outra em "
      "ações RHI sem preço); Dommo (DMMO3: eleição entre ações de OPCO não listada e resgate, sem padrão); Brisanet (BRIT3: "
      "relação ausente). Rossi (RSID3): suspensão do registro pela CVM, **não é saída** (suspenso, seção 3.6).\n")
    w("Casos apontados pela pesquisa: CESP (CESP3/5/6, confiança baixa; valor implícito ~4,3x o fechamento, a mesma "
      "inconsistência que a pesquisa viu como 0,23) -> `estimado`; AES Brasil: opção 1 padrão (0,9 x 0,762376 Auren + "
      "R$1,15) passa na trava (1,009), a opção 3 em dinheiro (0,70) fica só registrada; Focus (POWE3): total 0,94, dentro "
      "da trava (a parte em ações sozinha explica pouco do preço); Magnesita: cenário. Boa Vista e Clear Sale: opções de "
      "mesmo valor nominal sem padrão -> valor em dinheiro como `estimado`. Terra Santa (SLCE3 + LAND3) -> `estimado` "
      "(formatação duvidosa da relação de LAND3). Units sem linha própria (ex.: MODL11) usam a relação por ação x composição "
      "da unit -> `estimado`.\n")
    w("Gol: a série nova GOLL54 (ISIN `BRGOLLA01PR5`, tipo A01, negociou de 2025-06-12 a 2026-03-27) não entrava em "
      "`papel` (só ISINs ACN/CDA); agora séries A0x com classe de ação e >= 60 pregões entram e são ligadas pelo código do "
      "emissor (Gol = CVM 19569). A troca GOLL4 -> GOLL54 não tem relação documentada (razão de preço 3,95): `convert` não "
      "reconciliado. A OPA das PN (R$0,01145) é creditada na liquidação do leilão (19/02/2026 + 2 pregões), embora o papel "
      "tenha negociado até 27/03/2026 (resgate posterior nos mesmos termos). O mesmo critério trouxe AZUL53/AZUL54 (Azul).\n")
    nj = q("SELECT COUNT(*) FROM saida_papel WHERE doc_ref IS NOT NULL AND ultimo_negocio BETWEEN ? AND ?", *JAN)[0][0]
    w("(%d classes com termos e último negócio dentro da janela omitidas.)\n" % nj)

    # ---------------------------------------------------------------- cobertura
    w("## 8. Cobertura (métrica 14.4, universo líquido aproximado)\n")
    w("Meses-posição jun/2018–out/2026 com `sessoes_neg_252` ≥ 200 e `vol_medio_63` ≥ R$ 2 mi. Situação, em ordem de "
      "precedência: `nao_reconciliado_qtd` (teve desde jun/2018 `split_unknown` ou troca de ISIN sem relação), `estimado_qtd` "
      "(desdobramento estimado antes), `estimado_caixa` (provento estimado no mês, inclusive marcador sem valor), `comprovado` "
      "(só comprovados no mês), `sem_evento`. Afetados = as três primeiras.\n")
    tot = q("SELECT SUM(n) FROM cobertura")[0][0]
    w("| situação | meses-posição | % | listado c/ brapi | listado s/ brapi | deslistado |\n|---|---:|---:|---:|---:|---:|")
    for st, n, a, b, d in q("SELECT status, SUM(n), SUM(n_listado_com_brapi), SUM(n_listado_sem_brapi), SUM(n_deslistado) FROM cobertura "
                            "GROUP BY 1 ORDER BY 2 DESC"):
        w("| %s | %s | %s | %s | %s | %s |" % (st, num(n), pct(n, tot), num(a), num(b), num(d)))
    w("\nFração afetada por ano (média dos meses):\n")
    w("| ano | posições/mês | afetados | dos quais listado s/ brapi | deslistado |\n|---|---:|---:|---:|---:|")
    for ano, n, af, sb, dl in q("SELECT substr(data_ref,1,4), SUM(n)*1.0/COUNT(DISTINCT data_ref), "
                                "SUM(CASE WHEN status IN ('nao_reconciliado_qtd','estimado_qtd','estimado_caixa','imputado') THEN n END)*1.0/SUM(n), "
                                "SUM(CASE WHEN status IN ('nao_reconciliado_qtd','estimado_qtd','estimado_caixa','imputado') THEN n_listado_sem_brapi END)*1.0/SUM(n), "
                                "SUM(CASE WHEN status IN ('nao_reconciliado_qtd','estimado_qtd','estimado_caixa','imputado') THEN n_deslistado END)*1.0/SUM(n) "
                                "FROM cobertura GROUP BY 1 ORDER BY 1"):
        w("| %s | %.0f | %s | %s | %s |" % (ano, n, pct(af, 1), pct(sb, 1), pct(dl, 1)))
    w("\nNo último mês, %s ISINs líquidos; %s sem brapi. A lacuna residual por situação está nas colunas: o que é `listado s/ "
      "brapi` cai se a brapi for baixada para esses tickers; o que é `deslistado` não tem essa saída (só FRE/IPE/fato relevante). "
      "`listado c/ brapi` afetado vem de eventos que a própria brapi não traz (ex.: bonificações ITSA 2022, KLBN 2024, POMO 2024; "
      "cisões ITUB/XP 2021 e VAMO 2024).\n" % (D.get("liquidos_ultimo_mes"), D.get("liquidos_ultimo_mes_sem_brapi")))

    # ---------------------------------------------------------------- documentos
    w("## 9. Termos documentados por pesquisa e uso como sinal\n")
    w("`base/documentos_eventos.csv` (chave `evento.id`; os ids são estáveis entre execuções pela tabela `id_registro`) e "
      "`base/documentos_saidas.csv` (chave `cd_cvm`, senão ISIN/ticker) são lidos se existirem; arquivo ausente, vazio, "
      "com colunas faltando ou linhas malformadas não interrompe o build (testado). Cada linha fica em `documento_ingestao`; "
      "cada valor aplicado leva `doc_ref` = arquivo:linha. Relações em texto livre são lidas ('0,18 ação por ação', "
      "'1 BDR para cada 43,3128 ações'). Arquivos nesta execução: eventos %s; saídas %s.\n" % (
          D.get("doc_eventos_arquivo"), D.get("doc_saidas_arquivo")))
    w("| arquivo | resultado | linhas |\n|---|---|---:|")
    for a, r, n in q("SELECT arquivo, resultado, COUNT(*) FROM documento_ingestao GROUP BY 1,2 ORDER BY 1,2"):
        w("| %s | %s | %d |" % (a, r, n))
    w("\nLinhas de evento não aplicadas (fora da janela) e `sem_evento` de confiança baixa: o candidato só é descartado se o "
      "papel **não** for a classe da empresa no universo naquela data (papel líquido de maior volume da empresa no fim de "
      "mês anterior); caso contrário fica `nao_reconciliado` (`mantido_baixa_universo`).\n")
    w("| linha | id | resultado | detalhe |\n|---|---|---|---|")
    for ln, i, r, det in q("SELECT linha, id_doc, resultado, detalhe FROM documento_ingestao WHERE arquivo LIKE 'documentos_eventos%' "
                           "AND resultado NOT LIKE 'aplicado%' ORDER BY arquivo, linha"):
        w("| %d | %s | %s | %s |" % (ln, i, r, det[:110]))
    w("\nOs dois arquivos (`documentos_eventos*.csv`, em ordem de nome) são lidos juntos. Um id em mais de uma linha só é "
      "aplicado uma vez: linhas sem termos cedem à que tem termos (`sem_termos_substituido`), termos iguais viram "
      "`duplicado`, e termos divergentes não são aplicados (`conflito`; nesta execução: %s). Coluna `linha` acima: "
      "posição no seu arquivo (ver `documento_ingestao.arquivo`)." % (D.get("doc_conflitos") or "nenhum"))
    u1, u0 = q("SELECT SUM(uso_sinal), SUM(1-uso_sinal) FROM evento WHERE kind IN ('div','jcp') AND usar_no_sim=1")[0]
    w("\n`uso_sinal` (proventos com usar=1): %s com valor por ação documentado (brapi ou documento), utilizável em sinal a "
      "partir de `sinal_disponivel_em` (brapi `approved`, senão a data-ex); %s estimativas agregadas com `uso_sinal=0` "
      "(só contabilidade da carteira; sinais usam DFC caixa pago). A brapi é lida por inteiro a cada execução: %s tickers "
      "nesta base; papéis recém-cobertos passam de estimativa agregada a comprovado sem mudança de código.\n" % (
          num(u1 or 0), num(u0 or 0), D.get("brapi_tickers")))

    # ---------------------------------------------------------------- perguntas
    w("## 10. Decisões (rc5), perguntas em aberto e ambiguidades da especificação\n")
    w("Decisões do coordenador incorporadas (rc5):\n")
    w("- **Data do FRE:** o registro da B3 vale como data-ex quando é a primeira mudança de DISMES com marcador de quantidade "
      "e razão de preço em ±15%% da documentada, até **180 dias** depois da aprovação (%s casos); depois disso, `estimado` (%s). "
      "A defasagem fica na `nota`." % (D.get("qtd_fre_defasagem_ate_180"), D.get("qtd_fre_estimado_acima_180")))
    w("- **Dois documentos** (brapi e FRE) com a mesma razão + DISMES na data documentada + marcador = `comprovado` mesmo com o "
      "preço fora de ±15%%; c5=0 e o motivo na `nota` (%s casos; ex.: IRBR3 2023-01-25, 30:1)." % D.get("qtd_brapi_dois_documentos"))
    w("- **Termos de pesquisa:** fator + data da B3 + preço em ±15%, ou dois documentos -> split comprovado; cisão -> `inkind`; "
      "redução de capital/dividendo extraordinário -> provento; `sem_evento` -> candidato com usar=0; saídas: "
      "`valor_documentado` creditado na liquidação, `merger_shares` com relação, adquirente e dinheiro, e a data documentada "
      "como sessão de saída quando não há DT_CANCEL; confiança baixa -> `estimado`.")
    w("- **Saídas documentadas:** OPA em dinheiro na liquidação (leilão + 2 pregões se faltar); incorporação em ações/mista/"
      "BDR por `merger_shares` (+ dinheiro); opção padrão citada, senão a só em ações; trava de ±15% no valor implícito das "
      "incorporações (não nas OPAs); confiança baixa -> `estimado`; termos por classe (`saida_papel`); Rossi suspenso; "
      "Blue Tech, Atacadão B/C e Banco Pan sem termos (cenários).")
    w("- **`sem_evento` de confiança baixa** só descarta o candidato fora da classe negociada do universo.")
    w("- **Segundo arquivo de eventos** (`documentos_eventos_2.csv`): lido junto, um id aplicado uma vez, conflitos não "
      "aplicados. JSLG3 2020: ISIN separado por data (dois emissores), sem evento de quantidade; GOLL4 -> GOLL54: `convert` "
      "1:1 com alerta de diluição; LIGT3 2021: grupamento + desdobramento líquido 1:1, descartado; SYNE3 2021-12-20: "
      "R$8,19/ação em dinheiro (confirma o valor da brapi), o salto maior é movimento de mercado. Continuam sem termos ou de "
      "baixa confiança: SHUL4 2021, ATOM3 2022 e 2024, JFEN3 2023 (fator inferido da contagem de ações, estimado), RCSL4 "
      "2023 (presumido, estimado), AZUL53 2026-02-19 (estimado).")
    w("- **brapi atualizada** é lida sem mudança de código; **`uso_sinal`** separa valores documentados (sinal) de estimativas "
      "agregadas (só contabilidade).\n")
    w("Perguntas e ambiguidades restantes:\n")
    w("1. **Dois documentos com preço muito diferente** (seção 4): a regra aceita discrepâncias acima de 20%; pode valer um "
      "limite (ex.: 50%) além do qual o caso vai para revisão.")
    w("2. **Documento sem salto de preço** (ex.: grupamento 100:1 + desdobramento 1:100 do Itaú em 2011, só o primeiro na brapi): "
      "uso a razão composta do FRE; fator líquido 1 fica registrado com usar=0.")
    w("3. **`split_unknown` sem prazo.** A regra bloqueia compras até o fim; na métrica 14.4 conto o papel como afetado desde o "
      "evento (a partir de jun/2018). Vários são eventos reais que a brapi não traz; reconciliar com fato relevante (PDF do IPE, "
      "não baixado) reduz a exposição.")
    w("4. **Marcadores ESPECI.** A especificação cita ED/EJ/EB; os dados também têm EG (grupamento), EX (diversos), ER "
      "(rendimento/restituição), EC (cisão), ES (subscrição), ATZ e combinações, e o marcador persiste depois do evento. A "
      "compatibilidade adotada está na seção 4.")
    w("5. **Direitos de subscrição** sem relação documentada: o simulador precisa de `ratio`; ficaram usar=0. Cisões (marcador C, "
      "brapi CIS RED CAP) e espécie sem papel/relação documentados ficam `split_unknown`.")
    w("6. **Incorporação paga em ações sem relação documentada:** a especificação manda usar termos documentados; sem eles ficou "
      "a saída da seção 3.6. Relação implícita nos preços não foi usada como documento.")
    w("7. **Estimativa agregada** usa totais conhecidos só depois (DFP do ano, FRE): é reconstrução do que o acionista recebeu, não "
      "sinal; não entra em decisão. Confirmar que isso é aceitável para `estimado`.")
    w("8. **Universo da cobertura** é aproximado (por ISIN, sem a regra de 3 DFP nem a classe de maior volume) e não inclui a "
      "correção por IPCA do volume mínimo.")
    w("9. **Sem vínculo / baixa confiança** em `papel` estão concentrados em empresas extintas antes de 2012 (Unibanco, Telemar, "
      "Brasil Telecom, VCP); conferir manualmente antes de rodar a janela.")
    L.extend(secao_rc6(db, q, D))
    L.extend(secao_rc6_correcoes(q))
    open(out, "w").write("\n".join(L) + "\n")


def _rend_liquido(db):
    """Rendimento por evento (valor / fechamento anterior no lote-padrão) dos proventos com usar_no_sim=1 no universo
    líquido (ISIN-mês com sessoes_neg_252 >= 200 e vol_medio_63 >= 2e6, mês da data-ex), jun/2018-out/2026. Só datas
    de evento fora da amostra reservada: não é retorno."""
    import bisect
    import eventos_base
    pc = sqlite3.connect("file:%s?mode=ro" % eventos_base.PRECOS, uri=True)
    ec = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
    mes = {}
    for d in pc.execute("SELECT DISTINCT data_ref FROM liquidez_mensal WHERE data_ref >= '2018-06-01'"):
        mes[d[0][:7]] = d[0]
    liq = set(pc.execute("SELECT data_ref, isin FROM liquidez_mensal WHERE data_ref >= '2018-06-01' AND "
                         "sessoes_neg_252 >= 200 AND vol_medio_63 >= 2e6").fetchall())
    rows = ec.execute("SELECT isin, ticker, ex, value_per_share, status, fontes FROM evento WHERE kind IN ('div','jcp') "
                      "AND usar_no_sim=1 AND value_per_share IS NOT NULL AND ex BETWEEN '2018-06-01' AND '2026-10-30'").fetchall()
    serie = {}
    out = []
    for isin, tk, ex, v, st, f in rows:
        if (mes.get(ex[:7]), isin) not in liq:
            continue
        if isin not in serie:
            serie[isin] = pc.execute("SELECT data, fechamento FROM cotacao WHERE isin=? AND data >= '2018-01-01' AND "
                                     "codbdi='02' ORDER BY data", (isin,)).fetchall()
        sr = serie[isin]
        i = bisect.bisect_left(sr, (ex,)) - 1
        if i >= 0 and sr[i][1]:
            out.append((tk, ex, v, sr[i][1], v / sr[i][1], st, f))
    pc.close()
    ec.close()
    return out


def secao_rc6(db, q, D):
    """Seção 11 (rc6): momento do caixa e valores estimados."""
    L = []
    w = L.append
    dev = "ex BETWEEN '2018-06-01' AND '2026-10-30'"
    w("\n## 11. rc6: momento do caixa e valores estimados\n")
    w("Revisão externa: o caixa dos proventos estimados entrava em K^op numa data presumida (ex + 27 dias nos 1.497 "
      "estimados por total agregado usados em jun/2018–out/2026, ex + 30 dias em 22 linhas da brapi sem data de "
      "pagamento), antes de o pagamento ser conhecido; esse caixa financiava compras e alimentava a reserva. Além disso, "
      "valores estimados muito errados (QGEP3 2019 = 246% do preço; ENAT3 2020 = 201%, 2022 = 192%, 2021 e 2023 ≈ 33%; "
      "SMLS3 2021 = 16%; BRFS3 2025 = 11%; CPLE6 2021 = 11%) e 195 proventos com pagamento antes da data-ex.\n")
    w("**Regra A (data de pagamento):** (1) data documentada (brapi `pay_date`; FRE `dt_pagamento` do total que originou a "
      "estimativa; liquidação documentada; pesquisa em `base/documentos_pagamento.csv`, com link), válida se não for anterior "
      "à data-ex documentada (FRE: e até 400 dias depois); se a data-ex registrada pela B3 vier depois (sem negócio), o "
      "crédito é na data-ex. (2) Sem data documentada: **data-limite**: DFC do ano Y -> último pregão do período do DFC; "
      "demais -> último pregão do exercício social seguinte ao da data-ex. (3) A data presumida antiga fica em "
      "`pay_presumido`. Coluna `pagamento` ∈ {documentado, data_limite}; `status` (valor) não muda. "
      "`eventos_sim.carrega_para_sim(..., momento_pagamento='data_limite'|'presumido')` (base | sensibilidade otimista) e "
      "`credito_estimado` = estimado ou data-limite, por evento.\n")
    w("**Eventos de caixa com usar_no_sim=1, jun/2018–out/2026, por `pagamento` e `status`:**\n")
    w("| pagamento | comprovado | estimado | total |\n|---|---:|---:|---:|")
    tab = {}
    for pg, st, n in q("SELECT pagamento, status, COUNT(*) FROM evento WHERE kind IN ('div','jcp') AND usar_no_sim=1 AND "
                       + dev + " GROUP BY 1, 2"):
        tab.setdefault(pg, {})[st] = n
    for pg in ("documentado", "data_limite"):
        t = tab.get(pg, {})
        w("| %s | %s | %s | %s |" % (pg, num(t.get("comprovado", 0)), num(t.get("estimado", 0)), num(sum(t.values()))))
    orig = q("SELECT CASE WHEN fontes LIKE '%agregado:fre:%' THEN 'agregado FRE' WHEN fontes LIKE '%agregado:dfc:%' "
             "THEN 'agregado DFC' WHEN fontes LIKE 'brapi:%' THEN 'brapi' ELSE 'documento' END, pagamento, COUNT(*) "
             "FROM evento WHERE kind IN ('div','jcp') AND usar_no_sim=1 AND " + dev + " GROUP BY 1, 2 ORDER BY 1, 2")
    w("\nPor origem: " + "; ".join("%s %s %s" % (o, pg, num(n)) for o, pg, n in orig) + ".\n")
    w("**As 22 linhas da brapi sem data de pagamento** (pesquisa WebSearch/WebFetch em RI, notícias com os termos "
      "oficiais e agregadores; sem Firecrawl nem rad.cvm.gov.br; links em `documentos_pagamento.csv`): %s documentadas "
      "(RAPT3 e RAPT4 2019-05-07: pagamento 2019-05-15, RI da Randon; VALE3 2019-12-27: JCP suspenso depois de "
      "Brumadinho e pago em 2020-08-07, formulário 6-K da Vale na SEC); %s com prazo documentado (ROMI3 2020-03-24: 'até o "
      "final do exercício social de 2021', igual à data-limite); %s pesquisadas sem data (GGBR4 2020-12-22 e EGIE3 2026-08-21: 'data a ser informada'; KEPL3 "
      "2021-10-13: restituição de capital sujeita à oposição de credores; HYPE3 x3, EUCA4 x3, CSMG3 x3: agregadores repetem a "
      "data-com); 6 não pesquisadas (BRSR3 2018, ARML3 x2, RIAA3 x3). Todas as não documentadas vão para a data-limite "
      "(fim do exercício seguinte).\n" % (D.get("pagamento_pesquisa_documentado", 0),
                                         D.get("pagamento_pesquisa_limite_documentado", 0),
                                         D.get("pagamento_pesquisa_sem_data", 0)))
    # 195 pagamentos antes da data-ex (base rc5)
    w("**195 proventos com pagamento antes da data-ex (base rc5)**, por causa (toda a base 2008–2026; %s no período de "
      "desenvolvimento):\n" % 19)
    w("| causa | n | tratamento rc6 |\n|---|---:|---|")
    w("| brapi `pay_date` = data-com (erro do dado) | %s | data inválida: data-limite, marcada; a data antiga fica em `pay_presumido` |"
      % num(int(D.get("pagamento_brapi_pay_date_igual_data_com", 0))))
    w("| brapi `pay_date` num dia sem pregão entre a data-com e a data-ex (erro do dado) | %s | idem |"
      % num(int(D.get("pagamento_brapi_pay_date_dia_sem_pregao_antes_da_ex", 0))))
    ndoc = q("SELECT COUNT(*) FROM evento WHERE kind IN ('div','jcp') AND fontes LIKE 'doc:%' AND nota LIKE "
             "'%antes da data-ex registrada%'")[0][0]
    w("| data-ex deslocada: o papel não negociou entre a data-ex documentada e o pagamento (pagamento documentado é válido) "
      "| %s | crédito na data-ex registrada (nada entra em K^op antes do direito) |" % num(
          int(D.get("pagamento_documentada_antes_da_ex_deslocada_credito_na_ex", 0)) - ndoc))
    w("| documento: liquidação em dinheiro (POWE3/Focus 2022) antes da data-ex convencional (pregão seguinte ao último "
      "negócio) | %s | idem, crédito na data-ex |" % ndoc)
    w("\nDepois da rc6: %s proventos com pagamento antes da data-ex.\n" % q(
        "SELECT COUNT(*) FROM evento WHERE kind IN ('div','jcp') AND pay < ex")[0][0])
    # causas
    w("**Causas dos valores estimados errados (corrigidas em `eventos_caixa.py`):**\n")
    w("1. **Ações em circulação (`acoes_em`)**: para cada data de aprovação do capital no FRE valia a primeira linha lida, de "
      "qualquer tipo; para QGEP/Enauta (cd 22365) era a de um aumento isolado de 10,4 mi de ações, não os 265,8 mi da versão "
      "mais recente (25x; QGEP3 2019, ENAT3 2020–2023). Linhas 'Emitido/Subscrito' de aumentos também viravam o total (BNBR3 "
      "2024: 12,3 mi em vez de 98,7 mi). Agora: só o tipo de maior prioridade que a empresa informa, a versão mais recente "
      "por data, a composição do capital do DFP/ITR 2020+ como leitura adicional, escala x1000 da composição corrigida, "
      "reconciliação da seção 3.4 (fora de [0,67; 1,5] sem evento: descartada, salvo nova base confirmada) e "
      "desdobramentos/grupamentos registrados entre a referência e a data (FESA 2024 4x, BIDI 2019 6x). Contadores: %s "
      "leituras de composição com escala corrigida, %s corrigidas na sequência, %s leituras já com desdobramento pendente, "
      "%s novas bases, %s descartadas." % (
          D.get("agregado_composicao_escala_corrigida"), D.get("agregado_leitura_escala_corrigida_na_sequencia"),
          D.get("agregado_leitura_ja_com_desdobramento"), D.get("agregado_leitura_nova_base"),
          D.get("agregado_leitura_descartada")))
    w("2. **Linhas do FRE duplicadas entre versões**: a view `v_dividendos_unico` traz a mesma distribuição de novo quando "
      "uma versão posterior muda a data de pagamento (Copel 2019: JCP com pagamento 2020-06-29 e 2020-09-30), contada duas "
      "vezes; ou a versão nova reescreve o valor (QGEP 2018). Agora só a versão mais recente do FRE para cada exercício "
      "(%s linhas de versões antigas fora)." % D.get("agregado_fre_linha_versao_antiga"))
    w("3. **Linhas com a mesma chave na versão sobrescreviam-se** (dois JCP da Copel 2020 com a mesma data): agora somadas "
      "(%s)." % D.get("agregado_fre_linha_somada_mesma_chave"))
    w("4. **Total por classe x total**: %s grupos em que o FRE repete o montante total em ON e PN (Gerdau 2009, Metalúrgica "
      "Gerdau 2019, BTG, Tietê, Moderna); com N_on/N_pn fora de [0,9; 1,1], o montante é dividido pelo total de ações." %
      D.get("agregado_fre_total_repetido_nas_classes"))
    w("5. **Escala do montante do FRE**: %s exercícios com total ~1000x o DFC pago no ano ou no seguinte ficam de fora "
      "(o híbrido usa o DFC)." % D.get("agregado_fre_exercicio_escala_incompativel_dfc"))
    w("6. **DFC**: sinal correto (todas as linhas <= 0); escopo: o período agora é o do próprio DFP (dt_ini–dt_fim, %s "
      "DFPs não civis ou parciais), não o ano civil; a data-limite é o fim desse período.\n" % 352)
    # trava
    w("**Trava de plausibilidade dos valores estimados** (todas as estimativas agregadas, não só as listadas): valor por "
      "evento > 15%% do fechamento anterior, ou soma estimada do ISIN no ano > 30%% do fechamento médio -> não creditado "
      "(usar_no_sim=0, `credito_bloqueado`=1, motivo na nota; o simulador recebe o evento com valor zero e o mês-posição "
      "conta como afetado na 14.4). Limiares conferidos com os comprovados: no universo líquido, %s de %s comprovados "
      "passam de 10%% do preço (reduções de capital, incorporações em dinheiro, dividendos extraordinários reais), %s passam "
      "de 15%%; os limiares não cortariam proventos ordinários. Removidos: %s eventos pela regra por evento e %s pela anual "
      "(de %s estimativas candidatas, 2008–2026); no período de desenvolvimento, %s.\n" % (
          "{c10}", "{cn}", "{c15}", D.get("trava_removidos_evento"), D.get("trava_removidos_ano"),
          D.get("trava_candidatos"),
          q("SELECT COUNT(*) FROM evento WHERE credito_bloqueado=1 AND " + dev)[0][0]))
    rows = q("SELECT ticker, ex, value_per_share, fontes, nota FROM evento WHERE credito_bloqueado=1 AND " + dev)
    import re
    lst = []
    for tk, ex, v, f, nota in rows:
        m = re.search(r"(\d+\.\d)% do fechamento (anterior|médio)", nota or "")
        lst.append((float(m.group(1)) if m else 0.0, tk, ex, v, f.split("agregado:")[-1], m.group(2) if m else ""))
    lst.sort(reverse=True)
    w("| ticker | data-ex | valor/ação | % do fechamento | regra | origem |\n|---|---|---:|---:|---|---|")
    for y, tk, ex, v, f, rg in lst[:12]:
        w("| %s | %s | %s | %s%% | %s | %s |" % (tk, ex, ("%.4g" % v).replace(".", ","), ("%.1f" % y).replace(".", ","),
                                               "evento" if rg == "anterior" else "ano", f))
    w("")
    # rendimento no universo líquido
    rl = _rend_liquido(db)
    n, ne = len(rl), sum(1 for x in rl if x[5] == "estimado")
    ys, ye = sum(x[4] for x in rl), sum(x[4] for x in rl if x[5] == "estimado")
    cp = [x[4] for x in rl if x[5] == "comprovado"]
    L[:] = [x.replace("{c10}", str(sum(y > 0.10 for y in cp))).replace("{cn}", num(len(cp)))
            .replace("{c15}", str(sum(y > 0.15 for y in cp))) for x in L]
    w("**Universo líquido** (ISIN-mês com `sessoes_neg_252` >= 200 e `vol_medio_63` >= R$ 2 mi, jun/2018–out/2026): "
      "antes (rc5) 303 estimados de 4.453 proventos e **16,2%%** da soma do rendimento por evento (valor / fechamento "
      "anterior); agora %s de %s e **%s%%**. Maiores estimados restantes: %s.\n" % (
          num(ne), num(n), ("%.1f" % (100 * ye / ys if ys else 0)).replace(".", ","),
          ", ".join("%s %s %s%%" % (x[0], x[1], ("%.1f" % (100 * x[4])).replace(".", ",")) for x in
                    sorted([x for x in rl if x[5] == "estimado"], key=lambda x: -x[4])[:5])))
    # distribuição crédito - presumido
    import datetime as _dt
    dd = []
    por = {}
    for pay, pp, f in q("SELECT pay, pay_presumido, fontes FROM evento WHERE kind IN ('div','jcp') AND usar_no_sim=1 "
                        "AND pay_presumido IS NOT NULL AND " + dev):
        x = (_dt.date.fromisoformat(pay) - _dt.date.fromisoformat(pp)).days
        dd.append(x)
        o = "FRE" if "agregado:fre" in f else "DFC" if "agregado:dfc" in f else "brapi" if f.startswith("brapi") else "doc"
        por.setdefault(o, []).append(x)
    def qs(v):
        v = sorted(v)
        k = lambda p: v[min(len(v) - 1, int(p * (len(v) - 1)))]
        return "n %d, mín %d, p10 %d, mediana %d, p90 %d, máx %d, < 0: %d" % (len(v), v[0], k(.1), k(.5), k(.9), v[-1],
                                                                           sum(x < 0 for x in v))
    w("**Data do crédito − data presumida (dias)**, proventos com `pay_presumido` (usar_no_sim=1, jun/2018–out/2026): "
      "%s.\n" % qs(dd) if dd else "")
    for o in sorted(por):
        w("- %s: %s" % (o, qs(por[o])))
    w("\nNegativos: estimativas do FRE cuja data documentada vem antes de ex + 27 dias (o FRE documenta o pagamento; a data "
      "presumida era mais tarde).\n")
    w("**Simulador (`qmodv3/sim.py`)**: proveniência do caixa estimado por conta (K^op, K^res, K^lib) e D^rec estimado, "
      "pro rata (débitos levam a fração estimada da conta; CDI mantém as frações; transferências levam a fração ao destino), "
      "sem mudar nenhum número do motor (`Params.rastreio_caixa`); `Sim.caixa_estimado()` relata créditos estimados, razão "
      "para aportes e para os proventos, compras financiadas por caixa estimado (ordinárias e extras) e a fração máxima e "
      "média de caixa estimado + D^rec estimado em W. `event_scenario`: base, '50' (estimados a 50%) e pess. Testes: "
      "`tests/test_caixa_estimado.py` (6 casos à mão e 360 pares de simulações com rastreio ligado/desligado).\n")
    w("**Em aberto (rc6):** VALE3 2019-12-27 (JCP com pagamento suspenso; a data-limite de dez/2020 só vale se tiver sido "
      "pago em 2020); a convenção 'liquidação + 2 pregões' da seção 3.6 continua como `documentado` (%s caso); "
      "`pit.acoes_circulacao` tem os mesmos problemas de escala x1000 da composição (EMAE, ETER, MERC, BMIN: N 1000x "
      "abaixo ou acima), não corrigidos aqui (pit.py fora do escopo); PN de várias classes usam o N total de PN.\n"
      % D.get("pagamento_convencao_d2", 0))
    return L


# Casos corrigidos antes da etapa 0 (rc6, 03/11/2026): achados pelos meses extremos da EW (relatorio_benchmarks.md, A2) e
# pela sensibilidade B12. (rótulo, ids de evento ou ISIN de saida_papel a mostrar, termos, fonte, correção)
CORRECOES_RC6 = [
    ("PCAR3 ago/2023 (GPA: entrega do Éxito)", "ev:19326,18125",
     "1 BDR EXCO32 (= 4 ações ON do Éxito) por ação PCAR3; data-com 22/08/2023, ex 23/08/2023, crédito 25/08/2023. "
     "Salto de abertura 13,27 / 1º fechamento do EXCO32 14,35 = 0,925",
     "https://analisa.genialinvestimentos.com.br/acoes/pao-de-acucar/gpa-pcar3-caiu-66-mas-voce-nao-deve-entrar-em-panico-entenda ; "
     "https://www.suno.com.br/noticias/?p=446419 ; https://www.moneytimes.com.br/acao-do-gpa-pcar3-desaba-26-com-spin-off-do-exito/ ; "
     "https://www.marketscreener.com/quote/stock/ALMACENES-EXITO-S-A-9059185/news/Almacenes-Exito-S-A-Fato-Relevante-44683331/",
     "linha `documentos_eventos_2.csv:32` (cisao_em_acoes, EXCO32/BREXCOBDR000): a espécie estimada de 1 VALE3 (destino "
     "desconhecido da brapi 'REST CAP ACOES'; a relação 1 estava certa) sai e entra a espécie comprovada em BDR; o BDR está "
     "no COTAHIST (CODBDI 35) e fica fora do universo (vendido a partir do pregão seguinte, seção 3.5)"),
    ("CESP3/5/6 mar/2022 (incorporação pela VTRM/Auren)", "sp:BRCESPACNOR3,BRCESPACNPA6,BRCESPACNPB4",
     "1,544114302635 ON VTRM (AURE3) + 0,022434625149 PN resgatáveis a R$ 17,829582502256 (= R$ 0,40) por ação CESP, "
     "qualquer classe; último pregão 25/03/2022, AURE3 desde 28/03/2022, dinheiro em 30/03/2022. Valor implícito / "
     "fechamento: 1,007 (CESP3), 1,029 (CESP5), 1,019 (CESP6)",
     "https://www.marketscreener.com/quote/stock/CESP-PRF-B-6492818/news/CESP-Companhia-Energetica-de-Sao-Paulo-Material-Fact-Final-Approval-of-Corporate-Reorganization-39845738/ ; "
     "https://analisa.genialinvestimentos.com.br/acoes/auren/cesp-empresa-anuncia-cronograma-da-incorporacao-societaria",
     "`documentos_saidas.csv:21`: relação 6,567904669174 -> 1,544114302635 e confiança baixa -> alta (Fato Relevante). A relação "
     "antiga era a de antes do grupamento das ações da VTRM (as duas relações, ON e PN, divididas por 4,2535). Saída "
     "`documentado` (era estimada, valor implícito 4,2x o fechamento). O dinheiro de R$ 0,40 chega só no merger_shares "
     "(eventos_sim), não também como provento"),
    ("BRPR3 abr/2023 (1ª redução de capital)", "ev:19288,3523",
     "R$ 109,897567887586 em dinheiro por ação (pagamento até 19/04/2023) + 1 cota do FII BRPR Corporate Offices (BROF11) "
     "por ação, entregue em 05/04/2023 (data-base 04/04, ex 05/04); BROF11 fechou R$ 63,52 no 1º pregão",
     "https://marketscreener.com/quote/stock/BR-PROPERTIES-S-A-6500847/news/BR-Properties-S-A-Notice-to-Shareholders-Capital-Reduction-43351968 ; "
     "https://investnews.com.br/financas/primeiro-fii-da-br-properties-estreia-com-queda-de-40-na-b3/amp/",
     "`documentos_eventos.csv:31`: dinheiro R$ 110 (notícia) -> 109,897567887586 (aviso), data-com 04/04/2023; "
     "`documentos_pagamento.csv`: prazo 19/04/2023 (antes: data-limite 02/01/2025). A parte em cotas não estava na base e o "
     "FII não está em `precos.sqlite` (FIIs descartados): `documentos_eventos_2.csv:33` credita o equivalente em dinheiro "
     "pelo 1º fechamento do BROF11 (R$ 63,52), **estimado** (valor inferido; cenários 50% e zero da seção 3.5)"),
    ("BRPR3 ago/2023 (2ª redução de capital + grupamento 25:1), −82%", "ev:3525,3526",
     "R$ 63,0532989423996 por ação de antes do grupamento (R$ 732 mi / 11.610.812 ações), data-base 30/08/2023, ex 31/08/2023, "
     "restituído em 14/09/2023; grupamento 25:1 no mesmo dia. (76,44 − 63,05) × 25 = 334,7 contra abertura 325,03",
     "https://financenews.com.br/2023/08/br-properties-brpr3-grupamento-de-acoes-passa-a-ser-efetivo-a-partir-desta-quinta-31/ ; "
     "https://investnews.com.br/negocios/br-properties-aprova-reducao-de-capital-de-r-732-mi-e-grupamento-de-acoes/amp/ ; "
     "https://www.b3.com.br/data/files/F8/50/14/9B/FA8AA8102F9819A8AC094EA8/Edital%20de%20OPA%20Cancelamento%20BRP%20_v%20final_.pdf",
     "o dinheiro estava na linha do grupamento (`documentos_eventos.csv:32`, tipo grupamento), cujo `dinheiro_por_acao` o "
     "leitor não aplica (agora o ingestor avisa); nova linha `documentos_eventos_2.csv:34` (reducao_capital_dinheiro), "
     "comprovado, pagamento documentado 14/09/2023. Aplicado antes do grupamento (ordem da seção 3.5). Mês: −82% -> −6%"),
    ("BRPR3 out/2023 (OPA de cancelamento), −82%", "sp:BRBRPRACNOR9",
     "OPA a R$ 114,06 (15/09/2023) atualizado pela Selic: R$ 115,16 no leilão de 16/10/2023, liquidação 18/10/2023 (edital B3). "
     "Fechamentos do COTAHIST: 630,00 (29/09/2023), 410,01 (02/10), 165,01 (04/10), 128,00 (18/10)",
     "https://www.b3.com.br/data/files/F8/50/14/9B/FA8AA8102F9819A8AC094EA8/Edital%20de%20OPA%20Cancelamento%20BRP%20_v%20final_.pdf",
     "nenhuma: termos comprovados; a queda é do preço (17.205 ações em circulação, poucos negócios) convergindo ao preço da OPA. "
     "Movimento real de preço"),
    ("TESA3 ago/2021 (SLC + Terra Santa Propriedades Agrícolas), B12", "sp:BRTESAACNOR9",
     "0,08588495 SLCE3 (incorporação de ações) + 3,32367074 LAND3 (redução de capital) por ação TESA3; início de negociação "
     "02/08/2021, crédito 04/08/2021; valor implícito / fechamento 1,120",
     "https://www.marketscreener.com/quote/stock/TERRA-SANTA-AGRO-S-A-31816209/news/Terra-Santa-Agro-S-A-Material-Fact-Conclusion-of-the-Combination-of-Business-of-SLC-Agr-cola-an-36039322/",
     "`documentos_saidas.csv:13`: Fato Relevante de conclusão confirma '3.32367074 shares of TS Agro' (a notícia trazia "
     "'3.323.67074'); `eventos_docs.INTERPRETA[20354]` deixa de forçar `estimado`: saída documentada, espécie e incorporação "
     "comprovadas (mesma relação)"),
    ("VAMO3 dez/2024 (cisão da Automob), B12", "ev:19320",
     "1,15136366 AMOB3 por ação VAMO3 de 13/12/2024; AMOB3 desde 16/12/2024",
     "https://www.analisedeacoes.com/noticias/automob-amob3-estreia-na-b3-apos-fusao-com-a-vamos-vamo3/ ; "
     "https://financenews.com.br/2024/12/acoes-da-automob-amob3-serao-negociadas-na-b3-a-partir-desta-segunda-16/",
     "`documentos_eventos.csv:37`: segunda fonte independente com a mesma relação: comprovado (seção 3.5, critério 5)"),
    ("BBRK3 set/2018 (grupamento 10:1), B12", "ev:1803",
     "10 ações -> 1 (FRE, aprovação 16/08/2018, e comunicado de 17/07/2018); ex 18/09/2018. Abertura 3,25 / (0,30 × 10) = 1,08; "
     "o fechamento (3,72, +24%) é a máxima do dia",
     "https://www.moneytimes.com.br/brasil-brokers-ira-agrupar-acoes-na-proporcao-de-10-para-1/ ; FRE 2018 (dados abertos da CVM, já na base)",
     "código: `eventos_docs._evento` aceita como segundo documento o fator do FRE que `eventos_qtd` registrou na nota "
     "('FRE documenta fator X') quando ele concorda com a linha; o grupamento fica comprovado. Só este evento muda"),
    ("JBDU4 ago/2021 (desdobramento), B12: não resolvido", "ev:9811",
     "FRE: fator 4; Bloomberg Línea: 'três ações novas por uma' (= 1 -> 4); lista de proventos da Acionista: 'Cada ação vira "
     "3 ações', ex 27/08/2021. Razão fechamento / véspera: JBDU4 0,289, JBDU3 0,272 (fator 4: 0,25; fator 3: 0,333); as máximas do dia (2,05 e 3,55) são +28% sobre "
     "o fator 4, como no título da notícia",
     "https://www.bloomberglinea.com.br/2021/08/27/centenaria-jb-duarte-criadora-do-oleo-maria-vira-blue-tech-solutions-acoes-sobem-28/ ; "
     "https://acionista.com.br/wp-content/uploads/2021/08/PROVENTOS_18.08.2021.01.pdf",
     "mantido **estimado** com fator 4 (documentos em conflito, nenhum documento oficial encontrado); a materialidade da seção "
     "14.4 se aplica. JBDU3 segue comprovado pelo FRE e pelo preço (±15%)"),
]


def secao_rc6_correcoes(q):
    """Seção 12: correções de eventos feitas antes da etapa 0 (rc6), com fonte e estado atual na base."""
    L = []
    w = L.append
    w("\n## 12. rc6: correções antes da etapa 0\n")
    w("Achadas pelos meses extremos da EW (`relatorio_benchmarks.md`, achado A2) e pela sensibilidade B12, antes de qualquer "
      "resultado de estratégia. Fontes: RI, avisos e editais da B3, fatos relevantes reproduzidos pela MarketScreener e "
      "notícias que citam os termos oficiais (WebSearch/WebFetch; sem Firecrawl nem rad.cvm.gov.br); cada link está no CSV "
      "da linha. Também conferido: a incorporação mista (FIBR3 -> SUZB3, 2019: 0,4611 SUZB3 + R$ 50,20) entrega o dinheiro "
      "pelo próprio `merger_shares` nos dois motores (`qmodv3/sim.py`, `etapa0/motor.py`) e nos benchmarks, uma vez só (a "
      "linha de dinheiro da base não vai como provento). Depois das correções, a varredura de todas as empresas-mês da EW "
      "com |r| > 50%% (`relatorio_benchmarks.md`, seção 5; `benchmarks_resultado.json`, chave `extremos`) não achou outro "
      "evento a corrigir: 135 empresas-mês, todas movimento de preço do COTAHIST (127 sem evento no mês; 8 com evento "
      "conferido e coerente com o preço); nenhuma ficou não resolvida.\n")
    for rot, ref, termos, fonte, fix in CORRECOES_RC6:
        w("**%s.** Termos: %s. Fonte: %s. Correção: %s." % (rot, termos, fonte, fix))
        tipo, ids = ref.split(":")
        if tipo == "ev":
            for r in q("SELECT id, kind, ex, pay, value_per_share, factor, ratio, to_ticker, status, usar_no_sim, doc_ref "
                       "FROM evento WHERE id IN (%s) ORDER BY ex, id" % ids):
                w("- base: evento %d %s %s%s%s%s%s, %s, usar_no_sim=%d, %s" % (
                    r[0], r[1], r[2], (" pagamento %s" % r[3]) if r[3] else "",
                    (" valor %.6g" % r[4]) if r[4] is not None else "", (" fator %g" % r[5]) if r[5] is not None else "",
                    (" relação %.10g %s" % (r[6], r[7] or "")) if r[6] is not None else "", r[8], r[9], r[10] or "sem doc"))
        else:
            for r in q("SELECT ticker, sessao_saida, tratamento, valor_documentado, relacao, dinheiro, razao_gate, status, "
                       "doc_ref FROM saida_papel WHERE isin IN (%s) ORDER BY ticker" % ",".join("'%s'" % x for x in ids.split(","))):
                w("- base: saída %s %s %s%s%s%s%s, %s, %s" % (
                    r[0], r[1], r[2], (" valor %.6g" % r[3]) if r[3] is not None else "",
                    (" relação %.10g" % r[4]) if r[4] is not None else "", (" + R$ %.4g" % r[5]) if r[5] else "",
                    (" (implícito/fechamento %.3f)" % r[6]) if r[6] else "", r[7], r[8]))
        w("")
    return L
