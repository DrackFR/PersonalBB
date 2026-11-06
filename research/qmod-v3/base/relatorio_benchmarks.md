# Benchmarks da seção 14.3 (desenvolvimento, jun/2018 – out/2026)

Código: `qmodv3/benchmarks.py` (só biblioteca padrão). Testes: `tests_benchmarks/`. Resultado bruto (séries mensais, contagens, extremos): `base/benchmarks_resultado.json`. Especificação 3.0-rc6 (`trava.checa_liberacao`: SHA-256 `df08dbe0…5b70`, o do registro). Definição fixada no registro em "Fixado depois do registro da rc6 e antes de qualquer resultado".

```
python3 -I qmodv3/benchmarks.py rodar base/benchmarks_resultado.json     # ~28 s
python3 -I tests_benchmarks/test_benchmarks.py                          # sintéticos, 19/19
python3 -I tests_benchmarks/test_real_ew.py                             # base real, 3 fins de mês × 3 empresas
python3 -I tests_benchmarks/test_futuro_benchmarks.py                   # invariância ao futuro, 3 pares + controle
```

Estes números são comparadores num período já observado no backtest da v2.1. **Nenhuma simulação de estratégia foi rodada** (nem da etapa 0 nem da v3). **Revisão de 03/11/2026 (rc6, antes da etapa 0):** a base de eventos foi corrigida nos casos achados pelos extremos desta EW (seção 5 e `relatorio_eventos.md`, seção 12), o carregador passou a entregar o dinheiro das incorporações mistas no próprio `merger_shares` (achado A1, resolvido também nos dois motores) e os benchmarks foram refeitos; os números abaixo são os novos. A especificação e o registro não mudaram.

## 1. Definições

**Calendário e fluxos.** Os 101 fins de mês de `pit.fins_de_mes("2018-06-29", "2026-10-30")`, os mesmos de `etapa0/motor.py` (`ParamsV21.inicio`, `fim`, `aporte`; o teste `calendario_igual_ao_motor` lê os três valores do código do motor). Aporte de R$ 1.000 em cada fim de mês, inclusive o primeiro e o último, patrimônio inicial zero: $W_0 = C$, $W_{t+1} = W_t(1+r_{t+1}) + C$. São 100 retornos mensais (jul/2018 a out/2026).

**Igual-ponderada point-in-time (EW).** Em cada fim de mês $t$, as empresas com `incluida` em `pit.universo(t)`, peso $1/n$, cada uma pelo instrumento negociado em $t$ (`Membro.instrumento`: a classe ou unit de maior volume no CODBDI 02 nos 63 pregões, regra P7 da camada PIT; units próprias pela regra P4). Retorno total de uma unidade de valor do fechamento de $t$ ao do fim de mês seguinte $t_1$:

- eventos com data-ex em $(t, t_1]$, no primeiro pregão a partir da data-ex, na ordem da seção 3.5 (proventos e direitos por ação de antes do evento de quantidade; espécie; desdobramentos, grupamentos e bonificações; trocas de código e incorporações) e, depois deles, as saídas do dia;
- desdobramento, grupamento, bonificação: quantidade × fator;
- dividendo e JCP: valor por ação de `pit.eventos` (`eventos_sim.carrega_para_sim`), JCP × 0,85; valor com status diferente de comprovado × 1 (base), 0,5 ou 0; os estimados retirados pela trava de plausibilidade chegam com valor zero; reinvestido no fechamento da data-ex no próprio papel (sem negócio no dia, no último preço, marcado);
- espécie: ações recebidas pela relação, mantidas até $t_1$ pelo preço delas;
- troca de código: a posição passa ao novo ISIN pela relação;
- incorporação em ações: ações da incorporadora pela relação documentada **mais o dinheiro por ação** de `saida_papel.dinheiro` (ver 2, B6), que rende CDI até $t_1$; os eventos da incorporadora no resto do mês também se aplicam;
- saída da bolsa (`pit.saidas`, uma por classe): valor documentado, ou o último preço × fração do cenário-base da seção 3.6 (voluntário, incorporação, migração e outros: 100%; falência, liquidação, extinção, de ofício: 0); o dinheiro rende o CDI dos dias úteis bancários em [saída, $t_1$);
- suspensa: último preço (qualquer CODBDI);
- empresa-mês que cruza evento de quantidade não reconciliado (`split_unknown`, ou troca de código `nao_reconciliado`) fica fora da média e é contada;
- sem custos e sem impostos.

**Ponderada por valor de mercado (Cap).** O mesmo painel, com pesos ∝ `pit.mc(cd, t)["mc"]` em $t$. Fora: valor de mercado `nao_identificado` (contadas); as `hipotese` entram e são contadas.

**Ibovespa e IDIV.** Nível no fim de mês (`pit.ibov`; IDIV da tabela `idiv` de `macro.sqlite`). Os dois são índices de retorno total da B3 (proventos reinvestidos na carteira teórica). Nenhum fim de mês do período sem nível próprio (0 marcados).

**CDI.** $\prod(1+\text{taxa})$ dos dias úteis bancários em $[t, t_1)$ (`pit.cdi_taxas`, regra P18 e seção 9.1: o saldo do fim do pregão $t$ rende até $t_1$).

