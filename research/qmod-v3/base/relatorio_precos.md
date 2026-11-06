# Base de precos COTAHIST (B3), 2008 a 2026: relatorio de qualidade

Gerado por `pipeline/cotahist.py relatorio` a partir de `base/precos.sqlite`. Todos os numeros abaixo saem do DB (e, no cruzamento, de `personalbb.sqlite` aberto so para leitura).

## 1. Resumo

- Mercado a vista (TPMERC 010), preco por acao (preco / FATCOT), uma linha por (data, isin, ticker, codbdi). Linhas mantidas: **1.633.051**; sessoes: **4.670** (2008-01-02 a 2026-10-30); ISINs distintos: **2.349**; tickers distintos: **1.678**.
- Chaves duplicadas (data, isin, ticker, codbdi): **0** (tabela `cotacao_duplicada`).
- Periodo reservado (2012-07-01 a 2018-05-31): linhas e controles de qualidade sao reportados; **nenhum retorno ou estatistica de desempenho foi calculado nem e reportado para essas datas**. Em `dismes_mudanca`, `razao_fech` fica NULL quando a data ou a sessao anterior cai na janela.

## 2. Fonte e verificacao do layout

Posicoes do layout informado (TIPREG 01, 245 bytes + CRLF) conferem com os dados. Evidencias:

- Todas as linhas tem 245 bytes, exceto uma (ver anomalias). Campos nos offsets esperados: `CODISI` em 231-242 (ex. `BRLEVEACNOR2`), `FATCOT` em 211-217 (`0000001`), `DATVEN` 9999-12-31, `DISMES` em 243-245; nenhum campo numerico invalido em linhas 010 e nenhuma linha com preco ou volume nulo.
- Conferencia empirica do layout contra a brapi em datas recentes de 2026, sem eventos societarios posteriores: ver secao 10 (fechamento, abertura, maxima, minima e quantidade).
- Header (TIPREG 00) e trailer (99) presentes em todos os 19 arquivos; trailer = total de linhas do arquivo, ou so de registros 01 em 2025 e 2026 (coluna `trailer_base` de `arquivo`).
- Calendario: datas da brapi (>=20 tickers) ausentes de `pregao`: **0**; datas de `pregao` com <20 tickers na brapi: **0**.

| ano | linhas | reg. 01 | spot 010 | mantidas | descartadas | trailer =  | data no header | linhas corrigidas |
|---|---|---|---|---|---|---|---|---|
| 2008 | 284.237 | 284.235 | 93.392 | 90.393 | 2.999 | linhas | 20081230 | 0 |
| 2009 | 265.048 | 265.046 | 89.210 | 85.274 | 3.936 | linhas | 20100416 | 0 |
| 2010 | 287.482 | 287.480 | 92.293 | 85.069 | 7.224 | linhas | 20101230 | 0 |
| 2011 | 298.372 | 298.370 | 96.761 | 85.153 | 11.608 | linhas | 20111229 | 0 |
| 2012 | 330.635 | 330.633 | 97.900 | 80.111 | 17.789 | linhas | 20121228 | 0 |
| 2013 | 378.919 | 378.917 | 104.716 | 79.507 | 25.209 | linhas | 20131230 | 0 |
| 2014 | 392.230 | 392.228 | 106.589 | 78.182 | 28.407 | linhas | 20141231 | 0 |
| 2015 | 414.179 | 414.177 | 106.028 | 73.518 | 32.510 | linhas | 20151230 | 0 |
| 2016 | 466.736 | 466.734 | 109.435 | 73.817 | 35.618 | linhas | 20161229 | 0 |
| 2017 | 489.117 | 489.115 | 113.926 | 77.973 | 35.953 | linhas | 20171229 | 0 |
| 2018 | 580.157 | 580.155 | 125.626 | 79.495 | 46.131 | linhas | 20181228 | 0 |
| 2019 | 779.231 | 779.229 | 136.611 | 84.334 | 52.277 | linhas | 20191230 | 0 |
| 2020 | 1.251.648 | 1.251.646 | 187.306 | 92.148 | 95.158 | linhas | 20201230 | 0 |
| 2021 | 1.831.864 | 1.831.862 | 277.399 | 103.138 | 174.261 | linhas | 20211230 | 0 |
| 2022 | 2.117.442 | 2.117.440 | 308.865 | 102.048 | 206.817 | linhas | 20221229 | 0 |
| 2023 | 2.257.426 | 2.257.424 | 307.936 | 96.486 | 211.450 | linhas | 20231228 | 0 |
| 2024 | 2.635.563 | 2.635.561 | 322.397 | 96.429 | 225.968 | linhas | 20241231 | 0 |
| 2025 | 3.174.700 | 3.174.698 | 335.874 | 93.875 | 241.999 | reg01 | 20251230 | 0 |
| 2026 | 3.366.152 | 3.366.150 | 296.697 | 76.101 | 220.596 | reg01 | 20261030 | 1 |

