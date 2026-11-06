# Aprovação de metodologia (seção 14.10): ausência de olhar à frente

Revisor independente. Código revisado (md5): `pipeline/pit.py` 6dc43004… (já com capex = capex + capex_contrato em `_capex_sinal`, linhas 96–108; relido no fim), `etapa0/sinais.py` 218dd948…, `etapa0/motor.py` 49ff4a4f…, `etapa0/rodar.py` 71b70908…, `pipeline/eventos_sim.py` a64acfcf…. Bases abertas só para leitura; alterações só em cópias temporárias, já apagadas. **Nenhuma simulação com dados reais, nenhum retorno, benchmark ou desempenho foi calculado.** O motor foi exercitado só com dados sintéticos e, nos dados reais, numa única decisão de fim de mês com carteira vazia.

Testes próprios em `tests_metodologia/` (os de `tests_pit/` não foram usados):

| Arquivo | O que faz | Resultado |
|---|---|---|
| `test_futuro_metodologia.py` + `perturba.py` | 12 datas sorteadas (semente 141010; 6 fins de mês, 2 deles revisões de junho, e 6 pregões quaisquer), 4 empresas por data (3 do universo, 1 fora) = **48 pares**. Em cada cópia: preços depois de t alterados e 25% apagados; identidade ticker/ISIN truncada em t; papéis que só negociam depois de t apagados; documentos, TTM, ações, pareceres recebidos **em t ou depois** alterados; DFP/ITR/TTM/parecer falsos **recebidos em t**; FCA/FRE disponíveis em t ou depois alterados e falsos em t (setor, situação, controle, unit, capital, tesouraria, evento do FRE); retrato do cadastro de 2026 inteiro corrompido (situação, setor, controle, data de constituição) e DT_CANCEL ≥ t movido para t; CDI ≥ t, IPCA divulgado depois de t, Ibovespa, IDIV, NEFIN, Tesouro depois de t; eventos com data-ex depois de t alterados e falsos em t+1 (desdobramento, dividendo e JCP pagos em t, evento sem razão, incorporação); saídas depois de t trazidas para t+1 e saídas falsas em t+1. Compara: universo inteiro, todos os acessores das empresas-alvo, macro, revisão v2.1 de todo U_t, painéis e V de 26 meses, instrumento, e nos fins de mês o alvo, as ordens e as execuções da etapa 0 | **48/48 iguais; 0 diferenças.** Controle positivo: em t+25 pregões a cópia difere nas 12 datas. Log: `tests_metodologia/futuro_metodologia.log` |
| `test_armadilhas.py` | as 6 armadilhas pedidas (dados reais e cópias com uma alteração) | **13/13** |
| `test_regras.py` | datas gravadas nas bases, acessores, sinais, trava, linha de comando, motor sintético | **28/30**; as 2 falhas são os bugs B1 e B2, de propósito |

## Veredictos

| # | Item | Veredicto |
|---|---|---|
| 1 | Datas de disponibilidade | **Aprovado com ressalvas** |
| 2 | Universo | **Aprovado com ressalvas** |
| 3 | Eventos | **Aprovado com ressalvas** |
| 4 | Saídas | **Aprovado** |
| 5 | Execução | **Aprovado com ressalvas** |
| 6 | Sinais da etapa 0 | **Aprovado** |
| 7 | Trava da amostra reservada | **Aprovado com ressalvas** |

**Conclusão:** a etapa 0 não olha à frente. Os dois bugs achados não afetam sinais nem decisões. B1 é contábil, B2 está num acessor sem uso. Recomendo corrigir B1 antes da aprovação de contabilidade.

## Evidência por item

**1. Datas de disponibilidade**
- **CVM (DFP/ITR, parecer, composição do capital).** Só vale o documento com `dt_receb < t`: `pit.py:352` (`documentos`), `:477` (TTM, `dt_disp < t`), `:530` (J2) e `:910` (ações).
  - Na base, a versão guardada é sempre a última e os números são dela: 42.225/42.225 documentos; os 5 com `tem_numeros=0` são ignorados.
  - O `dt_receb` é o da versão guardada, nunca o da 1ª entrega. Nos 5 casos com duas entregas de mesmo número de versão, fica o maior.
  - O `dt_disp` do TTM é o máximo das partes nas 770.132 linhas, e cada parte cita a versão guardada.
  - Parecer e ações nunca são anteriores à própria versão.
  - Testes: `T1` (400 documentos reais recebidos num pregão ficam invisíveis em t e visíveis no pregão seguinte; documento falso recebido em t) e `A_Bases`.
- **FCA/FRE.** Valem com `disponivel_em < t`: `:588` (`_vigente`), `:618`, `:645` e `:862`.
  - Na base, `disponivel_em = dt_receb` em fca_geral e listagem. No FRE, um registro repetido vale desde o 1º documento que o traz.
  - Os 3.402 + 1.427 + 1.930 intervalos PIT nascem todos de um FCA, nenhum do retrato.