**Exposição (D) e mistura estática.** `benchmark_exposicao(ew, cdi, frac)`: $r^D_t = f_{t-1}\,r^{EW}_t + (1-f_{t-1})\,r^{CDI}_t$, com $f_{t-1}$ a fração em ações da estratégia no fim do mês anterior. `mistura_estatica`: $\bar f$ fixo (a média de $f_{t_0} \dots f_{t_{n-1}}$, ou um valor dado), rebalanceado todo mês. Testadas só com frações sintéticas; dependem da série de uma estratégia, que não foi rodada.

**Métricas** (`metricas`, definições do relatório da v2.1, `bt/out/relatorio.md` e `bt/src/analysis.py`):

- TWR mensal $r_t = NAV^-_t/NAV^+_{t-1} - 1$, com $NAV^+_t = W_t$ e $NAV^-_t = W_t - C_t$;
- CAGR $= (\prod(1+r_t))^{12/n} - 1$;
- volatilidade $\sigma(r_t)\sqrt{12}$ (desvio-padrão amostral, $n-1$, como o pandas da v2.1);
- Sharpe $= \overline{(r_t - r^{CDI}_t)}/\sigma(r_t)\cdot\sqrt{12}$;
- queda máxima sobre $\prod(1+r_t)$, com base 1 antes do 1º mês;
- TIR do investidor: aportes de $t_0$ a $t_{n-1}$ e $NAV^-$ em $t_n$, mensal, anualizada (bisseção, como na v2.1). É a mesma TIR de incluir o último aporte e $W^+$ final;
- patrimônio final: $NAV^-$ no último fim de mês (100 aportes, R$ 100.000), como na v2.1; $W^+$ = esse valor + R$ 1.000 também é relatado (`patrimonio_final_pos_aporte`);
- excesso contra um benchmark: média de $r_t - r^b_t$ × 12 e $t = \bar d/(s_d/\sqrt n)$ (`excesso`, com erro de acompanhamento e taxa de acerto).

`metricas_motor(log, cdi)` monta a mesma série a partir de `Motor.log`. **No motor, W do log é depois do aporte**: `_fim_de_mes` faz `K += aporte` e grava `W = self.W()` antes das execuções do próprio fim de mês (`execucao='fechamento_t'`). Então $NAV^+_t = W_t$, $NAV^-_t = W_t - \text{aporte}_t$, e o custo das ordens executadas no fechamento de $t$ entra no retorno do mês seguinte (na v2.1 o `nav_after` era gravado depois das compras; diferença de no máximo 0,1% do valor comprado no mês). `fracao_acoes_motor(log)` = $(W - K - D^{rec})/W$ do log, isto é, antes das compras do mês; para D, a fração depois das execuções do fim de mês seria mais fiel, e o motor não a grava.

Toda função de desempenho chama `trava.checa_janela` com o intervalo; um intervalo que cruza jul/2012–mai/2018 levanta `AmostraReservada` (testado).

## 2. Escolhas de interpretação

| # | Ponto | Escolha | Motivo |
|---|---|---|---|
| B1 | Units | O instrumento é o ISIN do universo; os eventos da unit são os do próprio ISIN no carregador, que já deriva o valor pela composição quando não há valor próprio (`relatorio_eventos.md`) | Seção 3.4: "proventos e eventos de uma unit seguem as ações que a compõem, salvo valor documentado" |
| B2 | Reinvestimento | No fechamento da data-ex, no mesmo papel; sem negócio no dia, no último preço (marcado; 0 casos no período) | Convenção de índice de retorno total |
| B3 | Cenário de valor | Multiplica proventos e direitos com status ≠ comprovado, como `etapa0/motor.py` | Seção 3.5 |
| B4 | Cenário de momento | Sem efeito por construção: o provento é reinvestido na data-ex e a data de pagamento não entra. Rodado assim mesmo (`PIT(momento_pagamento="presumido")`, efetivo): resultado idêntico ao da data-limite | — |
| B5 | Eventos fora de pregão | Primeiro pregão a partir da data-ex; janela $(t, t_1]$ pela data-ex do calendário | Seção 3.5, "Datas e ordem" |
| B6 | Dinheiro das incorporações | O dinheiro por ação vem do próprio evento `merger_shares` (`cash` de `pit.eventos`, via `eventos_sim.carrega_para_sim`); a linha de dinheiro da base (rótulo `*_DINHEIRO`) não chega como provento. Creditado na data-ex e em CDI até $t_1$. `saida_papel.dinheiro` só confere (flag `dinheiro_difere_saida_papel`, 0 casos). Antes de 03/11 o dinheiro entrava duas vezes (como provento e por `saida_papel.dinheiro`) | Seção 3.6 ("as ações e o dinheiro da relação de troca"). Ver o achado A1 |
| B7 | IDIV | `pit` não tem acessor; lido da tabela `idiv` pela conexão `db_macro` de pit (`FontePIT.idiv`), com a trava chamada pelo benchmark | Brief: todo acesso via pit |
| B8 | Instrumento já extinto em $t$ | O universo usa janelas de 252/63 pregões e mantém por alguns meses o papel que já saiu. Troca de código com data-ex até $t$ e sem negócio depois dela: segue o novo ISIN (41 empresas-mês). Incorporação (63) ou saída da bolsa (41) até $t$: fora da média do mês, contadas | Seção 3.2: séries ligadas pelo ISIN. Depois de incorporada ou cancelada, a empresa não tem papel para manter; o retorno do evento já entrou no mês em que aconteceu |
| B9 | Papel recebido sem preço | Preço do papel de origem / relação até o 1º negócio (marcado; 0 casos no fim de mês) | Igual ao motor |
| B10 | Cap | Peso pelo `mc` de `pit.mc` (ON + PN, sem units), mesmo quando o instrumento é a unit | Seção 3.4 |
| B11 | Queda máxima | Base 1 antes do 1º mês. O código da v2.1 tomava o pico a partir do 1º mês; os dois coincidem quando o 1º retorno é positivo, como aqui em todas as séries (jul/2018) | Definição do relatório da v2.1, "sobre o índice $\prod(1+r)$" |
| B12 | Sensibilidade "sem qtd. estimada" | Empresa-mês com desdobramento, espécie, incorporação ou troca com relação ≠ 1 de status estimado fora da média: 1 empresa-mês depois das correções de 03/11 (JBDU4 ago/2021; eram 6: PCAR3, CESP6, TESA3, VAMO3, BBRK3 e JBDU4). **Definida depois de ver os extremos do caso-base** (A2); não é o caso-base. As trocas de código estimadas com relação 1 não entram, porque só o ISIN muda | Seção 14.4 (meses-posição afetados por evento de quantidade estimado) |

