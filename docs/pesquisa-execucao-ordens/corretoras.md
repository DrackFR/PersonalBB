# Envio de ordens na B3 (à vista) a partir do PersonalBB: APIs diretas de corretoras

Pesquisa feita em 2026-11-02, **somente pesquisa**: nenhuma conta foi aberta, nenhum software foi baixado e nenhuma ordem foi enviada.
Escopo: ações (lote padrão e fracionário, p.ex. PETR4F), units (TAEE11, KLBN11) e FIIs, para residentes no Brasil, por corretoras brasileiras ou autorizadas a operar no Brasil.

Legenda das fontes:
- **[O]** fonte oficial lida diretamente.
- **[S]** página oficial vista só como trecho de busca.
- **[T]** terceiro (blog, fórum, imprensa, agregador).
- **[N]** não verificado nesta sessão.

Limitação do ambiente: WebFetch e curl foram bloqueados para b3.com.br, cedrotech.com, interactivebrokers.*, web.xpi.com.br e a maioria dos sites de corretoras. Por isso quase tudo abaixo é [S] ou [T]. Só PyPI abriu: os dados da BTG Solutions e do pacote MetaTrader5 são [O]. A busca no GitHub (`gh search`) funcionou, mas a leitura de repositórios fora desta sessão não.

---

## 1. Conclusão em uma frase

**Nenhuma corretora brasileira de varejo pesquisada publica uma API oficial e self-service (REST, WebSocket ou FIX) para pessoa física enviar ordens de ações, units ou FIIs na B3.** Essa conclusão é [S]/[N]: há ausência de evidência em todas as buscas, mas nenhuma fonte oficial nega explicitamente.

O envio programático por PF existe hoje por quatro caminhos, nenhum deles uma "API da corretora":

1. **Plataformas de terceiros homologadas pela corretora:**
   - MetaTrader 5, com o pacote Python oficial da MetaQuotes (só Windows).
   - Nelogica ProfitDLL (só Windows, paga).
   - Cedro API Trading (REST/WebSocket/FIX via corretora parceira).
   - TraderEvolution Client API, se a corretora habilitar.
2. **DMA/co-location ou FIX próprio:** na prática para institucionais ou PF de altíssimo volume (programa HFT).
3. **Produto B2B da BTG Pactual Solutions:** cliente Python de "Trade Services" que cria e cancela ordens em PETR4 etc. Não há portal público e não há evidência de oferta para PF.
4. **Interactive Brokers:** passou a negociar B3, mas **exclui residentes no Brasil** [S].

---

## 2. Tabela por corretora / banco

