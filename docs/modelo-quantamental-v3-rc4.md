# Modelo Quantamental Pessoal v3

**Versão:** 3.0-rc4. Protocolo de desenvolvimento pré-registrado, antes de qualquer teste de desempenho.
**Data:** 2 de novembro de 2026
**Substitui:** 3.0-rc3 (SHA-256 `f049a8b5…935c51fb`, preservada no registro e em `docs/modelo-quantamental-v3-rc3.md`), 3.0-rc2 (SHA-256 `fd39d1c0…4421728`, em `docs/modelo-quantamental-v3-rc2.md`), 3.0-rc1, v2.1 (`docs/modelo-quantamental-v2.md`) e o backtest `docs/qmod-backtest-v2.1.pdf`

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
- Compras são **ordens por valor**: a quantidade sai do preço de execução (seção 9.4, passo 10), e nenhuma conta fica negativa se o preço subir entre o sinal e a execução.
- Uma venda não executada fica pendente, e a posição continua na carteira até haver negócio ou um evento econômico (saída da bolsa, OPA, incorporação).
- Um documento da CVM só existe para o modelo a partir do seu `DT_RECEB`. Vale a versão cujos números estão no arquivo, ou a leitura mais antiga disponível.

### 3.2. Universo $U_t$

Uma empresa (código CVM) entra no universo se atender a todas as condições:

1. Tem ação ON ou PN no mercado à vista (COTAHIST `TPMERC = 010`, `CODBDI = 02`), com negócios em ≥ 200 dos últimos 252 pregões.
2. Volume financeiro médio de 63 pregões, somando as classes, de pelo menos $R\$\,2\text{ mi}\times IPCA_t/IPCA_{out/2026}$.
3. Pelo menos 3 exercícios com DFP disponível.
4. Não é FII, ETF, BDR nem unit sem ação própria.

A classe negociada é a de maior volume na revisão trimestral. As séries são ligadas pelo **ISIN** (`CODISI`), de modo que trocas de código não as interrompem.

### 3.3. Demonstrações e fluxos dos últimos 12 meses

$$
X^{TTM}_q=X^{acum}_q+X^{FY}_{a-1}-X^{acum}_{q,\,a-1}
$$

Todas as partes precisam estar disponíveis em $t$. No 4º trimestre, vale o DFP. O balanço é o mais recente disponível.

Contas: receita 3.01; lucro bruto 3.03; EBIT 3.05; despesa financeira 3.06.02; lucro dos controladores 3.11.01 (ou 3.11/3.09); ativo total 1; caixa 1.01.01 + 1.01.02; dívida de curto prazo 2.01.04; dívida de longo prazo 2.02.01; PL dos controladores (PL menos não controladores); D&A (DFC 6.01.01.*); FCO 6.01; capex (saídas em 6.02.* de imobilizado e intangível, com sinal negativo).

**Caixa livre de curto prazo** = caixa e aplicações, menos as linhas identificadas como restritas ou vinculadas pela descrição da conta.

**Caixa após investimentos** = FCO + capex. Não é FCFE.

### 3.4. Valor de mercado

$$
MC_{i,t}=\sum_{c\in\{ON,PN\}}P^{cru}_{c,t}\,N_{c,t}
$$

- $P^{cru}$: preço de fechamento sem ajuste.
- $N_{c,t}$: ações em circulação da classe em vigor em $t$, sem as em tesouraria (não é *free float*).
- $N$ vem da composição do capital do ITR/DFP ou do FRE recebido até $t$, atualizada pelos eventos de quantidade com data-ex entre a referência do documento e $t$.

**Reconciliação de quantidades:** uma variação de $N$ fora de $[0{,}67;\,1{,}5]$ entre leituras precisa ser explicada por evento registrado. Caso contrário, a leitura é descartada e marcada.

### 3.5. Eventos: comprovados e estimados

A B3 informa que o COTAHIST não tem ajuste por proventos nem por eventos. Mas ele registra o **estado de direito** do papel:

- `DISMES`: número de sequência do papel correspondente ao estado de direito vigente.
- Sufixos de `ESPECI` no dia ex-evento: "ED" (ex-dividendo), "EJ" (ex-juros), "EB" (ex-bonificação) e outros.

Cada evento recebe uma classe:

| Classe | Critério |
|---|---|
| **Comprovado** | Associação inequívoca entre o registro da B3 e um evento documentado, com concordância de: (1) empresa e classe (ISIN); (2) tipo de evento (sufixo de `ESPECI` compatível: ED/EJ para dividendo e JCP, EB para bonificação etc.); (3) data efetiva (mudança de `DISMES` na data-ex documentada ou, se não houve negócio nesse dia, no primeiro pregão seguinte, marcado); (4) valor ou razão de fonte documental (brapi, FRE, fato relevante); (5) para eventos de quantidade, também a razão do preço cru em ±15%. Eventos simultâneos na mesma data só são comprovados se **todos** estiverem documentados |
| **Estimado** | Falta a data registrada ou o valor documental, e foi preciso inferir |

| Evento | Regra-base | Cenários para os estimados |
|---|---|---|
| Desdobramento, grupamento, bonificação | Razão do FRE/brapi; data-ex pelo registro da B3. Sem registro ou sem razão, **não se aplica pela data de aprovação**: a empresa não recebe compras (as ordens de compra pendentes dela são canceladas), e a trajetória de qualquer carteira que a contenha fica **não validada** até a reconciliação (FRE, brapi, fato relevante). Na simulação, reconciliar é corrigir o dado e refazer a simulação; sem isso, a empresa fica sem compras até o fim. Uma trajetória não validada não entra na conclusão da seção 14.9; é relatada à parte, e o resultado que dependia dela fica **inconclusivo**. Ele nunca é substituído por uma configuração cuja base foi mais fácil de reconstruir (seções 12.2 e 14.9) | — |
| Dividendos e JCP | Valor a receber na data-ex comprovada; caixa no pagamento. JCP líquido de 15% | Sem data-ex comprovada: **imputação**. Credita-se a **menor quantidade mantida** no intervalo [pagamento − 90 dias, pagamento); compras dentro da janela não recebem. A quantidade é medida em ações da data de pagamento (ajustada por desdobramentos). Não é uma garantia conservadora, porque a data-ex verdadeira pode ser anterior à janela. Entra na exposição a eventos estimados, com um cenário sem o crédito |
| Direito de subscrição | Os direitos são vendidos: se foram negociados no COTAHIST, pelo preço efetivo; custo de aquisição zero | (i) Venda pelo valor teórico; (ii) direito sem valor |
| Conversão de classes, troca de código | Relação de conversão documentada; ligação por ISIN. Posição, custo e vendas pendentes passam para o novo código, e a lista acompanha | — |
| Distribuição em espécie (ex.: Bradespar 2021) | Recebimento das ações entregues pela relação oficial, avaliadas pelo preço delas; frações em dinheiro. O custo de aquisição original é repartido entre as duas posições pela proporção dos valores de mercado na data-ex, e o custo total se conserva. Se o papel recebido ainda não tiver preço, as ações são creditadas e o custo é repartido no primeiro pregão com negócio. Só as ações recebidas são vendidas, a partir do pregão seguinte, salvo se o papel estiver na lista | — |
| OPA, incorporação | Termos documentados (fato relevante) quando disponíveis. Incorporação paga em ações: recebem-se as ações da incorporadora pela relação documentada, com frações em dinheiro; o custo passa para elas, sem alienação, e só as recebidas são vendidas, salvo se a incorporadora estiver na lista. Paga em dinheiro: saída da bolsa (seção 3.6) | (i) Último preço; (ii) último preço − 20% |

**Datas e ordem.** Um evento com data-ex (ou pagamento imputado) em dia sem pregão vale no primeiro pregão seguinte, marcado. Na mesma data, os eventos são aplicados nesta ordem: proventos e direitos, por ação de antes do evento de quantidade (salvo indicação do documento); distribuição em espécie; desdobramentos e grupamentos; trocas de código e incorporações.

### 3.6. Saída da bolsa e suspensões

**Saída da bolsa:** o valor depende do motivo no cadastro da CVM (`MOTIVO_CANCEL`) e da situação do emissor (`SIT_EMISSOR`):

| Motivo | Base | Cenário pessimista | Cenário otimista |
|---|---|---|---|
| Cancelamento voluntário (tipicamente OPA), elisão por incorporação, incorporação, migração de registro | Termos documentados, ou o último preço | Último preço − 20% | Último preço |
| Falência, liquidação judicial ou extrajudicial, elisão por extinção, cancelamento de ofício | Zero | Zero | 25% do último preço |
| Outros | Último preço, marcado | 50% do último preço | Último preço |

