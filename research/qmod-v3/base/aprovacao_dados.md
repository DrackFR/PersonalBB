# Aprovacao de dados (secao 14.10) - auditoria independente

Auditor independente. Amostra aleatoria semeada, gravada antes da conferencia (`20261102`, sha256 `6aa179c9265f5b062d371553cbf988dd4fa4340616a3f5f92b1effb42ca2131d`). Janela selada jul/2012-mai/2018: so niveis (preco, item, data); nenhum retorno, variacao ou volatilidade foi calculado. Arquivos originais lidos com `zipfile`, sem extrair nem executar nada. So o `cvm.py` foi aberto, depois da extracao e da comparacao proprias, para diagnosticar divergencias; `cotahist.py`, `cadastro.py` e `macro.py` nao foram abertos.

## 1. Veredito

| Base | Veredito | Em uma frase |
|---|---|---|
| `precos.sqlite` | **aprovada** | 0 divergencias em 2805 campos da amostra e em todas as 1633051 linhas do mercado a vista da populacao (classe/flag: tokenizacao diferente, documentada). |
| `fundamentos.sqlite` | **aprovada com ressalvas** | 17 itens-base 100% na populacao (10832 DFP) e na amostra; `capex` (196 docs), `da` (97), `pdd` de bancos (121) e `dividendos_pagos` (4) divergem, entre cobertura de regex, ambiguidade de regra e anomalia do arquivo; PDD de bancos incompleto; TTM padrao ausente em parte dos bancos. |
| `cadastro.sqlite` | **aprovada com ressalvas** | Exatidao 100% (2567 empresas); cobertura: 658 de 10832 DFP sem estado PIT de setor em 31/dez, e tickers so a partir de 2018. |
| `macro.sqlite` | **aprovada** | CDI 4731/4731, IPCA 387/387, titulos 178072/178072 iguais ao bruto. O `tesouro_10a` e interpolado; o texto da secao 6.3 pede o titulo de vencimento mais proximo (esclarecer o protocolo, secao 7). |

## 2. Desenho da amostra

62 empresa-anos (cd_cvm, exercicio Y, 2010-2025), sorteados com `random.Random(20261102)` antes de qualquer conferencia: 41 nao financeiras que "importam" (ISIN de acao com `sessoes_neg_252>=200` e `vol_medio_63>=2e6` nos 12 meses apos o recebimento da DFP), 8 bancos/seguradoras, 6 com registro cancelado, 7 casos dificeis (reapresentacao com disponibilidade adiada >30 dias, exercicio fora de dezembro, troca consolidado/individual). Arquivo: `aprovacao_dados.csv` (linhas `AMOSTRA`). Dentro de cada empresa-ano, as 3 sessoes de preco e as datas de liquidez saem de `Random("semente:cd:ano:tipo")`.

Nota de metodo: o sorteio usou um mapa ISIN-empresa frouxo (nome) so para decidir quem "importa"; isso levou o sorteio a incluir 2 canceladas com ISIN trocado (mantidas, a amostra esta congelada). A conferencia de precos usa um mapa estrito (cadastro 2018+; raiz do ISIN antes disso). Sete empresa-anos ficaram sem ISIN conferivel (`SEM_ISIN`).

## 3. Concordancia na amostra (empresa-ano)

| Verificacao | Comparacoes | Iguais | Ausente nos dois lados | Divergentes |
|---|---|---|---|---|
| 1. Itens da DFP | 1302 | 1169 | 132 | 1 |
| 2. Versao e datas de recebimento | 620 | 620 | 0 | 0 |
| 3. TTM do 3T (itr_padrao) | 230 | 204 | 23 | 3 |
| 4. Acoes (composicao_capital / FRE) | 365 | 363 | 2 | 0 |
| 5. Cadastro (setor, situacao, cancelamento) | 434 | 428 | 6 | 0 |
| 6a. Precos (3 sessoes x campos) | 2805 | 2805 | 0 | 0 |
| 6b. Liquidez (mes-fim) | 275 | 275 | 0 | 0 |
| 7a. CDI | 10 | 10 | 0 | 0 |
| 7b. IPCA | 12 | 12 | 0 | 0 |
| 7c. Tesouro (titulo mais proximo) | 12 | 12 | 0 | 0 |
| Sanidade do balanco | 124 | 124 | 0 | 0 |