## 3. Contagens (EW, caso-base)

**Membros por fim de mês** (`incluida` em $U_t$; os do fim de mês $t$ formam a carteira do mês seguinte): mínimo 127, média 168,9, máximo 202. Na média: mínimo 127, média 167,9, máximo 199.

| Ano | Meses | Membros | Na média |
|---|---:|---:|---:|
| 2018 | 7 | 131,6 | 131,6 |
| 2019 | 12 | 144,5 | 143,6 |
| 2020 | 12 | 159,2 | 159,0 |
| 2021 | 12 | 170,8 | 169,2 |
| 2022 | 12 | 184,2 | 182,8 |
| 2023 | 12 | 192,9 | 191,4 |
| 2024 | 12 | 186,3 | 185,6 |
| 2025 | 12 | 171,2 | 169,4 |
| 2026 | 9 | 162,7 | 161,8 |

**Empresas-mês** (16.894 no total, de 100 meses):

| Contagem | Empresas-mês |
|---|---:|
| Fora da média: incorporada antes de $t$ | 63 |
| Fora da média: saída da bolsa antes de $t$ | 41 |
| Fora da média: evento de quantidade não reconciliado no mês | 1 |
| Na média: troca de código antes de $t$ (segue o novo ISIN) | 41 |
| Com provento reinvestido | 2.965 |
| Com evento estimado (provento, direito ou quantidade) | 286 |
| Com evento de quantidade estimado (B12) | 1 |
| Desdobramento, grupamento ou bonificação | 139 |
| Troca de código no mês | 28 |
| Incorporação em ações no mês | 27 (1 sem dinheiro informado: JBSS3, só BDR) |
| Distribuição em espécie | 8 |
| **Saída da bolsa no mês** | **17** (14 com valor documentado, 3 pelo cenário-base) |
| Sem negócio em $t$ (preço de entrada = último) | 17 |
| Sem negócio em $t_1$ (avaliada pelo último preço) | 24 |

**Cap:** 6 empresas-mês fora por valor de mercado não identificado; 721 empresas-mês (4,3%) sob hipótese de preço igual por ação, dentro da média. Nenhuma sem valor de mercado.

## 4. Métricas (100 meses, jul/2018 – out/2026, R$ 1.000 por mês)

| Benchmark | CAGR (TWR) | Volatilidade | Sharpe (vs CDI) | Queda máxima | TIR do investidor | Patrimônio final (NAV⁻) | Excesso vs EW (a.a.) | t |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| EW PIT (base) | 6,82% | 26,1% | 0,047 | −40,4% | 0,76% | R$ 103.236 | — | — |
| EW PIT (estimados 50%) | 6,64% | 26,1% | 0,040 | −40,4% | 0,61% | R$ 102.613 | −0,17% | −6,64 |
| EW PIT (estimados zero) | 6,46% | 26,1% | 0,034 | −40,4% | 0,47% | R$ 101.995 | −0,34% | −6,64 |
| EW PIT (pagamento presumido) | 6,82% | 26,1% | 0,047 | −40,4% | 0,76% | R$ 103.236 | 0,00% | — |
| EW PIT (sem qtd. estimada) | 6,78% | 26,1% | 0,045 | −40,4% | 0,73% | R$ 103.128 | −0,03% | −1,00 |
| Cap PIT (base) | 10,81% | 21,1% | 0,172 | −36,7% | 8,76% | R$ 145.292 | 2,40% | 0,76 |
| Ibovespa | 10,56% | 21,4% | 0,162 | −37,0% | 9,11% | R$ 147.547 | 2,24% | 0,64 |
| IDIV | 14,50% | 19,2% | 0,338 | −31,2% | 11,98% | R$ 167.027 | 5,29% | 1,24 |
| CDI | 9,37% | 1,2% | 0,000 | 0,0% | 11,19% | R$ 161.377 | −1,22% | −0,13 |

**Mudança desde a versão anterior** (EW 7,38%, Cap 11,07%): só com o carregador corrigido (dinheiro das incorporações mistas contado uma vez), EW 7,17% e Cap 10,93%; com as correções de eventos de 03/11, EW 6,82% e Cap 10,81%. As que mais pesam: PCAR3 ago/2023 (+238% -> −6,1%; a PCAR3 pesa também na Cap), CESP6 mar/2022 (+364% -> +10,1%) e BRPR3 ago/2023 (−83% -> −6,2%).

