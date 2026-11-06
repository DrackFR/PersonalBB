# Pré-registro do modelo quantamental v3

## Pré-registro 1: protocolo de desenvolvimento

### Versão em vigor: 3.0-rc6

| Item | Valor |
|---|---|
| Documento | `docs/modelo-quantamental-v3.md`, versão 3.0-rc6 |
| SHA-256 | `df08dbe0bde8742a4ffefea7429c4445636aa2231ead86978346b93ee0165b70` |
| Registrado em | 3 de novembro de 2026, por volta das 3h15 (horário de Brasília) |
| Substitui | 3.0-rc5, registrada em 3 de novembro, por volta da 0h50 (histórico abaixo), antes de qualquer resultado |
| Testes rodados até aqui | Mecânica (seção 14.11, dados sintéticos): 56 de 56, 360 simulações de propriedades e 6 casos do caixa de estimativas sem falha. Dados, sinais e metodologia, sem retorno: camada PIT 17/17, rc6 16/16, motor da etapa 0 8/8 e 7/7, decomposição 5/5, regras 30/30, armadilhas 13/13, testes da rc6 25/25, sinais à mão 11/11 e 56/56, casos 21/21, J5 9/9, fumaça ok; testes de futuro 30/30, 48/48, 20/20 e 44/44 pares sem diferença. **Nenhum teste de desempenho, nenhum retorno calculado**, nem da v3 nem da etapa 0 |

**O que mudou da rc5 para a rc6.** São as decisões da revisão externa 7 e da conferência que se seguiu (seções 1.10 e 1.11 da especificação):

- **J2c:** passa a constar das condições de compra ordinária e extra (seções 9.4 e 9.6). Não força venda.
- **Proventos (seção 3.5)**
  - Vale a data de pagamento documentada, inclusive a do FRE. Sem ela, a data-limite: a última que os documentos sustentam, nunca antes.
  - Valores estimados implausíveis não são creditados.
  - O caixa vindo de estimativas é rastreado até as compras.
  - Entra um cenário de momento ao lado dos de valor. Conclusão ou aceitação de camada que mude entre os cenários fica inconclusiva.
  - A conferência corrigiu valores estimados errados (Enauta, 25 vezes) e pagamentos antes da data-ex.
- **Valor de mercado (seção 3.4)**
  - Preço residual pela unit, quando identificável; senão, hipótese explícita de preço igual por ação.
  - O preço defasado deixa de ser usado.
  - Sob hipótese, sem compras extras; sem nenhum instrumento negociado, V indefinido.
- **J2:** matriz de confusão e três métricas separadas. Sai a "estimativa conservadora" da versão final (`aprovacao_j2_final.md`).
- **Etapa 0:** passa a se chamar "v2.1 adaptada à base histórica corrigida", com decomposição entre dados e regras (6 configurações).
- **J5 e trava**
  - J5 pelos juros pagos do DFC, por decisão do autor. É mudança metodológica, e o resultado financeiro líquido fica como análise complementar. Dado ausente, ou pagamento zero com dívida, cai no limite pela despesa bruta ou no inconclusivo, com trava de compras.
  - Trava de confirmação pelo retorno total, com os proventos comprovados, e regra de rearme.
- **Escolhas da camada de sinais:** I1–I28 de `relatorio_sinais.md` passam a fazer parte do protocolo (seção 1.11).

**Aprovações da seção 14.10** (relatórios em `research/qmod-v3/base/`):

