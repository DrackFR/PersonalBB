# Envio de ordens à B3 a partir do PersonalBB: relatório de síntese

Data: 2026-11-02. **Só pesquisa — nada foi implementado; aguarda autorização do plano.** A rodada final de checagem adversarial não rodou (limite de uso), então os rótulos [S]/[T]/[N] valem como estão: nenhuma conta criada, nenhum software baixado ou executado, nenhuma ordem enviada e nenhuma alteração no repositório `/home/user/PersonalBB` (só leitura do README e de alguns módulos do worker para dar contexto).

Escopo: mercado à vista da B3 para pessoa física residente no Brasil. Isso inclui ações em lote padrão (múltiplos de 100) e no mercado fracionário (1 a 99, código com sufixo **F**, ex.: PETR4F), **units** (certificados que agrupam ações de classes diferentes, ex.: TAEE11 = 1 TAEE3 + 2 TAEE4; KLBN11 = 1 KLBN3 + 4 KLBN4) e **FIIs** (lote padrão de **1 cota**, portanto sem mercado fracionário).

Fontes: síntese de quatro varreduras nesta pasta, `plataformas.md`, `corretoras.md`, `regulacao.md` e `ecossistema.md`. Cada fato mantém a etiqueta e a URL de origem.

**Etiquetas**
- **[O]** fonte oficial lida diretamente.
- **[S]** página oficial vista só como trecho de busca.
- **[T]** terceiro (blog, fórum, imprensa, repositório da comunidade).
- **[N]** não verificado: inferência ou conhecimento prévio.
- **[R]** lido no próprio repositório PersonalBB.

**Limitação geral.** O sandbox bloqueou nelogica.com.br, b3.com.br, conteudo.cvm.gov.br, mql5.com, metatrader5.com, cedrotech.com e os sites das corretoras. A cota de buscas web se esgotou durante as varreduras. Por isso a maior parte das informações de corretoras, B3 e CVM está como [S] ou [T]. Só PyPI, GitHub e raw.githubusercontent abriram.


---

## 1. Resposta curta

