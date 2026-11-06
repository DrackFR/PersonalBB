# Relatório da base de cadastro point-in-time (CVM)

Banco: `/home/claude/v3/base/cadastro.sqlite`. Código: `/home/claude/v3/pipeline/cadastro.py` (e `cadastro_relatorio.py`). Retrato do cadastro: **2026-10-27**. Período reservado jul/2012–mai/2018: nada aqui calcula retorno ou desempenho; a conferência com o terminal lê só `pit_company` e `pit_listing`.

## 1. O que há de importante (ler primeiro)

1. **Regra de disponibilidade.** Todo valor vale a partir do `DT_RECEB` do documento que o contém (`ID_Documento` da linha); nos registros que se repetem em vários FRE vale o menor `DT_RECEB` entre os documentos observados (`disponivel_em`). Detalhes na seção 3.
2. **Só a última versão tem conteúdo.** Em todos os anos, as subtabelas de FCA e FRE trazem apenas a versão mais recente de cada (empresa, `DT_REFER`) (FCA: 11631 de 11631 documentos com conteúdo são a maior versão do índice). O conteúdo das versões anteriores não é recuperável e não é usado. Uma versão final recebida meses ou anos depois da primeira empurra a disponibilidade do conteúdo para a frente (seção 3).
   Mediana da defasagem entre a 1ª versão e a versão com conteúdo: 65 dias no FCA e 324 dias no FRE.
3. **O campo de ticker (`Codigo_Negociacao`) está vazio em todos os FCA com referência 2010–2017.** O primeiro ticker disponível vem de documento recebido em 2018-01-22. Portanto a tabela `ticker_intervalo` só cobre tickers que aparecem em FCA de 2018 em diante; antes disso há tipo de título, classe, segmento e mercado por empresa (tabela `listagem`), mas não código de negociação (seção 4). O `pit_listing` do terminal tem a mesma limitação.
4. **FRE 2024–2026 não traz as tabelas de desdobramento e de dividendos** (mudança de layout do formulário; 2023 vem quase vazio). `fre_evento_acoes` e `fre_dividendos` terminam, na prática, nos FRE de referência 2022; os eventos posteriores só existem em IPE e preços (seção 2).
5. **O cadastro é um retrato** (fim de out/2026). `SETOR_ATIV`, `SIT_EMISSOR`, `TP_MERC`, `CONTROLE_ACIONARIO` não são point-in-time: 130 empresas mudaram de setor no histórico do FCA (94 também no setor-base, sem o prefixo de holding) e 232 de situação do emissor, e o setor do retrato difere do último setor do FCA em 25 empresas. O histórico point-in-time está em `fca_geral_pit`, `setor_pit` e `sit_emissor_pit`.

Tabelas do banco (linhas):

| tabela | linhas | conteúdo |
|---|---:|---|
| `empresa` | 2567 | cadastro normalizado (1 linha por CD_CVM) |
| `fca_documento` | 25821 | índice de todos os documentos FCA (todas as versões) |
| `fca_geral` | 11631 | conteúdo `geral` por documento (setor, situação, controle, mercados) |
| `fca_geral_pit` | 3402 | intervalos [disp_ini, disp_fim) do estado conhecido |
| `setor_pit` | 1427 | histórico point-in-time do setor |
| `sit_emissor_pit` | 1930 | histórico point-in-time da situação do emissor |
| `listagem` | 13068 | valores mobiliários por documento FCA (tipo, classe, ticker, mercado, segmento, datas, unit) |
| `ticker_intervalo` | 707 | ticker → cd_cvm com intervalos de validade e de conhecimento |
| `ticker_conflito` | 0 | mesmo ticker em empresas diferentes com intervalos sobrepostos |
| `fre_documento` | 73421 | índice de documentos FRE |
| `fre_evento_acoes` | 2749 | desdobramentos, grupamentos e bonificações (razões calculadas) |
| `fre_evento_acoes_classe` | 453 | quantidades antes/depois por classe de PN |
| `fre_dividendos_exercicio` | 16326 | resumo de dividendos por exercício (lucro ajustado, payout, retido) |
| `fre_dividendos` | 41926 | dividendos/JCP por exercício, espécie, classe, tipo e data de pagamento |
| `fre_capital` | 6911 | ações por classe (capital_social_classe_acao) com tipo de capital e data |
| `fre_capital_total` | 45661 | ações ON/PN/total por tipo de capital (capital_social) |
| `fre_tesouraria` | 6109 | movimentação de ações em tesouraria por exercício e classe (3 últimos exercícios de cada FRE) |
| `fre_tesouraria_posicao` | 7527 | posição de tesouraria por lote (FRE ref. 2010–2016; só a tabela `ultimo_exercicio`) |
| `controle` | 130985 | controladores e participantes de acordo (com cadeia e nível) |
| `controle_resumo` | 11387 | por documento FRE: nº de acionistas/controladores e soma dos percentuais diretos |
| `controle_pit` | 11163 | vigência [disp_ini, disp_fim) de cada documento FRE de posição acionária (não obsoleto) |
| `ipe` | 639594 | índice de documentos IPE (sem PDF) |
| `anomalia` | 25 | contagem e exemplos de anomalias por tabela |
| `verificacao` | 32 | invariantes anti look-ahead verificados no build |
| `doc_colunas` | 17 | regra de disponibilidade por coluna |
| `meta_entrada` | 52 | arquivos de entrada com tamanho e SHA-256 |