Total: 6189 comparacoes, 4 divergencias. `INFO` (diferenca em bp do Tesouro) e `SEM_ISIN` nao entram.

**Por item (DFP).** Amostra: iguais / ausentes nos dois lados / divergentes. Populacao: todos os DFP com numeros (10832).

| Item | Amostra | Populacao: iguais | Ausente nos dois | Divergentes |
|---|---|---|---|---|
| `receita` | 55 / 7 / 0 | 10212 (100.0%) | 620 | 0 |
| `lucro_bruto` | 55 / 7 / 0 | 10212 (100.0%) | 620 | 0 |
| `ebit` | 55 / 7 / 0 | 10212 (100.0%) | 620 | 0 |
| `desp_fin` | 55 / 7 / 0 | 10212 (100.0%) | 620 | 0 |
| `lucro_liq` | 62 / 0 / 0 | 10826 (100.0%) | 6 | 0 |
| `lucro_contr` | 62 / 0 / 0 | 10826 (100.0%) | 6 | 0 |
| `ativo_total` | 62 / 0 / 0 | 10832 (100.0%) | 0 | 0 |
| `caixa` | 55 / 7 / 0 | 10217 (100.0%) | 615 | 0 |
| `aplic_fin` | 55 / 7 / 0 | 10218 (100.0%) | 614 | 0 |
| `caixa_restrito` | 55 / 7 / 0 | 10218 (100.0%) | 614 | 0 |
| `divida_cp` | 53 / 9 / 0 | 10179 (100.0%) | 653 | 0 |
| `divida_lp` | 53 / 9 / 0 | 10179 (100.0%) | 653 | 0 |
| `pl_total` | 62 / 0 / 0 | 10832 (100.0%) | 0 | 0 |
| `pl_nc` | 62 / 0 / 0 | 10832 (100.0%) | 0 | 0 |
| `pl_contr` | 62 / 0 / 0 | 10832 (100.0%) | 0 | 0 |
| `intangivel` | 62 / 0 / 0 | 10832 (100.0%) | 0 | 0 |
| `da` | 62 / 0 / 0 | 10721 (99.1%) | 14 | 97 |
| `fco` | 62 / 0 / 0 | 10830 (100.0%) | 2 | 0 |
| `capex` | 53 / 9 / 0 | 7931 (97.6%) | 2705 | 196 |
| `dividendos_pagos` | 62 / 0 / 0 | 10828 (100.0%) | 0 | 4 |
| `pdd` | 5 / 56 / 1 | 422 (77.7%) | 10289 | 121 |

## 4. Conferencia da populacao (alem da amostra)

Rodada sobre TODA a base, com a mesma extracao independente. Tolerancia 0,5%.

| Verificacao | Resultado |
|---|---|
| Documentos DFP/ITR: versao, n. de versoes, `dt_receb_v1`, `dt_receb` | 42225 de 42225 iguais ao indice bruto (um caso de recebimento maximo, secao 6) |
| Acoes 2020+ (`qt_total`, `tes_total`) | 18491 / 18491 e 18491 / 18491 |
| Marca `escala_suspeita` | base 806, auditor 801, ambos 801; 5 diferencas (secao 5) |
| Cadastro (situacao, setor, `dt_cancel`, motivo) | 2567 de 2567 empresas, 4 campos iguais |
| CDI diario / IPCA mensal / cotacoes do Tesouro | 4731/4731, 387/387, 178072/178072 |
| COTAHIST 2008-2026, mercado a vista | 3308961 linhas brutas; 1633051 mantidas na base, todas com os 16 campos iguais; 1675910 descartadas por motivo conhecido, 0 inesperadas; 17454 linhas com classe/flag tokenizados de outro modo (texto igual) |

## 5. Divergencias classificadas

