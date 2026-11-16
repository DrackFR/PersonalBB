# Modelo Quantamental Pessoal de Seleção e Alocação de Ações

**Versão:** 2.1
**Data:** 2 de novembro de 2026
**Status:** tese fechada. Faltam só os parâmetros numéricos que o backtest (seção 13) vai calibrar
**Substitui:** versões 2.0 e 1.0 (2 de novembro de 2026). A 2.1 incorpora as decisões da seção 16

> **Nota:** este documento descreve uma metodologia pessoal experimental de seleção e alocação. Não constitui recomendação de investimento nem demonstra que a estratégia produz retornos superiores. Os critérios, pesos e parâmetros são hipóteses, e só a validação da seção 13 pode dizer se funcionam.

---

## 0. O que mudou da v1 para a v2

| Tema | v1 | v2 |
|---|---|---|
| Arquitetura | 11 checks → nota → aporte proporcional | Cinco camadas: universo → vetos → qualidade → valuation → carteira-alvo → aporte |
| Corrupção e setor obsoleto | Faziam parte dos checks 5 e 8 | Viram **vetos absolutos**; o de corrupção vale por 10 anos ou até a saída do controle envolvido. Os checks 5 e 8 continuam medindo só "boa gestão" e "inovação" |
| Definições | Texto livre | Regra operacional, dado, fonte e tratamento de exceção para cada critério (seção 5) |
| Exigências | ROE > 5%, crescimento > 5% nominal | ROE > 10%, crescimento **real** (acima do IPCA) |
| Dados faltantes | Não tratados | Check sem dado conta como negativo; com mais de 2 faltantes, a ficha fica "incompleta" e a empresa não recebe aporte |
| Preço | Ignorado | **Valuation Score** relativo (V), que funciona como filtro de compra e também ajusta o peso. Graham e Bazin ajustados (e DCF) são calculados como preço-teto de **referência**, sem bloquear compras |
| Peso de cada empresa | ∝ max(0, S) | ∝ T = αQ + (1−α)V, com α = 0,7 |
| Escopo da alocação | Só o aporte novo | **Carteira-alvo inteira**. O aporte vai primeiro para as posições mais abaixo do alvo |
| Concentração | Sem limite | Teto de 25% por empresa e 40% por setor, com redistribuição exata do excedente |
| Venda | Não prevista | Política de manutenção e saída (seção 10) |
| Compatibilidade | n/a | Com α = 1, sem tetos e sem vetos, a v2 reproduz a v1 exatamente (testado) |

---

## 1. A tese em uma frase

**Comprar, por meio de aportes regulares, empresas duradouras, rentáveis, pouco endividadas, bem geridas e pagadoras de dividendos, sem pagar caro por elas e sem deixar a carteira depender de uma única empresa ou setor.**

Cada camada do modelo cuida de uma parte da frase:

| Parte da tese | Camada |
|---|---|
| "empresas duradouras, rentáveis, pouco endividadas, bem geridas, pagadoras" | Qualidade: os 11 checks (S, Q) |
| "e que não sejam corruptas nem de setor em extinção" | Elegibilidade: os vetos (E) |
| "sem pagar caro" | Valuation: V relativo, teto absoluto e filtro de compra |
| "sem depender de uma única empresa ou setor" | Carteira-alvo: tetos de concentração |
| "por meio de aportes regulares" | Aporte: preenche a distância até o alvo, sem giro desnecessário |

---

## 2. Arquitetura em cinco camadas

```
Universo B3 (ações, 1 classe por empresa, data de referência t)
   │
   ▼
[1] Elegibilidade ── vetos: corrupção, setor obsoleto ──► E_i ∈ {0,1}
   │                  ficha completa? (≤ 2 checks sem dado)
   ▼
[2] Qualidade ────── 11 checks binários ──► N_i, S_i = 2N_i − 11, Q_i = max(0,S_i)/11
   │                  entra na carteira-alvo se S_i ≥ +1
   ▼
[3] Valuation ────── V_i relativo (pares + próprio histórico) ∈ [0,1]
   │                  pode comprar? B_i = 1[V_i ≥ 0,30]
   │                  referência: PT_i = max(Graham*, Bazin*, DCF), só alerta
   ▼
[4] Carteira-alvo ── T_i = αQ_i + (1−α)V_i → pesos w*_i com tetos 25% / 40%
   │
   ▼
[5] Aporte ───────── preenche W·w*_i − H_i nas empresas com B_i = 1
                     sobra → até alvo×1,5, resto → caixa; ações inteiras
```

A separação importa: **qualidade decide se a empresa entra na carteira; preço decide quando comprar mais e ajusta quanto.** Uma empresa ótima e cara continua na carteira-alvo e é mantida, mas não recebe aporte enquanto estiver cara.

---

## 3. Universo e data de referência

- **Universo:** ações listadas na B3. Ficam de fora FIIs, BDRs, ETFs e units sem ação subjacente própria.
- **Uma classe por empresa:** quando houver ON, PN e unit, usar a de maior volume médio diário nos últimos 63 pregões. A empresa é avaliada uma vez só, e o ticker é só o veículo de compra.
- **Data de referência t:** cada avaliação só usa informação disponível em t. Para demonstrações da CVM, vale a data de recebimento (DT_RECEB), não a data do exercício. Isso evita viés de antecipação e é obrigatório no backtest.
- **Ficha de avaliação:** toda empresa tem uma ficha com, para cada check e veto: resultado (sim / não / sem dado), valor medido, regra aplicada, fonte, data e, nos itens qualitativos, uma justificativa de uma ou duas frases. **Sem ficha, a empresa não entra no modelo.**

---

## 4. Camada 1: elegibilidade (vetos absolutos)

$$
E_i = (1-\text{V}^{\text{corr}}_i)\,(1-\text{V}^{\text{obs}}_i)
$$

Uma empresa vetada tem **aporte zero e peso-alvo zero**, qualquer que seja a nota. Se já estiver na carteira, segue a regra de saída da seção 10.

### 4.1. Veto de corrupção

**Vetada** se a companhia, seu controlador atual ou um administrador em exercício tiver **fato confirmado** de corrupção ou fraude:

- condenação judicial (mesmo sem trânsito em julgado, desde que em segunda instância);
- acordo de leniência (Lei 12.846/2013) ou acordo equivalente com autoridade estrangeira (DOJ/SEC, por exemplo);
- sanção da CVM por fraude contábil ou manipulação;
- admissão da própria empresa em fato relevante ou nas demonstrações financeiras.

**Janela:** o veto vale por **10 anos** a partir do fato mais recente (condenação, acordo ou sanção). Ele cai antes disso se o controlador **e** os administradores envolvidos tiverem saído da companhia; a partir daí a empresa volta a ser avaliada normalmente. Parâmetros: `janela_corrupcao_anos = 10`, `libera_com_troca_controle = sim`.
**Não veta:** investigação em andamento, denúncia ou notícia sem os fatos acima. Nesses casos a empresa fica **em observação**, e o check 5 (boa gestão) é marcado como negativo até haver desfecho.
**Monitoramento:** fatos relevantes da empresa (feed IPE da CVM) a cada revisão.

### 4.2. Veto de setor obsoleto