Views: `v_ipe` (monta o link), `v_evento_acoes_unico`, `v_dividendos_unico`, `v_capital_unico` (uma linha por registro, a de `primeira_obs=1`), `v_ticker_cd`, `v_tesouraria_fim_exercicio` (saldo final de tesouraria por empresa, fim de exercício e classe, uma linha por versão distinta).

## 2. Cobertura por ano e tabela

**FCA, por ano de referência (`DT_REFER`).** `docs` = todas as versões no índice; `geral` = documentos com conteúdo (última versão); `c/ VM` = com linhas de valor mobiliário; `títulos` = valores mobiliários de capital (ON, PN, unit, certificado de depósito, BDR, bônus); `c/ ticker` = com ticker em formato válido.

| ano | docs | geral | empresas | c/ VM | linhas VM | títulos | c/ ticker |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2010 | 1096 | 646 | 646 | 546 | 635 | 444 | 0 |
| 2011 | 1947 | 685 | 685 | 433 | 530 | 371 | 0 |
| 2012 | 2142 | 676 | 676 | 385 | 494 | 331 | 0 |
| 2013 | 1887 | 664 | 664 | 334 | 434 | 274 | 0 |
| 2014 | 1993 | 667 | 667 | 542 | 658 | 463 | 0 |
| 2015 | 1654 | 657 | 657 | 540 | 658 | 450 | 0 |
| 2016 | 1521 | 648 | 648 | 526 | 639 | 437 | 0 |
| 2017 | 1586 | 638 | 638 | 513 | 628 | 430 | 0 |
| 2018 | 1420 | 650 | 650 | 506 | 751 | 594 | 419 |
| 2019 | 1311 | 634 | 634 | 498 | 779 | 597 | 463 |
| 2020 | 1277 | 684 | 684 | 548 | 856 | 634 | 503 |
| 2021 | 1682 | 761 | 760 | 630 | 1002 | 692 | 539 |
| 2022 | 1434 | 766 | 766 | 659 | 1010 | 657 | 533 |
| 2023 | 1253 | 731 | 731 | 661 | 1011 | 642 | 526 |
| 2024 | 1287 | 733 | 733 | 670 | 1023 | 637 | 526 |
| 2025 | 1301 | 715 | 715 | 657 | 995 | 611 | 505 |
| 2026 | 1030 | 676 | 676 | 628 | 965 | 587 | 488 |

**FRE, por ano de referência.** Contagem de linhas nas tabelas (inclui repetições do mesmo registro em vários documentos; `únicos` = registros distintos por `chave`). `ctrl` = linhas de controlador/acordo; `docs c/ ctrl` = documentos com ao menos um controlador direto.

| ano | docs | empresas | eventos | divid. exerc. | divid. detalhe | capital classe | capital total | ctrl | docs c/ ctrl |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2010 | 2783 | 651 | 205 | 1166 | 3190 | 372 | 1746 | 8144 | 518/650 |
| 2011 | 4110 | 672 | 180 | 1177 | 3281 | 397 | 2091 | 6935 | 539/672 |
| 2012 | 4239 | 667 | 185 | 1236 | 3555 | 405 | 2422 | 6891 | 548/669 |
| 2013 | 4456 | 648 | 223 | 1255 | 3591 | 482 | 2616 | 6591 | 533/653 |
| 2014 | 4119 | 648 | 195 | 1260 | 3388 | 469 | 2561 | 7184 | 541/648 |
| 2015 | 4210 | 639 | 191 | 1212 | 3206 | 506 | 2450 | 6877 | 532/640 |
| 2016 | 4308 | 613 | 195 | 1176 | 3019 | 500 | 2699 | 6501 | 515/616 |
| 2017 | 4324 | 613 | 202 | 1159 | 2805 | 474 | 2872 | 6659 | 508/617 |
| 2018 | 4435 | 631 | 195 | 1177 | 2772 | 440 | 2995 | 6602 | 528/633 |
| 2019 | 4498 | 615 | 187 | 1180 | 2799 | 456 | 2988 | 5965 | 518/615 |
| 2020 | 4238 | 662 | 232 | 1350 | 3110 | 461 | 3222 | 6643 | 557/664 |
| 2021 | 5050 | 746 | 275 | 1503 | 3581 | 461 | 3606 | 7556 | 647/756 |
| 2022 | 5077 | 759 | 282 | 1448 | 3562 | 452 | 3775 | 7432 | 644/761 |
| 2023 | 5216 | 717 | 2 | 27 | 67 | 235 | 2492 | 8745 | 610/716 |
| 2024 | 5115 | 721 | 0 | 0 | 0 | 264 | 2496 | 10090 | 604/722 |
| 2025 | 4946 | 700 | 0 | 0 | 0 | 292 | 2402 | 11010 | 586/700 |
| 2026 | 2297 | 655 | 0 | 0 | 0 | 245 | 2228 | 11160 | 547/655 |

Registros únicos: 875 eventos de ações (de 2749 linhas), 20788 linhas de dividendos (de 41926), 2401 linhas de capital por classe (de 6911). As tabelas `distribuicao_dividendos*` e `capital_social_desdobramento*` não existem nos zips de 2024–2026 e quase não têm linhas em 2023.