Com termos documentados, vale o valor documentado em todos os cenários. Os cenários só se aplicam quando não há documento.

**Data do lançamento:** o valor da saída é lançado na data de cancelamento do registro (`DT_CANCEL` no cadastro da CVM) ou no primeiro pregão seguinte. Até lá, a posição é carregada como suspensa. Depois, a empresa não recebe compras.

**Suspensão de negociação:** a posição é **carregada** pelo último preço e marcada como ilíquida. Não há zeragem automática por tempo. Vendas ficam pendentes (seção 3.1). Se a suspensão ainda não tiver se resolvido no fim do período (sem negócio nos últimos 10 pregões), a posição é avaliada nos cenários 0%, 50% e 100% do último preço.

**Materialidade:** a seção 14.9 só aceita uma conclusão se ela não mudar entre os cenários de eventos.

---

## 4. Filtro de sobrevivência

Uma empresa com **qualquer** sinal eliminatório não é elegível. Se estiver na carteira, é vendida na revisão extraordinária (seção 10).

| Sinal | Regra (avaliada em $t$) | Efeito |
|---|---|---|
| J1 Patrimônio | PL dos controladores ≤ 0 | Eliminatório |
| J2a Auditoria grave | Opinião adversa, abstenção de opinião, ou incerteza relevante sobre continuidade operacional, no último relatório do auditor (DFP) ou de revisão (ITR) | Eliminatório |
| J2b Ressalva | Opinião com ressalva | **Trava de compras** e alerta de revisão contextual. Venda só se a ressalva se repetir no relatório anual seguinte |
| J3 Prejuízo recorrente | Prejuízo dos controladores em ≥ 2 dos últimos 3 exercícios | Eliminatório |
| J4 Alavancagem (não financeiras) | DL/EBITDA$^{TTM}$ > 4,0 (5,5 em regulados), ou EBITDA$^{TTM}$ ≤ 0 com DL > 0 | Eliminatório |
| J5 Cobertura (não financeiras) | EBIT$^{TTM}$ / \|despesa financeira$^{TTM}$\| < 1,0 | Eliminatório |
| J6 Liquidez (não financeiras) | Caixa livre de curto prazo + FCO$^{TTM}$ < dívida de curto prazo | Eliminatório |
| J7 Capitalização (financeiras) | Bancos com PL/ativo < 5%, ou lucro$^{TTM}$ < 0 | Eliminatório |
| J8 Recuperação | Situação do emissor "em recuperação judicial ou extrajudicial", "falida" ou "em liquidação", com início ≤ $t$ | Eliminatório |
| J9 Vetos manuais | Corrupção (10 anos a partir do fato confirmado, ou até a saída do controlador e dos administradores envolvidos) e setor obsoleto. **Só prospectivos** | Eliminatório |

- **Setores regulados:** Energia Elétrica; Saneamento, Água e Gás; Serviços de Transporte e Logística; Telecomunicações.
- **Busca de texto do J2:** os padrões ("com ressalva", "opinião adversa", "abstenção de opinião", "não expressamos opinião", e "incerteza relevante" junto de "continuidade operacional") **disparam a classificação**. No uso real, a classificação é confirmada pela leitura do relatório e registrada na ficha. No backtest, vale a regra mecânica, e a taxa de falsos positivos é medida numa amostra lida manualmente (aprovação de dados, seção 14.10).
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
| | ↑ cobertura EBIT/\|despesa financeira\| (limitada a 20) | 1 |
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
- Com menos de 2 métricas, $V_i$ fica **indefinido**: a empresa pode ser mantida, mas não pode receber compra.
- Não há componente de histórico próprio.
- *Yield* negativo é um valor válido e significa "caro".

### 6.3. Taxas, valor conservador e valuation reverso

**Tudo é calculado em termos nominais**, como o ROIC e o ROE contábeis.

**Taxas** (Tesouro Direto, na data $t$):

- $y^{pre}_t$: taxa do título prefixado com vencimento mais próximo de $t$ + 10 anos.
- $y^{real}_t$: taxa da NTN-B (IPCA+) com vencimento mais próximo de $t$ + 10 anos.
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
- $\hat\beta_i$ vem da regressão diária de 252 pregões que **termina 63 pregões antes** de $t$, para não ser contaminada pela própria queda.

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

