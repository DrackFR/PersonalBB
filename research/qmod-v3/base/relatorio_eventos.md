# Camada de eventos societários (QMOD v3): relatório

Gerado por `python3 -I pipeline/eventos.py` (idempotente) em 2026-11-03T17:28:18. Base: `base/eventos.sqlite`. Seções 3.1–3.6 e 14.4 da especificação. Amostra reservada (jul/2012–mai/2018): razões de preço calculadas só nas datas candidatas (mudanças de DISMES e datas documentadas), para reconciliação; aqui só aparecem contagens e taxas, sem datas; `evento.razao_preco` fica NULL nessas linhas. Nenhum retorno foi calculado.

## 1. Tabelas e uso no simulador

| tabela | linhas | conteúdo |
|---|---:|---|
| `papel` | 985 | ISIN de ação ON/PN/PNx/UNT -> empresa, classe, tickers, datas, vínculo e confiança |
| `evento` | 17.387 | um evento por ISIN: kind, ex, pay, value_per_share (base da data-ex), factor, ratio, to_isin, status, c1..c5, fontes, nota |
| `saida` | 276 | uma linha por empresa que parou de negociar ou teve o registro cancelado |
| `cobertura` | 606 | meses-posição do universo líquido aproximado por situação de eventos (jun/2018–out/2026) |
| `validacao_agregado` | 72 | erro da estimativa agregada contra a brapi, por ano |
| `teste_brapi` | 12 | confirmação da base do valor por ação da brapi |
| `diagnostico` | 90 | contadores |

Mapeamento para `qmodv3/sim.py`: usar linhas com `usar_no_sim=1`; `amount` = `value_per_share` (div/jcp; JCP bruto, o simulador desconta 15%), `factor` (split, ações novas por antiga), `ratio`+`to_ticker` (inkind, convert, merger_shares), `status`. `split_unknown` bloqueia compras. O simulador indexa por ticker: `ticker` é o do ISIN na data-ex e trocas de código no mesmo ISIN entram como `convert` com relação 1. `saida` -> `Market.delist[ticker] = (sessao_cancel, categoria, valor_documentado)`. Linhas com `usar_no_sim=0` são documentação (sem data, sem valor ou sem relação). `pipeline/eventos_sim.py` (`carrega_para_sim`) já devolve `events` e `delist` nesse formato (datas como `date`); carregado num `Sim` de teste, todos os eventos de jun/2018–out/2026 caem em pregões.

| kind | status | usar=1 | usar=0 |
|---|---|---:|---:|
| convert | comprovado | 9 | 0 |
| convert | estimado | 75 | 0 |
| convert | nao_reconciliado | 5 | 0 |
| div | comprovado | 4.434 | 0 |
| div | estimado | 2.482 | 1.039 |
| inkind | comprovado | 12 | 0 |
| inkind | estimado | 1 | 1 |
| jcp | comprovado | 5.030 | 0 |
| jcp | estimado | 1.599 | 635 |
| merger_shares | comprovado | 39 | 1 |
| merger_shares | estimado | 0 | 1 |
| rights | estimado | 0 | 905 |
| split | comprovado | 591 | 3 |
| split | estimado | 53 | 1 |
| split_unknown | nao_reconciliado | 350 | 121 |

## 2. Semântica do cache brapi e conversão para a base da data-ex

- `dividends[].ex_date` e `share_events[].date` são o `lastDatePrior` da brapi: a **última data-com**. A data-ex é o pregão seguinte, onde aparece a mudança de DISMES (confirmado: 97.9% dos proventos casam com a mudança no pregão seguinte ou no primeiro com negócio depois dele).
- `rate` = `rate_declared` / `share_factor`, reexpresso pelo terminal (fatores de DESDOBRAMENTO/GRUPAMENTO/BONIFICACAO com data-com >= a do provento). Só DESDOBRAMENTO, GRUPAMENTO e BONIFICACAO são eventos de quantidade; INCORPORACAO, RESG TOTAL RV, REST CAP ACOES e CIS RED CAP não (fatores que não são contagem de ações).
- **Achado:** `rate_declared` não está na base da data-ex. A própria brapi já entrega o valor reexpresso pelo fator de ajuste dela (A), e o terminal divide de novo: `rate` ~ declarado / A². Regra adotada: **valor na data-ex = `rate_declared` x A**, com A = fechamento cru do COTAHIST / fechamento ajustado da brapi no mesmo pregão (data-com). Sem A (sem negócio ou sem barra): `rate_declared` x `share_factor` (149 proventos). A difere de `share_factor` em mais de 5% em 655 proventos (listas de eventos da brapi incompletas ou com pares grupamento+desdobramento; o A vem dos preços e é o que vale).
- Exemplo (fora da janela): ITUB4, dividendo mensal com data-com 30/11/2018: `rate` 0,011685, `rate_declared` 0,013239, `share_factor` 1,133; A = 1,133 -> 0,0150 por ação, o valor mensal declarado (`rate` x 1,133² dá o mesmo).

Confirmação empírica, só fora da janela (log da razão hipótese/referência; `frac` = dentro de ±10%/±25%):

| teste | grupo | hipótese | n | mediana log | mediana abs | ±10% | ±25% |
|---|---|---|---:|---:|---:|---:|---:|
| caixa | A!=1 | rate | 476 | -0.365 | 0.744 | 9% | 26% |
| caixa | A!=1 | rate*share_factor^2 | 476 | +0.014 | 0.115 | 47% | 63% |
| caixa | A!=1 | rate_declared | 476 | -0.174 | 0.513 | 20% | 38% |
| caixa | A!=1 | rate_declared*A | 476 | +0.019 | 0.093 | 51% | 68% |
| caixa | A~1 | rate | 806 | +0.000 | 0.065 | 57% | 72% |
| caixa | A~1 | rate*share_factor^2 | 806 | +0.001 | 0.067 | 57% | 72% |
| caixa | A~1 | rate_declared | 806 | +0.000 | 0.067 | 57% | 72% |
| caixa | A~1 | rate_declared*A | 806 | +0.000 | 0.067 | 57% | 72% |
| salto | A>=1.3 | rate | 33 | +0.470 | 1.724 | 3% | 6% |
| salto | A>=1.3 | rate*share_factor^2 | 325 | +1.284 | 1.630 | 12% | 24% |
| salto | A>=1.3 | rate_declared | 52 | -0.419 | 0.612 | 4% | 8% |
| salto | A>=1.3 | rate_declared*A | 258 | +0.215 | 0.440 | 18% | 35% |

`caixa`: soma anual (por ano de pagamento) contra DFC dividendos pagos / ações em circulação; `A~1` é o controle (sem evento posterior) e dá o piso de ruído da comparação. `salto`: queda do COTAHIST na data-ex (fechamento anterior − abertura) antes de desdobramentos posteriores (A ≥ 1,3), selecionando proventos ≥ 2% do preço pela própria hipótese. Nos dois, `rate_declared x A` é a única sem viés grande; `rate_declared` sozinho fica ~20% abaixo e `rate` ~35–45% abaixo.

## 3. `papel` (cadastro de papéis)

985 ISINs de ação/unit (excluídos: bdr 38, bonus 74, recibo 297, outro 144, direito 811). Vínculo ISIN -> CD_CVM:

| fonte | confiança | ISINs | % do volume 2008–2026 | % do volume jun/2018+ |
|---|---|---:|---:|---:|
| fca_ticker | alta | 590 | 91.96% | 96.710% |
| nome | media | 221 | 4.28% | 2.861% |
| emissor_isin | alta | 48 | 3.00% | 0.419% |
| sucessao_isin | media | 11 | 0.23% | 0.000% |
| nome | baixa | 46 | 0.22% | 0.005% |
| sem vínculo | - | 52 | 0.16% | 0.005% |
| emissor_nome | baixa | 15 | 0.15% | 0.001% |
| emissor_isin | media | 2 | 0.00% | 0.000% |

Regras: `fca_ticker` = ticker do ISIN em `ticker_intervalo` (FCA 2018+) com intervalo sobreposto aos negócios; `emissor_isin` = código do emissor (posições 3–6) ligado a uma única empresa pelos ISINs anteriores (alta se o nome confere); `nome` = `nomres` x denominação social/comercial/anterior (FCA), mais evidência das datas de início/fim de negociação da `listagem` FCA 2010–2017 e do cancelamento; `sucessao_isin` = ISIN substituído por outro da mesma empresa e classe em até 5 pregões. Concordância entre o código do emissor e o FCA nos ISINs 2018+: 439 de 439 códigos de emissor ligados a uma única empresa.

ISINs sem vínculo, por volume (todos os anos):

| ISIN | tickers | negócios | nomres | volume R$ mi | nota |
|---|---|---|---|---:|---|
| BRUBBRCDAM14 | UBBR11 | 2008-01..2009-03 | UNIBANCO | 27.016 | nome ambíguo (11584:1.10, 14753:1.10, 1821:1.00) |
| BRECODACNOR8 | ECOD3 | 2008-01..2011-10 | ECODIESEL | 16.939 | nome ambíguo (16578:0.90, 20354:0.90, 19283:0.67) |
| BROHLBACNOR6 | OHLB3 | 2008-01..(janela) | OHL BRASIL | 8.209 | nome ambíguo (906:0.70, 1023:0.70, 11258:0.70) |
| BRVCPAACNPR2 | VCPA4 | 2008-01..2009-08 | V C P | 7.762 | nome ambíguo (16047:0.60, 18899:0.60, 60:0.50) |
| BRBRTPACNPR2 | BRTP4 | 2008-01..2009-11 | BRASIL T PAR | 6.808 | nome ambíguo (2135:1.00, 3255:1.00, 12580:1.00) |
| BRBRTPACNOR5 | BRTP3 | 2008-01..2009-11 | BRASIL T PAR | 5.609 | nome ambíguo (2135:1.00, 3255:1.00, 12580:1.00) |
| BRVAGRACNOR2 | VAGR3 | 2011-10..(janela) | V-AGRO | 5.042 | nome ambíguo (18279:0.95, 18490:0.95, 20354:0.90) |
| BRAGINACNOR8 | AGIN3 | 2008-01..2010-02 | AGRA INCORP | 4.397 | nome ambíguo (20737:0.65, 14109:0.64, 20702:0.64) |
| BRIRONACNOR6 | IRON3 | 2008-07..2008-12 | ANGLO BRAZIL | 2.050 | nome ambíguo (16446:0.72, 906:0.67, 1023:0.67) |
| BRKSSAACNOR8 | KSSA3 | 2008-01..2010-02 | KLABINSEGALL | 1.934 | nome ambíguo (12653:1.00, 20249:1.00, 14710:0.59) |
| BRVCPAACNOR5 | VCPA3 | 2009-08..2009-11 | V C P | 1.907 | nome ambíguo (18686:0.62, 18694:0.62, 3875:0.60) |
| BRGETTCDAM17 | GETT11 | 2021-10..2022-12 | GETNET BR | 1.248 | nome ambíguo (24589:0.56, 5576:0.53, 15253:0.50) |
| BRTMCPACNPR1 | TMCP4 | 2008-01..2009-09 | TELEMIG PART | 1.060 | nome ambíguo (17213:1.00, 17701:1.00, 17442:0.70) |
| BROGSAACNOR5 | OGSA3 | (janela)..(janela) | NOVA OLEO | 652 | nome ambíguo (4170:0.67, 21610:0.67, 11207:0.56) |
| BRTMCPACNOR4 | TMCP3 | 2008-01..2009-09 | TELEMIG PART | 453 | nome ambíguo (17213:1.00, 17701:1.00, 17442:0.95) |

Total sem vínculo: 52 ISINs, 0.16% do volume. Vínculo de baixa confiança: 61 ISINs, 0.37% do volume.

## 4. Eventos de quantidade

Candidatos: mudanças de DISMES com marcador novo de quantidade no ESPECI (B = bonificação/desdobramento, G = grupamento; `EX` = ex-direitos diversos, aceito como compatível), ou salto de preço sem marcador de quantidade (sem marcador: razão < 0,67 ou > 1,5; marcador de provento: < 0,7 ou > 1,43; marcador C/cisão: < 0,8 ou > 1,25), mais as datas documentadas (brapi: data-com + 1 pregão; FRE: até 400 dias depois da aprovação). O ESPECI carrega o estado anterior (ITUB4 fica `EB` por dias e vira `EDB` no provento seguinte); 46 marcadores B/G herdados foram ignorados.

| origem | resultado | n |
|---|---|---:|
| brapi: 5 concordâncias | 236 |
| brapi contrariada pelo preço, vale a razão composta do FRE | 5 |
| brapi: razão e data ok, marcador não é de quantidade (estimado) | 0 |
| brapi + FRE com a mesma razão, preço fora de ±15%: comprovado com c5=0 (rc5) | 5 |
| brapi: razão de preço fora de ±15%, sem segundo documento (não reconciliado) | 10 |
| brapi: sem mudança de DISMES (não reconciliado) | 3 |
| brapi: anterior ao ISIN (histórico do ticker antigo), ignorado | 13 |
| FRE: razão + DISMES com marcador + preço em até 180 dias da aprovação (rc5) | 307 |
| FRE: registro concordante só depois de 180 dias (estimado, rc5) | 18 |
| FRE: sem marcador (estimado) | 30 |
| FRE: já coberto pela brapi | 153 |
| FRE sem registro na B3, papel negociava: não reconciliado na aprovação | 97 |
|   dos quais substituídos pelo salto sem documento seguinte (uma linha) | 58 |
| FRE sem registro, razão incoerente ou papel sem negócio: só listado | 41 |
| FRE aprovado antes de dez/2007, ignorado | 0 |
| salto/marcador sem documento: marcador B/G | 185 |
| salto sem documento: sem marcador | 128 |
| salto sem documento: marcador de provento | 41 |
| salto sem documento: marcador C (cisão) | 19 |
| salto com marcador S: tratado como direito de subscrição | 26 |
| salto explicado por provento documentado da mesma data | 5 |
| salto explicado por espécie/incorporação documentada | 4 |