Investido: R$ 100.000 até o último fim de mês exclusive (R$ 101.000 com o aporte de 30/10/2026; $W^+$ = NAV⁻ + R$ 1.000). A TIR da EW (0,8%) fica muito abaixo do CAGR (6,8%) porque as maiores quedas vieram com o patrimônio já grande (2024 e out/2026). O t de −6,64 dos cenários de valor só diz que a diferença é sempre do mesmo sinal (os estimados só somam).

**Retorno por ano civil (TWR, %; 2018 de jul a dez, 2026 de jan a out):**

| Ano | EW | Cap | Ibovespa | IDIV | CDI |
|---|---:|---:|---:|---:|---:|
| 2018 | 24,4 | 22,4 | 20,8 | 24,5 | 3,1 |
| 2019 | 59,9 | 35,1 | 31,9 | 45,2 | 6,0 |
| 2020 | −2,7 | 1,9 | 2,9 | −1,0 | 2,8 |
| 2021 | −8,0 | −10,5 | −12,1 | −6,4 | 4,4 |
| 2022 | −12,0 | 2,3 | 5,0 | 12,6 | 12,4 |
| 2023 | 25,5 | 24,8 | 22,0 | 26,8 | 13,1 |
| 2024 | −23,1 | −9,5 | −10,4 | −2,6 | 10,9 |
| 2025 | 39,7 | 32,0 | 34,0 | 30,0 | 14,3 |
| 2026 | −18,0 | 2,2 | 4,2 | 2,0 | 11,8 |

Conferências de ordem de grandeza: Ibovespa de jul/2018 +8,9% e anos de 2019–2024 a até 0,4 p.p. dos publicados (calculados aqui entre os últimos pregões de cada ano, pelo nível da brapi); a Cap fica perto do Ibovespa, como se espera de uma carteira por valor de mercado do mesmo mercado; a EW, de empresas menores em média, oscila mais (volatilidade 26% contra 21%). Out/2026: EW −16,3%, Ibovespa −9,9%. A queda de ~14% do Ibovespa e do IDIV em 26/10/2026, apontada no `relatorio_macro.md` como evento real ou artefato, aparece também nos preços do COTAHIST (fonte independente da brapi), o que reforça que é real; ela domina o último mês de todas as séries de ações.

## 5. Achados

**A1. Dinheiro das incorporações mistas (resolvido em 03/11).** `eventos_sim.carrega_para_sim` entrega o dinheiro da relação de troca no próprio `merger_shares` (`cash`, `cash_pay`, `cash_status`) e tira da lista de proventos a linha de dinheiro correspondente; `qmodv3/sim.py` (alienação da parte em dinheiro com custo proporcional, IR do mês, caixa em D^rec até a data documentada) e `etapa0/motor.py` (a receber até a data documentada) o creditam. Conferência direta, sem estratégia, com os dados reais da FIBR3 (1.000 ações; 0,4611 SUZB3 + R$ 50,20; ex 04/01/2019; crédito 14/01/2019): `sim.py` fica com 461 SUZB3, D^rec de 50.200 de 04/01 a 11/01 e K^op +50.200 em 14/01 (mais R$ 3,76 da fração); o motor fica com 461,1 SUZB3 e K +50.200,63 em 14/01 (50.200 + CDI do dia sobre o saldo anterior); nenhum provento de R$ 50,20 na lista. Os benchmarks leem o dinheiro do evento (FIBR3 jan/2019: caixa 0,746 = 50,20/67,60 × CDI, uma vez só).

**A2. Extremos com problema na base de eventos (corrigidos em 03/11; termos, fontes e correções em `relatorio_eventos.md`, seção 12):**

- **PCAR3, ago/2023 (+238% -> −6,1%):** a entrega do Éxito foi 1 BDR EXCO32 (4 ações) por ação PCAR3, ex 23/08/2023, não 1 VALE3. Espécie comprovada em EXCO32 (no COTAHIST, CODBDI 35).
- **CESP3/5/6, mar/2022 (CESP6 +364% -> +10,1%):** relação 1,544114302635 AURE3 + R$ 0,40 (Fato Relevante de 23/03/2022); a 6,5679 era a de antes do grupamento da VTRM. Saída documentada (valor implícito/fechamento 1,02).
- **BRPR3, ago/2023 (−83% -> −6,2%):** faltava a restituição de capital de R$ 63,0532989423996 por ação de antes do grupamento 25:1 do mesmo dia (paga em 14/09/2023). Em abr/2023 faltava a parte em cotas do FII BROF11 (1 por ação), agora crédito estimado pelo 1º fechamento (R$ 63,52); o dinheiro passou a R$ 109,8976, com prazo 19/04/2023.
- **BRPR3, out/2023 (−82%):** sem erro: OPA documentada a R$ 115,16 (liquidação 18/10/2023) e o preço do COTAHIST caiu de 630,00 (29/09) a 128,00 (18/10). Movimento real de preço.
- **B12:** TESA3 (Fato Relevante confirma 3,32367074 LAND3), VAMO3 (segunda fonte) e BBRK3 (FRE + comunicado) passaram a comprovados; **JBDU4** (fator 4 do FRE contra "cada ação vira 3 ações" de uma lista de proventos) continua **estimado**, não resolvido.

