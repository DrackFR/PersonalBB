# Ecossistema de desenvolvedores e realidade prática: ordens na B3 (ações, fracionário, units, FIIs)

Data da pesquisa: 2026-11-02. Somente pesquisa: nenhuma conta criada, nenhum software baixado/executado, nenhuma ordem enviada.

Legenda: **[O]** fonte oficial lida; **[S]** página oficial vista só como trecho de busca; **[T]** terceiro (GitHub comunitário, blog, fórum, notícia); **[N]** não verificado (conhecimento prévio, sem fonte aberta nesta sessão).

## Limitações desta pesquisa (ler antes)

- A cota de WebSearch do turno (compartilhada entre todos os agentes do workflow) esgotou após 6 buscas deste ângulo. Fóruns (Tabnews, Reddit r/investimentos, Clube do Pairs, Stack Overflow pt, YouTube) **não foram alcançados**: relatos de usuários sobre custos, latência e aprovação de conta ficaram como **não encontrado**.
- Os domínios `ajuda.nelogica.com.br`, `store.nelogica.com.br` e `www.mql5.com` não resolvem nesta sessão (fora da lista de rede permitida). Preços da Nelogica e documentação oficial do MetaTrader 5 não foram lidos.
- GitHub (busca via `gh search`, páginas e `raw.githubusercontent.com`) e PyPI (API JSON) funcionaram e são a base principal deste arquivo.

## 1. Nelogica ProfitDLL ("Data Solution" / "DLL Feed" / "DLL Real Time")

### O que é (do manual oficial 4.0.0.42, lido via espelho comunitário no GitHub)

O repositório `rlquilez/nelogica-profitdll` contém os PDFs oficiais da Nelogica e uma conversão para Markdown (versão da DLL 4.0.0.42, manual de 2026-09-04). Trato o conteúdo do manual como **[O] (documento oficial, obtido por espelho de terceiro)**.

- Biblioteca para "comunicação com os servidores de Roteamento e Market Data", 32 ou 64 bits; a aplicação cliente precisa ter a mesma arquitetura (`ProfitDLL.dll` 32 bits, `ProfitDLL64.dll` 64 bits), convenção `stdcall`. [O]
- Dois modos: `DLLInitializeLogin` (market data + roteamento) e `DLLInitializeMarketLogin` (só market data). Erro `NL_MARKET_ONLY` = "Não possui roteamento"; `NL_LICENSE_NOT_ALLOWED` = "Recurso não liberado na licença"; `NL_NO_LICENSE`. Ou seja: **roteamento é recurso de licença**, separado de market data. [O]
- Login exige **chave de ativação + usuário + senha** da conta Nelogica; ordens exigem ainda a **senha de roteamento** no campo `Password` de `TConnectorSendOrder`. [O]
- Ordens: `SendOrder` (substitui `SendBuyOrder`, `SendSellOrder`, `SendMarketBuyOrder`, `SendStopBuyOrder` etc., agora deprecadas), `SendChangeOrderV2`, `SendCancelOrderV2`, `SendCancelAllOrdersV2`, `SendZeroPositionV2`; consultas `GetPositionV2`, `GetOrderDetails`, `EnumerateAllOrders`, contas e subcontas por corretora (`GetAccountsByBroker`). [O]
- Ativo identificado por (ticker, bolsa, feed): bolsa `B` = Bovespa, `F` = BMF. Callback de lista de ativos expõe `nLote`, `nMinOrderQtd`, `nMaxOrderQtd` (Int64). **O manual não menciona mercado fracionário, units ou FIIs especificamente** (não encontrado). [O]
- `SetDayTrade`: "disponível para clientes cujas corretoras tenham controle de risco DayTrade". [O]
- Contas: "É possível verificar se a conta é de simulação através do nome ou identificador da corretora" → **existe conta de simulação acessível pela DLL**. [O]
- Callbacks rodam numa thread própria (`ConnectorThread`); o manual proíbe chamar a DLL dentro de callbacks. [O]
- **Não precisa do Profit aberto**: a DLL conecta diretamente aos servidores da Nelogica (`SetServerAndPort`, estados `CONNECTION_STATE_ROTEAMENTO`, `ROTEAMENTO_BROKER_CONNECTED`). O manual não menciona a plataforma Profit em execução. [O, por inferência a partir das funções; nenhuma frase explícita encontrada]
- Download oficial do pacote: `https://download-setup.nelogica.com.br/connector/latest/ProfitDLL.zip`; contratação para não clientes via NeloStore "Data Solution" (`https://store.nelogica.com.br/data-solution`). [T, citado no README do espelho; não aberto]

### Custo da DLL

