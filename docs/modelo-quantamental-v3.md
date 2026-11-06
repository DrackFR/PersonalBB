# Modelo Quantamental Pessoal v3

**Versão:** 3.0-rc6. Protocolo de desenvolvimento pré-registrado, antes de qualquer teste de desempenho.
**Data:** 3 de novembro de 2026
**Substitui:** 3.0-rc5 (SHA-256 `fd54acf2…cd791eb`, preservada no registro e em `docs/modelo-quantamental-v3-rc5.md`), 3.0-rc4 (SHA-256 `27b1bcad…b76e7480`, em `docs/modelo-quantamental-v3-rc4.md`), 3.0-rc3 (SHA-256 `f049a8b5…935c51fb`, em `docs/modelo-quantamental-v3-rc3.md`), 3.0-rc2 (SHA-256 `fd39d1c0…4421728`, em `docs/modelo-quantamental-v3-rc2.md`), 3.0-rc1, v2.1 (`docs/modelo-quantamental-v2.md`) e o backtest `docs/qmod-backtest-v2.1.pdf`

**Pré-registro em duas etapas** (seção 14.1):

1. **Protocolo** (este documento): congelado agora. Mudanças só em nova versão, registrada antes de qualquer resultado.
2. **Modelo final:** congelado ao fim do desenvolvimento, pela regra da seção 12, **antes** de abrir a amostra reservada.

> Metodologia pessoal experimental. Não é recomendação de investimento.

---

## 0. Resumo

O princípio da tese continua: **qualidade primeiro, sem pagar caro, carteira diversificada, aportes regulares e compras em quedas de mercado.** O que muda é como cada parte é medida, executada e testada.

| Tema | v2.1 | v3 |
|---|---|---|
| Qualidade | 11 checks binários; idade, tamanho e setor podiam compensar falta de rentabilidade | **Filtro de sobrevivência** eliminatório + **nota contínua em 5 dimensões**, relativa ao setor, com métricas essenciais e cobertura mínima |
| Dividendos | Obrigatórios em 4 de 5 anos | Uma das formas de criar valor para o acionista, ao lado do reinvestimento com retorno alto. Distribuição acima do caixa gerado é penalizada |
| Preço nas compras ordinárias | Percentil relativo; Graham/Bazin só referência | Triagem por *yields* relativos ao setor. **Valor conservador e valuation reverso como diagnóstico**, sem bloquear empresas de crescimento (decisão sua na v2.1). O bloqueio absoluto vira experimento |
| Preço nas compras extras (crise) | — | **Margem de segurança mínima** sobre um valor conservador calculado em termos nominais, com WACC para não financeiras e custo do capital próprio para financeiras |
| Quedas | Não tratadas | **Reserva finita** (10% do patrimônio), liberada em etapas. Compras extras exigem teste de sobrevivência no estresse e margem de segurança. Queda isolada de uma empresa, além do que o beta explica, aciona uma trava de confirmação |
| Carteira | ~70 empresas | Pesos iguais. **Concentração (20 ou 40) é hipótese** e só entra se demonstrar benefício no desenvolvimento |
| Limites | Teto só para compras | Limite de compra, banda tolerada e limite obrigatório, por empresa, setor e grupo econômico |
| Execução | Fracionária, no próprio fechamento do sinal | Ações inteiras no primeiro pregão negociado após o sinal; custos reservados antes do arredondamento; IR; ativos suspensos ficam na carteira até o evento econômico |
| Eventos | Inferidos ou ignorados | **Comprovados × estimados**. Datas-ex pelos registros da B3 (`ESPECI`/`DISMES` do COTAHIST); cenários para o que não puder ser reconstruído |
| Conclusão | "Tese confirmada" se excesso > 0 | Rótulos graduados com **vantagem mínima economicamente relevante** e invariância aos cenários de dados |
| Teste | 2018–2026 tratado como teste | 2018–2026 = desenvolvimento; jul/2012–mai/2018 = **amostra retrospectiva reservada**; acompanhamento prospectivo a partir de nov/2026 |

---

## 1. Diagnóstico

### 1.1. Falhas encontradas no backtest e na auditoria da v2.1

| # | Falha | Evidência | Correção na v3 |
|---|---|---|---|
| F1 | **Universo sobrevivente** | Só as 114 ações com preço no banco; 9 das 10 maiores altas reprovaram no filtro | Universo point-in-time (COTAHIST) com saídas da bolsa. O mesmo desenho roda com e sem sobrevivência (seção 14.5) |
| F2 | **Sem aposta ativa** | ~70 empresas; a v2.1 rendeu o mesmo que a igual-ponderada das elegíveis | Concentração tratada como **hipótese** (20 e 40 contra todas as elegíveis), testada no desenvolvimento (seção 12) |
| F3 | **Checks binários** | ROE de 10,1% e de 40% valiam o mesmo | Métricas contínuas ranqueadas no setor (seção 5) |
| F4 | **Atributos desejáveis compensavam insolvência** | Bastavam 5 de 9 checks | Filtro de sobrevivência eliminatório separado da nota (seção 4) |
| F5 | **Tamanho e idade como qualidade** | 4 de 11 checks; 91% passavam em "setor centenário" | Saem da nota; liquidez é só condição de execução |
| F6 | **Dívida com corte absoluto; bancos sem regra** | Concessionárias penalizadas; bancos "sem dado" | Limites por tipo de setor, liquidez de curto prazo, estresse; métricas próprias para financeiras |
| F7 | **Dados defasados** | DFP anual, revisão em junho | Últimos 12 meses (ITR), sinais mensais, revisões trimestrais |
| F8 | **Valuation só relativo** | O percentil relativo sempre acha "baratas" | Valor conservador absoluto e valuation reverso, como diagnóstico e na compra extra (seção 6.3) |
| F9 | **Graham/Bazin pelo maior valor** | Qualquer estimativa alta liberava a compra | Sai do núcleo; é só referência (seção 6.4) |
| F10 | **Venda lenta** | Duas revisões anuais fora | Revisões trimestrais e extraordinárias (seção 10) |
| F11 | **Controles de carteira incompletos** | Sem desenquadramento setorial | Limite de compra, banda e limite obrigatório (seção 9.3) |
| F12 | **Contagem de ações ruidosa** | Erros de unidade; com outra fonte de contagem, 10,2% → 6,5% (é sensibilidade, não o retorno verdadeiro) | Valor de mercado por classe e reconciliação entre fontes (seção 3.4) |
| F13 | **Eventos valorizados pela queda de preço** | Bradespar | Relação oficial e preço do ativo entregue (seção 3.5) |
| F14 | **Caixa misturado ao valuation** | 19% de caixa na variante Graham/Bazin | Benchmark de exposição e reserva com calendário fixo (seção 14.3) |
| F15 | **Execução e escala idealizadas** | Frações, mesmo fechamento, sem impostos | Seções 9.7 e 11 |
| F16 | **Período de teste contaminado** | 2018–2026 já observado e usado no redesenho | Desenvolvimento; validação na amostra reservada e no acompanhamento prospectivo (seção 14.1) |

### 1.2. Revisão externa 1 (15 pontos sobre o PDF da v2.1)

| # | Ponto | Situação na v2.1 | Tratamento na v3 |
|---|---|---|---|
| 1 | Crescimento do lucro aceita prejuízo maior | **Errata:** o código exigia os dois lucros positivos (`backtest.py`, linha 168); o PDF não documentava. A recuperação não era capturada | Domínio positivo; recuperação por ΔROIC e margem (seção 5.3) |
| 2 | Idade e tamanho compensam insolvência | Confirmado | F4, F5 |
| 3 | Bancos sem métricas de qualidade | Confirmado | Seção 5.4 |
| 4 | Graham/Bazin pelo máximo | Confirmado | F9 |
| 5 | V sem escalar definido | Ambiguidade de notação | Seção 6.2 |
| 6 | Base de preço × quantidade | Equivalência algébrica confirmada pela auditoria; o problema real era o ruído da contagem | F12 |
| 7 | Bradespar | Confirmado | F13 |
| 8 | Controles de carteira | Confirmado | F10, F11 |
| 9 | Sobra e filtro de compra | Implícito no código, ausente do texto | Seção 9.4 |
| 10 | Atribuição causal ao universo | Inferência excessiva | Seção 14.5 |
| 11 | "Vetos protegeriam contra quebras" | Hipótese | Seção 14.7 |
| 12 | Estatística | t simples; IC de 1 mês | Seção 14.6 |
| 13 | Caixa não isolado | Confirmado | F14 |
| 14 | Defasagem, execução e escala | Confirmado | F7, F15 |
| 15 | Auditoria contábil ≠ validação econômica | Confirmado | Seção 14.10 |

### 1.3. Revisão externa 2 (`analise-qmod-v3.html`)

**Incorporado:** 2018–2026 como desenvolvimento; valor de saída da bolsa por motivo; cinco dimensões de qualidade; dividendo como uma das formas de criar valor; valor conservador e valuation reverso; compras extras com sobrevivência e margem de segurança; reserva finita em etapas; experimentos sem reserva, com calendário, com gatilho e com exposição equivalente; cenário de perda de renda; pesos iguais como ponto de partida; impostos e drawdown diário; reexecução da v2.1 nos dados corrigidos; ausência de dado não é reprovação; circuit breaker como alerta.

**Ajustado na análise** (conferido no código e nos resultados):

- A sensibilidade à fonte de contagem de ações não estabelece o retorno verdadeiro.
- O defeito do crescimento era do texto, não do código.
- A conversão entre preço e quantidade estava correta.
- Caixa operacional + capex tem o sinal certo; é "caixa após investimentos", não FCFE.

### 1.4. Revisão externa 3 (sobre a 3.0-rc1)

| # | Ponto | Verificação | Correção nesta versão |
|---|---|---|---|
| 1 | Valuation reverso fora do domínio econômico; taxa única para empresa e patrimônio; real × nominal | **Confirmado.** Com NOPAT 10, EV 100, k 12% e ROIC 8%, $g^*=-8\%$ e o filtro aprovava | Casos por domínio, resultado "inconclusivo" que nunca autoriza compra, WACC para não financeiras, custo do capital próprio para financeiras, tudo em termos nominais (seção 6.3) |
| 2 | Estresse com FCO × 0,5 melhora FCO negativo | **Confirmado** (−100 vira −50) | $FCO-0{,}5\lvert FCO\rvert$; o mesmo para o EBITDA; liquidez de 12 meses com caixa livre e capex de manutenção; estresse de crédito para bancos (seção 9.6) |
| 3 | A trava dispara em crises; o déficit das compras extras ia até 10%, não até o alvo | **Confirmado** (mercado −30% e empresa −50% → −28,6%) | Trava pelo resíduo após o beta; duas vias de liberação; peso de crise explícito de até 1,5 × o alvo (seções 7 e 9.6) |
| 4 | Contabilidade da reserva aberta | **Confirmado** (os 15% ficavam sem destino quando a reserva estava cheia) | Transferência $T_t$, orçamentos separados, custos antes do arredondamento, ordens descartadas, base dos limites, estado inicial (seções 9.4 e 9.5) |
| 5 | Eventos estimados impedem chamar a base de point-in-time | **Procede** | Eventos comprovados × estimados; datas-ex pelos registros da B3; cenários; posição suspensa carregada até o evento; regra de materialidade (seções 3.5, 3.6 e 14.9) |
| 6 | "Tese confirmada" forte demais; coortes sobrepostas; pré-registro em duas etapas | **Procede** | Rótulos graduados com vantagem mínima; coortes com HAC e subconjuntos não sobrepostos; protocolo × modelo final (seções 14.1, 14.6 e 14.9) |
| 7 | Custo do risco premia subprovisionamento; MS ≥ 0% sem folga; ressalva → venda; dimensão com uma métrica; janelas; 20 empresas como hipótese | **Procede** | Custo do risco removido da nota; μ = 20% (30% em commodities); J2 dividido; métricas essenciais e cobertura; janelas mínimas por métrica; N como hipótese (seções 4, 5, 6 e 12) |

**Achados adicionais desta revisão:**

- **A fórmula de $g^*$ também erra no sentido oposto.** Com ROIC 20%, k 10%, NOPAT 10 e EV 40 (abaixo do capital investido de 50), $g^*=60\%$, e uma empresa barata aparecia como cara.
- **O valor só cresce com $g$ quando ROIC > k.** Com ROIC = k, a fórmula degenera.
- **Real × nominal:** a rc1 comparava ROIC contábil (nominal) com taxa real. Um ROIC de 15% "criava valor" contra 11% real, mas não contra os ~16% nominais equivalentes.
- **Estresse do EBITDA:** tinha o mesmo erro de sinal do FCO.
- **Pico de referência:** medir as quedas desde o pico de 2008 deixaria 2012–2017 inteiro "em episódio", com a reserva sem se formar. Os picos passam a contar a partir do início de cada simulação.
- **Consistência com uma decisão sua:** na v2.1 você escolheu que o preço absoluto **não bloqueia** compras, para não excluir empresas de crescimento. A rc1 contrariava isso nas compras ordinárias. Agora é diagnóstico, e o bloqueio vira experimento (seção 12).

### 1.5. Revisão externa 4 (sobre a 3.0-rc2)

Veredito da revisão: pronta para implementar e testar a mecânica; precisava de uma rc3 curta antes de qualquer resultado de desempenho, sem redesenhar a tese nem acrescentar indicadores. O revisor conferiu o SHA-256 da rc2 contra o registro.

| # | Ponto | Verificação | Correção nesta versão |
|---|---|---|---|
| 1 | Descontinuidade do valor conservador em ROIC = g | **Confirmado.** NOPAT 10, WACC 12%, g 6%: ROIC 6,005% → 0,14; ROIC 6,000% → 83,33 | Cenário sem crescimento calculado à parte, para todas, como diagnóstico. O cenário de crescimento só existe no seu domínio; fora dele, inconclusivo, e a compra extra é bloqueada (seção 6.3) |
| 2 | A etapa-base não satisfaz a definição de Q; contradição entre $E_t$ e a permanência | **Confirmado** | Cobertura pelas dimensões **ativas**; $Q_{base}=(D1+D3)/2$; lista = permanência + entradas (seções 5.1 e 8) |
| 3 | Seleção das camadas não totalmente mecânica | **Procede** | Tabela de dependências, vizinhos por camada, critérios por via (retorno ou risco), sequência da concentração, contrafactual por simulação completa (seção 12) |
| 4 | Compra extra cancelada podia migrar para o caixa operacional | **Confirmado** | Toda ordem carrega a conta de origem; até 5 ordinárias + 5 extras por mês (seções 9.4 e 9.6) |
| 5 | O bloqueio do experimento 8 misturava nominal e real | **Confirmado** | Regra contínua em valor, com 6% real convertido para nominal; $g^*_{real}$ na ficha (seção 6.3) |
| 6 | "Comprovado" exige associação inequívoca; a janela de 90 dias é imputação; desdobramento sem razão em carteira | **Procede** | Critério de cinco concordâncias; imputação rotulada; trajetória não validada (seção 3.5) |
| — | Pico de referência como convenção; momento da obrigação de corrigir limites | **Procede** | Convenção declarada e sensibilidade à data de início (seções 9.5 e 14.7); limites obrigatórios verificados todo fim de mês (seções 9.3, 10 e 14.9) |

**Achado adicional:** a regra de bloqueio do experimento 8 da rc2 trocava de critério no limiar "ROIC − WACC ≥ 1 p.p.", e a decisão podia mudar com uma variação mínima do ROIC. Agora é uma regra única em valor, contínua em ROIC = WACC.

**Próximo passo recomendado pela revisão** e adotado: testes de mecânica com casos controlados antes de qualquer rentabilidade (seção 14.11).

### 1.6. Testes de mecânica e auditoria da implementação (rc3)

Os casos da seção 14.11 foram escritos numa implementação de referência que usa só a biblioteca padrão do Python, com dados sintéticos e resultado calculado à mão. Depois, uma auditoria independente comparou o código com este texto. As duas etapas expuseram pontos em que o texto permitia implementações com números diferentes e pontos em que o código não seguia o texto. Todos foram decididos nesta versão.

**Ao escrever os casos:**

| # | Ponto | Decisão |
|---|---|---|
| 1 | A seção 3.1 dizia que a compra cancelada voltava ao caixa operacional, contrariando a conta de origem (seções 9.4 e 9.6) | Nada é debitado antes da execução; o cancelamento deixa o dinheiro na conta de origem (seção 3.1) |
| 2 | Ordem entre o início de um episódio e a transferência $T_t$ no mesmo fim de mês | O episódio é atualizado antes; no mês em que começa, $T_t=0$ (seção 9.4, passo 2) |
| 3 | Mínimo de R$ 100 verificado pelo orçamento na criação ou pelo valor na execução | Ordem por valor: enviada se a quantidade estimada ao preço de $t$ valer ≥ R$ 100; na execução basta $q\ge1$, com a quantidade pelo preço efetivo (seção 9.4, passo 10) |
| 4 | Base da verificação dos limites obrigatórios e arredondamento da venda | $W^{lim}_t$ depois do aporte e da transferência; a venda arredonda para cima, até o limite de compra (seção 9.3) |
| 5 | Dividendo imputado com posição que mudou dentro da janela | Credita-se a menor quantidade mantida na janela (seção 3.5) |
| 6 | Custo de aquisição na distribuição em espécie | Repartido pelos valores de mercado na data-ex; o custo total se conserva; frações em dinheiro (seção 3.5) |
| 7 | Desdobramento sem razão com ordem de compra pendente | As ordens de compra pendentes da empresa são canceladas (seção 3.5) |
| 8 | Saída da bolsa com termos documentados | Vale o valor documentado em todos os cenários (seção 3.6) |
| 9 | Informação crítica e evento não reconciliado nas compras extras | Exigidos também nelas (seção 9.6) |
| 10 | Regra de grupo na lista concentrada | Aplicada depois do preenchimento; a lista não é completada (seção 8) |
| 11 | IR: momento da apuração e prejuízo de mês isento | Apurado no fim do mês das vendas; prejuízo de qualquer mês é acumulado; ganho de mês isento não consome o prejuízo (seção 11) |
| 12 | Início da pausa de aportes no estresse pessoal | Aporte zero nos 12 fins de mês seguintes ao início de cada episódio (seção 14.8) |