Todas as contas de caixa rendem CDI: a taxa diária do SGS 12 de cada pregão rende sobre o saldo do fim daquele pregão até o seguinte. $D^{rec}$ não rende. A **base dos limites** é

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
B_i=\mathbb{1}[i\in L_t]\ \mathbb{1}[\text{sem sinal eliminatório, sem J2b}]\ \mathbb{1}[G_i=0]\ \mathbb{1}[V_i\text{ definido},\ V_i\ge0{,}20]\ \mathbb{1}[\text{informação crítica presente}]\ \mathbb{1}[\text{sem evento de quantidade não reconciliado}]\ \mathbb{1}[\text{abaixo dos limites de compra}]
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

1. $i\in L_t$, sem sinal eliminatório nem J2b, $G_i=0$, $V_i$ definido, informação crítica presente e sem evento de quantidade não reconciliado;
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
| 0 | v2.1 sem mudanças, no universo corrigido | — (referência do efeito dos dados) | — | — |
| 1 | **Base:** sobrevivência + $Q_{base}$ (D1, D3) + triagem V; todas as elegíveis; pesos iguais; só aportes ordinários | — (ponto de partida, sempre aceita) | — | — |
| 2a | + D2 | modelo corrente | peso de D2 na média de Q: 0,5 e 1,5 | — |
| 2b | + D4 | modelo corrente | peso de D4: 0,5 e 1,5 | — |
| 2c | + D5 | modelo corrente | peso de D5: 0,5 e 1,5 | — |
| 3a | N = 40 | modelo corrente (todas as elegíveis) | N = 30 e 50 | — |
| 3b | N = 20 | N = 40, se 3a foi aceita; senão, todas as elegíveis | N = 15 e 25 | — |
| 4 | Pesos pelo inverso da volatilidade (252 pregões) | modelo corrente | janelas de 126 e 504 pregões | — |
| 5 | Trava de confirmação | modelo corrente | limiares ln(0,80) e ln(0,70) | — |
| 6 | Reserva com gatilhos (C). Compras extras completas: sobrevivência no estresse **e** margem de segurança ≥ μ (seção 9.6) | modelo corrente sem reserva (A). B é relatado, não decide | etapas deslocadas ±5 p.p. (10/20/30/40% e 20/30/40/50%); μ ± 10 p.p. | — |
| 7 | **Comparação informativa:** compras extras sem exigência de MS, com a reserva ligada | modelo corrente, se a etapa 6 foi aceita; senão, a etapa 6 com MS | — | **Não decide.** A MS é condição obrigatória da política (seção 2); o resultado só mostra quanto ela custa ou acrescenta |
| 8 | Bloqueio absoluto nas compras ordinárias (seção 6.3) | modelo corrente | $g^{cap}$ real de 4% e 8% | — |

### 12.2. Regra de aceitação (mecânica)

Para a camada em teste, sejam $\Delta R$ a variação do excesso de TWR anualizado contra a igual-ponderada point-in-time e $\Delta D$ a redução do drawdown máximo (positiva quando há menos drawdown). Ambas comparam o modelo com a camada contra o modelo corrente e são medidas no período inteiro e em cada metade; o drawdown de cada metade é medido dentro dela.

- **Via retorno (R):** $\Delta R_{total}\ge+0{,}5$ p.p. **e** $\Delta R_{H1}>0$ **e** $\Delta R_{H2}>0$ **e**, em cada vizinho, $\Delta R_{total}>0$.
- **Via risco (D):** $\Delta D_{total}\ge+3$ p.p. **e** $\Delta R_{total}\ge-0{,}5$ p.p. **e** $\Delta D_{H1}\ge0$ **e** $\Delta D_{H2}\ge0$ **e**, em cada vizinho, $\Delta D_{total}>0$ e $\Delta R_{total}\ge-0{,}5$ p.p.
- **Decisão:** avalia-se R; se falhar, avalia-se D. A camada é aceita se cumprir uma das duas vias por inteiro e rejeitada caso contrário.
- Diferenças com $|\Delta|<0{,}01$ p.p. contam como "não melhora".
- **Trajetória não validada:** antes das decisões, os eventos de quantidade que afetam alguma carteira simulada são reconciliados (dado corrigido, simulação refeita). Se algum continuar sem reconciliação na camada, no modelo corrente ou num vizinho, a comparação é **inconclusiva**: a camada não é aceita, e isso é registrado. A comparação nunca é trocada por outra configuração cuja base foi mais fácil de reconstruir.

### 12.3. Contrafactual sem uma camada