**Varredura de |r| > 50% depois das correções** (EW caso-base; `extremos` em `benchmarks_resultado.json`, agora com os eventos e as saídas do mês; antes o critério era r > 100% ou r < −60%): **135 empresas-mês**. Classes: **127** movimento real de preço sem evento no mês (em nenhuma há mudança de DISMES com marcador de evento sem evento na base; só AZUL4 mai/2023 e HAPV3 nov/2025 têm `ATZ`, sem efeito econômico); **8** movimento real de preço com o evento do mês conferido e coerente com o preço; **0** não resolvidas. Eventos corrigidos agora que estavam acima de 50%: 3 (PCAR3 ago/2023, CESP6 mar/2022, BRPR3 ago/2023), que saíram da lista. Fechamentos do COTAHIST pelo instrumento do universo (`pit.preco`; data entre parênteses quando o último negócio é anterior):

| Mês | Papel | r | Fech. t | Fech. t1 | Eventos no mês | Classe |
|---|---|---:|---:|---:|---|---|
| 2018-10 | BBRK3 | +58,4% | 3,75 | 5,94 | — | preço (sem evento) |
| 2018-10 | CMIG4 | +54,1% | 7,16 | 11,03 | — | preço (sem evento) |
| 2018-10 | ELET3 | +51,5% | 15,51 | 23,50 | — | preço (sem evento) |
| 2018-10 | EVEN3 | +57,0% | 3,05 | 4,79 | — | preço (sem evento) |
| 2018-10 | GOLL4 | +66,5% | 11,05 | 18,40 | — | preço (sem evento) |
| 2018-10 | JSLG3 | +58,1% | 4,32 | 6,83 | — | preço (sem evento) |
| 2018-10 | LINX3 | +56,6% | 16,37 | 25,64 | — | preço (sem evento) |
| 2019-01 | ELET3 | +54,4% | 24,23 | 37,40 | — | preço (sem evento) |
| 2019-05 | BPAN4 | +140,3% | 3,39 | 8,05 | 28/05 jcp estimado 0,07594 | preço; evento conferido: JCP estimado de R$ 0,076 (2% do preço): não explica o mês |
| 2019-07 | HBOR3 | +51,0% | 1,47 | 2,22 | — | preço (sem evento) |
| 2019-07 | VVAR3 | +52,3% | 5,07 | 7,72 | — | preço (sem evento) |
| 2019-08 | PMAM3 | +82,6% | 22,99 | 41,99 | — | preço (sem evento) |
| 2019-11 | POSI3 | +76,2% | 4,20 | 7,40 | — | preço (sem evento) |
| 2019-12 | DMMO3 | -71,8% | 10,40 | 2,93 | — | preço (sem evento) |
| 2020-03 | AALR3 | -52,3% | 18,85 | 9,00 | — | preço (sem evento) |
| 2020-03 | AMAR3 | -66,5% | 13,72 | 4,60 | — | preço (sem evento) |
| 2020-03 | AZUL4 | -60,5% | 44,44 | 17,55 | — | preço (sem evento) |
| 2020-03 | BPAC11 | -50,8% | 67,56 | 33,24 | — | preço (sem evento) |
| 2020-03 | CVCB3 | -56,9% | 25,73 | 11,10 | — | preço (sem evento) |
| 2020-03 | CYRE3 | -52,6% | 29,83 | 14,13 | — | preço (sem evento) |
| 2020-03 | DMMO3 | -52,3% | 1,30 | 0,62 | — | preço (sem evento) |
| 2020-03 | EVEN3 | -57,4% | 14,34 | 6,11 | — | preço (sem evento) |
| 2020-03 | GOLL4 | -55,6% | 25,60 | 11,37 | — | preço (sem evento) |
| 2020-03 | GUAR3 | -60,3% | 27,50 | 10,91 | — | preço (sem evento) |
| 2020-03 | IRBR3 | -70,9% | 33,25 | 9,68 | — | preço (sem evento) |
| 2020-03 | JFEN3 | -52,4% | 5,67 | 2,70 | — | preço (sem evento) |
| 2020-03 | JHSF3 | -50,1% | 7,01 | 3,50 | — | preço (sem evento) |
| 2020-03 | JSLG3 | -53,3% | 27,72 | 12,95 | — | preço (sem evento) |
| 2020-03 | LCAM3 | -50,4% | 21,16 | 10,49 | — | preço (sem evento) |
| 2020-03 | LIGT3 | -55,5% | 21,69 | 9,65 | — | preço (sem evento) |
| 2020-03 | LLIS3 | -61,1% | 15,18 | 5,91 | — | preço (sem evento) |
| 2020-03 | LPSB3 | -52,5% | 7,48 | 3,55 | — | preço (sem evento) |
| 2020-03 | MEAL3 | -64,9% | 7,80 | 2,74 | — | preço (sem evento) |
| 2020-03 | MILS3 | -55,0% | 8,57 | 3,86 | — | preço (sem evento) |
| 2020-03 | MOVI3 | -55,1% | 18,00 | 8,09 | — | preço (sem evento) |
| 2020-03 | PRIO3 | -57,6% | 39,40 | 16,70 | — | preço (sem evento) |
| 2020-03 | PTBL3 | -56,3% | 5,10 | 2,23 | — | preço (sem evento) |
| 2020-03 | RAPT4 | -53,3% | 11,68 | 5,45 | — | preço (sem evento) |
| 2020-03 | SGPS3 | -58,5% | 11,74 | 4,87 | — | preço (sem evento) |
| 2020-03 | SHOW3 | -52,6% | 4,22 | 2,00 | — | preço (sem evento) |
| 2020-03 | SMLS3 | -62,3% | 32,78 | 12,35 | — | preço (sem evento) |
| 2020-03 | TCSA3 | -50,7% | 1,50 | 0,74 | — | preço (sem evento) |
| 2020-03 | VVAR3 | -61,8% | 13,81 | 5,28 | — | preço (sem evento) |
| 2020-04 | BEEF3 | +54,2% | 7,95 | 12,26 | — | preço (sem evento) |
| 2020-04 | BTOW3 | +52,6% | 48,00 | 73,25 | — | preço (sem evento) |
| 2020-04 | DMMO3 | +141,9% | 0,62 | 1,50 | — | preço (sem evento) |
| 2020-04 | RAPT4 | +56,0% | 5,45 | 8,50 | — | preço (sem evento) |
| 2020-04 | VVAR3 | +73,9% | 5,28 | 9,18 | — | preço (sem evento) |
| 2020-05 | PRIO3 | +51,5% | 20,45 | 30,98 | — | preço (sem evento) |
| 2020-06 | BPAC11 | +56,6% | 48,84 | 76,50 | — | preço (sem evento) |
| 2020-06 | BPAN4 | +57,1% | 5,60 | 8,80 | — | preço (sem evento) |
| 2020-06 | DIRR3 | +64,3% | 9,57 | 15,72 | — | preço (sem evento) |
| 2020-06 | EVEN3 | +56,7% | 7,06 | 11,06 | — | preço (sem evento) |
| 2020-06 | GOLL4 | +54,2% | 12,03 | 18,55 | — | preço (sem evento) |
| 2020-06 | HBOR3 | +62,1% | 1,82 | 2,95 | — | preço (sem evento) |
| 2020-06 | RCSL4 | +64,1% | 1,31 | 2,15 | — | preço (sem evento) |
| 2020-06 | TCSA3 | +68,1% | 0,75 | 12,61 | 05/06 split comprovado 0,1 | preço; evento conferido: grupamento 10:1 comprovado (abertura 10,16 sobre 1,00 da véspera) |
| 2020-11 | AZUL4 | +68,6% | 22,55 | 38,02 | — | preço (sem evento) |
| 2020-11 | PRIO3 | +60,2% | 31,32 | 50,17 | — | preço (sem evento) |
| 2020-11 | TASA4 | +90,3% | 7,53 | 14,33 | — | preço (sem evento) |
| 2021-02 | ROMI3 | +68,8% | 15,88 | 26,80 | — | preço (sem evento) |
| 2021-03 | POSI3 | +53,3% | 4,50 | 6,90 | — | preço (sem evento) |
| 2021-03 | TPIS3 | +52,9% | 1,70 | 2,60 | — | preço (sem evento) |
| 2021-04 | AGRO3 | +51,6% | 22,72 | 34,45 | — | preço (sem evento) |
| 2021-04 | BPAN4 | +67,3% | 10,99 | 18,39 | — | preço (sem evento) |
| 2021-04 | HGTX3 | +71,1% | 16,09 | 27,42 | 30/04 div estimado 0,1049 | preço; evento conferido: dividendo estimado de R$ 0,105 (0,6%): não explica o mês |
| 2021-04 | PMAM3 | +101,2% | 9,16 | 18,43 | — | preço (sem evento) |
| 2021-04 | POSI3 | +62,8% | 6,90 | 11,23 | — | preço (sem evento) |
| 2021-04 | TPIS3 | +57,7% | 2,60 | 4,10 | — | preço (sem evento) |
| 2021-04 | WIZS3 | +64,2% | 7,53 | 11,50 | 16/04 div comprovado 0,5175; 16/04 div comprovado 0,09133 | preço; evento conferido: dividendos comprovados (R$ 0,61): não explicam o mês |
| 2021-06 | BBRK3 | +55,5% | 1,73 | 2,69 | — | preço (sem evento) |
| 2021-12 | AZEV4 | +53,2% | 2,84 | 4,35 | — | preço (sem evento) |
| 2022-01 | DMMO3 | +107,7% | 0,52 | 1,08 | — | preço (sem evento) |
| 2022-03 | BOAS3 | +65,7% | 5,16 | 8,55 | — | preço (sem evento) |
| 2022-08 | MGLU3 | +65,5% | 2,58 | 4,27 | — | preço (sem evento) |
| 2022-08 | POSI3 | +73,2% | 6,86 | 11,88 | — | preço (sem evento) |
| 2022-12 | GFSA3 | +60,2% | 6,18 | 9,90 | — | preço (sem evento) |
| 2023-01 | AMER3 | -81,9% | 9,65 | 1,75 | — | preço (sem evento) |
| 2023-01 | MGLU3 | +61,7% | 2,74 | 4,43 | — | preço (sem evento) |
| 2023-02 | AMAR3 | -54,3% | 1,38 | 0,63 | — | preço (sem evento) |
| 2023-03 | AZUL4 | +68,7% | 7,13 | 12,03 | — | preço (sem evento) |
| 2023-03 | PDGR3 | -57,3% | 0,10 | 4,27 | 06/03 split comprovado 0,01 | preço; evento conferido: grupamento 100:1 comprovado (abertura 8,40 sobre 0,09) |
| 2023-05 | AZUL4 | +55,2% | 10,86 | 16,85 | — | preço (sem evento) |
| 2023-05 | CEAB3 | +65,5% | 2,78 | 4,60 | — | preço (sem evento) |
| 2023-05 | DXCO3 | +50,3% | 5,89 | 8,85 | — | preço (sem evento) |
| 2023-05 | YDUQ3 | +73,3% | 8,12 | 14,07 | — | preço (sem evento) |
| 2023-06 | GOLL4 | +58,3% | 8,32 | 13,17 | — | preço (sem evento) |
| 2023-06 | GUAR3 | +66,0% | 4,65 | 7,72 | — | preço (sem evento) |
| 2023-06 | LIGT3 | +111,1% | 4,50 | 9,50 | — | preço (sem evento) |
| 2023-06 | MBLY3 | +61,2% | 2,81 | 4,53 | — | preço (sem evento) |
| 2023-08 | AALR3 | -66,8% | 24,15 | 8,01 | — | preço (sem evento) |
| 2023-09 | BRPR3 | +75,0% | 360,00 | 630,00 | — | preço (sem evento) |
| 2023-09 | VIIA3 | -50,4% | 1,27 | 0,63 | 20/09 convert estimado 1 BHIA3 | preço; evento conferido: troca de código VIIA3 -> BHIA3 1:1 (estimada, preço 0,75 -> 0,77); queda antes, em 14/09 (1,11 -> 0,77) |
| 2023-10 | BRPR3 | -81,6% | 630,00 | 131,17 (19/10) | saída 18/10 R$ 115,16 | preço; evento conferido: OPA documentada R$ 115,16 em 18/10 (edital B3); fechamento 128,00 em 18/10 |
| 2023-11 | AMAR3 | +54,2% | 2,51 | 3,87 | — | preço (sem evento) |
| 2023-11 | ANIM3 | +52,7% | 2,60 | 3,97 | — | preço (sem evento) |
| 2023-11 | CEAB3 | +57,6% | 5,16 | 8,13 | — | preço (sem evento) |
| 2023-11 | MGLU3 | +51,9% | 1,33 | 2,02 | — | preço (sem evento) |
| 2023-11 | MRFG3 | +50,5% | 6,46 | 9,72 | — | preço (sem evento) |
| 2023-11 | SBFG3 | +56,3% | 7,00 | 10,94 | — | preço (sem evento) |
| 2023-12 | GFSA3 | +59,1% | 6,55 | 10,42 | — | preço (sem evento) |
| 2024-01 | GOLL4 | -68,5% | 8,97 | 2,83 | — | preço (sem evento) |
| 2024-02 | SYNE3 | +69,6% | 4,60 | 7,80 | — | preço (sem evento) |
| 2024-04 | CLSA3 | +50,3% | 5,19 | 7,80 | — | preço (sem evento) |
| 2024-06 | AMBP3 | +59,9% | 8,07 | 12,90 | — | preço (sem evento) |
| 2024-07 | AMBP3 | +291,9% | 12,90 | 50,55 | — | preço (sem evento) |
| 2024-08 | IFCM3 | -58,8% | 0,34 | 0,14 | — | preço (sem evento) |
| 2024-08 | IRBR3 | +65,1% | 29,31 | 48,38 | — | preço (sem evento) |
| 2024-08 | QUAL3 | +51,3% | 1,50 | 2,27 | — | preço (sem evento) |
| 2024-08 | RCSL3 | +67,9% | 2,80 | 4,70 | — | preço (sem evento) |
| 2024-09 | AMBP3 | +92,3% | 71,26 | 137,00 | — | preço (sem evento) |
| 2024-11 | ONCO3 | -52,6% | 4,60 | 2,18 | — | preço (sem evento) |
| 2025-02 | AZEV4 | +96,9% | 1,30 | 1,17 | 14/02 inkind comprovado 1 AZTE3 | preço; evento conferido: espécie 1 AZTE3 por ação, comprovada (RI); AZTE3 0,89 -> 1,39 no mês |
| 2025-02 | ONCO3 | +163,8% | 2,13 | 5,62 | — | preço (sem evento) |
| 2025-03 | BHIA3 | +239,2% | 2,65 | 8,99 | — | preço (sem evento) |
| 2025-03 | GFSA3 | +106,4% | 1,10 | 2,27 | — | preço (sem evento) |
| 2025-04 | AZUL4 | -55,3% | 3,29 | 1,47 | — | preço (sem evento) |
| 2025-04 | CASH3 | +96,3% | 3,27 | 6,42 | — | preço (sem evento) |
| 2025-05 | AMBP3 | +57,4% | 122,00 | 192,00 | — | preço (sem evento) |
| 2025-05 | SEER3 | +68,9% | 5,99 | 10,12 | — | preço (sem evento) |
| 2025-08 | ONCO3 | -50,5% | 5,45 | 2,70 | — | preço (sem evento) |
| 2025-10 | AMBP3 | -95,9% | 8,52 | 0,35 | — | preço (sem evento) |
| 2025-10 | DESK3 | +50,0% | 10,20 | 15,30 | — | preço (sem evento) |
| 2025-10 | RCSL4 | +87,2% | 1,09 | 2,04 | — | preço (sem evento) |
| 2025-11 | HAPV3 | -54,9% | 31,28 | 14,10 | — | preço (sem evento) |
| 2025-11 | PGMN3 | +51,0% | 3,90 | 5,89 | — | preço (sem evento) |
| 2025-11 | RCSL4 | +78,9% | 2,04 | 3,65 | — | preço (sem evento) |
| 2025-12 | RCSL4 | +83,8% | 3,65 | 6,71 | — | preço (sem evento) |
| 2026-01 | ANIM3 | +58,0% | 3,31 | 5,23 | — | preço (sem evento) |
| 2026-07 | ONCO3 | -55,3% | 1,23 | 0,55 | — | preço (sem evento) |
| 2026-07 | RCSL4 | +58,7% | 0,46 | 0,73 | — | preço (sem evento) |
| 2026-08 | ONCO3 | +129,1% | 0,55 | 1,26 | — | preço (sem evento) |
| 2026-09 | BHIA3 | +84,8% | 0,66 | 1,22 | — | preço (sem evento) |
| 2026-09 | DASA3 | +54,0% | 2,61 | 4,02 | — | preço (sem evento) |
| 2026-09 | MGLU3 | +55,1% | 4,81 | 7,46 | — | preço (sem evento) |