**Na auditoria independente:**

| # | Ponto | Decisão |
|---|---|---|
| 13 | A soma $\sum g$ da repartição ordinária podia incluir empresas fora das 5 ordens, o que deixaria parada a maior parte de cada aporte | $\sum g$ soma só as 5 escolhidas; o aporte vai para elas, até os tetos (seções 9.4 e 9.7) |
| 14 | A pausa do estresse pessoal só acontecia na configuração com gatilhos, e A, B e C recebiam fluxos diferentes | O estado do episódio é acompanhado nas três configurações; a pausa vale para todas; só C mexe na reserva (seções 9.5 e 14.8) |
| 15 | A revisão extraordinária refazia a lista inteira, permitindo entradas quase todo mês | Só retira e vende a empresa com sinal eliminatório; entradas só nas revisões trimestrais (seções 8 e 10) |
| 16 | O pico de referência era medido desde o primeiro dado, não desde $t_0$, e pelos fechamentos diários | Fechamentos de fim de mês desde $t_0$; o pico diário vira sensibilidade (seções 9.5 e 14.7) |
| 17 | A correção do limite de setor ignorava as vendas já pedidas no mesmo fim de mês e vendia demais | A correção desconta as vendas já pedidas e as pendentes (seção 9.3) |
| 18 | Eventos com data sem pregão eram descartados sem aviso | Valem no primeiro pregão seguinte, marcados (seção 3.5) |
| 19 | A saída da bolsa era lançada no último negócio, antes de se saber que o papel não voltaria | Lançada na data de cancelamento do registro; até lá, a posição é carregada como suspensa (seção 3.6) |
| 20 | Compra extra em empresa com V indefinido | V indefinido bloqueia toda compra (seção 9.6) |
| 21 | Direitos de subscrição, troca de código, incorporação paga em ações e estresse de seguradoras sem implementação | Implementados como especificado; incorporação em ações não é alienação (seções 3.5, 9.6 e 11) |
| 22 | Imputação com desdobramento dentro da janela; vários eventos na mesma data | Quantidade em ações da data de pagamento; proventos por ação de antes do evento de quantidade (seção 3.5) |
| 23 | Espécie: papel recebido ainda sem preço, entrega menor que 1 ação, venda de ações que já estavam na carteira | Ações creditadas e custo repartido no primeiro preço; fração em dinheiro; vendem-se só as recebidas (seção 3.5) |
| 24 | Estresse de bancos: o que substitui a provisão ausente e o sinal da provisão; capex ausente nas não financeiras | Sem provisão, a perda é 1% do ativo; provisão em valor absoluto; sem capex, inconclusivo (seção 9.6) |
| 25 | Escolha e repartição das compras extras; redução pelo setor nas ordinárias | As 5 maiores déficit × (1 + MS), repartição proporcional com teto no déficit, que já desconta a ordinária do mês; redução proporcional pelo setor antes da escolha das 5 (seções 9.4 e 9.6) |
| 26 | Início do episódio nos vizinhos da etapa 6 | Coincide com o primeiro limiar das etapas e se desloca com elas (seção 9.5) |
| 27 | A fronteira WACC − g = 2 p.p. ficava inconclusiva no código, por arredondamento | Admissível, como o texto já dizia (seção 6.3) |
| 28 | Empresa sem setor, essencial com alternativa, lista concentrada com empresa eliminada | Sem setor nem macrogrupo, compara com todas; a alternativa conta como uma métrica; eliminadas nunca entram (seções 5.1, 5.3 e 8) |
| 29 | Frações, data do CDI e medida da exposição a eventos estimados | Frações vendidas entram no IR com custo proporcional; o CDI de cada pregão rende até o seguinte; exposição em meses-posição afetados (seções 9.1, 11 e 14.4) |

Depois das correções, os 55 casos passam. Um teste de mutação alterou o código em 55 pontos, um de cada vez, e os casos detectaram 54 alterações; a restante é equivalente (retira uma verificação redundante, sem mudar resultado). Um teste de propriedades com 360 simulações aleatórias, com todos os tipos de evento, não encontrou conta negativa, quantidade negativa nem diferença no razão de caixa.

Nenhuma decisão muda a tese, os parâmetros ou os critérios de aceitação. São definições que o texto deixava implícitas ou que o código não seguia.

### 1.7. Revisão externa 5 (sobre a 3.0-rc3)

Veredito da revisão: a rc3 está pronta para a integração dos dados reais e o desenvolvimento controlado, sem nova rodada ampla de reformulação. O revisor conferiu o SHA-256 da rc3 contra o registro. A revisão foi documental: não executou o código.

| # | Ponto | Verificação | Correção nesta versão |
|---|---|---|---|
| 1 | Pela sequência das etapas 6 e 7, o modelo final podia comprar nas crises sem margem de segurança, contrariando a tese (seção 2). E, se a reserva sem MS falhasse, a combinação reserva + MS não poderia entrar | **Procede** | **Decisão do autor:** a MS é condição obrigatória das compras extras. A etapa 6 testa a reserva com as compras extras completas (estresse e MS); a versão sem MS vira comparação informativa, sem efeito no modelo final (seção 12.1) |
| 2 | Testes de mecânica são evidência de engenharia, não de eficácia nem de que os campos da CVM foram bem interpretados | **Procede** | Nenhuma mudança no protocolo: a aprovação de dados (seção 14.10) confere a base contra os documentos originais. Os testes foram reproduzidos a partir dos arquivos registrados, no PC do autor |
| 3 | Problemas de dados não podem escolher que resultado se publica | **Procede** | Uma trajetória não validada torna o resultado inconclusivo e nunca é trocada por uma configuração mais fácil de reconstruir, nas camadas e no modelo final (seções 3.5, 12.2 e 14.9) |
| 4 | Com ROIC → g, o valor operacional tende a zero, mas $VC^g$ tende a −DL−NC | **Procede** | Texto corrigido (seção 6.3) |
| 5 | $V^{cap}$ só equivale a "$g^*_{real}$ > 6%" quando o limitador WACC − 2 p.p. não age | **Procede** | Texto corrigido (seção 6.3) |

**Observação do revisor:** um hash identifica o arquivo, mas não prova sozinho quando ele existia. Cada registro passa a ter um carimbo de tempo externo (seção 14.1).

### 1.8. Montagem da base real (rc5)

Os arquivos de 2008–2026 (COTAHIST, DFP, ITR, FCA, FRE, IPE, cadastro da CVM, CDI, IPCA, Tesouro Direto, NEFIN, IDIV) foram lidos e conferidos. Na amostra reservada só se contaram linhas e se mediu qualidade; nenhum retorno foi calculado. A leitura mostrou pontos em que o texto não bastava para uma implementação única. Todos foram decididos aqui, antes de qualquer resultado.

| # | Ponto | O que os dados mostram | Decisão |
|---|---|---|---|
| 1 | Versões dos documentos da CVM | Os arquivos abertos trazem só os números da **última versão** de cada documento, com o `DT_RECEB` dela. A "leitura mais antiga" da seção 3.1 não existe neles. Defasagem mediana entre a 1ª entrega e a última: 11 a 14 dias nos DFP (mais de 30 dias em 6% a 12% deles), 65 dias no FCA e 324 dias no FRE | Um documento só existe a partir do `DT_RECEB` da versão cujos números estão no arquivo; até lá vale o anterior. É conservador e não olha à frente (seção 3.1) |
| 2 | `DT_RECEB` não tem hora | — | Documento recebido no dia d só é usado a partir do pregão seguinte, para DFP, ITR, FCA, FRE e IPE (seção 3.1) |
| 3 | Últimos 12 meses sem o ITR do ano anterior | Não há ITR de 2010; há empresas recém-registradas e trocas entre consolidado e individual. Nos ITR de 2013 em diante, a cobertura do lucro dos 12 meses passa de 90% para 95% com a coluna comparativa | Na falta do ITR do ano anterior na mesma base, o acumulado do ano anterior vem da coluna comparativa do próprio ITR, que chega no mesmo `DT_RECEB`. Fica marcado (seção 3.3) |
| 4 | J2: os padrões aparecem em frases-padrão | Desde as NBC TA 570 e 700 (relatórios de 2016 em diante), todo relatório descreve a responsabilidade do auditor com "…se existe incerteza relevante… continuidade operacional…", e as revisões de ITR dizem "não expressamos opinião". A busca literal marcaria como continuidade 90% dos DFP de 2019 em diante | Regra mecânica revisada: retiram-se as frases-padrão; entram as variantes das revisões de ITR e o termo usado até 2015; continuidade exige os dois termos a até 400 caracteres, sem negação e sobre a própria companhia (seção 4). Uma primeira leitura cega de 55 relatórios achou 12 eliminações falsas em 30 e nenhuma eliminação perdida; a regra foi corrigida e medida de novo numa amostra nova de 95: **5 eliminações falsas em 50 (10%; intervalo de 90%: 5–19%) e nenhuma eliminação perdida em 45 (limite de 6%)**. Três dos cinco erros vinham da continuidade de uma controlada em conjunto citada por nome (Renova, na Light e na Cemig). A correção estreita que se seguiu só retira eliminações; os 51 relatórios de empresas do universo que mudaram de classe foram todos conferidos (Cemig, Light e CSN com Renova e Transnordestina; Gafisa; Enauta) |
| 5 | J2: relatório com ressalva e incerteza sobre continuidade | 353 relatórios têm as duas. Com a ordem "ressalva antes de continuidade", ficariam só com a trava | A classe segue o efeito: adversa, abstenção e continuidade (J2a) prevalecem sobre a ressalva (J2b) (seção 4) |
| 6 | Units no universo | Em jun/2019, BPAC3 e BPAC5 tinham negócios em 155 e 175 dos 252 pregões, e as ações ON e PN de Taesa, Alupar, Energisa e Santander somavam menos de R$ 1 mi/dia. As units (BPAC11, TAEE11, ALUP11, ENGI11, SANB11) negociavam todos os dias, com R$ 19 a 122 mi/dia. A regra da seção 3.2 deixaria essas empresas fora | Unit composta só de ações da própria empresa conta como instrumento da empresa nas regras 1 e 2 e pode ser a classe negociada. É uma **alteração material do universo**, não só correção de código: vale para o modelo, a etapa 0 e os benchmarks do mesmo universo, com uma empresa, uma posição, e sem duplicar capital nem proventos (seções 3.2 e 3.4) |
| 7 | Regimes especiais | Papéis de empresas em recuperação negociam fora do lote-padrão (`CODBDI` 05 a 09 e 58; GOLL4 em 338 pregões de 2024–2025) | A elegibilidade conta só o lote-padrão (`CODBDI` 02). Avaliação e vendas usam também os negócios em regime especial (seções 3.1 e 3.2) |
| 8 | Ações em circulação antes de 2020 | A composição do capital só existe nos DFP e ITR de 2020 em diante. O FRE traz o capital integralizado por classe e, numa tabela à parte, as ações em tesouraria no fim de cada exercício | Até 2019, N vem do capital integralizado do FRE menos a tesouraria do fim do último exercício informada no FRE, cada uma pela sua data de disponibilidade, marcado (seção 3.4) |
| 9 | Taxa de 10 anos | Em metade dos anos não há prefixado dos dois lados de 10 anos; o mais próximo fica a 0,5–1,2 ano. A base também guarda uma interpolação | Vale a regra que já estava na seção 6.3 (vencimento mais próximo de t + 10 anos), com famílias, empate e dias sem cotação definidos. A interpolação não é usada |
| 10 | IPCA de referência | O IBGE não divulga o IPCA num dia fixo, e o de out/2026 só sai em nov/2026 | O índice do mês m vale a partir do dia 15 do mês seguinte (na segunda-feira, se cair no fim de semana). A liquidez mínima usa o último índice divulgado até t e fica a preços de set/2026, o último divulgado na data deste protocolo (seções 3.2 e 13.1) |
| 11 | CDI em dias sem pregão | 63 dias úteis bancários entre 2008 e 2026 não tiveram pregão (feriados só da B3) | A taxa desses dias também rende, até o pregão seguinte (seção 9.1) |
| 12 | Fim das séries | NEFIN termina em 8/9/2026. O Ibovespa da fonte não tem 3 pregões (2/1/2012, 22/2/2012 e 20/11/2020) | A regressão em fatores usa os meses completos com fatores (até ago/2026) (seção 14.6). No Ibovespa repete-se o fechamento anterior, marcado (seção 15) |
| 13 | Motivos de cancelamento fora da tabela da seção 3.6 | "Atendimento às normas da Instrução CVM 361/02" (OPA para cancelamento, até 2009), "elisão por transformação" e normas anteriores a 2003 | OPA da 361/02 conta como cancelamento voluntário; transformação e normas antigas, como "outros" (seção 3.6) |
| 14 | Valor por ação da brapi | O campo `lastDatePrior` da brapi é a última data-com, e a data-ex é o pregão seguinte (98,6% dos proventos casam assim com a mudança de `DISMES`). O valor que a brapi entrega já vem ajustado por desdobramentos e bonificações posteriores | A data-ex é o pregão seguinte à data-com documentada. O valor na data-ex é o da brapi vezes a razão entre o fechamento cru do COTAHIST e o fechamento ajustado da brapi na data-com (seção 3.5) |
| 15 | Proventos sem valor por ação documentado | A brapi cobre cerca de 146 códigos atuais. Os demais, inclusive todos os deslistados, só têm totais anuais (FRE por classe até o exercício de 2021; dividendos e JCP pagos do DFC) e as datas-ex do COTAHIST. Repartindo o total do ano entre as datas-ex, o erro mediano por papel-ano é de 11% (62% dentro de ±25%), sem viés, mas por evento é grande | Três classes: **comprovado** (valor documentado e data-ex da B3); **estimado** (data-ex da B3, valor do total documentado do ano repartido em partes iguais, pago 28 dias depois); **imputado** (sem data-ex, regra da seção 3.5). Cenários do estimado: valor estimado, 50% e zero. Valores estimados nunca entram nos sinais (seções 3.3 e 3.5). *Data do caixa e filtro de valores revistos na rc6 (seção 1.10)* |
| 16 | Proventos nos sinais | Os sinais usam proventos (seções 5.3, 5.4 e 6.1), e o valor por ação só existe documentado para parte das empresas | Nos sinais, proventos são os dividendos e JCP pagos no fluxo de caixa (DFC), disponíveis pelo `DT_RECEB`, com o mesmo critério para todas as empresas. Os eventos por ação servem à contabilidade da carteira (seção 3.3) |
| 17 | Datas dos eventos de quantidade do FRE | O FRE traz a razão e a data de aprovação, não a data-ex. Entre a aprovação e o registro da B3 que confere, a mediana é de 3 dias e o percentil 95, de 69 | Vale como data-ex o primeiro registro da B3 com marcador de quantidade e razão de preço concordante em até 180 dias depois da aprovação. Além disso, o evento fica estimado (seção 3.5) |
| 18 | Duas fontes e a razão de preço | Um grupamento documentado por brapi e FRE (IRB, 30 para 1, jan/2023) saiu da faixa de ±15% porque a ação caiu muito naquele pregão | Duas fontes documentais independentes que concordam dispensam a razão de preço; o desvio fica registrado (seção 3.5) |
| 19 | Eventos sem razão documentada e saídas da bolsa | 113 eventos de quantidade, cisão ou restituição de empresas que estiveram no universo de desenvolvimento não têm razão na brapi nem no FRE. E 15 empresas líquidas saíram da B3 sem cancelar o registro (OPA de saída ou incorporação por troca de ações): Eletropaulo, Iguatemi, Omega, CESP, BR Malls, EDP, Cielo, AES Brasil, JBS, BRF, Santos Brasil, Serena, Zamp, Neoenergia e Rossi. Pela regra da seção 3.6, ficariam suspensas até o fim. O sistema da CVM não aceita acesso automático | A reconciliação aceita, além de brapi, FRE e fato relevante, os documentos da B3 (edital e resumo de OPA, avisos, ofícios), do RI da empresa e notícias que citem os termos oficiais, com o link registrado (confiança média para notícia). Saída com termos documentados é lançada na data documentada (liquidação da OPA, crédito das ações), com ou sem cancelamento do registro. Um candidato que o documento mostra não ser evento é descartado (seções 3.5 e 3.6) |
| 20 | Marcadores do `ESPECI` | Além de ED, EJ e EB, há EG (grupamento), ER (restituição/rendimento), EX (diversos), EC (cisão), ES (subscrição) e combinações, e o marcador persiste até o evento seguinte | O marcador só conta quando aparece junto da mudança de `DISMES`; a compatibilidade segue a tabela da seção 3.5 |
| 21 | Ações em circulação: leituras | Cerca de um terço das composições do capital no ITR/DFP vem em milhares; a regra de reconciliação, lida ao pé da letra, as descartaria. Aumentos de capital sem evento de quantidade (Taesa 2012, Gafisa, Log) congelariam N, porque toda leitura nova seria descartada. Documentos entregues depois de um desdobramento já trazem a quantidade nova (Copel 2021) | A reconciliação aceita a leitura ×1.000 quando ela cai em [0,67; 1,5], marcada. Duas leituras descartadas seguidas que concordam entre si viram a nova base. A data de referência do FRE é a da entrega; para a composição do ITR/DFP, vale também a da entrega, quando ela explica a quantidade. Eventos aprovados e ainda sem data-ex são desfeitos pela razão do FRE (seção 3.4) |
| 22 | Valor de mercado com várias classes | Empresas com PNA e PNB, ou com uma classe que nunca negociou | Cada classe pelo próprio preço; PN sem negócio usa o preço da PN mais negociada; classe que nunca negociou usa o preço da outra; tudo marcado (seção 3.4). *Revisto na rc6: hipótese explícita, preço residual pela unit, fim do preço defasado e consequência nas compras extras (seção 1.10)* |
| 23 | Unit sem composição legível | BPAC11 até abr/2021 não tinha composição legível no FCA | Aceita como unit da própria empresa pelo código do emissor no ISIN, marcada (seção 3.2) |
| 24 | Capex das concessões e outros mapeamentos | Distribuidoras, saneamento e rodovias investem por ativo de contrato (CPC 47) e ativo financeiro de concessão (ICPC 01), fora do imobilizado e do intangível. Sem isso, pareceriam empresas sem capex. A conferência independente achou ainda provisão de crédito de bancos ausente em 12% dos documentos, por redação não prevista, e o TTM dos bancos com 66% de cobertura, porque o ITR deles é individual e o DFP escolhido, consolidado | O capex inclui o investimento em ativo de contrato e ativo financeiro de concessão (seção 3.3). A regra da provisão foi ampliada (inclusive "perdas com ativos financeiros" do IFRS 9). O DFP passou a ser lido também na outra base, para o TTM sair na mesma base do ITR; a cobertura dos bancos foi a 91%. As regras de cada item estão no relatório de fundamentos |
| 25 | Etapa 0 | A v2.1 escolhia o código de cada empresa pelo volume médio do período inteiro, desde 2013, não tratava saídas da bolsa nem suspensões, executava no próprio fechamento do sinal, com frações, e usava zero quando faltava capex. A lista manual de estatais da v2.1 tinha o código errado da CESP e não tinha a Telebras; o FCA demora a registrar privatizações | As regras da v2.1 não mudam, inclusive a execução (fechamento do sinal, frações, 0,1%, sem IR). A execução da seção 3.1 é relatada como sensibilidade. O código de cada empresa é escolhido como na v2.1 (maior volume, sem units quando há ON ou PN), mas pelos 63 pregões anteriores a cada revisão. Universo, preços, eventos, saídas e suspensões seguem a seção 3. Capex ausente deixa o *yield* de caixa ausente. Estatal = FCA ou a lista manual da v2.1, com o código da CESP corrigido e a Telebras incluída. Os bancos não têm receita na base: os checks 3 e 10 da v2.1 usam, para eles, só o lucro (seção 12.1). *Na rc6, a etapa passa a se chamar "v2.1 adaptada à base histórica corrigida" e ganha uma decomposição entre dados e regras (seção 1.10)* |

