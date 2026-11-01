# Plano: Bloomberg modernizado + camada quant (referência NoFiting)

Decidido com o usuário em 2026-10-31. Referências visuais: prints da NoFiting enviados na conversa (salvos em
`references/nofiting-2026-10-31/` quando disponíveis) e os prints Bloomberg em `references/ui-2026-10-29/`.
Copiamos layout e usabilidade, nunca nome, logo ou textos da NoFiting.

## Princípio
Manter a alma Bloomberg (comandos de teclado, densidade, laranja como cor de ação, Launchpad em grade, nomes de
função) e trazer da NoFiting a usabilidade e o acabamento moderno.

## Etapa 1 — Casca moderna
- Topo único e fino: seletor de workspace (as views atuais) com "+", busca central Ctrl+K que também aceita
  comandos (`PETR4 CHART`), status B3/NYSE, HIST, Menu de Funções, idioma, tema, usuário. Substitui a barra laranja
  larga + abas.
- Busca rica: ativos com descrição legível, funções, aba "Perguntar ao ASK".
- Cabeçalho de painel limpo: ticker, selo AO VIVO / ATRASO / FECHADO, intervalo, ícones discretos (config, link de
  grupo, ajuda, destacar, maximizar, fechar); o resto vai para Options.
- Visual: preto neutro + cinzas, sans-serif em rótulos e menus, monoespaçada só em números, bordas 1 px sutis,
  cantos levemente arredondados, verde/vermelho só nos dados, laranja como destaque.
- Painel flutuante opcional sobre a grade (a grade continua padrão).
- Workspace vazio com instrução e atalho; "Menu de Funções" como galeria de funções com miniaturas
  (o print do anel de widgets).
- Revisão visual de todas as funções após a troca.

## Etapa 1b — Tema "Moderno" com acabamento NoFiting em tons azulados (pedido em 2026-10-31)
Mudar o próprio tema "modern" (não criar outro). Base: preto com tons azulados e bordas azuladas (não cinza neutro).
- Superfícies: fundo quase preto azulado; painéis um tom acima; cabeçalhos sem cor de fundo forte; bordas 1 px
  azuladas e finas; cantos levemente arredondados.
- Texto: claro levemente frio; rótulos cinza-azulados; secundário mais apagado.
- Destaque azul (seleção, foco, chips ativos, item da busca) no lugar do laranja; verde/vermelho limpos só nos dados.
- Selos de status em pílula no cabeçalho do painel: AO VIVO verde, ATRASO âmbar, FECHADO cinza.
- Tipografia: Inter (embutida, OFL) em menus, rótulos e títulos; números grandes em Inter com algarismos tabulares;
  JetBrains Mono (embutida, OFL) só em tabelas densas; rótulos de seção em CAIXA ALTA 10–11 px com espaçamento.
- Busca: seções ATIVOS / FERRAMENTAS com selos (ATIVO, B3) por linha e aba "Perguntar ao ASK" (conferir a Etapa 1).
- Gráfico: etiquetas de preço empilhadas no eixo (horário + preço em caixas coloridas).
- ASK estilo chat da NoFiting: abas Histórico / Nova, copiar e regenerar por resposta, anexo, modo de resposta
  (seletor tipo "Chat Normal"); voz e imagem só se houver suporte real do modelo/chave — senão deixar de fora.
- Tema claro equivalente (o botão de lua alterna Moderno escuro ↔ Moderno claro).
Referências: prints 14–20 em `references/nofiting-2026-10-31/`. Os temas Terminal, Marinho e Escuro ficam como estão.

## Etapa 2 — Gráficos (estilo ProfitChart / MetaTrader, dentro do possível)
- Barra lateral de desenho; períodos, intervalo e indicadores numa linha só; etiquetas de preço no eixo.
- Biblioteca de indicadores: médias, Bollinger, RSI, MACD, ATR, VWAP, estocástico, Ichimoku, OBV, ADX.
- Perfil de volume (VAP); múltiplos timeframes; modo replay (barras históricas tocadas em sequência).
- Alertas desenhados no gráfico (linha de preço → SALT).
- Paper trading: ordens simuladas sobre o dado (atrasado) com P&L — sem corretora.

## Etapa 3 — Fase 1 quant (já no visual novo)
- GARCH: vol condicional, média de longo prazo, meia-vida, previsão 1–30 d, vol condicional × realizada.
- VOLS (Vol State): número grande + rótulo Calmo/Transição/Estresse, dispersão de fase, matriz de transição,
  timeline colorida com replay.
- Bandas de volatilidade adaptativas (GARCH) como camada do CHART.
- REGM: regimes HMM (alta/lateral/baixa/crash), faixas no gráfico, duração, transições.
- ASK executando ações (abre painéis de verdade) e respondendo "o que a plataforma tem de bom".
- Histograma de distribuição ao lado do GARCH (onde a vol de hoje cai na história) e densidade de vol ao longo
  do tempo (ridgeline roxo da galeria).
