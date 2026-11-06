# Aprovação do J2: regra final (rc6)

Fecha a aprovação do J2 (relatório do auditor), parte da aprovação de dados da seção 14.10. O relato tem três partes, separadas desde a rc6 (revisão externa 7):

1. o desempenho da **regra congelada** na terceira leitura cega;
2. as **correções posteriores** e a conferência dos relatórios que elas mudaram;
3. os **limites** do que se sabe sobre a versão final.

As taxas contam **relatórios**; entre parênteses, quando relevante, o número de empresas. Intervalos de Wilson, com 90%.

## Rodadas

| Rodada | Arquivo | Amostra | Regra lida | Resultado (eliminações emitidas erradas; eliminatórios não detectados) | Uso |
|---|---|---|---|---|---|
| 1 | `aprovacao_j2.md` | 55 relatórios | ampliada inicial | 12 de 30; 0 | desenvolvimento |
| 2 | `aprovacao_j2_2.md` | 95 novos | corrigida pela rodada 1 | 5 de 50; 0 de 45 | desenvolvimento, porque a regra foi ajustada depois |
| 3 | `aprovacao_j2_3.md` | 103 novos (56 empresas) | congelada: `congelado/cvm_regra_j2_final.py` (`dffe8879…cf3cfc9`), bloco `47ae54f0…4e95` | parte 1 abaixo | **medida da regra congelada** |
| 4 | `aprovacao_j2_4_rotulos.json` | os 10 relatórios que mudam com P1–P3, misturados a 10 que não mudam | P1–P3 | parte 2 abaixo | conferência cega das correções |

## 1. Regra congelada, na terceira leitura (103 relatórios)

**Desenho da amostra.** A amostra é **estratificada pela classificação da regra**. Os estratos de eliminação foram lidos por inteiro ou quase: DFP com J2a, 29 de 29; ITR com J2a, 30 de 96. Os relatórios limpos entraram com 10 de 2.650 (DFP) e 10 de 7.793 (ITR). Por isso os denominadores abaixo descrevem a **amostra**, não a população.

**Matriz** (efeito eliminatório = J2a; a trava J2c e o alerta não eliminam):

| Regra \ leitura | Eliminatório | Não eliminatório | Total |
|---|---:|---:|---:|
| **Elimina** | 56 | 4 | 60 |
| **Não elimina** | 1 | 42 | 43 |
| **Total** | 57 | 46 | 103 |

| Documento | Elimina e é eliminatório | Elimina sem ser | Não elimina e é | Não elimina e não é |
|---|---:|---:|---:|---:|
| DFP | 27 | 2 | 0 | 21 |
| ITR | 29 | 2 | 1 | 21 |

**Três métricas diferentes:**

| Métrica | DFP | ITR | DFP + ITR |
|---|---|---|---|
| Eliminações emitidas que estavam erradas (erradas ÷ eliminações da regra) | 2/29 = 6,9% [2,3; 18,8] | 2/31 = 6,5% [2,2; 17,7] | **4/60 = 6,7% [3,0; 14,0]** (3 de 26 empresas) |
| Não eliminatórios eliminados (eliminados ÷ não eliminatórios na leitura), **na amostra** | 2/23 = 8,7% [2,9; 23,2] | 2/23 = 8,7% [2,9; 23,2] | **4/46 = 8,7% [4,0; 18,0]** |
| Eliminatórios não detectados (perdidos ÷ eliminatórios na leitura), **na amostra** | 0/27 = 0% [0; 9,1] | 1/30 = 3,3% [0,7; 13,6] | **1/57 = 1,8% [0,4; 7,5]** |
| Concordância de efeito (5 classes) | 48/50 = 96,0% | 49/53 = 92,5% | 97/103 = 94,2% [89,1; 97,0] |

