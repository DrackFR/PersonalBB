# Aprovação de metodologia: emenda rc6 (só as mudanças)

Revisor independente, mesmas regras da aprovação da rc5. As bases foram abertas só para leitura e só cópias foram alteradas. Não houve simulação com dados reais nem cálculo de retorno. Os motores rodaram só com dados sintéticos e numa decisão única com carteira vazia.

**Referências da comparação**
- `pit.py`, `trava.py` e `etapa0/*`: versão de `scratchpad/rc6/backup_antes_pit/` (pit.py com md5 6dc43004…, a mesma da aprovação rc5).
- Eventos: `/mnt/user-data/outputs/qmod/research/qmod-v3/pipeline/`.
- `qmodv3/sim.py` anterior à rc6: SHA 7fc3396b…6802, achado em `scratchpad/orig/qmodv3/sim.py`.
- `financeiro.sqlite` revisado: o reconstruído em 03/11 02:41 (regra de juros da 2ª rodada). A regra de casamento do J5 ficou fora do escopo, como pedido.

**Testes** (`tests_metodologia/`)

| Arquivo | Resultado |
|---|---|
| `test_rc6.py` (novo) | 22/25. As 3 falhas são os bugs R1 (dois testes) e R2, de propósito |
| `test_futuro_rc6.py` (novo; log em `futuro_rc6.log`) | 44/44 pares iguais. Cobre J5 em 5 estados (5 pares cada), trava G (10), MC por hipótese (5), MC não identificado (3) e tesouraria reatribuída (1). Instantâneo único de `financeiro.sqlite`. Controle positivo difere nas 5 datas |
| `test_futuro_metodologia.py` (rerodado no código rc6; a cópia agora inclui `financeiro.sqlite`) | 48/48. O aviso de `proventos_pagos` sumiu |
| `test_armadilhas.py` | 13/13 |
| `test_regras.py` | 30/30. O agente implementador editou 2 testes deste arquivo (hash registrado, `--liberado-rc6`). Conferi as edições e estão corretas |

## Veredictos

| # | Item | Veredicto |
|---|---|---|
| 1 | Eventos: momento do caixa, trava de plausibilidade, `acoes_em` | **Reprovado** (bug R1). O resto está aprovado com ressalvas |
| 2 | `qmodv3/sim.py`, proveniência | **Aprovado** (motor idêntico ao anterior). Bug pré-existente R2 |
| 3 | `pit.py` | **Aprovado** |
| 4 | `cvm_financeiro.py` e `financeiro.sqlite` (datas e versões) | **Aprovado com ressalva** |
| 5 | Etapa 0 e trava | **Aprovado com ressalvas** |
| 6 | Sinais v3: J5, trava de compras, retorno total | **Aprovado** |

## Evidência

**1. Eventos**
- **Nunca antes da data-ex.** No caso-base, 0 proventos têm pagamento anterior à data-ex. Na sensibilidade `presumido`, isso só ocorre com estimados ou data-limite, e o crédito cai na data-ex.
- **Data documentada.** Só vale se não for anterior à data-ex documentada. Se a data-ex da B3 vier depois, o crédito é na data-ex (`eventos_momento.py`). O FRE usa a maior data das linhas lançadas no marcador. Correto.
- **Data-limite.** Todo provento na data-limite sai como `credito_estimado`.
- **Trava de plausibilidade.** Os bloqueados têm `usar_no_sim=0`, são estimados e agregados, e entram no simulador com valor 0.
- **`acoes_em`.** Leva a leitura à data pelos fatores registrados (teste sintético).
- **Informação nova nas estimativas** (reconstrução histórica permitida; nenhuma antecipa caixa):
  - a versão mais recente do FRE;
  - leituras de N confirmadas pela leitura seguinte e a 1ª leitura depois de d;
  - fatores de desdobramento;
  - a CSV de pesquisa de datas de pagamento;
  - **a regra anual de 30% usa o fechamento médio do ano inteiro, inclusive pregões depois da data-ex.** No teste, o mesmo evento é creditado ou bloqueado conforme os preços futuros. A regra só retira crédito, mas a seleção depende do futuro. Sugestão: média dos 252 pregões até a data-ex.
- **Ressalva: data-limite do DFC por evento.**
  - O DFC sustenta o total pago no período, mas não o pagamento de cada evento.
  - Nos comprovados com data documentada, 20% (972 de 4.837) foram pagos depois do fim do ano da data-ex.
  - Logo, o crédito de um evento estimado de dezembro no fim do ano pode anteceder o pagamento real daquela declaração.
- **Ressalva: fim do exercício seguinte.** 0,9% (42 de 4.837) dos pagamentos documentados vieram depois desse prazo. É a frequência com que os 722 comprovados sem data podem ser creditados cedo.

**2. `sim.py`.** Comparei 180 simulações sintéticas (30 sementes × 3 modos de reserva × cenários base e pess) entre o sim.py anterior (SHA conferido) e o atual. O estado final é idêntico: log, execuções, ordens, contas, quantidades, custo, IR, episódios, imputados, D^rec e métricas. `tests/test_caixa_estimado.py` passa (6/6, 360 pares ligado/desligado). As únicas mudanças de número são opções novas: o cenário "50" e o evento bloqueado, que já entra com valor 0.