**Vetada** se o segmento principal da empresa (segmento B3 de onde vem a maior parte da receita) estiver na **lista de segmentos obsoletos**. A lista é definida antes da avaliação, revisada uma vez por ano e só inclui segmentos com:

- substituição tecnológica documentada da atividade principal, **e**
- demanda agregada em queda real por pelo menos 5 anos.

Exemplos típicos: telefonia fixa de voz, mídia impressa, geração termelétrica a carvão.
**Não é obsolescência:** setor maduro que cresce pouco. Isso já aparece no check 3 (crescimento).
**Empresa em transição:** se mais de 50% da receita vier de uma atividade nova, vale o segmento novo.

### 4.3. Ficha incompleta e pendente

- **Pendente:** algum veto ainda não foi avaliado. A empresa não recebe aporte até ser avaliada.
- **Incompleta:** mais de 2 dos 11 checks estão sem dado. A empresa não recebe aporte. Com até 2 faltantes, cada check sem dado conta como **negativo**, por conservadorismo.

---

## 5. Camada 2: qualidade (os 11 checks)

### 5.1. Pontuação (igual à v1)

$$
x_{ij}\in\{0,1\},\qquad N_i=\sum_{j=1}^{11}x_{ij},\qquad S_i=2N_i-11\in\{-11,-9,\dots,+11\}
$$

$$
Q_i=\frac{\max(0,S_i)}{11}\in[0,1]
$$

**Regra de entrada:** a empresa entra na carteira-alvo se $E_i=1$, a ficha estiver completa e $S_i\geq+1$ (6 ou mais checks). É a mesma regra da v1, que só alocava em notas positivas.

$Q_i$ é a nota positiva da v1 reescalada para 0–1. Com isso, quando α = 1, os pesos ficam proporcionais a $\max(0,S_i)$, exatamente como na v1.

### 5.2. Definições operacionais

"Últimos 5 exercícios" significa as 5 últimas DFPs anuais disponíveis em t. Valores consolidados, atribuídos aos controladores quando houver separação.

| # | Critério | Regra operacional (padrão v2) | Dados | Tipo |
|---|---|---|---|---|
| 1 | ROE histórico > 10% | **Mediana** do ROE anual dos últimos 5 exercícios > 10% **e** PL positivo em todos eles. ROE = lucro dos controladores / PL médio dos controladores | DRE 3.11(.01), BPP 2.03 | Automático |
| 2 | Histórico de dividendos | Pagou proventos (dividendos e/ou JCP) em **pelo menos 4 dos últimos 5** exercícios | Proventos por data-com; DFC como conferência | Automático |
| 3 | Crescimento real em 5 anos | **CAGR real** de 5 anos da receita líquida > 0 **ou** CAGR real do lucro dos controladores > 0. Usa 6 exercícios: $\left(\frac{X_t/X_{t-5}}{I_t/I_{t-5}}\right)^{1/5}-1$, com $I$ = número-índice do IPCA em dezembro de cada exercício. Se o lucro do ano-base for ≤ 0, vale só a receita | DRE 3.01, 3.11.01; IPCA (BCB SGS 433, acumulado) | Automático |
| 4 | Setor com mais de 100 anos | A atividade econômica do segmento B3 principal existe comercialmente há mais de 100 anos. Consultar uma **tabela fixa por segmento** (5.3), não a empresa | Segmento B3 | Tabela |
| 5 | Boa gestão | Passa se cumprir **3 de 4**: (a) listada no Novo Mercado ou no Nível 2; (b) parecer de auditoria sem ressalva nos últimos 5 exercícios; (c) nenhuma republicação de DFP por erro relevante em 5 anos; (d) diluição baixa, com número de ações crescendo ≤ 2% a.a. em 5 anos. Fica negativo se a empresa estiver "em observação" (4.1) | Cadastro B3, DFP, ações em circulação PIT | Misto |
| 6 | DL/EBITDA < 2 | DL/EBITDA < 2 **em todos** os últimos 5 exercícios. Caixa líquido (DL < 0) passa. EBITDA ≤ 0 com DL > 0 falha. EBITDA = EBIT + D&A da DFC. **Bancos e seguradoras:** substituir por índice de Basileia ≥ mínimo regulatório + 2 p.p. em todos os 5 anos | BPP, DRE, DFC; notas (financeiras) | Automático (financeiras: manual) |
| 7 | Blue chip | Valor de mercado ≥ R$ 10 bi **e** volume médio diário (63 pregões) ≥ R$ 50 mi | Preço × ações, volume financeiro | Automático |
| 8 | Inovação | P&D ≥ 1% da receita (média de 3 anos), **ou**, quando P&D não é divulgado, evidência documentada de pelo menos 2 de: lançamentos ou patentes recentes; receita de produtos/serviços novos divulgada; investimento em tecnologia com valores em RI; capex/D&A ≥ 1 (média de 3 anos) | Notas, RI, DFC | Manual |
| 9 | Independência | **As duas condições:** (a) controle não estatal (União, estado ou município não está no bloco de controle; golden share sozinha não reprova) **e** (b) nenhum cliente individual responde por ≥ 20% da receita líquida | Cadastro CVM, nota de segmentos (CPC 22 / IFRS 8 exige divulgar clientes ≥ 10%) | Misto |
| 10 | Liderança | 1º lugar no segmento B3 principal por receita líquida entre as listadas, **ou** 1º lugar em participação de mercado nacional ou mundial documentado por fonte independente (regulador, associação setorial) | Receita dos pares; fonte setorial | Misto |
| 11 | Mais de 30 anos | Data de constituição da companhia, ou da predecessora operacional direta em caso de reorganização societária, há ≥ 30 anos de t | Cadastro CVM (DT_CONST) | Automático |

**Por que essas escolhas nos pontos ambíguos da v1:**

- **ROE de 10%:** com o custo de oportunidade brasileiro, 5% deixava passar empresas que rendem menos que a renda fixa.
- **Crescimento como CAGR real:** 5% acumulados em 5 anos seria cerca de 1% a.a., e mesmo 5% a.a. nominais é quase zero de crescimento com inflação de 4–5%. Exigir crescimento acima do IPCA mede se a empresa está crescendo de verdade.
- **Dívida "em todos os 5 anos":** "nos últimos 5 anos" sugere consistência. Uma média deixaria passar um ano de alavancagem alta.
- **ROE pela mediana:** "historicamente" pede consistência, e a mediana tolera um ano ruim isolado (pandemia, baixa contábil) sem perdoar um padrão ruim.
- **Critério 9 com as duas condições:** "livre de controle estatal **ou** concentração em cliente único" é lido como "livre de ambos".

### 5.3. Tabela inicial do check 4 (setor centenário)

Proposta inicial, por segmento. Revise uma vez e congele; o resultado precisa ser o mesmo para todas as empresas do segmento.

| Passa (atividade com mais de 100 anos) | Não passa |
|---|---|
| Bancos, seguros, energia elétrica, saneamento, petróleo e gás, mineração, siderurgia, papel e celulose, alimentos e bebidas, varejo, ferrovias, construção civil, têxtil, química, máquinas e equipamentos, telecomunicações (telefonia existe desde 1876), transporte marítimo, agricultura, aviação comercial (desde 1914, por pouco) | Software e serviços de TI, internet e e-commerce, meios de pagamento eletrônicos, energia solar e eólica como atividade principal, biotecnologia |