| Instituição | API oficial p/ PF enviar ordens? | Canais automatizados encontrados | Condições / custos | Fontes |
|---|---|---|---|---|
| **XP Investimentos** | **Não encontrada.** Existe um "XP Inc. Developer Portal" (indicado ao DevPortal Awards 2022, "integração com três marcas") [T], mas o conteúdo não foi verificado: domínio bloqueado, e a busca não trouxe nenhuma página de API de ordens. | MetaTrader 5 (página de atendimento XP; servidor `mt5.xpi.com.br`) [S]; Profit, Trader Evolution WEB, app [S]. O ajuda de MT5 cobre boleta de "Ações, ETFs, ADRs" [S]. Os pacotes de terceiros mt5se/mt5b3 dizem funcionar com XP [T]. Artigo patrocinado da XP: varejo usa sobretudo DMA1 e DMA2 [T]. Mesa institucional usava FIX (2010) [T]. | MT5 marcado "GRÁTIS", Windows, no "Comparativo de Plataformas" [S]. A coluna "automatizadas" estava ilegível no trecho; robôs em ações não confirmados. | atendimento.xpi.com.br/categoria/plataformas/metatrader-5 ; web.xpi.com.br/xp/documentos/comparativo-de-plataformas/ ; devportalawards.org/nominees/2022/xp-inc-developer-portal ; infomoney.com.br/?p=719456 ; pypi.org/project/mt5se |
| **Rico** (grupo XP) | Não encontrada. | MT5 na página de plataformas [S]. Fórum MQL5: MT5 da Rico para ações, futuros e opções [T]. | Corretagem do fracionário igual à do lote [S]. | rico.com.vc/plataformas/ ; rico.com.vc/custos/ ; mql5.com/pt/forum/stock-exchange |
| **Clear** (grupo XP) | Não encontrada. Projeto do GitHub afirma "XP e Clear não têm API de ordens para PF" [T]. | MT5: a página atual diz que dá para "automatizar estratégias com robôs" [S], mas o e-book antigo diz "somente Day Trade" e "não é possível operar via robôs através do MetaTrader" [S]. **Contraditório.** | Tarifa "Robôs e Estratégias Automatizadas Ontick" R$ 1,50/contrato, em minicontratos [S]. | corretora.clear.com.br/plataformas/metatrader/ ; clear.com.br/site/pubfiles/ebook/eBook-Instalacao-MetaTrader5.pdf ; corretora.clear.com.br/custos/ |
| **BTG Pactual** (varejo, BTG Trader; Necton e Órama incorporadas [N]) | **Varejo: não encontrada.** **B2B:** a BTG Pactual Solutions publica `btgsolutions-tradeservices-python-client` (v0.1.13, 27/11/2024) [O]. Ver detalhe abaixo. | Página "Home Broker e mais de 30 plataformas" [S]: MT5 (ações à vista, robôs), SmarttBot, PnT Avançado, **Data Solution – DLL** (Nelogica; Python/C++/C#/Delphi; "automação e execução de ordens") e Gamma Quant (robôs integrados à corretora; long & short em ações). **BTG Trader Desk** (lançado em 26/01/2026, grátis para PF) promete "módulo de algoritmos" em atualização futura [T]. | Corretagem zero em ações à vista [T]. Preço das plataformas e da DLL não encontrado. | investimentos.btgpactual.com/renda-variavel/plataformas ; pypi.org/project/btgsolutions-tradeservices-python-client ; moneytimes.com.br/btg-pactual-lanca-btg-trader-desk-plataforma-para-traders-iniciantes-lils/ |
| **Itaú** (íon / Itaú Corretora) | Não encontrada. O devportal do Itaú não apareceu com APIs de investimento. | RPA 2026, item 5.1: ordens "verbalmente; por sistemas eletrônicos de conexões automatizadas; ou por escrito" [S]. Item 5.2.2: DMA mediante condições específicas (texto cortado) [S]. Item 5.2.4: **co-location no espaço da Itaú Corretora** para clientes de baixa latência e alto volume de mensagens, sujeito a capacidade [S] (versão em inglês). A Nelogica lista Itaú Corretora entre as corretoras do Profit [S]. | Corretagem zero em ações, BDRs, ETFs e opções (RI Itaú) [S]. Custos de DMA e co-location não encontrados. | itau.com.br/media/dam/m/7b55d4192377eaf6/original/Regras-e-Parametros_2026.pdf ; itau.com.br/media/dam/m/73d160f0b6a49609/original/RPA-English-2026.pdf |
| **Bradesco / Ágora** | Não encontrado. | Não encontrado. | — | (buscas sem resultado oficial) |
| **Banco Inter** (Inter Invest) | Não encontrada. O portal de desenvolvedores do Inter cobre APIs bancárias; a biblioteca não oficial `bancointer` só tem extrato e saldo [T]. | Home broker e app [T]. | — | bancointer.readthedocs.io ; openbankingtracker.com/provider/bancointer-br/apis |
| **Nu Invest** (ex-Easynvest) | Não encontrada. | RPA de 05/01/2026: ordens por sistemas de negociação ou por chat/e-mail; ordens eletrônicas valem como escritas [S]. DMA não apareceu nos trechos. | — | cdn.nubank.com.br/investments/regulamentacao/rpa/regras-parametros-atuacao-5-janeiro-2026.pdf |
| **Genial Investimentos** | Não encontrada. A integração "por API" anunciada é com o Gorila, para consolidação de carteira, não para ordens [T]. | Profit (Ultra com automação), MT5 com EAs em MQL5 e **seção "MetaTrader 5 – Swing Trader"**, Tryd, TraderEvolution, **integração TradingView**, Rocket Trader, SmarttBot [S]. A TraderEvolution tem uma "Client API" REST/WebSocket, mas é a corretora que precisa implantá-la; não há confirmação de que a Genial a exponha [S]. | Plataformas "custo zero" condicionadas a volume mínimo de ordens [S]. | suporte.genialinvestimentos.com.br (artigos MT5 / MT5 Swing Trader / Profit) ; genialinvestimentos.com.br/trader/plataformas/ ; guide.traderevolution.com/traderevolution-api/traderevolution-apis/client-api |
| **Modal / Modalmais** | Não encontrada. A XP comprou o Modal (anúncio em jan/2022) e os clientes foram migrados para XP, Rico e Clear (3T2023) [T]. O status atual da Modalmais é divergente nas fontes [T]. | A central de ajuda ainda descreve **"MetaTrader 5 DMA4"**: habilitação na área logada, sem alavancagem, sem agrícolas e sem DI. Limites dos robôs: ≤10 ordens/segundo e bloqueio após 3 rejeições seguidas [S]. | MT5 DMA4 "grátis" numa página B2B antiga [S]. | ajuda.modalmais.com.br (artigos MT5 DMA4) ; ajudab2b.modalmais.com.br/hc/pt-br/articles/1500006067741 |
| **Toro → Santander Corretora** | Não encontrada. | A Toro passou a se chamar **Santander Corretora em 15/12/2025**, com migração até fev/2026. "Num primeiro momento" as plataformas avançadas (Toro Trader/Profit) **não** foram integradas [S]. SLA de latência da Santander Corretora (jul/2025): duas plataformas, em DMA1 e DMA2 [S]. | — | blog.toroinvestimentos.com.br/institucional/toro-santander-corretora/ ; cms.santander.com.br/.../25-07-16_130621_sla-10-+acordo-nivel-servico-jul-2025.pdf |
| **Órama** | Não encontrada. | Integrada ao TradingView para envio de ordens (notícia sem data) [T]. Hoje pertence ao BTG [N]. | — | financefeeds.com/tradingview-integrates-first-brazilian-broker-orama-investimentos/ |
| **Guide** | Não encontrado. | Não encontrado. | — | — |
| **Mirae Asset (Brasil) CCTVM** | Não encontrada para B3. A integração "por API" com Velexa/EXANTE é para **mercados externos** (EUA, Reino Unido, Forex) [T]. | RPA descreve DMA ("o cliente tem acesso direto ao ambiente eletrônico de negociação da B3") [S]. Plataformas parceiras: Nelogica, Tryd, FastTrade, ProTrader, SmarttBot, CellBroker [T]. | Planos pagos [T]. | corretora.miraeasset.com.br/.../Regras e Parametros de Atuacao.pdf ; infomoney.com.br/?p=2323996 ; analisedeacoes.com/corretoras/mirae/ |
| **Safra** | Não encontrado. | Não encontrado. | — | — |
| **C6** | Não encontrada. Só app; sem home broker desktop [T]. | — | Corretagem zero em ações à vista [T]. | analisedeacoes.com/corretoras/c6/ |
| **Warren** | Não encontrada. Ordens apenas a mercado no app (teste antigo) [T]. Venda dos ativos à **Cocos Capital** anunciada em jul/2026; conclusão regulatória incerta [T]. | — | — | forbes.com.br/forbes-money/2026/07/warren-vende-cocos-capital/ |
| **Avenue** | Não se aplica hoje. É corretora americana para investir nos EUA. **Nenhuma evidência de negociação na B3** [T]. Anunciou compra da Coin DTVM, dependente de aprovação do BC (data não confirmada) [T]. O Itaú comprou participação [T]. | — | — | neofeed.com.br/blog/home/de-wall-street-para-a-faria-lima-o-novo-roteiro-da-avenue |
| **Banco do Brasil** (BB Investimentos) | Não encontrado. | Não encontrado. | — | — |
| **Terra Investimentos** | Não encontrada (API REST). | MT5 (robôs, backtest), ProfitUltra [S]. **DMA4/co-location** ("HFT – Terra"), voltado a institucionais [S]. Blog antigo da própria Terra diz que ela é "uma das únicas" a oferecer isso a PF [S]. | Critérios citados no blog antigo: track record ≥1.500 lotes/dia de dólar ou índice (ou 5× em minis), com avaliação trimestral por comitê da B3 [S], **não confirmado na B3**. Na RPA, a seleção considera capacidade técnica e financeira e a ordem dos pedidos [S]. | terrainvestimentos.com.br/hft/ ; blog.terrainvestimentos.com.br/o-que-voce-precisa-para-tornar-se-trader-hft/ ; terrainvestimentos.com.br/metatrader5/ |
| **Ativa Investimentos** | Não encontrada. | Página "Trader" com plataformas; MT5 não confirmado [S]. | — | ativainvestimentos.com.br/trader |
| **Ourinvest** | Não encontrada. BTG comprou 80% (data não verificada) [T]. Rebrand para "Ouribank", foco PME/câmbio [T]. | — | — | suno.com.br/noticias/btg-pactual-compra-ourinvest/ |

### Detalhe: BTG Pactual Solutions "Trade Services" [O, PyPI]

- **Pacote:** `btgsolutions-tradeservices-python-client`, v0.1.13, enviado em 2024-11-27. Homepage: `github.com/BTG-Pactual-Solutions/btgsolutions-tradeservices-python-client`. Sem licença declarada.
- **Configuração:** `OrderController(token, order_api_host, account, execBroker, entity, ...)`.
- **Funções:** `create_order(symbol="PETR4", side, qty, price, timeInForce="Day", isDMA="true", strategy="twap", strategyParameter=...)`, `change_order`, `cancel_order`, `cancel_all_orders`, `get_orders`, `get_trades`, `summary`.
- **Suporte:** support@btgpactualsolutions.com.
- **Market data:** a mesma empresa publica `btgsolutions-dataservices-python-client` (v4.8.2) com `api_key`, que dá books, trades e candles da B3 por WebSocket (dataservices.btgpactualsolutions.com) [O].
- **Leitura:** os parâmetros `execBroker`, `entity` e `isDMA` sugerem produto **institucional/B2B**. Não foi encontrada página comercial, preço nem elegibilidade de PF: **"não encontrado"**. É o único SDK de ordens publicado por um grupo de corretora brasileira que encontrei.

---

## 3. FIX / DMA para pessoa física

### Modelos DMA da B3 [S, CVM]

- **DMA 1 ("tradicional"):** via infraestrutura da corretora.
- **DMA 2:** via provedor/vendor autorizado.
- **DMA 3:** conexão direta do cliente à bolsa, sem a infraestrutura da corretora; o vínculo cliente-corretora é controlado pelos sistemas da bolsa.
- **DMA 4:** co-location; software do investidor hospedado no data center da B3.
- **Responsabilidade:** o DMA reduz a participação do intermediário, mas não a sua responsabilidade. A corretora pode alterar ou cancelar ofertas e bloquear o acesso.
- **Fontes:** conteudo.cvm.gov.br/export/sites/cvm/decisoes/anexos/0007/7178-0.pdf e 7178-1.pdf.

### Nomenclatura atual [S]

- O OC 063/2017-DP (em vigor desde 13/11/2017) reclassificou os acessos por quem administra a solução, quem a acessa e onde fica hospedada.
- As políticas comerciais posteriores (GCM.0020/GCM.0024) renomearam PUMALink para "Sessões FIX", depois "Sessões Order Entry". Os DMA 1–4 passaram a "Conexões Diretas Patrocinadas" / "conexões de Acesso Direto ao Mercado".
- **Fontes:** b3.com.br/data/files/7C/E1/D9/19/.../OC 063-2017-DP...pdf ; sistemasweb.b3.com.br/normativos/GCM.0020.PDF ; GCM.0024.PDF.

### Uso real no varejo [T, S]

- Varejo usa DMA1 e DMA2: o artigo patrocinado da XP afirma isso, e a Santander Corretora declara DMA1/DMA2.
- Os DMA 3 e 4 ficam sujeitos ao controle pré-negociação **LINE**: limites por instrumento e cliente final, e "panic buttons" [S] (b3.com.br/pt_br/solucoes/plataformas/puma-trading-system/para-participantes-e-traders/ferramentas-para-traders/risco-pre-negociacao-line/).
- A B3 anunciou consulta por API do consumo de limites LINE ("serviço iMercado") em beta a partir de 11/08/2025 [S] (CE 044/2025-VNC). O texto não deixa claro se o destinatário é o participante ou o cliente final.

### Sessão FIX própria [S]

- A certificação B3 é obrigatória. O processo é conduzido pelo **participante** (corretora/PNP): cadastro da instituição, usuário administrador e sessão no ambiente de certificação.
- **Não encontrei nenhuma via para PF contratar sessão FIX diretamente**; o "comitente" acessa sob autorização de um PNP/PN (GCM.0020).
- Preços de sessão Order Entry aparecem em versões diferentes da "Política Comercial de Serviços de Conectividade": R$ 1.560/sessão OE e R$ 1.713/sessão OE binária. **A vigência não foi determinada.** Há menção a reajuste de jan/2026 (OC 105-2025), não confirmado.
- O FIX.SUITE (R$ 2.500/mês + R$ 600 de ativação, tabela de 2020) é da renda fixa/Trader e **não se aplica** a ações.

### Programa HFT, mercado à vista [S]

- Página da B3: ADTV mínimo de R$ 150 mi e ≥85% de day trade; requisitos secundários por ativo. Os valores podem estar desatualizados.
- Adesão via participante. PF pode ser HFT se cumprir os requisitos (Bora Investir/B3).
- **Irrelevante** para o perfil do PersonalBB (ordens manuais a partir de painéis).

### Fornecedores que roteiam via corretora

- **Cedro API Trading** [S]:
  - REST, WebSocket e FIX 4.4.
  - "Válida para PF e PJ" e "precisa de corretora parceira/homologada".
  - Lista atual de corretoras e preços: **não encontrados**. Contato comercial: comercial@cedrotech.com.
- **Nelogica ProfitDLL** [S]:
  - Modos "Market Data" e "Roteamento + Market Data" (enviar, modificar, cancelar e zerar; mercado, limitada, stop).
  - Exige conta habilitada para trading na corretora.
  - **Só Windows**; Python/C++/C#/Delphi.
  - Preço da DLL não encontrado. Página antiga: Profit Plus R$ 275/mês PF.
  - Corretoras listadas no Profit Pro: Clear, XP, CM Capital, Genial, Itaú Corretora, Rico, Toro, BTG. A lista é do Profit, não da DLL.
- **MetaTrader 5 – pacote Python oficial `MetaTrader5`** [O, PyPI]:
  - Versão 5.0.6231, enviada em 2026-09-27. Wheels **apenas `win_amd64`**, licença MIT.
  - É um conector para um terminal MT5 instalado e logado na corretora. Encaixa no cenário Windows do PersonalBB, mas é o ângulo "ponte MT5", não uma API de corretora.
  - Em jul/2026 a MetaQuotes mostrou suporte a **MCP e IA agêntica** no MT5 na Expert XP 2026 [S] (metatrader5.com/pt/news/2445).

---

## 4. Corretoras internacionais autorizadas no Brasil

- **Interactive Brokers** [S, comunicados oficiais]:
  - 11/12/2025: clientes elegíveis **fora do Brasil** passaram a negociar ações da B3.
  - 05–06/08/2026: futuros da B3, também para clientes fora do Brasil.
  - Ambos os comunicados dizem: *"access to Brazil's B3 exchange through Interactive Brokers is not available to residents of Brazil"*.
  - Portanto, **em 2026 a API da IBKR (TWS/Client Portal) não serve para um residente no Brasil enviar ordens na B3.**
  - Não encontrei registro da IBKR como intermediária autorizada pela CVM [T].
  - **URLs:** interactivebrokers.com/en/general/about/mediaRelations/12-11-25.php ; .../8-6-26.php ; businesswire.com/news/home/20251211158221/en/.
- **Outras:** nenhuma corretora estrangeira com API e oferta de B3 para residentes foi encontrada.
  - Grupos estrangeiros atuam como corretoras brasileiras comuns (Santander Corretora, Mirae Asset Brasil CCTVM) e entram na tabela acima.
  - A Avenue não negocia B3 [T].
- **B3 Developers:** "não oferece acesso direto às APIs para pessoas físicas, sendo destinadas ao consumo de clientes B2B" [S] (developers.b3.com.br/apis).
- **Open Finance:** a fase de investimentos é só **compartilhamento de dados**, desde set/2023. A portabilidade de investimentos (Res. CVM 209/210) foi adiada para 02/01/2026 [T]. **Não há iniciação de ordens de bolsa via Open Finance** (não encontrado).

---

## 5. Notícias 2025–2026 relevantes

| Data | Fato | Rótulo |
|---|---|---|
| 11/08/2025 | B3: consulta por API do consumo de limites de pré-negociação LINE (beta) | [S] |
| 11/12/2025 | IBKR abre ações B3 a não residentes; exclui residentes no Brasil | [S] |
| 15/12/2025 | Toro vira Santander Corretora; plataformas trader não integradas de início | [S] |
| 26/01/2026 | BTG Trader Desk (grátis, PF); "módulo de algoritmos" prometido | [T] |
| mar/2026 | BTG Trends (leitura probabilística) integrado a HB, App Trader e Trader Desk | [T] |
| 23–25/07/2026 | Expert XP 2026: MetaQuotes apresenta MCP/IA agêntica no MT5 | [S] |
| jul/2026 | Warren vende ativos à Cocos Capital | [T] |
| 05–06/08/2026 | IBKR adiciona futuros B3; mantém exclusão de residentes | [S] |
| 2025–2026 | **Nenhum lançamento de API de ordens para varejo por corretora brasileira** encontrado (XP, Clear, Rico, BTG, Genial, Itaú, Nu, Inter etc.) | [N] (ausência de evidência) |

---

## 6. Implicações para o PersonalBB

1. Não há uma "API de corretora" plugável para PF. Qualquer integração dos painéis com ordens reais passará por um intermediário homologado pela corretora do usuário:
   - MT5 local, com o pacote Python oficial (Windows); ou
   - ProfitDLL (Windows, paga); ou
   - Cedro API Trading (contrato comercial e corretora parceira); ou
   - TraderEvolution Client API, se a corretora expuser.
2. Para o MT5, confirmar por corretora:
   - se o servidor expõe símbolos do **fracionário (sufixo F)**, units e FIIs;
   - se permite **robôs/automação em swing trade** (a Clear tem informação contraditória; a Genial tem MT5 "Swing Trader");
   - limites de taxa (a Modalmais citava ≤10 ordens/s e bloqueio após 3 rejeições).
3. O caminho FIX/DMA3/DMA4 é desproporcional para envio manual de ordens de ações à vista: exige participante patrocinador, certificação B3, custos de sessão e co-location.
4. Vale acompanhar duas frentes: o módulo de algoritmos do BTG Trader Desk e a abertura (ou não) da BTG Solutions Trade API a PF.

---

## 7. Lacunas / perguntas abertas

- Conteúdo real do "XP Inc. Developer Portal": há endpoints de investimentos/ordens para parceiros? (domínio bloqueado)
- Elegibilidade, preço e processo de token da BTG Pactual Solutions Trade API: é possível para PF?
- Lista atual de corretoras homologadas na Cedro API Trading e preço para PF.
- Preço atual da ProfitDLL com roteamento e lista de corretoras que liberam roteamento pela DLL.
- Tabela vigente (2026) de sessões FIX Order Entry e colocation da B3.
- Itaú RPA 2026, itens 5.2.2/5.2.4: condições completas de DMA e co-location.
- Para Bradesco/Ágora, Banco do Brasil, Safra, Guide e Ativa não foi encontrado nada sobre canais automatizados. Seria preciso consultar as RPAs de cada uma.
- MT5 por corretora: suporte a PETR4F, units e FIIs, e robôs em swing trade.
- Data e status das incorporações Necton/Órama/Ourinvest → BTG e Warren → Cocos.