- Regime da curva DI no CURVE BR: abas Regime / Risco / PU / Modelo — inclinação, achatamento, paralelo,
  barriga; DV01 e risco por vértice.
- Widget compacto de cotações multiativos (FX, ETFs, commodities) como a "Tabela de Cotações".

Referências por print (`references/nofiting-2026-10-31/`): 14 = workspace (Vol State, GARCH 36,56% Calmo, matriz,
timeline, curva DI + ANALYTICS); 19 = widgets (GARCH GLDI11 + histograma, Ciclos, livro, cotações, correlação 3×3,
alerta de queda, mapa HMM, DOM); 21 = Ciclos Globais (quadrante, filtros All / 1 país / país); 22 = galeria de
widgets em anel (desfocada); 17–18, 20 = chat IA; 15–16 = workspace vazio e busca.

## Etapa 4 — Fase 2 (portfólio, macro, risco)
| Área (lista da NoFiting) | Já existe | Novo / ampliação |
|---|---|---|
| Ciclos globais | WEI, GMM | CYCL: quadrante Recuperação/Expansão/Desaceleração/Recessão por país (OCDE CLI via FRED, IBC-Br/BCB), caminho do país |
| Macro global | WEI, GMM, GLCO, MACRO | — |
| Treasuries / Bonds | YIELDS, CURVE, BOND, TD | spreads 2s10s/3m10y, juros reais (TIPS) |
| Crédito | DEB, BOND | CRED: spreads HY/IG (FRED OAS), spread de debêntures × DI |
| Copom / Curva DI | WIRP, FOCUS, CENB, CURVE BR, FUT | — |
| Inflação | ECST, ECON, FOCUS | INFL: IPCA por grupos, núcleos, difusão (SGS), breakeven Tesouro IPCA+ × prefixado, CPI EUA |
| Dólar | CROSS, FX | USD: DXY, PTAX, cupom cambial (DDI), fluxo cambial (BCB) |
| Liquidez | — | LIQ: volume financeiro B3, ADTV, dias para liquidar a carteira; liquidez global (balanço do Fed, M2) |
| Fluxo | — | FLOW: participação de investidores na B3 (estrangeiro) se houver fonte pública; fluxo cambial BCB |
| Volatilidade | HIVG | VCON (cones de vol), RMAP (mapa de regimes de vários ativos) |
| Risco / Exposição | RISK, ATTR | VaR condicional GARCH; EXPO: exposição por setor, moeda, fator e regime |
| Cenários | — | SCEN: choques em IBOV, dólar, juros, Brent → P&L da carteira via betas de fatores |
| Força relativa / correlação | CORR, BETA | RRG (rotação), CORM (matriz de correlação) |
| Alertas | ALRT, SALT | ANOM: movimentos anormais (desvios, volume relativo, gaps, saltos de vol) |
| Queda | — | DRAW: probabilidade de estresse (vol, regime, curva, spreads, momentum) com histórico do sinal |

## Etapa 5 — Fase 3 (gestão, pesquisa, extras)
| Área | Já existe | Novo / ampliação |
|---|---|---|
| Carteira / Posições / Gestão | PORT, LEDGER, PERF, PORTOPT | VTGT (vol-targeting / tamanho de posição) |
| Teses | NB | TESE: tese estruturada (preço-alvo, catalisadores, gatilho de invalidação) ligada a alertas |
| Decisões | — | DECI: diário de decisões (motivo, plano, revisão do resultado) ligado a TESE e LEDGER |
| Hipóteses | EVTS, BTST, FACT | HYPO: teste de hipótese em linguagem natural (ASK traduz para condição → teste estatístico) |
| Backtest | BTST (carteira), OBT (opções) | regras por ativo (médias, regime, vol-target, momentum), dentro × fora da amostra, Monte Carlo |
| Opções | OPT, HIVG, OBT | superfície de vol implícita (smile por vencimento, 3D) |
| Pesquisa / Research | DES, FIN, COMP, DCF, EST, ERN | — |
| Dados | SERIES, FLDS, XL, QL, APIDOC | documentar os endpoints novos |
| Notícias | NEWS | — |
| Outros | — | PAIR (pares/cointegração), FCTR (fatores Brasil), sazonalidade com significância (SEAS) |

## Fora do escopo (dado pago / corretora)
Livro de ofertas, escada de preços e times & trades em tempo real (feed L2 da B3); ordens reais e posição da
corretora no gráfico; intradiário longo. A interface pode ficar pronta para um provedor futuro; não simular dado.

## Regras de trabalho
Seguir as referências à risca; testar no 1424 + worker 18104 (nunca no 1420/18100 do usuário); sem commits;
instalador com `scripts\package.ps1 -Slot 2` ao fim de cada etapa; relatório do que foi feito, do que ficou de fora
e do que não foi verificado.