| Aprovação | Resultado |
|---|---|
| **Dados** (`aprovacao_dados.md`, `relatorio_eventos.md` seção 11, `relatorio_rc6_pit.md`) | Preços: 1,63 milhão de linhas iguais ao COTAHIST. Macro: aprovada. Fundamentos e cadastro: aprovados com ressalvas (rc5). Na rc6 foram corrigidos os valores estimados de proventos e as ações em circulação. Nos estimados, a fatia do rendimento no universo líquido caiu de 16,2% para 7,8%. Nas ações: escala ×1000 em 576 empresas-mês de 22 empresas, a bonificação do Bradesco de 2016 e 31 leituras com classe negativa. Depois disso, o P/VPA fora de 10^±2,5 no universo caiu de 529 para 6 empresas-mês |
| **J2** (`aprovacao_j2_final.md`) | Regra congelada, terceira leitura cega, 103 relatórios, matriz 56 / 4 / 1 / 42. Eliminações emitidas erradas: 4 de 60 (6,7%; 3,0–14,0%). Não eliminatórios eliminados, na amostra estratificada: 4 de 46 (8,7%; 4,0–18,0%), cerca de 0,1% ponderado pela população. Eliminatórios não detectados, na amostra: 1 de 57 (1,8%; 0,4–7,5%). As correções posteriores mudam 10 relatórios relevantes, conferidos às cegas (9 de 10). Nenhuma amostra independente mediu a versão final |
| **Eventos** (`relatorio_eventos.md`) | No desenvolvimento, 0,8% dos meses-posição têm evento de quantidade não reconciliado. 44 de 55 saídas relevantes têm termos documentados. Proventos: 5.936 com pagamento documentado e 960 na data-limite. Nenhum pagamento antes da data-ex |
| **J5** (`aprovacao_j5_final.md`) | Duas leituras cegas da busca das linhas de juros pagos. A 1ª (120 documentos) achou problemas de definição e de busca e virou desenvolvimento. A 2ª mediu a regra revista em 115 documentos novos: 93 de 100 linhas usadas pela regra são juros para o leitor, e a regra usou 93 de 105 linhas de juros do leitor. Ponderado: total a ±5% do leitor em 95,2% dos documentos [85,7; 98,5]; mudança material no insumo do J5 em 4,8% [1,5; 14,3] |
| **Metodologia** (`aprovacao_metodologia.md`, `tests_metodologia/`) | Revisor independente, sobre o código da rc5. A etapa 0 não olha à frente: com todos os dados posteriores a cada data corrompidos, 48 de 48 pares ficaram iguais. Veredictos: saídas e sinais da etapa 0 aprovados; datas, universo, eventos, execução e trava aprovados com ressalvas. B1 (CDI de provento pago no dia) e B2 (proventos pagos antes da data-ex num acessor sem uso) foram corrigidos na rc6. Também na rc6: 10 tentativas de execução e liberação conferida pelo registro. Os testes do revisor foram rodados de novo sobre o código da rc6: 30/30, 13/13 e 48/48. **Revisão das mudanças da rc6**, pelo mesmo revisor (`aprovacao_metodologia_rc6.md`): achou dois erros, corrigidos antes do registro. R1: a data-limite caía no último pregão do período, antes do último dia útil bancário (31/12 é dia útil sem pregão). Agora o crédito entra no primeiro pregão a partir desse dia. R2: no motor da v3, o provento pago no dia rendia o CDI do dia anterior, como o B1 da etapa 0. Depois das correções: 25/25 testes da rc6 e 44/44 pares no teste de futuro dirigido ao J5, à trava e ao valor de mercado |

**Limitações conhecidas no registro:**

- **IPCA:** a regra do dia 15 não foi conferida contra o calendário real de divulgação do IBGE. Ela só ajusta o limiar de liquidez.
- **Contax/Liq, 2019:** o N tem PN já convertidas. São 4 empresas-mês no universo, todas com evento de quantidade não reconciliado, que já bloqueia compras.
- **P/VPA fora de 10^±2,5:** 6 empresas-mês (Telebras, Gafisa em 2026, Bradsaúde em 2021).
- **Várias classes de PN:** usam o N total de PN.
- **Bancos:** a receita não está na base. Na etapa 0, os checks 3 e 10 usam o lucro.
- **Proventos estimados pelo DFC:** o total pago no exercício fica certo na data-limite, mas a repartição entre as datas-ex é estimada. Um evento isolado pode ter sido pago só no exercício seguinte: 20% dos dividendos documentados são pagos depois do fim do ano da data-ex. Isso entra nos cenários de valor e de momento.
- **Trava por ano dos estimados (30%):** usa o fechamento médio do ano inteiro. Ela só retira créditos e nunca antecipa caixa.
- **Registro:** variáveis de ambiente podem apontar a trava para outro arquivo de registro. A conferência protege contra erro, não contra adulteração deliberada.
- **Motor da v3:** a série de compra só do lote-padrão e a compra da classe negociada com posição em outra classe entram antes da etapa 1, com casos de mecânica. Até lá, nenhuma simulação da v3 roda.

**Código de referência no momento do registro** (`research/qmod-v3/`):