Concordância dos documentados (brapi+FRE casados): 594 comprovados de 634 com registro na B3. Dentro da janela: 194 eventos documentados casados, 172 comprovados; 129 `split_unknown` (só contagem).

**Não reconciliados (`split_unknown`, usar=1) fora da janela: 221** (razão = fechamento ex / fechamento anterior; `flag` = marcador ESPECI; fonte `fre` = documento sem registro concordante, data = aprovação):

| ticker | data | flag | razão | fonte | nota |
|---|---|---|---:|---|---|
| BGIP4 | 2008-01-02 |  |  | brapi:GRUPAMENTO | sem mudança de DISMES depois da data documentada (papel sem negócio?) |
| BMEB4 | 2008-01-21 | EG | 19.021 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| CPNY3 | 2008-01-21 | EB | 0.459 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| BMEB3 | 2008-01-23 | EG | 19.375 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima 0.05; lacuna 4 pregões |
| RSID3 | 2008-03-13 | EB | 0.519 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima 2; lacuna 0 pregões |
| BEES3 | 2008-03-18 | EG | 10.009 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima 0.1; lacuna 0 pregões |
| MAGS3 | 2008-03-18 |  |  | fre:2008-03-17 | FRE (aprovação 2008-03-17) sem registro concordante na B3 em até 400 d |
| ELPL3 | 2008-04-01 | EG | 228.571 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 1 pregões |
| GETI4 | 2008-04-01 | EG | 247.432 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| EQTL3 | 2008-04-07 |  |  | brapi:GRUPAMENTO | sem mudança de DISMES depois da data documentada (papel sem negócio?) |
| SHUL4 | 2008-04-14 | EDB | 0.706 | cotahist:dismes | marcador 'EDB' (qtd); razão redonda próxima 1.4; lacuna 0 pregões |
| CTKA3 | 2008-04-16 | EG | 87.750 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 25 pregões |
| CTKA4 | 2008-04-16 | EG | 94.792 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| CNFB4 | 2008-04-17 | EDB | 0.943 | cotahist:dismes | marcador 'EDB' (qtd); razão redonda próxima 1.05; lacuna 0 pregões |
| CMIG3 | 2008-04-28 | EDB | 0.912 | cotahist:dismes | marcador 'EDB' (qtd); razão redonda próxima 1.1; lacuna 0 pregões |
| CMIG4 | 2008-04-28 | EDB | 0.931 | cotahist:dismes | marcador 'EDB' (qtd); razão redonda próxima 1.05; lacuna 0 pregões |
| PQUN3 | 2008-04-29 | EB | 0.966 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima 1.05; lacuna 0 pregões |
| PQUN4 | 2008-04-29 | EB | 0.976 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima 1.05; lacuna 0 pregões |
| TCNO3 | 2008-04-29 | EDB | 0.011 | cotahist:dismes | marcador 'EDB' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| TCNO4 | 2008-04-29 | EDB | 0.015 | cotahist:dismes | marcador 'EDB' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| ITSA3 | 2008-04-30 | EBS | 1.001 | cotahist:dismes | marcador 'EBS' (qtd); razão redonda próxima 1.05; lacuna 0 pregões |
| ITSA4 | 2008-04-30 | EBS | 0.995 | cotahist:dismes | marcador 'EBS' (qtd); razão redonda próxima 1.05; lacuna 0 pregões |
| EKTR4 | 2008-05-06 | EG | 1680.297 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 1 pregões;  |
| FESA3 | 2008-05-06 | ED | 1.479 | cotahist:dismes | marcador 'ED' (caixa); razão redonda próxima 0.666667; lacuna 7 pregõe |
| LCSA3 | 2008-05-30 |  | 0.170 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 6; lacuna 31 pregões |
| NAFG4 | 2008-06-02 | EJ | 4.513 | cotahist:dismes | marcador 'EJ' (caixa); razão redonda próxima nenhuma; lacuna 8 pregões |
| GAZO4 | 2008-06-09 | EG | 11.911 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| MAPT3 | 2008-06-09 | EG | 712.903 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 1 pregões;  |
| MAPT4 | 2008-06-09 | EG | 1060.000 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 2 pregões |
| TENE5 | 2008-06-24 |  | 952.381 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 0.001; lacuna 11 pre |
| APTI4 | 2008-07-02 |  | 3.314 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 60 p |
| ESTC11 | 2008-07-08 |  |  | fre:2008-07-07 | FRE (aprovação 2008-07-07) sem registro concordante na B3 em até 400 d |
| BNBR3 | 2008-07-14 | EG | 10277.778 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| BNBR4 | 2008-07-14 | EG | 9736.842 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| BGIP3 | 2008-07-15 | EJ | 0.600 | cotahist:dismes | marcador 'EJ' (caixa); razão redonda próxima 1.6; lacuna 28 pregões |
| NAFG4 | 2008-07-17 | EJ | 0.435 | cotahist:dismes | marcador 'EJ' (caixa); razão redonda próxima nenhuma; lacuna 14 pregõe |
| FESA4 | 2008-07-21 | EB | 0.130 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima 8; lacuna 0 pregões |
| MMXM3 | 2008-07-28 | EC | 0.397 | cotahist:dismes | marcador 'EC' (cisao); razão redonda próxima 2.5; lacuna 0 pregões |
| FESA3 | 2008-07-31 |  | 0.114 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 16 p |
| DSUL3 | 2008-08-20 | EDBR | 0.330 | cotahist:dismes | marcador 'EDBR' (qtd); razão redonda próxima 3; lacuna 0 pregões |
| APTI4 | 2008-08-29 |  | 527.368 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 37 p |
| TLPP3 | 2008-09-12 |  |  | fre:2008-09-11 | FRE (aprovação 2008-09-11) sem registro concordante na B3 em até 400 d |
| GAZO4 | 2008-10-14 | EG | 19.038 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima 0.05; lacuna 0 pregões |
| BALM4 | 2008-10-15 |  | 0.245 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 4; lacuna 82 pregões |
| TMAR6 | 2008-10-20 |  | 0.538 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 39 p |
| FFTL3 | 2008-10-22 |  | 0.163 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 6; lacuna 98 pregões |
| CPNY3 | 2008-10-23 | EDR | 0.582 | cotahist:dismes | marcador 'EDR' (caixa); razão redonda próxima 1.75; lacuna 0 pregões |
| BAHI3 | 2008-10-29 |  | 0.585 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 1.75; lacuna 82 preg |
| CEDO3 | 2008-11-21 | EJ | 1.667 | cotahist:dismes | marcador 'EJ' (caixa); razão redonda próxima nenhuma; lacuna 18 pregõe |
| BPIA3 | 2008-11-24 |  | 0.579 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 1.75; lacuna 80 preg |
| TENE7 | 2008-12-08 |  | 1060.445 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 215  |
| CPTP3B | 2008-12-12 |  | 0.444 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 46 p |
| LUXM4 | 2009-01-21 |  | 0.126 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 8; lacuna 77 pregões |
| CASN4 | 2009-01-23 | INT | 0.360 | cotahist:dismes | marcador 'INT' (sem_marcador); razão redonda próxima nenhuma; lacuna 2 |
| TMGC7 | 2009-02-10 |  | 0.598 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 1.6; lacuna 38 pregõ |
| BALM3 | 2009-03-09 |  | 0.278 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 191  |
| BPIA3 | 2009-03-24 | EJ | 0.622 | cotahist:dismes | marcador 'EJ' (caixa); razão redonda próxima 1.6; lacuna 33 pregões |
| USIM6 | 2009-04-14 |  | 1.566 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 0.666667; lacuna 95  |
| CNFB4 | 2009-04-16 | EDB | 0.861 | cotahist:dismes | marcador 'EDB' (qtd); razão redonda próxima 1.15; lacuna 0 pregões |
| IVTT3 | 2009-04-23 | INT | 0.429 | cotahist:dismes | marcador 'INT' (sem_marcador); razão redonda próxima nenhuma; lacuna 0 |
| ITAU4 | 2009-04-27 |  |  | fre:2009-04-24 | FRE (aprovação 2009-04-24) sem registro concordante na B3 em até 400 d |
| TMGC12 | 2009-04-27 |  | 1.639 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 98 p |
| CLAN4 | 2009-05-04 | EDB | 0.611 | cotahist:dismes | marcador 'EDB' (qtd); razão redonda próxima 1.6; lacuna 3 pregões |
| CMGR4 | 2009-05-06 | ED | 1.461 | cotahist:dismes | marcador 'ED' (caixa); razão redonda próxima 0.666667; lacuna 16 pregõ |
| ECPR3 | 2009-05-14 |  | 1.917 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 0.5; lacuna 17 pregõ |
| MNPR3 | 2009-05-29 | EB | 0.224 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões;  |
| TEKA4 | 2009-06-01 | EG | 1029.412 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima 0.001; lacuna 0 pregões |
| TEKA3 | 2009-06-05 | EG | 918.367 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 5 pregões |
| BAHI3 | 2009-07-03 | EB | 0.673 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima 1.5; lacuna 43 pregões |
| HAGA3 | 2009-08-31 |  | 66.667 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 60 p |
| TNCP3 | 2009-08-31 |  | 0.517 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 2; lacuna 160 pregõe |
| AMCE3 | 2009-09-14 |  | 0.448 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 283  |
| BAHI3 | 2009-11-05 | EB | 0.505 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima 2; lacuna 0 pregões |
| EEEL3B | 2009-11-09 | EG | 602.410 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 7 pregões |
| EEEL4B | 2009-11-09 | EG | 952.000 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima 0.001; lacuna 17 pregões |
| PCAR3 | 2009-11-10 |  | 1.846 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 148  |
| CEED3B | 2009-11-17 |  | 997.143 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 0.001; lacuna 11 pre |
| CEED4B | 2009-11-17 |  | 1333.333 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 11 p |
| VINE3 | 2009-12-02 |  | 0.642 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 1.6; lacuna 328 preg |
| MERC3 | 2009-12-09 |  | 0.480 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 2; lacuna 230 pregõe |
| OGXP3 | 2009-12-21 | EB | 0.010 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima 100; lacuna 0 pregões |
| IVTT3 | 2010-01-13 |  |  | fre:2010-01-12 | FRE (aprovação 2010-01-12) sem registro concordante na B3 em até 400 d |
| MNPR3 | 2010-04-07 | EB | 0.316 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões;  |
| CNFB4 | 2010-04-27 | EB | 0.954 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima 1.05; lacuna 0 pregões |
| FJTA3 | 2010-05-03 |  |  | fre:2010-04-30 | FRE (aprovação 2010-04-30) sem registro concordante na B3 em até 400 d |
| TKNO3 | 2010-05-13 |  | 0.663 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 1.5; lacuna 480 preg |
| PNOR6 | 2010-05-20 |  | 0.657 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 1.5; lacuna 13 pregõ |
| VSPT3 | 2010-06-02 |  | 0.475 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 35 p |
| TIBR3 | 2010-06-16 |  | 0.571 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 1.75; lacuna 99 preg |
| TUPY4 | 2010-07-28 | EG | 1170.370 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 6 pregões |
| EQTL3 | 2010-08-25 | EC | 0.602 | brapi:EQTL3 | cisão documentada pela brapi sem papel entregue nem relação; queda de  |
| ALLL11 | 2010-09-10 |  |  | fre:2010-09-09 | FRE (aprovação 2010-09-09) sem registro concordante na B3 em até 400 d |
| ALLL4 | 2010-09-10 |  |  | fre:2010-09-09 | FRE (aprovação 2010-09-09) sem registro concordante na B3 em até 400 d |
| BAHI3 | 2010-09-14 | EC | 0.288 | cotahist:dismes | marcador 'EC' (cisao); razão redonda próxima nenhuma; lacuna 0 pregões |
| CLAN4 | 2010-10-04 |  |  | fre:2010-10-01 | FRE (aprovação 2010-10-01) sem registro concordante na B3 em até 400 d |
| CASN4 | 2010-10-21 |  | 0.669 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 1.5; lacuna 163 preg |
| PDGR3 | 2010-11-11 |  |  | fre:2010-11-10 | FRE (aprovação 2010-11-10) sem registro concordante na B3 em até 400 d |
| AFLU3 | 2010-11-22 |  | 0.478 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 2; lacuna 39 pregões |
| LLXL3 | 2010-12-03 | EC | 0.561 | cotahist:dismes | marcador 'EC' (cisao); razão redonda próxima 1.75; lacuna 0 pregões |
| DROG3 | 2010-12-20 | EJB | 0.334 | cotahist:dismes | marcador 'EJB' (qtd); razão redonda próxima 3; lacuna 0 pregões; FRE d |
| SEBB11 | 2011-02-25 | EC | 0.726 | cotahist:dismes | marcador 'EC' (cisao); razão redonda próxima 1.4; lacuna 0 pregões |
| BRFS3 | 2011-04-01 |  |  | fre:2011-03-31 | FRE (aprovação 2011-03-31) sem registro concordante na B3 em até 400 d |
| PCAR4 | 2011-04-01 |  | 1.769 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 428  |
| BMKS3 | 2011-04-29 | ED | 0.442 | cotahist:dismes | marcador 'ED' (caixa); razão redonda próxima nenhuma; lacuna 0 pregões |
| CIEL3 | 2011-05-02 | EB | 0.852 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima 1.15; lacuna 0 pregões; FRE |
| CORR4 | 2011-05-02 | ED | 1.555 | cotahist:dismes | marcador 'ED' (caixa); razão redonda próxima 0.666667; lacuna 286 preg |
| SPRI3 | 2011-05-02 | EB | 0.122 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima 8; lacuna 0 pregões; FRE do |
| SPRI6 | 2011-05-02 | EB | 0.119 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima 8; lacuna 0 pregões; FRE do |
| CALI4 | 2011-05-19 |  | 0.360 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 337  |
| GTDP3B | 2011-05-20 | ED | 2.741 | cotahist:dismes | marcador 'ED' (caixa); razão redonda próxima nenhuma; lacuna 10 pregõe |
| OGXP3 | 2011-05-24 |  |  | fre:2011-05-23 | FRE (aprovação 2011-05-23) sem registro concordante na B3 em até 400 d |
| CIEL3 | 2011-05-30 | EG | 2.977 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima 0.333333; lacuna 0 pregões |
| MNDL4 | 2011-05-30 | ERJ | 0.193 | cotahist:dismes | marcador 'ERJ' (caixa); razão redonda próxima 5; lacuna 0 pregões; FRE |
| FJTA4 | 2011-07-04 |  |  | fre:2011-07-01 | FRE (aprovação 2011-07-01) sem registro concordante na B3 em até 400 d |
| FJTA3 | 2011-07-07 | EBG | 0.859 | cotahist:dismes | marcador 'EBG' (qtd); razão redonda próxima 1.15; lacuna 0 pregões; FR |
| ILMD3 | 2011-07-21 |  | 0.625 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 1.6; lacuna 149 preg |
| UGPA3 | 2011-08-05 |  | 0.400 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 2.5; lacuna 340 preg |
| DOHL3 | 2011-08-09 |  | 0.500 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 2; lacuna 169 pregõe |
| CALI3 | 2011-09-16 |  | 0.633 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 1.6; lacuna 381 preg |
| FRAS3 | 2011-12-07 | EJ | 0.596 | cotahist:dismes | marcador 'EJ' (caixa); razão redonda próxima 1.75; lacuna 425 pregões |
| BPHA3 | 2011-12-26 |  |  | fre:2011-12-23 | FRE (aprovação 2011-12-23) sem registro concordante na B3 em até 400 d |
| FESA3 | 2012-01-19 |  | 0.636 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 1.6; lacuna 65 pregõ |
| BRTO3 | 2012-03-30 | EB | 0.812 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima 1.25; lacuna 0 pregões |
| BRTO4 | 2012-03-30 | EB | 0.772 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima 1.3; lacuna 0 pregões |
| RANI4 | 2012-04-20 | EDB | 0.070 | cotahist:dismes | marcador 'EDB' (qtd); razão redonda próxima nenhuma; lacuna 163 pregõe |
| OHLB3 | 2012-04-26 | EDB | 0.195 | cotahist:dismes | marcador 'EDB' (qtd); razão redonda próxima 5; lacuna 0 pregões |
| DOHL3 | 2012-05-15 |  | 0.329 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 3; lacuna 162 pregõe |
| AMCE3 | 2012-05-22 |  | 0.400 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 2.5; lacuna 22 pregõ |
| CASN3 | 2012-05-22 |  | 2.500 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 237  |
| ITSA3 | 2018-06-01 | EDB | 0.931 | cotahist:dismes | marcador 'EDB' (qtd); razão redonda próxima 1.05; lacuna 0 pregões |
| NAFG4 | 2018-09-20 |  | 1.900 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 241  |
| JBDU3 | 2018-09-24 | EG | 26.000 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima 0.04; lacuna 0 pregões; FRE |
| JBDU4 | 2018-09-24 | EG | 21.549 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões;  |
| CELP6 | 2018-10-15 |  | 1.510 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 0.666667; lacuna 859 |
| SPRT3B | 2018-11-23 |  | 0.667 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 1.5; lacuna 1241 pre |
| SPRI6 | 2018-12-26 |  | 45.455 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 656  |
| TRPN3 | 2019-01-07 | ED | 0.485 | cotahist:dismes | marcador 'ED' (caixa); razão redonda próxima 2; lacuna 0 pregões |
| PDGR3 | 2019-01-14 | EG | 9.107 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| GSHP3 | 2019-03-27 | EDB | 0.196 | brapi:BONIFICACAO | razão do preço 0.196 não confere com o fator 2 |
| VIVR3 | 2019-04-15 | EG | 8.485 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões;  |
| CRPG6 | 2019-04-30 | EB | 0.867 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima 1.15; lacuna 0 pregões |
| AHEB5 | 2019-05-06 |  | 0.293 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 369  |
| MTSA3 | 2019-06-11 |  | 0.562 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 1.75; lacuna 40 preg |
| TRPN3 | 2019-06-18 | ER | 0.398 | cotahist:dismes | marcador 'ER' (caixa); razão redonda próxima 2.5; lacuna 0 pregões |
| FRTA3 | 2019-07-03 | EG | 5.178 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima 0.2; lacuna 0 pregões |
| PDGR3 | 2019-08-26 |  |  | fre:2019-08-23 | FRE (aprovação 2019-08-23) sem registro concordante na B3 em até 400 d |
| BRGE8 | 2019-09-04 |  | 1.960 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 0.5; lacuna 35 pregõ |
| CALI4 | 2019-10-02 |  | 0.668 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 1.5; lacuna 124 preg |
| PPLA11 | 2020-03-18 | EG | 15.118 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| PNVL4 | 2020-03-23 | EB | 0.041 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima 25; lacuna 0 pregões; FRE d |
| AHEB6 | 2020-06-08 |  | 0.388 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 2.5; lacuna 577 preg |
| MERC3 | 2020-06-22 |  | 5.870 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 0.166667; lacuna 200 |
| CTSA3 | 2020-07-02 | EDB | 0.575 | cotahist:dismes | marcador 'EDB' (qtd); razão redonda próxima 1.75; lacuna 0 pregões |
| CTSA4 | 2020-07-02 | EDB | 0.508 | cotahist:dismes | marcador 'EDB' (qtd); razão redonda próxima 2; lacuna 0 pregões; FRE d |
| DOHL4 | 2020-07-30 | EDB | 0.806 | cotahist:dismes | marcador 'EDB' (qtd); razão redonda próxima 1.25; lacuna 0 pregões |
| DOHL3 | 2020-08-10 | EDB | 2.000 | cotahist:dismes | marcador 'EDB' (qtd); razão redonda próxima 0.5; lacuna 14 pregões |
| SNSY3 | 2020-08-19 |  | 21.244 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 1109 |
| SNSY6 | 2020-08-19 |  | 2.833 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 2106 |
| PEAB3 | 2020-11-19 | ED | 0.685 | cotahist:dismes | marcador 'ED' (caixa); razão redonda próxima 1.5; lacuna 0 pregões |
| PEAB4 | 2020-11-19 | ED | 0.589 | cotahist:dismes | marcador 'ED' (caixa); razão redonda próxima 1.75; lacuna 0 pregões |
| BSLI3 | 2021-01-05 | EB | 0.244 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima 4; lacuna 0 pregões; FRE do |
| BSLI4 | 2021-01-05 | EB | 0.297 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima nenhuma; lacuna 26 pregões; |
| ODER4 | 2021-01-22 |  | 3.607 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 769  |
| CEPE6 | 2021-04-09 | ED | 0.621 | cotahist:dismes | marcador 'ED' (caixa); razão redonda próxima 1.6; lacuna 19 pregões |
| SHUL4 | 2021-04-16 | EB | 0.541 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| MTSA3 | 2021-05-27 |  | 1.714 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 235  |
| EQPA7 | 2021-08-26 | ED | 1.524 | cotahist:dismes | marcador 'ED' (caixa); razão redonda próxima 0.666667; lacuna 4 pregõe |
| RSUL4 | 2021-09-01 | EB | 0.096 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima 10; lacuna 0 pregões |
| EEEL3 | 2021-10-05 | EC | 0.619 | cotahist:dismes | marcador 'EC' (cisao); razão redonda próxima 1.6; lacuna 5 pregões |
| EEEL4 | 2021-10-05 | EC | 0.501 | cotahist:dismes | marcador 'EC' (cisao); razão redonda próxima 2; lacuna 79 pregões |
| CEBR3 | 2021-10-15 | EDJ | 0.661 | cotahist:dismes | marcador 'EDJ' (caixa); razão redonda próxima 1.5; lacuna 2 pregões |
| CEBR5 | 2021-10-15 | EDJ | 0.665 | cotahist:dismes | marcador 'EDJ' (caixa); razão redonda próxima 1.5; lacuna 0 pregões |
| CEBR6 | 2021-10-15 | EDJ | 0.646 | cotahist:dismes | marcador 'EDJ' (caixa); razão redonda próxima 1.5; lacuna 0 pregões |
| IGBR3 | 2021-11-22 | EBG | 9.521 | cotahist:dismes | marcador 'EBG' (qtd); razão redonda próxima 0.1; lacuna 0 pregões |
| BMEB3 | 2021-12-14 |  |  | fre:2021-12-13 | FRE (aprovação 2021-12-13) sem registro concordante na B3 em até 400 d |
| BMEB4 | 2021-12-14 |  |  | fre:2021-12-13 | FRE (aprovação 2021-12-13) sem registro concordante na B3 em até 400 d |
| SLED3 | 2021-12-23 | EG | 27.083 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões;  |
| SLED4 | 2021-12-23 | EG | 27.241 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões;  |
| ATOM3 | 2022-05-02 | EDB | 0.879 | cotahist:dismes | marcador 'EDB' (qtd); razão redonda próxima 1.15; lacuna 0 pregões |
| CALI3 | 2022-06-13 | EBS | 0.102 | cotahist:dismes | marcador 'EBS' (qtd); razão redonda próxima 10; lacuna 890 pregões |
| FIGE3 | 2022-08-22 |  | 0.140 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 1605 |
| CTSA3 | 2022-11-17 | EG | 3.266 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| CTSA4 | 2022-11-17 | EG | 3.565 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| BGIP4 | 2023-02-24 | EJ | 0.634 | cotahist:dismes | marcador 'EJ' (caixa); razão redonda próxima 1.6; lacuna 0 pregões |
| NUTR3 | 2023-05-03 | EB | 0.013 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima nenhuma; lacuna 62 pregões |
| ODER4 | 2023-05-12 | ED | 0.468 | cotahist:dismes | marcador 'ED' (caixa); razão redonda próxima nenhuma; lacuna 560 pregõ |
| ESTR3 | 2023-06-01 | EB | 0.229 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima nenhuma; lacuna 18 pregões |
| ESTR4 | 2023-06-01 | EB | 0.119 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima 8; lacuna 1 pregões |
| MERC4 | 2023-06-19 | EBG | 0.988 | cotahist:dismes | marcador 'EBG' (qtd); razão redonda próxima 1.05; lacuna 6 pregões |
| DOTZ3 | 2023-12-22 | EG | 8.687 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| PEAB4 | 2023-12-22 |  | 0.498 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 2; lacuna 99 pregões |
| MNDL3 | 2024-05-31 | EBG | 0.280 | cotahist:dismes | marcador 'EBG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| OIBR3 | 2024-06-17 | EG | 8.880 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| OIBR4 | 2024-06-17 | EG | 8.596 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| SGPS3 | 2024-07-02 | EG | 4.081 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima 0.25; lacuna 0 pregões |
| KRSA3 | 2024-10-11 | EG | 9.286 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| ATOM3 | 2024-12-11 | EC | 0.740 | cotahist:dismes | marcador 'EC' (cisao); razão redonda próxima 1.4; lacuna 0 pregões |
| TKNO3 | 2024-12-23 |  | 0.460 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 3082 |
| LUXM4 | 2025-04-30 | EDB | 0.509 | cotahist:dismes | marcador 'EDB' (qtd); razão redonda próxima 2; lacuna 0 pregões |
| AGXY3 | 2025-05-06 | EG | 12.915 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| CTSA4 | 2025-05-13 | EG | 4.000 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima 0.25; lacuna 0 pregões |
| CTSA3 | 2025-05-15 | EG | 3.947 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima 0.25; lacuna 2 pregões |
| AMOB3 | 2025-05-29 | EG | 55.917 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| RNEW11 | 2025-06-03 | EG | 1.755 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| RNEW3 | 2025-06-03 | EG | 1.744 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| RNEW4 | 2025-06-03 | EG | 1.857 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| CTAX3 | 2025-06-05 |  | 0.262 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 4; lacuna 1802 pregõ |
| EMAE4 | 2025-06-16 | EBG | 1.004 | cotahist:dismes | marcador 'EBG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| EMAE3 | 2025-07-03 |  | 2.143 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 110  |
| RVEE3 | 2025-08-07 | EB | 0.098 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima 10; lacuna 0 pregões |
| MNPR3 | 2025-10-27 | EB | 0.104 | cotahist:dismes | marcador 'EB' (qtd); razão redonda próxima 10; lacuna 0 pregões |
| FIGE3 | 2025-11-27 |  | 1.751 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 813  |
| SCAR3 | 2025-12-03 | ED | 0.567 | cotahist:dismes | marcador 'ED' (caixa); razão redonda próxima 1.75; lacuna 0 pregões |
| CEGR3 | 2026-01-08 |  | 0.653 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 1.5; lacuna 59 pregõ |
| PPLA11 | 2026-06-05 | EG | 159.574 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| AVLL3 | 2026-06-15 | EG | 24.093 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima 0.04; lacuna 0 pregões |
| AZTE3 | 2026-07-09 | EG | 8.786 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima nenhuma; lacuna 0 pregões |
| CTAX3 | 2026-07-31 |  | 2.391 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima nenhuma; lacuna 0 pr |
| LUPA3 | 2026-08-14 | EG | 9.817 | cotahist:dismes | marcador 'EG' (qtd); razão redonda próxima 0.1; lacuna 0 pregões |
| CASN3 | 2026-10-26 |  | 0.574 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 1.75; lacuna 871 pre |
| CASN4 | 2026-10-28 |  | 0.501 | cotahist:dismes | marcador '' (sem_marcador); razão redonda próxima 2; lacuna 1643 pregõ |