---

## 6. Camada 3: valuation

A v2 usa o preço de duas formas complementares:

1. **V relativo:** quão barata a empresa está em relação aos pares e ao próprio histórico.
2. **Teto absoluto (referência):** um preço máximo independente do mercado. Na v2.1 ele **não bloqueia compras**: aparece na ficha como alerta quando o preço passa do teto, e o backtest decide se deve virar filtro.

### 6.1. Métricas (todas como *yield*: maior = mais barato)

| Empresas não financeiras | Bancos e seguradoras |
|---|---|
| $EY$ = LPA 12m / preço (inverso do P/L) | $EY$ = LPA 12m / preço |
| $EBIT/EV$ 12m (inverso do EV/EBIT) | $VP/P$ (inverso do P/VP) |
| $FCF\ yield$ = (FCO − capex) 12m / valor de mercado | $DY$ 12m |

EV/EBITDA e FCF não fazem sentido para bancos, por isso a coluna própria. Lucro 12m negativo dá yield negativo, ou seja, empresa "cara". Isso é intencional.

### 6.2. Valuation Score relativo

Para cada métrica $m$ da empresa $i$:

- **Pares (corte transversal):** $p^{cs}_{im}$ é o percentil do valor atual entre as empresas do mesmo **setor B3** no universo. Com menos de 5 pares, usa-se o universo inteiro.
- **Próprio histórico (série temporal):** $p^{ts}_{im}$ é o percentil do valor atual entre as 60 observações mensais dos últimos 5 anos da própria empresa.

$$
V_i=\frac{1}{|M_i|}\sum_{m\in M_i}\frac{p^{cs}_{im}+p^{ts}_{im}}{2}\in[0,1]
$$

$V_i$ exige pelo menos 2 métricas disponíveis. Sem isso, **V fica indisponível e a compra é bloqueada** até uma avaliação manual.

### 6.3. Teto absoluto: Graham e Bazin ajustados

$$
PT_i=\max\left(\text{Graham}^*_i,\ \text{Bazin}^*_i,\ \text{DCF}_i\right)
$$

O DCF só entra se você tiver um modelo atualizado da empresa (função DCF do terminal). Usa-se o **máximo** porque cada fórmula é cega para algo: Graham ignora dividendos e Bazin ignora lucro retido. Basta uma delas indicar que o preço é defensável.

**Graham ajustado.** A fórmula original é $\sqrt{22{,}5\times LPA\times VPA}$, e 22,5 = P/L máximo de 15 × P/VP máximo de 1,5. O P/L de 15 equivale a exigir lucro de 6,7% do preço, calibrado para os juros americanos de meados do século XX. No Brasil o custo de oportunidade é bem maior, então a v2 troca o 15 por um P/L ligado aos juros reais:

$$
\text{Graham}^*_i=\sqrt{K\cdot \overline{LPA}_{3a}\cdot VPA},\qquad K=\frac{1{,}5}{r_{real}+\pi}
$$

- $r_{real}$ = taxa real da NTN-B longa na data de referência (atualizar a cada revisão).
- $\pi$ = prêmio de risco de ações. O padrão é 4%.
- $\overline{LPA}_{3a}$ = média de 3 anos, para não premiar o pico de ciclo de empresas cíclicas.
- Com $r_{real}$ = 7% e $\pi$ = 4%, $K \approx 13{,}6$ (P/L máximo ≈ 9,1), contra 22,5 no original.
- Não se aplica com LPA ≤ 0 ou VPA ≤ 0.

**Bazin ajustado.** A fórmula original é $\text{preço-teto}=\overline{DPA}/6\%$:

$$
\text{Bazin}^*_i=\frac{\overline{DPA}_{5a}}{\max(6\%,\ r_{real})}
$$

- $\overline{DPA}_{5a}$ = média de 5 anos dos proventos brutos por ação (dividendos + JCP), o que dilui proventos extraordinários.
- O yield mínimo nunca fica abaixo da taxa real da NTN-B. Dividendos de empresas maduras tendem a acompanhar a inflação, então o yield de dividendos se compara a um juro **real**.

**Por que fica desligado por padrão:** como filtro, o teto bloquearia empresas de crescimento alto com P/L elevado e dividendos baixos, mesmo de excelente qualidade. Por isso, na v2.1, `ancora_absoluta = desligada`: o teto aparece na ficha (preço acima do teto gera alerta), mas não impede o aporte. O backtest compara ligado e desligado (seção 13) antes de qualquer mudança.

### 6.4. Filtro de compra

$$
B_i=\mathbb{1}\left[V_i\geq v_{min}\right],\qquad v_{min}=0{,}30
$$

Com a âncora ligada (variante do backtest), a condição passa a ser $B_i=\mathbb{1}[V_i\geq v_{min}]\cdot\mathbb{1}[P_i\leq PT_i(1+\tau)]$.

- $B_i=0$ **não tira a empresa da carteira**. Ela continua com peso-alvo e é mantida; só não recebe aporte novo.
- Se $PT_i$ não puder ser calculado (sem lucro positivo, sem dividendos, sem DCF), a ficha mostra o motivo.

---

## 7. Camada 4: carteira-alvo

### 7.1. Escore de alocação

$$
T_i=\alpha\,Q_i+(1-\alpha)\,V_i,\qquad \alpha=0{,}7
$$

- O padrão α = 0,7 é uma hipótese, não um resultado. Mantém a qualidade como motor principal, como na tese, e deixa o preço mover cerca de 30% do escore. A grade a testar está na seção 13.
- Com V indisponível, usa-se $V_i=0$ em $T_i$ (conservador).
- **Variante a testar:** a forma aditiva comprime as diferenças de qualidade (uma empresa +3 barata pode ter T parecido com uma +9 cara). A alternativa multiplicativa $T_i=Q_i\,(0{,}5+V_i)$ faz o preço ajustar o peso entre 0,5× e 1,5× sem nunca compensar qualidade baixa. Fica como candidata no backtest.

### 7.2. Pesos com tetos (water-filling)

Seja $U$ o conjunto de empresas com $E_i=1$, ficha completa e $S_i\geq+1$. Busca-se $w^*$ proporcional a $T$ sujeito a:

$$
w^*_i\leq c_{emp}=25\%,\qquad \sum_{i\in g}w^*_i\leq c_{set}=40\%\ \ \forall\ \text{setor } g,\qquad \sum_i w^*_i\leq 1
$$

**Algoritmo** (exato, sem o erro do "min(peso, teto)" apontado na v1):

1. Todas as empresas de U começam "livres" com $w_i=0$, e o restante a distribuir é 1.
2. Encontre o maior λ tal que somar $\lambda T_i$ a cada empresa livre não estoure: o teto de nenhuma empresa ($w_i+\lambda T_i\leq c_{emp}$), o teto de nenhum setor e o restante disponível.
3. Some $\lambda T_i$ a cada livre. Empresas que bateram o teto, e todas as empresas de setores que bateram o teto, deixam de ser livres.
4. Repita até distribuir tudo ou não sobrar empresa livre.
5. **O que não couber vira caixa-alvo.** Com teto de 25% são necessárias pelo menos 4 empresas para investir 100%, e com teto de setor de 40% são necessários pelo menos 3 setores.