- **IPCA.** `disponivel_em <= t` (`:1144`). As 387 linhas (1994-07 a 2026-09) seguem a regra do dia 15, ou da segunda-feira quando o 15 cai no fim de semana (`T5`). Na cópia com divulgação no dia 14 e no dia 16, a vigência segue a data gravada.
- **Tesouro.** Usa a última data `<= t` (`:1194`), defasada no fim de semana. A validade dos títulos é regra só da própria linha.
- **CDI.** Usa os dias de [d0, d1), inclusive feriado só da B3 (`:1156`).
- **Retrato do cadastro.** Entra só em `fundacao` (*fallback*, `:622–624`) e em `cancelamento` (`DT_CANCEL < t`).
  - O *fallback* não decide nenhuma revisão de 2018 a 2026 (0 casos).
  - A corrupção total do retrato não muda nada em 48 pares.
- **Ressalvas.**
  - O IPCA de set/2026 é dado posterior, mas é constante do protocolo (seções 3.2 e 13.1).
  - A regra do dia 15 não foi conferida contra o calendário real do IBGE, que a base não guarda.
  - 39 linhas do IPE têm `disponivel_em < dt_entrega` (reapresentações herdam a 1ª entrega). O IPE não entra em decisões.
  - ITR reapresentados ficam invisíveis até a versão guardada. Exemplo: a Grendene fica sem ITR de 2020 até 2021-03-04. É conservador e defasa os dados.

**2. Universo** (`pit.py:706–779`)
- Sessões e volume vêm de `_janela(t, n)` (até t). As somas acumuladas só usam o prefixo.
- O deflator usa o IPCA divulgado até t. Os DFP são contados com `dt_receb < t`. A unit usa o FCA de t.
- No teste de futuro, o universo inteiro fica igual nas 12 datas, inclusive com papéis futuros apagados e a identidade de tickers truncada.
- O instrumento da v2.1 (`sinais.py:118–132`) usa os 63 pregões até a revisão.
- **Ressalva:** a janela de 63 pregões **inclui o próprio t**. O texto diz "anteriores à revisão". Na convenção da v2.1 (fechamento de t) isso é coerente, mas convém registrar.

**3. Eventos**
- O motor indexa cada evento no 1º pregão `>=` data-ex (`motor.py:103–108`). Nunca antes.
- **Desdobramento.** É aplicado na data-ex, e a venda pendente é ajustada (`:184–192`).
  - Na base, 280 de 282 desdobramentos do desenvolvimento coincidem com a mudança de `DISMES`. Os outros 2 são sucessão de ISIN na própria data.
  - No PIT, N inclui evento com `ex <= t` (`:891`). Os eventos do FRE só entram depois de `disponivel_em` (`:862`).
  - Testes: 10 ou mais desdobramentos reais (N muda só na data-ex, MC sem salto) e desdobramento falso em t+1 sem efeito em t.
- **Proventos.** A receber na data-ex e caixa no pagamento (`:179–183`, `:242–249`).
  - Quem compra na data-ex não recebe.
  - Pagamento anterior à data-ex vira caixa na própria data-ex.
  - Estimados entram nos cenários base, 50% e zero.
- **Sinais.** Os proventos dos sinais vêm só do DFC (`sinais.py:69`, `:320–322`, e `pit.py:446–447`, `:502–503`). Nenhum valor por ação de evento entra nos sinais.
- **Ressalvas.**
  - O valor estimado (total do ano, conhecido depois) entra na contabilidade e vira caixa de compras 28 dias depois da data-ex. Está previsto na seção 3.5 e coberto pelos cenários, mas não é PIT.
  - O status comprovado/estimado e a razão de eventos de quantidade vêm de documentos que podem ser posteriores à data-ex. A razão era pública na data-ex (fato relevante), o que é aceitável.
  - Bug B2.

**4. Saídas**
- Todas as saídas sem documento (226 classes) caem no 1º pregão `>= DT_CANCEL` (`T4`).
- As documentadas caem na data documentada (liquidação da OPA).
- Antes do lançamento, a posição é carregada pelo último preço. Exemplo: Blue Tech, último negócio em 2022-09-20 e DT_CANCEL em 2026-06-10; preço 1,52 carregado; nenhuma saída ou cancelamento visível antes.
- `saiu` e `dead` só mudam na data (`motor.py:288–312`).
- A venda pendente executa antes da saída no mesmo dia (teste sintético).
- Nenhuma decisão usa a saída futura: há saídas falsas em t+1 em 48 pares, e o alvo e as ordens em t não mudam.