**ISIN com dois emissores (JSLG3, `BRJSLGACNOR2`).** O mesmo ISIN guarda a JSL antiga (holding do grupo, nome JULIO SIMOES/JSL) de 22/04/2010 a 17/09/2020, sucedida 1:1 por SIMH3 (Simpar, CVM 25003, ISIN novo desde 18/09/2020), e a JSL nova (logística, que negociou como JSLG11, ISIN `BRJSLGA02OR1`, de 10/09 a 10/11/2020) a partir de 11/11/2020. O registro CVM 22020 é o mesmo nos dois períodos. O salto de 0,329 em 11/11/2020 é a fronteira, não um grupamento: o candidato fica com usar=0, `papel_segmento` separa as datas (o 1º segmento usa o ticker `JSLG3_ANT` no simulador; `eventos_sim.ticker_sim()` dá o mapa) e um `convert` JSLG3_ANT -> SIMH3 1:1 em 18/09/2020 leva a posição antiga para a Simpar (preço antigo / SIMH3 = 1,034).

**GOLL4 -> GOLL54 (12/06/2025):** troca de código/ISIN na saída do Chapter 11, relação documentada 1; a queda de preço (razão 3,95) é diluição econômica (~99,8%), não grupamento: `convert` 1:1 comprovado, c5=0 e alerta na nota.

