# Base de fundamentos CVM (DFP/ITR 2010-2026)

Gerado em 2026-11-03T00:48:38 por `pipeline/cvm.py` (`python3 -I pipeline/cvm.py`). Base: `base/fundamentos.sqlite`. Só fundamentos: nenhum retorno ou estatística de desempenho é calculado aqui (amostra reservada jul/2012–mai/2018).

## 1. Tabelas

| tabela | linhas | conteúdo |
|---|---|---|
| `documento` | 42.225 | um por (cd_cvm, doc, dt_refer): versão guardada, DT_RECEB, exercício, base, plano |
| `documento_versao` | 49.787 | todas as versões listadas no índice (com DT_RECEB); `numeros_no_arquivo`=1 só na guardada |
| `item` | 1.139.125 | formato longo: documento × item × tipo_periodo (saldo/trimestre/acumulado/outro) × início × fim, em R$ |
| `comparativo` | 959.807 | colunas PENÚLTIMO (comparativos, já reapresentados); diagnóstico e TTM alternativo |
| `item_outra_base` | 12.331 | fluxos do DFP consolidado também na base individual (mesma versão e DT_RECEB), só de empresas com algum ITR individual; parte FY do TTM na base do ITR |
| `ttm` | 770.132 | 12 meses; dt_disp = max DT_RECEB das partes; metodo dfp / itr_padrao / itr_comparativo; basis = base única das partes |
| `acoes` | 18.491 | composição do capital (ON, PN, total, tesouraria) por documento |
| `parecer` | 42.219 | classificação do relatório do auditor por busca de texto |

Regra de disponibilidade: um número vale a partir de `documento.dt_receb` (o DT_RECEB da versão cujos números estão guardados). Para o TTM, a partir de `ttm.dt_disp`. Na tabela `item`, use `tipo_periodo='acumulado'` para o acumulado do exercício (DFP: 12 meses), `'trimestre'` para os 3 meses do ITR (no 1º trimestre as duas coincidem e há as duas linhas) e `'saldo'` para o balanço.

## 2. Versões e datas

**Achado:** o índice de cada zip (`*_cia_aberta_AAAA.csv`) lista **todas** as versões entregues de cada documento, cada uma com seu DT_RECEB e ID_DOC. Os arquivos de demonstrações (BPA/BPP/DRE/DFC/DVA), `composicao_capital` e `parecer` trazem **só a última versão** (conferido em todos os 33 zips: nenhuma chave com mais de uma versão nas demonstrações, e a versão presente é sempre a maior do índice). Os números das versões antigas não existem nesses arquivos (nem em `pit_fund`, que guarda as mesmas versões; ver seção 8). Consequência: cada documento entra com os números da última versão e o DT_RECEB dessa versão; nunca o da primeira. Quando houve reapresentação, o documento fica indisponível entre a 1ª entrega e a última (o modelo usa o documento anterior nesse intervalo), o que é conservador e sem olhar para o futuro.

| doc | dt_refer | documentos | com >1 versão | dias 1ª→última (mediana) | p90 | disponibilidade adiada >30 dias |
|---|---|---|---|---|---|---|
| DFP | 2010–2012 | 2009 | 697 (34.7%) | 11 | 260 | 245 (12.2%) |
| DFP | 2013–2018 | 3826 | 854 (22.3%) | 11 | 260 | 281 (7.3%) |
| DFP | 2019–2026 | 5026 | 880 (17.5%) | 14 | 191 | 307 (6.1%) |
| ITR | 2010–2012 | 3989 | 745 (18.7%) | 8 | 309 | 263 (6.6%) |
| ITR | 2013–2018 | 11405 | 1419 (12.4%) | 5 | 276 | 411 (3.6%) |
| ITR | 2019–2026 | 15970 | 1543 (9.7%) | 7 | 171 | 429 (2.7%) |

- DT_RECEB da última versão anterior ao de uma versão mais antiga: 1 documentos (usado o maior DT_RECEB, conservador): 26824 DFP 2024-12-31 v2. Versão repetida no índice: 5. DT_RECEB anterior ao DT_REFER: 0.

## 3. Cobertura por ano