O resultado: dentro do que os tetos permitem, os pesos ficam exatamente proporcionais a T, e o excedente de quem bateu o teto vai para os demais, na proporção dos seus T.

---

## 8. Camada 5: o aporte

Seja $H_i$ o valor de mercado atual da posição, $C$ o aporte e $W=\sum_i H_i+C$ o patrimônio depois do aporte.

**Passo 1. Distância até o alvo**, só para empresas compráveis ($B_i=1$):

$$
g_i=\max\left(0,\ W w^*_i-H_i\right)
$$

O teto de setor vale já aqui. Se a soma dos $g_i$ de um setor ultrapassar $c_{set}W-H_{setor}$, os $g_i$ desse setor são reduzidos proporcionalmente. Isso acontece quando outra empresa do setor está acima do alvo.

**Passo 2. Repartir o aporte:**

$$
A_i=\begin{cases}C\,\dfrac{g_i}{\sum_k g_k},&\text{se }\sum_k g_k> C\\[2mm] g_i,&\text{caso contrário}\end{cases}
$$

**Passo 3. Sobra** (quando $\sum g_k<C$): é distribuída proporcionalmente a $w^*$ entre as compráveis, até $\min(c_{emp},\ 1{,}5\,w^*_i)\cdot W$ por empresa e $c_{set}W$ por setor. **O que ainda sobrar fica em caixa** para o próximo aporte. É a política explícita de caixa residual que a v1 pedia.

**Passo 4. Execução:** quantidade = ⌊$A_i/P_i$⌋ ações inteiras no mercado fracionário. Ordens abaixo de R$ 100 não são enviadas, e o troco fica em caixa.

O aporte nunca vende. A carteira converge para o alvo **pelos aportes**, o que reduz custos e eventos tributáveis.

---

## 9. Exemplo completo (empresas fictícias)

Carteira atual de R$ 8.000, aporte de R$ 10.000 (W = R$ 18.000). Parâmetros padrão: $r_{real}$ = 7%, π = 4%. A coluna "Teto (PT)" é só referência.

| Empresa | Setor | Checks | S | Q | V | T | Status | Teto (PT) | Preço | Alvo | Atual | Aporte teórico | Ordem |
|---|---|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|---|
| ALFA3 | Utilidade pública | 10 | +9 | 0,818 | 0,60 | 0,753 | elegível | 40,00 (Bazin*) | 36,00 | 16,2% | 2.000 | 833,06 | 23 × 36,00 |
| BETA4 | Utilidade pública | 9 | +7 | 0,636 | 0,45 | 0,580 | elegível | 22,86 | 22,00 | 12,5% | 2.500 | 0 (acima do alvo) | — |
| GAMA3 | Utilidade pública | 8 | +5 | 0,455 | 0,70 | 0,528 | elegível | 15,71 | 15,00 | 11,4% | 0 | 1.866,94 | 124 × 15,00 |
| DELT3 | Financeiro | 9 | +7 | 0,636 | 0,55 | 0,610 | elegível | 34,29 | 30,00 | 25,0% | 2.000 | 2.500,00 | 83 × 30,00 |
| EPSI3 | Bens industriais | 8 | +5 | 0,455 | **0,20** | 0,378 | elegível | 16,51 | 50,00 | 16,4% | 1.500 | 0 (V < 0,30) | — |
| ZETA3 | Consumo | 7 | +3 | 0,273 | 0,80 | 0,431 | elegível | 12,63 | 12,00 | 18,6% | 0 | 4.500,00 | 375 × 12,00 |
| ETA3 | Petróleo e gás | 10 | +9 | 0,818 | 0,90 | 0,843 | **vetada** | 57,14 | 35,00 | 0% | 0 | 0 | — |
| TETA3 | Consumo | 5 | **−1** | 0 | 0,75 | 0,225 | nota baixa | 10,44 | 18,00 | 0% | 0 | 0 | — |

**Como ler:**

- **ETA3** tem a maior nota e o melhor valuation, mas é vetada (corrupção). Peso zero.
- **TETA3** tem nota −1 (5 checks) e fica fora da carteira-alvo, como na v1.
- **O teto de setor em ação:** sem tetos, Utilidade Pública teria 56,7% do alvo (ALFA3 22,9%, BETA4 17,7%, GAMA3 16,1%). Com teto de 40%, os 16,7 pontos excedentes foram para DELT3, EPSI3 e ZETA3, proporcionalmente aos seus T, até DELT3 bater o teto de 25%. Por isso ZETA3 tem alvo maior que ALFA3 mesmo com T menor.
- **EPSI3** está no alvo (16,4%), mas está cara (V = 0,20), então não recebe aporte. Fica mantida.
- **BETA4** já está acima do alvo (R$ 2.500 contra R$ 2.245), então não recebe aporte.
- **Teto de setor no aporte:** comprar ALFA3 e GAMA3 até o alvo levaria Utilidade Pública a 41,4%, porque BETA4 está acima do alvo. Os dois aportes foram reduzidos para o setor fechar em 40%.
- **Sobra:** os gaps somaram R$ 8.555. Dos R$ 1.445 restantes, R$ 1.145 foram para ZETA3 (até o teto de 25%). Os outros R$ 300 não cabiam em ninguém e ficaram em caixa.
- **Execução:** ordens de R$ 9.678. Caixa final de R$ 322 (R$ 300 da sobra + R$ 22 de arredondamento).

Carteira depois do aporte: ALFA3 15,7% · BETA4 13,9% · GAMA3 10,3% · DELT3 24,9% · EPSI3 8,3% · ZETA3 25,0% · caixa 1,8%. Utilidade Pública fecha em 39,9%.

---

## 10. Manutenção, revisão e saída

### 10.1. Calendário

| Quando | O que | Por quê |
|---|---|---|
| **Revisão anual completa** (junho) | Todos os checks, vetos e tabelas (setor centenário, obsoletos) | Depois das DFPs (prazo de 31/mar) e do Formulário de Referência (prazo de 31/mai) |
| **Revisão intermediária** (setembro) | Só os checks automáticos com dados trimestrais e o veto de corrupção | Depois dos ITRs do 2º trimestre |
| **A cada aporte** | Preços, V, teto absoluto, B, alvo e aporte | Checks ficam congelados entre revisões; preço muda todo dia |
| **Contínuo** | Fatos relevantes das empresas da carteira | Um veto pode surgir a qualquer momento |

### 10.2. Regras de saída

| Situação | Ação |
|---|---|
| Veto disparado (4.1 ou 4.2) | Vender a posição inteira em até 90 dias |
| Nota cai abaixo de +1 | Peso-alvo zero e aportes suspensos. Vender se continuar abaixo de +1 na revisão seguinte |
| Ficha fica incompleta | Aportes suspensos até completar; sem venda |
| Posição passa de 35% (1,4 × teto) por valorização | Vender o excedente até 25% |
| Posição entre 25% e 35% | Nenhuma venda; ela se dilui pelos aportes nas outras |
| Valuation caro (B = 0) | Nunca é motivo de venda isolado |