**Eventos da brapi que contradizem o FRE ou a razão de preço** (fora da janela; regras mantidas: dois documentos -> comprovado com c5=0; documento único contrariado pelo preço -> não reconciliado; brapi incompleta -> razão composta do FRE). `r x f` = razão de preço x fator (1 = concordância):

| ticker | data | fator brapi | r x f | resultado | nota |
|---|---|---:|---:|---|---|
| BGIP4 | 2008-01-02 | 0.02 |  | nao_reconciliado | sem mudança de DISMES depois da data documentada (papel sem negócio?) |
| EQTL3 | 2008-04-07 | 0.333333 |  | nao_reconciliado | sem mudança de DISMES depois da data documentada (papel sem negócio?) |
| AZEV4 | 2011-05-02 | 1000 | 3.33 | comprovado | brapi e FRE concordam na razão 1000; razão do preço 0.003 fora de ±15% (movimento de merca |
| ITUB3 | 2011-11-01 | 1 | 0.98 | comprovado | razão da brapi (0.01) contrariada pelo preço; vale a composta do FRE (fator líquido 1: nad |
| ITUB4 | 2011-11-01 | 1 | 0.98 | comprovado | razão da brapi (0.01) contrariada pelo preço; vale a composta do FRE (fator líquido 1: nad |
| RANI3 | 2012-04-20 | 20 | 0.68 | comprovado | brapi e FRE concordam na razão 20; razão do preço 0.034 fora de ±15% (movimento de mercado |
| GSHP3 | 2019-03-27 | 2 | 0.39 | nao_reconciliado | razão do preço 0.196 não confere com o fator 2 |
| AZEV4 | 2019-06-10 | 0.2 | 0.84 | comprovado | brapi e FRE concordam na razão 0.2; razão do preço 4.178 fora de ±15% (movimento de mercad |
| PNVL3 | 2020-03-23 | 30 | 1.25 | comprovado | brapi e FRE concordam na razão 30; razão do preço 0.042 fora de ±15% (movimento de mercado |
| IRBR3 | 2023-01-25 | 0.0333333 | 0.79 | comprovado | brapi e FRE concordam na razão 0.0333333; razão do preço 23.720 fora de ±15% (movimento de |
| AMER3 | 2024-08-27 | 0.01 | 1.40 | comprovado | razão do preço 140.000 não confere com o fator 0.01; doc documentos_eventos_2.csv:20 (noti |
| PDGR3 | 2025-02-28 | 0.008 | 0.57 | comprovado | razão do preço 71.000 não confere com o fator 0.008; doc documentos_eventos_2.csv:12 (b3,  |
| AMBP3 | 2025-08-05 | 10 | 1.19 | comprovado | razão do preço 0.119 não confere com o fator 10; doc documentos_eventos_2.csv:25 (noticia, |
| PDGR3 | 2025-11-17 | 0.005 | 0.56 | comprovado | razão do preço 112.000 não confere com o fator 0.005; doc documentos_eventos_2.csv:26 (b3, |
| RCSL4 | 2026-03-03 | 4 | 1.23 | comprovado | razão do preço 0.308 não confere com o fator 4; doc documentos_eventos_2.csv:28 (noticia,  |
| JFEN3 | 2026-09-18 | 0.2 | 0.68 | comprovado | razão do preço 3.404 não confere com o fator 0.2; doc documentos_eventos_2.csv:31 (noticia |

(7 casos dentro da janela, só contagem.) Atenção: em AZEV4 2011, RANI3 2012 e PNVL3 2020 a discrepância de preço passa de 20%; a regra de dois documentos os aceita, mas vale conferir se houve outro evento no mesmo dia.

## 5. Proventos em dinheiro

Proventos brapi no período 2008–out/2026 (após deduplicar 120; ignorados 2611 fora do período, 394 anteriores ao ISIN): fora da janela 7.147, comprovados **97.2%** (marcador ESPECI compatível 97.4%, mudança de DISMES 98.2%, dos quais 180 no primeiro pregão com negócio depois da data-ex, marcados; valor plausível 100.0%). Dentro da janela: 2.652, comprovados 94.4%.

Comprovado = ISIN + marcador ED/EJ/EDJ/ER/EX na mudança de DISMES + DISMES na data-ex documentada (ou no primeiro pregão com negócio) + valor brapi, e nenhum evento de quantidade não documentado na mesma data. Desencontros fora da janela:

| motivo | n | casos |
|---|---:|---|
| sem mudança de DISMES | 131 | CCRO3 2009-04-15, CCRO3 2009-04-15, CCRO3 2009-08-12, CCRO3 2010-04-28, CCRO3 2010-09-20, CCRO3 2011-04-19, CCRO3 2011-08-29, CYRE3 2020-05-04, MULT3 2018-11-13, NATU3 2022-04-22, PETR3 2024-05-14, SANB4 2009-12-28, SANB4 2009-12-28, SANB4 2010-06-30, SANB4 2010-12-22, SANB4 2011-05-31, SANB4 2011-05-31, SANB4 2011-06-21, SANB4 2011-12-21, SANB4 2012-06-28, SANB4 2012-06-28, TRPL4 2009-01-12, TRPL4 2009-04-15, TRPL4 2009-07-06, TRPL4 2009-10-06 ... |
| marcador ESPECI sem provento (ATZ, EC, ES, vazio) | 50 | BGIP3 2008-05-15, BGIP3 2009-05-12, BGIP3 2009-09-15, BGIP3 2011-03-21, BGIP3 2020-08-06, BRSR3 2011-01-05, BRSR3 2011-12-29, ELET3 2010-02-01, ELET3 2010-02-01, LREN3 2010-04-23, RANI3 2010-05-13, TRPL3 2009-02-02, TRPL3 2009-05-13, UGPA3 2010-03-03, UGPA3 2010-03-03, UGPA3 2010-03-03, UGPA3 2010-03-24, KLBN3 2008-05-02, KLBN3 2009-09-10, KLBN3 2009-11-25, PCAR3 2010-03-08, BGIP3 2009-05-12, BGIP3 2010-07-21, BGIP3 2011-03-01, BGIP3 2011-08-09 ... |
| evento de quantidade não documentado na data | 18 | CMIG3 2008-04-28, CMIG4 2008-04-28, ITSA3 2018-06-01, NATU3 2025-07-02, NATU3 2025-07-02, UGPA3 2011-08-05, UGPA3 2011-08-05, FRAS3 2011-12-07, GSHP3 2019-03-27, PCAR3 2009-11-10, PCAR3 2009-11-10, SCAR3 2025-12-03, SHUL4 2008-04-14, BGIP3 2008-07-15, BGIP4 2023-02-24, NATU3 2025-07-02, FRAS3 2011-12-07, FRAS3 2011-12-07 |
| valor implausível | 2 | RANI3 2011-05-10, WEST3 2026-06-24 |

Lista completa: `SELECT ticker, ex, flag_especi, nota FROM evento WHERE fontes LIKE 'brapi:%' AND kind IN ('div','jcp') AND status='estimado' AND janela_reservada=0`.

Marcadores de provento do COTAHIST sem item da brapi: 184 em papéis cobertos pela brapi (órfãos; sem valor, usar=0), 3834 em papéis sem brapi com valor pela estimativa agregada (estimado, usar=1), 1388 sem total documentado (usar=0). Direitos de subscrição (marcador S): 905 linhas `rights`, sem relação documentada (usar=0).

## 6. Estimativa agregada (papéis sem valor por ação documentado)

Método (`hibrido`): total documentado do ano / ações em circulação do FRE (posição aprovada mais recente, menos a fração em tesouraria do ITR/DFP 2020+), lançado nos marcadores de provento do COTAHIST. (a) FRE por classe (ON/PN, exercícios até 2021, o FRE não traz a tabela depois): cada linha (exercício, classe, data de pagamento) vai para o último marcador da classe nos 180 dias antes do pagamento. (b) Sem FRE: DFC dividendos/JCP pagos no ano Y, mesmo valor por ação para ON e PN (unit = ON+PN da composição), repartido **em partes iguais** entre os marcadores do ISIN no ano civil Y. Partes iguais porque a soma anual não depende da regra e as alternativas testadas pioram: deslocar a janela pela defasagem mediana ex→pagamento (27.0 dias) piorou o total (`dfc_lag`); ratear pelo salto de preço usa o retorno do dia, que a regra da janela não permite. Pagamento (rc6): data do FRE ou, no DFC, último pregão do período do DFC; a antiga (ex + 27.0 dias) fica em `pay_presumido` (seção 11).

Validação no subconjunto brapi (por ISIN e ano da data-ex, anos sem evento de quantidade; erro = estimado/brapi − 1). Anos da janela e parciais: só n e taxas.

| ano | n | mediana erro abs | ±10% | ±25% | viés mediano |
|---|---:|---:|---:|---:|---:|
| 2009 | 88 | 35.5% | 30% | 42% | -22.4% |
| 2010 | 87 | 14.4% | 38% | 57% | -7.8% |
| 2011 | 109 | 13.1% | 40% | 61% | -8.7% |
| 2012 (janela/parcial) | 108 | – | 53% | 68% | – |
| 2013 (janela/parcial) | 100 | – | 54% | 61% | – |
| 2014 (janela/parcial) | 108 | – | 58% | 61% | – |
| 2015 (janela/parcial) | 113 | – | 55% | 65% | – |
| 2016 (janela/parcial) | 109 | – | 61% | 68% | – |
| 2017 (janela/parcial) | 113 | – | 57% | 65% | – |
| 2018 (janela/parcial) | 118 | – | 53% | 58% | – |
| 2019 | 121 | 11.2% | 49% | 61% | -1.0% |
| 2020 | 121 | 7.2% | 52% | 64% | -0.1% |
| 2021 | 145 | 6.8% | 55% | 63% | -0.0% |
| 2022 | 172 | 10.0% | 51% | 63% | -0.1% |
| 2023 | 164 | 13.8% | 48% | 59% | -0.7% |
| 2024 | 162 | 12.0% | 46% | 67% | -0.3% |
| 2025 | 149 | 21.4% | 37% | 52% | -4.4% |
| total | 2087 | 10.9% | 49% | 61% | -1.5% |

Comparação dos métodos (total de todos os anos):

| método | n | ±10% | ±25% |
|---|---:|---:|---:|
| dfc | 2087 | 43% | 56% |
| dfc_lag | 2087 | 39% | 56% |
| fre | 2087 | 32% | 38% |
| hibrido | 2087 | 49% | 61% |

Por evento (fora da janela, 4460 datas): mediana do erro absoluto 34%; 44% dentro de ±25% e 60% de ±50%. 2009 não tem DFP (base começa em 2010) e 2025 tem DFC incompleto/defasado; FRE puro cai a zero depois de 2022.

**Decisão:** o método acerta o nível sem viés (viés mediano ~−1%), mas só cerca de metade dos ISIN-anos ficam em ±10% e ~60% em ±25%, e por evento o erro é grande. Serve como **`estimado`** (data registrada pela B3, valor inferido de total documentado), não como comprovado; não serve para nada que dependa do valor de um provento isolado. Regras propostas para o cenário pessimista: (i) sem crédito dos estimados (o que `sim.py` já faz com `event_scenario='pess'`); (ii) cenário intermediário relatado à parte com 50% do valor; (iii) marcadores sem total documentado e órfãos da brapi contam como afetados na métrica 14.4 mesmo sem crédito; (iv) JCP estimado tratado como bruto (DFC costuma registrar líquido, o que já puxa para baixo).

## 7. Saídas da bolsa (`saida`, `saida_papel`)

`saida`: uma linha por empresa que parou de negociar (último negócio em qualquer CODBDI até 10 pregões antes de 30/10/2026) ou com registro cancelado desde 2008. `saida_papel`: **uma linha por classe** ativa na saída (último negócio até 60 pregões antes do da empresa), com o seu próprio último preço e termos; é dela que `eventos_sim.carrega_para_sim` monta `delist`. Categorias da seção 3.6 (chaves de `EXIT`): SIT_EMISSOR FALENCIA/LIQUIDACAO primeiro; VOLUNTARIO e OPA (361/02) -> voluntario; INCORPORACAO -> incorporacao; MIGRACAO_RES60 -> migracao; DE_OFICIO -> oficio; extinção/liquidação pelo motivo; o resto -> outros.

Termos documentados (`documentos_saidas.csv`, rc5): OPA/incorporação em dinheiro -> valor creditado na liquidação (sem data: leilão + 2 pregões, marcado; OPA sem trava de preço); incorporação em ações -> `merger_shares` (relação, adquirente) no pregão seguinte ao último negócio, mais provento em dinheiro na data do caixa (mista); troca por BDR -> `merger_shares` no BDR, vendido a partir do pregão seguinte (seção 3.5); com opções, a padrão citada, senão a só em ações; falência -> regra da seção 3.6. **Trava de qualidade** das incorporações: (relação x fechamento do adquirente + dinheiro) / fechamento do alvo no último pregão; fora de ±15% ou confiança baixa -> termos aplicados no caso-base, saída `estimado` (cenários da seção 3.6 como sensibilidade).

| situação da classe | classes | empresas |
|---|---:|---:|
| cenario | 226 | 155 |
| suspenso | 102 | 45 |
| documentado | 55 | 46 |
| estimado | 2 | 2 |
| cancelado_negociando | 1 | 1 |

`documentado` = termos aplicados e aprovados na trava; `estimado` = termos aplicados, mas trava/confiança/opção falham; `cenario` = sem termos (seção 3.6: último preço −20% / último preço, ou zero na falência); `suspenso` = parou sem cancelamento (carregado pelo último preço).

Classes com termos aplicados (fora da janela):

| ticker | último negócio | tratamento | valor / relação | adquirente | trava | situação | nota |
|---|---|---|---|---|---:|---|---|
| FIBR3 | 2019-01-03 | merger_shares | 0.4611 + R$ 50.2 | BRSUZBACNOR0 | 1.014 | documentado | valor implícito / fechamento = 1.014 |
| MAGG3 | 2019-01-22 | cenario_3.6 |  |  |  | cenario | MAGG3: duas alternativas (R$19,85 + 0,1998 RHI Magnesita N.V., sem preço na base |
| MPLU3 | 2019-04-22 | dinheiro | R$ 26.84 |  |  | documentado | OPA: sem trava de preço (prêmio é normal) |
| SEDU3 | 2019-05-20 | dinheiro | R$ 24.55 |  |  | documentado | OPA: sem trava de preço (prêmio é normal) |
| ALSC3 | 2019-08-05 | merger_shares | 0.787808 | BRSSBRACNOR1 | 0.983 | documentado | valor implícito / fechamento = 0.983 |
| ELPL3 | 2019-11-26 | dinheiro | R$ 49.39 |  |  | documentado | OPA: sem trava de preço (prêmio é normal) |
| TIMP3 | 2020-10-09 | merger_shares | 1 | BRTIMSACNOR5 | 0.984 | documentado | valor implícito / fechamento = 0.984 |
| RLOG3 | 2021-03-05 | merger_shares | 0.253606 | BRCSANACNOR6 | 1.008 | documentado | valor implícito / fechamento = 1.008 |
| TIET11 | 2021-03-26 | merger_shares | 1 | BRAESBACNOR7 | 0.970 | documentado | valor implícito / fechamento = 0.970 |
| TIET4 | 2021-03-26 | merger_shares | 0.2 | BRAESBACNOR7 | 0.964 | documentado | valor implícito / fechamento = 0.964 |
| TIET3 | 2021-03-26 | merger_shares | 0.2 | BRAESBACNOR7 | 0.970 | documentado | valor implícito / fechamento = 0.970 |
| SMLS3 | 2021-06-04 | merger_shares | 0.6601 + R$ 5.11 | BRGOLLACNPR4 | 1.008 | documentado | SMLS3: opção 1 (base) da linha; opção 2 (R$18,51 + 0,1650 GOLL4) registrada; val |
| LINX3 | 2021-06-25 | merger_shares | 0.012673 + R$ 33.52 | BRSTOCBDR008 | 1.015 | documentado | valor implícito / fechamento = 1.015 |
| TESA3 | 2021-07-30 | merger_shares | 0.085885 | BRSLCEACNOR2 | 1.120 | documentado | TESA3: 0,08588495 SLCE3 + 3,32367074 LAND3 por ação (Fato Relevante de conclusão |
| HGTX3 | 2021-09-17 | merger_shares | 1.62511 + R$ 9.542 | BRSOMAACNOR3 | 0.998 | documentado | valor implícito / fechamento = 0.998 |
| IGTA3 | 2021-11-19 | merger_shares | 0.15964 | BRIGTICDAM16 | 1.007 | documentado | IGTA3: 0,15964 ON + 0,31929 PN = 0,15964 unit IGTI11 (1 ON + 2 PN); valor implíc |
| OMGE3 | 2021-12-23 | merger_shares | 2.26313 | BRMEGAACNOR9 | 0.969 | documentado | valor implícito / fechamento = 0.969 |
| LAME4 | 2022-01-21 | merger_shares | 0.188964 | BRAMERACNOR6 | 1.009 | documentado | valor implícito / fechamento = 1.009 |
| LAME3 | 2022-01-21 | merger_shares | 0.188964 | BRAMERACNOR6 | 0.998 | documentado | valor implícito / fechamento = 0.998 |
| GNDI3 | 2022-02-11 | merger_shares | 5.2436 + R$ 5.166 | BRHAPVACNOR4 | 1.009 | documentado | valor implícito / fechamento = 1.009 |
| POWE3 | 2022-03-11 | merger_shares | 0.189616 + R$ 7.97 | BRENEVACNOR8 | 0.940 | documentado | valor implícito / fechamento = 0.940 |
| MOSI3 | 2022-03-18 | merger_shares | 0.8 | BRBPANACNPR1 | 1.003 | documentado | valor implícito / fechamento = 1.003 |
| CESP6 | 2022-03-25 | merger_shares | 1.54411 + R$ 0.4 | BRAUREACNOR9 | 1.019 | documentado | CESP: 1,544114302635 ON VTRM/Auren + R$0,40 (0,022434625149 PN resgatáveis x R$1 |
| CESP3 | 2022-03-25 | merger_shares | 1.54411 + R$ 0.4 | BRAUREACNOR9 | 1.007 | documentado | CESP: 1,544114302635 ON VTRM/Auren + R$0,40 (0,022434625149 PN resgatáveis x R$1 |
| CESP5 | 2022-03-25 | merger_shares | 1.54411 + R$ 0.4 | BRAUREACNOR9 | 1.029 | documentado | CESP: 1,544114302635 ON VTRM/Auren + R$0,40 (0,022434625149 PN resgatáveis x R$1 |
| BIDI11 | 2022-06-17 | merger_shares | 0.5 | BRINBRBDR007 | 1.019 | documentado | Inter: alternativa padrão = BDRs INBR31 (cash-out com rateio registrado); valor  |
| BIDI4 | 2022-06-17 | merger_shares | 0.166667 | BRINBRBDR007 | 1.036 | documentado | Inter: alternativa padrão = BDRs INBR31 (cash-out com rateio registrado); valor  |
| BIDI3 | 2022-06-17 | merger_shares | 0.166667 | BRINBRBDR007 | 1.039 | documentado | Inter: alternativa padrão = BDRs INBR31 (cash-out com rateio registrado); valor  |
| LCAM3 | 2022-07-01 | merger_shares | 0.438844 | BRRENTACNOR4 | 0.965 | documentado | valor implícito / fechamento = 0.965 |
| BLUT4 | 2022-09-20 | cenario_3.6 |  |  |  | cenario | BLUT3/BLUT4: falência sem valor de saída (rc5: regra da seção 3.6 para falência) |
| BLUT3 | 2022-09-20 | cenario_3.6 |  |  |  | cenario | BLUT3/BLUT4: falência sem valor de saída (rc5: regra da seção 3.6 para falência) |
| SULA11 | 2022-12-23 | merger_shares | 0.765234 | BRRDORACNOR8 | 1.004 | documentado | valor implícito / fechamento = 1.004 |
| SULA4 | 2022-12-23 | merger_shares | 0.255078 | BRRDORACNOR8 | 0.976 | documentado | valor implícito / fechamento = 0.976 |
| SULA3 | 2022-12-23 | merger_shares | 0.255078 | BRRDORACNOR8 | 1.002 | documentado | valor implícito / fechamento = 1.002 |
| BRML3 | 2023-01-06 | merger_shares | 0.394 + R$ 1.629 | BRALSOACNOR5 | 0.994 | documentado | valor implícito / fechamento = 0.994 |
| DMMO3 | 2023-01-06 | cenario_3.6 |  |  |  | cenario | DMMO3: eleição entre ações da OPCO (não listada, sem preço) e resgate em dinheir |
| PARD3 | 2023-04-28 | merger_shares | 1.21 + R$ 2.15 | BRFLRYACNOR5 | 0.974 | documentado | valor implícito / fechamento = 0.974; data do dinheiro ausente: ex + 2 pregões |
| MODL3 | 2023-06-30 | merger_shares | 0.0273048 | BRXPBRBDR001 | 0.993 | documentado | MODL3: 0,027304790833 BDR XPBR31 por ação (via 1 PN XP Brasil); valor implícito  |
| BOAS3 | 2023-08-07 | dinheiro | R$ 8 |  |  | estimado | BOAS3: três opções de mesmo valor nominal (R$8,00); padrão não encontrado; valor |
| ENBR3 | 2023-08-21 | dinheiro | R$ 23.73 |  |  | documentado | liquidação ausente: leilão + 2 pregões (D+2); OPA: sem trava de preço (prêmio é  |
| BRPR3 | 2023-10-19 | dinheiro | R$ 115.2 |  |  | documentado | OPA: sem trava de preço (prêmio é normal) |
| SQIA3 | 2023-11-01 | dinheiro | R$ 27.19 |  |  | documentado | liquidação ausente: leilão + 2 pregões (D+2); OPA: sem trava de preço (prêmio é  |
| ENAT3 | 2024-07-31 | merger_shares | 0.809225 | BRRRRPACNOR5 | 1.012 | documentado | ENAT3: relação 0,809225 do documento (a brapi trazia 0,8050127); valor implícito |
| SOMA3 | 2024-07-31 | merger_shares | 0.121696 | BRAZZAACNOR9 | 1.032 | documentado | valor implícito / fechamento = 1.032 |
| CIEL3 | 2024-08-26 | dinheiro | R$ 5.82 |  |  | documentado | OPA: sem trava de preço (prêmio é normal) |
| APER3 | 2024-09-03 | dinheiro | R$ 46.47 |  |  | documentado | OPA: sem trava de preço (prêmio é normal) |
| AESB3 | 2024-10-31 | merger_shares | 0.686139 + R$ 1.15 | BRAUREACNOR9 | 1.009 | documentado | AESB3: opção (1) padrão citada na linha ('90% ações Auren + R$1,15 (PADRAO se nã |
| BRIT3 | 2024-12-04 | cenario_3.6 |  |  |  | cenario | BRIT3: relação não encontrada no documento (confiança baixa) |
| CLSA3 | 2025-04-01 | dinheiro | R$ 10.56 |  |  | estimado | CLSA3: três opções de mesmo valor (R$10,56); padrão não encontrado; valor docume |
| CRFB3 | 2025-05-30 | cenario_3.6 |  |  |  | cenario | CRFB3: classes de eleição A/B/C; relação final de B e C e opção padrão não encon |
| JBSS3 | 2025-06-06 | merger_shares | 0.5 | BRJBSSBDR002 | 1.002 | documentado | valor implícito / fechamento = 1.002; BDR fora do universo: as recebidas são ven |
| ELMD3 | 2025-06-12 | dinheiro | R$ 30.71 |  |  | documentado | OPA: sem trava de preço (prêmio é normal) |
| NTCO3 | 2025-07-01 | merger_shares | 1 | BRNATUACNOR6 | 0.944 | documentado | valor implícito / fechamento = 0.944 |
| BRFS3 | 2025-09-22 | merger_shares | 0.8521 | BRMBRFACNOR1 | 0.935 | documentado | valor implícito / fechamento = 0.935 |
| STBP3 | 2025-10-02 | dinheiro | R$ 13.6 |  |  | documentado | OPA: sem trava de preço (prêmio é normal) |
| SRNA3 | 2025-11-13 | dinheiro | R$ 12.63 |  |  | documentado | OPA: sem trava de preço (prêmio é normal) |
| ZAMP3 | 2025-12-02 | dinheiro | R$ 3.5 |  |  | documentado | OPA: sem trava de preço (prêmio é normal) |
| PORT3 | 2025-12-03 | dinheiro | R$ 18.53 |  |  | documentado | OPA: sem trava de preço (prêmio é normal) |
| PETZ3 | 2026-01-02 | merger_shares | 1 + R$ 0.7109 | BRAUAUACNOR1 | 1.043 | documentado | valor implícito / fechamento = 1.043 |
| BPAN4 | 2026-01-23 | cenario_3.6 |  |  |  | cenario | BPAN4: relação final (ajustes de dez/2025) não lida (rc5) |
| GOLL54 | 2026-03-27 | dinheiro | R$ 0.01145 |  |  | documentado | liquidação ausente: leilão + 2 pregões (D+2); OPA: sem trava de preço (prêmio é  |
| NEOE3 | 2026-05-04 | dinheiro | R$ 33.77 |  |  | documentado | OPA: sem trava de preço (prêmio é normal) |
| RSID3 | 2026-05-18 | suspenso |  |  |  | suspenso | RSID3: suspensão do registro pela CVM, não é saída (rc5: carregado como suspenso |
| NGRD3 | 2026-07-13 | dinheiro | R$ 33.82 |  |  | documentado | OPA: sem trava de preço (prêmio é normal) |
| SHOW3 | 2026-09-01 | dinheiro | R$ 6.02 |  |  | documentado | OPA: sem trava de preço (prêmio é normal) |

**Sem termos documentados (cenários da seção 3.6, listados):** Blue Tech (BLUT3/BLUT4, falência sem valor de saída); Atacadão (CRFB3: relação final das classes de eleição B e C e opção padrão não encontradas); Banco Pan (BPAN4: relação final não lida); Magnesita (MAGG3: duas alternativas, a em dinheiro 1,67x abaixo do fechamento, a outra em ações RHI sem preço); Dommo (DMMO3: eleição entre ações de OPCO não listada e resgate, sem padrão); Brisanet (BRIT3: relação ausente). Rossi (RSID3): suspensão do registro pela CVM, **não é saída** (suspenso, seção 3.6).

Casos apontados pela pesquisa: CESP (CESP3/5/6, confiança baixa; valor implícito ~4,3x o fechamento, a mesma inconsistência que a pesquisa viu como 0,23) -> `estimado`; AES Brasil: opção 1 padrão (0,9 x 0,762376 Auren + R$1,15) passa na trava (1,009), a opção 3 em dinheiro (0,70) fica só registrada; Focus (POWE3): total 0,94, dentro da trava (a parte em ações sozinha explica pouco do preço); Magnesita: cenário. Boa Vista e Clear Sale: opções de mesmo valor nominal sem padrão -> valor em dinheiro como `estimado`. Terra Santa (SLCE3 + LAND3) -> `estimado` (formatação duvidosa da relação de LAND3). Units sem linha própria (ex.: MODL11) usam a relação por ação x composição da unit -> `estimado`.

Gol: a série nova GOLL54 (ISIN `BRGOLLA01PR5`, tipo A01, negociou de 2025-06-12 a 2026-03-27) não entrava em `papel` (só ISINs ACN/CDA); agora séries A0x com classe de ação e >= 60 pregões entram e são ligadas pelo código do emissor (Gol = CVM 19569). A troca GOLL4 -> GOLL54 não tem relação documentada (razão de preço 3,95): `convert` não reconciliado. A OPA das PN (R$0,01145) é creditada na liquidação do leilão (19/02/2026 + 2 pregões), embora o papel tenha negociado até 27/03/2026 (resgate posterior nos mesmos termos). O mesmo critério trouxe AZUL53/AZUL54 (Azul).

(0 classes com termos e último negócio dentro da janela omitidas.)

## 8. Cobertura (métrica 14.4, universo líquido aproximado)

Meses-posição jun/2018–out/2026 com `sessoes_neg_252` ≥ 200 e `vol_medio_63` ≥ R$ 2 mi. Situação, em ordem de precedência: `nao_reconciliado_qtd` (teve desde jun/2018 `split_unknown` ou troca de ISIN sem relação), `estimado_qtd` (desdobramento estimado antes), `estimado_caixa` (provento estimado no mês, inclusive marcador sem valor), `comprovado` (só comprovados no mês), `sem_evento`. Afetados = as três primeiras.

| situação | meses-posição | % | listado c/ brapi | listado s/ brapi | deslistado |
|---|---:|---:|---:|---:|---:|
| sem_evento | 14.639 | 78.4% | 10.872 | 453 | 3.314 |
| comprovado | 3.178 | 17.0% | 2.973 | 6 | 199 |
| estimado_caixa | 520 | 2.8% | 118 | 7 | 395 |
| estimado_qtd | 187 | 1.0% | 93 | 34 | 60 |
| nao_reconciliado_qtd | 143 | 0.8% | 120 | 15 | 8 |
| imputado | 0 | 0.0% | 0 | 0 | 0 |

Fração afetada por ano (média dos meses):

| ano | posições/mês | afetados | dos quais listado s/ brapi | deslistado |
|---|---:|---:|---:|---:|
| 2018 | 140 | 4.2% | 0.0% | 3.5% |
| 2019 | 153 | 6.1% | 0.0% | 4.6% |
| 2020 | 174 | 5.4% | 0.0% | 3.5% |
| 2021 | 200 | 5.6% | 0.0% | 3.8% |
| 2022 | 216 | 3.9% | 0.3% | 2.6% |
| 2023 | 210 | 4.1% | 0.6% | 1.7% |
| 2024 | 195 | 4.2% | 0.4% | 1.8% |
| 2025 | 180 | 3.8% | 0.6% | 1.2% |
| 2026 | 174 | 3.7% | 0.6% | 0.3% |

No último mês, 183 ISINs líquidos; 9 sem brapi. A lacuna residual por situação está nas colunas: o que é `listado s/ brapi` cai se a brapi for baixada para esses tickers; o que é `deslistado` não tem essa saída (só FRE/IPE/fato relevante). `listado c/ brapi` afetado vem de eventos que a própria brapi não traz (ex.: bonificações ITSA 2022, KLBN 2024, POMO 2024; cisões ITUB/XP 2021 e VAMO 2024).

## 9. Termos documentados por pesquisa e uso como sinal

`base/documentos_eventos.csv` (chave `evento.id`; os ids são estáveis entre execuções pela tabela `id_registro`) e `base/documentos_saidas.csv` (chave `cd_cvm`, senão ISIN/ticker) são lidos se existirem; arquivo ausente, vazio, com colunas faltando ou linhas malformadas não interrompe o build (testado). Cada linha fica em `documento_ingestao`; cada valor aplicado leva `doc_ref` = arquivo:linha. Relações em texto livre são lidas ('0,18 ação por ação', '1 BDR para cada 43,3128 ações'). Arquivos nesta execução: eventos documentos_eventos.csv 53 linhas; documentos_eventos_2.csv 33 linhas; saídas 58 linhas.

| arquivo | resultado | linhas |
|---|---|---:|
| documentos_eventos.csv | aplicado_comprovado | 37 |
| documentos_eventos.csv | aplicado_estimado | 2 |
| documentos_eventos.csv | descartado | 10 |
| documentos_eventos.csv | sem_termos_substituido | 4 |
| documentos_eventos_2.csv | aplicado_comprovado | 23 |
| documentos_eventos_2.csv | aplicado_estimado | 5 |
| documentos_eventos_2.csv | descartado | 1 |
| documentos_eventos_2.csv | invalido | 3 |
| documentos_eventos_2.csv | segmento_isin | 1 |
| documentos_saidas.csv | aplicado_documentado | 55 |
| documentos_saidas.csv | aplicado_estimado | 2 |
| documentos_saidas.csv | sem_termos_cenario | 7 |
| documentos_saidas.csv | sem_termos_falencia | 1 |
| documentos_saidas.csv | sem_termos_suspenso | 1 |
| segmentos | segmentado | 1 |

Linhas de evento não aplicadas (fora da janela) e `sem_evento` de confiança baixa: o candidato só é descartado se o papel **não** for a classe da empresa no universo naquela data (papel líquido de maior volume da empresa no fim de mês anterior); caso contrário fica `nao_reconciliado` (`mantido_baixa_universo`).

| linha | id | resultado | detalhe |
|---|---|---|---|
| 36 | 16377 | descartado | sem_evento |
| 38 | 10515 | descartado | sem_evento |
| 42 | 15253 | sem_termos_substituido | aplicada documentos_eventos_2.csv:30 |
| 44 | 756 | sem_termos_substituido | aplicada documentos_eventos_2.csv:7 |
| 45 | 758 | sem_termos_substituido | aplicada documentos_eventos_2.csv:21 |
| 46 | 2731 | sem_termos_substituido | aplicada documentos_eventos_2.csv:9 |
| 47 | 2732 | descartado | sem_evento |
| 48 | 11123 | descartado | sem_evento |
| 49 | 11118 | descartado | sem_evento |
| 50 | 5307 | descartado | sem_evento |
| 51 | 5309 | descartado | sem_evento |
| 52 | 12201 | descartado | sem_evento |
| 53 | 14133 | descartado | sem_evento |
| 54 | 14135 | descartado | sem_evento |
| 2 | 9954 | segmento_isin | ISIN com dois emissores: ver segmenta() |
| 4 | 18554 | invalido | fator ausente |
| 5 | 10448 | descartado | sem_evento |
| 7 | 756 | invalido | fator ausente |
| 21 | 758 | invalido | relação ou papel recebido ausente |

Os dois arquivos (`documentos_eventos*.csv`, em ordem de nome) são lidos juntos. Um id em mais de uma linha só é aplicado uma vez: linhas sem termos cedem à que tem termos (`sem_termos_substituido`), termos iguais viram `duplicado`, e termos divergentes não são aplicados (`conflito`; nesta execução: nenhum). Coluna `linha` acima: posição no seu arquivo (ver `documento_ingestao.arquivo`).

`uso_sinal` (proventos com usar=1): 9.815 com valor por ação documentado (brapi ou documento), utilizável em sinal a partir de `sinal_disponivel_em` (brapi `approved`, senão a data-ex); 3.730 estimativas agregadas com `uso_sinal=0` (só contabilidade da carteira; sinais usam DFC caixa pago). A brapi é lida por inteiro a cada execução: 256 tickers nesta base; papéis recém-cobertos passam de estimativa agregada a comprovado sem mudança de código.

## 10. Decisões (rc5), perguntas em aberto e ambiguidades da especificação

Decisões do coordenador incorporadas (rc5):

- **Data do FRE:** o registro da B3 vale como data-ex quando é a primeira mudança de DISMES com marcador de quantidade e razão de preço em ±15% da documentada, até **180 dias** depois da aprovação (337 casos); depois disso, `estimado` (18). A defasagem fica na `nota`.
- **Dois documentos** (brapi e FRE) com a mesma razão + DISMES na data documentada + marcador = `comprovado` mesmo com o preço fora de ±15%; c5=0 e o motivo na `nota` (5 casos; ex.: IRBR3 2023-01-25, 30:1).
- **Termos de pesquisa:** fator + data da B3 + preço em ±15%, ou dois documentos -> split comprovado; cisão -> `inkind`; redução de capital/dividendo extraordinário -> provento; `sem_evento` -> candidato com usar=0; saídas: `valor_documentado` creditado na liquidação, `merger_shares` com relação, adquirente e dinheiro, e a data documentada como sessão de saída quando não há DT_CANCEL; confiança baixa -> `estimado`.
- **Saídas documentadas:** OPA em dinheiro na liquidação (leilão + 2 pregões se faltar); incorporação em ações/mista/BDR por `merger_shares` (+ dinheiro); opção padrão citada, senão a só em ações; trava de ±15% no valor implícito das incorporações (não nas OPAs); confiança baixa -> `estimado`; termos por classe (`saida_papel`); Rossi suspenso; Blue Tech, Atacadão B/C e Banco Pan sem termos (cenários).
- **`sem_evento` de confiança baixa** só descarta o candidato fora da classe negociada do universo.
- **Segundo arquivo de eventos** (`documentos_eventos_2.csv`): lido junto, um id aplicado uma vez, conflitos não aplicados. JSLG3 2020: ISIN separado por data (dois emissores), sem evento de quantidade; GOLL4 -> GOLL54: `convert` 1:1 com alerta de diluição; LIGT3 2021: grupamento + desdobramento líquido 1:1, descartado; SYNE3 2021-12-20: R$8,19/ação em dinheiro (confirma o valor da brapi), o salto maior é movimento de mercado. Continuam sem termos ou de baixa confiança: SHUL4 2021, ATOM3 2022 e 2024, JFEN3 2023 (fator inferido da contagem de ações, estimado), RCSL4 2023 (presumido, estimado), AZUL53 2026-02-19 (estimado).
- **brapi atualizada** é lida sem mudança de código; **`uso_sinal`** separa valores documentados (sinal) de estimativas agregadas (só contabilidade).

Perguntas e ambiguidades restantes:

1. **Dois documentos com preço muito diferente** (seção 4): a regra aceita discrepâncias acima de 20%; pode valer um limite (ex.: 50%) além do qual o caso vai para revisão.
2. **Documento sem salto de preço** (ex.: grupamento 100:1 + desdobramento 1:100 do Itaú em 2011, só o primeiro na brapi): uso a razão composta do FRE; fator líquido 1 fica registrado com usar=0.
3. **`split_unknown` sem prazo.** A regra bloqueia compras até o fim; na métrica 14.4 conto o papel como afetado desde o evento (a partir de jun/2018). Vários são eventos reais que a brapi não traz; reconciliar com fato relevante (PDF do IPE, não baixado) reduz a exposição.
4. **Marcadores ESPECI.** A especificação cita ED/EJ/EB; os dados também têm EG (grupamento), EX (diversos), ER (rendimento/restituição), EC (cisão), ES (subscrição), ATZ e combinações, e o marcador persiste depois do evento. A compatibilidade adotada está na seção 4.
5. **Direitos de subscrição** sem relação documentada: o simulador precisa de `ratio`; ficaram usar=0. Cisões (marcador C, brapi CIS RED CAP) e espécie sem papel/relação documentados ficam `split_unknown`.
6. **Incorporação paga em ações sem relação documentada:** a especificação manda usar termos documentados; sem eles ficou a saída da seção 3.6. Relação implícita nos preços não foi usada como documento.
7. **Estimativa agregada** usa totais conhecidos só depois (DFP do ano, FRE): é reconstrução do que o acionista recebeu, não sinal; não entra em decisão. Confirmar que isso é aceitável para `estimado`.
8. **Universo da cobertura** é aproximado (por ISIN, sem a regra de 3 DFP nem a classe de maior volume) e não inclui a correção por IPCA do volume mínimo.
9. **Sem vínculo / baixa confiança** em `papel` estão concentrados em empresas extintas antes de 2012 (Unibanco, Telemar, Brasil Telecom, VCP); conferir manualmente antes de rodar a janela.

## 11. rc6: momento do caixa e valores estimados

Revisão externa: o caixa dos proventos estimados entrava em K^op numa data presumida (ex + 27 dias nos 1.497 estimados por total agregado usados em jun/2018–out/2026, ex + 30 dias em 22 linhas da brapi sem data de pagamento), antes de o pagamento ser conhecido; esse caixa financiava compras e alimentava a reserva. Além disso, valores estimados muito errados (QGEP3 2019 = 246% do preço; ENAT3 2020 = 201%, 2022 = 192%, 2021 e 2023 ≈ 33%; SMLS3 2021 = 16%; BRFS3 2025 = 11%; CPLE6 2021 = 11%) e 195 proventos com pagamento antes da data-ex.

**Regra A (data de pagamento):** (1) data documentada (brapi `pay_date`; FRE `dt_pagamento` do total que originou a estimativa; liquidação documentada; pesquisa em `base/documentos_pagamento.csv`, com link), válida se não for anterior à data-ex documentada (FRE: e até 400 dias depois); se a data-ex registrada pela B3 vier depois (sem negócio), o crédito é na data-ex. (2) Sem data documentada: **data-limite**: DFC do ano Y -> último pregão do período do DFC; demais -> último pregão do exercício social seguinte ao da data-ex. (3) A data presumida antiga fica em `pay_presumido`. Coluna `pagamento` ∈ {documentado, data_limite}; `status` (valor) não muda. `eventos_sim.carrega_para_sim(..., momento_pagamento='data_limite'|'presumido')` (base | sensibilidade otimista) e `credito_estimado` = estimado ou data-limite, por evento.

**Eventos de caixa com usar_no_sim=1, jun/2018–out/2026, por `pagamento` e `status`:**

| pagamento | comprovado | estimado | total |
|---|---:|---:|---:|
| documentado | 5.361 | 576 | 5.937 |
| data_limite | 26 | 935 | 961 |

Por origem: agregado DFC data_limite 933; agregado FRE documentado 539; brapi data_limite 26; brapi documentado 5.384; documento data_limite 2; documento documentado 14.

**As 22 linhas da brapi sem data de pagamento** (pesquisa WebSearch/WebFetch em RI, notícias com os termos oficiais e agregadores; sem Firecrawl nem rad.cvm.gov.br; links em `documentos_pagamento.csv`): 4 documentadas (RAPT3 e RAPT4 2019-05-07: pagamento 2019-05-15, RI da Randon; VALE3 2019-12-27: JCP suspenso depois de Brumadinho e pago em 2020-08-07, formulário 6-K da Vale na SEC); 3 com prazo documentado (ROMI3 2020-03-24: 'até o final do exercício social de 2021', igual à data-limite); 12 pesquisadas sem data (GGBR4 2020-12-22 e EGIE3 2026-08-21: 'data a ser informada'; KEPL3 2021-10-13: restituição de capital sujeita à oposição de credores; HYPE3 x3, EUCA4 x3, CSMG3 x3: agregadores repetem a data-com); 6 não pesquisadas (BRSR3 2018, ARML3 x2, RIAA3 x3). Todas as não documentadas vão para a data-limite (fim do exercício seguinte).

**195 proventos com pagamento antes da data-ex (base rc5)**, por causa (toda a base 2008–2026; 19 no período de desenvolvimento):

| causa | n | tratamento rc6 |
|---|---:|---|
| brapi `pay_date` = data-com (erro do dado) | 95 | data inválida: data-limite, marcada; a data antiga fica em `pay_presumido` |
| brapi `pay_date` num dia sem pregão entre a data-com e a data-ex (erro do dado) | 23 | idem |
| data-ex deslocada: o papel não negociou entre a data-ex documentada e o pagamento (pagamento documentado é válido) | 76 | crédito na data-ex registrada (nada entra em K^op antes do direito) |
| documento: liquidação em dinheiro (POWE3/Focus 2022) antes da data-ex convencional (pregão seguinte ao último negócio) | 1 | idem, crédito na data-ex |

Depois da rc6: 0 proventos com pagamento antes da data-ex.

**Causas dos valores estimados errados (corrigidas em `eventos_caixa.py`):**

1. **Ações em circulação (`acoes_em`)**: para cada data de aprovação do capital no FRE valia a primeira linha lida, de qualquer tipo; para QGEP/Enauta (cd 22365) era a de um aumento isolado de 10,4 mi de ações, não os 265,8 mi da versão mais recente (25x; QGEP3 2019, ENAT3 2020–2023). Linhas 'Emitido/Subscrito' de aumentos também viravam o total (BNBR3 2024: 12,3 mi em vez de 98,7 mi). Agora: só o tipo de maior prioridade que a empresa informa, a versão mais recente por data, a composição do capital do DFP/ITR 2020+ como leitura adicional, escala x1000 da composição corrigida, reconciliação da seção 3.4 (fora de [0,67; 1,5] sem evento: descartada, salvo nova base confirmada) e desdobramentos/grupamentos registrados entre a referência e a data (FESA 2024 4x, BIDI 2019 6x). Contadores: 4995 leituras de composição com escala corrigida, 425 corrigidas na sequência, 94 leituras já com desdobramento pendente, 654 novas bases, 485 descartadas.
2. **Linhas do FRE duplicadas entre versões**: a view `v_dividendos_unico` traz a mesma distribuição de novo quando uma versão posterior muda a data de pagamento (Copel 2019: JCP com pagamento 2020-06-29 e 2020-09-30), contada duas vezes; ou a versão nova reescreve o valor (QGEP 2018). Agora só a versão mais recente do FRE para cada exercício (22135 linhas de versões antigas fora).
3. **Linhas com a mesma chave na versão sobrescreviam-se** (dois JCP da Copel 2020 com a mesma data): agora somadas (335).
4. **Total por classe x total**: 98 grupos em que o FRE repete o montante total em ON e PN (Gerdau 2009, Metalúrgica Gerdau 2019, BTG, Tietê, Moderna); com N_on/N_pn fora de [0,9; 1,1], o montante é dividido pelo total de ações.
5. **Escala do montante do FRE**: 60 exercícios com total ~1000x o DFC pago no ano ou no seguinte ficam de fora (o híbrido usa o DFC).
6. **DFC**: sinal correto (todas as linhas <= 0); escopo: o período agora é o do próprio DFP (dt_ini–dt_fim, 352 DFPs não civis ou parciais), não o ano civil; a data-limite é o fim desse período.

**Trava de plausibilidade dos valores estimados** (todas as estimativas agregadas, não só as listadas): valor por evento > 15% do fechamento anterior, ou soma estimada do ISIN no ano > 30% do fechamento médio -> não creditado (usar_no_sim=0, `credito_bloqueado`=1, motivo na nota; o simulador recebe o evento com valor zero e o mês-posição conta como afetado na 14.4). Limiares conferidos com os comprovados: no universo líquido, 40 de 4.152 comprovados passam de 10% do preço (reduções de capital, incorporações em dinheiro, dividendos extraordinários reais), 19 passam de 15%; os limiares não cortariam proventos ordinários. Removidos: 91 eventos pela regra por evento e 13 pela anual (de 3834 estimativas candidatas, 2008–2026); no período de desenvolvimento, 26.

| ticker | data-ex | valor/ação | % do fechamento | regra | origem |
|---|---|---:|---:|---|---|
| CTSA4 | 2022-05-02 | 15,9 | 1382,9% | evento | dfc:2022 |
| CTSA3 | 2022-05-02 | 15,9 | 864,3% | evento | dfc:2022 |
| CTSA3 | 2020-07-02 | 6,065 | 88,9% | evento | dfc:2020 |
| CTSA4 | 2020-07-02 | 6,065 | 85,4% | evento | dfc:2020 |
| BALM4 | 2025-12-18 | 2,08 | 39,7% | ano | dfc:2025 |
| BALM4 | 2025-10-03 | 2,08 | 39,7% | ano | dfc:2025 |
| BALM4 | 2025-05-07 | 2,08 | 39,7% | ano | dfc:2025 |
| BMKS3 | 2025-12-30 | 44,02 | 33,2% | ano | dfc:2025 |
| BMKS3 | 2025-11-26 | 44,02 | 33,2% | ano | dfc:2025 |
| BMKS3 | 2025-05-02 | 44,02 | 33,2% | ano | dfc:2025 |
| BALM3 | 2025-12-18 | 2,08 | 32,3% | ano | dfc:2025 |
| BALM3 | 2025-10-03 | 2,08 | 32,3% | ano | dfc:2025 |

**Universo líquido** (ISIN-mês com `sessoes_neg_252` >= 200 e `vol_medio_63` >= R$ 2 mi, jun/2018–out/2026): antes (rc5) 303 estimados de 4.453 proventos e **16,2%** da soma do rendimento por evento (valor / fechamento anterior); agora 303 de 4.455 e **8,0%**. Maiores estimados restantes: BRPR3 2023-04-05 27,1%, SCAR3 2025-12-03 25,8%, CPLE6 2021-04-30 11,6%, BRFS3 2025-09-19 11,4%, QGEP3 2019-04-22 9,6%.

**Data do crédito − data presumida (dias)**, proventos com `pay_presumido` (usar_no_sim=1, jun/2018–out/2026): n 1504, mín -27, p10 -16, mediana 75, p90 259, máx 733, < 0: 380.

- DFC: n 933, mín -24, p10 -7, mediana 176, p90 275, máx 339, < 0: 126
- FRE: n 539, mín -27, p10 -19, mediana 3, p90 85, máx 153, < 0: 249
- brapi: n 29, mín -22, p10 194, mediana 518, p90 657, máx 733, < 0: 2
- doc: n 3, mín -13, p10 -13, mediana -13, p90 -13, máx -13, < 0: 3

Negativos: estimativas do FRE cuja data documentada vem antes de ex + 27 dias (o FRE documenta o pagamento; a data presumida era mais tarde).

**Simulador (`qmodv3/sim.py`)**: proveniência do caixa estimado por conta (K^op, K^res, K^lib) e D^rec estimado, pro rata (débitos levam a fração estimada da conta; CDI mantém as frações; transferências levam a fração ao destino), sem mudar nenhum número do motor (`Params.rastreio_caixa`); `Sim.caixa_estimado()` relata créditos estimados, razão para aportes e para os proventos, compras financiadas por caixa estimado (ordinárias e extras) e a fração máxima e média de caixa estimado + D^rec estimado em W. `event_scenario`: base, '50' (estimados a 50%) e pess. Testes: `tests/test_caixa_estimado.py` (6 casos à mão e 360 pares de simulações com rastreio ligado/desligado).

**Em aberto (rc6):** VALE3 2019-12-27 (JCP com pagamento suspenso; a data-limite de dez/2020 só vale se tiver sido pago em 2020); a convenção 'liquidação + 2 pregões' da seção 3.6 continua como `documentado` (1 caso); `pit.acoes_circulacao` tem os mesmos problemas de escala x1000 da composição (EMAE, ETER, MERC, BMIN: N 1000x abaixo ou acima), não corrigidos aqui (pit.py fora do escopo); PN de várias classes usam o N total de PN.


## 12. rc6: correções antes da etapa 0

Achadas pelos meses extremos da EW (`relatorio_benchmarks.md`, achado A2) e pela sensibilidade B12, antes de qualquer resultado de estratégia. Fontes: RI, avisos e editais da B3, fatos relevantes reproduzidos pela MarketScreener e notícias que citam os termos oficiais (WebSearch/WebFetch; sem Firecrawl nem rad.cvm.gov.br); cada link está no CSV da linha. Também conferido: a incorporação mista (FIBR3 -> SUZB3, 2019: 0,4611 SUZB3 + R$ 50,20) entrega o dinheiro pelo próprio `merger_shares` nos dois motores (`qmodv3/sim.py`, `etapa0/motor.py`) e nos benchmarks, uma vez só (a linha de dinheiro da base não vai como provento). Depois das correções, a varredura de todas as empresas-mês da EW com |r| > 50%% (`relatorio_benchmarks.md`, seção 5; `benchmarks_resultado.json`, chave `extremos`) não achou outro evento a corrigir: 135 empresas-mês, todas movimento de preço do COTAHIST (127 sem evento no mês; 8 com evento conferido e coerente com o preço); nenhuma ficou não resolvida.

**PCAR3 ago/2023 (GPA: entrega do Éxito).** Termos: 1 BDR EXCO32 (= 4 ações ON do Éxito) por ação PCAR3; data-com 22/08/2023, ex 23/08/2023, crédito 25/08/2023. Salto de abertura 13,27 / 1º fechamento do EXCO32 14,35 = 0,925. Fonte: https://analisa.genialinvestimentos.com.br/acoes/pao-de-acucar/gpa-pcar3-caiu-66-mas-voce-nao-deve-entrar-em-panico-entenda ; https://www.suno.com.br/noticias/?p=446419 ; https://www.moneytimes.com.br/acao-do-gpa-pcar3-desaba-26-com-spin-off-do-exito/ ; https://www.marketscreener.com/quote/stock/ALMACENES-EXITO-S-A-9059185/news/Almacenes-Exito-S-A-Fato-Relevante-44683331/. Correção: linha `documentos_eventos_2.csv:32` (cisao_em_acoes, EXCO32/BREXCOBDR000): a espécie estimada de 1 VALE3 (destino desconhecido da brapi 'REST CAP ACOES'; a relação 1 estava certa) sai e entra a espécie comprovada em BDR; o BDR está no COTAHIST (CODBDI 35) e fica fora do universo (vendido a partir do pregão seguinte, seção 3.5).
- base: evento 18125 inkind 2023-08-23 relação 1 VALE3, estimado, usar_no_sim=0, documentos_eventos_2.csv:32
- base: evento 19326 inkind 2023-08-23 relação 1 EXCO32, comprovado, usar_no_sim=1, documentos_eventos_2.csv:32

**CESP3/5/6 mar/2022 (incorporação pela VTRM/Auren).** Termos: 1,544114302635 ON VTRM (AURE3) + 0,022434625149 PN resgatáveis a R$ 17,829582502256 (= R$ 0,40) por ação CESP, qualquer classe; último pregão 25/03/2022, AURE3 desde 28/03/2022, dinheiro em 30/03/2022. Valor implícito / fechamento: 1,007 (CESP3), 1,029 (CESP5), 1,019 (CESP6). Fonte: https://www.marketscreener.com/quote/stock/CESP-PRF-B-6492818/news/CESP-Companhia-Energetica-de-Sao-Paulo-Material-Fact-Final-Approval-of-Corporate-Reorganization-39845738/ ; https://analisa.genialinvestimentos.com.br/acoes/auren/cesp-empresa-anuncia-cronograma-da-incorporacao-societaria. Correção: `documentos_saidas.csv:21`: relação 6,567904669174 -> 1,544114302635 e confiança baixa -> alta (Fato Relevante). A relação antiga era a de antes do grupamento das ações da VTRM (as duas relações, ON e PN, divididas por 4,2535). Saída `documentado` (era estimada, valor implícito 4,2x o fechamento). O dinheiro de R$ 0,40 chega só no merger_shares (eventos_sim), não também como provento.
- base: saída CESP3 2022-03-28 merger_shares relação 1.544114303 + R$ 0.4 (implícito/fechamento 1.007), documentado, documentos_saidas.csv:21
- base: saída CESP5 2022-03-28 merger_shares relação 1.544114303 + R$ 0.4 (implícito/fechamento 1.029), documentado, documentos_saidas.csv:21
- base: saída CESP6 2022-03-28 merger_shares relação 1.544114303 + R$ 0.4 (implícito/fechamento 1.019), documentado, documentos_saidas.csv:21

**BRPR3 abr/2023 (1ª redução de capital).** Termos: R$ 109,897567887586 em dinheiro por ação (pagamento até 19/04/2023) + 1 cota do FII BRPR Corporate Offices (BROF11) por ação, entregue em 05/04/2023 (data-base 04/04, ex 05/04); BROF11 fechou R$ 63,52 no 1º pregão. Fonte: https://marketscreener.com/quote/stock/BR-PROPERTIES-S-A-6500847/news/BR-Properties-S-A-Notice-to-Shareholders-Capital-Reduction-43351968 ; https://investnews.com.br/financas/primeiro-fii-da-br-properties-estreia-com-queda-de-40-na-b3/amp/. Correção: `documentos_eventos.csv:31`: dinheiro R$ 110 (notícia) -> 109,897567887586 (aviso), data-com 04/04/2023; `documentos_pagamento.csv`: prazo 19/04/2023 (antes: data-limite 02/01/2025). A parte em cotas não estava na base e o FII não está em `precos.sqlite` (FIIs descartados): `documentos_eventos_2.csv:33` credita o equivalente em dinheiro pelo 1º fechamento do BROF11 (R$ 63,52), **estimado** (valor inferido; cenários 50% e zero da seção 3.5).
- base: evento 3523 div 2023-04-05 pagamento 2023-04-19 valor 63.52, estimado, usar_no_sim=1, documentos_eventos_2.csv:33
- base: evento 19288 div 2023-04-05 pagamento 2023-04-19 valor 109.898, comprovado, usar_no_sim=1, documentos_eventos.csv:31

**BRPR3 ago/2023 (2ª redução de capital + grupamento 25:1), −82%.** Termos: R$ 63,0532989423996 por ação de antes do grupamento (R$ 732 mi / 11.610.812 ações), data-base 30/08/2023, ex 31/08/2023, restituído em 14/09/2023; grupamento 25:1 no mesmo dia. (76,44 − 63,05) × 25 = 334,7 contra abertura 325,03. Fonte: https://financenews.com.br/2023/08/br-properties-brpr3-grupamento-de-acoes-passa-a-ser-efetivo-a-partir-desta-quinta-31/ ; https://investnews.com.br/negocios/br-properties-aprova-reducao-de-capital-de-r-732-mi-e-grupamento-de-acoes/amp/ ; https://www.b3.com.br/data/files/F8/50/14/9B/FA8AA8102F9819A8AC094EA8/Edital%20de%20OPA%20Cancelamento%20BRP%20_v%20final_.pdf. Correção: o dinheiro estava na linha do grupamento (`documentos_eventos.csv:32`, tipo grupamento), cujo `dinheiro_por_acao` o leitor não aplica (agora o ingestor avisa); nova linha `documentos_eventos_2.csv:34` (reducao_capital_dinheiro), comprovado, pagamento documentado 14/09/2023. Aplicado antes do grupamento (ordem da seção 3.5). Mês: −82% -> −6%.
- base: evento 3525 div 2023-08-31 pagamento 2023-09-14 valor 63.0533, comprovado, usar_no_sim=1, documentos_eventos_2.csv:34
- base: evento 3526 split 2023-08-31 fator 0.04, comprovado, usar_no_sim=1, documentos_eventos.csv:32

**BRPR3 out/2023 (OPA de cancelamento), −82%.** Termos: OPA a R$ 114,06 (15/09/2023) atualizado pela Selic: R$ 115,16 no leilão de 16/10/2023, liquidação 18/10/2023 (edital B3). Fechamentos do COTAHIST: 630,00 (29/09/2023), 410,01 (02/10), 165,01 (04/10), 128,00 (18/10). Fonte: https://www.b3.com.br/data/files/F8/50/14/9B/FA8AA8102F9819A8AC094EA8/Edital%20de%20OPA%20Cancelamento%20BRP%20_v%20final_.pdf. Correção: nenhuma: termos comprovados; a queda é do preço (17.205 ações em circulação, poucos negócios) convergindo ao preço da OPA. Movimento real de preço.
- base: saída BRPR3 2023-10-18 dinheiro valor 115.16, documentado, documentos_saidas.csv:33

**TESA3 ago/2021 (SLC + Terra Santa Propriedades Agrícolas), B12.** Termos: 0,08588495 SLCE3 (incorporação de ações) + 3,32367074 LAND3 (redução de capital) por ação TESA3; início de negociação 02/08/2021, crédito 04/08/2021; valor implícito / fechamento 1,120. Fonte: https://www.marketscreener.com/quote/stock/TERRA-SANTA-AGRO-S-A-31816209/news/Terra-Santa-Agro-S-A-Material-Fact-Conclusion-of-the-Combination-of-Business-of-SLC-Agr-cola-an-36039322/. Correção: `documentos_saidas.csv:13`: Fato Relevante de conclusão confirma '3.32367074 shares of TS Agro' (a notícia trazia '3.323.67074'); `eventos_docs.INTERPRETA[20354]` deixa de forçar `estimado`: saída documentada, espécie e incorporação comprovadas (mesma relação).
- base: saída TESA3 2021-08-02 merger_shares relação 0.08588495 (implícito/fechamento 1.120), documentado, documentos_saidas.csv:13

**VAMO3 dez/2024 (cisão da Automob), B12.** Termos: 1,15136366 AMOB3 por ação VAMO3 de 13/12/2024; AMOB3 desde 16/12/2024. Fonte: https://www.analisedeacoes.com/noticias/automob-amob3-estreia-na-b3-apos-fusao-com-a-vamos-vamo3/ ; https://financenews.com.br/2024/12/acoes-da-automob-amob3-serao-negociadas-na-b3-a-partir-desta-segunda-16/. Correção: `documentos_eventos.csv:37`: segunda fonte independente com a mesma relação: comprovado (seção 3.5, critério 5).
- base: evento 19320 inkind 2024-12-16 relação 1.15136366 AMOB3, comprovado, usar_no_sim=1, documentos_eventos.csv:37

**BBRK3 set/2018 (grupamento 10:1), B12.** Termos: 10 ações -> 1 (FRE, aprovação 16/08/2018, e comunicado de 17/07/2018); ex 18/09/2018. Abertura 3,25 / (0,30 × 10) = 1,08; o fechamento (3,72, +24%) é a máxima do dia. Fonte: https://www.moneytimes.com.br/brasil-brokers-ira-agrupar-acoes-na-proporcao-de-10-para-1/ ; FRE 2018 (dados abertos da CVM, já na base). Correção: código: `eventos_docs._evento` aceita como segundo documento o fator do FRE que `eventos_qtd` registrou na nota ('FRE documenta fator X') quando ele concorda com a linha; o grupamento fica comprovado. Só este evento muda.
- base: evento 1803 split 2018-09-18 fator 0.1, comprovado, usar_no_sim=1, documentos_eventos.csv:2

**JBDU4 ago/2021 (desdobramento), B12: não resolvido.** Termos: FRE: fator 4; Bloomberg Línea: 'três ações novas por uma' (= 1 -> 4); lista de proventos da Acionista: 'Cada ação vira 3 ações', ex 27/08/2021. Razão fechamento / véspera: JBDU4 0,289, JBDU3 0,272 (fator 4: 0,25; fator 3: 0,333); as máximas do dia (2,05 e 3,55) são +28% sobre o fator 4, como no título da notícia. Fonte: https://www.bloomberglinea.com.br/2021/08/27/centenaria-jb-duarte-criadora-do-oleo-maria-vira-blue-tech-solutions-acoes-sobem-28/ ; https://acionista.com.br/wp-content/uploads/2021/08/PROVENTOS_18.08.2021.01.pdf. Correção: mantido **estimado** com fator 4 (documentos em conflito, nenhum documento oficial encontrado); a materialidade da seção 14.4 se aplica. JBDU3 segue comprovado pelo FRE e pelo preço (±15%).
- base: evento 9811 split 2021-08-27 fator 4, estimado, usar_no_sim=1, documentos_eventos.csv:35