Nenhuma decisão muda a tese, os parâmetros ou os critérios de aceitação. A implementação de cada regra de dados está em `research/qmod-v3/pipeline/`, com os hashes no registro, e a conferência contra os arquivos originais está nos relatórios de aprovação (seção 14.10).

### 1.9. Revisão externa 6 (sobre o rascunho da rc5)

A revisão leu o rascunho desta versão, as duas leituras cegas do J2 e a proposta para units. Não executou o código.

| # | Ponto | Verificação | Decisão nesta versão |
|---|---|---|---|
| 1 | Incerteza sobre continuidade de controlada ou investida: não eliminar a controladora automaticamente, mas distinguir risco localizado na investida de risco que compromete o grupo. Não basta achar o nome de uma controlada; é preciso saber a quem se refere a conclusão do auditor | **Procede** | Três resultados (seção 4): restrita à investida → alerta na ficha; sobre a companhia ou o grupo → J2a; alcance ambíguo → trava de compras até revisão. Outra conclusão eliminatória no mesmo relatório vale de qualquer modo. A ficha guarda garantias, compromissos de aporte, vencimento antecipado cruzado e dependência operacional. Os casos citados (Equatorial/Celpa, Cemig/Renova, CSN/Transnordestina) são exemplos documentados, não exceções por nome de empresa |
| 2 | Depois de novos ajustes, a amostra usada para medi-los vira desenvolvimento, e a regra alterada precisa de nova verificação independente, com regra congelada antes dos rótulos, DFP e ITR separados, erros por tipo e casos ambíguos à parte | **Procede** | As duas primeiras leituras (150 relatórios) ficam como desenvolvimento. A regra foi congelada (hash no registro) e verificada numa terceira leitura cega, com 103 relatórios novos de 56 empresas, DFP e ITR separados: **eliminações falsas 4 de 60 relatórios (6,7%; intervalo de 90%: 3,0–14,0%; 3 empresas) e eliminações perdidas 1 de 57 (1,8%; 0,4–7,5%)**; no DFP, 2 de 29 e 0 de 27; no ITR, 2 de 31 e 1 de 30. Todos os erros são de continuidade. Três correções estreitas (P1–P3) mudam só 10 relatórios de 5 empresas na população relevante; esses 10 foram relidos às cegas por outro leitor, misturados a 10 relatórios sem mudança. A regra corrigida acertou 9 dos 10 (a regra anterior errava os 10) e as 10 iscas; o décimo (Cemig, ITR de mar/2022) deixou de ser eliminação falsa, mas ficou como trava, e a leitura diz alerta. *Texto da rc5 corrigido na rc6:* as taxas da terceira leitura medem a regra congelada, não a versão final; a versão final difere dela nesses 10 relatórios da população relevante (seção 1.10, ponto 3) |
| 3 | Denominadores: "12 de 30" é taxa por empresa, e a amostra tinha 55 relatórios | **Esclarecido** | Era taxa por relatório: 30 dos 55 relatórios foram classificados J2a pela regra, e 12 deles eram falsos. As aprovações passam a dar o número de relatórios e o de empresas por trás de cada taxa |
| 4 | Os 353 relatórios com ressalva e continuidade precisam ser reclassificados, com os trechos justificativos preservados | **Procede** | Reclassificados pela ordem do efeito; a base guarda o trecho que justifica cada classe e os trechos de alerta (seção 4) |
| 5 | Units: uma empresa, uma posição; liquidez do instrumento executado; composição histórica; capital e proventos sem duplicação; marcar valor de mercado incerto quando as componentes negociam pouco; registrar como alteração material e aplicar aos comparativos | **Procede** | Seções 3.2 e 3.4 |

### 1.10. Revisão externa 7 (sobre a rc5 registrada)

A revisão foi documental: conferiu o hash da rc5 contra o registro, mas não executou o código nem leu os relatórios de auditoria citados. Os pontos foram conferidos no código e nos dados antes desta versão. A conferência achou ainda dois problemas de dados (no fim da tabela).

| # | Ponto | Verificação | Decisão nesta versão |
|---|---|---|---|
| 1 | O J2c trava compras na seção 4, mas as condições de compra das seções 9.4 e 9.6 só citavam sinal eliminatório e J2b. A especificação era contraditória | **Procede** | "Sem J2c" entra explicitamente nas duas condições. Não força venda. A integração entre a classificação do relatório e as ordens tem casos de teste para compra ordinária, compra extra e posição mantida (seção 14.11) |
| 2 | Proventos estimados: o total do ano e o número de eventos dependem de informação posterior à data simulada, e o pagamento presumido 28 dias depois da data-ex pode liberar caixa antes do pagamento verdadeiro. Esse caixa financia compras, muda pesos e abastece a reserva, mesmo sem entrar nos sinais | **Procede** | Seção 3.5: (i) prioridade a valor, data-ex e pagamento documentados, inclusive a data de pagamento do FRE, que existia e não era usada; (ii) sem pagamento documentado, o caixa entra na **data-limite**, a última que os documentos sustentam, e nunca antes; (iii) o caixa vindo de estimativas é rastreado separadamente nas contas e nas compras; (iv) as trajetórias com esses créditos são reconstruções; (v) cenário de momento (data presumida) ao lado dos cenários de valor; (vi) conclusão que mude entre os cenários fica inconclusiva, inclusive na aceitação de camadas (seções 12.2 e 14.9). No desenvolvimento, 5.936 proventos têm pagamento documentado e 960 ficam na data-limite: 934 estimados pelo DFC e 26 comprovados sem data. Das 22 datas da brapi que faltavam, 3 foram documentadas, inclusive o JCP da Vale de dez/2019, suspenso depois de Brumadinho e pago em ago/2020, e 1 tem prazo documentado. Nos totais do DFC, a data-limite cai, em mediana, 171 dias depois da antiga data presumida |
| 3 | J2: "4 de 60" e "1 de 57" são métricas diferentes da taxa de eliminação de não eliminatórios (4 de 46); publicar a matriz e os denominadores; retirar a afirmação de que as taxas da terceira leitura são estimativa conservadora da regra final | **Procede**, com uma precisão | A matriz é 56 / 4 / 1 / 42 e foi publicada com as três métricas (`aprovacao_j2_final.md`). A precisão: a amostra foi estratificada pela classificação da regra, então 4 de 46 é uma taxa da amostra. Ponderada pela população relevante, a regra elimina indevidamente cerca de 8 de 9.800 relatórios não eliminatórios (~0,1%). A perda de eliminatórios na população é mal medida (um caso). O relato passa a separar a regra congelada, as correções posteriores com a conferência dos 10 relatórios afetados e os limites da evidência sobre a versão final |
| 4 | Units: "preço implícito" (preço da unit ÷ ações) supõe preços iguais entre as classes e não os identifica. Explicitar a hipótese, reconciliar preços contemporâneos quando possível, medir a sensibilidade e dar consequência à incerteza nas compras com margem de segurança | **Procede**, e vai além das units | Nos dados, o preço implícito só era usado em uma empresa (BR Partners, 38 empresas-mês), e a reconciliação não teria caso aplicável. Mas a mesma hipótese aparecia na classe que nunca negociou (preço da outra classe) e, pior, num **preço próprio defasado**. Exemplo: Schulz em jun/2024, com a ON pelo último negócio, de set/2022, a 4,7 vezes o preço da PN do dia. Seção 3.4: preço residual pela unit quando identificável; senão, hipótese explícita de preço igual por ação, marcada; fim do preço defasado. Sob hipótese, sem compras extras; sem nenhum instrumento negociado, V indefinido. Em 17.056 empresas-mês do desenvolvimento: 16.263 com preço próprio (151 delas com menos de 5% das ações pela hipótese), 726 sob hipótese (21 empresas; as que mais aparecem são ABC Brasil, Banco Pan, Azul, Schulz e Gol), 67 não identificadas e nenhuma pelo residual. Dos 207 casos de preço defasado da rc5, 128 viram hipótese, 67 não identificado e 12 próprio. A classe sem preço a 0,8 e a 1,25 vez muda o valor de mercado em 11,5% e 14,4% na mediana. O último preço próprio, quando existe, muda 74% na mediana |
| 5 | A etapa 0 não é "v2.1 sem mudanças": código escolhido pelos 63 pregões anteriores, capex ausente deixa de ser zero, bancos só pelo lucro e universo com units mudam a seleção | **Procede** | A etapa passa a se chamar **v2.1 adaptada à base histórica corrigida**. Ela é decomposta: a v2.1 literal na base nova, cada adaptação sozinha e todas juntas. Nenhuma diferença é atribuída só aos dados (seção 12.1) |
| — | *Achado da conferência:* valores estimados implausíveis | — | Cinco proventos estimados da Enauta (QGEP3/ENAT3) valiam de 33% a 246% do preço: R$ 38,84 por ação em 2019, com a ação a R$ 15,76. A quantidade de ações vinha de um aumento de capital isolado do FRE: 10,4 milhões, em vez de 265,8 milhões. A mesma revisão achou mais três erros: linhas do FRE duplicadas entre versões, totais repetidos em ON e PN e montantes cerca de 1.000 vezes o DFC. Achou também 195 proventos com pagamento antes da data-ex, por datas erradas da brapi ou datas-ex deslocadas, que agora são zero. A base foi corrigida e ganhou o filtro de plausibilidade (seção 3.5). A fatia estimada do rendimento dos proventos no universo líquido caiu de 16,2% para 7,8% |

A arquitetura da tese, a margem de segurança obrigatória nas compras de crise e a distinção entre risco da investida, do grupo e alcance ambíguo não mudam. Nenhum indicador novo entra.

### 1.11. Escolhas fixadas na implementação dos sinais (rc6)

A camada de sinais foi implementada e conferida antes desta versão, sem nenhuma simulação. Onde o texto deixava espaço, as 28 escolhas de interpretação de `base/relatorio_sinais.md` (seção 2, I1–I28; hash no registro) **passam a fazer parte deste protocolo**. As principais:

- **Financeiras:** pelo plano de contas do documento (banco ou seguradora). Holdings no plano comercial seguem a tabela das não financeiras.
- **Pares:** grafias diferentes do mesmo setor CVM são unificadas.
- **Lucro:** em todos os sinais, é o dos controladores.
- **Emissão líquida:** o N conhecido em $t$ contra o conhecido em $t-3$ anos, nas unidades de $t$.
- **Grupos econômicos:** tabela datada, que só cresce com fatos documentados.
- **Pendências do motor:** a série de compra só do lote-padrão e a compra da classe negociada com posição em outra classe entram no motor antes da etapa 1, com casos de mecânica. Até lá, nenhuma simulação da v3 roda.

**J5: juros pagos (mudança metodológica da rc6, decisão do autor).** O J5 pretende medir a cobertura de encargos.

- **Por que mudou:** a despesa financeira bruta da rc5 (3.06.02) mistura variação cambial e derivativos com juros. Além disso, 8 empresas a informam como zero, o que deixava o J5 sem efeito para elas.
- **O ideal** seria a despesa bruta de juros por competência, que a base não traz de forma estruturada.
- **O que se usa:** os **juros pagos** do DFC. É uma aproximação diferente: segue o desembolso, e carência, postergação e o calendário de pagamentos deslocam o valor. Pode incluir juros capitalizados (IAS 7).
- **Definição:** juros pagos em caixa de empréstimos, financiamentos, debêntures, bonds, CRI e CCB e do passivo de arrendamento. O arrendamento entra porque, desde o IFRS 16, os juros dele também ficam fora do EBIT. Entram também as linhas que juntam esses juros a variação monetária, cambial ou encargos da mesma dívida. Linhas que juntam principal ficam fora.
- **Dado ausente** não vira zero nem aprovação (seção 4).
- **Resultado financeiro líquido (3.06):** fica como análise complementar, mostrado na ficha, sem entrar na decisão. Ele compensa despesas com receitas financeiras e pode esconder uma cobertura insuficiente.
- **Leituras cegas** (`aprovacao_j5_final.md`):
  - a primeira, com 120 documentos, achou problemas de definição e de busca, e virou desenvolvimento;
  - a segunda mediu a regra revista em 115 documentos novos. 93% das linhas usadas pela regra são juros pagos para o leitor (93 de 100), e a regra usou 89% das linhas de juros do leitor (93 de 105). Ponderado pela população, o total da regra fica a ±5% do do leitor em 95% dos documentos [86; 99], e o insumo do J5 muda de forma material em 4,8% [1,5; 14,3]. Nos casos materiais, a regra em geral não acha os juros e cai na regra de dado ausente, ou os subestima.
- **Efeito, medido só nos sinais, sem retorno** (média dos fins de mês de cada ano):
  - pela regra da rc5, o J5 eliminava 34 a 63 empresas;
  - pela da rc6, elimina 13 a 30, fica inconclusivo (trava de compras) em 5 a 8 e aprova pelo limite da despesa bruta em 4 a 10;
  - a sobreposição das listas de 40 e de 20 empresas com as da regra da rc5 fica entre 0,70 e 0,87 e entre 0,63 e 0,82.

---

## 2. A tese v3

*Investir, por meio de aportes regulares, em empresas capazes de criar valor por ação e de atravessar cenários adversos: rentáveis, que convertem lucro em caixa, financeiramente resilientes e que alocam bem o capital, devolvendo-o ao acionista ou reinvestindo com retorno alto. Não pagar caro por elas em relação aos pares. Em quedas expressivas do mercado, usar uma reserva de oportunidade definida antes, em etapas, só nas empresas que continuem sobrevivendo no estresse e cujo preço ofereça margem de segurança recalculada. Nunca depender de uma única empresa, setor ou grupo econômico. Não usar alavancagem nem a reserva de emergência pessoal.*

**Política de compras em períodos de forte desvalorização:**

> Mantenho aportes regulares em empresas com capacidade de criar valor por ação e atravessar cenários adversos. Quedas expressivas de mercado podem justificar compras adicionais quando a reavaliação dos fundamentos confirmar que a tese permanece válida e que o preço oferece margem de segurança suficiente. Antes de aumentar uma posição, reviso a geração de caixa, o endividamento, os vencimentos, a necessidade de financiamento e os efeitos da crise sobre o valor do negócio. A aprovação anterior da empresa não substitui essa revisão. As compras adicionais são feitas em etapas, com recursos definidos antes e respeitando os limites por empresa, setor e exposição total. Não uso alavancagem nem a reserva de emergência. Suspendo novos aportes quando houver deterioração material da tese, informação crítica insuficiente ou risco financeiro incompatível com a carteira. A intensidade da queda e o meu preço médio não determinam, sozinhos, a decisão de compra.

---

## 3. Universo e dados point-in-time

### 3.1. Datas e execução

- $t$: último pregão do mês (data do sinal).
- A ordem é executada no **fechamento do primeiro pregão após $t$ em que o papel tenha negócios** (`TOTNEG` > 0), em até 10 pregões. Uma compra não executada nesse prazo é cancelada. Como nada é debitado antes da execução, o dinheiro permanece na **conta de origem** da ordem (seção 9.4).
- Compras só executam no lote-padrão (`CODBDI` 02). Vendas e a avaliação das posições usam também os negócios em regime especial (`CODBDI` 05 a 09 e 58), onde ficam os papéis de empresas em recuperação.
- Compras são **ordens por valor**: a quantidade sai do preço de execução (seção 9.4, passo 10), e nenhuma conta fica negativa se o preço subir entre o sinal e a execução.
- Uma venda não executada fica pendente, e a posição continua na carteira até haver negócio ou um evento econômico (saída da bolsa, OPA, incorporação).
- Um documento da CVM só existe para o modelo **a partir do pregão seguinte ao seu `DT_RECEB`**. Os arquivos da CVM trazem só os números da última versão de cada documento: vale o `DT_RECEB` dessa versão, e até lá o documento anterior. A regra vale para DFP, ITR, FCA, FRE e IPE. Um registro que se repete em vários FRE vale a partir do primeiro deles que o traz.