Os contrafactuais da validação (seção 13.2) são **simulações completas refeitas sem a camada**. Notas, cobertura (com o conjunto de dimensões ativas sem a camada, seção 5.1), lista, pesos e regras dependentes são recalculados do zero, mantendo as demais camadas aceitas. Nada é "subtraído" de uma simulação existente.

### 12.4. Registro

Toda configuração rodada (camadas, vizinhos, experimentos, sensibilidades) é contada e registrada com o resultado. O número total entra no *Deflated Sharpe Ratio* (seção 14.6) e no pré-registro 2.

## 13. Parâmetros

### 13.1. Protocolo (valores iniciais de cada camada)

| Parâmetro | Valor |
|---|---|
| Liquidez mínima | R$ 2 mi/dia a preços de out/2026 |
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

### 14.5. Efeito do universo sobrevivente

O modelo final roda com tudo igual, exceto o universo:

- **(a)** point-in-time;
- **(b)** só as empresas listadas em out/2026.

A diferença (b) − (a) estima o efeito de sobrevivência para este desenho.

### 14.6. Estatística

- **Excesso mensal:** erro-padrão HAC de Newey–West (6 defasagens) e intervalo de 90% por bootstrap estacionário em blocos (média de 6 meses, 10.000 réplicas).
- **Regressão em fatores NEFIN** (mercado, SMB, HML, WML, IML) com HAC.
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
| **Eficácia inconclusiva** | Todos os demais casos, **inclusive quando o rótulo muda entre os cenários de dados** ou quando a trajetória do modelo final não pode ser validada (seção 3.5) |

**Regra de compras em quedas:**

- **Evidência favorável** se C supera A em ≥ +0,5 p.p. a.a. de TWR, com patrimônio final maior que A e B, nos dois períodos e no cenário de perda de renda.
- **Inconclusiva** nos demais casos.
- O número de episódios é sempre relatado, e com poucos episódios a conclusão é fraca.

**Por que 1,5 p.p.:** é uma escolha, da ordem do custo de complexidade, giro e risco de descolamento que uma estratégia ativa impõe a um investidor pessoal. Diferenças menores, dentro da incerteza dos dados e dos custos, não justificam chamar o resultado de favorável. **Não se exige significância estatística**, mas os intervalos são relatados. A baixa potência limita a conclusão; não autoriza chamar um resultado pequeno de confirmação.

### 14.10. Quatro aprovações separadas

| Aprovação | O que prova |
|---|---|
| Contabilidade | Patrimônio reconstruído a partir das operações, preços, proventos, impostos e CDI |
| Dados | Amostra aleatória de ≥ 50 empresa-anos conferida contra os arquivos originais; todas as anomalias marcadas; taxa de falsos positivos do J2 medida em ≥ 30 relatórios lidos |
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
| Propriedades em cenários aleatórios | Razão de caixa fecha; nenhuma conta ou quantidade negativa; $K^{lib}$ só em episódio |

A implementação de referência fica em `research/qmod-v3/`, só com a biblioteca padrão, com os casos (`tests/test_mecanica.py`) e o teste de propriedades (`tests/test_propriedades.py`). Cada execução é registrada no pré-registro com o SHA-256 do código.

---

## 15. Dados necessários

| Dado | Situação | Uso |
|---|---|---|
| COTAHIST anual da B3, 2008–2026 | **Baixar** | Preços crus, volume, ISIN, `DISMES`/`ESPECI` (datas-ex), direitos, universo com saídas |
| DFP 2010–2012, ITR 2011–2012, FRE 2010–2012, FCA 2010–2012 (CVM) | **Baixar** (2013+ já no cache) | Fundamentos desde 2009, eventos, proventos |
| CDI diário (BCB SGS 12) desde 2008 | **Baixar** | Contas de caixa, Sharpe |
| Taxas históricas do Tesouro Direto | **Baixar** | Prefixado e NTN-B de 10 anos, inflação implícita, $k$ |
| Fatores NEFIN | **Baixar** | Regressão em fatores |
| Cadastro CVM, IPCA, Ibovespa, proventos e eventos do brapi | Já disponíveis | Setor, motivo de saída, crescimento real, gatilhos, retorno |
| IDIV histórico | Opcional | Benchmark de dividendos |
| IF.data do Banco Central | Opcional | Basileia e qualidade da carteira dos bancos |
| IPE (fatos relevantes) 2010–2026 | Opcional | Termos de OPA e incorporação; eventos graves |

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