- **Preço não encontrado.** A loja e a central de ajuda não abriram nesta sessão; a única busca de preço retornou só revendedores de indicadores e notícias de valuation da Nelogica. Nenhum projeto no GitHub declara preço. [N]
- Os READMEs comunitários dizem que a DLL é licença à parte ("DLL Feed" em "Assinaturas" na área do cliente) e que "ter o binário não substitui a licença". [T]

### Linux

- Artigos oficiais citados no README do espelho: "ProfitDLL no Linux: Saiba como acessar e utilizar" (central de ajuda) e post do blog Nelogica de 2026-08-25 "Como usar a ProfitDLL no Linux?" que descreve rodar o **Python x64 de Windows dentro do Wine** no Ubuntu. [T, listagem de terceiro; páginas oficiais não abertas]
- Conclusão prática: continua sendo binário Windows; Linux só via Wine.

### Wrappers e projetos abertos (GitHub/PyPI, dados de 2026-11-02)

| Projeto | Linguagem | Estrelas | Último push | Licença | O que mostra |
|---|---|---|---|---|---|
| [diogojrdev/profitdll-wrapper](https://github.com/diogojrdev/profitdll-wrapper) (PyPI `profitdll-wrapper` 0.4.1, 2026-09-03) | Python ctypes, sem dependências, 3.10+ | 4 | 2026-09-03 | MIT | Market data, livro, histórico tick a tick (limite de 30 dias por requisição), **roteamento (limitada/mercado, cancelamento, posição)**, TUI de book/T&T. "Validated against the vendor simulator / real DLL". Exemplo de ordem: `PETR4`, bolsa `B`, `quantity=100  # 1 standard lot`. Só Windows (classificador PyPI `Microsoft :: Windows`). Uma sessão por processo. [T] |
| [YouTrade/DLLNelogica](https://github.com/YouTrade/DLLNelogica) | C# / .NET 9 | 7 | 2026-09-28 | MIT | Série educacional; DLL 4.0.0.41 **só Win64** ("A DLL de 32 bits não funciona neste projeto"); exige "conta Nelogica com roteamento habilitado e licença ativa"; senha de roteamento em texto puro; log `Erro.log` da DLL pode gravar a chave de ativação em claro; DLL inicializa uma vez por processo; `SendOrder` aceito ≠ ordem executada. Execução real em **conta de simulador (corretora id 15; outro relato 15005)**. "A DLL não informa se uma conta é de simulador ou real" — só pelo nome da corretora. [T] |
| [aiev/nelogica-relay-server](https://github.com/aiev/nelogica-relay-server) | C++ (IOCP) | 5 | 2026-01-26 | sem licença visível | Relay TCP Windows que expõe a DLL (4.0.0.37) para clientes externos: PlaceOrder, ChangeOrder, CancelOrder, ClosePosition. **Sem autenticação nem TLS**. Padrão útil para um app Tauri: processo Windows dono da DLL + protocolo local. [T] |
| [rlquilez/nelogica-profitdll](https://github.com/rlquilez/nelogica-profitdll) | docs (Pascal/MD) | 2 | 2026-09-10 | sem licença; conteúdo Nelogica | Manuais oficiais pt/en em Markdown, exemplos oficiais Python/C#/C++/Delphi, índice da central de ajuda e do blog. [T] |
| [nicksauro/data-downloader](https://github.com/nicksauro/data-downloader) | Python 3.12 | 2 | 2026-05-28 | "a definir" | Download de histórico; Win64; credenciais `PROFITDLL_KEY/USER/PASS`; DLL singleton. [T] |
| [vfranca/pftcli](https://github.com/vfranca/pftcli) | Python 3.13 | 0 | 2026-02-03 | GPL-3.0+ | CLI acessível (leitor de tela); alfa. [T] |
| Outros que chamam `DLLInitializeLogin` (busca de código) | — | — | — | — | `MarthosM/QuantumTrader_ML(_V2)`, `hit25082000/Plataforma-Quantitativa`, `brbtavares/market-data`, `douglasfsin/ntbot`, `Goularts/Co-Py`, `maiaMann/exempleProfitdll`, `Zambiassi/NelogicaAPI`. [T] |

Nenhum projeto informa qual **plano Profit** é necessário (a licença é a "DLL"/Data Solution, não um plano Profit Pro/Ultra) nem lista corretoras suportadas. Os IDs vistos nos logs (18, 51301 "Terra", 51401 "Elliot-Warren - DayTrade", 15 simulador) são de execuções de terceiros. [T]

## 2. MetaTrader 5 + Python

- Pacote oficial `MetaTrader5` no PyPI: versão 5.0.6231 (2026-09-27), MIT, "API Connector to MetaTrader 5 Terminal". **Só há wheels `win_amd64`** (cp36 a cp314) → Windows 64 bits. [O, PyPI]
- O módulo exige o **terminal MT5 rodando** na mesma máquina (`mt5.initialize(login, password)` conecta ao terminal instalado). [T: bbstrader docs no trecho de busca; mt5se código] — documentação oficial mql5.com não abriu.
- `mt5se` (PyPI 0.2.42, 2026-01-15, MIT, 14 estrelas) e o antigo `mt5b3` (0.0.12, 2021, MIT, 9 estrelas), de Paulo A. Castro: "you may access B3 with XP, Clear, Rico and others"; envio e gestão de ordens. [T]
- Particularidades B3 vistas no código do `mt5se`: B3 opera em **netting** (`ACCOUNT_MARGIN_MODE_EXCHANGE` em contas reais, `RETAIL_NETTING` "usually used for simulated accounts"); ordens com `ORDER_FILLING_RETURN` (limitada) e `ORDER_FILLING_FOK` (mercado); `SYMBOL_TRADE_MODE_FULL` "does not work in XP/B3 (always True)"; é preciso `symbol_select` antes de operar. [T]
- Tutoriais Asimov Academy: "Como baixar dados da B3 com MetaTrader 5 e Python" e "Como enviar ordens no MetaTrader5" (fluxo `order_check` → `order_send`). [T, só trecho de busca]
- **Ticker fracionário (`PETR4F`) no MT5: não encontrado** em nenhuma fonte; a busca de código no GitHub por `PETR4F` com MT5 não retornou nada. Que a corretora publique `PETR4F` como símbolo no MT5 e aceite volume unitário é [N].
- Quais corretoras oferecem MT5 para ações em 2026 e com que custo: **não encontrado** (só a lista do mt5se, sem data). [T/N]
- Conta demo MT5 com dados B3: um tutorial diz que a API do MT5 exige login em servidor demo para baixar dados ("The demo server is needed for downloading market data"). [T, trecho de busca]

## 3. Cedro Technologies

- Páginas da Cedro (vistas só como trecho de busca) listam: Crystal Data Feed (streaming TCP), **Crystal Broker (roteamento de ordens)**, Web Feeder (WebSocket), REST, histórico, e "envio de ordens via FIX Protocol e WebSocket"; contato por vendas/WhatsApp, sem documentação pública. [S] `https://www.cedrotech.com/?p=2048`, `https://www.cedrotech.com/blog/api-market-data/`, `https://www.cedrotech.com/?p=2262`
- SDK oficial no GitHub: **não encontrado**. Comunitário: `pgrangeiro/python-cedro-client` (7 estrelas, GPL-3.0, último push 2022-12-08) — **só cotações** via Web Feeder com login/senha; `josedumoura/CrystalDataFeed` (Java, 0 estrelas, 2020). [T]
- O pacote PyPI `cedro` (2026) não tem relação (projeto "TODO" de outro autor). [T]

## 4. Projetos abertos que roteiam ordens B3 a partir de UI própria

- Nenhum projeto maduro de "terminal com boleta" para ações à vista foi encontrado. O mais próximo: `profitdll-wrapper` (TUI de book/T&T + exemplos de ordem e bot), `aiev/nelogica-relay-server` (ponte TCP para clientes externos), `YouTrade/DLLNelogica` (console). [T]
- Demais resultados ("trading-b3", "paper-trading-b3", "home-broker-api") são estudos/MVPs com 0 estrelas ou projetos de imersão sem ligação com corretora real. [T]
- Para FIX/DMA direto: só `gboncoffee/b3.h` (definições FIX/SBE da B3, 2 estrelas, 2024). [T]

## 5. Realidade prática e pegadinhas

| Tema | Achado | Rótulo |
|---|---|---|
| Só Windows | ProfitDLL (stdcall, Win32/Win64) e pacote `MetaTrader5` (só `win_amd64`). Linux só via Wine (post oficial de 2026-08-25, não aberto). | [O]/[T] |
| 32 vs 64 bits | Processo cliente deve casar com a DLL; YouTrade usa só Win64; o wrapper corrigiu bug de layout Int64 x64. | [O]/[T] |
| Terminal aberto | MT5: o terminal precisa estar rodando. ProfitDLL: conecta direto ao servidor, sem Profit aberto (inferido do manual). | [T]/[O] |
| Um processo, uma sessão | ProfitDLL inicializa uma vez por processo; reconectar = novo processo. | [T] |
| Segredos | Chave de ativação + senha de roteamento; DLL pode gravar a chave em `Erro.log`; relay sem TLS/autenticação. | [T] |
| Estado da ordem | `SendOrder` positivo = aceito localmente (estado 203 "criada no cliente"), não executado; callbacks não garantem entrega completa → fazer polling (`GetAccounts`, `GetOrderDetails`). | [O]/[T] |
| Responsabilidade | Reclame Aqui: BTG/Necton diz que não responde por transmissão de ordens via ProfitChart Pro e manda o cliente pedir logs à Nelogica. | [T] |
| Custos | Mobills: custo do Profit varia por corretora parceira; Toro oferece Profit por parceria (menciona co-location DMA4). Preço da DLL/Data Solution: **não encontrado**. | [T]/[N] |
| Latência e confiabilidade | Relatos de usuários: **não encontrado**. Manual 4.0.0.39/4.0.0.41 adicionou *watchdog* (`MARKET_PERFORMANCE_WARNING`, `MARKET_PARTIAL_CONNECTED`) e corrigiu callbacks de ordem que paravam. | [O] |
| Aprovação de conta para algoritmo | **Não encontrado** (fóruns não alcançados). | [N] |
| Fracionário/units/FIIs | Nenhuma fonte de desenvolvedor trata disso; o manual expõe `nLote`/qtd. mínima por ativo, o que permitiria validar lote no app. Ticker `PETR4F` na DLL ou no MT5: não verificado. | [O]/[N] |

## 6. Simulação / paper trading

- **ProfitDLL**: há contas de simulação no mesmo login (manual: identificável "através do nome ou identificador da corretora"); YouTrade mostra execução real em simulador (corretora id 15; outro relato 15005), inclusive ordem a mercado executada em WINV26. Não foi verificado se o simulador aceita ações à vista/fracionário. [O]/[T]
- **profitdll-wrapper**: testes de integração marcados contra "vendor simulator"; `.env` com "simulator credentials". [T]
- **MT5**: contas demo existem; `mt5se` trata `RETAIL_NETTING` como típico de conta simulada. Demo com dados B3 por corretora específica: não verificado. [T]/[N]

## 7. Leitura para o PersonalBB (opinião, não fato)

- Arquitetura viável com o que existe: um processo Windows x64 separado (o worker Python já existente ou um serviço dedicado) dono da ProfitDLL ou do terminal MT5, falando com a UI Tauri por canal local autenticado; nunca expor como o `nelogica-relay-server` (sem TLS/auth).
- ProfitDLL é a rota com melhor documentação aberta e simulador, mas depende de licença paga de preço desconhecido e de a corretora do usuário aceitar roteamento Nelogica. MT5 depende da corretora oferecer MT5 para ações e manter o terminal aberto.
- Validar antes de qualquer código: preço do Data Solution com roteamento; se o simulador e a corretora aceitam `PETR4F`, units e FIIs; formato do ticker fracionário na DLL e no MT5.

## URLs

- https://github.com/rlquilez/nelogica-profitdll (manual oficial 4.0.0.42 espelhado; README com links oficiais)
- https://raw.githubusercontent.com/rlquilez/nelogica-profitdll/main/Manual_ProfitDLL_pt_br.md
- https://github.com/diogojrdev/profitdll-wrapper · https://pypi.org/project/profitdll-wrapper/
- https://github.com/YouTrade/DLLNelogica
- https://github.com/aiev/nelogica-relay-server
- https://github.com/nicksauro/data-downloader · https://github.com/vfranca/pftcli
- https://pypi.org/project/MetaTrader5/ · https://pypi.org/project/mt5se/ · https://pypi.org/project/mt5b3/
- https://github.com/paulo-al-castro/mt5se · https://raw.githubusercontent.com/paulo-al-castro/mt5se/master/mt5se/mt5se.py
- https://github.com/pgrangeiro/python-cedro-client · https://github.com/gboncoffee/b3.h
- https://www.cedrotech.com/?p=2048 · https://www.cedrotech.com/blog/api-market-data/ · https://www.cedrotech.com/?p=2262 (trechos)
- https://hub.asimov.academy/blog/como-baixar-dados-da-b3-com-metatrader-5-e-python/ · https://hub.asimov.academy/blog/como-enviar-ordens-no-metatrader5/ (trechos)
- https://bbstrader.readthedocs.io/en/stable/bbstrader.metatrader.html (trecho)
- https://www.reclameaqui.com.br/necton/cobranca-indevida-e-falha-operacional-em-plataforma-de-trading-profit-nelogica-e-btg-pactualnecton_t4nbnIQw88bCF-Mz/ (trecho)
- https://blog.toroinvestimentos.com.br/trading/nelogica-profit/ (trecho) · https://www.mobills.com.br/?p=123440 (trecho)
- Oficiais não abertos (domínio bloqueado): https://ajuda.nelogica.com.br/hc/pt-br/sections/11307712057883-DataFeed-DLL · https://ajuda.nelogica.com.br/hc/pt-br/articles/51583791325211 · https://ajuda.nelogica.com.br/hc/pt-br/articles/13312468554651 · https://store.nelogica.com.br/data-solution · https://blog.nelogica.com.br/profitdll-linux/ · https://www.mql5.com/en/docs/integration/python_metatrader5