**A3. Universo e papéis extintos.** Em 104 empresas-mês, $U_t$ ainda traz como instrumento um papel incorporado ou cancelado até $t$, e em 41 um código já trocado (B8). No motor da etapa 0, a incorporação e a saída marcam a empresa como `dead` e cancelam as compras, o que cobre o mesmo caso para a estratégia. Convém conferir que a camada de sinais da v3 e `qmodv3/sim.py` também não comprem um papel já extinto que ainda aparece em $U_t$.

## 6. Testes

| Arquivo | Verifica | Resultado |
|---|---|---|
| `test_benchmarks.py` (sintético, calendário jan–mar/2024 com feriado só da B3) | Desdobramento com data-ex no sábado; dividendo na data-ex nos 3 cenários e sem efeito da data de pagamento; JCP líquido; provento e desdobramento no mesmo dia; reinvestimento sem negócio; saída documentada com CDI até o fim do mês, falência e "outros"; incorporação em ações + dinheiro em CDI + provento da incorporadora; espécie e troca de código; quantidade estimada na sensibilidade; suspensa; não reconciliado fora da média; pesos iguais × valor de mercado (não identificado fora, hipótese contada); papel extinto antes de $t$; CDI com feriado e índices; fluxos e TIR; fórmulas de CAGR, volatilidade, Sharpe, queda máxima e excesso; métricas do log do motor (W depois do aporte); D e mistura estática; trava; calendário igual ao do motor | 19/19 |
| `test_real_ew.py` (`real_ew.log`) | 3 fins de mês (jun/2019, abr/2022, jul/2025): média simples = r da série; 9 empresas recalculadas a partir de `precos.sqlite` e dos valores de `pit.eventos`, com a conta impressa (BBAS3, MYPK3 com JCP, RAPT4 com JCP; ALPA4, BBAS3 com dividendo e JCP, CMIG4 com duas parcelas de dividendo e bonificação de 30% no mesmo dia; BBAS3, UNIP6 com dividendo extraordinário, DIRR3 com desdobramento 1:3) | 0 falhas |
| `test_futuro_benchmarks.py` (`futuro_benchmarks.log`) | 3 pares (jan→fev/2019, set→out/2021, jul→ago/2024; meses com incorporações, saídas e trocas de código): cópia das 5 bases, toda linha posterior a $t_1$ perturbada (a perturbação de `tests_pit/test_futuro.py` com corte em $t_1$, mais IDIV e o dinheiro das incorporações); EW, Cap, CDI, Ibovespa, IDIV e cada empresa-mês iguais. Controle: com o corte em $t$, a mesma perturbação muda EW, CDI e Ibovespa (detectado) | 3/3 sem diferença; controle detectado |

