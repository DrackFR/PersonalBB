# Emendas rc6 na camada PIT e na etapa 0

Cópia de trabalho: `/home/claude/v3_rc6_pit/` (bases em `/home/claude/v3/base`, só leitura, por link simbólico). **Nenhuma simulação com dados reais foi rodada e nenhum retorno foi calculado.** Os sinais da etapa 0 foram regenerados na cópia (`etapa0/saida/sinais_uniao.pkl`, só sinais).

## 1. Valor de mercado (`pit.mc`, emenda rc6, 1)

Saída nova de `mc()`: `identificacao` (`proprio`, `residual`, `hipotese`, `nao_identificado`), `frac_hipotese`, `sens` (`mc_0.8`, `mc_1.25`, `mc_ultimo_proprio`, ou `None`). Mantidos `mc`, `incerto`, `partes`, `flags` e `n`. Cada parte traz `fonte` (`proprio`, `residual`, `hipotese`, `ultimo_proprio`, `ultimo_proprio_outra_classe`), o último preço próprio e, quando houver, o residual calculado (aceito ou rejeitado).

Decisões de implementação (o texto não fixa):

- **Preço próprio**: negócio, em qualquer CODBDI, nos 21 pregões até t, inclusive.
- **Residual**: usa a unit própria de maior volume que contém a classe, com a composição legível no FCA de t. A unit e a outra classe precisam ter negociado no mesmo pregão.
- **"Instrumento negociado da empresa", na hipótese**: entre a outra classe com preço próprio e a unit com composição legível, vale o de maior volume CODBDI 02 em 63 pregões. No empate, fica a classe.
- **5% exatos** contam como `hipotese`.
- **Não identificado**: o MC é calculado pelo último preço próprio. Uma classe que nunca negociou recebe o último preço da outra.
- **Unit negociada com composição ilegível e nenhuma classe com preço**: o caso é `nao_identificado`, marcado `unit_sem_composicao`. Hoje são 0 casos.

Consumidores: `etapa0/sinais.py` (`mcap`) trata `nao_identificado` como MC ausente, de modo que V e o check 7 ficam indefinidos. `qmodv3/sinais.py` já lê `identificacao`.

### Contagens: universo incluído, fins de mês de jun/2018 a out/2026

São 17.056 empresas-mês, com a base de eventos de 03/11 01:26.

| identificação | empresas-mês | empresas |
|---|---:|---:|
| proprio | 16.263 (151 com `hipotese_menor_5pct`) | 266 |
| residual | **0** | 0 |
| hipotese | 726 | 21 |
| nao_identificado | 67 | 44 |

Transições a partir da rc5:

| Fonte na rc5 | Empresas-mês | Situação na rc6 |
|---|---:|---|
| `outra_classe` | 677 | 560 `hipotese` e 117 `proprio` com menos de 5% |
| `defasado` | 207 | 128 `hipotese`, 67 `nao_identificado` e 12 `proprio` com menos de 5% |
| `implicito_unit` | 38 (só BR Partners) | 38 `hipotese` pela unit, com o mesmo MC |

O residual nunca se aplica no universo. Nos casos com unit, ou as duas classes estão sem preço (BR Partners), ou a empresa não está no universo (Iguatemi, jun/2022: residual 7,84 contra P_ON 2,31, rejeitado).

Os 67 casos `nao_identificado` caem, em geral, nos 1 ou 2 últimos meses antes de uma saída ou incorporação: CESP em abr–mai/2022, BRF em out–nov/2025, Banco Pan em fev–mar/2026, entre outros.

**Top 15 fora de "proprio"** (empresas-mês):

| Empresa | Contagem |
|---|---|
| ABC Brasil (20958) | 101 hipótese |
| Banco Pan (21199) | 84 hipótese e 2 não identificado |
| Azul (24112) | 77 |
| Schulz (14664) | 73 |
| Gol (19569) | 70 |
| BMG (24600) | 58 |
| Multiplan (20982) | 56 |
| Track & Field (25208) | 53 |
| Raízen (25917) | 48 |
| BR Partners (25860) | 38 |
| Guararapes (4669) | 14 |
| Pine (20567) | 13 |
| GPA (14826) | 12 |
| Coelce (14869) | 10 |
| Casas Bahia (6505) | 5 |

**Sensibilidade**, sobre os 726 casos sob hipótese, em |ΔMC|/MC:

| Variante | Mediana | p90 | Máximo | Observação |
|---|---:|---:|---:|---|
| Classe sem preço a 0,8× | 11,5% | 18,6% | 20% | Absoluto: mediana de R$ 555 mi, máximo de R$ 26,8 bi |
| Classe sem preço a 1,25× | 14,4% | 23,3% | 25% | |
| Último preço próprio | 74% | 227% | 642% | Existe em 128 casos |

**Casos:**

- **Schulz, 28/06/2024.** A SHUL3 não negocia desde 12/09/2022 (R$ 27,94) e tem 43% das ações. O MC passa de R$ 5,491 bi na rc5 para R$ 2,139 bi na rc6, pela hipótese com a SHUL4 a R$ 5,99. A sensibilidade pelo último preço próprio reproduz o valor da rc5.
- **BRBI11, todos os fins de mês de 2023.** Classificação `hipotese`, com 100% das ações pela unit (P/3). O MC é o mesmo da rc5, por exemplo R$ 1,516 bi em 30/06/2023.

## 2. N do FRE