Eventos únicos por tipo: SPLIT: 342 (17 com razão incoerente com o tipo, 6 sem razão calculável); REVERSE_SPLIT: 318 (17 com razão incoerente com o tipo, 10 sem razão calculável); BONUS: 215 (13 com razão incoerente com o tipo, 14 sem razão calculável).

**IPE, por ano de entrega.** `RE/RC` = reapresentação espontânea / por exigência; `sem protocolo` = `Protocolo_Entrega` vazio (todo o IPE até 2014 e parte do 2015; o número do protocolo vem do link).

| ano | linhas | empresas | fatos relevantes | RE/RC | sem protocolo |
|---|---:|---:|---:|---:|---:|
| 2010 | 24339 | 581 | 1177 | 4573 | 24339 |
| 2011 | 24951 | 586 | 1162 | 4335 | 24951 |
| 2012 | 26880 | 613 | 1189 | 4280 | 26880 |
| 2013 | 27033 | 612 | 1219 | 3865 | 27033 |
| 2014 | 27896 | 622 | 1486 | 4127 | 27896 |
| 2015 | 30175 | 727 | 1633 | 3506 | 3615 |
| 2016 | 31893 | 767 | 1684 | 3494 | 0 |
| 2017 | 34348 | 740 | 2055 | 3427 | 0 |
| 2018 | 38039 | 743 | 2153 | 3798 | 0 |
| 2019 | 42566 | 731 | 2210 | 3643 | 1 |
| 2020 | 43195 | 769 | 2812 | 3170 | 0 |
| 2021 | 52065 | 848 | 3227 | 4038 | 0 |
| 2022 | 49168 | 823 | 2670 | 4648 | 243 |
| 2023 | 49919 | 786 | 2646 | 4722 | 854 |
| 2024 | 49838 | 776 | 2768 | 4183 | 898 |
| 2025 | 49112 | 767 | 2770 | 4312 | 904 |
| 2026 | 38177 | 719 | 2101 | 3294 | 554 |

Duplicatas exatas removidas no IPE: 933. Linhas cuja entrega mais antiga no mesmo protocolo é anterior à própria linha (reapresentação com `disponivel_em` recuado): 39.

**Cobertura do cadastro** (empresas do `cad_cia_aberta.csv` presentes em cada fonte): FCA com conteúdo: 1234 (48.1%); FRE: 1212 (47.2%); IPE: 1203 (46.9%); com ticker: 453 (17.6%). Total no cadastro: 2567.

### 2.1 Tesouraria (`fre_tesouraria`, `v_tesouraria_fim_exercicio`)

Fonte: `valor_mobiliario_tesouraria_movimentacao` (só `Valor_Mobiliario` = Ações; presente nos FRE 2010–2023, ausente em 2024–2026). Cada FRE traz os três últimos exercícios sociais por classe, então o mesmo exercício aparece em até três FRE; vale a regra geral (`disponivel_em` = menor `DT_RECEB` entre os documentos com o registro idêntico). Quando versões discordam sobre o saldo de um exercício passado, cada uma fica como linha própria com a sua data; a view `v_tesouraria_fim_exercicio` devolve uma linha por versão distinta (`versao_n`, `n_versoes`, `qtd_final_diverge`) e `classe_norm` segue `fre_capital` (ON, PN, PNA, PNB…). `classe_norm` vazia: especie da ação em branco no arquivo.

| ano ref. | docs FRE | empresas FRE | linhas | docs c/ linhas | empresas c/ linhas | empresas c/ saldo > 0 | cadeia ≠ | exercícios | linhas posição |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2010 | 2783 | 651 | 392 | 140 | 140 | 113 | 0 | 2007–2010 | 1158 |
| 2011 | 4110 | 672 | 428 | 141 | 141 | 120 | 0 | 2008–2011 | 930 |
| 2012 | 4239 | 667 | 474 | 157 | 157 | 129 | 0 | 2009–2012 | 1180 |
| 2013 | 4456 | 648 | 489 | 158 | 157 | 121 | 0 | 2010–2013 | 1331 |
| 2014 | 4119 | 648 | 479 | 154 | 154 | 121 | 0 | 2011–2014 | 1193 |
| 2015 | 4210 | 639 | 461 | 150 | 149 | 128 | 0 | 2011–2015 | 1696 |
| 2016 | 4308 | 613 | 450 | 144 | 144 | 128 | 0 | 2013–2016 | 39 |
| 2017 | 4324 | 613 | 470 | 149 | 149 | 136 | 0 | 2014–2017 | 0 |
| 2018 | 4435 | 631 | 456 | 145 | 145 | 135 | 0 | 2015–2018 | 0 |
| 2019 | 4498 | 615 | 478 | 152 | 152 | 141 | 0 | 2016–2019 | 0 |
| 2020 | 4238 | 662 | 484 | 155 | 155 | 139 | 0 | 2017–2020 | 0 |
| 2021 | 5050 | 746 | 510 | 173 | 173 | 159 | 0 | 2018–2021 | 0 |
| 2022 | 5077 | 759 | 531 | 199 | 198 | 183 | 0 | 2018–2022 | 0 |
| 2023 | 5216 | 717 | 7 | 4 | 4 | 4 | 0 | 2020–2022 | 0 |
| 2024 | 5115 | 721 | 0 | 0 | 0 | 0 | 0 |  | 0 |
| 2025 | 4946 | 700 | 0 | 0 | 0 | 0 | 0 |  | 0 |
| 2026 | 2297 | 655 | 0 | 0 | 0 | 0 | 0 |  | 0 |