A data do header nao e o ultimo pregao em 2009 (`20100416`): e a data de geracao do arquivo. Todas as datas dos registros caem no ano do arquivo (nenhuma anomalia `data_fora_do_ano`).

## 3. Cobertura por ano

| ano | sessoes | linhas | ISINs | tickers | linhas CODBDI 02 | ISINs CODBDI 02 |
|---|---|---|---|---|---|---|
| 2008 | 249 | 90.393 | 692 | 688 | 87.527 | 594 |
| 2009 | 246 | 85.274 | 694 | 684 | 81.741 | 571 |
| 2010 | 247 | 85.069 | 680 | 675 | 81.605 | 558 |
| 2011 | 249 | 85.153 | 658 | 651 | 82.092 | 545 |
| 2012 | 246 | 80.111 | 596 | 593 | 77.560 | 516 |
| 2013 | 248 | 79.507 | 569 | 569 | 75.810 | 482 |
| 2014 | 248 | 78.182 | 549 | 548 | 73.502 | 465 |
| 2015 | 246 | 73.518 | 538 | 532 | 68.471 | 468 |
| 2016 | 249 | 73.817 | 558 | 554 | 67.758 | 456 |
| 2017 | 246 | 77.973 | 541 | 536 | 72.093 | 453 |
| 2018 | 245 | 79.495 | 536 | 531 | 73.283 | 444 |
| 2019 | 248 | 84.334 | 549 | 545 | 75.466 | 444 |
| 2020 | 249 | 92.148 | 536 | 533 | 81.552 | 443 |
| 2021 | 247 | 103.138 | 588 | 580 | 93.734 | 498 |
| 2022 | 250 | 102.048 | 568 | 562 | 93.879 | 483 |
| 2023 | 248 | 96.486 | 562 | 550 | 87.471 | 453 |
| 2024 | 251 | 96.429 | 573 | 560 | 85.725 | 442 |
| 2025 | 250 | 93.875 | 578 | 563 | 83.656 | 430 |
| 2026 | 208 | 76.101 | 534 | 526 | 67.292 | 413 |

Sessoes = datas com algum registro do mercado a vista. 2026 vai ate 2026-10-30. Nao ha dias de fim de semana. Nenhuma linha tem `totneg` = 0: o COTAHIST so lista papeis negociados, entao 'sessao com negocio' equivale a 'tem linha'.

## 4. Frequencias observadas (TPMERC 010) e o que foi descartado

Outros mercados (vista fracionario 020, termo 030, opcoes 070/080, leilao 017 etc.) nao entram: o filtro e TPMERC = 010.

**CODBDI** (todos os anos, mercado 010):

| CODBDI | descricao (B3, nome aproximado) | linhas | mantidas | descartadas |
|---|---|---|---|---|
| 02 | lote padrao | 1.810.141 | 1.510.217 | 299.924 |
| 05 | sancionadas | 2.472 | 1.708 | 764 |
| 06 | concordataria | 1.461 | 1.461 | 0 |
| 07 | recup. extrajudicial | 4.835 | 4.835 | 0 |
| 08 | recup. judicial | 67.640 | 67.640 | 0 |
| 10 | direitos e recibos | 18.000 | 18.000 | 0 |
| 12 | FII | 632.540 | 0 | 632.540 |
| 13 | FIAGRO/cert. invest. | 26.192 | 0 | 26.192 |
| 14 | ETF/fundos/CEPAC | 232.255 | 0 | 232.255 |
| 22 | bonus de subscricao | 16.545 | 16.545 | 0 |
| 30 | (2008-2012; BBDC7x, VALE7x...) | 199 | 199 | 0 |
| 34 | BDR DRN | 393.842 | 0 | 393.842 |
| 35 | BDR/units/direitos | 9.111 | 9.111 | 0 |
| 36 | BDR DRE | 90.287 | 0 | 90.287 |
| 58 | outros | 3.441 | 3.335 | 106 |

**ESPECI**, token de classe (colunas 40-43; sinalizador em 44-47 e segmento em 48-49 no `especi` bruto):

