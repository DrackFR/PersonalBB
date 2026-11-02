# Plataformas e pontes para enviar ordens à B3 a partir de software próprio

Ângulo: plataformas de trading e pontes (DLL, terminal com API, OMS) que deixam um software de terceiros, no caso o PersonalBB, enviar ordens à B3 por meio de uma corretora brasileira. O escopo é só o mercado à vista: ações em lote padrão e fracionário (ex.: PETR4F), units (TAEE11, KLBN11) e FIIs.

Data da pesquisa: 2026-11-02. Foi só pesquisa: nenhuma conta foi criada, nada foi baixado ou executado e nenhuma ordem foi enviada.

**Legenda das fontes**
- **[O]**: fonte oficial lida diretamente.
- **[S]**: página oficial vista só como trecho de busca.
- **[T]**: terceiro (blog, fórum, notícia ou repositório da comunidade).
- **[N]**: não verificado.

**Limitação do ambiente.** O WebFetch e o curl estão bloqueados para nelogica.com.br, ajuda.nelogica.com.br, b3.com.br, metatrader5.com, mql5.com, xpi.com.br, clear.com.br e genialinvestimentos.com.br. Quase tudo dessas empresas está, portanto, como [S]. Só PyPI, GitHub (raw) e a API pública do GitHub abriram.

---

## 0. Resumo executivo

| Opção | Tipo | Ações / fracionário / units / FIIs | Linguagem / SO | Custo | Uso pelo PersonalBB |
|---|---|---|---|---|---|
| **Nelogica ProfitDLL** (produto "Data Solution", licença "DLL Feed") | DLL nativa (market data + roteamento) | Bolsa `B` = Bovespa. Fracionário e FII não aparecem no manual (o ticker é livre) [N] | Windows 32/64, `stdcall`. Exemplos oficiais em Python, C#, C++ e Delphi [T/S]. No Linux só via Wine (blog Nelogica, 2026-08) [T] | **Preço não encontrado**. Vendido pela NeloStore e pelo comercial, à parte dos planos Profit [S] | **Encaixa melhor tecnicamente**: o worker Python chama a DLL via `ctypes.WinDLL`. Tem market data incluso e envio, alteração e cancelamento de ordens. Falta confirmar preço, corretoras roteadas e termos de licença |
| **MetaTrader 5 + pacote Python `MetaTrader5`** | Terminal da corretora + API Python local (IPC) | Depende da corretora. Genial: MT5 Swing Trade com fracionário pelo sufixo "F" [S]. BTG: "ações à vista" [S]. XP, Clear e Rico: MT5 grátis, mas o swing trade de ações não está confirmado [S/T] | Só Windows: o PyPI tem apenas wheels `win_amd64` [O]. Licença MIT [O] | Grátis na XP [S], Clear [S], Rico [S] e Genial [S] | **Caminho mais barato**: `order_send()` envia ordens pelo terminal MT5 logado. Exige o terminal aberto com "Algo Trading" ligado [S]. A cobertura de swing, fracionário e FII varia por corretora |
| **Cedro Technologies** (Crystal Broker / Anywhere) | API corporativa: FIX 4.4, WebSocket, REST | Ações, derivativos e Tesouro (marketing) [S] | Independente de SO | Não encontrado. Foco B2B [S] | Pouco viável para pessoa física. Não há oferta de varejo nem lista de corretoras homologadas |
| **Tryd** (Trader / Pro) | Plataforma com scripts Groovy ("API de Processos") e Automatizador Excel (DDE) | Plataforma de ações e futuros. Fracionário e FII não verificados [N] | Windows (.NET 3.5 para DDE/RTD) [S] | Tryd Trader "a partir de" R$ 149,90/mês e Tryd Pro R$ 207,44/mês [S]. Automação "contratado à parte" [S] | Ponte indireta e frágil. O DDE e o Excel exigem o Tryd aberto. Não há API pública externa |
| **Flexscan** (InvestFlex/Órama) | Plataforma de opções e algoritmos | Não verificado | n/d | Não encontrado | Sem API pública encontrada |
| **SmarttBot** | Plataforma de robôs em nuvem | Foco em day trade. Robôs Bovespa operam lote de 100 ou 200 e **não fracionário** [S] | Web | R$ 249 a R$ 1.625/mês em uma tabela, valores conflitantes [S] | Não serve: sem API pública (GetApp diz "no API") [T] |
| **TradingView + Genial** | Integração de corretora dentro do TradingView | Genial conectada para B3 [S]. Fracionário e FII não verificados | Web e desktop do TradingView | Integração grátis para clientes Genial [S] | **Não serve** como ponte. A API do TradingView é para corretoras se integrarem [S], não para software de terceiros enviar ordens |