| ano (dt_refer) | empresas com números | DFP com números/índice | DFP con/ind | ITR com números/índice | ITR con/ind | docs banco/seguradora |
|---|---|---|---|---|---|---|
| 2010 | 663 | 663/663 | 372/291 | sem ITR | — | 40/1 |
| 2011 | 714 | 684/684 | 369/315 | 1996/1997 | 1070/926 | 174/4 |
| 2012 | 699 | 662/662 | 363/299 | 1987/1992 | 1024/968 | 180/5 |
| 2013 | 676 | 651/652 | 354/297 | 1960/1962 | 1004/958 | 177/8 |
| 2014 | 683 | 652/652 | 347/305 | 1928/1928 | 1006/922 | 180/8 |
| 2015 | 664 | 632/633 | 342/291 | 1925/1925 | 982/943 | 177/8 |
| 2016 | 653 | 624/626 | 340/286 | 1859/1859 | 960/899 | 162/10 |
| 2017 | 649 | 628/632 | 340/292 | 1859/1862 | 977/885 | 158/12 |
| 2018 | 659 | 629/631 | 340/290 | 1865/1869 | 964/905 | 167/13 |
| 2019 | 692 | 668/671 | 385/286 | 1829/1832 | 972/860 | 156/14 |
| 2020 | 747 | 729/733 | 442/291 | 1968/1976 | 1115/861 | 147/13 |
| 2021 | 788 | 769/771 | 466/305 | 2218/2228 | 1311/916 | 144/14 |
| 2022 | 783 | 730/731 | 475/256 | 2217/2222 | 1388/834 | 149/12 |
| 2023 | 758 | 731/733 | 473/260 | 2155/2158 | 1392/766 | 148/11 |
| 2024 | 738 | 703/709 | 464/245 | 2157/2161 | 1400/761 | 126/8 |
| 2025 | 710 | 668/669 | 437/232 | 2072/2082 | 1351/731 | 109/8 |
| 2026 | 643 | 9/9 | 9/0 | 1304/1311 | 855/455 | 46/4 |

Documentos do índice sem números são, em geral, entregas sem demonstrações estruturadas (companhias em fase pré-operacional, canceladas ou sem formulário preenchido). Não há ITR de 2010 nos insumos: os TTM dos três primeiros trimestres de 2011 só existem pelo método `itr_comparativo` (seção 6).

## 4. Cobertura dos itens

Percentual dos documentos com números que têm o item (acumulado para fluxos, saldo para balanço). Não financeiras = plano comercial; financeiras = planos de banco e seguradora.

**Não financeiras**

| item | DFP 2010–12 | DFP 2013–26 | ITR 2011–12 | ITR 2013–26 |
|---|---|---|---|---|
| `receita` | 99.9% | 100.0% | 99.9% | 99.9% |
| `lucro_bruto` | 99.9% | 100.0% | 99.9% | 99.9% |
| `ebit` | 99.9% | 100.0% | 99.9% | 99.9% |
| `desp_fin` | 99.9% | 100.0% | 99.9% | 99.9% |
| `lucro_liq` | 99.9% | 100.0% | 99.9% | 99.9% |
| `lucro_contr` | 99.9% | 100.0% | 99.9% | 99.9% |
| `ativo_total` | 100.0% | 100.0% | 100.0% | 100.0% |
| `caixa` | 100.0% | 100.0% | 100.0% | 100.0% |
| `aplic_fin` | 100.0% | 100.0% | 100.0% | 100.0% |
| `caixa_restrito` | 100.0% | 100.0% | 100.0% | 100.0% |
| `divida_cp` | 99.9% | 100.0% | 100.0% | 100.0% |
| `divida_lp` | 99.9% | 100.0% | 100.0% | 100.0% |
| `pl_total` | 100.0% | 100.0% | 100.0% | 100.0% |
| `pl_nc` | 100.0% | 100.0% | 100.0% | 100.0% |
| `pl_contr` | 100.0% | 100.0% | 100.0% | 100.0% |
| `intangivel` | 100.0% | 100.0% | 100.0% | 100.0% |
| `da` | 99.8% | 99.9% | 99.7% | 99.9% |
| `fco` | 100.0% | 100.0% | 100.0% | 100.0% |
| `capex` | 65.0% | 77.3% | 63.6% | 74.9% |
| `capex_contrato` | 100.0% | 100.0% | 100.0% | 100.0% |
| `dividendos_pagos` | 100.0% | 100.0% | 100.0% | 100.0% |

**Bancos e seguradoras**

| item | DFP 2010–12 | DFP 2013–26 | ITR 2011–12 | ITR 2013–26 |
|---|---|---|---|---|
| `ativo_total` | 100.0% | 100.0% | 100.0% | 100.0% |
| `pl_total` | 100.0% | 100.0% | 100.0% | 100.0% |
| `pl_contr` | 100.0% | 100.0% | 100.0% | 100.0% |
| `lucro_liq` | 100.0% | 100.0% | 100.0% | 100.0% |
| `lucro_contr` | 100.0% | 100.0% | 100.0% | 100.0% |
| `intangivel` | 100.0% | 100.0% | 100.0% | 100.0% |
| `pdd` (só bancos) | 82.3% | 90.1% | 87.1% | 88.6% |
| `dividendos_pagos` | 100.0% | 100.0% | 100.0% | 99.9% |

- D&A por fonte (acumulado): DFC 32205, DVA 9873. A DVA (7.04.01, valor absoluto) só é usada quando o DFC indireto não tem linha de depreciação/amortização (inclui todo DFC pelo método direto).

- Lucro dos controladores: linha 'atribuído a sócios da controladora' 24086, individual (= lucro) 18022.

- Caixa restrito identificado (>0) em 1379 de 39692 saldos com caixa; capex em ativo de contrato/concessão (<0) em 623 de 42118 acumulados.