Linhas ausentes não significam tesouraria zero: o arquivo só traz classes com movimento ou saldo informado, e o FRE de uma empresa sem linhas pode simplesmente não ter preenchido o item. Para N, tratar a ausência como “sem informação”, não como zero.

Linhas: 6109 (2915 registros únicos por `chave`), 316 empresas. **Cadeia** `Final = Inicial + Adquirida − Alienada − Cancelada` (tolerância 0,5 ação): confere em 6109, falha em 0 (sinalizadas em `cadeia_ok = 0` e com `cadeia_dif`), não verificável em 0. A view tem 2884 linhas (316 empresas).

Versões que discordam sobre o saldo final de um exercício passado: 213 chaves (empresa, exercício, classe), cada versão com a sua `disponivel_em`. Material (> 2% do capital integralizado, exercícios encerrados desde 2018, primeira versão disponível): 77 de 669 empresa-exercícios; 333 sem capital integralizado comparável no mesmo FRE; 1 com tesouraria acima do capital (inconsistência de quantidade ou de escala).

Exemplos de tesouraria material (maior razão por empresa, até 30%):

| empresa | exercício | ações em tesouraria | capital integralizado (ações) | razão | disponível em |
|---|---|---:|---:|---:|---|
| IRB - BRASIL RESSEGUROS S.A. | 2022-12-31 | 12.603.800 | 82.263.012 | 15,3% | 2023-05-05 |
| OI S.A. - EM RECUPERAÇÃO JUDICIAL | 2021-12-31 | 645.861.440 | 6.598.224.091 | 9,8% | 2023-03-27 |
| LINX S.A. | 2020-12-31 | 14.819.772 | 189.408.960 | 7,8% | 2021-07-13 |

**`..._tesouraria_ultimo_exercicio`** (FRE ref. 2010–2016, 774 documentos, posição por lote com `Data_Aquisicao`, sem data de referência explícita) foi incluída em `fre_tesouraria_posicao` porque acrescenta cobertura que a movimentação não tem: 91 documentos de 36 empresas com posição > 0 e nenhuma linha de movimentação, e 29 pares (documento, classe) com posição > 0 sem a classe na movimentação. Onde ambas existem, a soma dos lotes nem sempre bate com o saldo final do último exercício (a posição não tem data de referência), então não deve ser misturada com `fre_tesouraria` sem checagem.

## 3. Versões e datas: como aparecem e a regra de disponibilidade

**Estrutura.** Os índices (`fca_cia_aberta_AAAA.csv`, `fre_cia_aberta_AAAA.csv`) trazem uma linha por documento entregue: `ID_DOC`, `DT_REFER`, `VERSAO`, `DT_RECEB`. No FCA, `DT_REFER` é sempre `AAAA-01-01` (referência nominal do ano); no FRE também, exceto uma minoria de datas pontuais (31/03, 30/06 etc.) e, desde a referência 2023, `AAAA-12-31`. Cada reenvio gera nova versão com novo `ID_DOC` e novo `DT_RECEB`. As subtabelas (`geral`, `valor_mobiliario`, tabelas do FRE) carregam o `ID_Documento` e só existem para a versão mais recente.

- FCA: 11633 pares (empresa, referência); 65.2% têm mais de uma versão (média 2.2, máximo 17).
- FRE: 11388 pares; 85.6% têm mais de uma versão (média 6.4, máximo 40).

**Defasagem entre a primeira versão e a versão com conteúdo** (dias; o conteúdo só vale a partir da segunda data):

| documento | n | mediana | p90 | p99 | máximo | > 180 dias | > 365 dias |
|---|---:|---:|---:|---:|---:|---:|---:|
| FCA (`geral`) | 11631 | 65 | 257 | 370 | 2949 | 21.5% | 1.0% |
| FRE (posição acionária) | 11387 | 324 | 358 | 483 | 2537 | 69.7% | 5.6% |

Maiores defasagens no FCA (cd_cvm, referência, versão final, primeira recepção → recepção final): 15199, 2013, v4, 2013-03-27 → 2021-04-23; 15199, 2014, v3, 2014-03-31 → 2021-04-23; 15199, 2015, v3, 2015-03-04 → 2021-04-23.

**Documento obsoleto na chegada** (`obsoleto_na_chegada=1`): a empresa já tinha recebido, até o dia do recebimento, um documento com `DT_REFER` posterior. Isso ocorre quando a versão final de uma referência antiga é reenviada depois da referência seguinte (52 de 11631 documentos FCA com conteúdo; 334 de 73421 documentos FRE). Esses documentos ficam fora de `fca_geral_pit`, `setor_pit`, `sit_emissor_pit` e dos intervalos de ticker (descreveriam um estado anterior ao já conhecido).

**Regra de disponibilidade adotada**