Refeitos em 03/11/2026 depois das correções: 19/19, 0 falhas (`real_ew.log` idêntico), 3/3 sem diferença com o controle detectado (`futuro_benchmarks.log` atualizado: uma linha de evento a mais na base perturbada).

## 7. SHA-256 (no momento deste relatório, 03/11/2026)

| Arquivo | SHA-256 |
|---|---|
| `qmodv3/benchmarks.py` | `bf6b6a1c18c60845b357d063f410ea685bf21ee97d52a7c8217de6ebb1f8ef15` |
| `tests_benchmarks/test_benchmarks.py` | `c172865350052459a6ced327b313214d8699ccedaa3cfbe98d2af7846cb5a094` |
| `tests_benchmarks/test_real_ew.py` | `976194cb4294623c3ca7ad8f683773a7265df7a9592802dfcaded2b13e5270ee` |
| `tests_benchmarks/test_futuro_benchmarks.py` | `477e3ea90e711f590db33fe8ebd5fb20496b0ef618c2e4b92f7b338db1a72d9c` |
| `base/benchmarks_resultado.json` | `54d32bf61e0f497e1ae19c1473a63361a2f3e4ea2f608322f68cb301c4e6817e` |
| `base/eventos.sqlite` | `6288b9d7c0af4dfa4c06a00cc190315393b20d8dc5e0410a2a4c53c8b758d96e` |
| `pipeline/eventos_sim.py` | `a5851abde1a173b2f94f96a74a6e0478d59d942fa914055d736fc76f495e31ed` |
| `qmodv3/sim.py` | `a0ae38bacff31ec6614786cea8c3a9d4399eb1383f0728285ffeafcec7b74e8c` |
| `etapa0/motor.py` | `97bd036e65f9bd689cf9c01cc5a717ef188a97a80967f8706530bb0d393aa7dc` |

Não alterados: `modelo-quantamental-v3.md` `df08dbe0…5b70` (o do registro), `qmod-v3-preregistro.md`, `pipeline/pit.py` `833c3b73…d487`. `qmodv3/sim.py`, `etapa0/motor.py` e `pipeline/eventos_sim.py` mudaram em 03/11 (achado A1) e diferem dos SHA da versão anterior deste relatório.