Vendas de ações têm regras próprias de IR, como a isenção para vendas até R$ 20 mil por mês no mercado à vista que valia em 2025. Confirme a regra vigente antes de qualquer venda; quando houver escolha de prazo, prefira o mês em que a isenção se aplica.

### 10.3. Registro

Cada revisão gera uma **versão** das fichas (data, parâmetros, resultado). Cada aporte gera um registro de decisão com alvo, V, teto e ordens. O objetivo é poder responder depois: "por que comprei isso naquele dia, e com que informação?".

---

## 11. Parâmetros

| Parâmetro | Símbolo | v1 | v2 (padrão) | Comentário |
|---|---|---|---|---|
| Nota mínima para a carteira-alvo | $s_{min}$ | +1 (implícito) | +1 | 6 de 11 checks |
| Checks sem dado tolerados | — | — | 2 | Faltante conta como negativo |
| Janela do veto de corrupção | — | — | 10 anos | Cai antes se controlador e gestão envolvidos saírem |
| Peso da qualidade | α | 1 | 0,7 | Testar 0,5 / 0,6 / 0,7 / 0,8 / 1,0 |
| V mínimo para comprar | $v_{min}$ | — | 0,30 | Bloqueia os 30% mais caros |
| Teto absoluto como filtro | — | — | não (só alerta) | Testar ligado × desligado |
| Tolerância sobre o teto | τ | — | 0% | |
| Juro real (NTN-B longa) | $r_{real}$ | — | atualizar | Ler na data de referência |
| Prêmio de risco | π | — | 4% | |
| P/VP máximo (Graham) | — | 1,5 | 1,5 | Como no original |
| Yield mínimo (Bazin) | — | 6% | max(6%, $r_{real}$) | |
| Teto por empresa | $c_{emp}$ | — | 25% | |
| Teto por setor | $c_{set}$ | — | 40% | Setor B3 |
| Folga da sobra sobre o alvo | — | — | +50% | |
| Venda forçada por concentração | — | — | 35% | 1,4 × $c_{emp}$ |
| Ordem mínima | — | — | R$ 100 | |
| ROE mínimo (mediana de 5 anos) | — | 5% | 10% | |
| Crescimento (CAGR de 5 anos) | — | 5% nominal | > 0 real (IPCA) | Receita ou lucro |
| Demais thresholds | — | 2× / 100 / 30 anos | iguais | DL/EBITDA, setor, idade |

---

## 12. Fórmula consolidada da v2

Para cada empresa: $E_i$ (vetos), $S_i=2\sum_j x_{ij}-11$, $Q_i=\max(0,S_i)/11$, $V_i$, $PT_i$.

$$
U=\{i:\ E_i=1,\ \text{ficha completa},\ S_i\geq 1\},\qquad T_i=\alpha Q_i+(1-\alpha)V_i
$$

$$
w^*=\text{WaterFill}\left(T_U;\ c_{emp},\ c_{set}\right),\qquad \sum_i w^*_i\leq1
$$

$$
B_i=\mathbb{1}[V_i\geq v_{min}]\qquad(\times\ \mathbb{1}[P_i\leq PT_i(1+\tau)]\ \text{se a âncora estiver ligada})
$$

$$
g_i=B_i\max(0,\ W w^*_i-H_i)\ \ (\text{reduzido pelo teto de setor}),\qquad A_i=\min\left(1,\frac{C}{\sum_k g_k}\right)g_i\ +\ \text{sobra}_i
$$

**Compatibilidade com a v1:** com α = 1, $c_{emp}=c_{set}=100\%$, sem vetos, sem posições anteriores e $B_i=1$, temos $A_i=C\,\max(0,S_i)/\sum_k\max(0,S_k)$, que é exatamente a fórmula da v1. O teste automatizado do apêndice confirma isso no exemplo R$ 7.500 / R$ 2.500.

---

## 13. Validação empírica (antes de confiar no modelo)

### 13.1. O que dá para testar no passado

Só os itens **automáticos e point-in-time** podem ser reconstruídos sem viés: checks 1, 2, 3, 6, 7, 9 (parte do controle), 11, parte do 10 e todo o valuation. Os itens manuais (5, 8, partes de 9 e 10, vetos) não podem ser avaliados "como você os avaliaria em 2015" sem contaminação pelo que se sabe hoje.

**Consequência:** o backtest testa uma **versão automatizável** do modelo (checks manuais neutros ou removidos, com S reescalado). Os itens manuais são validados de outro modo: registrando as avaliações a partir de agora e comparando-as com o resultado ao longo dos anos.

### 13.2. Desenho

- **Dados:** demonstrações da CVM por DT_RECEB, universo **incluindo empresas canceladas** (sem viés de sobrevivência), preços ajustados por proventos.
- **Rebalanceamento simulado:** aportes mensais iguais, revisão de checks em junho e setembro, como na seção 10.
- **Custos:** emolumentos e spread estimado, proporcional à liquidez.
- **Período:** desenho com dados até 2019 e teste fora da amostra de 2020 em diante, depois walk-forward.
- **Grade pré-registrada:** α ∈ {0,5; 0,6; 0,7; 0,8; 1,0}, $v_{min}$ ∈ {0; 0,3; 0,5}, teto absoluto ligado ou desligado, forma aditiva ou multiplicativa. **Anotar quantas combinações foram testadas**: escolher a melhor de 60 variantes infla o resultado.

### 13.3. Comparações e métricas

- **Benchmarks:** Ibovespa (já é índice de retorno total), IDIV, CDI, carteira igual-ponderada do universo elegível, regra da v1 e versão só-qualidade (α = 1).
- **Métricas:** CAGR, volatilidade, Sharpe sobre o CDI, drawdown máximo e duração, turnover, número médio de empresas, caixa médio, concentração máxima.
- **Pergunta-chave:** a camada de valuation melhora o resultado ajustado ao risco **fora da amostra**? Se não melhorar, simplifique: α = 1 e valuation só como filtro.

---

### 13.4. Primeiro resultado (2 de novembro de 2026)

O primeiro backtest da versão automatizável está em `docs/qmod-backtest-v2.1.pdf`, e o código em `research/qmod-backtest/`. Foram 100 aportes mensais de jul/2018 a out/2026, num universo de 114 empresas com preço no banco do terminal.

| Estratégia | Retorno ao ano |
|---|---:|
| Modelo v2.1 | 10,2% |
| Igual-ponderada do mesmo universo | 12,9% |
| Igual-ponderada só das elegíveis | 10,4% |
| Ibovespa | 10,6% |
| CDI | 9,4% |

- **Contra a igual-ponderada:** o modelo não a superou.
- **Critérios:** quase nenhum separou vencedores de perdedores.
- **Valuation:** não mostrou poder preditivo.
- **Viés de sobrevivência:** o universo só tem empresas listadas hoje, e nove das dez maiores altas reprovaram no filtro de 2018.
- **Conclusão:** o teste não refuta nem sustenta a tese. Ele precisa ser refeito com o universo point-in-time (COTAHIST importado).

## 14. Mapeamento para o PersonalBB Terminal