- FCA/FRE: `disponivel_em` = `DT_RECEB` do documento (`ID_Documento`) em que a linha está. Nunca se atribui à linha o `DT_RECEB` de outra versão do mesmo (empresa, referência).
- FRE, registros repetidos (o mesmo desdobramento, pagamento, capital ou exercício reaparece em FRE de anos seguintes): `disponivel_em` = menor `DT_RECEB` entre os documentos observados que contêm o registro idêntico (`chave`); a linha de `primeira_obs=1` é a que o originou. Datas de conteúdo (`data_aprovacao`, `dt_pagamento`, `dt_composicao`) são datas do fato, não de disponibilidade.
- IPE: `disponivel_em` = menor `Data_Entrega` entre as linhas do mesmo protocolo. `Data_Referencia` é a data do ato (para assembleias, pode ser futura: 70499 linhas têm referência posterior à entrega) e não serve de disponibilidade. Reapresentações (RE/RC) carregam a data da reentrega; a entrega original, quando fora das linhas, é desconhecida e a data da reentrega é o limite conservador.
- Cadastro (`empresa`): `DT_CANCEL`/`MOTIVO_CANCEL` conhecidos a partir de `DT_CANCEL` (`saida_disponivel_em`); o arquivo não traz data de publicação separada. Demais campos de situação são do retrato.
- Todas as datas têm granularidade de dia. O consumidor deve usar um valor apenas em datas **estritamente posteriores** a `disponivel_em` (D+1).
- Consequência prática: o que o FCA/FRE de uma referência diz só entra no modelo na data da versão final. Em compensação, o estado “corrente” em t é o do documento não obsoleto de maior `DT_REFER` recebido até t (é o que `fca_geral_pit` entrega).

## 4. Tickers e empresas

`ticker_intervalo`: 707 intervalos, 707 tickers, 453 empresas, todos a partir de FCA com referência ≥ 2018. Só entram títulos de capital (ON, PN, unit, certificado de depósito, BDR, bônus) com ticker em formato `AAAA9`, `AAAA99` ou com sufixo de letra; tickers de debêntures e outros ficam só em `listagem`.

Como termina cada intervalo: aberto: 477; cancelamento: 89; ausencia: 75 (14 só pelo último documento da empresa); declarado: 66. `ausencia` = o primeiro documento (não obsoleto, com tickers) que deixa de listá-lo; `cancelamento` = último documento lista o ticker e a empresa foi cancelada (`DT_CANCEL`).

Início da validade (`valido_de`): conhecido_desde: 11; declarado: 640; placeholder_descartado: 56. Datas de início 1977-07-20 (padrão do cadastro) e 1º de janeiro foram descartadas como placeholder e substituídas por `conhecido_desde`. 3 intervalos têm lacunas de 1–2 documentos preenchidas (ex.: o FCA 2020 e 2021 da Eletrobras omitem a linha da ON; ELET3 segue listada depois).

**Duas datas por intervalo, para não confundir identidade com conhecimento:** `valido_de`/`fim_provavel` dizem o período que o mapeamento descreve (declarado pela companhia, ou limitado pelos documentos); `conhecido_desde`/`fim_conhecido_em` dizem quando o modelo passa a saber disso (DT_RECEB). Em t, usar o mapeamento só se `conhecido_desde < t` e tratar o ticker como ativo até `fim_conhecido_em`.

**Conflitos ticker → empresa:** 0 casos de um mesmo ticker (em formato válido) associado a duas empresas com intervalos sobrepostos.
Colisões entre empresas só aparecem em valores que não são tickers (placeholders digitados no campo): `0000` (4 empresas), `000000` (3 empresas), `NÃOHÁ` (2 empresas), `NÃO` (2 empresas), `N/A` (2 empresas), `00000` (2 empresas). 451 linhas têm ticker em formato inválido e ficam com `ticker` nulo e `ticker_raw` preservado.
Formato inválido por tipo de erro: texto (placeholder ou erro): 225; número (outro): 158; código CVM digitado no campo: 68. Não é possível recuperar o ticker nesses casos a partir dos dados da CVM (ex.: a CSN aparece com `4030`, que é o seu CD_CVM).

**Mudança de ticker na mesma empresa** (não é conflito): cd 701: BAHI3 (2018) → BIED3 (2025); cd 2437: ELET3 (2020) → AXIA3 (2026); cd 4669: GUAR3 (2018) → RIAA3 (2026); cd 6076: FNCN3 (2018) → DMFN3 (2023); cd 6173: FJTA3 (2018) → TASA3 (2020); cd 6505: VVAR3 (2019) → VIIA3 (2021) → BHIA3 (2023).

**Reuso de ticker antes de 2018 não é observável nestes dados:** sem ticker nos FCA 2010–2017, um ticker de uma empresa cancelada em 2014 e reutilizado por outra em 2020 aparece só para a segunda, com `valido_de` no início declarado dela (ou em `conhecido_desde`). Para datas anteriores a `valido_de` o ticker fica sem empresa, o que evita o mapeamento errado, mas deixa a janela sem cobertura; ela precisa ser fechada com outra fonte (COTAHIST/ISIN), fora do escopo desta base.

**Empresas sem ticker.** Do cadastro, 495 têm `TP_MERC` com BOLSA (345 ativas, 145 canceladas); 114 delas sem nenhum ticker em `ticker_intervalo` (32 ativas, 82 canceladas). As canceladas antes de 2018 não têm FCA com ticker por construção. 
  Ativas em bolsa sem ticker (amostra): 3271 ENERGISA MINAS RIO - DISTRIBUIDORA DE EN; 4030 CIA SIDERURGICA NACIONAL; 5576 ENERGISA MATO GROSSO DO SUL - DIST DE EN; 8036 LIGHT SERVIÇOS DE ELETRICIDADE SA; 8192 TREVISA  INVESTIMENTOS SA; 9083 NORDON INDUSTRIAS METALURGICAS S.A.; 13366 HAGA S.A. INDÚSTRIA E COMÉRCIO; 13471 PLASCAR PARTICIPAÇÕES INDUSTRIAIS S.A.
  Empresas com ação/unit em BOLSA em FCA ≥ 2018 e nenhum ticker válido: 43 (campo vazio ou fora do formato).
  Empresas com título de capital em BOLSA em FCA < 2018 (sem ticker por layout): 452.