- **Heurística do evento já contido no FRE** (`_fre_incluidos`). Quando o FRE do evento traz as quantidades antes e depois, a decisão vem da quantidade: o capital bruto contém o evento se estiver mais perto de algum "depois" do que de qualquer "antes" da cadeia de eventos aprovados na mesma data. É o caso de Mahle 2012 e Santander 2014. O evento não contido é aplicado na data-ex da B3 (`evento_fora_do_fre`).
  - Mudam de classificação 9 leituras de 7 empresas: Bradesco 906, Banestes 1155, Santanense 4081, Contax 19100, Providência 20974, Brava 25291 e 80209.
  - Só o Bradesco muda N: +10% de mai/2016 a abr/2017.
  - `PIT.fre_por_quantidade = False` restaura a regra da rc5.
- **N negativo.** Antes da correção havia 31 leituras do FRE, de 24 empresas, com classe negativa. Entre elas estão a Vale, em 25/04/2018 e 14/05/2019 (PN = −59,4 mi), e as empresas 11312 e 25275. Depois da correção são 0. A tesouraria que não cabe na classe vai para a outra classe, se ela a comporta (`tesouraria_reatribuida`); senão, é descartada (`tesouraria_descartada`). Na Vale: ON = 5.193.533.576 e PN = 12.

- **Escala ×1000 (EMAE, ETER, MERC).** A reconciliação era só relativa, e o erro tinha duas causas.
  - Uma 1ª leitura errada virava a base, e as certas eram "corrigidas" para concordar com ela. Na EMAE, o FRE de 2011 veio 1000× maior.
  - Uma nova base (duas leituras descartadas que concordam) era adotada na escala crua. Na Eternit e no Mercantil, composições em milhares entraram depois de um aumento de capital de 1,63× e 1,53×.
  - **Correção, parte 1: âncora absoluta.** Se o P/VPA implícito no pregão de chegada (preço × N / PL dos controladores, só com dados até a chegada) sai de 10^±2,5 e ÷1000 ou ×1000 o traz para dentro, a leitura é corrigida (`escala_ancora_x1000` ou `escala_ancora_div1000`). Vale para toda leitura aceita.
  - **Correção, parte 2: nova base.** Recebe ×1000 ou ÷1000 quando isso a aproxima da base aceita e a deixa a menos de 5× dela, desde que não haja evento sem razão entre as duas. Este último caso é o da Blue Tech.
  - **Efeito.** O MC muda em 576 empresas-mês, de 22 empresas, todos exatamente ×1000 (572) ou ÷1000 (4). Entre elas: Vulcabras, Positivo, Gafisa, Irani, Quero-Quero, Sendas e GPA. Nenhuma identificação muda. As três empresas citadas não estão no universo incluído nos fins de mês.
  - **Auditoria do P/VPA fora de 10^±2,5 no universo:** eram 529 empresas-mês de 22 empresas; agora são 6 de 3 (Telebras, 1 mês; Gafisa, jul–out/2026; Bradsaúde, jul–set/2021).

## 3. Etapa 0

- **Chaves de decomposição.** `--codigo-periodo-inteiro`, `--capex-zero`, `--bancos-v21`, `--sem-units` e `--literal`, em `rodar.py`, com `Adaptacoes` em `sinais.py` e `sem_units`/`adaptacoes` em `ParamsV21`.
  - (c) O código da v2.1 (`bt/src/backtest.py`, l. 159–214) foi encontrado. A v2.1 lia a receita dos bancos da conta 3.01 (intermediação). Como a base PIT não a extrai, a chave reproduz o caminho da v2.1 para receita ausente: check 3 só pelo lucro, indefinido sem comparação de lucro; check 10 indefinido; banco fora da liderança.
  - (a) Usa os pregões de jun/2018 a out/2026, chama `trava.checa_janela`, avisa e marca a saída.
- **Liberação e eventos.**
  - `--liberado-rc6` com a liberação conferida pelo registro.
  - `--momento` é repassado como `momento_pagamento`, se o carregador o aceita; senão, há aviso e a saída é marcada.
  - `--cenario-estimados` continua.
- **Motor.**
  - B1: o CDI de [pregão anterior, d) é aplicado antes de os pagamentos de d entrarem no caixa.
  - 10 tentativas no `fechamento_t`.
  - Proveniência do caixa estimado (`caixa_estimado()`, chaves de `qmodv3/sim.py`). O cenário de estimados continua pelo `status`.
- **Sinais regenerados.** Elegíveis por junho sem mudança: 73, 84, 85, 101, 100, 105, 111, 111 e 114. Dos 24.539 V da rc5, 79 ficam indefinidos (`nao_identificado`) e 7.602 mudam de valor, por MC, N e percentis.
- **Janela da classe negociada**: os 63 pregões até a revisão, inclusive (`pit._janela`). Universo e v2.1 usam a mesma janela.

## 4. Problemas abertos

- **Contax/Liq (19100), 2019.** O N carrega 226 mi de PN depois da conversão em ON. A hipótese avalia essas PN ao preço da ON, e o MC fica 87 vezes maior que na rc5. É um problema de N, não do MC.
- **Escala ainda suspeita** em 6 empresas-mês: Gafisa em 2026 e Bradsaúde em 2021.
- **Base de eventos reconstruída às 01:26.** Já não há pagamento anterior à data-ex, e o B2 fica testado com caso sintético. Os créditos bloqueados entram com valor 0. O cenário 50%/zero continua pelo `status`, não por `credito_estimado`.