### 3.2. Universo $U_t$

Uma empresa (código CVM) entra no universo se atender a todas as condições:

1. Tem ação ON, PN ou unit no mercado à vista (COTAHIST `TPMERC = 010`, `CODBDI = 02`), com negócios em ≥ 200 dos últimos 252 pregões.
2. Volume financeiro médio de 63 pregões no lote-padrão, somando as classes e as units (pregão sem negócio conta como zero), de pelo menos $R\$\,2\text{ mi}\times IPCA_t/IPCA_{set/2026}$. $IPCA_t$ é o último número-índice divulgado até $t$; o do mês m é considerado divulgado no dia 15 do mês seguinte (na segunda-feira, se cair no fim de semana).
3. Pelo menos 3 exercícios com DFP disponível.
4. Não é FII, ETF nem BDR. Uma unit só conta se for composta apenas de ações da própria empresa.

A classe negociada (ON, PN ou unit) é a de maior volume dos 63 pregões até a revisão trimestral, inclusive, como nas regras de liquidez. As séries são ligadas pelo **ISIN** (`CODISI`), de modo que trocas de código não as interrompem.

**Units** (alteração material do universo na rc5; vale também para a etapa 0 e para os benchmarks do mesmo universo):

- ON, PN e unit são instrumentos da mesma empresa: **uma empresa, uma posição**. Pesos, limites e sinais somam os instrumentos. As compras vão para a classe negociada, e uma troca da classe negociada não força venda.
- A unit pode cumprir sozinha as regras de negociação; não se exige liquidez das ações que a compõem para comprá-la.
- A composição de cada unit vale em cada data pela informada no FCA disponível, inclusive formação, mudança e desmembramento.

### 3.3. Demonstrações e fluxos dos últimos 12 meses

$$
X^{TTM}_q=X^{acum}_q+X^{FY}_{a-1}-X^{acum}_{q,\,a-1}
$$

Todas as partes precisam estar disponíveis em $t$ e na mesma base (consolidada ou individual); a data de disponibilidade é a da última parte. No 4º trimestre, vale o DFP. Na falta do ITR do ano anterior na mesma base, $X^{acum}_{q,\,a-1}$ vem da coluna do exercício anterior do próprio ITR, que chega com ele, e o valor fica marcado. O balanço é o mais recente disponível.

Contas: receita 3.01; lucro bruto 3.03; EBIT 3.05; despesa financeira 3.06.02; resultado financeiro líquido 3.06; juros pagos (linhas do DFC em 6.01.* ou 6.03.* identificadas como pagamento de juros de empréstimos, financiamentos e debêntures pela regra de `pipeline/cvm_financeiro.py`, com o hash no registro; linhas que misturam principal, ou de arrendamento sem empréstimo, não entram); lucro dos controladores 3.11.01 (ou 3.11/3.09); ativo total 1; caixa 1.01.01 + 1.01.02; dívida de curto prazo 2.01.04; dívida de longo prazo 2.02.01; PL dos controladores (PL menos não controladores); D&A (DFC 6.01.01.*); FCO 6.01; capex (saídas em 6.02.* de imobilizado e intangível e, nas concessões, de ativo de contrato e de ativo financeiro de concessão, com sinal negativo).

**Caixa livre de curto prazo** = caixa e aplicações, menos as linhas identificadas como restritas ou vinculadas pela descrição da conta.

**Caixa após investimentos** = FCO + capex. Não é FCFE.

**Proventos nos sinais** (seções 5.3, 5.4 e 6.1): dividendos e JCP pagos aos acionistas da companhia no fluxo de caixa (DFC, saídas de financiamento, sem não controladores), pela regra dos últimos 12 meses ou do exercício. Os eventos por ação (seção 3.5) servem à contabilidade da carteira e não entram nos sinais.

### 3.4. Valor de mercado

$$
MC_{i,t}=\sum_{c\in\{ON,PN\}}P^{cru}_{c,t}\,N_{c,t}
$$

- $P^{cru}$: preço de fechamento sem ajuste.
- $N_{c,t}$: ações em circulação da classe em vigor em $t$, sem as em tesouraria (não é *free float*).
- $N$ vem da composição do capital do ITR/DFP ou do FRE recebido até $t$, atualizada pelos eventos de quantidade com data-ex entre a referência do documento e $t$.
- Até 2019, os DFP e ITR não trazem a composição do capital. $N$ vem então do capital integralizado por classe do FRE, menos as ações em tesouraria no fim do último exercício informadas no FRE, cada uma a partir do primeiro FRE que a traz, e fica marcado.
- **Units, sem duplicação:** o valor de mercado soma só ON e PN, pelas quantidades em circulação, porque as ações das units já estão nelas. Proventos e eventos de uma unit seguem as ações que a compõem, pela composição vigente, salvo valor documentado para a própria unit; os dois caminhos são reconciliados.
- **Classe sem preço próprio** (sem negócio nos 21 pregões anteriores, ou nunca negociada). O último preço próprio anterior a isso **não é usado**. O preço da classe é:
  1. **identificado pelo residual da unit**, quando a unit e a outra classe negociaram no mesmo pregão dentro dos 21 (o mais recente com as duas): $P_x=(P_{unit}-n_y\,P_y)/n_x$, com $n_x$ e $n_y$ a composição vigente da unit. Supõe que a unit vale o pacote das ações que a compõem, o que a conversão entre unit e ações na B3 sustenta. O residual só vale se for positivo e ficar entre 0,5 e 2 vezes $P_y$;
  2. senão, dado pela **hipótese de preço igual por ação**: a classe recebe o preço por ação do instrumento negociado da empresa (a outra classe, ou o preço da unit dividido pelo número de ações que a compõem). É o preço que o comprador paga por ação, e a comparação por ação só é exata se as classes tiverem o mesmo direito econômico. O preço da unit, sozinho, não determina os de ON e PN separadamente.
- **Situação do valor de mercado:** *próprio* (todas as classes com preço próprio), *residual*, *sob hipótese* (alguma classe pela hipótese, com 5% ou mais das ações em circulação) ou *não identificado* (nenhum instrumento da empresa negociou nos 21 pregões).
  - **Sob hipótese:** V e os sinais são calculados, e as compras ordinárias seguem permitidas. **Compras extras não**, porque a margem de segurança não pode ser verificada (seção 9.6).
  - **Não identificado:** V fica indefinido, sem compras (seções 6.2 e 9.4). A posição é mantida.
- **Várias classes de PN:** a composição do capital só dá o total de PN, e todas as PN usam o preço da PN de maior volume, marcado. É a mesma hipótese entre preferenciais, sem consequência, porque a base não permite medir a parte de cada classe.
- **Sensibilidade:** o relatório da base mede, em cada empresa-mês sob hipótese, o valor de mercado com a classe sem preço a 0,8 e a 1,25 vez o preço da hipótese e, quando existe, pelo último preço próprio. O resultado relata a fração das compras ordinárias feitas em empresas sob hipótese (seção 14.4).

**Reconciliação de quantidades:** uma variação de $N$ fora de $[0{,}67;\,1{,}5]$ entre leituras precisa ser explicada por evento registrado. Caso contrário, a leitura é descartada e marcada.

### 3.5. Eventos: comprovados e estimados

A B3 informa que o COTAHIST não tem ajuste por proventos nem por eventos. Mas ele registra o **estado de direito** do papel:

- `DISMES`: número de sequência do papel correspondente ao estado de direito vigente.
- Sufixos de `ESPECI` no dia ex-evento: "ED" (ex-dividendo), "EJ" (ex-juros), "EB" (ex-bonificação) e outros.

Cada evento recebe uma classe:

| Classe | Critério |
|---|---|
| **Comprovado** | Associação inequívoca entre o registro da B3 e um evento documentado, com concordância de: (1) empresa e classe (ISIN); (2) tipo de evento (marcador do `ESPECI` na própria mudança de `DISMES`: ED, EJ, ER ou EX para proventos; EB ou EG para bonificação, desdobramento e grupamento; EC para cisão; o marcador persiste até o evento seguinte e por isso não conta fora da mudança); (3) data efetiva (mudança de `DISMES` na data-ex documentada ou, se não houve negócio nesse dia, no primeiro pregão seguinte, marcado; a data-ex é o pregão seguinte à data-com documentada; quando o documento só traz a aprovação, como o FRE, vale o primeiro registro concordante da B3 em até 180 dias); (4) valor ou razão de fonte documental (brapi, FRE, fato relevante, documento da B3 ou do RI, ou notícia que cite os termos oficiais, com o link registrado); (5) para eventos de quantidade, também a razão do preço cru em ±15%, dispensada quando duas fontes documentais independentes concordam. Eventos simultâneos na mesma data só são comprovados se **todos** estiverem documentados |
| **Estimado** | Falta a data registrada ou o valor documental, e foi preciso inferir. Notícia sem citação dos termos oficiais conta como estimado |

| Evento | Regra-base | Cenários para os estimados |
|---|---|---|
| Desdobramento, grupamento, bonificação | Razão do FRE/brapi; data-ex pelo registro da B3. Sem registro ou sem razão, **não se aplica pela data de aprovação**: a empresa não recebe compras (as ordens de compra pendentes dela são canceladas), e a trajetória de qualquer carteira que a contenha fica **não validada** até a reconciliação (FRE, brapi, fato relevante). Na simulação, reconciliar é corrigir o dado e refazer a simulação; sem isso, a empresa fica sem compras até o fim. Uma trajetória não validada não entra na conclusão da seção 14.9; é relatada à parte, e o resultado que dependia dela fica **inconclusivo**. Ele nunca é substituído por uma configuração cuja base foi mais fácil de reconstruir (seções 12.2 e 14.9) | — |
| Dividendos e JCP | Valor a receber na data-ex comprovada; caixa no pagamento. JCP líquido de 15%. O valor da brapi já vem ajustado por eventos posteriores: na data-ex, vale o valor da brapi vezes a razão entre o fechamento cru do COTAHIST e o fechamento ajustado da brapi na data-com. **Data do caixa:** a de pagamento documentada (brapi, FRE ou documento). Sem ela, a **data-limite**, a última que os documentos sustentam: para o total do DFC, o último pregão do exercício em que ele foi pago; sem isso, o último pregão do exercício seguinte ao da data-ex, porque a assembleia pode deliberar o pagamento para o exercício seguinte | Com data-ex registrada pela B3 e valor não documentado por ação: **estimado**, com o total documentado (pagamento do FRE por classe ou dividendos e JCP pagos do DFC no exercício) dividido pelas ações em circulação e repartido em partes iguais entre as datas-ex do período. Um valor estimado acima de 15% do fechamento anterior, ou cuja soma no ano passe de 30% do fechamento médio, não é creditado e conta como afetado (seção 14.4). Entre os comprovados do universo líquido, só 18 de 4.150 passam de 15%, todos pagamentos extraordinários. Cenários de valor: estimado (base), 50% e zero. **Cenário de momento:** a data presumida (data-ex mais o prazo mediano observado) no lugar da data-limite, para todo crédito sem pagamento documentado. Sem data-ex comprovada: **imputação**. Credita-se a **menor quantidade mantida** no intervalo [pagamento − 90 dias, pagamento); compras dentro da janela não recebem. A quantidade é medida em ações da data de pagamento (ajustada por desdobramentos). Não é uma garantia conservadora, porque a data-ex verdadeira pode ser anterior à janela. Entra na exposição a eventos estimados, com um cenário sem o crédito |
| Direito de subscrição | Os direitos são vendidos: se foram negociados no COTAHIST, pelo preço efetivo; custo de aquisição zero | (i) Venda pelo valor teórico; (ii) direito sem valor |
| Conversão de classes, troca de código | Relação de conversão documentada; ligação por ISIN. Posição, custo e vendas pendentes passam para o novo código, e a lista acompanha | — |
| Distribuição em espécie (ex.: Bradespar 2021) | Recebimento das ações entregues pela relação oficial, avaliadas pelo preço delas; frações em dinheiro. O custo de aquisição original é repartido entre as duas posições pela proporção dos valores de mercado na data-ex, e o custo total se conserva. Se o papel recebido ainda não tiver preço, as ações são creditadas e o custo é repartido no primeiro pregão com negócio. Só as ações recebidas são vendidas, a partir do pregão seguinte, salvo se o papel estiver na lista | — |
| OPA, incorporação | Termos documentados (fato relevante) quando disponíveis. Incorporação paga em ações: recebem-se as ações da incorporadora pela relação documentada, com frações em dinheiro; o custo passa para elas, sem alienação, e só as recebidas são vendidas, salvo se a incorporadora estiver na lista. Paga em dinheiro: saída da bolsa (seção 3.6) | (i) Último preço; (ii) último preço − 20% |

**Caixa de estimativas.** Todo crédito de provento estimado, ou com pagamento na data-limite, é marcado. A simulação acompanha, em cada conta de caixa e em $D^{rec}$, a parte do saldo que veio desses créditos. Como o caixa é fungível, cada débito leva essa parte em proporção ao saldo da conta, e as transferências a carregam para a conta de destino. Relatam-se:

- o total creditado e a razão dele sobre os aportes e sobre todos os proventos;
- as compras financiadas por ele, ordinárias e extras, em valor e em fração das compras;
- a fração máxima e a média do patrimônio.

Reconstruir um pagamento histórico com documentos obtidos hoje é legítimo. Criar valores e datas e tratá-los como fluxo comprovado não é. Por isso, as trajetórias com esses créditos são **cenários de reconstrução**: não se afirma que representam integralmente o caixa que existiu. Uma conclusão que mude entre os cenários de valor (estimado, 50%, zero) ou de momento (data-limite, presumida) é **inconclusiva** (seções 12.2 e 14.9).

**Datas e ordem.** Um evento com data-ex (ou pagamento imputado) em dia sem pregão vale no primeiro pregão seguinte, marcado. Na mesma data, os eventos são aplicados nesta ordem: proventos e direitos, por ação de antes do evento de quantidade (salvo indicação do documento); distribuição em espécie; desdobramentos e grupamentos; trocas de código e incorporações.

### 3.6. Saída da bolsa e suspensões

**Saída da bolsa:** o valor depende do motivo no cadastro da CVM (`MOTIVO_CANCEL`) e da situação do emissor (`SIT_EMISSOR`):

| Motivo | Base | Cenário pessimista | Cenário otimista |
|---|---|---|---|
| Cancelamento voluntário (tipicamente OPA), elisão por incorporação, incorporação, migração de registro | Termos documentados, ou o último preço | Último preço − 20% | Último preço |
| Falência, liquidação judicial ou extrajudicial, elisão por extinção, cancelamento de ofício | Zero | Zero | 25% do último preço |
| Outros (inclui elisão por transformação e normas anteriores a 2003) | Último preço, marcado | 50% do último preço | Último preço |

O atendimento às normas da Instrução CVM 361/02 (OPA para cancelamento de registro) conta como cancelamento voluntário. Na situação do emissor, falência ou liquidação prevalece sobre o motivo do cancelamento.

Com termos documentados (edital ou resumo de OPA, aviso aos acionistas, comunicado da B3, fato relevante, ou notícia que cite os termos oficiais), vale o valor documentado em todos os cenários. Na OPA, o preço do leilão, creditado na liquidação (sem data documentada, o leilão mais 2 pregões, marcado); na incorporação, as ações e o dinheiro da relação de troca, pela alternativa padrão do documento quando o acionista podia escolher (seção 3.5); na troca por BDR, as BDRs recebidas são vendidas a partir do pregão seguinte, porque BDR fica fora do universo. Os cenários só se aplicam quando não há documento.

**Conferência dos termos de incorporação:** se o valor implícito no último pregão do papel (relação × fechamento da incorporadora + dinheiro) diferir mais de 15% do fechamento dele, ou se a fonte for de confiança baixa, os termos documentados valem no cenário-base e a saída fica estimada, sujeita aos cenários desta seção. O preço de OPA não passa por essa conferência, porque o prêmio sobre o mercado é normal. Suspensão do registro na CVM não é saída: a posição segue como suspensa.

**Data do lançamento:** com termos documentados, na data documentada (liquidação da OPA ou crédito das ações da incorporadora), haja ou não cancelamento do registro: muitas empresas saem da B3 por OPA ou incorporação e mantêm o registro na CVM. Sem termos documentados, na data de cancelamento do registro (`DT_CANCEL` no cadastro da CVM) ou no primeiro pregão seguinte; até lá, a posição é carregada como suspensa. Depois do lançamento, a empresa não recebe compras.

**Suspensão de negociação:** a posição é **carregada** pelo último preço e marcada como ilíquida. Não há zeragem automática por tempo. Vendas ficam pendentes (seção 3.1). Se a suspensão ainda não tiver se resolvido no fim do período (sem negócio nos últimos 10 pregões), a posição é avaliada nos cenários 0%, 50% e 100% do último preço.

**Materialidade:** a seção 14.9 só aceita uma conclusão se ela não mudar entre os cenários de eventos: valor e momento dos proventos estimados (seção 3.5) e saídas (esta seção).

---

## 4. Filtro de sobrevivência

Uma empresa com **qualquer** sinal eliminatório não é elegível. Se estiver na carteira, é vendida na revisão extraordinária (seção 10).