**Units.** Composição lida do texto livre `Composicao_BDR_Unit` (`unit_on`, `unit_pn`; `unit_parse` = ok | parcial | nao_parseado | vazio). 
Linhas de unit provável (tipo UNIT/CDVM ou ticker terminado em 11) em FCA ≥ 2018: ok: 101; vazio: 89; parcial: 14. Sem composição no arquivo não há como derivá-la aqui (ex.: certificados de depósito sem texto). Exemplos lidos: ALUP11 = 1 ON + 2 PN; ENGI11 = 1 ON + 4 PN; KLBN11 = 1 ON + 4 PN; SANB11 = 1 ON + 1 PN; TAEE11 = 1 ON + 2 PN.

## 5. Saídas: `MOTIVO_CANCEL` e `DT_CANCEL`

1899 empresas canceladas: `DT_CANCEL` preenchida em 100.0%; `MOTIVO_CANCEL` em 99.9%. Entre as demais (668), nenhuma tem `DT_CANCEL` nem motivo.

| motivo | grupo | n | com DT_CANCEL | 1º ano | último ano |
|---|---|---:|---:|---:|---:|
| CANCELAMENTO VOLUNTÁRIO | VOLUNTARIO | 393 | 393 | 2010 | 2026 |
| ELISÃO POR INCORPORAÇÃO | INCORPORACAO | 280 | 280 | 1984 | 2026 |
| ATENDIMENTO AS NORMAS DA INSTR CVM 03/78 | NORMA_CVM_ANTIGA | 253 | 253 | 1984 | 1998 |
| ATENDIMENTO AS NORMAS DA INSTRUÇÃO CVM Nº 361/02 | OPA_CVM361 | 218 | 218 | 1997 | 2009 |
| CANCELAMENTO DE OFÍCIO C/BASE INSTR. CVM 287/98 | DE_OFICIO | 203 | 203 | 1999 | 2008 |
| ATENDIMENTO AS NORMAS DA INSTR CVM 229/95 | NORMA_CVM_ANTIGA | 187 | 187 | 1998 | 2002 |
| CANCELAMENTO DE OFÍCIO | DE_OFICIO | 137 | 137 | 2010 | 2026 |
| ENQUADRAMENTO EXCEÇÕES DA INSTR. CVM 03/78 | NORMA_CVM_ANTIGA | 110 | 110 | 1984 | 1996 |
| Migração de Registro (Resolução n° 60) | MIGRACAO_RES60 | 46 | 46 | 2022 | 2022 |
| ELISÃO POR EXTINÇÃO DA CIA | EXTINCAO_LIQUIDACAO_TRANSFORMACAO | 14 | 14 | 2003 | 2025 |
| ELISÃO POR LIQUIDAÇÃO | EXTINCAO_LIQUIDACAO_TRANSFORMACAO | 13 | 13 | 1986 | 2017 |
| INCORPORAÇÃO | INCORPORACAO | 12 | 12 | 2001 | 2022 |
| ELISÃO POR TRANSFORMAÇÃO | EXTINCAO_LIQUIDACAO_TRANSFORMACAO | 10 | 10 | 1988 | 2006 |
| CANCELAMENTO OFICIO COM BASE INSTR. CVM 29/84 | DE_OFICIO | 9 | 9 | 1986 | 1998 |
| CANCELAMENTO A PEDIDO (Cia Incentivada) | VOLUNTARIO | 4 | 4 | 2021 | 2022 |
| ENQUADRAMENTO HIPÓTESE ESTAB P/ COML EM 29/10/79 | NORMA_CVM_ANTIGA | 4 | 4 | 1984 | 1994 |
| (vazio) |  | 2 | 2 | 1986 | 1987 |
| LIQUIDAÇÃO EXTRAJUDICIAL | EXTINCAO_LIQUIDACAO_TRANSFORMACAO | 2 | 2 | 1999 | 2020 |
| CANCELAMENTO A PEDIDO | VOLUNTARIO | 1 | 1 | 2002 | 2002 |
| ELISÃO DEVIDO A CANCELAMENTO DO RPJ PELO BACEN | EXTINCAO_LIQUIDACAO_TRANSFORMACAO | 1 | 1 | 1988 | 1988 |

Os grupos (`motivo_cancel_grupo`) são só uma arrumação: VOLUNTARIO, OPA_CVM361, INCORPORACAO, DE_OFICIO, EXTINCAO_LIQUIDACAO_TRANSFORMACAO, NORMA_CVM_ANTIGA (03/78, 229/95 e enquadramentos), MIGRACAO_RES60. Mapeá-los para os cenários de saída da seção 3.6 da especificação é decisão do modelo (ver perguntas em aberto).

Cancelamentos por ano desde 2010: 2010: 83, 2011: 48, 2012: 42, 2013: 19, 2014: 31, 2015: 31, 2016: 44, 2017: 31, 2018: 30, 2019: 34, 2020: 25, 2021: 27, 2022: 73, 2023: 33, 2024: 35, 2025: 35, 2026: 29.