| Arquivo | SHA-256 |
|---|---|
| `qmodv3/__init__.py` | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `qmodv3/valuation.py` | `399533908ba109da44a7b111623d8c292c0209a12cb9732b1f366dffa5f09ca8` |
| `qmodv3/scoring.py` | `7503890ed2a97240c26c8740a5bb9510f516b2dcd2232e37bc4d3e913a14259f` |
| `qmodv3/selection.py` | `671e99482f1f4f22dbce6c848169f760d95f2767675664152aa7110d3b036d6e` |
| `qmodv3/sim.py` | `851c2c879aed59ac66eaac2b8637fa658f43144c88e0a20f5bd27aabd56b90f1` (rc6: rastreio do caixa de estimativas e cenário 50%) |
| `qmodv3/sinais.py` | `0fb477c13e576013e2309d5890a7b4ef0a290167ab1c78e8b2b29e518f11d61c` (novo: camada de sinais e estratégia) |
| `tests/test_mecanica.py` | `57cdea8b13a29bcbef57dc1d7966270b3886a74fd9c0ea7b816f8f1918b1b5de` |
| `tests/test_propriedades.py` | `56df53e13be96db3a512684b43b2995c72fec43b370f039a65095a791799bfef` |
| `tests/test_caixa_estimado.py` | `6e8bf96cda2aa856b29706565eef5dca210d4a1058c634a64cdacfa74ef3817f` (novo) |
| `pipeline/cotahist.py` | `2a084cd2572086e9b5875bb41f263797e251902eef6154e59ed77ede9c1a367a` |
| `pipeline/cvm.py` | `991ca73b70685f48285fd8071a76abeff8364c203569cdf7989cd6f23e48ed42` (bloco do J2: 1a06a61857163cb8b43a8302de8eab970a2f0abf0cdc1ca315e3e29c77a8d6aa) |
| `pipeline/cvm_financeiro.py` | `d0a347409f707d5b7eb6d922886bb7895cf3ae8653b9ac3945c50fc2c96c2cff` (novo: resultado financeiro e juros pagos (J5)) |
| `pipeline/cadastro.py` | `cb8243ad9f897dd2c072576716e6ec5e1a6a1e40479ee03e1eee0edcc505e0e0` |
| `pipeline/macro.py` | `4b1a637a66513ddb14b709b79f48c5936edf66b8575b6d49339974d4ae13d26b` |
| `pipeline/eventos.py` | `fcb06d1cc105f7211a2fc5d7d69129f8e7fd665e88299dffe59baf7065958d0d` |
| `pipeline/eventos_caixa.py` | `3825d1dbb37461b3606401d65cf185799a0f6abb36b7623bc185219262d750fe` (rc6: ações em circulação, FRE, filtro de valores) |
| `pipeline/eventos_momento.py` | `93d7f8dc0a01f4958db4f656e5d9417b7fd5d06eac77538ad8130383914f9cd3` (novo: data de pagamento e data-limite) |
| `pipeline/eventos_sim.py` | `938dabf2a68b77fe83ef44924dba24d8b2c8f75b909e4d8e1e383effd7229bfe` (rc6: momento do pagamento e crédito estimado) |
| `pipeline/pit.py` | `833c3b73a696e6408bb90b6bf5e4a1994b898ba3d2ba5d6156d076fb5740d487` (rc6: identificação do valor de mercado, N, proventos pagos, J5) |
| `pipeline/trava.py` | `b2171989a1f4cb96db2cbe0233a9215ea1c04b2f6d3090740e08308e9bb73fc7` (rc6: liberação conferida pelo registro) |
| `etapa0/sinais.py` | `7426a6803a919492032f7112a15f140da1763cf1d3e3db908273b6715e792b57` (rc6: chaves de decomposição) |
| `etapa0/motor.py` | `51468081c4e33e4f59fc1cef987664d3a68edc2edf38c5d504ae5cc07d70dc4a` (rc6: B1, 10 tentativas, caixa de estimativas) |
| `etapa0/rodar.py` | `138dbff0931ca0376f40bcd607701b3ded1fc2f780a5513264b345221ff85f75` (rc6: --liberado-rc6, --momento, chaves de decomposição) |
| `base/relatorio_sinais.md` | `95dfbaa53c9692405be8efd72f0e151a47c1ce24d2f1a84b59e44e844e01ed77` (escolhas I1–I28, parte do protocolo (seção 1.11)) |
| `base/aprovacao_j2_final.md` | `f8515242a0df8e4500245c07be53fecf5b5b79eb64df2d34e5ab915366aa4607` |
| `base/aprovacao_j5_final.md` | `7ff609a68b48c70e997db819ccfb8c62d4364301b58fada1dfe51649347ed3fb` |
| `base/aprovacao_metodologia.md` | `88a70d23f906db9021ff05489824b3c709143bf9d47b8ecf5c146d86612eb25a` |
| `base/aprovacao_metodologia_rc6.md` | `b106ce68de8dcecab72099465cbcd4c609cbaabd25ed3b5e34ccd3878b29770a` |