- PDD dos bancos: DRE 2110, DFC (ajuste, sinal invertido) 46.

- Capex com linha mista (imobilizado/intangível + ativo de contrato, ativo financeiro ou infraestrutura em construção), mantida no capex e anotada em `obs`: DFP 213, ITR 511 documentos (724 acumulados de capex). Ativo indenizável em `capex_contrato`: DFP 35, ITR 90 documentos, dos quais DFP 17 e ITR 51 com a linha que também cita imobilizado/intangível (anotados em `obs`).

## 5. Decisões de mapeamento

O plano de contas da CVM (ENET, desde 2010) tem contas fixas até o 3º nível, mas a posição de algumas linhas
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

## 6. TTM

X_TTM(q) = X_acum(q) + X_FY(exercício anterior) − X_acum(mesmo trimestre do ano anterior); no 4º trimestre, o DFP. O exercício anterior é o DFP de 350–380 dias que termina na véspera do início do acumulado; o acumulado do ano anterior é o ITR cujo período é o atual menos um ano (±3 dias). Existe só com todas as partes e na mesma base; `dt_disp` = max DT_RECEB das partes; `partes` lista documento, versão e DT_RECEB de cada uma.

`metodo='itr_padrao'` é a regra da especificação. `metodo='itr_comparativo'` é uma alternativa guardada à parte: o acumulado do ano anterior vem da coluna PENÚLTIMO do próprio ITR (número já reapresentado, disponível no DT_RECEB do ITR). Ela cobre 2011 (não há ITR 2010) e casos sem o ITR anterior. O backtest pré-registrado deve usar `itr_padrao` e `dfp`; o uso de `itr_comparativo` é uma decisão a registrar.

**Base do TTM.** Cada TTM tem uma só base (`ttm.basis`): a do ITR. Bancos entregam o ITR quase sempre individual e o DFP consolidado, e a base de um documento é o consolidado quando ele existe; por isso o DFP consolidado também é lido na base individual (`item_outra_base`: mesmos itens de fluxo e mesmas regras, mesma versão e mesmo DT_RECEB do documento; só para empresas com algum ITR individual) e a parte FY do TTM do ITR individual vem dela (em `partes`, a parte FY traz "base ind"). O acumulado do ano anterior continua sendo o ITR do ano anterior na mesma base; a regra do DT_RECEB de cada parte não muda (`dt_disp` = max DT_RECEB das partes). O TTM `dfp` (4º trimestre) fica na base do DFP; quem combina trimestres em série deve conferir `ttm.basis`.

Cobertura nos ITR que têm o item acumulado: `itr_padrao` / (`itr_padrao` ou `itr_comparativo`).

| dt_refer | `receita` | `ebit` | `lucro_liq` | `lucro_contr` | `fco` | `da` | `capex` | `dividendos_pagos` | `desp_fin` | `pdd` |
|---|---|---|---|---|---|---|---|---|---|---|
| 2011–2012 | 44.9% / 93.3% | 44.9% / 93.3% | 44.8% / 93.4% | 44.8% / 93.4% | 44.8% / 93.3% | 44.9% / 79.9% | 43.6% / 91.2% | 44.8% / 93.3% | 44.9% / 93.3% | 46.1% / 96.5% |
| 2013–2018 | 92.7% / 96.4% | 92.7% / 96.4% | 92.8% / 96.5% | 92.8% / 96.5% | 92.8% / 96.5% | 92.8% / 94.9% | 89.5% / 94.1% | 92.8% / 96.5% | 92.7% / 96.4% | 95.2% / 98.0% |
| 2019–2026 | 90.6% / 96.0% | 90.6% / 96.0% | 90.7% / 96.1% | 90.7% / 96.1% | 90.7% / 96.1% | 90.7% / 94.6% | 87.0% / 93.8% | 90.7% / 96.1% | 90.6% / 96.0% | 86.0% / 95.9% |

Cobertura do TTM de `lucro_contr` nos ITR com números a partir de 2012, por tipo de plano (antes da leitura do DFP na base do ITR, bancos no 3º trimestre: `itr_padrao` 360/549 = 65.6%, `itr_comparativo` 375/549 = 68.3%; comerciais 7904/8665 = 91.2% e 8242/8665 = 95.1%):

| plano | 3º tri: `itr_padrao` | 3º tri: `itr_comparativo` | todos: `itr_padrao` | todos: `itr_comparativo` | `itr_padrao` com FY na outra base |
|---|---|---|---|---|---|
| banco | 500/549 (91.1%) | 519/549 (94.5%) | 1547/1695 (91.3%) | 1606/1695 (94.7%) | 419 |
| comercial | 7917/8665 (91.4%) | 8306/8665 (95.9%) | 25143/27496 (91.4%) | 26333/27496 (95.8%) | 37 |
| seguradora | 33/36 (91.7%) | 34/36 (94.4%) | 104/112 (92.9%) | 106/112 (94.6%) | 0 |