Na amostra: 4 divergencias (ambas `pdd` de banco ausente na base: cd 1023, 2019 e cd 24600, 2022, classe erro da base). O resto vem da populacao (linha a linha no CSV, `check=pop_item_dfp`/`pop_acoes`; as linhas da amostra tem a mesma classe). Classes: **erro da base**, **ambiguidade de definicao**, **anomalia do arquivo original**.

| Item | Classe | Docs | Causa e exemplo |
|---|---|---|---|
| `capex` | erro base | 11 | linha "Ativo Permanente - Investimentos" (participacoes societarias) somada ao capex Ex.: cd 12530, 2010, base -27767000 x aud ausente. |
| `capex` | erro base | 7 | a exclusao por "indeniza" derruba a linha de ativo indenizavel (concessao) que contem imobilizado/intangivel: base 0, linha existe Ex.: cd 17485, 2012, base 0 x aud -286917000. |
| `capex` | erro base | 5 | regra nao cobre a redacao "tangivel" sem "ativo" Ex.: cd 21113, 2010, base -108455000 x aud -142904000. |
| `capex` | erro base | 3 | regra cobre "ativo fixo" no singular; "ativos fixos" nao entra Ex.: cd 25534, 2023, base ausente x aud -305400000. |
| `capex` | anomalia arquivo | 2 | o DFC do arquivo CVM nao traz a linha-subtotal 6.02; as linhas filhas existem e a regra da base exige o subtotal, entao o item fica ausente Ex.: cd 26638, 2021, base ausente x aud -442035000. |
| `capex` | anomalia arquivo | 1 | erro de digitacao na descricao do arquivo ("Intangivies"); a base o captura por "intangiv", o auditor nao Ex.: cd 4030, 2010, base -3661127000 x aud -3635911000. |
| `capex` | ambiguidade | 159 | linha mista imobilizado/intangivel + ativo de contrato/concessao: a base soma a linha inteira ao capex; o auditor a exclui (spec: capex = imobilizado  Ex.: cd 19313, 2010, base -712367000 x aud ausente. |
| `capex` | ambiguidade | 5 | BR GAAP: "Adicoes/Aplicacoes no Permanente" (grupo que mistura investimentos e imobilizado); base so reconhece "ativo permanente" e deixa o capex ause Ex.: cd 3336, 2010, base ausente x aud -28220000. |
| `capex` | ambiguidade | 3 | linha liquida de alienacoes: a base a exclui por "aliena"; o auditor a mantem Ex.: cd 16306, 2010, base ausente x aud -41592000. |
| `da` | erro base | 2 | a exclusao por "capta" atinge amortizacao de custo de aquisicao de clientes (nao e captacao de recursos) Ex.: cd 27499, 2024, base 193406000 x aud 196132000. |
| `da` | ambiguidade | 91 | a base exclui custos de transacao, agio/desagio e premio (codigo), regra publicada nao lista; o auditor segue o texto publicado Ex.: cd 20435, 2010, base 12819000 x aud 20235000. |
| `da` | ambiguidade | 4 | amortizacao de linha de financiamento/captacao: fronteira com despesa financeira Ex.: cd 25550, 2021, base 53395000 x aud 73452000. |
| `dividendos_pagos` | anomalia arquivo | 2 | o DFC do arquivo CVM nao traz a linha-subtotal 6.03; as linhas filhas existem e a regra da base exige o subtotal, entao o item fica ausente Ex.: cd 23760, 2014, base ausente x aud 0. |
| `dividendos_pagos` | ambiguidade | 2 | linha liquida "Recebimento/(Pagamento) de dividendos": a base a exclui por "recebiment"; o auditor a soma Ex.: cd 16950, 2010, base 0 x aud -2900000. |
| `escala_suspeita` | ambiguidade | 5 | a base usa a mediana superior (vals[n//2]) das linhas da empresa; o auditor usa a mediana usual (media dos dois centrais). Diferem so com poucas linha Ex.: cd 28002, 2025, base 1 x aud 0. |
| `pdd` | erro base | 24 | a regex da base nao cobre a redacao da linha (abreviacao, "provisao"/"reducao ao valor recuperavel", falta de "para"); o PDD fica ausente ou parcial Ex.: cd 1023, 2010, base -7714554000 x aud -10198537000. |
| `pdd` | ambiguidade | 1 | a base soma a perda esperada de "demais ativos financeiros" (nao-credito) ao PDD; a regra publicada fala em credito Ex.: cd 3891, 2020, base -29857000 x aud 0. |
| `pdd` | nao classificado | 34 | revisao manual: so_base 3.04.06.03 perdas com ativos financeiros (liquidas) Ex.: cd 20567, 2010, base -59796000 x aud ausente. |
| `pdd` | nao classificado | 10 | revisao manual: so_base 3.04.06.01 perda liquida de impairment em ativos fi Ex.: cd 1155, 2010, base -108817000 x aud ausente. |
| `pdd` | nao classificado | 8 | revisao manual: so_base 3.01.02 resultado de perdas com ajuste a valor d Ex.: cd 1384, 2010, base 3619000 x aud ausente. |
| `pdd` | nao classificado | 6 | revisao manual: so_base 3.04.07.01 perda liquida de impairment em ativos fi Ex.: cd 1155, 2020, base -63881000 x aud 0. |
| `pdd` | nao classificado | 5 | revisao manual: so_base 6.01.01.06 prov. cred arrend mercantil liq duv. Ex.: cd 18554, 2010, base -64674000 x aud ausente. |
| `pdd` | nao classificado | 5 | revisao manual: so_base 3.04.06.02 (perdas) liquidas com ativos financeiros Ex.: cd 1325, 2016, base -803541000 x aud ausente. |
| `pdd` | nao classificado | 5 | revisao manual: so_base 3.04.07.04 perdas com ativos financeiros (liquidas) Ex.: cd 21466, 2021, base -193153000 x aud 0. |
| `pdd` | nao classificado | 5 | revisao manual: so_base 3.04.04.05 perdas com ativos financeiros (liquidas) Ex.: cd 20532, 2021, base -17112734000 x aud 0. |
| `pdd` | nao classificado | 4 | revisao manual: so_base 3.02.04 provisao para operacoes de arrendamento  Ex.: cd 20133, 2014, base -34713000 x aud ausente. |
| `pdd` | nao classificado | 3 | revisao manual: so_base 6.01.01.04 reducao ao valor recuperavel de empresti Ex.: cd 14206, 2012, base -287415000 x aud ausente. |
| `pdd` | nao classificado | 3 | revisao manual: so_base 3.04.06.01 perda liquida por inadimplencia de empre Ex.: cd 80063, 2012, base -134032000 x aud -8840000. |
| `pdd` | nao classificado | 3 | revisao manual: so_base 3.02.02 perdas por reducao ao valor recuperavel  Ex.: cd 14206, 2015, base -410497000 x aud ausente. |
| `pdd` | nao classificado | 2 | revisao manual: so_base 3.04.06.01 perdas com ativos financeiros Ex.: cd 1210, 2018, base -980049000 x aud -986672000. |
| `pdd` | nao classificado | 1 | revisao manual: so_base 3.04.06.02 perdas liquidas com ativos financeiros Ex.: cd 1325, 2015, base -737798000 x aud ausente. |
| `pdd` | nao classificado | 1 | revisao manual: so_base 3.04.07.03 perdas com ativos financeiros (liquidas) Ex.: cd 20532, 2020, base -17450188000 x aud 0. |
| `pdd` | nao classificado | 1 | revisao manual: so_base 3.02.02 perdas com ativos financeiros Ex.: cd 1325, 2021, base -366005000 x aud ausente. |
| `tipo_plano` | ambiguidade | 6 | documento sem DRE no arquivo (veiculo/pre-operacional): a base assume "comercial", o auditor deixa indeterminado Ex.: cd 22705, 2011, base comercial x aud None. |

Divergencia por item (docs com valor em algum dos lados): `capex` 2.4% (196 de 8127), `da` 0.9% (97 de 10818), `pdd` de bancos 22.3% (121 de 543), `dividendos_pagos` 4. Os outros 17 itens: 0.

## 6. Anomalias dos originais e se as bases ja as sinalizam

| Achado | Evidencia | Sinalizado na base? |
|---|---|---|
| ITR consolidado omite bancos: o TTM `itr_padrao` exige a mesma base nas 3 partes | 3T de 2012+, com `itr_padrao` em `lucro_contr`: bancos 500/549 (91.1%) x comerciais 7917/8665 (91.4%). Entre os 3T de banco, 419 individuais e 130 consolidados; entre os DFP de banco, 281 individuais e 293 consolidados | Parcial: o relatorio tem a tabela con/ind, nao a consequencia no TTM |
| DFC sem a linha-subtotal 6.02/6.03 no arquivo; a regra da base exige o subtotal e deixa `capex`/`dividendos_pagos` ausentes | 4 docs (ex.: cd 26638 e 23590, 2021) | Nao |
| Descricao com erro de digitacao ("Intangivies") | cd 4030, 2010 | Nao (a base o captura por acaso) |
| COTAHIST: ESPECI com asterisco entre classe e sinalizador | 17454 linhas | Sim (relatorio de precos, "sinalizadores") |
| Recebimento maximo usado como disponibilidade (cd 26824, DFP 2024-12-31: 2025-08-14 em vez de 2025-04-08) | cd 26824 DFP 2024-12-31: 2025-08-14 (v1 2025-04-08) | Sim, escolha conservadora declarada |
| FCA 2010-2017 sem ticker | 214 de 608 pares ticker-ISIN (acoes/units, >=200 sessoes, com inicio antes de 2018) sem ticker no cadastro; 306 sem cobertura na data do primeiro negocio | Sim (relatorio de cadastro, secoes 1 e 4) |
| Empresa sem FCA recebido ate 31/dez do exercicio (sem setor/situacao PIT) | 658 de 10832 DFP (6.1%) | Coluna `primeira_fca_receb` existe; a contagem nao esta no relatorio |
| `escala_suspeita`: a base usa a mediana superior (`vals[n//2]`), nao a usual, com poucas linhas por empresa | 5 diferencas em 806 marcas (empresas novas de 2025-2026, 4 a 26 linhas) | Regra ">300x a mediana" sim; o tipo de mediana nao |

## 7. Tesouro 10 anos (insumo para esclarecer a secao 6.3)

A secao 6.3 define $y^{pre}_t$ e $y^{real}_t$ pelo titulo de vencimento **mais proximo de t+10 anos**; a base guarda a taxa **interpolada linearmente** entre os titulos que cercam 10 anos (ou o mais proximo, quando todos ficam de um lado: `curto`/`longo`). Diferenca = interpolado menos mais proximo, em bp, sobre as datas fora da janela selada (so niveis).

Seis datas sorteadas (Taxa Compra Manha):

| Data | Familia | Diferenca (bp) |
|---|---|---|
| 2005-06-01 | prefixado | +0.0 |
| 2005-06-01 | NTN-B | +0.0 |
| 2006-03-06 | prefixado | +0.0 |
| 2006-03-06 | NTN-B | -1.9 |
| 2007-11-09 | prefixado | +0.0 |
| 2007-11-09 | NTN-B | -5.9 |
| 2010-05-04 | prefixado | +0.2 |
| 2010-05-04 | NTN-B | +1.0 |
| 2019-01-23 | prefixado | +0.0 |
| 2019-01-23 | NTN-B | +9.8 |
| 2021-01-04 | prefixado | +0.0 |
| 2021-01-04 | NTN-B | +5.1 |

Populacao (todas as datas fora da janela):

| Familia | Caso | Datas | Mediana\|bp\| | p90 | p99 | Maximo | >1 bp | >5 bp | >10 bp |
|---|---|---|---|---|---|---|---|---|---|
| prefixado | todas | 3974 | 0.00 | 1.86 | 8.32 | 24.73 | 15% | 5% | 0% |
| prefixado | interpolado | 1222 | 0.95 | 5.88 | 9.78 | 24.73 | 49% | 15% | 1% |
| prefixado | curto/longo | 2752 | 0.00 | 0.00 | 0.00 | 0.00 | 0% | 0% | 0% |
| NTN-B | todas | 3974 | 2.32 | 13.38 | 31.01 | 40.85 | 71% | 27% | 16% |
| NTN-B | interpolado | 3974 | 2.32 | 13.38 | 31.01 | 40.85 | 71% | 27% | 16% |

Sugestao: o protocolo deve dizer qual das duas definicoes vale (a base ja tem as cotacoes por titulo em `tesouro_titulos`, entao a versao "mais proximo" se recalcula sem novo dado). NTN-B: mediana 2.3 bp, p90 13 bp, maximo 41 bp; prefixado: zero quando todos os titulos ficam de um lado de 10 anos, e mediana 0.9 bp (p90 5.9, maximo 25) quando ha titulo dos dois lados.

## 8. Correcoes, por prioridade

1. **PDD dos bancos (`pdd`)**: ampliar a regex da base (provisao sem "para", "reducao ao valor recuperavel", abreviacoes "Liq."/"p/", "emprestimos a clientes", "impairment"); 121 de 543 bancos-ano com PDD divergem (`erro base`); sem PDD o estresse de credito cai no 1% do ativo (secao 9.6).
2. **TTM de bancos**: aceitar, para bancos, o TTM `itr_padrao` com DFP consolidada e ITR individual, ou registrar a ausencia como esperada; hoje 500/549 (91.1%) dos 3T de banco tem TTM padrao.
3. **Tesouro 10 anos**: decidir no protocolo entre interpolado e titulo mais proximo (secao 7) e, se for o mais proximo, publicar a serie derivada.
4. **`capex`**: decidir (e escrever na regra) o que fazer com linhas mistas "imobilizado/intangivel + ativo de contrato" (159 docs: a base soma a linha toda ao capex; o texto manda separar em `capex_contrato`); incluir "Permanente", "tangivel" e "ativos fixos"; nao excluir "ativo indenizavel" por "indeniza"; exigir "Investimentos" fora do capex; nao depender do subtotal 6.02.
5. **`da`**: documentar que a base tambem exclui custos de transacao, agio/desagio e premio (hoje so as exclusoes do texto estao publicadas); excluir "Despesa Antecipada" no singular (0 docs); a exclusao por "capta" tira amortizacao de custo de aquisicao de clientes.
6. **Cadastro**: contar no relatorio as empresas-ano sem estado PIT antes do primeiro FCA; fechar a cobertura de ticker 2010-2017 com a raiz do ISIN, como fez este auditor, e documentar a regra.
7. **`escala_suspeita`**: documentar o tipo de mediana (superior); com n par e poucas linhas, a marca depende dessa escolha.

## 9. Limites desta auditoria

- A amostra tem 8 bancos/seguradoras (4 com PDD): so a populacao revelou as falhas de PDD, capex e D&A. Por isso a rodada completa e parte do veredito.
- O auditor derivou as regras do texto publicado (secao 5 do relatorio de fundamentos, secao 6.3 e 14.10), nao do codigo; onde o texto cala, a divergencia foi classificada como ambiguidade, nao como erro.
- Datas de disponibilidade do IPCA (dia 15 do mes seguinte) foram conferidas contra a regra declarada, nao contra o calendario do IBGE.
- Conferido contra o terminal (`personalbb.sqlite`, SIDRA:1737) so o IPCA; CDI e Tesouro foram conferidos contra os arquivos originais.
- `parecer` (texto do relatorio do auditor) fica fora: a tabela estava sendo reconstruida.
- O extrator do auditor foi corrigido varias vezes ao ver divergencias; cada uma foi conferida na linha bruta e era erro do extrator (plural, hifen, "s/", PDD sem "para"), nao da base. A concordancia de 17 itens e, portanto, a de um extrator ajustado, mas as regras ajustadas seguem o texto publicado.

Arquivos: `/home/claude/v3/pipeline/aprov_dados.py` (um comando, idempotente: `python3 -I aprov_dados.py`), `/home/claude/v3/base/aprovacao_dados.csv` (uma linha por verificacao e por divergencia), este relatorio.