`SIT_EMISSOR` no retrato (com início em `dt_ini_sit_emissor`):

| situação do emissor | n | ativas | canceladas | suspensas |
|---|---:|---:|---:|---:|
| (vazio) | 1330 | 0 | 1330 | 0 |
| OPERACIONAL | 1013 | 608 | 402 | 3 |
| PRE_OPERACIONAL | 129 | 10 | 119 | 0 |
| RECUPERACAO_JUDICIAL | 43 | 27 | 13 | 3 |
| FALENCIA | 22 | 2 | 18 | 2 |
| LIQUIDACAO_EXTRAJUDICIAL | 17 | 6 | 11 | 0 |
| RECUPERACAO_EXTRAJUDICIAL | 5 | 4 | 1 | 0 |
| PARALISADA | 5 | 2 | 3 | 0 |
| LIQUIDACAO_JUDICIAL | 3 | 1 | 2 | 0 |

## 6. Conferência com o banco do terminal (`pit_company`, `pit_listing`)

**`pit_company` × `empresa`** (por CD_CVM)

- Empresas: terminal 2567, base 2567, em ambos 2567; só no terminal 0; só na base 0.

| campo | iguais | taxa | primeira divergência |
|---|---:|---:|---|
| cnpj | 2567/2567 | 100.0% |  |
| nome (denom. social) | 2567/2567 | 100.0% |  |
| nome comercial | 2567/2567 | 100.0% |  |
| dt_reg | 2567/2567 | 100.0% |  |
| dt_cancel | 2567/2567 | 100.0% |  |
| motivo do cancelamento | 2567/2567 | 100.0% |  |
| situação | 2567/2567 | 100.0% |  |
| tp_merc | 2567/2567 | 100.0% |  |
| categoria | 2567/2567 | 100.0% |  |
| setor | 2567/2567 | 100.0% |  |

**`pit_listing` × `listagem`** (por empresa, ano de referência e tipo ON/PN/UNIT; anos 2013–2026 do terminal)

- Linhas do terminal: 6136; encontradas na base (mesma empresa, ano e tipo): 6136 (100.0%).
- Ticker (apenas linhas do terminal com ticker, 2018+): igual a algum ticker da base: 4172/4173 (100.0%). Divergência: cd 27634 2026 ON: terminal B1003 × base [].
- Data de início do terminal igual a `Data_Inicio_Listagem` ou `Data_Inicio_Negociacao` da base: 6135/6135 (100.0%).
- Composição de unit (`unit_on`, `unit_pn`) igual: 100/100 (100.0%).
- Sentido inverso (títulos de capital em BOLSA na base, 2013+, presentes no terminal por empresa-ano-tipo): 6205/6205 (100.0%).
- Cobertura por ano do terminal na base: 2013: 242/242, 2014: 346/346, 2015: 345/345, 2016: 334/334, 2017: 338/338, 2018: 465/465, 2019: 480/480, 2020: 504/504, 2021: 532/532, 2022: 528/528, 2023: 522/522, 2024: 519/519, 2025: 501/501, 2026: 480/480.

O `pit_listing` do terminal não tem ticker para 2013–2017: a lacuna é a mesma da base (ticker vazio no FCA). O terminal e a base concordam porque ambos leem o mesmo campo.

## 7. Anomalias (com exemplos)

