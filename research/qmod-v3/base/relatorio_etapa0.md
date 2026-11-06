# Etapa 0: v2.1 adaptada à base histórica corrigida (resultado)

Especificação 3.0-rc6, SHA-256 `df08dbe0bde8742a4ffefea7429c4445636aa2231ead86978346b93ee0165b70` (conferido pelo registro). Período jun/2018–out/2026, R$ 1.000 por mês. Métricas como no relatório da v2.1 (`qmodv3/benchmarks.metricas`). Excesso contra a igual-ponderada point-in-time (EW), média mensal × 12, com a estatística t.

## Configurações registradas

| # | Configuração | CAGR (TWR) | Vol. | Sharpe | Queda máx. | TIR | Patrimônio final | Excesso vs EW (t) | Empresas (média) | Caixa médio |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | Adaptada (resultado da etapa 0) | 9,2% | 21,7% | 0,11 | -34,0% | 3,9% | R$ 118.007 | 1,1% (0,49) | 76 | 6,1% |
| 1 | Literal (v2.1 sem as quatro adaptações) *(olha à frente)* | 9,7% | 21,4% | 0,13 | -32,9% | 4,0% | R$ 118.244 | 1,5% (0,61) | 67 | 6,5% |
| 2 | Literal + (a) código pelos 63 pregões | 9,2% | 21,7% | 0,11 | -33,8% | 3,9% | R$ 117.980 | 1,1% (0,49) | 73 | 6,1% |
| 3 | Literal + (b) capex ausente fica ausente *(olha à frente)* | 9,7% | 21,4% | 0,13 | -32,9% | 3,9% | R$ 118.190 | 1,5% (0,60) | 67 | 6,5% |
| 4 | Literal + (c) bancos só pelo lucro *(olha à frente)* | 9,7% | 21,4% | 0,12 | -32,9% | 4,0% | R$ 118.419 | 1,4% (0,59) | 68 | 6,6% |
| 5 | Literal + (d) universo com units *(olha à frente)* | 9,7% | 21,5% | 0,12 | -33,5% | 3,9% | R$ 118.073 | 1,5% (0,61) | 70 | 6,7% |
| 6 | Adaptada, execução da seção 3.1 | 9,2% | 21,8% | 0,11 | -34,1% | 3,9% | R$ 118.082 | 1,1% (0,50) | 76 | 6,1% |
| 7 | Adaptada, estimados a 50% | 8,9% | 21,7% | 0,09 | -34,0% | 3,6% | R$ 116.631 | 0,8% (0,37) | 76 | 6,0% |
| 8 | Adaptada, estimados a zero | 8,6% | 21,7% | 0,08 | -34,0% | 3,4% | R$ 115.292 | 0,6% (0,25) | 76 | 5,9% |
| 9 | Adaptada, pagamento na data presumida | 9,2% | 21,8% | 0,11 | -34,0% | 3,9% | R$ 118.130 | 1,1% (0,50) | 76 | 5,9% |
| 10 | Adaptada, saídas sem documento: pessimista | 9,2% | 21,7% | 0,11 | -34,0% | 3,9% | R$ 117.747 | 1,1% (0,48) | 76 | 6,1% |
| 11 | Adaptada, saídas sem documento: otimista | 9,2% | 21,7% | 0,11 | -34,0% | 3,9% | R$ 118.007 | 1,1% (0,49) | 76 | 6,1% |

## Decomposição (CAGR)

| Passo | CAGR | Diferença |
|---|---:|---:|
| v2.1 original (base antiga, universo de hoje) | 10,2% | — |
| v2.1 literal na base corrigida | 9,7% | -0,47% (dados, eventos, saídas, universo point-in-time) |
| literal + (a) código pelos 63 pregões | — | -0,49% |
| literal + (b) capex ausente fica ausente | — | -0,01% |
| literal + (c) bancos só pelo lucro | — | -0,03% |
| literal + (d) universo com units | — | -0,04% |
| interação entre as adaptações | — | 0,07% |
| **v2.1 adaptada (etapa 0)** | **9,2%** | -0,50% (regras) |

A diferença entre a original e a literal mistura a base nova (universo point-in-time com empresas que saíram, eventos e saídas reconstruídos, preços do COTAHIST) e a execução; nenhuma parte é atribuída só aos dados.

## Benchmarks (mesmos aportes)

| Benchmark | CAGR | Vol. | Sharpe | Queda máx. | TIR | Patrimônio final |
|---|---:|---:|---:|---:|---:|---:|
| EW PIT (base) | 6,8% | 26,1% | 0,05 | -40,4% | 0,8% | R$ 103.236 |
| EW PIT (estimados 50%) | 6,6% | 26,1% | 0,04 | -40,4% | 0,6% | R$ 102.613 |
| EW PIT (estimados zero) | 6,5% | 26,1% | 0,03 | -40,4% | 0,5% | R$ 101.995 |
| EW PIT (pagamento presumido) | 6,8% | 26,1% | 0,05 | -40,4% | 0,8% | R$ 103.236 |
| EW PIT (sem qtd. estimada) | 6,8% | 26,1% | 0,05 | -40,4% | 0,7% | R$ 103.128 |
| Cap PIT (base) | 10,8% | 21,1% | 0,17 | -36,7% | 8,8% | R$ 145.292 |
| Ibovespa | 10,6% | 21,4% | 0,16 | -37,0% | 9,1% | R$ 147.547 |
| IDIV | 14,5% | 19,2% | 0,34 | -31,2% | 12,0% | R$ 167.027 |
| CDI | 9,4% | 1,2% | 0,00 | 0,0% | 11,2% | R$ 161.377 |
| v2.1 (backtest original) | 10,2% | 21,8% | 0,15 | -35,5% | 5,9% | R$ 128.618 |
| Igual-ponderada do universo (original) | 12,9% | 24,8% | 0,26 | -37,4% | 7,2% | R$ 135.844 |
| Ibovespa (original) | 10,6% | 21,4% | 0,16 | -37,0% | 9,1% | R$ 147.547 |
| CDI (original) | 9,4% | 1,2% | 0,00 | 0,0% | 11,2% | R$ 161.406 |

## Caixa de proventos estimados (configuração 0)

Créditos estimados: R$ 2765 (2,7% dos aportes; 10,9% dos proventos). Compras financiadas por eles: 1,8%. Fração máxima do patrimônio: 1,27%.