| classe | linhas | mantidas | descartadas |
|---|---|---|---|
| ON | 1.051.280 | 1.051.280 | 0 |
| CI | 884.094 | 0 | 884.094 |
| DRN | 682.943 | 0 | 682.943 |
| PN | 381.962 | 381.962 | 0 |
| DRE | 98.416 | 0 | 98.416 |
| PNA | 53.880 | 53.880 | 0 |
| UNT | 49.303 | 49.303 | 0 |
| PNB | 36.485 | 36.485 | 0 |
| DR3 | 21.474 | 21.474 | 0 |
| BNS | 16.545 | 16.545 | 0 |
| DIR | 13.820 | 12.132 | 1.688 |
| FIDC | 4.474 | 0 | 4.474 |
| DR1 | 4.078 | 4.078 | 0 |
| TPR | 3.496 | 342 | 3.154 |
| DR2 | 1.939 | 1.939 | 0 |
| PNC | 1.230 | 1.230 | 0 |
| PNF | 1.013 | 1.013 | 0 |
| PNE | 491 | 491 | 0 |
| CIA | 489 | 0 | 489 |
| PND | 397 | 397 | 0 |
| IBO/ | 265 | 0 | 265 |
| REC | 188 | 173 | 15 |
| IBO | 186 | 0 | 186 |
| FID | 93 | 0 | 93 |
| CPA | 87 | 0 | 87 |
| PNG | 70 | 70 | 0 |
| PN R | 42 | 42 | 0 |
| PPH | 28 | 28 | 0 |
| PPF | 27 | 27 | 0 |
| PPB | 24 | 24 | 0 |
| PPD | 24 | 24 | 0 |
| PPJ | 19 | 19 | 0 |
| PAD | 16 | 16 | 0 |
| PAF | 13 | 13 | 0 |
| PPL | 12 | 12 | 0 |
| PAB | 11 | 11 | 0 |
| PAH | 11 | 11 | 0 |
| PN ( | 11 | 11 | 0 |
| PAJ | 7 | 7 | 0 |
| PAL | 7 | 7 | 0 |

(+ 6 classes raras, todas mantidas; lista completa em `freq_codbdi_especi`.)

Sinalizadores (tokens em 44-47, todas as linhas 010; `*` = marca de asterisco na classe): `(vazio)` 2.818.239, `ER` 233.197, `ED` 107.482, `EJ` 42.880, `*` 24.406, `ORD` 16.537, `ES` 9.621, `EDJ` 8.183, `PRE` 7.327, `REC` 5.122, `EB` 4.823, `ERA` 4.284, `EA` 3.535, `C` 2.737.

Segmentos (48-49): `(vazio)` 2.152.870, `NM` 694.231, `N1` 227.974, `N2` 165.080, `MB` 60.802, `MA` 7.797, `MP` 146, `56` 44, `TR` 14, `CM` 2.

**Descartes** (aplicados nesta ordem de prioridade; cada linha cai no primeiro motivo):

| motivo | linhas descartadas |
|---|---|
| FII (CODBDI 12) | 632.540 |
| BDR nao patrocinado DRN (CODBDI 34) | 393.842 |
| BDR DRN (qualquer CODBDI) | 289.101 |
| ETF, FIDC e outros fundos, CEPAC (CODBDI 14) | 232.255 |
| BDR ETF DRE (CODBDI 36) | 90.287 |
| FIAGRO / cert. invest. (CODBDI 13) | 26.192 |
| BDR DRE (qualquer CODBDI) | 8.129 |
| cota de fundo, ISIN tipo CTF (ETF/FII/FIDC/FIP em CODBDI 02/05/58...) | 3.065 |
| ETF de indice, ISIN tipo IND | 456 |
| CEPAC, ESPECI CPA* | 43 |
| **total** | **1.675.910** |

Descarte por ano (linhas): 2008: 2.999, 2009: 3.936, 2010: 7.224, 2011: 11.608, 2012: 17.789, 2013: 25.209, 2014: 28.407, 2015: 32.510, 2016: 35.618, 2017: 35.953, 2018: 46.131, 2019: 52.277, 2020: 95.158, 2021: 174.261, 2022: 206.817, 2023: 211.450, 2024: 225.968, 2025: 241.999, 2026: 220.596.

**Mantido de proposito:** todo CODBDI fora da lista de descarte, inclusive os de situacao especial (05-09), direitos/recibos (10), bonus (22), BDR patrocinados DR1/DR2/DR3 (21 mil linhas de CODBDI 02 e 35 de companhias como STOC31, INBR32, GPIV33) e unit `PPLA11` (CODBDI 35). **CODBDI 58 'outros' tambem foi mantido: GOLL4 passa a negociar la (338 sessoes de 2024-01-30 a 2025-06-06), alternando com CODBDI 02; ha linhas de AZUL em 58 tambem.**

O descarte por ISIN tipo `CTF`/`IND` (posicoes 7-9 do ISIN) pega ETFs e fundos que aparecem em CODBDI 02, 05 e 58 com ESPECI `CI`, `IBO`... sem depender do CODBDI.

## 5. Controles de sanidade

| controle | linhas | das quais CODBDI 02 | % do total | anos com mais casos |
|---|---|---|---|---|
| fechamento < minima | 4 | 4 | 0,000% | 2020:4 |
| fechamento > maxima | 1 | 1 | 0,000% | 2011:1 |
| abertura fora de [minima, maxima] | 1 | 1 | 0,000% | 2011:1 |
| minima > maxima | 0 | 0 | 0,000% |  |
| medio > maxima | 195 | 173 | 0,012% | 2023:44, 2022:35, 2026:34 |
| medio < minima - 1 centavo/FATCOT | 345 | 295 | 0,021% | 2026:87, 2022:58, 2025:54 |
| preco <= 0 (qualquer campo) | 1 | 1 | 0,000% | 2021:1 |
| medio <= 0 | 2 | 0 | 0,000% | 2026:2 |
| voltot/quatot fora de [medio, medio+1 centavo/FATCOT] | 33.177 | 32.703 | 2,032% | 2008:7.433, 2009:6.835, 2010:5.606 |
| totneg = 0, quatot = 0 ou voltot = 0 | 0 | 0 | 0,000% |  |
| campo numerico nulo | 0 | 0 | 0,000% |  |

Notas: PREMED vem **truncado** no centavo por lote de FATCOT (voltot/quatot >= medio em quase todas as linhas), por isso a tolerancia assimetrica [medio, medio + 0,01/FATCOT]. Violacoes da relacao voltot ~ quatot x medio por FATCOT: 1: 32.613 de 1.615.456, 1000: 439 de 17.454, 10000: 0 de 14, 1000000: 125 de 127. Por ano: 2008: 7.433, 2009: 6.835, 2010: 5.606, 2011: 4.300, 2012: 2.336, 2013: 1.593, 2014: 1.776, 2015: 1.503, 2016: 759, 2017: 911, 2026: 125 (anos omitidos = zero). Em 2008-2017 a causa nao foi investigada; em 2026 os casos sao direitos da AZUL com FATCOT=1.000.000, onde o centavo por lote nao tem resolucao. `voltot`, `quatot` e `totneg` sao todos positivos em todas as linhas. FATCOT ja esta aplicado em todos os precos por acao.

Exemplos (preco, nao retorno):

- fechamento fora de [minima, maxima]: 2020-06-08 EALT3 (cod 02) min 18,43 max 25,10 med 21,73 fech 18,40 qtd 45.700 vol 993.481; 2020-06-08 SULA3 (cod 02) min 21,05 max 23,99 med 21,96 fech 20,76 qtd 14.700 vol 322.823; 2020-06-08 RPAD6 (cod 02) min 5,96 max 5,96 med 5,86 fech 5,81 qtd 300 vol 1.758; 2020-06-08 TRPL3 (cod 02) min 24,94 max 25,59 med 25,33 fech 24,90 qtd 9.500 vol 240.684; 2011-02-16 GOLL4 (cod 02) min 23,38 max 23,38 med 23,25 fech 23,46 qtd 908.400 vol 21.129.704
- preco zero com negocio: 2021-05-18 BGIP4 (cod 02) min 0,00 max 0,00 med 22,24 fech 0,00 qtd 100 vol 2.224
- medio acima da maxima (CODBDI 02): 2026-01-09 AUAU3 (cod 02) min 3,77 max 3,89 med 229,02 fech 3,80 qtd 3.180.300 vol 728.379.026; 2023-01-20 ALSO3 (cod 02) min 17,22 max 17,74 med 20,87 fech 17,40 qtd 6.968.900 vol 145.469.899; 2026-01-16 AUAU3 (cod 02) min 3,16 max 3,41 med 3,87 fech 3,17 qtd 15.665.200 vol 60.716.741; 2021-11-19 XPBR31 (cod 02) min 160,01 max 169,66 med 181,56 fech 167,55 qtd 843.363 vol 153.122.531; 2026-01-16 RENT4 (cod 02) min 38,97 max 41,17 med 43,95 fech 39,12 qtd 973.000 vol 42.766.974

## 6. FATCOT e DISMES

Valores de FATCOT: 1: 1.615.456 linhas, 1000: 17.454 linhas, 10000: 14 linhas, 1000000: 127 linhas.

Mudancas de FATCOT por ISIN (`fatcot_mudanca`, 40 no total): 2008: 22, 2009: 8, 2010: 2, 2011: 2, 2015: 2, 2016: 3, 2017: 1. Dessas, 39 sao 1000 -> 1 (fim da cotacao por lote de mil) e as demais: VSPT3 2016-11-21 1->1000000.

`dismes_mudanca`: **16.586** eventos em 905 ISINs. DISMES sobe de 1 em 1 em 98% dos casos, diminuiu 0 vezes, e muda por qualquer evento de distribuicao (nao so desdobramentos). Por ano (eventos / com razao_fech): 2008: 908/908, 2009: 898/898, 2010: 958/958, 2011: 955/955, 2012: 819/470, 2013: 835/0, 2014: 839/0, 2015: 820/0, 2016: 741/0, 2017: 727/0, 2018: 821/400, 2019: 844/837, 2020: 698/694, 2021: 990/988, 2022: 953/952, 2023: 920/920, 2024: 1003/1002, 2025: 1132/1131, 2026: 725/725. Anos sem razao (2012-07 a 2018-05) sao a janela reservada.
Fora da janela, razao fechamento/fechamento anterior (por acao) nos eventos DISMES: <0,6: 254; 0,6-0,9: 735; 0,9-1,1: 10.477; 1,1-1,5: 209; >1,5: 163. Ou seja, ~89% dos eventos DISMES vem sem salto de preco (|razao-1| <= 10%) e so uma minoria acompanha desdobramento, grupamento ou bonificacao: DISMES sozinho nao identifica ex-eventos.

## 7. Lacunas longas (suspensoes) por ISIN

Gap = sessoes consecutivas do calendario em que o ISIN nao tem linha, entre duas linhas dele (exclui antes da estreia e depois da ultima).

| sessoes sem linha | gaps | ISINs |
|---|---|---|
| 5-19 | 19.955 | 610 |
| 20-59 | 4.247 | 380 |
| 60-251 | 1.280 | 262 |
| >=252 | 221 | 118 |

Maiores gaps em ISINs com >=250 sessoes: CTAX3 (CONTAX) 1802 sessoes, 2018-03-02 a 2025-06-05; TEND3 (TENDA) 1790 sessoes, 2010-02-08 a 2017-05-04; SJOS4 (TECEL S JOSE) 1573 sessoes, 2010-09-22 a 2017-01-31; BALM3 (BAUMER) 1470 sessoes, 2011-08-01 a 2017-07-11; NATU3 (NATURA) 1375 sessoes, 2019-12-17 a 2025-07-02; PCAR3 (P.ACUCAR-CBD) 1316 sessoes, 2010-03-08 a 2015-06-30; SCLO4 (SCHLOSSER) 1219 sessoes, 2012-03-06 a 2017-02-08; SNSY3 (SANSUY) 1109 sessoes, 2016-02-26 a 2020-08-19; BDLL3 (BARDELLA) 789 sessoes, 2014-02-11 a 2017-04-24; EUCA3 (EUCATEX) 754 sessoes, 2012-03-20 a 2015-04-09; CPLE5 (COPEL) 731 sessoes, 2015-05-14 a 2018-04-30; AZEV4 (AZEVEDO) 708 sessoes, 2008-06-18 a 2011-05-02.

ISINs cuja ultima linha cai em cada ano (saidas de bolsa e trocas de ISIN; o COTAHIST preserva os mortos, o que e bom para vies de sobrevivencia): 2008: 129, 2009: 151, 2010: 133, 2011: 136, 2012: 102, 2013: 86, 2014: 78, 2015: 77, 2016: 105, 2017: 81, 2018: 75, 2019: 95, 2020: 71, 2021: 80, 2022: 83, 2023: 86, 2024: 118, 2025: 129, 2026: 180. Ainda ativos em 2026-10-30: 354.

## 8. Ticker x ISIN

- ISINs com mais de um ticker: **17**; tickers com mais de um ISIN: **273** (a maioria sao direitos/recibos CODBDI 10, que reusam o ticker, ex. `ABCB10` com 20 ISINs).
- Fora de CODBDI 10, tickers com mais de um ISIN: **56**.
- Exemplos de mudanca de ticker no mesmo ISIN: BRAURABDR001: AURA32 2020-07-06..2020-11-09 | AURA33 2020-11-10..2026-10-30; BRBIOMACNOR2: BIOM3 2008-01-04..2026-10-30 | BIOM3M 2014-01-06..2014-01-31; BRCEEDACNOR9: CEED3 2010-09-06..2026-10-30 | CEED3B 2008-01-18..2010-09-01; BRCEEDACNPR6: CEED4 2010-09-08..2024-09-27 | CEED4B 2008-03-04..2010-08-24; BRCZLTBDR009: CZLT11 2008-01-02..2013-08-30 | CZLT33 2013-09-02..2018-07-10; BRDAGBBDR008: DAGB11 2010-04-20..2013-08-30 | DAGB33 2013-09-02..2018-10-15; BREEELACNOR8: EEEL3 2010-09-06..2022-05-24 | EEEL3B 2008-01-02..2010-09-03; BREEELACNPR5: EEEL4 2010-09-06..2022-05-27 | EEEL4B 2008-01-02..2010-09-03.
- Pares (data, isin) com mais de uma linha (dois tickers ou dois CODBDI no mesmo dia): **0**. Por isso a 'linha principal' usada em `dismes_mudanca` e `liquidez_mensal` (CODBDI 02 primeiro, depois maior voltot) so desempata se isso aparecer em dados novos.
- Trocas de ticker no mesmo ISIN sao em geral sequenciais (ex. sufixo `B` ate set/2010 em CEED3B/EEEL3B; BDR 11 -> 33 em 2013); `BIOM3M` e uma serie curta de jan/2014 sob o ISIN de BIOM3.
- ISINs com mais de um CODBDI ao longo da vida: **138** (migracoes 02 -> 05/07/08/58).

## 9. Liquidez mensal

`liquidez_mensal`: 136.126 linhas, 226 datas de fim de mes. `sessoes_neg_252` = sessoes com negocio em CODBDI 02 nas ultimas 252 do calendario (janela truncada no inicio: ver `sessoes_janela`, so 252 a partir de 2008-12); `vol_medio_63` = soma de voltot (todos os CODBDI mantidos do ISIN) / 63 sessoes, com zeros nos dias sem linha (nos primeiros 62 pregoes de 2008 o divisor e o numero de sessoes disponiveis). Colunas extras: `sessoes_neg_252_todos` e `vol_medio_63_c02` (todos os CODBDI vs. so 02), `sessoes_desde_ult` (defasagem da ultima linha do ISIN), `ult_neg_data`.

| fim de | ISINs com linha | >=200/252 em CODBDI 02 | >=200/252 em qualquer CODBDI | passam so fora do CODBDI 02 (linha nos ultimos 5 pregoes) |
|---|---|---|---|---|
| 2008-12-30 | 692 | 0 | 0 | 0 |
| 2009-12-30 | 712 | 262 | 268 | 6 |
| 2010-12-30 | 698 | 269 | 277 | 8 |
| 2011-12-29 | 676 | 266 | 271 | 5 |
| 2012-12-28 | 622 | 255 | 261 | 6 |
| 2013-12-30 | 595 | 253 | 263 | 10 |
| 2014-12-30 | 578 | 248 | 262 | 13 |
| 2015-12-30 | 565 | 232 | 244 | 12 |
| 2016-12-29 | 580 | 222 | 239 | 17 |
| 2017-12-28 | 565 | 239 | 255 | 16 |
| 2018-12-28 | 551 | 259 | 276 | 17 |
| 2019-12-30 | 565 | 256 | 285 | 26 |
| 2020-12-30 | 552 | 283 | 322 | 39 |
| 2021-12-30 | 603 | 315 | 345 | 29 |
| 2022-12-29 | 579 | 331 | 363 | 30 |
| 2023-12-28 | 581 | 324 | 350 | 26 |
| 2024-12-30 | 582 | 307 | 340 | 32 |
| 2025-12-30 | 584 | 300 | 326 | 25 |
| 2026-10-30 | 566 | 290 | 322 | 26 |

A contagem so em CODBDI 02 exclui papeis ativos que migraram de CODBDI (recuperacao judicial, 58): a ultima coluna mostra quantos ISINs passariam na regra se o CODBDI fosse ignorado (ex.: `GOLL4` negocia em CODBDI 58 em 338 sessoes entre 2024-01-30 e 2025-06-06, alternando com 02; ultima negociacao em 2025-06-11). As contagens incluem units, DR1/DR2/DR3, direitos e bonus; filtrar por `classe` e tipo do ISIN no estagio de universo. 2008-12 tem 249 sessoes e nao chega a 252, por isso zero.

## 10. Cruzamento com brapi (fechamento)

147 tickers na brapi; 6 sem linha correspondente no COTAHIST mantido (ETFs e afins: BOVA11, EWZ, IFIX, SMAL11, SMLL11, ^BVSP). Comparacao por (ticker, data), linha CODBDI 02 de maior volume. 'Exato' = |dif| <= R$ 0,005; 'tol.' = |cotahist/brapi - 1| <= 0,5%. **Datas limpas** = depois da ultima quebra persistente da razao cotahist/brapi do ticker (quebra = mudanca de nivel >0.4% sustentada, mediana de 5 datas antes vs. depois), ou seja, sem evento societario ajustado pela brapi depois delas. Como a data limpa e definida pela razao, a taxa de coincidencia nelas mede so ruido pontual; a checagem independente do layout e a linha de 2026 (datas recentes) abaixo.

| ano | datas em comum | exato (todas) | tol. (todas) | datas limpas | exato (limpas) | tol. (limpas) |
|---|---|---|---|---|---|---|
| 2008 | 14.291 | 13,9% | 13,9% | 1.817 | 100,00% | 100,00% |
| 2009 | 14.686 | 15,7% | 15,7% | 2.065 | 100,00% | 100,00% |
| 2010 | 15.931 | 23,7% | 23,7% | 3.600 | 100,00% | 100,00% |
| 2011 | 16.491 | 24,8% | 24,8% | 4.088 | 100,00% | 100,00% |
| 2012 (parcial) | 17.103 | 25,2% | 25,2% | 4.175 | 100,00% | 100,00% |
| 2013 (janela) | 17.563 | 26,0% | 26,0% | 4.410 | 100,00% | 100,00% |
| 2014 (janela) | 18.501 | 30,0% | 30,0% | 5.350 | 100,00% | 100,00% |
| 2015 (janela) | 18.485 | 32,9% | 32,9% | 5.958 | 100,00% | 100,00% |
| 2016 (janela) | 19.176 | 33,7% | 33,7% | 6.292 | 100,00% | 100,00% |
| 2017 (janela) | 20.421 | 36,8% | 36,8% | 7.359 | 100,00% | 100,00% |
| 2018 (parcial) | 21.704 | 37,0% | 37,0% | 7.845 | 100,00% | 100,00% |
| 2019 | 22.889 | 42,3% | 42,3% | 9.434 | 100,00% | 100,00% |
| 2020 | 24.596 | 49,5% | 49,5% | 11.931 | 100,00% | 100,00% |
| 2021 | 28.675 | 62,1% | 62,1% | 17.564 | 100,00% | 100,00% |
| 2022 | 30.309 | 69,6% | 69,6% | 20.849 | 100,00% | 100,00% |
| 2023 | 30.462 | 71,9% | 71,9% | 21.655 | 100,00% | 100,00% |
| 2024 | 31.495 | 75,7% | 75,7% | 23.592 | 100,00% | 100,00% |
| 2025 | 32.656 | 80,6% | 80,6% | 26.086 | 100,00% | 100,00% |
| 2026 | 28.859 | 99,1% | 99,1% | 28.208 | 99,99% | 99,99% |

Total: 424.293 datas em comum; nas limpas (212.278), exato 100,00% e tol. 100,00%; abertura 100,00%, maxima 100,00%, minima 100,00% (exato), quantidade 100,00% (dentro de 0,1%). **Datas recentes (2026-08-01 em diante, sem eventos posteriores):** 8.630 datas, exato 99,98%, tol. 99,98%.

Ultimo segmento (datas limpas): 139 de 141 tickers com razao mediana dentro de 0,5% de 1. Os demais: RANI3 1.031; RIAA3 1.012.

**Quebras de razao (datas de eventos de preco), fora da janela reservada:** 131. Fator = razao antes / depois (2 = desdobramento 1:2, 0,25 = grupamento 4:1; 1,1 = bonificacao de 10%, preco cai ~9%). Ex.: BMEB3 2008-01-23 x0.05; USIM5 2008-04-30 x1.5; HYPE3 2010-01-04 x2; POMO3 2010-09-13 x2; MULT3 2018-07-23 x3; UGPA3 2019-04-18 x2; BBDC3 2020-04-14 x1.1; CPLE3 2021-03-12 x10; BPAC3 2021-07-01 x4; BBDC3 2022-04-19 x1.1; GGBR4 2024-04-18 x1.2; VIVT3 2025-04-15 x2; KLBN11 2025-12-18 x1.01; ITUB3 2025-12-26 x1.03.
Quebras dentro da janela reservada (so contagem por ano, sem datas): 2012: 2, 2013: 7, 2014: 11, 2015: 11, 2016: 10, 2017: 8, 2018: 3.

Discrepancias pontuais nas datas limpas: `RIAA3` e `RANI3` em 2026-10-30 (a brapi gravou o candle as 16:04 UTC, provavelmente antes do fechamento final). A brapi ajusta precos passados por desdobramento/grupamento/bonificacao; o COTAHIST nao (ex.: `ORVR3` em ago/2026 aparece 4x mais caro no COTAHIST que na brapi, que ja embute um desdobramento posterior).

## 11. Anomalias e decisoes de parse

- **2026 linha_utf8_recuperada** (1): linha 2065649: b'012026102252FR0T5L      017FROTA OCE\xc3\x82NIPNA*         R$  000'
- A linha de 2026-10-22 `FR0T5L` (TPMERC 017, leilao) tem 246 bytes porque o nome resumido traz `Â` em UTF-8 (2 bytes) num arquivo latin-1; foi recuperada decodificando a linha como UTF-8. Nao e spot, nao afeta `cotacao`. Linhas de tamanho invalido seriam rejeitadas e contadas.
- `voltot` implausivel em CODBDI 02 (medio muito acima da maxima), valor presente no arquivo, nao e erro de parse: 2026-01-09 AUAU3 medio 229,02, qtd 3.180.300, vol R$ 728.379.026. O `vol_medio_63` herda esses valores (R$ 728 mi num dia de papel de R$ 3,80 pesa 11,6 mi na media de 63 dias); no estagio de universo vale conferir tambem quatot x fechamento.
- `fechamento` fora de [minima, maxima]: 2011-02-16 (1), 2020-06-08 (4). Em 2020-06-08 sao tickers diferentes no mesmo dia (EALT3, RPAD6, SULA3, TRPL3).
- `medio` fora de [minima, maxima] espalhado (datas com mais casos: 2026-01-16 (6), 2025-10-07 (4), 2021-06-16 (3), 2021-10-28 (3), 2022-04-14 (3), 2022-06-24 (3)); 2026-01-16 (e 2023-01-20, 2022-01-21) sao 3as sextas de janeiro, vencimento de opcoes; a causa nas demais datas nao foi investigada.
- Precos por acao de direitos com FATCOT=1.000.000 (`AZUL14`, `AZUL53`) chegam a 1e-7 R$; os campos sao REAL, sem arredondamento. `fech_cent` guarda o inteiro original por lote. `BGIP4` 2021-05-18: abertura, maxima, minima e fechamento zerados com 100 papeis a R$ 22,24 de medio.
- CODBDI novos: 13 a partir de 2021, 34 a partir de 2022, 35 a partir de 2022, 36 a partir de 2022. Antes disso BDRs ficavam em CODBDI 02 (classes DRN/DR3...) e FIIs/fundos em 12/14 ou ate em 02/05/58 com ESPECI `CI`; por isso o descarte combina CODBDI, classe e tipo do ISIN (CTF/IND).
- CODBDI 30 (2008-2012: `BBDC7x`, `VALE7x`, `PETR7x`; ISIN tipo PPP/PPA; 199 linhas): natureza nao identificada, mantido; filtrar por `classe` (PPx/PAx) se nao quiser.

## 12. Decisoes e perguntas em aberto

1. **`razao_fech` NULL na janela reservada** (e na primeira sessao depois dela). `prev_close`/abertura/fechamento ficam na tabela porque sao precos, nao retornos. Se o estagio de eventos precisar do salto dentro da janela so para limpeza, abrir isso e decisao do dono do pre-registro.
2. **Descartes por regra explicita** (secao 4); tudo o mais e mantido. BDR DR1/DR2/DR3 ficam (emissores como Stone, Inter, GP); DRN/DRE saem.
3. **`vol_medio_63` soma todos os CODBDI do ISIN**; a versao so CODBDI 02 esta em `vol_medio_63_c02`.
4. **Em aberto para o universo:** usar `sessoes_neg_252` (so 02, como na regra) deixa de fora papeis em recuperacao judicial que negociam em 05-08 ou 58; escolher entre `sessoes_neg_252_todos` e a regra literal.
5. **Em aberto para eventos:** (a) DISMES muda em ~16,6 mil casos e ~89% deles sem salto de preco; (b) FATCOT so explica 40 casos; (c) as datas de quebra da secao 10 (brapi) cobrem so ~140 tickers atuais, entao desdobramentos de papeis extintos so aparecem como salto de preco nos dados do COTAHIST; (d) tickers com sufixo `B`/`M` sob o mesmo ISIN indicam series paralelas ou mudanca de forma de negociacao.