| Sinal | Regra (avaliada em $t$) | Efeito |
|---|---|---|
| J1 Patrimônio | PL dos controladores ≤ 0 | Eliminatório |
| J2a Auditoria grave | Opinião ou conclusão adversa, abstenção de opinião ou de conclusão, ou incerteza relevante sobre a continuidade operacional **da companhia ou do grupo consolidado**, no último relatório do auditor (DFP) ou de revisão (ITR) | Eliminatório |
| J2b Ressalva | Opinião com ressalva | **Trava de compras** e alerta de revisão contextual. Venda só se a ressalva se repetir no relatório anual seguinte |
| J2c Continuidade de alcance ambíguo | Incerteza sobre continuidade cuja referência (a companhia ou outra entidade) o texto não permite atribuir | **Trava de compras ordinárias e extras** (seções 9.4 e 9.6) e alerta, até um relatório posterior sem a ambiguidade. Não força venda |
| J3 Prejuízo recorrente | Prejuízo dos controladores em ≥ 2 dos últimos 3 exercícios | Eliminatório |
| J4 Alavancagem (não financeiras) | DL/EBITDA$^{TTM}$ > 4,0 (5,5 em regulados), ou EBITDA$^{TTM}$ ≤ 0 com DL > 0 | Eliminatório |
| J5 Cobertura de juros (não financeiras) | EBIT$^{TTM}$ / juros pagos$^{TTM}$ < 1,0. **Dado ausente não vira zero nem aprovação:** sem juros pagos identificados nos 12 meses, ou com juros pagos zero e dívida bruta > 0 (pagamento zero não prova ausência de encargos: pode haver carência ou postergação), a despesa financeira bruta (3.06.02) serve de **limite**: EBIT$^{TTM}$ / \|despesa bruta$^{TTM}$\| ≥ 1,0 não dispara; senão, ou sem a despesa bruta, o J5 fica **inconclusivo**. Dívida bruta zero, com juros pagos zero ou ausentes: não se aplica | Eliminatório. Inconclusivo: **trava de compras** ordinárias e extras, sem venda |
| J6 Liquidez (não financeiras) | Caixa livre de curto prazo + FCO$^{TTM}$ < dívida de curto prazo | Eliminatório |
| J7 Capitalização (financeiras) | Bancos com PL/ativo < 5%, ou lucro$^{TTM}$ < 0 | Eliminatório |
| J8 Recuperação | Situação do emissor "em recuperação judicial ou extrajudicial", "falida" ou "em liquidação", com início ≤ $t$ | Eliminatório |
| J9 Vetos manuais | Corrupção (10 anos a partir do fato confirmado, ou até a saída do controlador e dos administradores envolvidos) e setor obsoleto. **Só prospectivos** | Eliminatório |

- **Setores regulados:** Energia Elétrica; Saneamento, Água e Gás; Serviços de Transporte e Logística; Telecomunicações.
- **Busca de texto do J2** (regra mecânica do backtest). O texto do relatório do auditor (DFP) ou da revisão (ITR) é lido sem acentos e em minúsculas. Antes da busca, retiram-se as frases-padrão:
  - as que descrevem a responsabilidade do auditor ("concluímos sobre a adequação do uso…", "se existe/houver (uma) incerteza relevante/significativa", "se concluirmos que existe incerteza…", "devemos chamar atenção em nosso relatório"), inclusive com palavras partidas pela extração do texto;
  - as que negam opinião ou asseguração sobre outra coisa: outras informações, valores comparativos não auditados, principais assuntos de auditoria, revisão de ITR ("qualquer/nenhuma forma de asseguração", "forma de conclusão", "eficácia dos controles internos", "opinião de auditoria", "opinião separada", "não fomos contratados");
  - as referências a relatórios anteriores, substituídos ou de outros auditores ("emitimos", "emitiram", "anteriormente emitido", "outros auditores", "foram auditadas" …).

  Os padrões, depois disso:

  | Classe | Padrões | Efeito |
  |---|---|---|
  | Adversa | "opinião adversa", "conclusão adversa" | J2a |
  | Abstenção | "abstenção de opinião", "não expressamos opinião", "abstenção de conclusão", "não expressamos (uma) conclusão" | J2a |
  | Continuidade | "incerteza relevante" ou "incerteza significativa" (termo usado até 2015) a até 400 caracteres de "continuidade operacional", sem negação logo antes ("não existe", "não identificamos", "inexistência de", "ausência de", "nenhuma"), sobre a companhia ou o grupo | J2a (J2c se o alcance for ambíguo; alerta se for só de outra entidade) |
  | Ressalva | "com ressalva" | J2b, se não houver nenhuma das anteriores |

  - **Continuidade só de controlada, investida ou coligada** (explícita, ou pelo sujeito da passagem): não elimina. Vai para a ficha como alerta, com as garantias, compromissos de aporte, vencimentos antecipados cruzados e dependência operacional citados nos documentos. Outra conclusão eliminatória no mesmo relatório (adversa, abstenção) vale de qualquer modo. Quando a conclusão nomeia uma entidade que não é a companhia e a passagem não diz quem é, o alcance é ambíguo (J2c). O nome da companhia no documento serve para reconhecer a própria.

  A implementação é a função `classifica_parecer` de `pipeline/cvm.py`, com o hash no registro. A base guarda o trecho que justifica cada classe e os trechos de alerta. No uso real, a classificação é confirmada pela leitura do relatório e registrada na ficha. No backtest vale a regra mecânica. O desempenho da regra congelada foi medido numa leitura cega (aprovação de dados, seção 14.10) e é relatado com o resultado como **matriz de confusão**, com os denominadores, o desenho estratificado da amostra e três métricas separadas: eliminações emitidas erradas, não eliminatórios eliminados e eliminatórios não detectados. As correções posteriores, a conferência dos relatórios que elas mudaram e os limites da evidência sobre a versão final são relatados à parte (`aprovacao_j2_final.md`).
- **Informação crítica ausente** (sem balanço, sem lucro dos últimos 12 meses ou sem preço) impede compras (seção 9.4).

---

## 5. Qualidade Q (contínua, relativa ao setor)

### 5.1. Normalização, métricas essenciais e cobertura

Para cada métrica $m$, entre as empresas de $U_t$ sem sinal eliminatório:

1. Winsorizar entre os percentis 5 e 95, no universo. Como as notas são percentis, o efeito é empatar os valores além dos cortes.
2. Ranquear no **grupo setorial** $G(i)$: o setor CVM, se tiver ≥ 8 empresas com a métrica; senão o macrogrupo (financeiras, reguladas, commodities, demais); sem setor nem macrogrupo identificados, todas as empresas com a métrica. O resultado é $r_{im}=(\text{posição}-0{,}5)/n_G$, orientado para que maior seja melhor.
3. **Uma dimensão é válida** se a sua **métrica essencial** existir e se pelo menos metade das suas métricas existir. A nota da dimensão é a média das métricas disponíveis. Uma essencial com alternativa conta como uma só métrica: usa-se a primeira disponível, na ordem da tabela.
4. **Dimensões ativas.** O conjunto $\mathcal{A}$ de dimensões ativas depende da configuração: no modelo completo, todas; na etapa-base do desenvolvimento, só D1 e D3.
   - $Q^{bruto}$ exige D1 e D3 válidas e, entre as demais dimensões ativas $\mathcal{A}\setminus\{D1,D3\}$, pelo menos $\lceil|\mathcal{A}\setminus\{D1,D3\}|/2\rceil$ válidas (no modelo completo, 2 de 3).
   - $Q^{bruto}$ é a média das dimensões ativas válidas, com peso 1 cada, salvo nos vizinhos da seção 12.
   - Na etapa-base, $Q^{bruto}_{base}=(D1+D3)/2$.
5. $Q_i$ é o percentil de $Q^{bruto}_i$ em $U_t$.

**Ausência de dado não é reprovação.** A ficha mostra a cobertura (dimensões e métricas usadas) como nível de confiança. Sem cobertura mínima, Q fica indefinido e a empresa não é elegível. Isso é falta de informação, não uma nota baixa.

### 5.2. Janela

Até 8 exercícios. Cada métrica tem um número mínimo de observações (coluna "mín." das tabelas). Abaixo do mínimo, a métrica fica ausente. Empresas com 3 a 5 exercícios entram com as métricas que tiverem.

### 5.3. Não financeiras

Na tabela, ★ marca a métrica essencial da dimensão, ↑ indica que maior é melhor e ↓ que menor é melhor.

| Dimensão | Métrica | Mín. |
|---|---|---|
| **D1 Rentabilidade** | ★ ↑ ROIC$^{TTM}$ = EBIT$^{TTM}$(1 − 0,34) / média(PL total + DL) | 1 |
| | ↑ lucro bruto$^{TTM}$ / ativo total | 1 |
| | ↓ desvio-padrão do ROIC anual | 3 anos |
| **D2 Conversão em caixa** | ★ ↑ FCO$^{TTM}$ / lucro$^{TTM}$ (só com lucro > 0; limitado entre −1 e 3); na falta, ↓ *accruals* = (lucro$^{TTM}$ − FCO$^{TTM}$) / ativo total | 1 |
| | ↑ caixa após investimentos em 3 anos / EBITDA em 3 anos | 3 anos |
| **D3 Resiliência financeira** | ★ ↓ DL/EBITDA$^{TTM}$ (caixa líquido é o melhor valor) | 1 |
| | ↑ cobertura EBIT / juros pagos (limitada a 20; sem dívida bruta, 20 com EBIT > 0 e 0 sem; com o J5 no limite ou inconclusivo, ausente) | 1 |
| | ↑ (caixa livre + FCO$^{TTM}$) / dívida de curto prazo (limitada a 5) | 1 |
| | ↑ fração de exercícios com lucro | 3 anos |
| **D4 Crescimento por ação** | ★ ↑ mediana do crescimento real anual da receita por ação | 2 taxas (3 anos) |
| | ↑ crescimento real do LPA normalizado, só com as duas médias positivas: $\left(\overline{LPA}_{a-2..a}/\overline{LPA}_{a-5..a-3}\right)^{1/3}/\text{IPCA}-1$ | 6 anos |
| | ↑ ΔROIC = ROIC$^{TTM}$ − média dos 3 exercícios anteriores (captura recuperação) | 4 anos |
| | ↑ variação da margem EBIT em 3 anos | 4 anos |
| **D5 Alocação de capital** | ★ ↓ emissão líquida (CAGR do número de ações, ajustado por eventos) | 2 leituras com ≥ 2 anos de distância |
| | ↑ retorno incremental = ΔNOPAT / Δcapital investido em 3 anos (só com Δcapital > 0) | 4 anos |
| | ↑ anos com proventos (fração dos anos listados, até 5) | 3 anos |
| | ↓ distribuição acima do caixa: $\max(0,\ \text{proventos}_{3a}-(\text{FCO}+\text{capex})_{3a})$ / MC | 3 anos |

- **Crescimento em domínio negativo nunca é calculado.**
- **Dividendos:** uma empresa que reinveste com retorno incremental alto e sem diluir pode ter D5 alta sem distribuir.

### 5.4. Bancos e seguradoras

| Dimensão | Métrica | Mín. |
|---|---|---|
| D1 | ★ ↑ ROE$^{TTM}$; ↑ ROTE$^{TTM}$ = lucro / (PL − intangível); ↓ desvio-padrão do ROE anual | 1 / 1 / 3 anos |
| D2 | ★ ↑ fração de exercícios com lucro; ↓ desvio-padrão do crescimento do lucro | 3 / 4 anos |
| D3 | ★ ↑ PL / ativo total | 1 |
| D4 | ★ ↑ crescimento real mediano do PL por ação, somando os proventos; ↑ ΔROE em 3 anos | 3 / 4 anos |
| D5 | ★ ↓ emissão líquida; ↑ anos com proventos | 2 leituras / 3 anos |

- **O custo do risco foi removido da nota.** Isolado, ele premia o subprovisionamento, e a CVM não oferece inadimplência nem cobertura de forma estruturada.
- **Melhoria opcional:** com o IF.data do Banco Central, D3 passa a incluir o índice de Basileia e a cobertura da carteira (atenção ao perímetro do conglomerado prudencial).
- Financeiras são ranqueadas só entre financeiras.

### 5.5. Painel explicativo

Os 11 checks da v1 continuam visíveis na ficha, para leitura rápida, mas **não entram na nota**. Setor centenário, blue chip, liderança, idade e independência saem da nota. Inovação não tem métrica confiável e fica como nota manual opcional, fora do modelo.

---

## 6. Preço

### 6.1. Triagem relativa (V)

*Yields* (maior = mais barato), ranqueados no grupo setorial:

| Não financeiras | Financeiras |
|---|---|
| $EY$ = lucro dos controladores$^{TTM}$ / MC | $EY$ |
| Caixa após investimentos, média de 3 anos / MC | PL dos controladores / MC |
| EBIT$^{TTM}$ / EV, com EV = MC + DL + não controladores | Proventos dos últimos 12 meses / MC |
| Proventos dos últimos 12 meses / MC | |

### 6.2. Fórmula de V

$$
V^{bruto}_i=\frac{1}{|M_i|}\sum_{m\in M_i}r_{im},\qquad |M_i|\ge2
$$

- $V_i$ é o percentil de $V^{bruto}_i$ em $U_t$.
- Com menos de 2 métricas, ou com o valor de mercado **não identificado** (seção 3.4), $V_i$ fica **indefinido**: a empresa pode ser mantida, mas não pode receber compra.
- Não há componente de histórico próprio.
- *Yield* negativo é um valor válido e significa "caro".

### 6.3. Taxas, valor conservador e valuation reverso

**Tudo é calculado em termos nominais**, como o ROIC e o ROE contábeis.

**Taxas** (Tesouro Direto, na data $t$):

- $y^{pre}_t$: taxa do título prefixado (LTN ou NTN-F) com vencimento mais próximo de $t$ + 10 anos.
- $y^{real}_t$: taxa da NTN-B (IPCA+, com ou sem cupom) com vencimento mais próximo de $t$ + 10 anos.
- Vale a taxa de compra da manhã de $t$. No empate de distância, o título sem cupom. Sem cotação em $t$, a do último dia anterior com cotação. Não se interpola entre vencimentos.
- Inflação implícita: $\pi^e_t=(1+y^{pre}_t)/(1+y^{real}_t)-1$.
- Crescimento perpétuo conservador: $g=(1{,}02)(1+\pi^e_t)-1$, ou seja, 2% real.
- **Custo do capital próprio:** $k_e=y^{pre}_t+5\%$.
- **Custo da dívida:** $k_d=y^{pre}_t+2\%$.
- **WACC das não financeiras**, com pesos contábeis (para evitar circularidade com o preço):
$$
\text{WACC}=k_e\frac{E}{E+D}+k_d(1-0{,}34)\frac{D}{E+D},\qquad E=\text{PL total},\ D=\max(DL,0)
$$
  Não há piso para a taxa: se WACC − $g$ < 2 p.p., os cenários de crescimento ficam **inadmissíveis** (inconclusivos).

O prêmio de 5%, o *spread* de 2% e a alíquota de 34% são **escolhas declaradas**, não estimativas. O teste de robustez varia $k$ em ±2 p.p.

**Valor conservador, não financeiras.** Dois cenários, calculados separadamente para todas as empresas. Nenhum substitui o outro ao cruzar um limiar.

$$
\text{NOPAT}^{norm}=\overline{\text{margem EBIT}}_{\le5a}\times\text{Receita}^{TTM}\times0{,}66,\qquad \text{ROIC}^{norm}=\operatorname{mediana}_{\le5a}\text{ROIC}
$$

- **Sem crescimento (diagnóstico, na ficha):** $VC^0_i=\text{NOPAT}^{norm}/\text{WACC}-DL-NC$. Definido se NOPAT$^{norm}$ > 0.
- **Crescimento conservador (usado na margem de segurança):**
$$
VC^g_i=\text{NOPAT}^{norm}\,\frac{1-g/\text{ROIC}^{norm}}{\text{WACC}-g}-DL-NC
$$
  **Admissível** só se NOPAT$^{norm}$ > 0, ROIC$^{norm}$ > $g$ e WACC − $g$ ≥ 2 p.p. Fora desse domínio, $VC^g$ é **inconclusivo**.

Dentro do domínio, $VC^g$ é contínuo: quando ROIC$^{norm}$ se aproxima de $g$, o reinvestimento necessário se aproxima de 100% do NOPAT e o valor operacional tende a zero, sem salto. O valor do patrimônio, $VC^g$, tende então a $-DL-NC$. No exemplo da revisão 4, ROIC 6,01% dá 0,28, e ROIC 6,00% fica inconclusivo, em vez de 83,33. Com ROIC < WACC, $VC^g<VC^0$: o crescimento destrói valor, e a margem de segurança usa o cenário mais exigente. A margem média normaliza empresas cíclicas.

**Valor conservador, financeiras:**

$$
VC^g_i=PL\cdot\frac{\text{ROE}^{norm}-g}{k_e-g}
$$

- ROE$^{norm}$ = mediana de até 5 anos.
- **Admissível** só se PL > 0, ROE$^{norm}$ > $g$ e $k_e-g$ ≥ 2 p.p.; senão, inconclusivo. É contínuo quando ROE$^{norm}$ se aproxima de $g$: o valor tende a zero.
- Diagnóstico sem crescimento: $VC^0_i=PL\cdot\text{ROE}^{norm}/k_e$.

**Margem de segurança:** $MS_i=1-MC_i/VC^g_i$, só com $VC^g$ admissível e positivo. Caso contrário, a margem é inconclusiva e a compra extra fica bloqueada. Um cenário alternativo só pode substituir $VC^g$ com regra própria, registrada antes do teste.

**Valuation reverso (não financeiras).** Sejam $V_0=\text{NOPAT}^{TTM}/\text{WACC}$ o valor sem crescimento e $\Delta=\text{ROIC}^{norm}-\text{WACC}$. Resultados possíveis:

| Caso | Condição | Resultado |
|---|---|---|
| Inconclusivo | NOPAT$^{TTM}$ ≤ 0, ROIC$^{norm}$ ≤ 0 ou dado ausente | "Valuation reverso inconclusivo" |
| Sem crescimento exigido | $EV\le V_0$ (inclui EV ≤ 0, ou seja, caixa acima do valor de mercado e da dívida) | "O preço não exige crescimento". **Não se calcula $g^*$**, porque a fórmula produziria valores sem sentido (por exemplo, 60%) |
| Cria valor | $\Delta\ge1$ p.p. e $EV>V_0$ | $g^*=\dfrac{\text{WACC}\cdot EV-\text{NOPAT}^{TTM}}{EV-\text{NOPAT}^{TTM}/\text{ROIC}^{norm}}\in(0,\ \text{WACC})$, com reinvestimento $g^*/\text{ROIC}^{norm}\in(0,1)$ |
| Não cria valor | $\Delta<1$ p.p. e $EV>V_0$ | "O preço exige ROIC acima do histórico". Mostra-se o ROIC necessário com o $g$ conservador: $\text{ROIC}^*=g\big/\big(1-EV(\text{WACC}-g)/\text{NOPAT}^{TTM}\big)$, quando o denominador é positivo; senão, "nenhum ROIC justifica o preço" |

Todos os crescimentos implícitos são **nominais**. A ficha mostra também $g^*_{real}=(1+g^*)/(1+\pi^e)-1$.

**Financeiras:** ROE implícito $\text{ROE}^*=g+(MC/PL)(k_e-g)$, comparado com ROE$^{norm}$. Inconclusivo se PL ≤ 0 ou ROE$^{norm}$ ≤ 0.

**Uso:**

1. **Compras ordinárias: diagnóstico, não bloqueio.** A ficha mostra $VC^0$, $VC^g$, $MS$, o caso do valuation reverso e o $g^*$ (nominal e real) ou ROIC$^*$. Isso segue a sua decisão na v2.1 de não bloquear empresas de crescimento por preço absoluto. **Consequência assumida:** sem o bloqueio, o modelo pode comprar empresas relativamente baratas num setor inteiramente caro.

   **Experimento 8 (bloqueio absoluto), regra contínua em valor.** Bloqueia-se a compra ordinária se $EV>V^{cap}$, com
$$
V^{cap}=\begin{cases}\text{NOPAT}^{TTM}\dfrac{1-g^{cap}/\text{ROIC}^{norm}}{\text{WACC}-g^{cap}}, & \text{ROIC}^{norm}>\text{WACC}\\[3mm] V_0=\text{NOPAT}^{TTM}/\text{WACC}, & \text{caso contrário}\end{cases}
\qquad g^{cap}=\min\big((1{,}06)(1+\pi^e)-1,\ \text{WACC}-2\text{ p.p.}\big)
$$
   O $g^{cap}$ é 6% real convertido para nominal, limitado a WACC − 2 p.p. A regra:
   - coincide com "$g^*_{real}$ > 6%" quando a empresa cria valor e o limitador não age;
   - quando ele age (6% real convertido ≥ WACC − 2 p.p.), é mais exigente: bloqueia a partir de $g^*$ > WACC − 2 p.p.;
   - coincide com "EV > $V_0$" quando não cria;
   - é **contínua** em ROIC = WACC, onde $V^{cap}=V_0$.

   Inconclusivo bloqueia. Nas financeiras, bloqueia-se se ROE$^*$ > 1,5 ROE$^{norm}$.
2. **Compras extras: condição.** Exigem $MS_i\ge\mu_i$, com μ = 20% (30% em commodities: extração mineral, petróleo e gás, metalurgia e siderurgia, papel e celulose, petroquímicos, agricultura). μ é a folga contra erro de estimativa; MS ≥ 0% significaria só "sem sobrepreço no valor calculado".
3. **Inconclusivo nunca autoriza** uma compra que dependa do valuation.
4. **Limitação:** no backtest, VC não incorpora efeitos da crise que ainda não apareceram nas demonstrações. O estresse da seção 9.6 compensa parcialmente. No uso real, a ficha aceita um valor ajustado manualmente, registrado com data.

### 6.4. Graham e Bazin

Aparecem na ficha só como referência. Divergência grande entre métodos gera alerta de revisão.

---

## 7. Trava de confirmação para quedas isoladas

**Disparo:** pelo resíduo de 63 pregões depois do efeito de mercado,

$$
\varepsilon_{i,t}=\ln(1+R_{i,63})-\beta_i\ln(1+R_{IBOV,63})\le\ln(0{,}75)
$$

- $\beta_i=0{,}67\,\hat\beta_i+0{,}33$ (ajuste de Blume).
- $\hat\beta_i$ vem da regressão diária de 252 pregões que **termina 63 pregões antes** de $t$, para não ser contaminada pela própria queda. Usa pares de pregões consecutivos com negócio, no mínimo 120; com menos, a trava não é avaliada.
- **Retornos:** $R_{i,63}$ e a regressão usam o **retorno total** da ação, como o Ibovespa, que é índice de retorno total. São os preços crus de todos os `CODBDI`, ajustados por desdobramentos e bonificações, com os proventos **comprovados** reinvestidos na data-ex. Proventos estimados não entram, e a queda na data-ex deles fica sem ajuste, marcada. Sem negócio nos 10 últimos pregões, o resíduo fica indefinido e não dispara.
- **Rearme:** depois de liberada, a trava só dispara de novo quando o resíduo volta acima do limiar e cruza de novo para baixo dele.

Ao disparar, $G_i=1$.

**Decisão explícita:** a trava dispara quando a empresa cai **muito mais do que o seu beta explicaria**, inclusive durante crises. Uma empresa de beta alto que cai 50% numa queda de 30% do mercado (resíduo de −12% com β = 1,6) não dispara. Uma de beta 1 que cai o mesmo (resíduo de −29%) dispara.

**Efeito:** sem compras ordinárias nem extras, e alerta de revisão. A posição é mantida, salvo sinal eliminatório.

**Liberação:**

1. **Automática** (usada no backtest): chega um documento com `DT_RECEB` posterior ao disparo e, nele, nenhum sinal J; lucro$^{TTM}$ ≥ 50% do da data do disparo (se aquele era positivo); e auditor sem ressalva.
2. **Fundamentalista** (só prospectiva): revisão extraordinária documentada, com sobrevivência e preço avaliados apenas com informação disponível no momento. Não entra no backtest, porque não há registro histórico dessas revisões.

---

## 8. Seleção

$$
E_t=\{i\in U_t:\ \text{sem sinal eliminatório},\ Q_i\ge0{,}50,\ V_i\text{ definido}\},\qquad C_i=0{,}6\,Q_i+0{,}4\,V_i
$$

**Lista-alvo $L_t$**, montada no primeiro fim de mês da simulação e atualizada nas revisões trimestrais, em três passos. Fora delas, a revisão extraordinária só retira empresas (seção 10).

1. **Permanência $M_t$:** membros de $L_{t-1}$ sem sinal eliminatório e com $Q_i\ge0{,}40$. Na configuração concentrada, também com posição ≤ 1,75 N na ordenação por $C$ de $E_t\cup M_t$; se $V_i$ estiver indefinido, usa-se $V_i=0$ só para essa ordenação. Na permanência, $V$ pode estar indefinido: a empresa é mantida, mas não recebe compra.
2. **Entradas $N_t$:** elegíveis de $E_t$ fora de $M_t$.
   - Na configuração **"todas as elegíveis"** (base do desenvolvimento), todas.
   - Na **concentrada** (N = 20 ou 40, hipótese testada), as de maior $C$, em ordem, até $|M_t\cup N_t|=N$, e só as que estiverem entre as N primeiras da ordenação.
3. **Controles:** $L_t=M_t\cup N_t$. Depois, aplicam-se a regra de grupo econômico e os limites.

**Grupo econômico:** no máximo uma empresa por grupo; fica a de maior $C$ (com $V=0$ se indefinido). Na configuração concentrada, a regra vem depois do preenchimento e a lista não é completada: pode ficar com menos de N empresas. Grupos iniciais: Itaúsa/Itaú; Bradespar/Vale; Metalúrgica Gerdau/Gerdau; Cosan/Rumo/Compass/Raízen; Banco do Brasil/BB Seguridade; Simpar/Vamos/Movida; Petrobras/BR Distribuidora antes de jul/2019; Eletrobras/controladas listadas. A tabela é editável e só cresce com fatos datados.

---

## 9. Pesos, limites, aportes e reserva

### 9.1. Contas

$$
W_t=\sum_iH_{i,t}+K^{op}_t+D^{rec}_t+K^{res}_t+K^{lib}_t
$$

| Conta | Significado |
|---|---|
| $H_{i,t}$ | Posições em ações (as suspensas pelo último preço) |
| $K^{op}_t$ | Caixa operacional. Recebe sobras, ordens não executadas e **proventos na data de pagamento** |
| $D^{rec}_t$ | Proventos a receber (data-ex até o pagamento). **Não financiam compras** |
| $K^{res}_t$ | Reserva de oportunidade não liberada |
| $K^{lib}_t$ | Reserva liberada no episódio e ainda não usada |

Todas as contas de caixa rendem CDI: a taxa diária do SGS 12 de cada pregão rende sobre o saldo do fim daquele pregão até o seguinte. A de um dia útil bancário sem pregão (feriado só da B3) também rende, até o pregão seguinte. $D^{rec}$ não rende. A **base dos limites** é

$$
W^{lim}_t=\sum_iH_{i,t}+K^{op}_t+D^{rec}_t+K^{lib}_t
$$

ou seja, tudo menos a reserva não liberada.

### 9.2. Pesos-alvo

**Iguais** entre os membros de $L_t$: $\tilde w_i=1/|L_t|$ da base $W^{lim}$, respeitando os limites. Pesos pelo inverso da volatilidade são um experimento.

### 9.3. Limites

| Nível | Limite de compra | Banda tolerada | Limite obrigatório |
|---|---|---|---|
| Empresa | 10% de $W^{lim}$ | até 15% | acima de 15%, volta a 10% |
| Setor CVM | 30% | até 40% | acima de 40%, volta a 30% (vende primeiro as de menor $C$) |
| Grupo econômico | 1 empresa | — | a segunda é vendida na revisão |
| Exposição total | — | — | ações ≤ 100% de $W$ (sem alavancagem) |

**Quando nasce a obrigação de corrigir:**

- Os limites obrigatórios são verificados **em todo fim de mês**, não só nas revisões trimestrais.
- Uma violação observada em $t$ gera a ordem de venda em $t$, executada conforme a seção 3.1.
- A verificação usa $W^{lim}_t$ depois do aporte e da transferência (seção 9.4, passo 4). A venda leva a posição de volta ao limite de compra, com a quantidade arredondada para cima.
- A correção do setor desconta as vendas já pedidas no mesmo fim de mês (sinais eliminatórios, saídas da lista, limites por empresa) e as vendas pendentes.
- Entre fins de mês não há monitoramento diário.
- Os limites de compra valem a cada compra.

### 9.4. Mês a mês: aporte, reserva, vendas e compras ordinárias (nesta ordem)

1. **Créditos do mês:** aporte $C_t$ e proventos pagos → $K^{op}$; CDI sobre as contas de caixa; IR das vendas executadas no mês debitado de $K^{op}$ (seção 11).
2. **Episódio** (seção 9.5): início, etapas e fim são avaliados com $IBOV_t$ **antes** da transferência. No mês em que um episódio começa, ele já está em curso.
3. **Transferência para a reserva:**
$$
T_t=\begin{cases}\min\big(\rho\,C_t,\ \max(0,\ 0{,}10\,W_t-K^{res}_t)\big), & \text{sem episódio em curso}\\ 0, & \text{com episódio em curso}\end{cases}
$$
   com ρ = 15%, $C_t$ o aporte e $W_t$ já com os créditos do passo 1. $K^{res}\leftarrow K^{res}+T_t$ e $K^{op}\leftarrow K^{op}-T_t$.
4. **Vendas** (seções 9.3 e 10): sinais eliminatórios, saídas da lista nas revisões e limites obrigatórios, medidos com $W^{lim}_t$ depois do passo 3. O dinheiro das vendas só financia compras a partir do fim de mês seguinte.
5. **Orçamento ordinário:** $A_t=K^{op}_t$ depois do passo 3, isto é, $C_t-T_t$ mais proventos pagos e sobras anteriores, sem contagem dupla.
6. **Filtro de compra ordinária**, que vale para toda compra ordinária, inclusive a sobra:
$$
B_i=\mathbb{1}[i\in L_t]\ \mathbb{1}[\text{sem sinal eliminatório, sem J2b, sem J2c, J5 conclusivo}]\ \mathbb{1}[G_i=0]\ \mathbb{1}[V_i\text{ definido},\ V_i\ge0{,}20]\ \mathbb{1}[\text{informação crítica presente}]\ \mathbb{1}[\text{sem evento de quantidade não reconciliado}]\ \mathbb{1}[\text{abaixo dos limites de compra}]
$$
7. **Distância até o alvo:** $g_i=B_i\max(0,\ \tilde w_iW^{lim}_t-H_i)$, com $W^{lim}_t$ depois do passo 3, reduzida pelos limites de compra de empresa e setor. Quando as distâncias de um setor somam mais que o espaço até 30%, são reduzidas na mesma proporção, antes da escolha do passo 8.
8. **Até 5 ordens ordinárias** por mês, nas maiores distâncias. A soma $\sum g$ da repartição é só dessas 5: o aporte vai para elas, até os tetos do passo 9, e o que não couber fica em $K^{op}$ para os meses seguintes (seção 9.7). As compras extras têm limite próprio de 5 ordens (seção 9.6).
9. **Repartição:**
   - se $\sum g\ge A_t$: $A_i=A_t\,g_i/\sum g$;
   - se $0<\sum g<A_t$: $A_i=g_i$; a sobra vai **só para quem tem $B_i=1$** e está entre as 5 ordens, proporcional a $\tilde w$, até $\min(10\%,\,1{,}5\tilde w_i)W^{lim}_t$ e o limite do setor;
   - se $\sum g=0$: nada é comprado.
10. **Ordem por valor:** a ordem leva o valor $A_i$ e só é enviada se a quantidade inteira estimada ao preço de $t$ valer pelo menos R$ 100, $\lfloor A_i/(P_{i,t}(1+c))\rfloor\,P_{i,t}\ge100$. Na execução, $q_i=\lfloor\min(A_i,\ K^{origem})/(P^{exec}_i(1+c))\rfloor$, com custo $c$ = 0,15% reservado antes do arredondamento. Com $q_i=0$, a ordem é cancelada.
11. **Execução** (seção 3.1). **Cada ordem carrega a conta de origem** (ordinária: $K^{op}$; extra: $K^{lib}$). O dinheiro só sai da conta na execução, pelo valor efetivamente gasto. Troco, orçamento não usado e ordens canceladas permanecem **na conta de origem**.

### 9.5. Reserva de oportunidade e episódios

- **Pico de referência (convenção de inicialização):** máximo do Ibovespa (índice de retorno total) **desde o início da simulação** $t_0$, $P^{max}_t=\max_{t_0\le s\le t}IBOV_s$, com $s$ nos fins de mês, o mesmo relógio das decisões. O pico pelos fechamentos diários é uma sensibilidade (seção 14.7).
  - Representa um investidor que começa do zero e só passa a ter reserva a partir dos primeiros aportes.
  - A justificativa é o comportamento pretendido, não tornar algum período histórico conveniente.
  - Muda a política em relação a usar o pico histórico. Por isso a seção 14.7 testa a sensibilidade à data de início e ao pico histórico.
- **Queda:** $D_t=1-IBOV_t/P^{max}_t$, medida no fechamento de $t$; as compras ocorrem depois de $t$.
- **Início do episódio:** $D_t\ge15\%$, o primeiro limiar das etapas (nos vizinhos da etapa 6, ele se desloca com elas). Registram-se o pico que o originou, $P^{ep}$, e a reserva nesse momento, $K^{res}_0$, que é o **orçamento máximo do episódio**.
- **Fim do episódio:** $IBOV_t\ge P^{ep}$. O $K^{lib}$ não usado volta para $K^{res}$, e o que passar de 10% de $W$ vai para $K^{op}$. No mês em que termina, o episódio já não está em curso.
- **Em todas as configurações:** o estado do episódio é acompanhado também em A e B, porque define a pausa do estresse pessoal (seção 14.8). Só C libera a reserva.
- **Etapas**, cada uma uma vez por episódio, sem rearmar em repiques. Se várias etapas forem cruzadas no mesmo mês, todas são liberadas, sem supor execução no preço do gatilho.

| Queda desde o pico | Liberação ($K^{res}\to K^{lib}$), fração de $K^{res}_0$ | Acumulado |
|---|---:|---:|
| 15% | 20% | 20% |
| 25% | 25% | 45% |
| 35% | 25% | 70% |
| 45% | 30% | 100% |

- **Estado inicial de toda simulação:** patrimônio zero, $K^{res}=K^{lib}=K^{op}=0$, nenhum episódio, $P^{max}=IBOV_{t_0}$. O primeiro aporte entra em $t_0$.
- **Circuit breaker:** gera alerta no painel. Não é gatilho.

### 9.6. Compras extras (com $K^{lib}$)

Com $K^{lib}>0$ em $t$, a compra extra em $i$ é permitida se:

1. $i\in L_t$, sem sinal eliminatório, sem J2b, sem J2c e com o J5 conclusivo, $G_i=0$, $V_i$ definido, valor de mercado sem hipótese (próprio ou residual, seção 3.4), informação crítica presente e sem evento de quantidade não reconciliado;
2. **Sobrevivência no estresse**, não financeiras:
   - EBITDA$^{s}$ = EBITDA$^{TTM}$ − 0,3·\|EBITDA$^{TTM}$\|
   - FCO$^{s}$ = FCO$^{TTM}$ − 0,5·\|FCO$^{TTM}$\|
   - capex de manutenção = min(\|capex$^{TTM}$\|, D&A$^{TTM}$); sem capex identificável, o estresse é inconclusivo
   - Exige-se:
     - (a) com DL > 0: EBITDA$^{s}$ > 0 e DL/EBITDA$^{s}$ ≤ limite do J4;
     - (b) caixa livre de curto prazo + FCO$^{s}$ − capex de manutenção ≥ dívida de curto prazo.
3. **Sobrevivência no estresse**, bancos:
   - perda adicional $L=0{,}66\times|\text{provisão para perdas}^{TTM}|$; sem provisão identificável, $L$ = 1% do ativo;
   - exige-se $(PL-L)/\text{ativo}\ge5\%$ e lucro$^{TTM}$ > 0.
   - Seguradoras: PL/ativo ≥ 10% e lucro$^{TTM}$ > 0.
   - Com IF.data: Basileia estressada acima do mínimo regulatório + 1 p.p.
4. **Margem de segurança:** $MS_i\ge\mu_i$ (seção 6.3).
5. Limites pós-compra respeitados.

**Peso de crise (decisão explícita):** as compras extras podem levar uma empresa aprovada até $w^c_i=\min(1{,}5\,\tilde w_i,\ 10\%)$ de $W^{lim}$. Com 20 empresas, isso é até 7,5%, contra o alvo de 5%. A concentração em crise é limitada e intencional, não um efeito indireto da fórmula.

**Destino:**

$$
\text{déficit}_i=\max(0,\ w^c_iW^{lim}-H_i-A^{ord}_i),\qquad A^{ext}_i\propto\text{déficit}_i\times(1+MS_i)
$$

com $A^{ord}_i$ a compra ordinária do mesmo mês. Recebem as 5 maiores déficit × (1 + MS). A repartição é proporcional a déficit × (1 + MS), com teto no déficit, e o que exceder um teto vai para as demais. Os déficits de um setor são reduzidos na mesma proporção quando passam do espaço até 30%.

O dinheiro vai para oportunidades com margem, não para defender o preço médio. A empresa que mais caiu não recebe necessariamente mais.

**Execução** como na seção 9.4, com limite próprio de **até 5 ordens extras por mês** e origem $K^{lib}$: troco, cancelamentos e orçamento não executado voltam a $K^{lib}$, **nunca** a $K^{op}$. Se uma ordem ordinária e uma extra coincidirem na mesma empresa, são executadas separadamente, cada uma debitando a sua conta. Sem empresas aprovadas, o dinheiro fica em $K^{lib}$.

**Limitação:** o estresse aplica choques fixos sobre os últimos 12 meses. Projetar receita, margem, capital de giro e investimentos obrigatórios seria mais robusto, mas exige julgamento que não pode ser reconstruído no passado sem viés. No uso real, essa projeção entra na revisão documentada.

### 9.7. Escala pessoal

R$ 1.000 por mês com até 5 ordens e ações inteiras. A diversificação vem do estoque da carteira, não de cada aporte.

---

## 10. Vendas e revisões

- **Revisão extraordinária (qualquer mês):** sinal eliminatório em empresa da lista ou da carteira → venda de 100% (execução conforme a seção 3.1) e saída da lista. As demais empresas e as entradas só mudam na revisão trimestral. Evento grave registrado manualmente → revisão da tese. Parar de comprar e vender são decisões separadas, e a venda não depende do preço de entrada.
- **Revisões trimestrais:** últimos pregões de abril (DFP), maio, agosto e novembro (ITRs). A lista é atualizada e quem saiu é vendido. Os limites obrigatórios são verificados todo mês (seção 9.3).
- **Entre revisões:** a lista não muda, salvo as retiradas extraordinárias. Continuam as compras ordinárias do mês (seção 9.4), as compras extras (seção 9.6), as vendas extraordinárias e as correções de limites. Os sinais são recalculados todo mês.

---

## 11. Proventos, impostos e custos

- **Proventos:** seção 3.5 e conta $D^{rec}$.
- **JCP:** líquido de 15%.
- **Ganho de capital:** 15% sobre o ganho líquido nos meses em que as vendas passam de R$ 20 mil, com compensação de prejuízos. Prejuízo de qualquer mês, inclusive de mês isento, é acumulado; ganho de mês isento não consome o prejuízo acumulado. Custo médio de aquisição, com os custos incluídos. Saída da bolsa conta como alienação pelo valor recebido. O imposto é apurado no fim do mês das vendas e debitado de $K^{op}$, uma antecipação conservadora do DARF, que vence no último dia útil do mês seguinte. É a regra para pessoa física até 2025; **confirmar a regra vigente** antes de usar dinheiro real. Aplica-se a todas as estratégias e benchmarks com vendas.
- **Frações e direitos:** frações vendidas (desdobramentos, espécie, incorporações) são alienações com custo proporcional; direitos vendidos têm custo zero. Incorporação paga em ações não é alienação: o custo passa para as ações recebidas.
- **Custos:** 0,15% por operação; sensibilidade com 0,30%.

---

## 12. Desenvolvimento: como as camadas entram

**Período:** jun/2018 – out/2026, dividido em duas metades: **H1** = jun/2018–jun/2022 e **H2** = jul/2022–out/2026.

### 12.1. Ordem, comparações e dependências

O **modelo corrente** de cada etapa é a base mais todas as camadas aceitas nas etapas anteriores.

| Etapa | Camada testada | Comparada contra | Vizinhos (robustez) | Dependência |
|---|---|---|---|---|
| 0 | **v2.1 adaptada à base histórica corrigida.** Regras da v2.1 com quatro adaptações que mudam a seleção (seção 1.8, item 25): (a) código de cada empresa escolhido pelos 63 pregões até cada revisão, inclusive (maior volume, sem units quando há ON ou PN), não pelo período inteiro; (b) capex ausente deixa o *yield* de caixa ausente, em vez de zero; (c) bancos só pelo lucro nos checks 3 e 10; (d) universo com units. Universo, preços, eventos, saídas e suspensões pela seção 3. Execução da v2.1; a da seção 3.1 é sensibilidade. **Não isola o efeito dos dados** (decomposição abaixo) | — (referência) | — | — |
| 1 | **Base:** sobrevivência + $Q_{base}$ (D1, D3) + triagem V; todas as elegíveis; pesos iguais; só aportes ordinários | — (ponto de partida, sempre aceita) | — | — |
| 2a | + D2 | modelo corrente | peso de D2 na média de Q: 0,5 e 1,5 | — |
| 2b | + D4 | modelo corrente | peso de D4: 0,5 e 1,5 | — |
| 2c | + D5 | modelo corrente | peso de D5: 0,5 e 1,5 | — |
| 3a | N = 40 | modelo corrente (todas as elegíveis) | N = 30 e 50 | — |
| 3b | N = 20 | N = 40, se 3a foi aceita; senão, todas as elegíveis | N = 15 e 25 | — |
| 4 | Pesos pelo inverso da volatilidade (252 pregões) | modelo corrente | janelas de 126 e 504 pregões | — |
| 5 | Trava de confirmação | modelo corrente | limiares ln(0,80) e ln(0,70) | — |
| 6 | Reserva com gatilhos (C). Compras extras completas: sobrevivência no estresse **e** margem de segurança ≥ μ (seção 9.6) | modelo corrente sem reserva (A). B é relatado, não decide | etapas deslocadas ±5 p.p. (10/20/30/40% e 20/30/40/50%); μ ± 10 p.p. | — |
| 7 | **Comparação informativa:** compras extras sem exigência de MS, com a reserva ligada; no escore déficit × (1 + MS), MS inconclusivo vale 0 | modelo corrente, se a etapa 6 foi aceita; senão, a etapa 6 com MS | — | **Não decide.** A MS é condição obrigatória da política (seção 2); o resultado só mostra quanto ela custa ou acrescenta |
| 8 | Bloqueio absoluto nas compras ordinárias (seção 6.3) | modelo corrente | $g^{cap}$ real de 4% e 8% | — |

**Decomposição da etapa 0.** Para separar dados e regras, a etapa 0 também é rodada como **v2.1 literal na base nova**, sem as quatro adaptações:

- código pelo volume do período inteiro, que olha à frente e só serve à decomposição;
- capex ausente = 0;
- bancos com a receita ausente tratada como no código da v2.1;
- universo sem units.

Também se roda essa versão com cada adaptação acrescentada sozinha. O relato segue a cadeia:

1. v2.1 original (backtest da v2.1, base antiga);
2. v2.1 literal na base nova, cuja diferença para a original é o efeito dos dados, inclusive eventos, saídas e suspensões;
3. cada adaptação isolada;
4. a etapa 0 adaptada, com o resíduo de interação.

Nenhuma diferença é atribuída só aos dados. São 6 configurações (literal, 4 isoladas e a adaptada), contadas no registro (seção 12.4), além das sensibilidades de execução e de eventos.

### 12.2. Regra de aceitação (mecânica)

Para a camada em teste, sejam $\Delta R$ a variação do excesso de TWR anualizado contra a igual-ponderada point-in-time e $\Delta D$ a redução do drawdown máximo (positiva quando há menos drawdown). Ambas comparam o modelo com a camada contra o modelo corrente e são medidas no período inteiro e em cada metade; o drawdown de cada metade é medido dentro dela.

- **Via retorno (R):** $\Delta R_{total}\ge+0{,}5$ p.p. **e** $\Delta R_{H1}>0$ **e** $\Delta R_{H2}>0$ **e**, em cada vizinho, $\Delta R_{total}>0$.
- **Via risco (D):** $\Delta D_{total}\ge+3$ p.p. **e** $\Delta R_{total}\ge-0{,}5$ p.p. **e** $\Delta D_{H1}\ge0$ **e** $\Delta D_{H2}\ge0$ **e**, em cada vizinho, $\Delta D_{total}>0$ e $\Delta R_{total}\ge-0{,}5$ p.p.
- **Decisão:** avalia-se R; se falhar, avalia-se D. A camada é aceita se cumprir uma das duas vias por inteiro e rejeitada caso contrário.
- Diferenças com $|\Delta|<0{,}01$ p.p. contam como "não melhora".
- **Proventos estimados:** a decisão é tomada no cenário-base (seção 3.5) e repetida com os proventos estimados a zero e com o cenário de momento. Se a decisão mudar, a comparação é **inconclusiva**: a camada não é aceita, e isso é registrado.
- **Trajetória não validada:** antes das decisões, os eventos de quantidade que afetam alguma carteira simulada são reconciliados (dado corrigido, simulação refeita). Se algum continuar sem reconciliação na camada, no modelo corrente ou num vizinho, a comparação é **inconclusiva**: a camada não é aceita, e isso é registrado. A comparação nunca é trocada por outra configuração cuja base foi mais fácil de reconstruir.

### 12.3. Contrafactual sem uma camada

Os contrafactuais da validação (seção 13.2) são **simulações completas refeitas sem a camada**. Notas, cobertura (com o conjunto de dimensões ativas sem a camada, seção 5.1), lista, pesos e regras dependentes são recalculados do zero, mantendo as demais camadas aceitas. Nada é "subtraído" de uma simulação existente.

### 12.4. Registro

Toda configuração rodada (camadas, vizinhos, experimentos, sensibilidades) é contada e registrada com o resultado. O número total entra no *Deflated Sharpe Ratio* (seção 14.6) e no pré-registro 2.

## 13. Parâmetros

### 13.1. Protocolo (valores iniciais de cada camada)

| Parâmetro | Valor |
|---|---|
| Liquidez mínima | R$ 2 mi/dia a preços de set/2026 (último IPCA divulgado na data do protocolo) |
| Histórico mínimo | 200 de 252 pregões; 3 DFPs |
| J4 / J5 / J7 | DL/EBITDA 4,0 (5,5 regulados); cobertura 1,0; PL/ativo de bancos 5% |
| Gate de qualidade | entrada 0,50; saída 0,40 |
| Nota composta | $C$ = 0,6 Q + 0,4 V |
| Filtro relativo | V ≥ 0,20 |
| Taxas | $k_e$ = pré 10 anos + 5%; $k_d$ = pré + 2%; IR 34%; $g$ = 2% real |
| Margem de segurança (compras extras) | μ = 20% (30% commodities) |
| Trava | resíduo ≤ ln(0,75) em 63 pregões; beta de Blume |
| Reserva | 10% de $W$; ρ = 15%; etapas 15/25/35/45% → 20/25/25/30%; pico pelos fins de mês desde $t_0$ |
| Peso de crise | até 1,5 × alvo, máximo 10% |
| Estresse | EBITDA −0,3\|·\|; FCO −0,5\|·\|; perda de crédito 0,66 × provisão |
| Execução | ações inteiras; ordens por valor; até 5 ordinárias + 5 extras por mês; R$ 100 mínimo na emissão; 0,15%; até 10 pregões para executar; cada ordem com conta de origem |
| Impostos | IR 15% sobre ganhos acima da isenção mensal; JCP 15% |
| Aporte | R$ 1.000/mês nominal |

### 13.2. Experimentos relatados na validação

Ao lado do modelo final, a validação relata os **contrafactuais** de cada camada aceita (o modelo final sem a camada) e os experimentos:

- **A:** sem reserva.
- **B:** reserva com calendário.
- **C:** reserva com gatilhos.
- **D:** benchmark de exposição.

Esses resultados **não** substituem o modelo final.

---

## 14. Protocolo de validação

### 14.1. Períodos e pré-registro

| Período | Intervalo | Uso |
|---|---|---|
| **Desenvolvimento** | jun/2018 – out/2026 | Já observado. Implementação, conferência dos dados e escolha das camadas (seção 12) |
| **Amostra retrospectiva reservada** | jul/2012 – mai/2018 | Não consultada até o congelamento do modelo final. Rodada **uma vez** |
| **Prospectivo** | nov/2026 em diante | Sinais e decisões arquivados mensalmente no terminal |

- **Pré-registro 1 (agora):** hash SHA-256 deste protocolo.
- **Pré-registro 2 (fim do desenvolvimento):** hash do modelo final (camadas aceitas, parâmetros) e do commit do código, **antes** de abrir a amostra reservada.
- Mudanças motivadas pela amostra reservada são uma nova hipótese (v3.1), validável só no período prospectivo.
- **Carimbo de tempo externo:** cada hash registrado vai também para um serviço externo com data (commit enviado a um repositório remoto ou e-mail para si mesmo), porque o hash prova o conteúdo, não a data em que ele existia.

**Limitação:** a amostra reservada não equivale a uma avaliação em tempo real. A estratégia é formulada em 2026, por alguém que conhece o que aconteceu entre 2012 e 2018 (a recessão de 2014–2016, o Joesley Day), e esse conhecimento pode ter influenciado escolhas de desenho, mesmo sem consultar os dados. Só o acompanhamento prospectivo é uma validação totalmente limpa.

### 14.2. Sequência

1. **Corrigir a base** e passar nas aprovações de dados e de metodologia (seção 14.10).
1b. **Testes de mecânica** com casos controlados (seção 14.11), antes de qualquer cálculo de desempenho.
2. **Etapa 0:** v2.1 sem mudanças.
3. **Desenvolvimento** (seção 12).
4. **Pré-registro 2.**
5. **Amostra reservada**, uma vez.
6. **Acompanhamento prospectivo.**

### 14.3. Comparações (mesmos fluxos externos, mesmas datas, mesmo estado inicial)

| Experimento | Pergunta |
|---|---|
| A: sem reserva | Qual o custo de deixar capital esperando? |
| B: reserva de 10% mantida constante e rebalanceada por calendário (trimestral), sem gatilhos | A disciplina de ter caixa explica o benefício? |
| C: reserva com gatilhos | Os gatilhos agregam valor líquido? |
| D: **benchmark de exposição** = igual-ponderada point-in-time × fração em ações da estratégia **no mês anterior** + resto em CDI | A melhora vem da seleção ou da menor exposição? |

**Outros benchmarks:**

- Igual-ponderada point-in-time, com o filtro de liquidez.
- Ponderada por valor de mercado do mesmo universo.
- Ibovespa.
- IDIV, se obtido.
- CDI.
- Mistura estática com a fração média em ações.

### 14.4. Métricas

- **Patrimônio final** e **TIR** com os mesmos fluxos.
- **TWR**, volatilidade e Sharpe contra o CDI.
- **Drawdown diário**, tempo de recuperação e CVaR mensal de 5%.
- **Perda permanente:** posições encerradas com perda ≥ 50% ou por saída da bolsa com valor zero.
- Giro, número de ordens, caixa médio, impostos pagos e efeito do arredondamento.
- **Exposição a eventos estimados:** fração dos meses-posição afetados. Um mês-posição é afetado se a posição recebeu no mês um evento estimado ou imputado, ou se teve antes um evento de quantidade estimado ou não reconciliado.
- **Caixa de estimativas** (seção 3.5): total creditado, razão sobre aportes e sobre proventos, compras financiadas (ordinárias e extras) e fração máxima e média do patrimônio.
- **Valor de mercado sob hipótese** (seção 3.4): fração das compras ordinárias em empresas sob hipótese.

### 14.5. Efeito do universo sobrevivente

O modelo final roda com tudo igual, exceto o universo:

- **(a)** point-in-time;
- **(b)** só as empresas listadas em out/2026.

A diferença (b) − (a) estima o efeito de sobrevivência para este desenho.

### 14.6. Estatística

- **Excesso mensal:** erro-padrão HAC de Newey–West (6 defasagens) e intervalo de 90% por bootstrap estacionário em blocos (média de 6 meses, 10.000 réplicas).
- **Regressão em fatores NEFIN** (mercado, SMB, HML, WML, IML) com HAC, nos meses completos com fatores (a série baixada termina em 8/9/2026).
- **Horizontes de 12, 24 e 36 meses**, em coortes anuais (revisão de abril):
  - para 12 meses, as coortes não se sobrepõem;
  - para 24 e 36 meses elas **se sobrepõem**: usa-se HAC com defasagem de (horizonte/12 − 1) coortes, e relatam-se também só as coortes não sobrepostas (a cada 2 e a cada 3 anos).
  - Com tão poucas coortes, os resultados são descritivos.