- DFP com 12 meses (TTM = exercício): 10627 de 10826 DFP com lucro (o resto tem exercício de duração diferente, por constituição ou mudança de exercício).

- ITR 2013+ com lucro e sem TTM padrão: sem ITR do ano anterior / base diferente: 1643, sem DFP de 12 meses do exercício anterior: 650.

- Onde os dois métodos existem (lucro, receita, FCO): diferem em 6346 de 78539 (8.1%) — é a reapresentação do acumulado do ano anterior.

## 7. Reapresentações

Sem os números das versões antigas, a reapresentação é medida pelos comparativos: o valor original de um período (ÚLTIMO do seu documento) contra o mesmo período no documento do ano seguinte (PENÚLTIMO). Diferença = mais de 0,5% e mais de R$ 1 mil.

| doc | item | período original | pares | reapresentados | mediana |Δ| relativo (dos reapresentados) | trocas de sinal | comparativo zerado (excluído) |
|---|---|---|---|---|---|---|---|
| DFP | `receita` | 2010–2012 | 1736 | 197 (11.3%) | 10.4% | — | 23 |
| DFP | `receita` | 2013–2018 | 3346 | 208 (6.2%) | 7.1% | — | 17 |
| DFP | `receita` | 2019–2026 | 3850 | 204 (5.3%) | 8.7% | — | 26 |
| DFP | `lucro_liq` | 2010–2012 | 1869 | 191 (10.2%) | 12.1% | 13 | 16 |
| DFP | `lucro_liq` | 2013–2018 | 3581 | 200 (5.6%) | 15.7% | 6 | 16 |
| DFP | `lucro_liq` | 2019–2026 | 4036 | 218 (5.4%) | 24.6% | 16 | 40 |
| DFP | `lucro_contr` | 2010–2012 | 1868 | 163 (8.7%) | 15.9% | — | 17 |
| DFP | `lucro_contr` | 2013–2018 | 3578 | 201 (5.6%) | 18.7% | — | 19 |
| DFP | `lucro_contr` | 2019–2026 | 3997 | 201 (5.0%) | 44.3% | — | 79 |
| DFP | `pl_total` | 2010–2012 | 1875 | 192 (10.2%) | 8.8% | 5 | 15 |
| DFP | `pl_total` | 2013–2018 | 3592 | 212 (5.9%) | 5.9% | 12 | 17 |
| DFP | `pl_total` | 2019–2026 | 4044 | 183 (4.5%) | 8.1% | 9 | 41 |
| DFP | `ativo_total` | 2010–2012 | 1876 | 345 (18.4%) | 3.7% | — | 14 |
| DFP | `ativo_total` | 2013–2018 | 3592 | 241 (6.7%) | 3.0% | — | 17 |
| DFP | `ativo_total` | 2019–2026 | 4050 | 209 (5.2%) | 4.5% | — | 35 |
| DFP | `fco` | 2010–2012 | 1871 | 516 (27.6%) | 19.9% | — | 15 |
| DFP | `fco` | 2013–2018 | 3577 | 507 (14.2%) | 18.5% | — | 20 |
| DFP | `fco` | 2019–2026 | 4040 | 479 (11.9%) | 17.7% | — | 36 |
| ITR | `receita` | 2010–2012 | 3412 | 456 (13.4%) | 10.5% | — | 42 |
| ITR | `receita` | 2013–2018 | 9929 | 705 (7.1%) | 6.8% | — | 43 |
| ITR | `receita` | 2019–2026 | 12352 | 683 (5.5%) | 10.4% | — | 79 |
| ITR | `lucro_liq` | 2010–2012 | 3685 | 336 (9.1%) | 19.6% | 25 | 22 |
| ITR | `lucro_liq` | 2013–2018 | 10675 | 610 (5.7%) | 25.0% | 38 | 44 |
| ITR | `lucro_liq` | 2019–2026 | 12995 | 655 (5.0%) | 33.3% | 45 | 111 |
| ITR | `lucro_contr` | 2010–2012 | 3676 | 257 (7.0%) | 23.5% | — | 31 |
| ITR | `lucro_contr` | 2013–2018 | 10661 | 625 (5.9%) | 34.6% | — | 58 |
| ITR | `lucro_contr` | 2019–2026 | 12864 | 681 (5.3%) | 84.4% | — | 242 |
| ITR | `fco` | 2010–2012 | 3687 | 1030 (27.9%) | 25.4% | — | 22 |
| ITR | `fco` | 2013–2018 | 10658 | 1399 (13.1%) | 21.6% | — | 58 |
| ITR | `fco` | 2019–2026 | 12997 | 1506 (11.6%) | 16.8% | — | 107 |

Comparativo zerado com original ≠ 0 é tratado como "não apresentado" (concentra-se nos bancos no DFP/ITR de 2025, sem comparativos pela Res. CMN 4.966) e fica fora da contagem; pelo mesmo motivo o TTM `itr_comparativo` não é calculado para ITR cujos comparativos de fluxo estão todos zerados.