- Todos os erros foram de continuidade operacional. Abstenção teve 1 caso, lido corretamente. Não houve opinião adversa na amostra nem leitura ambígua (f).
- **Primeira métrica:** é a que não depende do desenho. Os estratos de eliminação foram lidos quase por inteiro, e por isso ela descreve as eliminações da população relevante.
- **Segunda e terceira métricas:** dependem da proporção de casos difíceis na amostra.
- **Ponderadas pela população relevante** (cada estrato pelo seu tamanho):
  - **Não eliminatórios eliminados:** cerca de 8 de 9.800 relatórios, perto de 0,1% (DFP 0,08%; ITR 0,09%). O valor de 8,7% da amostra superestima essa taxa, porque a amostra tem muito mais casos de fronteira que a população.
  - **Eliminatórios não detectados:** é mal medida. O único caso (MMX ITR 1T14, redação antiga) veio de 1 em 10 relatórios limpos de ITR. Extrapolado, daria cerca de 780 relatórios. A varredura determinística da mesma redação na população relevante inteira achou 5 relatórios de 2 empresas. A extrapolação não descreve a população, mas a amostra também não permite um limite superior útil para outras redações que a regra não conhece.

## 2. Correções depois da terceira leitura (P1–P3) e conferência dos casos afetados

- **P1.** A negação passou a incluir "deixando de existir a". As frases-padrão passaram a incluir: relatório anterior emitido; demonstrações "por nós auditadas"; "alteramos este assunto de incerteza".
- **P2.** Quando outra entidade é citada pelo nome depois de "continuidade operacional d[ao]", o alcance é decidido pelo nome. É terceiro se o texto a apresentou como controlada, investida ou coligada nos 2.000 caracteres anteriores; senão, é ambíguo.
- **P3.** Na leitura ampliada, a redação antiga ("capacidade de realização dos ativos", "continuidade normal das operações") também conta.

**Efeito na base inteira:** 75 relatórios mudam de efeito. Na população relevante (empresa com liquidez no universo nos 12 meses seguintes), mudam **10 relatórios de 5 empresas**. São exatamente os que a rodada 3 previu, e a rodada 4 os conferiu às cegas, misturados a 10 que não mudam:

| Empresa | Relatório | Congelada | Final | Leitura cega |
|---|---|---|---|---|
| Cemig | DFP 2021 | J2a | alerta | alerta |
| Cemig | ITR 1T22 | J2a | trava | alerta (deixa de ser eliminação falsa, mas a trava é mais restritiva que a leitura) |
| Recrusul | DFP 2021 | J2a | limpo | limpo |
| Recrusul | DFP 2024 e 2025 | limpo | J2a | J2a |
| MMX | DFP 2013, ITR 3T13 e 1T14 | limpo | J2a | J2a |
| Padtec | ITR 2T20 | J2a | limpo | limpo |
| Triunfo | ITR 3T16 | trava | alerta | alerta |

A versão final concordou com a leitura em 9 dos 10 relatórios alterados e nas 10 iscas. A versão congelada errava os 10.

## 3. O que se sabe da versão final

- **Os intervalos da parte 1 medem a versão congelada.** Não se transferem automaticamente para a versão final. Nenhuma amostra independente mediu a versão final.
- **Na população relevante**, as duas versões classificam igualmente todos os relatórios, menos os 10 da parte 2. Esses 10 foram lidos às cegas.
- **Na amostra da rodada 3**, a versão final acerta os 6 casos divergentes. As correções foram desenhadas a partir deles, então isso é ajuste dentro da amostra e não é medida de erro.
- **Fora da população relevante,** 65 relatórios mudaram de efeito e não foram lidos. Não afetam o backtest, porque essas empresas não estavam no universo nos 12 meses seguintes.
- **Taxas relatadas com o resultado:** a matriz e as três métricas da parte 1 (versão congelada), a parte 2 e estes limites, juntos.

## Regra registrada

- `pipeline/cvm.py`, função `classifica_parecer`. O bloco de "# Parecer do auditor" a "# Processamento de um zip" tem SHA-256 `1a06a61857163cb8b43a8302de8eab970a2f0abf0cdc1ca315e3e29c77a8d6aa`.
- Efeitos:
  - J2a, eliminatório: adversa, abstenção, continuidade da companhia ou do grupo;
  - J2c, trava de compras ordinárias e extras: continuidade de alcance ambíguo;
  - J2b, trava de compras: ressalva;
  - alerta: continuidade só de controlada, investida ou coligada.

## Limites

- Um leitor por rodada.
- Opinião adversa só aparece em uma empresa relevante (Indústrias J. B. Duarte), lida nas rodadas 1 e 2.
- Na rodada 3, frases longas sem termos de modificação foram encurtadas para a leitura (até 64% do texto). Um principal assunto de auditoria sobre continuidade escrito sem a palavra "continuidade" poderia passar despercebido.