| tabela | tipo | n | exemplos (chave: detalhe) |
|---|---|---:|---|
| ipe | dt_referencia_posterior_a_entrega | 70499 | 1023: ref 2010-05-19 > entrega 2010-05-03 (Assembleia); 1023: ref 2010-05-31 > entrega 2010-05-06 (Assembleia) |
| listagem | ticker_formato_invalido | 451 | 71279: '2' (Ações Preferenciais, cd=13366); 72102: '022055' (Ações Ordinárias, cd=22055) |
| fre_capital_total | on_mais_pn_diferente_do_total | 265 | 64724/141051: cd=19364 Capital Subscrito 202534938+0!=202524938; 64541/140538: cd=19771 Capital Subscrito 574878909+0!=574808909 |
| ipe | cd_cvm_ausente_do_cadastro | 163 | 3: 6 linhas; 50121: 700 linhas |
| empresa | ipe_mais_de_30d_apos_dt_cancel | 79 | 108: cancel 2010-12-30 ultimo ipe 2011-02-02; 4359: cancel 2020-07-01 ultimo ipe 2023-07-18 |
| fre_evento_acoes | sem_razao_calculavel | 66 | 2762/609: cd=15652 2009-12-31 Grupamento 0->0; 8302/7567: cd=19917 2010-01-01 Bonificação 0->0 |
| empresa | documento_recebido_apos_dt_cancel | 60 | 3182: cancel 2014-05-23 fca 2014-05-09 fre 2014-05-27; 10596: cancel 2014-07-30 fca 2015-06-17 fre 2013-04-08 |
| controle | soma_pct_controladores_diretos_acima_de_100 | 57 | 3745: cd=19143 ref=2010-01-01 on=200.00 total=186.22; 1546: cd=16632 ref=2010-01-01 on=122.72 total=122.72 |
| controle | data_fora_de_faixa:Data_Ultima_Alteracao | 50 | 2108: 2099-12-31; 4010: 2099-12-29 |
| ipe | data_fora_de_faixa:Data_Referencia | 49 | 2019: 2109-08-29; 2019: 2090-09-30 |
| fre_evento_acoes | razao_incoerente_com_tipo:BONUS | 43 | 3805/8252: cd=19089 2009-09-11 Bonificação 1233406438991->290665050; 7181/7180: cd=19623 2009-12-31 Bonificação 1->1 |
| fca_documento | cd_cvm_ausente_do_cadastro | 35 | 3: 4 linhas; 57886: 1 linhas |
| fre_evento_acoes | razao_incoerente_com_tipo:REVERSE_SPLIT | 33 | 6368/6727: cd=16659 2008-03-28 Grupamento 76880937->230642811; 3361/1389: cd=21431 2009-12-30 Grupamento 240600697->481201394 |
| fre_evento_acoes | razao_incoerente_com_tipo:SPLIT | 30 | 7463/7358: cd=19313 2008-02-26 Desdobramento 95061053202->95061053; 5863/6681: cd=21180 2008-08-06 Desdobramento 1639732->1639732 |
| fca_geral | situacao_emissor_vazia | 29 | 7095: cd=4111 ref=2011-01-01; 8714: cd=13366 ref=2011-01-01 |
| fre_documento | cd_cvm_ausente_do_cadastro | 25 | 3: 2 linhas; 57886: 1 linhas |
| fre_dividendos | data_fora_de_faixa:Data_Pagamento | 16 | 8496: 9999-12-31; 3299: 2209-05-12 |
| fre_capital_total | data_fora_de_faixa:Data_Autorizacao_Aprovacao | 6 | 9339/36756: 2994-08-23; 14775/46573: 2994-08-23 |
| empresa | data_fora_de_faixa:DT_CONST | 5 | 5207: 1755-12-09; 9687: 1774-09-30 |
| fca_geral | cnpj_diverge_do_indice | 3 | 359: 60.398.369/0001-26 vs 60.398.369/0004-79; 11617: 33.937.681/0003-30 vs 33.937.681/0001-78 |
| fca_geral | setor_vazio | 3 | 524: cd=9520 ref=2010-01-01; 574: cd=17868 ref=2010-01-01 |
| empresa | cancelada_sem_motivo | 2 | 2186: CASA DICO SA COM E INDUSTRIA; 12408: VICUNHA SA |
| fre_dividendos_exercicio | data_fora_de_faixa:Data_Aprovacao_Retencao | 2 | 74925: 2917-04-28; 83961: 2917-04-28 |
| fre_evento_acoes | aprovacao_posterior_ao_recebimento | 1 | 106853/26615: cd=27030 aprov 2021-08-27 > receb 2021-07-30 |
| fre_evento_acoes | data_fora_de_faixa:Data_Aprovacao | 1 | 8447/7618: 2077-03-08 |

Notas:
- `controle` com somas acima de 100%: mede só controladores diretos (nível 0); os percentuais das linhas com `id_relacionado` são relativos ao acionista-pai, não à companhia (cadeia de controle).
- `fre_evento_acoes`: `razao_consistente=0` marca tipo incompatível com a razão (companhias preencheram antes/depois com erro ou de forma cumulativa; ex.: Banco Inter repete as quantidades originais no evento de 2021). Use a razão só com essa marca e confira com preços.
- IPE `dt_referencia_posterior_a_entrega`: esperado em avisos de assembleia (a data de referência é a da assembleia).

- Cadeia de quantidades de eventos: em 256 de 408 pares de eventos consecutivos da mesma empresa, o “antes” do evento seguinte não bate com o “depois” do anterior (total de ações).

## 8. Verificações automáticas (build)

32 de 32 invariantes passam (tabela `verificacao`): disponivel_em igual ao DT_RECEB do documento de origem (FCA, listagem, controle); disponivel_em ≤ dt_receb nos registros repetidos do FRE; intervalos PIT sem sobreposição e sem documento obsoleto como origem; nenhum ticker de referência anterior a 2018; `conhecido_desde` nunca anterior ao primeiro documento que lista o ticker; IPE com disponivel_em ≤ dt_entrega e sem protocolo duplicado; nenhum recebimento no futuro; um registro por CD_CVM.

## 9. Perguntas em aberto

1. **Tickers 2010–2017.** Sem fonte na CVM para o ticker antes de 2018 (campo vazio no FCA). O ticker→empresa dessa janela, que inclui a amostra reservada, precisa vir de COTAHIST (código de papel e ISIN) ou de outra fonte, usando `listagem` (tipo, classe, segmento, datas de início) para validar.
2. **Defasagem das versões finais.** A regra conservadora joga o conteúdo de FCA/FRE para a data da versão final (mediana e cauda na seção 3). Se o modelo aceitar, para campos estáveis (setor), usar a recepção da primeira versão como limite superior de disponibilidade, é preciso decidir isso fora desta base: a base só garante o limite conservador.
3. **Grupos de `MOTIVO_CANCEL`** para os cenários de saída (3.6): onde ficam NORMA_CVM_ANTIGA (03/78, 229/95) e DE_OFICIO com OPA (361/02)?
4. **Eventos de ações do FRE terminam na referência 2022.** Para 2023+ a fonte é IPE/COTAHIST; esta base não parseia o texto dos fatos relevantes.
5. **Dividendos do FRE** são montantes em R$ por exercício/classe, sem valor por ação e sem data-com/data-ex; servem de conferência, não de série de proventos.