Exemplos (lucro do DFP reapresentado em mais de 20% no DFP seguinte):

- cd_cvm 701, 2015-12-31: original R$ -1 mi → comparativo R$ 1 mi (DFP 2016-12-31)
- cd_cvm 701, 2018-12-31: original R$ -3 mi → comparativo R$ -2 mi (DFP 2019-12-31)
- cd_cvm 701, 2020-12-31: original R$ -46 mi → comparativo R$ -67 mi (DFP 2021-12-31)
- cd_cvm 1120, 2010-12-31: original R$ 68 mi → comparativo R$ 54 mi (DFP 2011-12-31)
- cd_cvm 1228, 2012-12-31: original R$ 508 mi → comparativo R$ 820 mi (DFP 2013-12-31)
- cd_cvm 1325, 2017-12-31: original R$ 49 mi → comparativo R$ 74 mi (DFP 2018-12-31)

Reentregas (mais de uma versão no índice) entre documentos com números: DFP 2425 de 10832 (22.4%), ITR 3702 de 31299 (11.8%). Como as versões antigas não têm números nos arquivos, não é possível medir quanto cada reentrega mudou os números; a medida acima (comparativos) é um limite inferior do efeito das reapresentações.

## 8. Ações, parecer e conferência com o terminal

**Ações (`composicao_capital`).** Só existe nos zips de 2020 em diante (DFP e ITR). **Faltam 2010–2019** (DFP 2010–2019 e ITR 2011–2019); o `pit_shares` do terminal (que usa o FRE) ou o FRE poderão preencher depois.

| doc | ano | linhas | escala suspeita (>300× da mediana da empresa) | total nulo/zero | total preenchido com ON+PN | tesouraria ≥ total |
|---|---|---|---|---|---|---|
| DFP | 2020 | 733 | 40 | 0 | 0 | 0 |
| DFP | 2021 | 771 | 33 | 0 | 6 | 1 |
| DFP | 2022 | 731 | 24 | 0 | 3 | 0 |
| DFP | 2023 | 733 | 22 | 0 | 0 | 0 |
| DFP | 2024 | 709 | 25 | 0 | 0 | 0 |
| DFP | 2025 | 669 | 31 | 1 | 0 | 0 |
| DFP | 2026 | 9 | 0 | 0 | 0 | 0 |
| ITR | 2020 | 1976 | 118 | 0 | 0 | 0 |
| ITR | 2021 | 2227 | 119 | 0 | 3 | 0 |
| ITR | 2022 | 2222 | 87 | 0 | 12 | 0 |
| ITR | 2023 | 2158 | 61 | 0 | 2 | 0 |
| ITR | 2024 | 2161 | 85 | 6 | 0 | 0 |
| ITR | 2025 | 2082 | 89 | 0 | 0 | 0 |
| ITR | 2026 | 1310 | 72 | 0 | 0 | 0 |

Exemplos de escala suspeita (provável informação em milhares): cd_cvm 14206 ITR 2023-03-31: 363046500; cd_cvm 14206 ITR 2023-06-30: 363046500; cd_cvm 14206 ITR 2023-09-30: 363046500; cd_cvm 16438 ITR 2023-09-30: 83597.

Documentos com números de 2020+ sem linha de ações: 1.

**Parecer.** Busca nos textos do "Relatório do Auditor Independente" (DFP) e "Relatório da Revisão Especial" (ITR), sem acento e em minúsculas, com prioridade pelo efeito: adversa > abstenção > continuidade (J2a, eliminatórios) > ressalva (J2b, trava). Um relatório com ressalva e incerteza sobre continuidade é J2a; `classes_ampliada` guarda todas as classes achadas na leitura ampliada. Uma ocorrência de "incerteza relevante/significativa" precedida de negação ("não existe", "não identificamos (a existência de)", "inexistência de", "ausência de", "nenhuma") é ignorada. O alcance da incerteza sobre continuidade tem três resultados: da companhia ou do grupo (`continuidade`, J2a); só de controlada, investida ou coligada, explícita ou pelo sujeito da passagem (`continuidade_terceiro`, alerta na ficha); e alcance ambíguo, quando a conclusão nomeia uma entidade que não é a companhia sem que a passagem diga quem é (`continuidade_ambigua`, trava de compras até revisão). O nome da companhia (`DENOM_CIA`) serve para reconhecer a própria. Os trechos de alerta ficam em `alertas`, e `trecho` é a passagem que justifica a classe ampliada. Depois da leitura cega de 55 relatórios (`aprovacao_j2.md`), a lista de frases-padrão removidas passou a incluir a variante "se existe uma incerteza significativa", palavras partidas ("se ex iste"), "concluímos sobre a adequação do uso", "opinião separada", "não fomos contratados", "nenhuma forma de asseguração" e referências a relatórios "anteriormente emitidos". Três leituras:

- `classe_literal`: os padrões pré-registrados em qualquer ponto do texto. **Inutilizável como está:** desde a NBC TA 570/700 (relatórios de 2016 em diante) todo relatório traz a frase-padrão "…se existe incerteza relevante em relação a eventos ou condições que possam levantar dúvida significativa em relação à capacidade de continuidade operacional…", e as revisões de ITR e os parágrafos de valores correspondentes trazem "não expressamos opinião ou qualquer forma de asseguração".
- `classe` (recomendada): os mesmos padrões, no texto sem as frases que contêm "se existe incerteza relevante", "se concluirmos que existe incerteza relevante", "qualquer forma de asseguração", "forma de conclusão", "eficácia dos controles internos", "opinião de auditoria" ou referências a relatórios anteriores ("emitiram", "emitimos", "outros auditores", "foram auditadas/revisadas/examinadas"); continuidade exige os dois termos a até 400 caracteres. É um desvio de redação da regra pré-registrada, a confirmar.
- `classe_ampliada`: `classe` mais variantes ("conclusão adversa", "abstenção de conclusão", "não expressamos (uma) conclusão", "incerteza significativa"+continuidade, termo usado antes de 2016).

Guardam-se os padrões achados (`padroes`, com prefixo `literal` para a leitura literal) e um trecho de ~300 caracteres.

| doc | dt_refer | docs | limpo | ressalva | adversa | abstenção | continuidade | sem relatório | ampliada ≠ classe | literal: continuidade | literal: qualquer modificação |
|---|---|---|---|---|---|---|---|---|---|---|---|
| DFP | 2010–2012 | 2009 | 1800 | 171 | 2 | 34 | 2 | 0 | 21 | 3 | 305 |
| DFP | 2013–2018 | 3824 | 3335 | 190 | 13 | 68 | 207 | 0 | 98 | 1674 | 2026 |
| DFP | 2019–2026 | 5026 | 4370 | 87 | 15 | 105 | 430 | 0 | 31 | 4670 | 4908 |
| ITR | 2010–2012 | 3988 | 3684 | 281 | 0 | 19 | 3 | 0 | 82 | 5 | 373 |
| ITR | 2013–2018 | 11404 | 10387 | 593 | 1 | 43 | 351 | 0 | 467 | 389 | 1287 |
| ITR | 2019–2026 | 15968 | 14226 | 320 | 2 | 49 | 1282 | 0 | 381 | 1485 | 2123 |

Concordância de `classe` com o campo estruturado da CVM (`TP_RELAT_AUD`/`TP_RELAT_ESP`, quando preenchido com um só valor):

| campo CVM \ classe por texto | limpo | ressalva | adversa | abstencao | continuidade |
|---|---|---|---|---|---|
| Adverso | 38 | 3 | 24 | 2 | 25 |
| Com Ressalva | 107 | 1550 | 5 | 38 | 241 |
| Negativa de Opinião | 335 | 5 | 1 | 221 | 68 |
| Sem Ressalva | 37094 | 62 | 3 | 56 | 1941 |

O mesmo para `classe_ampliada`:

| campo CVM \ classe ampliada | limpo | ressalva | adversa | abstencao | continuidade |
|---|---|---|---|---|---|
| Adverso | 2 | 0 | 85 | 4 | 1 |
| Com Ressalva | 96 | 1456 | 8 | 60 | 321 |
| Negativa de Opinião | 20 | 0 | 2 | 622 | 1 |
| Sem Ressalva | 36607 | 55 | 12 | 86 | 2365 |

Efeito pela leitura ampliada (alerta de terceiro conta à parte, pode coexistir com outra classe):

| doc | dt_refer | J2a | trava (ambíguo) | J2b | alerta de terceiro | limpo | relatórios |
|---|---|---|---|---|---|---|---|
| DFP | 2016+ | 856 | 10 | 150 | 38 | 5873 | 6915 |
| DFP | até 2015 | 158 | 1 | 274 | 8 | 3506 | 3944 |
| ITR | 2016+ | 2178 | 30 | 518 | 115 | 18744 | 21557 |
| ITR | até 2015 | 377 | 0 | 591 | 10 | 8829 | 9803 |

Relatórios com mais de uma classe na leitura ampliada (a classe é a primeira; J2a prevalece sobre J2b): continuidade,ressalva: 327; abstencao,continuidade: 236; abstencao,ressalva: 36; adversa,continuidade: 35; continuidade,continuidade_terceiro: 30; abstencao,continuidade_ambigua: 25; abstencao,continuidade,ressalva: 13; continuidade_ambigua,ressalva: 8; abstencao,continuidade,continuidade_terceiro: 8; continuidade,continuidade_ambigua: 7; adversa,ressalva: 4; adversa,continuidade,ressalva: 4; continuidade,continuidade_ambigua,ressalva,continuidade_terceiro: 3; continuidade,continuidade_ambigua,continuidade_terceiro: 3; adversa,abstencao,continuidade: 3; continuidade,ressalva,continuidade_terceiro: 2; abstencao,continuidade,continuidade_ambigua: 2; continuidade,continuidade_ambigua,ressalva: 1; abstencao,continuidade,continuidade_ambigua,continuidade_terceiro: 1.