**Conclusão do ângulo.** Para um app desktop Windows com worker Python local, só duas pontes "de prateleira" se mostraram tecnicamente utilizáveis:

1. **ProfitDLL (Nelogica).** É uma API C de verdade, com market data B3 e roteamento pela corretora do usuário. Faltam o preço e a lista de corretoras.
2. **MetaTrader 5 com o pacote Python oficial.** É grátis, mas depende de um terminal MT5 por corretora e da conta MT5 da corretora aceitar swing trade, fracionário e FII.

As demais opções são OMS corporativos (Cedro), automação interna de plataformas (Tryd, SmarttBot, Profit/NTSL) ou integrações fechadas (TradingView).

---

## 1. Nelogica ProfitDLL

### O que é
- A ProfitDLL é a biblioteca da Nelogica que "faz a ligação entre a aplicação do usuário e nossos servidores de Info, Market Data e Roteamento" [S] ([ajuda Nelogica – DLL Real Time](https://ajuda.nelogica.com.br/hc/pt-br/articles/11166353435035)).
- Faz parte do produto **Data Solution**. A Nelogica se declara distribuidora licenciada de market data da B3 [S] ([blog Data Solution](https://blog.nelogica.com.br/data-solution/), [blog Data Solution x Cedro](https://blog.nelogica.com.br/data-solution-cedro/)).
- Tem dois modos de inicialização [S][T]:
  - `DLLInitializeLogin`: **roteamento + market data**.
  - `DLLInitializeMarketLogin`: **só market data**. Nesse modo, funções de ordem devolvem `NL_MARKET_ONLY`.
  - Fontes: [blog primeiros passos](https://blog.nelogica.com.br/primeiros-passos-profitdll/) e [manual 4.0.0.42 convertido](https://github.com/rlquilez/nelogica-profitdll).
- Versão documentada: **4.0.0.42**, manual datado de 2026-09-04 [T: conversão para Markdown do PDF oficial, publicada em repositório da comunidade] ([rlquilez/nelogica-profitdll](https://github.com/rlquilez/nelogica-profitdll)).

### Plano, acesso e preço
- **Acesso.** Depois da contratação, a licença aparece na área logada (Assinaturas → licença **"DLL Feed"** → Download). O ZIP traz a DLL 32/64 bits, programas de teste e o manual em PDF [S] ([Como obter acesso à ProfitDLL](https://ajuda.nelogica.com.br/hc/pt-br/articles/51583791325211)).
- Quem não é cliente e quer testar deve escrever para **corporativo@nelogica.com.br** [S].
- O README comunitário aponta a contratação do Data Solution na NeloStore ([store.nelogica.com.br/data-solution](https://store.nelogica.com.br/data-solution)) e um pacote público em `download-setup.nelogica.com.br/connector/latest/ProfitDLL.zip` [T]. Esse download **não foi testado** [N].
- **Relação com os planos Profit.** Nenhuma fonte diz que algum plano do Profit (Essential, Plus, Pro, Ultra) inclui a DLL. Ela é tratada como produto à parte (Data Solution / "DLL Feed") [S]. **Não encontrado**: plano que a inclua.
- Para referência, preços dos planos Profit vistos num trecho da NeloStore [S] ([nelogica.com.br/offers](https://www.nelogica.com.br/offers)). A página pode estar desatualizada:
  - Essential: R$ 75/mês.
  - Plus: R$ 140/mês.
  - Pro: R$ 235/mês.
  - Ultra: R$ 330/mês.
  - Outro nível: R$ 465/mês.
  - Corretoras costumam isentar a mensalidade mediante RLP e volume [S] ([Nova Futura](https://www.novafutura.com.br/profit)).
- **Preço da ProfitDLL / Data Solution: não encontrado.** A Nelogica orienta falar com o comercial para "proposta personalizada" [S] ([LP Data Solution](https://use.nelogica.com.br/pr-lead-lp-data-solution-aon)).

### Tecnologia
- **SO.** Windows, 32 ou 64 bits. A aplicação cliente tem de usar a mesma arquitetura da DLL. Convenção `stdcall` [T/S].
- **Linux.** A Nelogica publicou em 2026-08-25 um tutorial para rodar a DLL no Ubuntu com Python x64 de Windows dentro do Wine [T] (listado no README da comunidade; [blog](https://blog.nelogica.com.br/profitdll-linux/)).
- **Linguagens.** A Nelogica declara suporte a Python, C#, C++ e Delphi, com exemplos oficiais nas quatro [S] ([blog](https://blog.nelogica.com.br/primeiros-passos-profitdll/)). Em Python o carregamento é por `ctypes.WinDLL` [S].
- **Wrapper Python comunitário** `profitdll-wrapper` v0.4.1 (MIT, Python 3.10+, "not affiliated with Nelogica") [T, lido no PyPI]. Já tem:
  - ordens limitadas e a mercado e cancelamentos;
  - posição;
  - book e trades;
  - histórico tick a tick.
  - Fonte: [PyPI](https://pypi.org/project/profitdll-wrapper/), [GitHub](https://github.com/diogojrdev/profitdll-wrapper).
  - O wrapper cita uma limitação: **um único ciclo de vida da DLL por processo** (depois de `DLLFinalize` não reinicializa). Isso importa para o desenho do worker [T].
- **Market data incluso.** Cotações e trades em tempo real, livro de ofertas e de preços (profundidade) e histórico de trades de até 30 dias via `GetHistoryTrades` [T]. Bolsas por código de um caractere: `B` = Bovespa, `F` = BMF, entre outras [T].
- **Tipos de ordem** (`SendOrder` com `TConnectorSendOrder` v1) [T, manual]:
  - `OrderType`: `cotMarket = 1`, `cotLimit = 2`, `cotStopLimit = 4`.
  - Lado: compra ou venda.
  - Outras funções:
    - `SendChangeOrderV2` (alterar);
    - `SendCancelOrderV2`, `SendCancelOrdersV2`, `SendCancelAllOrdersV2`;
    - `SendZeroPositionV2` (zerar posição);
    - `GetPositionV2`, `GetOrderDetails`, `EnumerateAllOrders`.
  - Status da ordem seguem códigos tipo FIX: New, PartiallyFilled, Filled, Canceled, Rejected, Expired etc. [T].
  - O manual **não documenta validade** (dia, GTC, data) nem TIF [N].
  - `SetDayTrade` envia a tag DayTrade quando a corretora tem esse controle de risco [T].
- **Roteamento por qual corretora.** A ordem leva `BrokerID` e `AccountID` (`GetAccounts`, `GetAccountsByBroker`) e a **senha de roteamento**, que é definida na corretora e é diferente da senha Nelogica [S][T] ([Como rotear ordens](https://ajuda.nelogica.com.br/hc/pt-br/articles/13312468554651), [blog envio](https://blog.nelogica.com.br/como-enviar-ordens-profitdll/)).
  - A conta precisa estar "habilitada para trading na corretora", e o estado `ROTEAMENTO_BROKER_CONNECTED` deve aparecer antes de enviar [S].
  - **Não foi encontrada lista oficial de corretoras que aceitam roteamento via DLL.** Inferência [N]: devem ser as corretoras que roteiam o Profit (XP, Clear, Rico, Genial, BTG, Itaú, Ágora, Toro, Nova Futura e outras), mas isso não foi confirmado.
- **Fracionário, units e FII.** O manual não menciona "fracionário" nem FII. O ativo é identificado por ticker + bolsa, e `TAssetListInfo` traz `nLote`, `nMinOrderQtd` e `nMaxOrderQtd` [T]. É **plausível** que PETR4F, TAEE11 e FIIs funcionem com bolsa `B`, como no Profit, mas isso **não foi verificado** [N].
- **Simulador.** Existe conta de simulação (o id da corretora-simulador varia, ex.: 15). A DLL **não informa se a conta é simulada ou real**; só o nome da corretora indica [T] ([YouTrade/DLLNelogica](https://github.com/YouTrade/DLLNelogica)).

### Licença
- A DLL é proprietária e não pode ser redistribuída: os repositórios comunitários não a incluem [T].
- Códigos de erro do manual: `NL_NO_LICENSE`, `NL_LICENSE_NOT_ALLOWED` ("recurso não liberado na licença") e `NL_UNSIGNED_CONTRACT` ("contrato não assinado"). Isso indica licença por chave de ativação e contrato assinado [T].
- **Termos para uso pessoal e para distribuir software que usa a DLL: não encontrados.** Pontos a perguntar à Nelogica:
  - se cada usuário final precisa da própria licença "DLL Feed";
  - se o market data pode ser exibido no app;
  - se há regras da B3 para redistribuição.

---

## 2. MetaTrader 5 (MT5) para ações da B3

### Pacote Python oficial
- `MetaTrader5` no PyPI, autor MetaQuotes Ltd., **licença MIT**, versão 5.0.6231 publicada em 2026-09-27. Só há wheels `win_amd64` para CPython 3.6 a 3.14, ou seja, **só Windows** [O] ([PyPI](https://pypi.org/project/MetaTrader5/)).
- Documentação oficial: [mql5.com/en/docs/integration/python_metatrader5](https://www.mql5.com/en/docs/integration/python_metatrader5) [S].
- O pacote conversa com um **terminal MT5 instalado e logado**: inicia o terminal e sincroniza com o servidor da corretora [O, descrição do PyPI].
- `order_send(request)` envia um `MqlTradeRequest` (dict com `action`, `symbol`, `volume`, `type`, `price`, `type_time`, `type_filling` etc.) e devolve um `MqlTradeResult` [S] ([mql5 order_send](https://www.mql5.com/ko/docs/integration/python_metatrader5/mt5ordersend_py)).
  - Ações: `TRADE_ACTION_DEAL`, `PENDING`, `SLTP`, `MODIFY`, `REMOVE`, `CLOSE_BY` [T].
  - Tutorial brasileiro com ITUB4 usando `ORDER_FILLING_RETURN` [T] ([Asimov](https://hub.asimov.academy/blog/como-enviar-ordens-no-metatrader5/)).
- **Permissão de algotrading.** Se o algotrading está ligado no terminal, a negociação via Python fica habilitada por padrão. Há uma opção que bloqueia só o Python e gera o erro `10027 TRADE_RETCODE_CLIENT_DISABLES_AT` [S] ([MQL5 book](https://www.mql5.com/ja/book/advanced/python/python_install)).
  - A corretora também pode restringir robôs. Na Clear, um e-book antigo diz que "não é possível operar via robôs através do MetaTrader" [S], mas a página atual promove robôs no MT5 [S]. Há conflito.
- **Contas B3 no MT5** usam em geral contabilidade **netting**. Na Genial, o MT5 Swing Trade é "limitado ao sistema Netting" [S].

### Corretoras brasileiras: o que foi verificado (2026)

| Corretora | MT5 para B3? | Ações à vista / swing / fracionário / FII | Preço | Robôs / API | Fonte |
|---|---|---|---|---|---|
| **XP** | Sim. Servidor real "XPMT5-PRD" [S]. Lançou o MT5 em 2014 [S] | Ações citadas no lançamento [S]. **Swing trade não confirmado**: usuários dizem que o comparativo da XP não marca swing para o MT5, e que o MT5 é "unicast" [T]. Fracionário e FII não verificados | "GRÁTIS", plataforma Windows [S] | Robôs aceitos no MT5 (fóruns) [T] | [comparativo XP](https://web.xpi.com.br/xp/documentos/comparativo-de-plataformas/), [mt5.xpi.com.br](https://mt5.xpi.com.br/terminal), [guia XP](https://downloads.xpi.com.br/tutorial/mt5/guia-mt5.pdf), [fórum MQL5](https://www.mql5.com/pt/forum/328967/page3) |
| **Clear** (grupo XP) | Sim [S] | E-book e manual do Pit (antigos): "MetaTrader é somente para operações Day Trade" [S]. A página atual cita swing [S]. **Conflito.** Fracionário tem a mesma corretagem do lote padrão (regra geral) [S] | Grátis em conta real. Conta demo R$ 9,90/mês [S] | E-book antigo proíbe robôs. A página atual promove robôs [S] | [Clear MT5](https://corretora.clear.com.br/plataformas/metatrader/), [plataformas](https://corretora.clear.com.br/plataformas/), [e-book](https://www.clear.com.br/site/pubfiles/ebook/eBook-Instalacao-MetaTrader5.pdf) |
| **Rico** (grupo XP) | Sim. Lançou em 2015 para ações, futuros e opções [S] | Swing, fracionário e FII no MT5 não verificados. A corretagem do fracionário em swing na Rico é R$ 0,00 (regra geral) [S] | "Completamente gratuito para clientes Rico" [S] (página antiga) | n/d | [Rico MetaTrader](https://www.rico.com.vc/plataformas/metatrader/), [custos](https://www.rico.com.vc/custos/), [MetaQuotes 2015](https://www.metatrader5.com/en/news/596) |
| **Genial** | Sim, MT5 day trade e **"MetaTrader Swing Trade"** separado (só conta real, sem demo, netting) [S] | **Fracionário com sufixo "F"** [S]. FII não citado explicitamente no MT5. A tabela de custos traz FII corretagem zero com RLP [S] | Custo zero de plataforma [S]. Corretagem zero com RLP [S] | Robôs MQL5 permitidos, inclusive no Swing (netting) [S] | [Genial MT5](https://www.genialinvestimentos.com.br/trader/plataformas/meta-trader/), [custo MT5](https://suporte.genialinvestimentos.com.br/hc/pt-br/articles/360055399732), [robôs MT5 Swing](https://suporte.genialinvestimentos.com.br/hc/pt-br/articles/8180979249940), [swing no MT5](https://suporte.genialinvestimentos.com.br/hc/pt-br/articles/360055813771) |
| **BTG Pactual** | Sim. "Mini contratos, índices e ações à vista", Windows/iOS/Android, robôs [S] | Swing, fracionário e FII não verificados | n/d | Listado entre as plataformas de algoritmos (com SmarttBot e PnT Avançado) [S] | [BTG plataformas](https://investimentos.btgpactual.com/renda-variavel/plataformas) |
| **Modal** | Adotou MT5 em 2017 (ModalMais) [S] | Situação atual **não verificada** (Modal foi incorporada pela XP) [N] | n/d | n/d | [MetaQuotes 2017](https://www.metatrader5.com/en/news/1447) |
| **Mirae** | **Não encontrado** | — | — | — | — |
| **Órama** | **Não encontrado** (MT5) | — | — | — | — |
| Nova Futura, Terra, Ativa, Toro, Inter, Ágora | **Não encontrado** (MT5) | — | — | — | — |
| Rio Negro Investimentos | Tem FAQ de MT5 [S], sem detalhes | n/d | n/d | n/d | [FAQ](https://rionegroinvestimentos.com.br/faq/faq-meta-trader-5/) |

Ressalva: o servidor MT5 da corretora precisa ter o ativo B3 desejado. Algumas corretoras oferecem MT5 só para forex/CFD [T] ([TraderBot](https://blog.traderbot.com.br/corretoras-com-metatrader-5-na-b3/)).

---

## 3. Cedro Technologies (Crystal Broker / Anywhere / Crystal Data Feed)
- O **Crystal Broker** é um OMS de roteamento para vários mercados (ações, derivativos, renda fixa, Tesouro Direto), com risco pré e pós-negociação e integração Sinacor [S] ([Cedro – Tesouro via Crystal Broker](https://cedrotech.com/?p=2263)).
- A plataforma **Anywhere** expõe APIs de envio de ordens via **FIX 4.4** e **WebSocket**, além de REST/WebSocket para dados [S] ([New B3 APIs](https://novo.cedrotech.com/blog/new-b3-apis-quotation-and-trading/), [14 APIs](https://cedrotech.com/?p=3861)).
- Usa "diversas corretoras homologadas e certificadas com a Cedro", mas **nenhuma lista foi encontrada** [S].
- Market data: Crystal Data Feed (protocolo CMP) e Web Feeder (REST/WebSocket). A Cedro se diz vendor e carrier autorizado pela B3 [S]. Também tem um plugin de dados para NinjaTrader, que é só de market data [S] ([NinjaTrader B3](https://www.cedrotech.com/?p=3869)).
- **Preço e plano para pessoa física: não encontrado.** O público é B2B (plataformas, corretoras). Contato: comercial@cedrotech.com [S].
- As fontes são posts de 2016 a 2023 do blog da Cedro. O estado atual não foi verificado [N].
- **Para o PersonalBB:** improvável como canal de varejo. Só faria sentido se a corretora do usuário tiver a Cedro homologada e liberar acesso FIX/WebSocket a pessoa física, o que não foi encontrado.

## 4. Tryd
- Plataforma Windows de roteamento (SolutionTech e CellBroker) [S] ([manual Tryd Pro, CM Capital](https://ajuda.cmcapital.com.br/hc/pt-br/article_attachments/360075434434)).
- **Preços:** Tryd Trader "a partir de" **R$ 149,90/mês** e Tryd Pro **R$ 207,44/mês** (anual com 20% de desconto). Trial do Pro de 15 dias [S] ([tryd.com.br/planos](https://www.tryd.com.br/planos)).
- **Automação:**
  1. **Automatizador** via Excel. A planilha recebe cotações por DDE/RTD e **envia ordens ao Tryd por DDE** [S] ([manual Automatizador](https://cdn.tryd.com.br/manual/HTML/automatizador_do_tryd.htm)). Nos planos aparece como "contratado à parte" [S].
  2. **Scripts em Groovy** ("API de Processos") com `onQuoteEvent`, `onOrderChangeEvent`, `sendBuyOrder` e `sendSellOrder` [S] ([scripts](https://cdn.tryd.com.br/manual/HTML/scripts.htm)).
  3. **API para parceiros homologados** pela SolutionTech, voltada a corretoras [S] ([OMS](https://www.tryd.com.br/oms.html)).
- A negociação automatizada só funciona em corretoras homologadas com a solução de automação [S] ([EULA Automatizador](https://www.tryd.com.br/manual/HTML/eula_automatizador_ordens.htm)).
- Um trecho das páginas do Tryd cita a Nelogica, sugerindo que o Tryd hoje pertence ao grupo Nelogica. Não foi confirmado [N].
- Corretoras parceiras do Tryd (página de ajuda, possivelmente antiga) [S] ([lista](https://ajuda.tryd.com.br/hc/pt-br/articles/10121282324891)): Ágora, Andbank, Ativa, Banco Fator, Inter, BTG, Clear, CM Capital, Futura, Genial, Mirae, Modal, Necton, Nova Futura, PagBank, Prece, Rico, Safra, Terra, Warren e XP.
- Fracionário e FII: não verificado [N].
- **Para o PersonalBB:** dá para usar como ponte por DDE, mas é frágil. Exige o Tryd aberto, o módulo pago e o DDE é tecnologia legada. Não há API externa documentada.

## 5. Flexscan
- Plataforma da InvestFlex, adquirida pela Órama. É focada em opções e trading quantitativo, com execução de algoritmos em baixa latência no datacenter da B3 [T] ([Brazil Journal](https://braziljournal.com/orama-compra-investflex/)).
- Oferecida também pela Genial com "corretagem zero" [S] ([Genial Flexscan](https://www.genialinvestimentos.com.br/trader/plataformas/flex-scan/)).
- **API pública de envio de ordens: não encontrada.** Preço: não encontrado.

## 6. SmarttBot / SmartTrader
- Plataforma web de robôs integrada a XP, Clear, Rico, Inter, BTG, Genial, Guide, Órama, Mirae, Modal, Necton, Nova Futura, Ativa e outras. A lista varia entre páginas [S] ([planos](https://smarttbot.com/planos/)).
- Planos: R$ 249, R$ 499 e R$ 1.625/mês numa página, e R$ 109 a R$ 1.249 em outra. **Valores conflitantes** e possivelmente desatualizados [S].
- Foco em **day trade**. Robôs Bovespa: "não operam swing trade" e "não aceitam lote fracionado; operam 100 ou 200 ações" [S] ([Robôs Bovespa](https://ajuda.smarttbot.com/hc/pt-br/articles/8662464577431)).
- **API pública: não.** A GetApp registra "no API" [T] ([GetApp](https://www.getapp.com/finance-accounting-software/a/smarttbot)).
- **Para o PersonalBB:** não serve como ponte.

## 7. TradingView: integração com corretora no Brasil
- **Genial Investimentos** está conectada ao painel de negociação do TradingView, segundo blog oficial e suporte do TradingView [S] ([blog TV](https://www.tradingview.com/blog/en/trading-with-genial-investimentos-on-tradingview-52753), [suporte TV](https://in.tradingview.com/support/solutions/43000771094), [Genial TV](https://www.genialinvestimentos.com.br/trader/plataformas/tradingview/)).
  - A integração é grátis para clientes Genial e as taxas normais se aplicam [S].
  - Exige alocar margem no Trader Cockpit e usar assinatura eletrônica de 6 dígitos por ordem [S] ([como contratar](https://suporte.genialinvestimentos.com.br/hc/pt-br/articles/42344307663124)).
  - A Genial diz ser "a única corretora brasileira conectada a TradingView" [S] ([LP](https://lp.genialinvestimentos.com.br/trading-view-genial/)).
- **Órama** aparece em posts antigos do TradingView "roteando ordens para a B3" [T]. A situação atual não foi verificada [N].
- Fracionário e FII via TradingView/Genial: **não verificado**.
- A **API REST de corretoras do TradingView** é para a *corretora* plugar o backend dela no TradingView [S] ([broker-api-docs](https://www.tradingview.com/broker-api-docs/)). **Não existe caminho oficial** para um software de terceiros (PersonalBB) enviar ordens "via TradingView". Webhooks de alerta só saem do TradingView para um servidor próprio, que ainda precisaria de outra API de ordens [T].

## 8. Outros OMS/EMS e pontes encontrados
- **Profit: módulo "Automação de Estratégias" (NTSL).** Os robôs rodam *dentro* do Profit e não há API externa [S] ([manual Toro](https://cdn.toroinvestimentos.com.br/corretora/documents/manual-de-uso-e-funcionalidades-automacao-estrategias-nelogica.pdf), [como contratar](https://ajuda.nelogica.com.br/hc/pt-br/articles/8864900151451)). Preço não encontrado.
- **Nelogica OMS / BlackArrow.** A B3 lista "Nelogica OMS 1.0.0.0" como solução certificada de entrada de ordens (DMA e Repassador) [S] ([B3 – soluções certificadas](https://www.b3.com.br/en_us/solutions/platforms/puma-trading-system/for-members-and-traders/certified-solutions/order-entry/)). É produto institucional, sem API pública de varejo encontrada.
- **TraderEvolution** (oferecida pela Genial). O fornecedor tem uma "Client API" REST + WebSocket com Client ID/Secret e sandbox [S] ([TE Client API](https://guide.traderevolution.com/traderevolution-api/traderevolution-apis/client-api)). **Não foi encontrado** se a Genial libera essa API a clientes pessoa física para a B3 [N]. Vale perguntar.
- **Rocket Trader** (Genial): não foi encontrada API [S].
- **BTG "PnT Avançado"**: citado como plataforma de algoritmos [S]. Não há documentação de API.
- **NinjaTrader + Cedro**: plugin só de market data. Houve parceria antiga (2014) com a Clear para futuros [S/T].
- **Cliente FIXP open source para a B3** ([vitor-tadashi/hermes](https://github.com/vitor-tadashi/hermes)) [T]: é acesso direto ao gateway da B3, que exige ser participante ou ter DMA patrocinado. Fora do alcance de pessoa física.

---

## 9. Implicações para o PersonalBB (Tauri no Windows + worker Python local)
1. **ProfitDLL** e **MetaTrader5** são ambos **só Windows**, o que bate com o app. Ambos rodam no mesmo processo Python do worker (`ctypes.WinDLL` ou `import MetaTrader5`) [O/T].
2. **ProfitDLL:**
   - Uma licença dá market data B3 e roteamento para a conta do usuário na corretora.
   - As ordens são limitada, a mercado e stop-limit, com alterar, cancelar e zerar.
   - Pontos de desenho:
     - um ciclo de vida por processo (isolar a DLL num subprocesso);
     - callbacks numa thread própria (só enfileirar);
     - senha de roteamento separada.
   - Bloqueadores comerciais: preço, corretoras roteadas e termos de licença e redistribuição, todos **não encontrados**.
3. **MT5:**
   - Custo zero, mas exige o terminal MT5 da corretora aberto e logado.
   - Um terminal por conta. O guia da XP diz que o terminal opera uma conta por vez [S].
   - A cobertura de **swing trade, fracionário e FII** varia. A Genial (MT5 Swing Trade, sufixo "F") é a única com evidência oficial de fracionário. Na XP, Clear e Rico o swing trade de ações no MT5 é incerto ou conflitante.
4. Cedro, Tryd, SmarttBot, Flexscan e TradingView **não oferecem** uma API de ordens de varejo utilizável por software de terceiros, pelo que foi encontrado.

## 10. Perguntas em aberto
- Preço da ProfitDLL / Data Solution ("DLL Feed") para pessoa física, e se algum plano Profit a inclui.
- Lista de corretoras que aceitam roteamento via ProfitDLL, e se aceitam mercado fracionário, units e FIIs.
- Termos de licença da ProfitDLL: uso pessoal, licença por usuário final e se o software pode ser distribuído (o usuário trazendo a própria chave), além das regras da B3 para exibir market data.
- Por corretora (XP, Clear, Rico, BTG): o MT5 aceita swing trade/posição em ações, fracionário ("F"), units e FIIs? Robôs e Python são permitidos na conta real?
- A Genial libera a Client API da TraderEvolution para B3 a pessoa física?
- O Tryd pertence hoje à Nelogica? O Automatizador funciona em quais corretoras e com fracionário?
- Órama ainda roteia ordens pelo TradingView?