O que já existe no repositório e o que falta para a função (nome sugerido **QMOD**, a confirmar que não conflita com funções existentes).

| Necessidade | Já existe | Falta |
|---|---|---|
| Demonstrações point-in-time | `sources/cvm.py` (DFP/ITR com DT_RECEB), `research.facts(as_of=)` | ROE e lucro dos **controladores** (3.11.01) |
| ROE, P/L, P/VP, EV/EBIT, valor de mercado | `ratios.py` | ROE por mediana de 5 anos, yields |
| Dívida líquida, D&A, FCO, capex | `dcf.py` (inclui IFRS 16 e D&A da DFC) | EBITDA anual e DL/EBITDA por ano |
| Ações em circulação PIT, diluição | `pitshares.py` | CAGR do número de ações |
| Proventos | DIV / `dvdcal.py` (brapi) | Contagem de anos com pagamento, DPA médio de 5 anos |
| Volume médio diário | `liquidity.py` (ADTV 20/60) | ADTV de 63 pregões |
| Setor B3 | `sectorgroups.py` / `marketmap` (IBrA) | Tabelas do check 4 e dos obsoletos |
| Controle estatal | cadastro CVM, coluna `CONTROLE_ACIONARIO` (já armazenada) | — |
| Data de constituição | `DT_CONST` está no CSV do cadastro CVM, mas **não é gravada** hoje | Gravar a coluna em `load_cadastro` |
| Nível de governança | cadastro B3 (`CorpGovnLvlNm`, usado em `relsec.py`), índice IGC-NM (`members.py`) | Ler para o check 5a |
| Fatos relevantes | `ipe_feed.py` | Alerta para o veto de corrupção |
| Pares e liderança | `comps.py` | Ranking de receita no segmento |
| DCF | `dcf.py` | Ler o preço-alvo salvo, se houver |
| Juro real NTN-B | `tesouro.py` | — |
| Posições atuais | LEDGER (`ledger.py`) | — |
| Otimização, backtest, regras | `optimiser.py`, `backtest.py`, `rulebt.py` | Simulação com aportes |
| Registro de decisões | `decisions.py`, `thesis.py` | Ligar cada aporte a um registro |
| Itens manuais | — | Ficha editável com fonte e justificativa |

---

## 15. Roteiro de construção da função

**Fase 1: motor e fichas**
- Portar o código do apêndice para `sidecar/src/personalbb_worker/qmod.py`, com testes.
- Tabela de fichas (checks, vetos, fonte, justificativa, data) e rotas de leitura e escrita.
- Painel: lista de empresas com N, S, status e edição dos itens manuais.

**Fase 2: checks automáticos**
- Checks 1, 2, 3, 6, 7, 9a, 11 calculados dos dados point-in-time, com valor medido visível na ficha.
- Gravar `DT_CONST` no cadastro.

**Fase 3: valuation**
- Métricas, percentis por pares e histórico, Graham*, Bazin* e DCF.
- NTN-B lida automaticamente na data de referência.

**Fase 4: carteira e aporte**
- Carteira-alvo a partir do LEDGER, simulação do aporte, ordens arredondadas, registro em `decisions`.

**Fase 5: validação**
- Backtest da versão automatizável (seção 13) e relatório comparativo.

---

## 16. Decisões tomadas

**Fechadas em 2 de novembro de 2026 (versão 2.1):**

| Decisão | Escolha |
|---|---|
| Corrupção e setor obsoleto | Vetos absolutos |
| Janela do veto de corrupção | 10 anos, ou antes se controlador e gestão envolvidos saírem |
| Papel do valuation | Filtro de compra (V ≥ 0,30) e ajuste de peso (T = αQ + (1−α)V) |
| Graham e Bazin ajustados | Só referência e alerta, sem bloquear compras |
| Escopo da alocação | Carteira-alvo inteira, com aporte preenchendo a distância até o alvo |
| Concentração | Teto de 25% por empresa e 40% por setor |
| ROE mínimo | 10% (mediana de 5 anos) |
| Crescimento | CAGR real de 5 anos > 0 (receita ou lucro) |
| Critério 9 | Exige as duas condições (sem controle estatal e sem cliente ≥ 20%) |

**Ficam para o backtest, não para opinião:** α, $v_{min}$, os tetos de concentração, a forma aditiva ou multiplicativa e o teto absoluto como filtro.

**Precisam do seu julgamento uma única vez:** as tabelas de setor centenário (5.3) e de segmentos obsoletos (4.2). Depois de revisadas, ficam congeladas até a revisão anual.

---

## Apêndice A: implementação de referência (Python, só biblioteca padrão)

Código testado. Executado, reproduz o exemplo da seção 9. A coleta dos dados fica com a camada de dados do terminal; este módulo recebe checks, V, preços e posições prontos.