- 1520 ITR 2019-06-30: "…1 e o ias 34 aplicaveis a elaboracao de informacoes trimestrais - itr, assim como pela apresentacao dessas informacoes de forma condizente com as normas expedidas pela comissao de valores mobiliarios .  consequentemente,…"
- 1520 ITR 2019-09-30: "…1 e o ias 34 aplicaveis a elaboracao de informacoes trimestrais - itr, assim como pela apresentacao dessas informacoes de forma condizente com as normas expedidas pela comissao de valores mobiliarios .  consequentemente,…"
- 701 ITR 2019-03-31: "… uma auditoria conduzida de acordo com as normas de auditoria e, consequentemente, nao nos permitiu obter seguranca de que tomamos conhecimento de todos os assuntos significativos que poderiam ser identificados em uma au…"
- 701 ITR 2019-06-30: "… uma auditoria conduzida de acordo com as normas de auditoria e, consequentemente, nao nos permitiu obter seguranca de que tomamos conhecimento de todos os assuntos significativos que poderiam ser identificados em uma au…"

O campo estruturado não é usado na classificação (a regra pré-registrada é a busca de texto), mas serve para estimar falsos positivos/negativos antes da leitura manual da amostra.

**Conferência com o terminal (`pit_fund`, `pit_shares`, 2013+).**

- `pit_fund`: 36225 linhas; casadas por (cd_cvm, doc, dt_refer): 36141; ausentes aqui: 84. Mesma versão: 100.0%; mesmo DT_RECEB: 100.0%; mesma base: 99.9%.

| campo | comparados | iguais (0,5%) | diferentes com a mesma base | nulos em um lado |
|---|---|---|---|---|
| PL | 36141 | 99.9% | 0 | 0 |
| PL controladores | 36141 | 99.9% | 0 | 0 |
| lucro | 36124 | 99.9% | 1 | 17 |
| lucro controladores | 36124 | 99.9% | 0 | 17 |

- Exemplos de diferença em PL: cd_cvm 15091 DFP 2019-12-31: aqui 2226589000 (ind) vs terminal 0 (con); cd_cvm 15091 ITR 2019-09-30: aqui 2365158000 (ind) vs terminal 0 (con); cd_cvm 21393 DFP 2022-12-31: aqui 617558000 (ind) vs terminal 0 (con).
- Exemplos de diferença em PL controladores: cd_cvm 15091 DFP 2019-12-31: aqui 2226589000 (ind) vs terminal 0 (con); cd_cvm 15091 ITR 2019-09-30: aqui 2365158000 (ind) vs terminal 0 (con); cd_cvm 21393 DFP 2022-12-31: aqui 617558000 (ind) vs terminal 0 (con).
- Exemplos de diferença em lucro: cd_cvm 15091 DFP 2019-12-31: aqui -157681000 (ind) vs terminal 301708000 (con); cd_cvm 15091 ITR 2019-09-30: aqui -22060000 (ind) vs terminal 301708000 (con); cd_cvm 21393 DFP 2022-12-31: aqui 786087000 (ind) vs terminal 0 (con).
- Exemplos de diferença em lucro controladores: cd_cvm 15091 DFP 2019-12-31: aqui -157681000 (ind) vs terminal 301708000 (con); cd_cvm 15091 ITR 2019-09-30: aqui -22060000 (ind) vs terminal 301708000 (con); cd_cvm 21393 DFP 2022-12-31: aqui 786087000 (ind) vs terminal 0 (con).

- `pit_shares` (só linhas DFP/ITR, 2020+): 18486; casadas 18485; quantidade total igual em 100.0% de 18485; tesouraria igual em 100.0% de 18485; DT_RECEB igual em 100.0%.

## 9. Anomalias (com exemplos)