**3. `pit.py`**
- **`mc` e `acoes_circulacao`.** Um espião nos acessores de dados mostra que nenhuma data pedida passa de t, em amostras de 40 fins de mês: hipótese, não identificado, âncora, tesouraria e próprio.
- **Residual.** Só olha os 21 pregões até t (teste com dados fingidos). Não houve nenhum caso real nos fins de mês do universo.
- **Âncora ×1000.** Nenhuma data pedida passa da chegada da leitura (mais de 100 leituras).
- **Heurística do FRE** (quantidades antes e depois). Usa só eventos com `disponivel_em` até a leitura (teste). No teste de futuro, `total_antes` e `total_depois` posteriores a t foram corrompidos sem efeito.
- **Tesouraria.** Função pura, sem N negativo.
- **`proventos_pagos`.** B2 corrigido.
- **`financeiro_ttm`.** Mesmo período, documento e método do EBIT do `ttm`. Todas as partes têm `dt_receb < t`, com a versão e a data de `fundamentos`. Não usa o `dt_receb` de `financeiro.sqlite`.

**4. `financeiro.sqlite`**
- Todas as 65.995 linhas acumuladas na coluna ÚLTIMO têm a mesma versão do documento guardado em `fundamentos`.
- **Ressalva:** em 3 documentos com dois `ID_DOC` sob o mesmo número de versão (26310, 26239, 26824), o `dt_receb` daqui é anterior ao de `fundamentos`, e as linhas das duas entregas podem se misturar. Isso é inócuo para `financeiro_ttm`, que data pelas partes de `fundamentos`. Convém marcar esses casos.

**5. Etapa 0 e trava**
- **B1 corrigido.** `Motor.run` sintético dá K = 100.
- **10 tentativas** nos dois modos de execução.
- **`--codigo-periodo-inteiro`.**
  - Fica marcado: aviso, `olha_a_frente` no resultado e sufixo no arquivo.
  - Usa só jun/2018–out/2026: volumes anteriores inflados em memória não mudam nenhum código.
- **Liberação.**
  - `rodar.py simular` recusa sem a flag e com o registro real em rc5, antes de carregar o PIT.
  - Em registro temporário: rc6 com o SHA certo libera; a especificação alterada recusa.
  - Hash de 64 hexadecimais: só vale dentro de "Pré-registro 2".
- **Ressalvas.**
  - `QMOD_REGISTRO` e `QMOD_ESPECIFICACAO` (variáveis de ambiente) trocam o registro sem aviso.
  - O caminho de simulação da v3 (`monta_mercado`, `prepara_simulacao`) tem só `checa_janela`, sem `checa_liberacao`.

**6. Sinais v3**
- A regra `_j5_rc6` foi conferida em 6 casos: elimina, aprova, sem dívida, limite pela bruta, inconclusivo e sem EBIT.
- **Série de retorno total da trava.** Cada passo usa só as suas duas datas. Só proventos comprovados com valor entram; os estimados ficam sem ajuste e marcados (80 ISINs).
- A ficha inteira, o J5 nas variantes, o estado da trava reconstruído e o resíduo não mudam com o futuro corrompido (44 pares).
- **Observação:** a origem da trava em 2017-05-31 lê preços da amostra reservada como insumo de sinal. Isso está declarado.

## Bugs (não corrigidos)

| # | Onde | Defeito | Teste que falha |
|---|---|---|---|
| R1 | `pipeline/eventos_caixa.py:404` (`lim = P.cal.ate(fim)`); `pipeline/eventos_momento.py:69, 72–75, 140` (`_sessao_ate`) | A data-limite é o último **pregão** até o fim do período. O documento sustenta pagamento até o último **dia útil bancário**: 31/12 é dia útil sem pregão em 2018–2021, 2024 e 2025, e há 42 pagamentos documentados em 31/12. São 1.164 de 1.182 créditos pelo DFC e 864 de 867 pelo fim do exercício seguinte, todos antes do que o documento sustenta. O caixa entra no último pregão de dezembro e financia as compras daquele fim de mês, em vez das de janeiro | `test_rc6.py::R1_MomentoDoCaixa::test_BUG_data_limite_do_dfc_antes_do_ultimo_dia_util_do_periodo` e `…::test_BUG_data_limite_exercicio_seguinte_antes_do_ultimo_dia_util` |
| R2 (pré-existente, fora da rc6) | `qmodv3/sim.py:308–311` (`_day`) | Mesmo defeito do B1: `_payments(d)` credita K_op antes de render o CDI do pregão anterior. Foi corrigido no motor da etapa 0, não no da v3. `tests/test_caixa_estimado.py::cdi_mantem_as_fracoes` fixa o comportamento antigo | `test_rc6.py::R2_SimProveniencia::test_BUG_sim_provento_pago_no_dia_rende_cdi_anterior` (K = 101 em vez de 100) |

## Correções, por prioridade

1. **R1:** data-limite = primeiro pregão maior ou igual ao último dia útil bancário até o fim do período (calendário do CDI), nas três regras (DFC, exercício seguinte, prazo documentado).
2. **R2:** em `sim.py`, render o CDI antes de `_payments`, como no motor da etapa 0, e atualizar `test_caixa_estimado.py`.
3. **Trava de plausibilidade:** trocar a média do ano por uma janela até a data-ex.
4. **Liberação:** levar `checa_liberacao` ao caminho de simulação da v3 e ignorar ou registrar as variáveis de ambiente.
5. **Registro:**
   - a frequência com que a data-limite pode anteceder o pagamento real por evento (20% pela regra do ano da data-ex no DFC; 0,9% pela do exercício seguinte);
   - os 3 documentos com versão duplicada em `financeiro.sqlite`.