- **Crises são episódios.** Dias de colapso não são observações independentes. A regra de quedas é avaliada **por episódio**, e o número de episódios é sempre relatado.
- **Múltiplas tentativas:** registra-se o número total de configurações rodadas no desenvolvimento. O *Deflated Sharpe Ratio* do modelo final é calculado com esse número.

### 14.7. Testes além do retorno

1. **Qualidade futura:** os quintis de Q preveem ROIC futuro, prejuízo em 2 anos, novos sinais J e saída da bolsa com valor zero?
2. **Robustez:**
   - por regime e por setor;
   - sem as 3 maiores contribuições individuais;
   - custos de 0,30%;
   - execução 2 pregões depois;
   - $k$ ± 2 p.p.;
   - data de início deslocada em ±6 e ±12 meses, e pico histórico desde 2008 em vez do pico desde $t_0$ (especialmente para as compras em crises);
   - pico de referência pelos fechamentos diários em vez dos de fim de mês;
   - **todos os cenários de eventos** (seção 3.5) e de saída (seção 3.6).
3. **Vetos e critérios de julgamento:** registro prospectivo e medição de eventos de deterioração. Nenhuma afirmação sobre eles antes disso.

### 14.8. Cenário de estresse pessoal

Mesma estratégia com os **aportes suspensos nos 12 fins de mês seguintes** ao início de cada episódio (primeira etapa) e, por isso, sem recomposição da reserva nesse período. A pausa vale igualmente para A, B e C. Recomposição é qualquer transferência de aporte ou de $K^{op}$ para $K^{res}$, inclusive o rebalanceamento trimestral de B; a devolução de $K^{lib}$ no fim do episódio não conta. Um episódio que começa durante a pausa a estende por mais 12 fins de mês. A política precisa continuar viável, sem vendas forçadas nem caixa negativo, quando a bolsa e a capacidade de poupar pioram juntas.

### 14.9. Rótulos da conclusão (definidos agora)

| Rótulo | Condição |
|---|---|
| **Aprovada nos critérios operacionais** | Toda violação de limite obrigatório observada num fim de mês gerou ordem de correção nesse mesmo fim de mês, e nenhuma ficou pendente além de 10 pregões (salvo ativo suspenso, seção 3.6); nenhuma conta de caixa ficou negativa; não houve alavancagem; testes de mecânica (seção 14.11) e aprovações de contabilidade, dados e metodologia concluídos. Diz que o modelo **funciona como especificado**, não que é eficaz |
| **Evidência histórica favorável** | Na amostra reservada **e** no desenvolvimento: excesso de TWR contra a igual-ponderada point-in-time **≥ +1,5 p.p. a.a.** (líquido de custos e impostos); excesso contra o benchmark de exposição **≥ +1,0 p.p.**; drawdown máximo ≤ o da igual-ponderada; nenhuma empresa responde por mais de 50% do excesso acumulado. **E** o resultado se mantém nos cenários pessimistas de eventos e com custos de 0,30% |
| **Evidência histórica desfavorável** | Excesso contra a igual-ponderada point-in-time ≤ −1,5 p.p. a.a. nos dois períodos |
| **Eficácia inconclusiva** | Todos os demais casos, **inclusive quando o rótulo muda entre os cenários de dados** (valor e momento dos proventos estimados, saídas) ou quando a trajetória do modelo final não pode ser validada (seção 3.5) |

**Regra de compras em quedas:**

- **Evidência favorável** se C supera A em ≥ +0,5 p.p. a.a. de TWR, com patrimônio final maior que A e B, nos dois períodos e no cenário de perda de renda.
- **Inconclusiva** nos demais casos.
- O número de episódios é sempre relatado, e com poucos episódios a conclusão é fraca.

**Por que 1,5 p.p.:** é uma escolha, da ordem do custo de complexidade, giro e risco de descolamento que uma estratégia ativa impõe a um investidor pessoal. Diferenças menores, dentro da incerteza dos dados e dos custos, não justificam chamar o resultado de favorável. **Não se exige significância estatística**, mas os intervalos são relatados. A baixa potência limita a conclusão; não autoriza chamar um resultado pequeno de confirmação.

### 14.10. Quatro aprovações separadas

| Aprovação | O que prova |
|---|---|
| Contabilidade | Patrimônio reconstruído a partir das operações, preços, proventos, impostos e CDI |
| Dados | Amostra aleatória de ≥ 50 empresa-anos conferida contra os arquivos originais; todas as anomalias marcadas; taxas de falsos positivos e negativos do J2 medidas em ≥ 30 relatórios lidos sem conhecer a classificação automática |
| Metodologia | Ausência de olhar à frente: datas de disponibilidade, universo, eventos, execução |
| Eficácia | Seção 14.9 |

As três primeiras não provam a quarta.

### 14.11. Testes de mecânica (antes de qualquer desempenho)

Casos controlados, com dados sintéticos e resultado esperado calculado à mão, que o código precisa passar antes de qualquer simulação com dados reais:

| Caso | Verifica |
|---|---|
| Calendário e ordem do fim de mês | Último pregão de cada mês; episódio avaliado antes da transferência |
| Reserva cheia | $T_t=0$; o aporte inteiro vai para o orçamento ordinário |
| Episódio | $T_t=0$ durante o episódio, inclusive no mês de início; cada etapa liberada uma vez; várias etapas no mesmo mês; fim no pico de origem; devolução de $K^{lib}$ |
| Ordem cancelada (ordinária e extra) | O dinheiro permanece na conta de origem; $K^{lib}$ nunca vira $K^{op}$ |
| Limite de 5 ordens | Só as 5 maiores distâncias recebem; $\sum g$ só delas; o que não couber fica em $K^{op}$ |
| Custos e arredondamento | $q=\lfloor A/(P(1+c))\rfloor$; nenhuma conta negativa, inclusive se o preço subir entre o sinal e a execução |
| Lucro negativo / NOPAT ≤ 0 | Valuation inconclusivo; compra extra bloqueada |
| ROIC próximo de $g$ | $VC^g$ contínuo: valor operacional tendendo a zero e $VC^g$ a −DL−NC; ROIC ≤ $g$ inconclusivo |
| ROIC = WACC | $V^{cap}=V_0$; regra do experimento 8 contínua; a 0,5 p.p. acima, libera o que a regra da rc2 bloquearia |
| Fluxos negativos no estresse | FCO e EBITDA pioram |
| Trava com beta | Queda explicada pelo beta não dispara; queda residual dispara; ajuste de Blume verificado |
| Desdobramento comprovado | Quantidade e preço reconciliados; patrimônio invariante na data-ex, inclusive com fração |
| Desdobramento sem razão | Trajetória da carteira que contém a empresa marcada como não validada; a empresa não recebe compras, mesmo fora da carteira |
| Dividendo e JCP | A receber na data-ex; caixa no pagamento; JCP líquido; $D^{rec}$ não financia compras; quem compra na data-ex não recebe |
| Dividendo imputado | Crédito pela menor quantidade mantida na janela, em ações da data de pagamento; venda na janela anula o crédito; marcado como estimado |
| Distribuição em espécie | Ações recebidas pela relação oficial; frações em dinheiro; custo total conservado; papel ainda sem preço; só as recebidas são vendidas |
| Ação suspensa | Venda pendente; posição carregada; executa quando volta a negociar; no fim do período, avaliação a 0%, 50% e 100% |
| Saída da bolsa | Valor por motivo e por cenário; termos documentados prevalecem; perda vira prejuízo compensável |
| Limite obrigatório | Violação no fim do mês gera ordem no mesmo fim de mês; a venda volta ao limite de compra |
| Ordinária e extra na mesma empresa | Executadas separadamente, cada uma debitando a sua conta |
| Conservação | Com preços constantes, patrimônio = aportes + saldo inicial − custos |
| CDI | Rende em $K^{op}$, $K^{res}$ e $K^{lib}$ |
| Estresse pessoal | Aportes zerados por 12 fins de mês nas três configurações; novo episódio estende a pausa; sem recomposição; sem vendas forçadas nem caixa negativo |
| Lista com permanência | Q = 0,45 em carteira é mantida; Q = 0,45 fora da carteira não entra; concentrada com permanência até 1,75 N |
| Cobertura de Q | Base = (D1+D3)/2; modelo completo exige 2 de 3 das demais; a alternativa da essencial conta uma vez |
| IR | Isenção mensal de R$ 20 mil pelo valor bruto de alienação; compensação de prejuízo; ganho isento não consome o prejuízo |
| Mesmos fluxos externos | A pausa de aportes vale para A, B e C |
| Pico de referência | Fins de mês desde $t_0$; queda anterior a $t_0$ não conta |
| Revisão extraordinária | Só retira a empresa; entradas só na revisão trimestral |
| Limite de compra do setor | Redução proporcional antes das 5 ordens; sobra com teto do setor |
| Correção do setor | Desconta as vendas já pedidas; vende primeiro as de menor C |
| Compras extras | Peso de crise de 1,5 × alvo; escore déficit × (1 + MS); até 5 ordens; V indefinido bloqueia |
| Datas sem pregão e eventos na mesma data | Primeiro pregão seguinte, marcado; proventos por ação de antes do evento de quantidade |
| Direitos, troca de código e incorporação por ações | Direito vendido; posição, custo e lista seguem o novo código; troca de ações sem alienação |
| Saída lançada no cancelamento | Posição carregada até o cancelamento; venda pendente no mesmo dia executa antes |
| Exposição a eventos estimados | Fração dos meses-posição afetados |
| Caixa de estimativas | Rateio proporcional nas compras, nas transferências e no CDI, calculado à mão; saldos de estimativa entre zero e o saldo da conta; simulação idêntica com e sem o rastreio |
| J5 | Juros pagos que cobrem ou não; sem linha de juros com o limite pela despesa bruta que aprova ou não; juros pagos zero com dívida; dívida zero; EBIT ausente. Inconclusivo trava as compras e não vende; cobertura da D3 ausente no limite e no inconclusivo |
| J2c e valor de mercado | J2c bloqueia a compra ordinária e a extra e não vende a posição; valor de mercado sob hipótese bloqueia só a extra; não identificado deixa V indefinido |
| Propriedades em cenários aleatórios | Razão de caixa fecha; nenhuma conta ou quantidade negativa; $K^{lib}$ só em episódio |

A implementação de referência fica em `research/qmod-v3/`, só com a biblioteca padrão, com os casos (`tests/test_mecanica.py`) e o teste de propriedades (`tests/test_propriedades.py`). Cada execução é registrada no pré-registro com o SHA-256 do código.

---

## 15. Dados necessários

| Dado | Situação | Uso |
|---|---|---|
| COTAHIST anual da B3, 2008–2026 | Na base (`precos.sqlite`) | Preços crus, volume, ISIN, `DISMES`/`ESPECI` (datas-ex), direitos, universo com saídas |
| DFP 2010–2026, ITR 2011–2026 (CVM) | Na base (`fundamentos.sqlite`) | Fundamentos desde 2009, parecer do auditor, ações (2020+) |
| FCA, FRE e IPE 2010–2026, cadastro da CVM | Na base (`cadastro.sqlite`) | Setor e situação point-in-time, códigos de negociação (2018+), eventos de quantidade e proventos do FRE (até 2022), capital, motivo e data de saída, índice de fatos relevantes |
| CDI diário (BCB SGS 12) desde 2008; IPCA; Tesouro Direto; NEFIN; Ibovespa; IDIV | Na base (`macro.sqlite`) | Contas de caixa, crescimento real, $k$, fatores, gatilhos, benchmarks |
| Proventos e eventos do brapi | Na base do terminal, para cerca de 146 códigos atuais | Valores por ação documentados (seção 3.5) |
| IF.data do Banco Central | Opcional, não baixado | Basileia e qualidade da carteira dos bancos |

A base é montada pelos programas de `research/qmod-v3/pipeline/` (só biblioteca padrão, um comando por base), com relatório de cobertura e qualidade em cada uma. O Ibovespa da fonte não tem 3 pregões (2/1/2012, 22/2/2012 e 20/11/2020); neles se repete o fechamento anterior, marcado.

---

## 16. Errata

**v2.1:**

1. **Crescimento:** o texto não dizia que a perna do lucro exigia lucro positivo nos dois extremos (o código exigia). A recuperação não era capturada.
2. **V:** a notação $\overline{(p^{cs},p^{ts})}$ significava a média simples dos percentis disponíveis.
3. **Bradespar:** valorizada pela queda do preço, incluindo o retorno de mercado do dia.
4. **Viés de sobrevivência:** a diferença entre a igual-ponderada e o Ibovespa não mede o viés. A frase sobre os vetos protegerem contra quebras é hipótese.
5. **Período:** 2018–2026 não era teste fora da amostra.

**3.0-rc1:**

1. **Valuation reverso fora do domínio:** aprovava preço caro com ROIC < k e reprovava empresa barata com EV abaixo do capital investido.
2. **Taxa real comparada com ROIC nominal.**
3. **Estresse com sinal invertido** para FCO e EBITDA negativos.
4. **"Queda geral não dispara a trava" era falso** quando a empresa cai bem mais que o mercado.
5. **Déficit das compras extras medido até o limite de 10%**, concentrando a carteira sem decisão explícita.
6. **Contabilidade da reserva aberta** (destino dos 15%, proventos, custos, ordens descartadas, estado inicial).
7. **Eventos estimados tratados como se fossem point-in-time**; zeragem automática de suspensos.
8. **"Tese confirmada" com excesso > 0**, sem vantagem mínima.
9. **Bloqueio absoluto por preço nas compras ordinárias**, contrariando a decisão da v2.1 de não bloquear empresas de crescimento.
10. **20 empresas apresentadas como correção**, não como hipótese.

**3.0-rc2:**

1. **Valor conservador descontínuo em ROIC = g:** a troca automática para o cenário sem crescimento fazia o valor saltar de 0,14 para 83,33.
2. **Etapa-base incompatível com a regra de cobertura de Q;** contradição entre a entrada (Q ≥ 0,50) e a permanência (Q ≥ 0,40) na lista.
3. **Seleção de camadas com decisões abertas:** sinal nas metades, vizinhos, sequência da concentração, dependência da etapa 7, recálculo do contrafactual.
4. **Compra extra cancelada podia voltar ao caixa operacional;** limite de ordens ambíguo.
5. **Experimento 8 comparava $g^*$ nominal com 6% real,** e a regra trocava de critério num limiar de ROIC.
6. **"Comprovado" sem exigir associação inequívoca;** a janela de 90 dias foi chamada de conservadora; desdobramento sem razão em carteira não invalidava a trajetória.
7. **Momento da obrigação de corrigir limites** não definido (seções 9.3, 10 e 14.9 inconsistentes).
8. **Pontos que permitiam duas implementações ou em que a implementação divergia do texto**, encontrados nos testes de mecânica e na auditoria independente (cancelamento, ordem entre episódio e transferência, mínimo por ordem, soma $\sum g$, pausa só em C, revisão extraordinária, pico de referência, correção do setor, datas de eventos e de saída, entre outros): decididos na seção 1.6.

**3.0-rc3:**

1. **Margem de segurança removível pela sequência das etapas 6 e 7,** em tensão com a tese; e a combinação reserva + MS dependia do sucesso da reserva sem MS.
2. **"O valor tende a zero"** quando ROIC → g: vale para o valor operacional; o do patrimônio, $VC^g$, tende a −DL−NC.
3. **$V^{cap}$ apresentado como equivalente a 6% real** sem a ressalva do limitador WACC − 2 p.p.
4. **Faltava dizer** que uma trajetória não validada torna o resultado inconclusivo, sem troca por uma configuração mais fácil de reconstruir.

**3.0-rc4:**

1. **"Leitura mais antiga disponível"** (seção 3.1): os arquivos da CVM só trazem os números da última versão de cada documento.
2. **Padrões do J2** que aparecem nas frases-padrão de todo relatório desde 2016, e ordem indefinida entre ressalva e incerteza sobre continuidade.
3. **Universo sem units:** as regras 1 e 2 da seção 3.2 deixavam de fora empresas negociadas por units.
4. **Regime especial, IPCA de referência, CDI em feriados da B3, ações antes de 2020 e taxa de 10 anos sem regra para empate e dias sem cotação.**
5. **Proventos e saídas:** a seção 3.5 não dizia como tratar provento com data-ex registrada e valor não documentado, nem de onde vêm os proventos dos sinais; a seção 3.6 não previa saída da B3 sem cancelamento do registro; e as fontes documentais aceitas não incluíam os documentos da B3 e do RI.

**3.0-rc5:**

1. **J2c fora das condições de compra** (seções 9.4 e 9.6), em contradição com a seção 4.
2. **Pagamento presumido dos proventos estimados** (data-ex + 28 dias) podia antecipar caixa, e os valores estimados não tinham filtro de plausibilidade.
3. **Taxas do J2** apresentadas sem a matriz e chamadas de "estimativa conservadora" da versão final.
4. **Preço implícito da unit e preço defasado** usados sem hipótese explícita nem consequência nas compras com margem de segurança.
5. **Etapa 0 chamada de "v2.1 sem mudanças"**, embora quatro adaptações mudem a seleção.
6. **Janela da classe negociada:** o texto dizia "63 pregões anteriores à revisão", e o código, como as regras de liquidez, inclui o pregão da revisão. Vale o código, sem olhar à frente (aprovação de metodologia).
7. **J5 pela despesa financeira bruta (3.06.02):** misturava variação cambial e derivativos com juros, e 8 empresas informam a conta como zero, o que deixava o J5 sem efeito para elas.