```python
"""Modelo quantamental v2: vetos -> qualidade (S, Q) -> valuation (V, filtro) -> carteira-alvo -> aporte.

Referência de implementação, só biblioteca padrão. Os dados de entrada (checks, métricas, preços)
vêm prontos; a coleta é responsabilidade da camada de dados do terminal.
"""

from dataclasses import dataclass, field
from math import floor, sqrt

CRITERIOS = (
    "roe", "dividendos", "crescimento", "setor_centenario", "boa_gestao", "endividamento",
    "blue_chip", "inovacao", "independencia", "lideranca", "idade_empresa",
)


@dataclass(frozen=True)
class Params:
    s_min: int = 1                 # nota mínima para entrar na carteira-alvo (6 de 11 checks)
    max_faltantes: int = 2         # mais que isso -> ficha incompleta, sem alocação
    alpha: float = 0.70            # peso da qualidade em T = alpha*Q + (1-alpha)*V
    v_min: float = 0.30            # filtro relativo: abaixo disso não compra
    ancora_absoluta: bool = False  # True exige preço <= teto de Graham*/Bazin*/DCF (variante do backtest)
    tolerancia_ancora: float = 0.0
    juro_real: float = 0.07        # NTN-B longa (atualizar na data de referência)
    premio_risco: float = 0.04
    pvp_max_graham: float = 1.5
    dy_min_bazin: float = 0.06
    teto_empresa: float = 0.25
    teto_setor: float = 0.40
    folga_alvo: float = 0.50       # a sobra do aporte pode levar uma posição até alvo x 1,5 (e nunca acima do teto)
    ordem_minima: float = 100.0    # R$; ordens menores não são enviadas


@dataclass
class Empresa:
    ticker: str
    setor: str
    preco: float
    checks: dict                   # critério -> True / False / None (sem dado)
    veto_corrupcao: bool | None    # True = vetada, None = não avaliado
    veto_obsoleto: bool | None
    v: float | None = None         # Valuation Score relativo (0 = mais cara, 1 = mais barata)
    lpa_medio_3a: float | None = None
    vpa: float | None = None
    dpa_medio_5a: float | None = None
    preco_dcf: float | None = None
    posicao: float = 0.0           # valor de mercado da posição atual, R$
    out: dict = field(default_factory=dict)


# ------------------------------------------------------------------ camada 1 e 2

def nota(checks: dict) -> tuple[int, int, int]:
    """(S, N, faltantes). Check sem dado conta como negativo."""
    if set(checks) != set(CRITERIOS):
        raise ValueError(f"esperados os 11 critérios, recebidos {sorted(checks)}")
    if any(v not in (True, False, None) for v in checks.values()):
        raise ValueError("cada check deve ser True, False ou None")
    n = sum(v is True for v in checks.values())
    faltantes = sum(v is None for v in checks.values())
    return 2 * n - len(CRITERIOS), n, faltantes


def status(e: Empresa, p: Params) -> str:
    if e.veto_corrupcao is None or e.veto_obsoleto is None:
        return "pendente"
    if e.veto_corrupcao or e.veto_obsoleto:
        return "vetada"
    s, _, faltantes = nota(e.checks)
    if faltantes > p.max_faltantes:
        return "incompleta"
    return "elegivel" if s >= p.s_min else "nota_baixa"


# ------------------------------------------------------------------ camada 3

def percentil_cs(x: float, universo: list[float]) -> float:
    """Posição de x entre os pares (0..1), com empates contando meio."""
    if not universo:
        raise ValueError("universo vazio")
    menores = sum(u < x for u in universo)
    iguais = sum(u == x for u in universo)
    return (menores + 0.5 * iguais) / len(universo)


def percentil_ts(x: float, historico: list[float]) -> float:
    return percentil_cs(x, historico)


def valuation_score(metricas: dict[str, tuple[float, list[float], list[float]]], minimo: int = 2) -> float | None:
    """metricas: nome -> (valor atual, valores dos pares, histórico próprio 5a).
    Todas as métricas devem estar no formato 'maior = mais barato' (yields)."""
    notas = []
    for valor, pares, hist in metricas.values():
        partes = []
        if pares:
            partes.append(percentil_cs(valor, pares))
        if hist:
            partes.append(percentil_ts(valor, hist))
        if partes:
            notas.append(sum(partes) / len(partes))
    return sum(notas) / len(notas) if len(notas) >= minimo else None


def graham_ajustado(lpa: float | None, vpa: float | None, p: Params) -> float | None:
    if not lpa or not vpa or lpa <= 0 or vpa <= 0:
        return None
    k = p.pvp_max_graham / (p.juro_real + p.premio_risco)   # 1,5 x 15 = 22,5 no original
    return sqrt(k * lpa * vpa)


def bazin_ajustado(dpa: float | None, p: Params) -> float | None:
    if not dpa or dpa <= 0:
        return None
    return dpa / max(p.dy_min_bazin, p.juro_real)


def preco_teto(e: Empresa, p: Params) -> float | None:
    tetos = [t for t in (graham_ajustado(e.lpa_medio_3a, e.vpa, p), bazin_ajustado(e.dpa_medio_5a, p), e.preco_dcf)
             if t is not None]
    return max(tetos) if tetos else None


def pode_comprar(e: Empresa, p: Params) -> tuple[bool, str]:
    if e.v is None:
        return False, "valuation indisponível"
    if e.v < p.v_min:
        return False, f"V={e.v:.2f} < {p.v_min:.2f}"
    if p.ancora_absoluta:
        teto = preco_teto(e, p)
        if teto is not None and e.preco > teto * (1 + p.tolerancia_ancora):
            return False, f"preço {e.preco:.2f} > teto {teto:.2f}"
    return True, "ok"


# ------------------------------------------------------------------ camada 4 e 5

def water_fill(score: dict[str, float], cap_nome: dict[str, float], grupo: dict[str, str],
               cap_grupo: dict[str, float], orcamento: float, tol: float = 1e-12) -> dict[str, float]:
    """Distribui `orcamento` proporcionalmente a `score`, respeitando teto por nome e por grupo.
    O que não couber fica sem alocar (caixa)."""
    w = {k: 0.0 for k in score}
    livres = {k for k, s in score.items() if s > 0 and cap_nome[k] > tol and cap_grupo[grupo[k]] > tol}
    restante = orcamento
    while restante > tol and livres:
        soma = sum(score[k] for k in livres)
        lam = restante / soma
        for k in livres:
            lam = min(lam, (cap_nome[k] - w[k]) / score[k])
        for g in {grupo[k] for k in livres}:
            usado = sum(w[k] for k in w if grupo[k] == g)
            s_g = sum(score[k] for k in livres if grupo[k] == g)
            lam = min(lam, (cap_grupo[g] - usado) / s_g)
        for k in livres:
            w[k] += lam * score[k]
        restante -= lam * soma
        cheios_g = {g for g in cap_grupo if cap_grupo[g] - sum(w[k] for k in w if grupo[k] == g) <= tol}
        livres = {k for k in livres if cap_nome[k] - w[k] > tol and grupo[k] not in cheios_g}
    return w


def carteira_alvo(empresas: list[Empresa], p: Params) -> dict[str, float]:
    t = {}
    for e in empresas:
        e.out["status"] = status(e, p)
        s, n, _ = nota(e.checks)
        e.out.update(S=s, N=n, Q=max(0, s) / len(CRITERIOS))
        e.out["T"] = p.alpha * e.out["Q"] + (1 - p.alpha) * (e.v if e.v is not None else 0.0)
        if e.out["status"] == "elegivel":
            t[e.ticker] = e.out["T"]
    setor = {e.ticker: e.setor for e in empresas if e.ticker in t}
    return water_fill(t, {k: p.teto_empresa for k in t}, setor, {g: p.teto_setor for g in set(setor.values())}, 1.0)


def aporte(empresas: list[Empresa], capital: float, p: Params) -> dict:
    alvo = carteira_alvo(empresas, p)
    por = {e.ticker: e for e in empresas}
    patrimonio = sum(e.posicao for e in empresas) + capital
    compravel = {}
    for e in empresas:
        ok, motivo = pode_comprar(e, p)
        e.out["compra"] = motivo
        compravel[e.ticker] = ok and e.ticker in alvo
    # 1) preencher a distância até o alvo
    gap = {k: max(0.0, alvo[k] * patrimonio - por[k].posicao) for k in alvo if compravel[k]}
    for g in {por[k].setor for k in gap}:          # o teto do setor vale já nesta etapa
        folga_g = max(0.0, p.teto_setor * patrimonio - sum(e.posicao for e in empresas if e.setor == g))
        do_setor = [k for k in gap if por[k].setor == g]
        soma_g = sum(gap[k] for k in do_setor)
        if soma_g > folga_g:
            for k in do_setor:
                gap[k] *= folga_g / soma_g
    soma_gap = sum(gap.values())
    a = {k: (capital * g / soma_gap if soma_gap > capital else g) for k, g in gap.items()}
    # 2) sobra: proporcional ao alvo, até alvo x (1 + folga), teto por empresa e teto por setor; o resto fica em caixa
    sobra = capital - sum(a.values())
    if sobra > 1e-9 and a:
        setor = {k: por[k].setor for k in a}
        lim = {k: min(p.teto_empresa, alvo[k] * (1 + p.folga_alvo)) for k in a}
        cap_n = {k: max(0.0, lim[k] * patrimonio - por[k].posicao - a[k]) for k in a}
        cap_g = {}
        for g in set(setor.values()):
            ocupado = sum(e.posicao for e in empresas if e.setor == g) + sum(a[k] for k in a if setor[k] == g)
            cap_g[g] = max(0.0, p.teto_setor * patrimonio - ocupado)
        extra = water_fill({k: alvo[k] for k in a}, cap_n, setor, cap_g, sobra)
        a = {k: a[k] + extra[k] for k in a}
    # 3) arredondar para ações inteiras e respeitar a ordem mínima
    ordens = {}
    for k, valor in a.items():
        q = floor(valor / por[k].preco)
        if q * por[k].preco >= p.ordem_minima:
            ordens[k] = (q, q * por[k].preco)
    gasto = sum(v for _, v in ordens.values())
    return {"alvo": alvo, "aporte_teorico": a, "ordens": ordens, "caixa": capital - gasto, "patrimonio": patrimonio,
            "sobra_nao_alocada": capital - sum(a.values())}


# ------------------------------------------------------------------ exemplo

def _checks(n: int, falta: int = 0) -> dict:
    vals = [True] * n + [None] * falta + [False] * (11 - n - falta)
    return dict(zip(CRITERIOS, vals))


EXEMPLO = [
    Empresa("ALFA3", "Utilidade pública", 36.0, _checks(10), False, False, v=0.60,
            lpa_medio_3a=4.0, vpa=25.0, dpa_medio_5a=2.8, posicao=2000),
    Empresa("BETA4", "Utilidade pública", 22.0, _checks(9), False, False, v=0.45,
            lpa_medio_3a=2.2, vpa=14.0, dpa_medio_5a=1.6, posicao=2500),
    Empresa("GAMA3", "Utilidade pública", 15.0, _checks(8), False, False, v=0.70,
            lpa_medio_3a=1.6, vpa=11.0, dpa_medio_5a=1.1, posicao=0),
    Empresa("DELT3", "Financeiro", 30.0, _checks(9), False, False, v=0.55,
            lpa_medio_3a=3.5, vpa=24.0, dpa_medio_5a=2.4, posicao=2000),
    Empresa("EPSI3", "Bens industriais", 50.0, _checks(8), False, False, v=0.20,
            lpa_medio_3a=2.0, vpa=10.0, dpa_medio_5a=0.9, posicao=1500),
    Empresa("ZETA3", "Consumo", 12.0, _checks(7), False, False, v=0.80,
            lpa_medio_3a=1.3, vpa=9.0, dpa_medio_5a=0.85, posicao=0),
    Empresa("ETA3", "Petróleo e gás", 35.0, _checks(10), True, False, v=0.90,
            lpa_medio_3a=6.0, vpa=30.0, dpa_medio_5a=4.0, posicao=0),
    Empresa("TETA3", "Consumo", 18.0, _checks(5), False, False, v=0.75,
            lpa_medio_3a=1.0, vpa=8.0, dpa_medio_5a=0.6, posicao=0),
]

if __name__ == "__main__":
    p = Params()
    r = aporte(EXEMPLO, 10_000.0, p)
    print(f"Patrimônio após aporte: R$ {r['patrimonio']:,.2f}")
    print(f"{'Ticker':6} {'Setor':17} {'N':>2} {'S':>3} {'Q':>5} {'V':>5} {'T':>5} {'Status':10} {'Teto':>7} {'Alvo':>6}"
          f" {'Atual':>7} {'Aporte':>8} {'Ordem':>12}  Compra")
    for e in EXEMPLO:
        o = e.out
        teto = preco_teto(e, p)
        q, val = r["ordens"].get(e.ticker, (0, 0.0))
        print(f"{e.ticker:6} {e.setor:17} {o['N']:>2} {o['S']:+3d} {o['Q']:5.3f} {e.v:5.2f} {o['T']:5.3f} {o['status']:10}"
              f" {teto:7.2f} {r['alvo'].get(e.ticker, 0):6.1%} {e.posicao:7.0f} {r['aporte_teorico'].get(e.ticker, 0):8.2f}"
              f" {q:>4} x {e.preco:5.2f}  {o['compra']}")
    print(f"Soma do alvo: {sum(r['alvo'].values()):.4f} | sobra não alocada: R$ {r['sobra_nao_alocada']:,.2f}"
          f" | caixa após ordens: R$ {r['caixa']:,.2f}")
```