**5. Execução**
- Na convenção principal (`fechamento_t`), a ordem do fim de mês executa no fechamento de t (`:162–163`), só no lote-padrão (CODBDI 02), com frações e custo de 0,1% (`:273`).
- Na sensibilidade `secao31`, a ordem executa no 1º pregão depois de t com negócio no CODBDI 02 (`:258`), e a compra é cancelada depois de 10 pregões com o dinheiro preservado.
- **Ressalvas.**
  - Na convenção da v2.1, o preço de execução (fechamento de t) é o mesmo que forma o V e o MC de t. É a convenção declarada da v2.1 (seção 1.8, item 25), mas o efeito precisa aparecer junto da sensibilidade `secao31`.
  - No modo `fechamento_t`, uma compra sem negócio em t tem 11 tentativas (t e mais 10), uma a mais que na seção 3.1.

**6. Sinais da etapa 0**
- Os checks usam `anual(·, t)`, `ultimo_exercicio(t)` e o IPCA divulgado até t.
- No V, o histórico próprio é anexado depois do uso (`sinais.py:354–359`). O teste sintético mostra V até o corte inalterado com futuro alterado.
- A liderança usa o setor PIT (`:246–248`, `:274`).
- O controle estatal é FCA PIT ∪ lista da v2.1, com CESP 2577 até 2018-10-19 e Telebrás incluída. A lista inverte exatamente na data de privatização (teste).
- Revisões, painéis, V, alvo, ordens e execuções ficam iguais nas 6 datas de fim de mês do teste de futuro.

**7. Trava da amostra reservada**
- `cdi_fator`, `serie_ibov` e `Motor.run` levantam `AmostraReservada` em qualquer intervalo que toque jul/2012–mai/2018. Em `Motor.run` isso ocorre antes do 1º pregão, com log vazio.
- `rodar.py simular` sem `--liberado-rc5` sai sem construir o motor.
- **Ressalvas.**
  - `checa_janela` aceita qualquer texto não vazio como hash do modelo final.
  - Os acessores de dados (`preco`, `ibov`, `cdi_taxas`) e os métodos internos do motor não têm trava. A proteção depende de passar por `run` e `cdi_fator`/`serie_ibov`.
  - `--liberado-rc5` é só um marcador da linha de comando.

## Bugs (não corrigidos)

| # | Arquivo e linha | Defeito | Teste que falha | Efeito |
|---|---|---|---|---|
| B1 | `etapa0/motor.py:153–157` (`run`) | `_pagamentos(d)` credita o provento em K **antes** de render o CDI de [pregão anterior, d). O provento pago em d rende o CDI dos dias em que ainda era D_rec, que não rende pela seção 9.1 | `test_regras.py::E_MotorSintetico::test_BUG_provento_pago_no_dia_rende_cdi_do_dia_anterior` (K = 101 em vez de 100 com CDI de 1%/dia) | Contábil, pequeno (1 dia ou mais de CDI sobre cada provento). Não afeta sinais. Correção: render o CDI antes de `_pagamentos` |
| B2 | `pipeline/pit.py:1110–1115` (`proventos_pagos`) | Filtra só pelo pagamento. Um provento com pagamento ≤ t e data-ex > t aparece em t (195 eventos com pagamento anterior à data-ex na base; ex.: PCAR3 JCP com data-ex 2018-10-23 e pagamento 2018-05-25) | `test_regras.py::B_Acessores::test_BUG_proventos_pagos_mostra_evento_antes_da_data_ex`; aviso em todas as 12 datas do teste de futuro | Nenhum hoje: o acessor não é usado por sinais nem pelo motor. Correção: exigir também `ex <= ate` |

## Correções, por prioridade

1. **B1** (antes da aprovação de contabilidade): render o CDI antes de creditar pagamentos no dia.
2. **B2:** filtrar `proventos_pagos` por `ex <= ate`, ou remover o acessor.
3. **Trava:** conferir o hash contra o registro do pré-registro 2 (arquivo ou commit) e exigir o mesmo para `--liberado-rc5`. Opcionalmente, chamar `checa_janela` também em `Motor.__init__`.
4. **Registro (sem mudar código):**
   - a janela de 63 pregões da classe negociada inclui t;
   - na etapa 0 principal, o preço do sinal é o mesmo da execução;
   - o modo `fechamento_t` tenta a compra 11 vezes;
   - os proventos estimados viram caixa;
   - o IPCA de set/2026 é constante do protocolo;
   - o calendário real do IBGE não foi conferido.
5. Remover o *fallback* `cadastro_retrato` de `fundacao` (`pit.py:622–624`). Hoje não decide nada, mas é o único caminho por onde o retrato de 2026 ainda poderia entrar.
6. Menor, fora de olhar à frente: `ttm(..., permite_comparativo=False)` devolve um período vazio em vez de recuar ao anterior quando o período mais recente só existe pela coluna comparativa (ex.: Copel em 2020-06-30).