**É possível?** Sim, mas não por uma "API da corretora".
- Nenhuma corretora brasileira de varejo publica API oficial e self-service (REST, WebSocket ou FIX) para pessoa física enviar ordens de ações, units ou FIIs [S/N, ausência de evidência em dezenas de buscas] ([corretoras.md](./corretoras.md)).
- A B3 não dá acesso direto às APIs dela a pessoas físicas [S] (https://developers.b3.com.br/apis).
- O Open Finance é só leitura (D-1) [O] (https://raw.githubusercontent.com/OpenBanking-Brasil/openapi/main/swagger-apis/variable-incomes/1.3.0.yml).
- A Interactive Brokers negocia B3, mas exclui residentes no Brasil [S] (https://www.interactivebrokers.com/en/general/about/mediaRelations/12-11-25.php).

**Por quais caminhos?** Há duas pontes de prateleira que funcionam em Windows, o mesmo ambiente do app. As duas são DMA 1/2 pela corretora do usuário, que continua sendo a intermediária responsável.

1. **Nelogica ProfitDLL** (Data Solution, licença "DLL Feed").
   - É uma DLL nativa com market data B3 em tempo real e roteamento: enviar, alterar, cancelar, cancelar tudo e zerar.
   - Chama-se do worker Python por `ctypes`, sem dependências e sem o Profit aberto.
   - Tem conta de simulação.
   - Preço, lista de corretoras e termos de licença: **não encontrados** [O manual via espelho / S / T] (https://github.com/rlquilez/nelogica-profitdll).
2. **MetaTrader 5 + pacote Python oficial `MetaTrader5`** (`order_send`).
   - Grátis em XP, Clear, Rico e Genial [S].
   - Exige o terminal MT5 da corretora aberto e logado.
   - Só Windows x64 e depende de `numpy` [O] (https://pypi.org/project/MetaTrader5/).
   - A cobertura de swing trade, fracionário e FII varia por corretora. A única evidência oficial de fracionário (sufixo F) e de robôs em swing é o **"MetaTrader Swing Trade" da Genial** [S] (https://suporte.genialinvestimentos.com.br/hc/pt-br/sections/8180774002196-MetaTrader-5-Swing-Trader).

Os demais caminhos são desproporcionais para pessoa física ou não servem:
- Cedro (FIX/WebSocket B2B, via corretora parceira);
- DMA 3/4 ou sessão FIX própria (patrocínio, certificação B3, custo);
- SDK B2B da BTG Pactual Solutions (elegibilidade de PF não encontrada);
- TraderEvolution Client API (só se a corretora liberar);
- Tryd por DDE, SmarttBot e TradingView (sem API externa utilizável).

**Recomendado.** Construir no worker um **conector de corretora com adaptadores** e começar pelo **adaptador "paper"**, que reaproveita o `paper.py` existente [R]. O primeiro adaptador real depende da corretora do usuário:

| Situação | Adaptador real recomendado |
|---|---|
| O usuário é ou aceita ser cliente **Genial** | **MT5 (Genial MetaTrader Swing Trade)**. Custo zero de plataforma e única evidência oficial de fracionário "F" e robôs em swing [S]. |
| O usuário fica em outra corretora (XP, Clear, Rico, BTG, Itaú etc.) | **ProfitDLL**, que tem o melhor encaixe técnico: stdlib `ctypes`, sem terminal, simulador e market data incluídos. Fica **condicionado** a a Nelogica confirmar preço, roteamento na corretora do usuário (incluindo PETR4F, units e FIIs) e termos de licença. |

Não escrever código de ordem real antes das confirmações da seção 6.

---

## 2. Tabela de caminhos

| Caminho | Corretoras suportadas | Instrumentos (lote padrão / fracionário / units / FIIs) | Acesso PF | Custo | Tecnologia / SO | Dados em tempo real | Licença (uso pessoal × software distribuído) | Confiança |
|---|---|---|---|---|---|---|---|---|
| **API direta de corretora** (XP, Rico, Clear, BTG, Itaú, Ágora, Inter, Nu, Genial, Santander/Toro, Órama, Mirae, Safra, C6, Warren, BB, Terra, Ativa…) | Nenhuma encontrada [S/N]. O XP Inc. Developer Portal existe [T] (https://devportalawards.org/nominees/2022/xp-inc-developer-portal), mas o conteúdo não foi verificado. Itaú RPA 2026 cita "conexões eletrônicas automatizadas" e DMA sob condições [S] (https://www.itau.com.br/media/dam/m/7b55d4192377eaf6/original/Regras-e-Parametros_2026.pdf) | n/a | Não há self-service | n/a | n/a | n/a | n/a | Média (ausência de evidência) |
| **BTG Pactual Solutions Trade Services** (SDK Python) | BTG (braço B2B) [O] | Exemplo com PETR4; ordem limitada Day; alterar, cancelar e cancelar tudo; TWAP; flag `isDMA` [O]. Fracionário, units e FII não documentados | **Não confirmado**: os parâmetros `execBroker`/`entity`/`isDMA` sugerem uso institucional; token via support@btgpactualsolutions.com [O] | Não encontrado | API HTTP com token; Python; independente de SO [O] | Pacote separado `btgsolutions-dataservices-python-client` (WebSocket, `api_key`) [O] | Sem licença declarada no PyPI; termos não encontrados | Alta quanto à existência, baixa quanto à elegibilidade de PF (https://pypi.org/project/btgsolutions-tradeservices-python-client/) |
| **Nelogica ProfitDLL** (Data Solution / "DLL Feed") | Corretoras ligadas ao roteamento Nelogica; a ordem leva `BrokerID`/`AccountID` e a senha de roteamento da corretora [S] (https://ajuda.nelogica.com.br/hc/pt-br/articles/13312468554651-Como-rotear-ordens-com-a-ProfitDLL). **Lista oficial não encontrada.** O Profit Pro lista Clear, XP, CM Capital, Genial, Itaú, Rico, Toro e BTG, mas a lista é do Profit, não da DLL [S]. Logs de terceiros mostram Terra e Warren [T] (https://github.com/YouTrade/DLLNelogica) | Bolsa `B` = Bovespa. Ticker livre; `nLote`, `nMinOrderQtd` e `nMaxOrderQtd` por ativo [O manual]. O exemplo do wrapper usa PETR4 com qtd 100 [T]. **Fracionário, units e FII não citados** no manual; plausível, mas [N] | Sim: licença com roteamento + conta habilitada na corretora + senha de roteamento [S/O]. Teste para não clientes via corporativo@nelogica.com.br [S] (https://ajuda.nelogica.com.br/hc/pt-br/articles/51583791325211-Como-obter-acesso-%C3%A0-ProfitDLL) | **Não encontrado** ("proposta personalizada") [S] (https://use.nelogica.com.br/pr-lead-lp-data-solution-aon). Referência: planos Profit R$ 75/140/235/330 por mês, página possivelmente antiga [S] (https://www.nelogica.com.br/offers) | DLL Windows 32/64, `stdcall`; a arquitetura do processo tem de casar com a da DLL. Exemplos oficiais em Python (`ctypes.WinDLL`), C#, C++ e Delphi. Linux só via Wine [T] (https://blog.nelogica.com.br/profitdll-linux/). Uma inicialização por processo [T] (https://pypi.org/project/profitdll-wrapper/). Callbacks numa `ConnectorThread` [O] | **Sim**: trades, livro de ofertas e de preços, histórico de 30 dias [O]. Roteamento é recurso de licença separado (`NL_MARKET_ONLY`) [O] (https://raw.githubusercontent.com/rlquilez/nelogica-profitdll/main/Manual_ProfitDLL_pt_br.md) | Proprietária, não redistribuível. Chave de ativação + contrato assinado (`NL_UNSIGNED_CONTRACT`) [O]. Termos para uso pessoal e para software distribuído **não encontrados**. Presume-se licença por usuário final, cada um com a própria [N] | Média |
| **MetaTrader 5 + pacote `MetaTrader5`** | XP (servidor XPMT5-PRD, "GRÁTIS") [S] (https://web.xpi.com.br/xp/documentos/comparativo-de-plataformas/). Clear: grátis, demo R$ 9,90/mês, política de robôs contraditória [S] (https://corretora.clear.com.br/plataformas/metatrader/). Rico [S] (https://www.rico.com.vc/plataformas/metatrader/). Genial: MT5 day trade + "MetaTrader Swing Trade" [S] (https://www.genialinvestimentos.com.br/trader/plataformas/meta-trader/). BTG: "ações à vista" [S] (https://investimentos.btgpactual.com/renda-variavel/plataformas). Terra [S]. Modalmais "MT5 DMA4", status atual incerto [S] | Genial Swing: **fracionário com sufixo "F"**, conta netting, só real [S]. BTG: ações à vista [S]. XP: swing de ações não confirmado [T] (https://www.mql5.com/pt/forum/328967/page3). Clear: e-book antigo diz "somente Day Trade", página atual cita swing [S] (https://www.clear.com.br/site/pubfiles/ebook/eBook-Instalacao-MetaTrader5.pdf). **Units e FIIs não verificados** em nenhuma corretora. PETR4F no MT5 não encontrado no GitHub [T/N] | Sim, com conta na corretora + terminal instalado e logado + Algo Trading ligado; erro 10027 se o Python estiver bloqueado [S] | Plataforma grátis em XP, Clear, Rico e Genial [S]; corretagem conforme a corretora (Genial zero com RLP [S]) | Pacote 5.0.6231 (2026-09-27), wheels só `win_amd64`, CPython 3.6 a 3.14, **requer `numpy>=1.7`** [O] (https://pypi.org/project/MetaTrader5/). Fala por IPC com o terminal local. Contas B3 em netting; `ORDER_FILLING_RETURN` para limitada, FOK para mercado [T] (https://raw.githubusercontent.com/paulo-al-castro/mt5se/master/mt5se/mt5se.py). Um terminal por conta [S] | Sim, via terminal da corretora | Pacote MIT [O]. Terminal e uso de robôs seguem os termos da corretora e da MetaQuotes [N]. Software distribuído: cada usuário usa o próprio terminal e a própria conta | Média |
| **Provedor DMA/FIX (Cedro API Trading / Crystal Broker)** | "Corretoras homologadas" (lista não encontrada) [S] (https://cedrotech.com/apis/api-trading/) | Ações e minicontratos (marketing) [S]. Fracionário, units e FII não verificados | A Cedro diz valer para PF e PJ via corretora parceira [S]; na prática B2B | Não encontrado (comercial@cedrotech.com) | FIX 4.4, WebSocket, REST; independente de SO [S] (https://novo.cedrotech.com/blog/new-b3-apis-quotation-and-trading/) | Market data à parte (Crystal Data Feed / Web Feeder) [S] | Contrato comercial; termos não encontrados | Baixa |
| **DMA 3/4, co-location, sessão FIX própria** | Exige corretora patrocinadora: Itaú co-location [S], Terra HFT [S] (https://www.terrainvestimentos.com.br/hft/) | Todo o à vista, sob LiNe [S] | Na prática institucional/HFT. Sem via para PF contratar sessão FIX direto [S] (https://sistemasweb.b3.com.br/normativos/GCM.0020.PDF). HFT à vista: ADTV ≥ R$ 150 mi e ≥ 85% day trade [S] | Sessão OE R$ 1.560, OE binária R$ 1.713, vigência indeterminada [S]. Co-location: R$ 10 a 15 mil/mês por meio rack em 2011, desatualizado [S] (https://conteudo.cvm.gov.br/export/sites/cvm/decisoes/anexos/0007/7178-1.pdf) | FIX/SBE EntryPoint; certificação B3; nome e versão do software no Logon (OC 010/2017-DO) [S] | Market data B3 contratado à parte [N] | Contrato de Acesso Direto B3 + contrato com a corretora [S] (https://www.b3.com.br/data/files/09/66/68/86/DF99D710C8F297D7AC094EA8/Contrato%20de%20Acesso%20Direto%20via%20conexao%20direta%20B3.pdf) | Média (e desproporcional) |
| **TraderEvolution Client API** | Genial e XP oferecem a plataforma [S]. Exposição da API a clientes **não confirmada** | Não verificado | Só se a corretora implantar o cluster e emitir credenciais [S] | Não encontrado | REST + WebSocket, Client ID/Secret, sandbox [S] (https://guide.traderevolution.com/traderevolution-api/traderevolution-apis/client-api) | Provável [N] | Implantação pela corretora | Baixa |
| **Outros** | Tryd: Automatizador DDE/Excel e scripts Groovy, só em corretoras homologadas [S] (https://www.tryd.com.br/manual/HTML/eula_automatizador_ordens.htm). SmarttBot: sem API [T] (https://www.getapp.com/finance-accounting-software/a/smarttbot). TradingView: a API é para corretoras se integrarem [S] (https://www.tradingview.com/broker-api-docs/). Profit NTSL: só dentro do Profit [S]. Flexscan: API não encontrada [S/T] | SmarttBot: não opera fracionário nem swing [S] (https://ajuda.smarttbot.com/hc/pt-br/articles/8662464577431) | Tryd: sim, por assinatura (R$ 149,90 e R$ 207,44/mês) [S] (https://www.tryd.com.br/planos) | Ver célula ao lado | Tryd exige Windows, .NET 3.5 e o Tryd aberto [S] | Dentro da plataforma | EULAs próprias | Média/baixa; **não servem** como ponte robusta |
| **Open Finance Brasil** | n/a | Ações ON/PN/UNIT, FII, ETF; fracionário consolidado no ticker do lote padrão [O] | Não: só instituições participantes recebem os dados | n/a | REST; **todos os endpoints GET**, D-1/D-2 [O] (https://raw.githubusercontent.com/OpenBanking-Brasil/openapi/main/swagger-apis/variable-incomes/1.3.0.yml) | Não | Apache 2.0 (especificação) [O] | Alta: **não serve para ordens** |

---

## 3. Regulação e responsabilidades

### 3.1 CVM
- **RCVM 35/2021** [S] regula a intermediação e está em vigor desde 01/07/2021. Define ordem como "ato prévio pelo qual o cliente determina que um intermediário negocie… em seu nome".
  - O **art. 16** (acesso direto ao mercado) exige que a corretora monitore a exposição de cada cliente no pregão (§1º, II) e **rejeite ordens acima dos limites operacionais** (§2º) (https://conteudo.cvm.gov.br/cvm_institucional/export/sites/cvm/legislacao/oficios-circulares/smi/anexos/ocsmi0421.pdf).
  - A **RCVM 134/2022** acrescentou prioridade cronológica entre ordens concorrentes e **dever de melhor execução** [S] (https://conteudo.cvm.gov.br/cvm_institucional/export/sites/cvm/legislacao/resolucoes/anexos/100/resol134.pdf).
- **Ofício-Circular 6/2020/CVM/SMI** [S/T] trata de plataformas de terceiros ligadas ao OMS da corretora. A corretora deve:
  - ter contrato com acesso aos dados da plataforma;
  - monitorar o volume de ordens e fazer testes de estresse;
  - **testar e comunicar algoritmos de automação antes da produção**;
  - informar irregularidades à CVM.
  - Fonte: https://legismap.com.br/conteudos/artigos-e-noticias/cvm-divulga-orientacoes-a-intermediarios-sobre-plataformas-de-negociacao-de-terceiros
- **Ofício 3/2020** e **CE B3 005/2021-PRE** [S] exigem SLA de latência máxima, também para sistemas de terceiros, e canais alternativos (https://www.b3.com.br/data/files/0F/57/9A/27/5281B71007F75EA7DC0D8AA8/CE%20005-2021-PRE%20%20CE%20+%20ANEXO_Elementos%20m%C3%ADnimos%20a%20serem%20observados%20pela%20BSM%20para%20o%20cumprimento%20dos%20Of%C3%ADcios%20Circulares%20(P)%20_.pdf).
- **Norma da CVM específica sobre API de ordens para varejo: não encontrada.**
- **Suitability (RCVM 30):** não pesquisado. Vale qualquer que seja o canal [N].

### 3.2 B3: DMA, PQO e LiNe
- **Modelos DMA 1 a 4** [S] (https://www.b3.com.br/en_us/non-resident-investor/how-to-get-connected-bm-fbovespa/direct-market-access-dma.htm):
  - DMA 1: pela corretora;
  - DMA 2: por provedor;
  - DMA 3: conexão direta patrocinada;
  - DMA 4: co-location.
  - O varejo (home broker, Profit, MT5, Tryd) usa DMA 1/2 [T/S]. A Santander Corretora declara DMA1/DMA2 no SLA [S] (https://cms.santander.com.br/sites/WPS/documentos/arq-sla-latencia-download-10/25-07-16_130621_sla-10-+acordo-nivel-servico-jul-2025.pdf).
- **Certificação e PQO** [S]:
  - softwares conectados direto ao PUMA são certificados pela B3;
  - nome e versão vão no Logon FIX desde 05/02/2018 (https://www.b3.com.br/data/files/12/77/60/7C/8A6FD510314F2FD5790D8AA8/OC%20010-2017-DO_Altera%C3%A7%C3%A3o%20de%20Mensageria%20FIX%20%E2%80%93%20Identifica%C3%A7%C3%A3o%20de%20Solu%C3%A7%C3%A3o%20(n%C3%A3o%20enviado).pdf);
  - há requisito de latência interna no PQO desde 01/01/2022.
  - **Inferência [N]:** o PersonalBB, ligado a uma ponte já certificada (ProfitDLL ou MT5 da corretora), **não** precisa de certificação B3. Precisaria só se fosse ligado direto ao EntryPoint (DMA 3/4).
- **LiNe (risco pré-negociação)** [S]:
  - é obrigatório para os participantes;
  - limita clientes DMA 3/4 e heavy users;
  - a consulta do consumo de limites por API está em beta desde 11/08/2025 (CE 044/2025-VNC).
  - Fonte: https://b3.com.br/pt_br/solucoes/plataformas/puma-trading-system/para-participantes-e-traders/ferramentas-para-traders/risco-pre-negociacao-line/

### 3.3 Identificação de ordens algorítmicas
- **Marcação ordem a ordem de "algorítmica" no à vista para varejo: não encontrada.**
- O que existe [S]:
  - identificação do software no Logon FIX;
  - throttle de mensagens de algoritmos por sessão FIX (OC 001/2021-VNC) (https://www.b3.com.br/data/files/EA/B5/8A/C9/E1CAA71011727AA7AC094EA8/OC%20001-2021-VNC%20Pol%C3%ADtica%20de%20Controle%20de%20Mensagens%20de%20Otimiza%C3%A7%C3%A3o%20de%20Performance%20de%20Algoritmos%20de%20Negocia%C3%A7%C3%A3o_versao%20final.pdf);
  - nota da BSM sobre monitorar a origem das ordens (CE 010/2022-PRE; só o título foi visto) (https://www.b3.com.br/data/files/26/45/34/00/3B222810C493CD08AC094EA8/CE%20010-2022%20PRE%20+%20ANEXO%20-%20Nota%20de%20Orienta%C3%A7%C3%A3o%20sobre%20monitoramento%20da%20origem%20do%20registro%20de%20ordens%20e%20opera%C3%A7%C3%B5es%20(PT).pdf).
- Na prática as corretoras impõem limites próprios. Exemplo: Modalmais MT5 DMA4, no máximo 10 ordens/s e bloqueio após 3 rejeições seguidas [S] (https://ajuda.modalmais.com.br/hc/pt-br/articles/360056936674-MetaTrader-5-DMA4-Requisitos-contrata%C3%A7%C3%A3o-e-instala%C3%A7%C3%A3o).

### 3.4 Quem responde por erro de ordem
- **Corretora.** Responde pela execução, pelos controles obrigatórios (limites, rejeição, monitoramento) e pela diligência sobre plataformas de terceiros ligadas ao OMS dela [S].
  - O DMA reduz a participação da corretora, não a responsabilidade: ela pode alterar ou cancelar ordens e bloquear o acesso [S] (https://conteudo.cvm.gov.br/export/sites/cvm/decisoes/anexos/0007/7178-1.pdf).
  - Opinião de terceiro: responde independentemente de culpa em defeito do serviço [T] (https://www.migalhas.com.br/depeso/340455/cliente-tem-direito-a-indenizacao-se-robo-de-investimento-errar).
  - O CDC se aplica (Súmula 297 do STJ) [N].
- **Software do próprio usuário.** Um erro do PersonalBB enviado com as credenciais do titular conta como **ordem do cliente** [N, inferência]. Exemplos: ticker com ou sem F, quantidade, lado, preço, ordem duplicada. O prejuízo tende a ficar com o investidor. O MRP da BSM cobre falha do participante, não erro do software do cliente [N].
  - Exemplo real: BTG/Necton declarou no Reclame Aqui que não responde pela transmissão de ordens via ProfitChart Pro [T] (https://www.reclameaqui.com.br/necton/cobranca-indevida-e-falha-operacional-em-plataforma-de-trading-profit-nelogica-e-btg-pactualnecton_t4nbnIQw88bCF-Mz/).
- **Tributação** [N]. O canal não muda nada: nota de corretagem, IRRF de 0,005% (comum) e 1% (day trade) e informe continuam com a corretora. O `LEDGER` não substitui a nota e precisa ser conciliado com ela.

### 3.5 Mecânica de mercado relevante
- **Fracionário.** 1 a 99 ações, sufixo F, livro de ofertas próprio (o preço pode diferir do lote padrão), mesmo horário [T] (https://www.infomoney.com.br/?p=1983024). Em leilão só se aceita ordem limitada [S] (https://borainvestir.b3.com.br/glossario/leilao-de-acoes/).
- **Units.** Existem TAEE11F e KLBN11F [T] (https://investidor10.com.br/conteudo/acoes-da-klabin-klbn11-como-investir-e-quais-os-riscos-122300/). O lote padrão de 100 units não foi confirmado em fonte oficial [N].
- **FIIs.** Lote de 1 cota, sem F [S] (https://www.b3.com.br/pt_br/noticias/cotas-do-fii-bs2-passam-a-ser-negociadas-na-b3.htm).
- **Horário desde 03/11/2026** (OC 050/2026-VNC): negociação de 10h00 a 17h55, call até 18h00, **sem after-market de ações** exceto em vencimentos de opções [T/S] (https://www.jornaldocomercio.com/economia/2026/10/1268516-b3-amplia-horario-de-negociacao-ate-17h55-a-partir-de-3-11-com-fim-do-horario-de-verao-nos-eua.html).
  - De 09/03 a 31/10/2026 havia after-market das 17h30 às 18h00 (OC 005/2026-PRE) [S].
  - **Observação do repositório [R]:** `sidecar/src/personalbb_worker/markethours.py` modela o pregão B3 como 10:00 às 17:00 (horário de verão nos EUA) ou 18:00 (fora dele). Isso diverge da grade nova (17h55 + call 18h00) e não modela pré-abertura, call nem after-market. Para ordens reais, a grade precisa vir de uma tabela atualizável, e não do código.

---

## 4. Arquitetura proposta para o PersonalBB (proposta; NÃO executar)

O contexto do repositório [R]:
- O app é Tauri no Windows com um worker Python **só stdlib** (README: "Zero Python dependencies"; o instalador embute Python 3.13).
- Segredos ficam no cofre da conta ou no Windows Credential Manager (`secrets.py`).
- O `LEDGER` é append-only, com estornos (`ledger.py`).
- Já existe paper trading no CHART: `paper.py`, que preenche no último preço atrasado do worker (brapi, cerca de 15 min).
- O app é **multiusuário** (contas no Supabase, comando `USERS`).

### 4.1 Conector de corretora no worker (adaptadores por caminho)
- **Interface única `BrokerAdapter`:**
  - `connect`, `accounts`, `positions`, `quote`;
  - `place(order)`, `amend`, `cancel`, `cancel_all`;
  - `orders`, `fills`;
  - `subscribe(callback)`, `health`.
- **Adaptadores:**
  1. **`paper`**: envolve o `paper.py` atual. É o padrão e o único ativo no início.
  2. **`profitdll`**: `ctypes.WinDLL` de 64 bits, compatível com a política de zero dependências.
  3. **`mt5`**: pacote `MetaTrader5`.
- **Isolamento em subprocesso** (um por adaptador real), falando com o worker por pipe local ou named pipe:
  - a ProfitDLL só inicializa uma vez por processo [T], então reconectar significa reiniciar o subprocesso;
  - o `MetaTrader5` exige `numpy` [O], o que quebraria o "zero dependências" do worker principal. O subprocesso MT5 pode ter o próprio ambiente.
  - **Não** expor a ponte por TCP sem autenticação, como faz o `nelogica-relay-server` [T] (https://github.com/aiev/nelogica-relay-server).
- **Callbacks.** Os callbacks da DLL ou do terminal só enfileiram eventos; nunca chamam a DLL dentro do callback [O manual]. Um *watchdog* faz polling (`GetOrderDetails`, `orders_get`), porque callbacks podem falhar [T/O].
- **Fonte de preço.** A boleta real usa o **preço do próprio conector**, que é em tempo real. Nunca o preço brapi atrasado: esse continua servindo só para o paper.

### 4.2 Boleta no painel (CHART / W / DESC)
- **Acesso.** Botão ou tecla "Comprar/Vender" no CHART, na linha do W e no cartão DESC. O ticker vem pré-preenchido.
- **Campos:**
  - lado;
  - quantidade;
  - tipo (limitada como padrão; a mercado só com proteção de preço local; stop-limit se o adaptador suportar);
  - preço;
  - validade (dia; outras só se o adaptador expuser, pois o manual da DLL não documenta TIF [T]).
- **Exibição:**
  - adaptador e conta ativos, com selo "SIMULADO" bem visível;
  - preço de compra e venda (bid/ask) do conector;
  - nocional;
  - estimativa de custos;
  - legs lote + fração (4.6).

### 4.3 Confirmação em duas etapas
1. **Pré-visualização**, gerada pelo worker e não pela UI: ticker resolvido por leg (PETR4 + PETR4F), quantidades, preço, nocional, % dos limites, conta e ambiente.
2. **Confirmação explícita**, com tecla dedicada ou digitando a quantidade. A pré-visualização tem validade curta (ex.: 15 s) e um `client_order_id` único (idempotência), para que um duplo clique não gere duas ordens.
- Opcionalmente, reautenticação a cada sessão de trading, pedindo o PIN do app antes de habilitar o adaptador real.

### 4.4 Limites por ordem e por dia (locais, além dos da corretora/LiNe)
- **Por ordem:** quantidade máxima, nocional máximo e desvio máximo do preço limite em relação ao último preço do conector (ex.: ±5%).
- **Por dia:** nocional máximo, número máximo de ordens e taxa máxima de envio (ex.: ≤ 1 ordem/s, bem abaixo do limite citado pela Modalmais [S]).
- **Escopo:** whitelist de instrumentos do escopo, ou seja, ações, units e FIIs da B3. Bloquear opções, futuros, termo e BDRs, a menos que sejam explicitamente liberados.
- **Proteção contra perda:** trava após N rejeições seguidas.
- **Alteração dos limites:** só por comando de configuração, registrado no log de auditoria.

### 4.5 Modo simulação primeiro
O caminho é este:
1. **paper** (já existe);
2. **simulador do fornecedor**: conta de simulação da ProfitDLL (corretora id 15 em relatos [T], https://github.com/YouTrade/DLLNelogica) ou conta demo MT5. O MT5 Swing da Genial é **só conta real** [S];
3. **real com quantidades mínimas**, ex.: 1 ação fracionária;
4. **real com limites normais**.

- **Atenção:** a DLL **não informa** se a conta é simulada; só o nome ou id da corretora indica [T]. O adaptador deve exigir que o usuário marque explicitamente qual conta é real.

### 4.6 Mercado fracionário e conversão lote + fração
Regras para ações e units:
- quantidade ≥ 100 → `floor(q/100)*100` no ticker base;
- resto (1 a 99) → ticker + "F";
- exemplo: 250 PETR4 = 200 PETR4 + 50 PETR4F; 30 TAEE11 = 30 TAEE11F.

Regras para FIIs: **nunca** sufixo F; lote 1.

Validação:
- Validar com os dados do conector (`nLote`, `nMinOrderQtd` da DLL [O]; `volume_min`, `volume_step` e `symbol_select` do MT5 [T]) em vez de codificar regras fixas.
- O símbolo F precisa existir no conector. Se não existir, bloquear a leg fracionária e avisar.

Cuidados:
- Preço independente por leg: o livro do fracionário é outro e o spread costuma ser maior.
- Na venda, a quantidade é limitada pela posição real.
- No `LEDGER` e no PORT as duas legs se consolidam no ticker base, como na custódia e no Open Finance [O/T].

### 4.7 Horários e leilões
- **Grade de pregão em tabela de dados atualizável**, com vigência por data e fonte (OC 050/2026-VNC, OC 005/2026-PRE). Corrigir a premissa de `markethours.py` [R].
- **Bloqueios automáticos:**
  - ordem a mercado fora do pregão contínuo;
  - qualquer ordem que não seja limitada em pré-abertura, call de fechamento ou leilão [S].
- **Leilão:** quando o conector informar estado de leilão do ativo, mostrar alerta na boleta.

### 4.8 Confirmação de execuções (fills) e reconciliação
- **Máquina de estados por ordem:** criada no cliente (203 na DLL [O]) → aceita → parcial → executada / cancelada / rejeitada / expirada. "Enviada" nunca significa "executada" [O/T].
- **Fills no LEDGER.** Cada fill gera um lançamento BUY ou SELL no `LEDGER`, que já é append-only, com o id da ordem e do negócio na corretora. Correções entram como REVERSAL.
- **Reconciliação:**
  - **intradiária:** posição do conector × posição derivada;
  - **D+1:** nota de corretagem × LEDGER, com importação manual ou por PDF.
  - Divergências viram alerta.

### 4.9 Registro auditável
- Tabela append-only `order_audit` com hora, usuário, adaptador, conta, pré-visualização, confirmação, payload enviado (sem segredos), resposta e cada evento de status.
- Exportável. Incluída no `backup.py`, que já cobre as "paper orders" [R].

### 4.10 Segredos no cofre
- Chave de ativação Nelogica, senha de roteamento e login MT5 ficam no cofre ou no Windows Credential Manager via `secrets.py` [R]. Nunca no sqlite, em logs ou na UI.
- **Atenção:** o `Erro.log` da DLL pode gravar a chave de ativação em texto claro [T] (https://github.com/YouTrade/DLLNelogica). O subprocesso deve apontar logs para pasta protegida e limpá-los.
- Em ambiente multiusuário, cada usuário usa as **próprias** credenciais e licença. O app nunca compartilha uma licença ou conta entre usuários [N, cautela de licença].

### 4.11 Teclas de pânico
- **Cancelar tudo:** tecla global, mais o comando `KILL` (nome sugerido). Usa `SendCancelAllOrdersV2` na DLL [O] ou laço `orders_get` + `TRADE_ACTION_REMOVE` no MT5 [S].
- **Desarmar o adaptador real:** volta para paper e exige nova reautenticação.
- **Sem conexão:** se a conexão cair, a boleta trava e mostra o estado; nada é reenviado automaticamente.
- **Zerar posição** (`SendZeroPositionV2` [O]): só com confirmação dupla e fora do escopo inicial.

---

## 5. Plano em etapas

Estimativas de esforço de desenvolvimento são **opinião do sintetizador [N]**, para um desenvolvedor familiarizado com o código.

| Etapa | Conteúdo | Esforço | Custo mensal | Riscos principais |
|---|---|---|---|---|
| **E0. Confirmações (sem código)** | Fazer as perguntas da seção 6 à Nelogica e à corretora do usuário; ler os contratos (Nelogica, termos MT5 da corretora); decidir o adaptador | 1–2 semanas de calendário (usuário) | R$ 0 | Preço da DLL inviável; corretora não aceitar fracionário, units ou FII na ponte; termos proibindo uso por software de terceiros |
| **E1. Conector + paper + boleta** | Interface `BrokerAdapter`, adaptador paper sobre `paper.py`, boleta CHART/W/DESC, pré-visualização + confirmação, limites, `order_audit`, divisão lote + fração, grade de horário em tabela | 2–3 semanas | R$ 0 | Lógica de fracionário errada; UX que permita duplo envio |
| **E2a. Adaptador MT5** (se Genial ou outra corretora com MT5 swing) | Subprocesso com `MetaTrader5` + numpy, `order_check` → `order_send`, `orders_get`/`history_deals_get` para fills, netting | 1–2 semanas | Plataforma R$ 0 (Genial, XP, Clear, Rico [S]); corretagem conforme a corretora | Terminal fechado ou deslogado; símbolo F ausente; política de robôs da corretora; um terminal por conta |
| **E2b. Adaptador ProfitDLL** (alternativa ou segundo adaptador) | Subprocesso Win64 `ctypes`, login com roteamento, fila de callbacks, polling, simulador | 1,5–2,5 semanas | **Licença DLL Feed: não encontrado.** Referência: planos Profit R$ 75–330/mês [S] | Preço; licença por usuário; DLL de um ciclo por processo; chave no log |
| **E3. Fills, reconciliação, pânico** | Fills no LEDGER, reconciliação intradiária e D+1, cancelar tudo, desarmar, watchdog | 1 semana | — | Divergência LEDGER × nota; callbacks perdidos |
| **E4. Simulador → real mínimo → real** | Semanas em simulador; depois real com 1 ação fracionária e limites baixos; revisão do log | 2–4 semanas de calendário | Corretagem e emolumentos B3 das ordens reais | Erro de ordem real; diferença entre simulador e produção |

**Pré-requisitos do usuário:**

*Para o caminho MT5:*
1. Conta numa corretora com MT5 para ações em swing. Hoje, com evidência oficial, só a Genial "MetaTrader Swing Trade" [S].
2. MT5 contratado ou habilitado na conta real; terminal instalado no mesmo Windows; "Algo Trading" ligado e Python não bloqueado (erro 10027) [S].
3. Confirmação da corretora de que robôs e API em swing são permitidos e de que os símbolos F, units e FIIs existem no servidor.

*Para o caminho ProfitDLL:*
1. Conta numa corretora que aceite roteamento Nelogica, com a conta habilitada para trading e a **senha de roteamento** definida na corretora [S].
2. Licença Data Solution/"DLL Feed" **com roteamento** (não só market data), com contrato assinado e chave de ativação [O/S].

*Em qualquer caminho:*
- Perfil de suitability atualizado;
- limites operacionais adequados na corretora;
- aceite dos termos de uso de automação da corretora, quando houver.

---

## 6. Perguntas em aberto / o que confirmar

**Com a Nelogica** (corporativo@nelogica.com.br; páginas bloqueadas nesta sessão):
1. Preço mensal da Data Solution / "DLL Feed" **com roteamento** para pessoa física. Algum plano Profit inclui a DLL?
2. Lista de corretoras que aceitam roteamento via ProfitDLL para o à vista.
3. A DLL e o simulador aceitam **PETR4F** (fracionário), **TAEE11/KLBN11** e **FIIs**? Como se escreve o ticker fracionário (ticker + bolsa `B`)?
4. Termos de licença:
   - uso pessoal;
   - cada usuário de um app distribuído precisa da própria licença?
   - exibição de market data B3 no app;
   - responsabilidade por ordens.
5. Validades e TIF suportados (dia, VAC, VAD) e mercado com proteção.

**Com a corretora (MT5):** Genial, XP, Clear, Rico e BTG.
6. O MT5 da conta real aceita **swing/posição** em ações? Quais símbolos fracionários (F), units e FIIs estão publicados?
7. Robôs e o pacote Python são permitidos? Há limites de taxa ou bloqueio após rejeições?
8. Existe conta demo com dados B3 de ações para teste? (O MT5 Swing da Genial é só conta real [S].)

**Outros:**
9. BTG Pactual Solutions Trade API: elegível a pessoa física? Preço?
10. A Genial ou a XP liberam a Client API da TraderEvolution a pessoa física?
11. Conteúdo do XP Inc. Developer Portal.
12. Lista atual de corretoras e preço da Cedro.

**Regulatório e de mercado:**
13. Texto integral do art. 16 da RCVM 35 e do Ofício 6/2020. A CE 010/2022 (origem das ordens) obriga a corretora a capturar IP ou dispositivo de ordens via API ou ponte?
14. Tipos de ordem, validades, túneis de preço e leilão do fracionário no MPO de Negociação (16/03/2026).
15. Lote padrão oficial das units (100?) e a grade oficial do OC 050/2026-VNC (pré-abertura; conflito "18h45").
16. Limite do MRP da BSM; isenção de R$ 20 mil/mês para ações e units em 2026.

---

## 7. Corretoras preferidas: BTG, XP e Genial (decisão de 2026-11-02)

O usuário aceita qualquer corretora brasileira, de preferência **BTG, XP ou Genial**. O que a pesquisa encontrou para
cada uma (rótulos como acima):

| Corretora | MetaTrader 5 | ProfitDLL (roteamento Nelogica) | API própria |
|---|---|---|---|
| **Genial** | "MetaTrader Swing Trade": **única evidência oficial** de ações em swing, fracionário com sufixo F e robôs; só conta real [S] | listada no Profit Pro [S] | Client API da TraderEvolution só se a corretora liberar [S] |
| **XP** | MT5 grátis (servidor XPMT5-PRD) [S]; swing em ações **não confirmado** [T] | listada no Profit Pro [S] | XP Inc. Developer Portal existe; conteúdo para ordens de PF não verificado [T] |
| **BTG** | MT5 para "ações à vista" segundo a página de plataformas [S] | listada no Profit Pro [S] | BTG Pactual Solutions Trade API (SDK Python): elegibilidade de PF **não confirmada** [O/S] |

**Recomendação.** Um único conector, independente de corretora:
1. **Etapa E1 (sem corretora):** interface `BrokerAdapter`, adaptador *paper* (reaproveita `paper.py`), boleta no
   CHART/W/DESC com pré-visualização e confirmação em duas etapas, limites, divisão lote + fração e registro auditável.
2. **Etapa E2a, primeiro adaptador real: MT5.** Serve às três corretoras, porque cada uma tem o próprio terminal MT5, e
   é validado primeiro na **Genial**, a única com evidência oficial de fracionário e robôs em swing. XP e BTG entram
   depois de confirmarem os pontos abaixo.
3. **Etapa E2b, alternativa: ProfitDLL.** Também cobre as três; fica condicionada a preço e licença da Nelogica.

**Confirmar com cada corretora antes de E2:** (a) o MT5 da conta real aceita ações em swing/posição; (b) os símbolos
fracionários (sufixo F), as units e os FIIs estão publicados no servidor; (c) robôs e o pacote Python são permitidos
e há limites de taxa; (d) existe conta demo com dados de ações da B3. Para o BTG, perguntar também se a Trade API
atende pessoa física.