Os demais arquivos (`*_relatorio.py`, `eventos_*.py`, `aprov_*.py`, `tests_pit/`, `tests_sinais/`, `tests_metodologia/`) ficam no repositório com o mesmo commit. O código ainda pode mudar por correção de dados ou de implementação antes do primeiro resultado da v3. Cada mudança fica registrada aqui, com o motivo. A especificação não muda depois da etapa 0.

### Histórico

| Versão | SHA-256 | Registrada em | Situação |
|---|---|---|---|
| 3.0-rc5 | `fd54acf216ecb6a3d70f8914e29822a59b9ae2aa4f695b3edcd5cb1d4cd791eb` | 3 de novembro de 2026, por volta da 0h50 | Substituída pela rc6 antes de qualquer resultado, por causa da revisão externa 7. Texto preservado em `docs/modelo-quantamental-v3-rc5.md`. Casos: 56 de 56 e 360 simulações sem falha. Código de então: `pipeline/pit.py` `a66b89fc…7fae`, `qmodv3/sim.py` `7fc3396b…6802` |
| 3.0-rc4 | `27b1bcada5e4a5491661d5b27da9a17ed7bf6e86fb6f08c79758f950b76e7480` | 2 de novembro de 2026, por volta das 22h25 | Substituída pela rc5 antes de qualquer resultado. Texto em `docs/modelo-quantamental-v3-rc4.md`. Casos: 56 de 56 e 360 simulações sem falha, reproduzidos no PC do autor (Python 3.10) |
| 3.0-rc3 | `f049a8b52bd0c4fec397270c3cf3b28bc7db191da7cdfae31cbcff57935c51fb` | 2 de novembro de 2026, por volta das 22h | Substituída pela rc4 antes de qualquer resultado. Texto em `docs/modelo-quantamental-v3-rc3.md`. Casos: 55 de 55; código de então: `tests/test_mecanica.py` `a3f283bb…b2229` |
| 3.0-rc2 | `fd39d1c0e104d4a5a4323fe3189f96601b2b34070e36aab5e100c71f24421728` | 2 de novembro de 2026, à noite | Substituída pela rc3 antes de qualquer resultado. Texto em `docs/modelo-quantamental-v3-rc2.md` |
| 3.0-rc1 | Não consta deste registro | — | Substituída pela rc2 antes de qualquer resultado |

### Fixado depois do registro da rc6 e antes de qualquer resultado (3/11/2026, por volta das 3h25)

São detalhes de implementação que a especificação não fixava. Não mudam o protocolo.

**Benchmarks da seção 14.3** (`qmodv3/benchmarks.py`, hash registrado com o resultado):

- **Fluxos:** os mesmos aportes das estratégias (R$ 1.000 em cada fim de mês, de 29/06/2018 a 30/10/2026), patrimônio inicial zero.
- **Igual-ponderada point-in-time:** em cada fim de mês, as empresas incluídas em $U_t$, pelo instrumento negociado, com peso igual e rebalanceamento mensal.
  - Retorno total do fechamento de $t$ ao do fim de mês seguinte: desdobramentos e bonificações na data-ex; proventos reinvestidos na data-ex, pelo valor da seção 3.5, com JCP líquido de 15%; incorporação em ações pela relação documentada; saída pela seção 3.6, com o restante do mês em CDI; suspensa pelo último preço.
  - Empresa-mês com evento de quantidade não reconciliado: fora da média do mês, contada.
  - Sem custos e sem impostos, como no backtest da v2.1.
- **Ponderada por valor de mercado:** igual, com pesos pelo valor de mercado em $t$. Fora quem tem valor de mercado não identificado.
- **Ibovespa** (retorno total), **IDIV** e **CDI**, com os mesmos aportes.
- **Exposição (D)** e **mistura estática:** pela fração em ações da estratégia (seção 14.3).
- **Métricas:** as da seção 14.4, calculadas como no relatório da v2.1, para que a etapa 0 seja comparável:
  - TWR mensal pelo patrimônio antes do aporte;
  - CAGR, volatilidade, Sharpe contra o CDI e queda máxima;
  - TIR do investidor e patrimônio final;
  - excesso médio anualizado contra um benchmark, com a estatística t.

**Etapa 0: configurações rodadas** (seções 12.1 e 12.4). Todas na base corrigida, com os sinais da v2.1 recalculados sobre o código da rc6:

| # | Configuração | Papel |
|---|---|---|
| 0 | Adaptada (as quatro adaptações), execução da v2.1, eventos e saídas no cenário-base, pagamento na data-limite | **Resultado da etapa 0** |
| 1 | Literal (sem as quatro adaptações; o código pelo período inteiro olha à frente) | Decomposição |
| 2–5 | Literal + cada adaptação sozinha (código pelos 63 pregões; capex ausente; bancos só pelo lucro; units) | Decomposição |
| 6 | Adaptada com a execução da seção 3.1 | Sensibilidade |
| 7–8 | Adaptada com os estimados a 50% e a zero | Cenários de valor |
| 9 | Adaptada com o pagamento na data presumida | Cenário de momento |
| 10–11 | Adaptada com as saídas sem documento nos cenários pessimista e otimista | Cenários de saída |

Total: 12 configurações da etapa 0. Entram na contagem da seção 12.4.

**Correções antes do primeiro resultado (3/11/2026, por volta das 3h45).** As 12 configurações da etapa 0 rodaram uma vez, às 3h20. A rodada dos benchmarks achou erros, e as saídas foram postas de lado **sem que nenhuma métrica delas tivesse sido calculada ou lida**. Os erros:

- os dois motores (etapa 0 e v3) não creditavam a parte em dinheiro das incorporações mistas (ex.: Fibria, R$ 50,20 por ação);
- havia eventos com termos errados, como a cisão do GPA em 2023 registrada como 1 VALE3 por ação e a incorporação da CESP em 2022.

A etapa 0 roda de novo depois das correções, com as mesmas 12 configurações. A contagem da seção 12.4 registra as duas rodadas.

**Segunda rodada da etapa 0 (3/11/2026, por volta das 17h35).** As correções feitas antes dela:

- os dois motores passaram a creditar o dinheiro das incorporações mistas;
- eventos corrigidos, com fonte registrada em `relatorio_eventos.md`, seção 12: cisão do GPA (BDR EXCO32), CESP (relação de 1,544114 AURE3 + R$ 0,40), restituição e FII da BR Properties, TESA3, VAMO3 e BBRK3;
- nos benchmarks, a varredura das empresas-mês acima de 50% não deixou caso sem explicação.

Testes antes da rodada: mecânica 58/58, propriedades 360/0, caixa de estimativas 6/6, camada PIT e motor da etapa 0 sem falha, testes da rc6 do revisor 25/25, benchmarks 19/19 e 3/3. Sinais da v2.1 recalculados, e as 12 configurações rodadas uma vez. Código e dados dessa rodada:

| Arquivo | SHA-256 |
|---|---|
| `qmodv3/sim.py` | `a0ae38bacff31ec6614786cea8c3a9d4399eb1383f0728285ffeafcec7b74e8c` |
| `qmodv3/benchmarks.py` | `bf6b6a1c18c60845b357d063f410ea685bf21ee97d52a7c8217de6ebb1f8ef15` |
| `etapa0/motor.py` | `97bd036e65f9bd689cf9c01cc5a717ef188a97a80967f8706530bb0d393aa7dc` |
| `etapa0/sinais.py` | `7426a6803a919492032f7112a15f140da1763cf1d3e3db908273b6715e792b57` |
| `etapa0/rodar.py` | `138dbff0931ca0376f40bcd607701b3ded1fc2f780a5513264b345221ff85f75` |
| `etapa0/relatorio.py` | `4bfe3e6edede076331b6c1c48bb834c883da86ff144c7d6f717a4430695dec27` |
| `pipeline/eventos_sim.py` | `a5851abde1a173b2f94f96a74a6e0478d59d942fa914055d736fc76f495e31ed` |
| `pipeline/eventos_docs.py` | `549ffb67f87bd35623b06ebf27a83ab8c7e8b5e0f593f1b1758637ff24cc7671` |
| `pipeline/eventos_caixa.py` | `3825d1dbb37461b3606401d65cf185799a0f6abb36b7623bc185219262d750fe` |
| `pipeline/eventos_momento.py` | `93d7f8dc0a01f4958db4f656e5d9417b7fd5d06eac77538ad8130383914f9cd3` |
| `pipeline/eventos_base.py` | `14e45c11c3ea26c7d6d7493ae8f77a5ef7a259194da3904df930cf375e8db7b2` |
| `pipeline/pit.py` | `833c3b73a696e6408bb90b6bf5e4a1994b898ba3d2ba5d6156d076fb5740d487` |
| `pipeline/trava.py` | `b2171989a1f4cb96db2cbe0233a9215ea1c04b2f6d3090740e08308e9bb73fc7` |
| `pipeline/cvm_financeiro.py` | `d0a347409f707d5b7eb6d922886bb7895cf3ae8653b9ac3945c50fc2c96c2cff` |
| `qmodv3/sinais.py` | `0fb477c13e576013e2309d5890a7b4ef0a290167ab1c78e8b2b29e518f11d61c` |
| `tests/test_mecanica.py` | `0a02f9022cfb271cec5d9872660f629c1a4458c6d65acf6233f4c9c2f6962fb4` |
| `tests/test_propriedades.py` | `7c3a62010eea15536f2e0f25151427cf08cc1f48ea330e7632efd13b589fcfe8` |
| `base/documentos_eventos.csv` | `30ca811ff808cf7ae5f110cd396e97778d819295a0898db096bc9c54dfbad370` |
| `base/documentos_eventos_2.csv` | `c061430dac6cebaf7e21dd49fd365c6d088b0cf37f63d2be23a8ab2baddc0a95` |
| `base/documentos_saidas.csv` | `a7698d32d0a56c76245e5a4f2d92234a27f282eb14937a86b2f99fd38b1a7695` |
| `base/documentos_pagamento.csv` | `e6023a3ebf23f8da08a8261be7030349c82e4b424de0b22b04df75c6f8db540c` |

