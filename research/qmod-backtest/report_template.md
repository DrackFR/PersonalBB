---
title: "Modelo Quantamental Pessoal v2.1"
subtitle: "Formulação matemática e backtest point-in-time (B3, jul/2018–out/2026)"
author: "Tese: Eduardo · Documento técnico para verificação por terceiros"
date: "2 de novembro de 2026"
lang: pt-BR
mainfont: Inter
mainfontoptions: "Scale=0.92"
mathfont: "Latin Modern Math"
geometry: "a4paper, margin=2cm"
fontsize: 10pt
linestretch: 1.15
colorlinks: true
linkcolor: "blue"
toc: true
toc-depth: 2
numbersections: true
header-includes:
  - \usepackage{etoolbox}
  - \AtBeginEnvironment{longtable}{\scriptsize}
  - \setlength{\tabcolsep}{3.5pt}
  - \usepackage{fancyhdr}
  - \pagestyle{fancy}
  - \fancyhf{}
  - \fancyhead[L]{\footnotesize Modelo Quantamental v2.1 — formulação e backtest}
  - \fancyhead[R]{\footnotesize \thepage}
  - \renewcommand{\headrulewidth}{0.3pt}
---

\newpage

# Sumário executivo

**O que foi testado.** Um modelo pessoal de seleção e alocação de ações em cinco camadas: vetos, qualidade (checks binários), valuation, carteira-alvo com tetos de concentração e aportes mensais. O teste simula aportes de R\$ 1.000 por mês de julho de 2018 a outubro de 2026 (100 meses). Usa só informação disponível em cada data: demonstrações da CVM pela data de recebimento.

**Resultado principal (retorno ponderado no tempo, ao ano):**

| Modelo v2.1 | Só qualidade | Regra v1 | v2.1 + teto Graham/Bazin | Igual-ponderada do mesmo universo | Ibovespa | CDI |
|---:|---:|---:|---:|---:|---:|---:|
| **{{V_CAGR}}** | {{Q_CAGR}} | {{V1_CAGR}} | {{ANC_CAGR}} | {{EW_CAGR}} | {{IB_CAGR}} | {{CDI_CAGR}} |

**Leitura honesta:**

1. **O modelo não superou o seu teste mais justo.** Comprar todas as empresas do mesmo universo em pesos iguais rendeu mais. O excesso do modelo foi {{EX_EW}} a.a. (estatística t = {{EX_EW_T}}; o modelo ganhou em {{EX_HIT}} dos meses).
2. **Contra o Ibovespa e o CDI**, o modelo ficou praticamente empatado: {{V_CAGR}} contra {{IB_CAGR}} e {{CDI_CAGR}}. Num período em que o CDI rendeu quase o mesmo que a bolsa, isso não é evidência a favor da tese.
3. **Valuation:** entre as versões do próprio modelo, a camada de valuation acrescentou {{Q_EX}} a.a. sobre a versão só-qualidade, sem significância estatística (t = {{Q_EX_T}}) e dentro do ruído dos dados de entrada (seção 8). O teto de Graham/Bazin reduziu a volatilidade ({{ANC_VOL}} contra {{V_VOL}}) e a queda máxima ({{ANC_DD}} contra {{V_DD}}), em boa parte por manter {{ANC_CASH}} em caixa em média.
4. **Critérios:** quase nenhum deles separou vencedores de perdedores neste período. Em 7 dos 8 critérios testáveis, quem reprovou rendeu em média mais que quem passou.
5. **O modelo, na prática, é uma igual-ponderada das elegíveis.** Comprar todas as elegíveis em pesos iguais rendeu {{ELIG_CAGR}} a.a., praticamente o mesmo que o modelo. As não elegíveis renderam {{INEL_CAGR}} a.a.
6. **Viés de sobrevivência:** o universo testado tem só empresas listadas hoje, escolhidas com o conhecimento de hoje. Nove das dez maiores altas do período **reprovaram** no filtro de 2018 (entre elas PRIO3, BMEB3 e JHSF3), e as empresas ruins que quebraram não estão na amostra. Ponderado por valor de mercado, o mesmo universo rendeu {{CAP_CAGR}}, igual ao Ibovespa. Por isso, **este teste não refuta a tese, mas também não a sustenta**. O teste decisivo exige o universo histórico completo (seção 10).