### Testes mínimos

```python
from quantamental_v2 import *  # o módulo acima salvo como quantamental_v2.py
p=Params()
# nota
assert nota(dict.fromkeys(CRITERIOS, True))[0]==11 and nota(dict.fromkeys(CRITERIOS, False))[0]==-11
# compatibilidade v1: alpha=1, sem tetos -> pesos proporcionais a S
e=[Empresa("A","x",10,{c:i<10 for i,c in enumerate(CRITERIOS)},False,False,v=.5),
   Empresa("B","y",10,{c:i<7 for i,c in enumerate(CRITERIOS)},False,False,v=.5)]
w=carteira_alvo(e,Params(alpha=1,teto_empresa=1,teto_setor=1))
assert abs(w["A"]-.75)<1e-12 and abs(w["B"]-.25)<1e-12, w
# tetos: 2 empresas, teto 25% -> 50% caixa
w=carteira_alvo(e,Params())
assert abs(w["A"]-.25)<1e-12 and abs(w["B"]-.25)<1e-12
# setor: 3 no mesmo setor, teto setor 40%
w=water_fill({"a":3,"b":2,"c":1},{k:.25 for k in "abc"},{k:"g" for k in "abc"},{"g":.4},1.0)
assert abs(sum(w.values())-.4)<1e-12 and abs(w["a"]/w["c"]-3)<1e-9
# nenhum elegível -> nada
assert carteira_alvo([Empresa("Z","x",1,dict.fromkeys(CRITERIOS,False),False,False,v=1)],p)=={}
# veto pendente
assert status(Empresa("Z","x",1,dict.fromkeys(CRITERIOS,True),None,False),p)=="pendente"
# faltantes
c=dict.fromkeys(CRITERIOS,True); c["roe"]=c["inovacao"]=c["lideranca"]=None
assert status(Empresa("Z","x",1,c,False,False),p)=="incompleta"
# graham original com k=22.5
assert abs(graham_ajustado(4,25,Params(juro_real=1/15-.0,premio_risco=0))-sqrt(22.5*100))<1e-9
# aporte nunca excede capital
r=aporte(EXEMPLO,10000,p); assert r["caixa"]>=0 and sum(v for _,v in r["ordens"].values())<=10000
print("ok")
# teto de setor respeitado após o aporte
r=aporte(EXEMPLO,10000,p); W=r['patrimonio']
for g in {e.setor for e in EXEMPLO}:
    tot=sum(e.posicao+r['aporte_teorico'].get(e.ticker,0) for e in EXEMPLO if e.setor==g)
    comprou=any(r['aporte_teorico'].get(e.ticker,0)>0 for e in EXEMPLO if e.setor==g)
    assert not comprou or tot<=p.teto_setor*W+1e-6, (g,tot/W)
    for e in EXEMPLO:
        if r['aporte_teorico'].get(e.ticker,0)>0: assert e.posicao+r['aporte_teorico'][e.ticker]<=p.teto_empresa*W+1e-6
print("ok2")
```