- Documentos com números sem `lucro_liq`: **23**. Ex.: 25151 ITR 2020-06-30; 25968 ITR 2021-03-31; 25968 ITR 2021-06-30; 23043 ITR 2012-03-31
- Documentos com números sem `pl_total`: **0**
- PL total negativo (passivo a descoberto; não é erro, mas afeta ROE/ROIC): **5308**. Ex.: 1520 DFP 2019-12-31; 1520 ITR 2020-03-31; 1520 ITR 2020-06-30; 1520 ITR 2020-09-30
- D&A negativa (sinal invertido pela companhia): **127**. Ex.: 1694 ITR 2015-06-30; 1694 ITR 2015-09-30; 2100 ITR 2011-03-31; 3204 DFP 2019-12-31
- Caixa restrito maior que caixa + aplicações: **4**. Ex.: 2062 DFP 2010-12-31; 4111 ITR 2013-03-31; 4758 ITR 2015-09-30; 9989 DFP 2016-12-31
- Documento com escalas mistas (MIL e UNIDADE): **0**
- DFP com exercício diferente de 12 meses: **202**. Ex.: 14206 DFP 2023-12-31 (1.0 meses); 22977 DFP 2023-12-31 (1.0 meses); 22586 DFP 2023-12-31 (1.0 meses); 27006 DFP 2023-12-31 (11.4 meses)
- DT_RECEB mais de 365 dias depois do DT_REFER: **717**. Ex.: 14206 ITR 2023-03-31 receb 2024-07-15; 14206 ITR 2023-06-30 receb 2024-07-15; 16705 ITR 2023-03-31 receb 2024-07-09; 16705 ITR 2023-06-30 receb 2024-07-09
- Ativo total ≤ 0 no balanço guardado: **0**
- Lucro dos controladores com sinal oposto ao lucro total (consolidado): **271**. Ex.: 701 ITR 2026-06-30; 1520 DFP 2023-12-31; 1562 ITR 2022-03-31; 1562 ITR 2023-09-30
- Empresa que alterna entre consolidado e individual: **154**. Ex.: cd_cvm 701; cd_cvm 1120; cd_cvm 1694; cd_cvm 2488
- Setor do cadastro 'Bancos' com plano comercial: **63**. Ex.: 24554 ITR 2022-03-31; 24554 ITR 2022-06-30; 24554 ITR 2022-09-30; 6041 ITR 2020-03-31
- Plano de banco com setor do cadastro diferente de bancos/arrendamento/intermediação: **34**. Ex.: 16438 (Emp. Adm. Part. - Telecomunicações); 17922 (Emp. Adm. Part. - Crédito Imobiliário); 18759 (Securitização de Recebíveis); 21750 (Securitização de Recebíveis)
- DFC do arquivo sem a linha-subtotal 6.02 (as linhas filhas existem; `capex` e `capex_contrato` ficam ausentes): **6**. Ex.: 22799 ITR 2021-12-31; 25895 ITR 2021-09-30; 25690 ITR 2021-09-30; 25658 ITR 2021-09-30
- DFC do arquivo sem a linha-subtotal 6.03 (as linhas filhas existem; `dividendos_pagos` fica ausente): **4**. Ex.: 23167 ITR 2021-06-30; 22799 ITR 2021-12-31; 24708 ITR 2021-09-30; 25658 ITR 2021-09-30
- DFC ausente no arquivo na base guardada (`fco`, `capex`, `dividendos_pagos` ausentes): **7**. Ex.: 25380 ITR 2020-03-31; 25968 ITR 2021-03-31; 23337 ITR 2013-03-31; 23337 ITR 2013-06-30
- Capex com linha mista imobilizado/intangível + ativo de contrato/financeiro (fica no capex; anotada): **724**. Ex.: 14451 ITR 2023-06-30; 14451 ITR 2023-09-30; 25577 ITR 2023-06-30; 23000 ITR 2023-06-30
- Linha de ativo indenizável que também cita imobilizado/intangível (vai para `capex_contrato`; anotada): **68**. Ex.: 19763 ITR 2023-03-31; 19763 ITR 2023-06-30; 19763 ITR 2023-09-30; 19763 ITR 2024-03-31
- Banco sem `pdd` (DFP): o arquivo não tem linha de perda/provisão de crédito na DRE nem no DFC: **71**. Ex.: 16438 DFP 2023-12-31; 22420 DFP 2023-12-31; 20567 DFP 2023-12-31; 1244 DFP 2022-12-31
- Banco sem `pdd` (DFP): só há linha fora da regra (reversão, recuperação, ganho, sinistro, juros): **0**
- Banco sem `pdd` (ITR): o arquivo não tem linha de perda/provisão de crédito na DRE nem no DFC: **208**. Ex.: 16438 ITR 2023-06-30; 16438 ITR 2023-09-30; 18554 ITR 2023-03-31; 18554 ITR 2023-06-30
- Banco sem `pdd` (ITR): só há linha fora da regra (reversão, recuperação, ganho, sinistro, juros): **4**. Ex.: 80020 ITR 2024-06-30; 80020 ITR 2024-09-30; 6076 ITR 2022-09-30; 17922 ITR 2021-09-30
- Banco com `pdd` = 0 no acumulado (linha existe, valor zero): **126**. Ex.: 1201 ITR 2012-03-31; 1724 ITR 2019-03-31; 1724 ITR 2019-06-30; 6041 ITR 2021-09-30
- Linhas duplicadas nas demonstrações (mesma conta, período e documento): 44592, das quais 166 com valores diferentes (fica a primeira). Ex.: [24864, '2018-12-31', 'DFC_MI', '6.01.01.15', '2018-01-01', '2018-12-31', 0.0, 91000.0]; [24392, '2019-12-31', '1.02.01.10.05', 45881000.0, 187636000.0]; [27200, '2022-12-31', 'DRE', '3.99.01.01', '2022-01-01', '2022-12-31', 4061.3799999999997, 0.0]

## 10. Questões em aberto

1. **Versões antigas.** Os números das versões anteriores não estão nos arquivos da CVM; para ter a "leitura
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