**Com o choque de 26/10/2026.** No pregão seguinte ao 2º turno das eleições, o Ibovespa caiu 13,9%. Até 30/09/2026 os números eram: modelo {{V_CAGR_SEP}}, igual-ponderada {{EW_CAGR_SEP}}, Ibovespa {{IB_CAGR_SEP}}. As conclusões não mudam.

# A tese em uma frase

*Comprar, por meio de aportes regulares, empresas duradouras, rentáveis, pouco endividadas, bem geridas e pagadoras de dividendos, sem pagar caro por elas e sem deixar a carteira depender de uma única empresa ou setor.*

A especificação completa e as definições operacionais estão no documento `modelo-quantamental-v2.md` (v2.1). Este relatório repete as fórmulas e mostra o que o backtest pôde e não pôde testar.

# Formulação matemática

## Notação

| Símbolo | Significado |
|---|---|
| $i$ | empresa do universo; $t$ data de avaliação (fim de mês); $R$ data de revisão anual (fim de junho) |
| $L_i(t)$ | último exercício social de $i$ com DFP **recebida pela CVM** até $t$ |
| $X_{i,y}$ | valor contábil do exercício $y$ (receita $Rec$, lucro dos controladores $LL$, PL dos controladores $PL$, EBIT, D&A, dívida bruta $DB$, caixa $Cx$, FCO, capex) |
| $P_{i,t}$, $MC_{i,t}$ | preço e valor de mercado em $t$; $MC = P \times$ ações em circulação conhecidas em $t$ |
| $C$, $H_{i,t}$, $W_t$ | aporte do mês, valor da posição e patrimônio após o aporte, $W_t=\sum_i H_{i,t}+\text{caixa}_t+C$ |

## Camada 1: elegibilidade

$$
E_i=(1-\mathbb{1}^{\text{corrupção}}_i)\,(1-\mathbb{1}^{\text{obsoleto}}_i)
$$

O veto de corrupção vale por 10 anos a partir do fato confirmado (condenação, acordo de leniência, sanção), ou até a saída do controlador e dos administradores envolvidos. O veto de setor obsoleto usa uma lista fixada antes da avaliação. *Os vetos não entram no backtest* (seção 9).

## Camada 2: qualidade

Cada critério $j$ gera $x_{ij}\in\{0,1\}$; sem dado conta como 0. Com 11 critérios:

$$
N_i=\sum_{j=1}^{11}x_{ij},\qquad S_i=2N_i-11\in\{-11,-9,\dots,+11\},\qquad Q_i=\frac{\max(0,S_i)}{11}
$$

A empresa entra na carteira-alvo se $E_i=1$, tiver no máximo 2 checks sem dado e $S_i\ge+1$.

Regras dos critérios automatizáveis, com $y\in\{L-4,\dots,L\}$:

$$
\begin{aligned}
x_{1}&=\mathbb{1}\!\left[\operatorname{mediana}_y\frac{LL_y}{\tfrac12(PL_y+PL_{y-1})}>10\%\ \wedge\ PL_y>0\ \forall y\right]\\
x_{2}&=\mathbb{1}\!\left[\#\{y:\text{houve provento com data-ex no ano }y\}\ge 4\right]\\
x_{3}&=\mathbb{1}\!\left[\frac{Rec_L/Rec_{L-5}}{I_L/I_{L-5}}>1\ \ \vee\ \ \frac{LL_L/LL_{L-5}}{I_L/I_{L-5}}>1\right],\quad I=\text{IPCA de dezembro}\\
x_{6}&=\mathbb{1}\!\left[\forall y:\ DL_y\le0\ \ \vee\ \ \big(EBITDA_y>0\ \wedge\ DL_y/EBITDA_y<2\big)\right]\\
&\qquad DL=DB-Cx,\quad EBITDA=EBIT+D\&A\\
x_{7}&=\mathbb{1}\!\left[MC_R\ge R\$\,10\text{ bi}\ \wedge\ \overline{VF}_{63}\ge R\$\,50\text{ mi}\right]\quad(\overline{VF}_{63}:\text{ volume financeiro médio, 63 pregões})\\
x_{9a}&=\mathbb{1}[\text{controle não estatal em }R]\\
x_{10}&=\mathbb{1}\!\left[Rec_{i,L}=\max_{k\in\text{setor}(i)}Rec_{k,L}\right]\\
x_{11}&=\mathbb{1}[R-\text{fundação}\ge30\text{ anos}]
\end{aligned}
$$

O check 4 (setor com mais de 100 anos) vem de uma tabela fixa por setor. Os checks 5 (boa gestão), 8 (inovação) e a parte (b) do 9 (cliente com 20% ou mais da receita) são de julgamento.

## Camada 3: valuation

Métricas no formato *yield* (quanto maior, mais barato):

- **Não financeiras:** $LL/MC$, $EBIT/EV$ com $EV=MC+DL$, e $(FCO+\text{capex})/MC$.
- **Bancos e seguradoras:** $LL/MC$, $PL/MC$ e dividend yield de 12 meses.

Para a métrica $m$ da empresa $i$ no mês $t$:

$$
p^{cs}_{imt}=\frac{\#\{k\in G: m_k<m_i\}+\tfrac12\#\{k\in G: m_k=m_i\}}{|G|}
$$

e $p^{ts}_{imt}$ é o mesmo percentil, calculado contra os valores da própria empresa $i$ nos 60 meses anteriores.

$G$ é o setor quando tem pelo menos 5 empresas; caso contrário, o grupo (financeiras ou não financeiras). O percentil de série temporal exige pelo menos 24 meses de histórico.

$$
V_{it}=\frac{1}{|M_{it}|}\sum_{m\in M_{it}}\overline{\left(p^{cs}_{imt},\,p^{ts}_{imt}\right)}\in[0,1],\qquad |M_{it}|\ge2
$$

**Teto absoluto (referência; desligado por padrão).**

$$
\text{Graham}^*=\sqrt{K\,\overline{LPA}_{3a}\,VPA},\quad K=\frac{1{,}5}{r_{real}+\pi};\qquad
\text{Bazin}^*=\frac{\overline{DPA}_{5a}}{\max(6\%,\,r_{real})}
$$

$$
PT=\max(\text{Graham}^*,\ \text{Bazin}^*,\ \text{DCF})
$$

Na fórmula original de Graham, $K=22{,}5$, que equivale a $r_{real}+\pi=6{,}7\%$. **Filtro de compra:**

$$
B_{it}=\mathbb{1}[V_{it}\ge v_{min}]\ \big(\times\ \mathbb{1}[P_{it}\le PT_{it}]\ \text{se o teto estiver ligado}\big),\qquad v_{min}=0{,}30
$$

## Camada 4: carteira-alvo

$$
T_i=\alpha Q_i+(1-\alpha)V_i,\quad \alpha=0{,}7\qquad(\text{variante multiplicativa: }T_i=Q_i(0{,}5+V_i))
$$

Os pesos-alvo $w^*$ são proporcionais a $T$ sob tetos, calculados por *water-filling*:

$$
w^*_i\propto T_i\ \text{(enquanto não bate teto)},\qquad w^*_i\le c_{emp}=25\%,\qquad \sum_{i\in g}w^*_i\le c_{set}=40\%,\qquad \sum_i w^*_i\le1
$$

**Algoritmo.** A cada passo, encontre o maior $\lambda$ que somado a $\lambda T_i$ em cada empresa livre não estoura nenhum teto nem o restante a distribuir. Some esse valor. Retire as empresas e os setores que bateram o teto. Repita até distribuir tudo ou não sobrar empresa livre. O que não couber vira caixa.

## Camada 5: aporte

$$
g_i=B_i\max(0,\,W w^*_i-H_i),\qquad A_i=\min\!\Big(1,\tfrac{C}{\sum_k g_k}\Big)g_i+\text{sobra}_i
$$

Os $g_i$ de um setor são reduzidos proporcionalmente quando passariam de $c_{set}W$.

A sobra é distribuída proporcionalmente a $w^*$, até $\min(c_{emp},1{,}5\,w^*_i)\,W$ por empresa e $c_{set}W$ por setor; o resto fica em caixa. O aporte nunca vende.

**Venda:** quando a empresa fica fora do conjunto elegível em duas revisões seguidas, ou quando uma posição passa de 35% (nesse caso, volta a 25%).

**Compatibilidade com a v1:** com $\alpha=1$, sem tetos, sem vetos e sem posições anteriores, $A_i=C\max(0,S_i)/\sum_k\max(0,S_k)$, que é a regra original.

## Métricas de desempenho

- **Retorno ponderado no tempo (TWR) do mês $t$:** $r_t=NAV^{-}_t/NAV^{+}_{t-1}-1$, onde $NAV^-$ é o patrimônio antes do aporte do mês e $NAV^+$ o patrimônio depois.
- **CAGR:** $\big(\prod_t(1+r_t)\big)^{12/n}-1$.
- **Volatilidade:** $\sigma(r_t)\sqrt{12}$.
- **Sharpe:** $\overline{(r_t-r^{CDI}_t)}\big/\sigma(r_t)\cdot\sqrt{12}$.
- **Queda máxima:** sobre o índice $\prod(1+r_t)$.
- **TIR do investidor:** taxa interna dos fluxos (aportes e patrimônio final), anualizada.
- **Excesso contra um benchmark:** média de $r_t-r^{b}_t$ vezes 12, com $t=\bar d/(s_d/\sqrt n)$.

# Desenho do backtest

| Item | Escolha |
|---|---|
| Período | 100 aportes mensais, de 29/06/2018 a 30/10/2026. A primeira revisão anual (jun/2018) precisa de 6 exercícios (2012–2017) para o critério de crescimento |
| Universo | {{NCOMP}} empresas da B3 com preço e proventos no banco do PersonalBB, uma ação por empresa (a mais líquida, sem units). Inclui 2018: {{EL0}} elegíveis; 2026: {{EL1}} |
| Fundamentos | DFPs da CVM 2013–2026 (todas as companhias). Cada exercício vale a partir da data de recebimento da versão cujos números estão no arquivo, ou da reapresentação como exercício anterior no DFP seguinte, o que vier primeiro |
| Ações em circulação | Formulário de Referência (CVM), última versão recebida até a data, menos ações em tesouraria |
| Preços e proventos | brapi (preço ajustado por desdobramentos, grupamentos e bonificações, não por proventos). Proventos creditados na data-ex; JCP líquido de 15% de IR |
| Caixa | Remunerado a 100% do CDI (BCB SGS 12). IPCA: IBGE/SIDRA 1737 |
| Revisões | Checks recalculados todo fim de junho; valuation, alvos e aportes todo fim de mês |
| Custos | 0,10% sobre cada compra e venda. IR sobre ganho de capital não modelado |
| Frações | Posições fracionárias (sem arredondamento para ações inteiras nem ordem mínima) |
| Benchmarks | Recebem os mesmos aportes: (i) igual-ponderada do mesmo universo, retorno total, rebalanceada mensalmente; (ii) Ibovespa; (iii) CDI |
| Parâmetros | Fixados no documento v2.1 **antes** de rodar o teste. Nenhum foi ajustado depois de ver o resultado |

**Critérios testados.** Nove dos onze, com nota reescalada: $S_9=2N-9$, elegível se $S_9\ge+1$ (5 de 9) e no máximo 2 sem dado; $Q=\max(0,S_9)/9$. Ficaram fora o 5 (boa gestão), o 8 (inovação), a parte (b) do 9 e os vetos, porque não podem ser reconstruídos para 2018 sem usar o que se sabe hoje.

# Resultados

## Desempenho, jul/2018–out/2026

{{FULL}}

![Crescimento de R\$ 1 (retorno ponderado no tempo). O CDI aparece tracejado. A linha pontilhada marca 26/10/2026.](/home/claude/bt/out/fig/curva.png){width=100%}

## Excesso de retorno

{{EXFULL}}

Até 30/09/2026, antes do choque de 26/10:

{{EXSEP}}

## Desempenho até 30/09/2026

{{SEP}}

## Subperíodos (CAGR)

{{SUB}}

## Retornos por ano-calendário

\* 2018: julho a dezembro; 2026: janeiro a outubro.

{{ANNUAL}}

![Versões do modelo: com valuation, só qualidade, regra v1 e com teto de Graham/Bazin.](/home/claude/bt/out/fig/variantes.png){width=100%}

![Queda desde o pico.](/home/claude/bt/out/fig/drawdown.png){width=100%}

## Por que o resultado é negativo: o universo

As 10 ações com maior retorno total no período e como o modelo as classificou na revisão de junho de 2018:

{{TOP}}

Só uma das dez (WEGE3) era elegível em 2018. Entre as elegíveis de 2018 estão algumas das maiores quedas do universo: BRKM5, MGLU3 e COGN3 perderam de 80% a 93%. Um universo montado a partir das ações que alguém acompanha hoje carrega exatamente esse padrão: as empresas fracas que deram certo estão presentes, e as que deram errado e saíram da bolsa estão ausentes.

## Características da carteira

A v2.1 teve em média {{NMED}} empresas, nenhuma acima de {{WMAX}} do patrimônio, e vendeu cerca de {{GIRO}} do patrimônio por ano.

Com tantas empresas elegíveis e pesos proporcionais a T, **a carteira resultante é muito diversificada e próxima de uma igual-ponderada das elegíveis**. O teto de 25% por empresa nunca foi atingido: a maior posição chegou a {{WMAX}}. A variante com teto de Graham/Bazin ficou com {{ANC_N}} empresas e {{ANC_CASH}} de caixa em média.

# Evidência por camada

## Critérios de qualidade

A cada revisão de junho, comparamos o retorno total dos 12 meses seguintes das empresas que passam em cada critério com o das que não passam.

![Diferença de retorno em 12 meses entre quem passa e quem não passa em cada critério.](/home/claude/bt/out/fig/criterios.png){width=100%}

{{CRIT}}

{{FAIXAS}}

As médias são puxadas por recuperações fortes de empresas de nota baixa que sobreviveram até hoje. Pelas medianas, as faixas ficam mais próximas, mas a nota alta continua sem mostrar vantagem.

## Valuation

Retorno do mês seguinte por tercil de V, entre as empresas elegíveis ({{VT_N}} meses, anualizado):

| | V baixo | V médio | V alto | alto − baixo |
|---|---:|---:|---:|---:|
| Retorno | {{VT_BAIXO}} | {{VT_MEDIO}} | {{VT_ALTO}} | {{VT_SPREAD}} (t = {{VT_T}}) |

O coeficiente de informação médio (correlação de Spearman entre V e o retorno do mês seguinte) foi {{VT_IC}} (t = {{VT_ICT}}): **nenhum poder preditivo mensurável** neste período e universo.

# Robustez: grade de variantes

Foram testadas **{{NGRID}} combinações**, definidas antes de rodar. Ordenadas por Sharpe:

{{GRID}}

Para comparação, a igual-ponderada do universo teve Sharpe de {{EW_SH}}.

**Nenhuma das variantes superou a igual-ponderada.** As melhores combinações dão menos peso à qualidade (α = 0,5) e ligam o teto de Graham/Bazin, que funciona sobretudo como redutor de risco via caixa. Como foram testadas {{NGRID}} combinações, a melhor delas tem viés de seleção. Ela não deve substituir o padrão sem um teste fora desta amostra.

# Auditoria independente

Antes da publicação, um segundo agente, sem acesso às conclusões, auditou o código e os dados. Ele reconstruiu os números por conta própria.

**Verificado e correto:**

- **Contabilidade da carteira:** as quatro trajetórias de patrimônio foram reconstruídas a partir dos registros de operações, com preços, proventos e CDI lidos diretamente do banco. A diferença máxima foi de $6\times10^{-16}$, e os retornos coincidem exatamente.
- **Benchmarks:** Ibovespa 10,56%, CDI 9,37% e igual-ponderada 12,94% ao ano.
- **Revisões recalculadas a partir dos arquivos brutos da CVM:** 9 combinações de empresa e ano, incluindo três bancos, todas idênticas.
- **Olhar à frente:** o histórico do Valuation Score usa só meses anteriores.
- **Eventos societários:** as quatro correções eliminam os saltos de preço, e a varredura de todos os saltos residuais não encontrou outro evento não ajustado em empresas da carteira.

**Corrigido depois da auditoria** (os números deste relatório já incluem as correções):

- Os custos de transação passaram a entrar no retorno do mês.
- A restituição de capital da Bradespar deixou de contar em dobro o dividendo do mesmo dia.
- A liquidez do critério "blue chip" passou a somar todas as classes de ações da empresa.
- A CESP entrou na tabela de controle estatal até a privatização de 2018.

Efeito conjunto: −0,1 p.p. ao ano na v2.1.

**Apontado e não corrigido:**

- **Contagem de ações dos FREs.** A data de recebimento dos FREs reapresentados aparece igual à data de referência, um leve olhar à frente. Há erros de unidade em alguns períodos: B3 cerca de 3× (mai/2021–mai/2022), IRB cerca de 30× (mai/2024–mai/2025), PRIO3 cerca de 10× antes de mai/2019 e ISAE4 cerca de 4× antes de 2019. Corrigir esses quatro casos deixa a v2.1 em 10,34%.
- **Sensibilidade a essa fonte.** Trocando os FREs pelas contagens dos DFP/ITR (que têm seus próprios erros de unidade), a v2.1 cai para cerca de 6,5% e a variante com Graham/Bazin para 8,1%. A versão só-qualidade fica em 9,75%. **As diferenças de até 2 p.p. entre as versões do modelo estão dentro do ruído dos dados de entrada.**
- **Escolha da classe de ação** pela liquidez do período inteiro, e idade da empresa pela data de constituição da pessoa jurídica atual (a Ambev reprova por isso).

# Limitações e vieses

1. **Viés de sobrevivência (o mais importante).** O universo tem só empresas listadas hoje, escolhidas por estarem no banco do usuário. Empresas que quebraram ou saíram da bolsa no período não estão nele. Evidência do tamanho do viés: a igual-ponderada do universo rendeu {{SURV}} a.a. acima do Ibovespa. O viés favorece justamente as empresas de baixa qualidade que sobreviveram, o que penaliza os critérios do modelo.
2. **Critérios de julgamento e vetos fora do teste.** Boa gestão, inovação, clientes relevantes e os vetos são justamente os filtros que protegeriam contra os casos de quebra que o viés de sobrevivência esconde.
3. **Fundamentos anuais.** O valuation usa o último DFP anual, não os 12 meses mais recentes via ITR. A informação fica até 15 meses defasada.
4. **Reapresentações.** Os arquivos da CVM trazem só os números da última versão. Esses números valem a partir do recebimento dessa versão, o que pode atrasar a disponibilidade. Exemplo: os DFPs 2016–2017 da Ambev só ficam disponíveis em julho de 2018.
5. **Valor de mercado de empresas com duas classes.** Calculado como ações totais × preço da classe escolhida. Conferido contra o valor de mercado atual informado pelo brapi, a diferença passa de 30% em 3 empresas (MULT3, RAPT e TFCO4).
6. **Controle estatal.** Tabela manual com datas de privatização (Eletrobras, Copel, Sabesp, BR Distribuidora), porque o campo da CVM só reflete o estado atual. Data de fundação e setor também vêm do cadastro atual.
7. **Execução idealizada.** Frações de ações, preço de fechamento do fim do mês, proventos creditados na data-ex, sem IR sobre ganho de capital e sem limite de liquidez.
8. **Teto de Graham/Bazin** com juro real fixo de 6% (o banco não tem o histórico da NTN-B).
9. **Escolha do ticker** pela liquidez média do período inteiro (efeito pequeno de olhar à frente na escolha entre ON e PN).
10. **Período curto.** São 100 meses, dominados por dois choques (março de 2020 e outubro de 2026). Com o erro de acompanhamento observado, diferenças de 2 a 3 p.p. ao ano não são estatisticamente distinguíveis de zero.

## Correções de dados aplicadas

| Problema | Tratamento |
|---|---|
| Volume do brapi na base de ações da época, preço na base atual | Volume financeiro = volume × preço × fatores de eventos posteriores |
| Eventos não ajustados pelo brapi: Engie 12/12/2018 (×1,25), EZTec 29/04/2019 (×1,2), SLC 02/05/2019 (×2), Marcopolo 08/03/2024 (×1,2) | Histórico de preço anterior dividido pelo fator. Detecção: salto de preço ≈ 1/fator da contagem de ações do FRE, fator redondo, sem queda de mercado no dia e sem evento no brapi em ±10 dias |
| Restituição de capital da Bradespar em ações da Vale (16/12/2021) | Tratada como distribuição em dinheiro igual à queda do preço, descontado o dividendo com data-ex no mesmo dia |
| Preço zero do BGIP4 em 18/05/2021 | Removido |
| Queda geral de 26/10/2026 | **Mantida**: evento real (Ibovespa −13,9% no pregão seguinte ao 2º turno) |

# Conclusão para a tese

- **O que o teste mostra:** neste universo e período, a versão automatizável do modelo **não agregou valor** sobre comprar todas as empresas do universo em pesos iguais. Também rendeu o mesmo que comprar todas as elegíveis em pesos iguais. Os critérios de qualidade, isoladamente, não separaram vencedores de perdedores.
- **O que o teste não pode mostrar:** se os critérios protegem contra quebras e saídas da bolsa. É o principal benefício esperado de uma tese de qualidade, e o universo testado não tem esses casos.
- **O que a camada de preço sugere:** o filtro de valuation e o teto de Graham/Bazin melhoraram o modelo em relação à versão só-qualidade. Mas o V não mostrou poder preditivo mensal, e a auditoria mostrou que essas diferenças estão dentro do ruído da contagem de ações. **Não há evidência de que a camada de preço agregue valor.**

**Próximo passo para confirmar ou derrubar a tese:** refazer o teste com o universo point-in-time completo, importando o COTAHIST da B3 (2013 em diante) pela função `IMPORT` do terminal. Assim entram as empresas que saíram da bolsa (o banco já tem as datas de registro e cancelamento em `pit_company` e `pit_listing`), e a comparação com a igual-ponderada histórica e com o Ibovespa fica sem viés de sobrevivência. Junto com isso, corrigir as contagens de ações com regras de consistência entre FRE, DFP e ITR. Paralelamente, registrar a partir de agora as avaliações dos critérios de julgamento (boa gestão, inovação, vetos), para avaliá-los fora da amostra nos próximos anos.

# Reprodutibilidade

- **Dados:** banco local do PersonalBB (`personalbb.sqlite`, copiado em 02/11/2026) e arquivos abertos da CVM (`dfp_cia_aberta_2013…2026.zip`, `cad_cia_aberta.csv`). Base de fundamentos derivada (`fund.csv`): SHA-256 `{{DATAHASH}}…`.
- **Código** (Python 3.13, pandas, numpy, matplotlib), em `research/qmod-backtest/`:

| Arquivo | SHA-256 (16 primeiros caracteres) |
|---|---|
{{HASHES}}

- **Execução:** `build_fund.py` → `run.py` → `sims.py` → `analysis.py` → `extra.py` → `charts.py` → `report.py`.
- **Validação dos fundamentos:** o lucro e o PL dos controladores extraídos batem com a tabela independente do terminal (`pit_fund`) em 99,8% dos 5.237 exercícios em comum.

*Este documento descreve uma metodologia pessoal experimental e um teste histórico. Não é recomendação de investimento. Resultados passados não garantem resultados futuros.*