### Primeiro resultado: etapa 0 (3/11/2026, por volta das 17h40)

- Relatório: `base/relatorio_etapa0.md`, SHA-256 `96ea09eb347598b10fae2c00923549119854c2764d2acb062bd924e81726b258`. Valores: `base/etapa0_resultado.json`, SHA-256 `72b597fd646c8c8eafd7bbf28c3aa01ded8f61fb9cfbdc46e1dd3926ccc7d7ef`. Gerador: `etapa0/relatorio.py`.
- **A partir daqui, o protocolo 3.0-rc6 não muda** (seção 14.1). Correções de código ou de dados que vierem depois ficam registradas aqui, com o motivo. A configuração afetada é rodada de novo, e as duas versões são relatadas.
- **Configurações contadas** (seção 12.4): 12 da etapa 0, na segunda rodada. As 12 da primeira rodada foram descartadas sem leitura e também são contadas: 24 no total.

## Declaração de uso prévio dos dados

- **Período jun/2018–out/2026:** já observado no backtest da v2.1 (retornos, critérios, variantes). É **desenvolvimento**.
- **Período jul/2012–mai/2018 (amostra reservada)**
  - Nenhum retorno de estratégia, carteira ou critério foi calculado nesse período.
  - Fundamentos de 2012–2017 e a trava de confirmação, reconstruída desde 31/05/2017, entraram só como janela de entrada das decisões a partir de jun/2018.
  - Na montagem da base (rc5), COTAHIST, DFP/ITR, FCA/FRE/IPE, CDI, IPCA, Tesouro, NEFIN e IDIV de 2008–2026 foram lidos e limpos. Na janela reservada, só se contaram linhas e se mediu qualidade.
  - Razões de preço só nas datas candidatas a evento, para reconciliação; nenhum retorno, volatilidade ou estatística de desempenho.
  - Relatórios do auditor da janela foram lidos para medir o erro do J2.
- **Na rc6**
  - Proventos estimados e ações em circulação foram corrigidos em toda a base 2008–2026, só como dado.
  - Datas de pagamento foram pesquisadas na web, com o link registrado.
  - As variantes do J5 e a identificação do valor de mercado foram medidas só em contagens de sinais no desenvolvimento, sem retorno.
- **Conhecimento histórico:** o autor e o modelo conhecem os acontecimentos de 2012–2018. A amostra é reservada nos dados, não na memória (seção 14.1 da especificação).
- **Testes de mecânica:** usaram só dados sintéticos.

**Regra:** qualquer alteração deste protocolo antes do primeiro resultado da v3 gera uma nova versão (3.0-rc7, …), com novo hash registrado aqui, sem apagar as anteriores. A etapa 0 é o primeiro resultado de desenvolvimento. Depois dela, o protocolo não muda.

## Pré-registro 2: modelo final

*Pendente.* Registrar aqui, ao fim do desenvolvimento e **antes** de abrir jul/2012–mai/2018:

- as camadas aceitas;
- os parâmetros;
- o número total de configurações rodadas;
- o commit do código;
- o SHA-256.
